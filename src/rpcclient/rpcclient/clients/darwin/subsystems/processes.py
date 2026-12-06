import asyncio
import contextlib
import dataclasses
import errno
import logging
import plistlib
import posixpath
import re
import struct
from collections import namedtuple
from collections.abc import AsyncGenerator, Sequence
from datetime import datetime
from pathlib import Path, PurePath
from typing import TYPE_CHECKING, Generic, NoReturn, cast
from typing_extensions import Self

from bytestruct import Array, BinaryStruct

from rpcclient.clients.darwin._types import DarwinClientT_co, DarwinSymbolT_co
from rpcclient.clients.darwin.consts import (
    EXC_MASK_ALL,
    EXC_TYPES_COUNT,
    IKOT_NONE,
    MACH_PORT_TYPE_ALL_RIGHTS,
    MACH_PORT_TYPE_DEAD_NAME,
    MACH_PORT_TYPE_DNREQUEST,
    MACH_PORT_TYPE_PORT_SET,
    MACH_PORT_TYPE_RECEIVE,
    MACH_PORT_TYPE_SEND,
    MACH_PORT_TYPE_SEND_ONCE,
    SANDBOX_CHECK_NO_REPORT,
    SANDBOX_FILTER_GLOBAL_NAME,  # noqa: F401  (was defined here)
    SANDBOX_FILTER_NONE,
    SANDBOX_FILTER_PATH,  # noqa: F401
    TASK_DYLD_INFO,
    TASK_FLAVOR_READ,
    TASK_VM_INFO,
    THREAD_IDENTIFIER_INFO,
    VM_FLAGS_ANYWHERE,
    ARMThreadFlavors,
    exc_mask_names,
    ikot_name,
    kCSNow,
    x86_THREAD_STATE64,
)
from rpcclient.clients.darwin.structs import (
    ARM_THREAD_STATE64_COUNT,
    FAT_CIGAM,
    FAT_MAGIC,
    LOAD_COMMAND_TYPE,
    MAXPATHLEN,
    PROC_PIDFDPIPEINFO,
    PROC_PIDFDPSHMINFO,
    PROC_PIDFDSOCKETINFO,
    PROC_PIDFDVNODEPATHINFO,
    PROC_PIDLISTFDS,
    PROC_PIDTASKALLINFO,
    PROC_PIDVNODEPATHINFO,
    PROX_FDTYPE_KQUEUE,
    PROX_FDTYPE_PIPE,
    PROX_FDTYPE_PSHM,
    PROX_FDTYPE_SOCKET,
    PROX_FDTYPE_VNODE,
    RUSAGE_INFO_V4,
    TASK_DYLD_INFO_COUNT,
    TASK_VM_INFO_COUNT,
    THREAD_IDENTIFIER_INFO_COUNT,
    all_image_infos_t,
    arm_thread_state64_t,
    dyld_image_info_t,
    fat_arch,
    fat_header,
    ipc_info_name_t,
    ipc_info_port_t,
    mach_header_t,
    memorystatus_priority_entry_t,
    parse_fat_header,
    parse_mach_header,
    parse_procargs2,
    parse_socket_fdinfo,
    pipe_info,
    proc_bsdinfo,
    proc_fdinfo,
    proc_taskallinfo,
    proc_vnodepathinfo,
    procargs2_t,
    pshm_fdinfo,
    rusage_info_v4,
    so_family_t,
    so_kind_t,
    task_dyld_info_data_t,
    task_vm_info_data_t,
    thread_identifier_info,
    vnode_fdinfowithpath,
    x86_thread_state64_t,
)
from rpcclient.clients.darwin.subsystems.process_preferences import ProcessPreferences
from rpcclient.clients.darwin.symbol import DarwinSymbol
from rpcclient.core._types import ClientBound
from rpcclient.core.structs.consts import SEEK_SET, SIGKILL, SIGTERM
from rpcclient.core.structs.generic import DL_INFO_SIZE, Dl_info, parse_dl_info
from rpcclient.core.subsystems.processes import Processes
from rpcclient.core.subsystems.sysctl import CTL, KERN
from rpcclient.core.symbol import AbstractSymbol
from rpcclient.exceptions import (
    ArgumentError,
    BadReturnValueError,
    ProcessSymbolAbsentError,
    RpcClientException,
    SymbolAbsentError,
    UnrecognizedSelectorError,
)
from rpcclient.protos.rpc_pb2 import ARCH_ARM64
from rpcclient.utils import cached_async_method


if TYPE_CHECKING:
    from rpcclient.clients.darwin.client import DarwinClient

_CF_STRING_ARRAY_PREFIX_LEN = len('    "')
_CF_STRING_ARRAY_SUFFIX_LEN = len('",')
_BACKTRACE_FRAME_REGEX = re.compile(r"\[\s*(\d+)\] (0x[0-9a-f]+)\s+\{(.+?) \+ (.+?)\} (.*)")

FdStruct = namedtuple("FdStruct", "fd struct")

logger = logging.getLogger(__name__)

CDHASH_SIZE = 20
CHUNK_SIZE = 1024 * 64
APP_SUFFIX = ".app/"
MACH_HEADER_64_SIZE = 32
CS_OPS_STATUS = 0  # csops(2) op: the code-signing flags
CS_PLATFORM_BINARY = 0x04000000  # code-signing flag: one of Apple's own binaries
CS_OPS_ENTITLEMENTS_BLOB = 7  # csops(2) op: copy the XML entitlements blob
CS_OPS_IDENTITY = 11  # csops(2) op: copy the code-signing identity string
_CS_BLOB_HEADER_SIZE = 8  # uint32 magic, uint32 length (big-endian, header included)
PROC_PPID_ONLY = 6  # proc_listpids() type: only the children of the given pid
PRIO_PROCESS = 0
MEMORYSTATUS_CMD_GET_PRIORITY_LIST = 1
_IKOT_UNDISCLOSED = 0xFFFFFFFF  # mach_port_kernel_object sentinel for a port whose kobject isn't disclosed


@dataclasses.dataclass
class Fd:
    fd: int


@dataclasses.dataclass
class KQueueFd(Fd):
    pass


@dataclasses.dataclass
class PipeFd(Fd):
    pass


@dataclasses.dataclass
class SharedMemoryFd(Fd):
    path: str


@dataclasses.dataclass
class FileFd(Fd):
    path: str


@dataclasses.dataclass
class UnixFd(Fd):
    path: str


@dataclasses.dataclass
class SocketFd(Fd):
    pass


@dataclasses.dataclass
class Ipv4SocketFd(SocketFd):
    local_address: str
    local_port: int
    remote_address: str
    remote_port: int  # when remote 0, the socket is for listening


@dataclasses.dataclass
class Ipv6SocketFd(SocketFd):
    local_address: str
    local_port: int
    remote_address: str
    remote_port: int  # when remote 0, the socket is for listening


@dataclasses.dataclass
class Ipv4TcpFd(Ipv4SocketFd):
    pass


@dataclasses.dataclass
class Ipv6TcpFd(Ipv6SocketFd):
    pass


@dataclasses.dataclass
class Ipv4UdpFd(Ipv4SocketFd):
    pass


@dataclasses.dataclass
class Ipv6UdpFd(Ipv6SocketFd):
    pass


Image = namedtuple("Image", "address path")

SOCKET_TYPE_DATACLASS = {
    so_family_t.AF_INET: {
        so_kind_t.SOCKINFO_TCP: Ipv4TcpFd,
        so_kind_t.SOCKINFO_IN: Ipv4UdpFd,
    },
    so_family_t.AF_INET6: {
        so_kind_t.SOCKINFO_TCP: Ipv6TcpFd,
        so_kind_t.SOCKINFO_IN: Ipv6UdpFd,
    },
}


class Thread(ClientBound[DarwinClientT_co]):
    def __init__(self, client: DarwinClientT_co, thread_id: int) -> None:
        """Initialize a thread wrapper for the given client and thread id."""
        self._client = client
        self._thread_id: int = thread_id

    @property
    def thread_id(self) -> int:
        """Return the Mach thread id.

        ```python
        proc = p.processes.get_by_basename("Finder")
        [thread.thread_id for thread in proc.threads()]
        ```
        """
        return self._thread_id

    async def get_state(self) -> BinaryStruct:
        """Return the architecture-specific thread state."""
        raise NotImplementedError()

    async def set_state(self, state: BinaryStruct) -> None:
        """Set the architecture-specific thread state (as get_state() returns it)."""
        raise NotImplementedError()

    async def suspend(self) -> None:
        """Suspend execution of the thread.

        ```python
        thread = p.processes.get_by_pid(pid).threads()[0]
        thread.suspend()
        thread.get_state()
        thread.resume()
        ```
        """
        if await self._client.symbols.thread_suspend(self._thread_id):
            raise BadReturnValueError("thread_suspend() failed")

    async def resume(self) -> None:
        """Resume execution of the thread.

        ```python
        thread = p.processes.get_by_pid(pid).threads()[0]
        thread.suspend()
        thread.resume()
        ```
        """
        if await self._client.symbols.thread_resume(self._thread_id):
            raise BadReturnValueError("thread_resume() failed")

    def __repr__(self) -> str:
        """Return a debug representation of the thread."""
        return f"<{self.__class__.__name__} TID:{self._thread_id}>"


class IntelThread64(Thread[DarwinClientT_co]):
    async def get_state(self) -> x86_thread_state64_t:
        """Fetch the x86_64 thread state.

        ```python
        proc = p.processes.get_by_basename("Finder")
        state = proc.threads()[0].get_state()
        hex(state.rip), hex(state.rsp)
        ```
        """
        async with (
            self._client.safe_malloc(x86_thread_state64_t.SIZE) as p_state,
            self._client.safe_malloc(x86_thread_state64_t.SIZE) as p_thread_state_count,
        ):
            await p_thread_state_count.setindex(0, x86_thread_state64_t.SIZE // 4)
            if await self._client.symbols.thread_get_state(
                self._thread_id, x86_THREAD_STATE64, p_state, p_thread_state_count
            ):
                raise BadReturnValueError("thread_get_state() failed")
            return await p_state.parse(x86_thread_state64_t)

    async def set_state(self, state: BinaryStruct) -> None:
        """Set the x86_64 thread state.

        The thread has to be a control port (see `Process.threads()`): the threads of Apple's own binaries, such
        as `/bin/sleep`, are read-only, and setting their state raises `BadReturnValueError`.
        """
        if await self._client.symbols.thread_set_state(
            self._thread_id,
            x86_THREAD_STATE64,
            state.build(),
            x86_thread_state64_t.SIZE // 4,
        ):
            raise BadReturnValueError("thread_set_state() failed")


class ArmThread64(Thread[DarwinClientT_co]):
    async def get_state(self) -> arm_thread_state64_t:
        """Fetch the ARM64 thread state.

        ```python
        proc = p.processes.get_by_basename("Finder")
        state = proc.threads()[0].get_state()
        hex(state.pc), hex(state.sp), hex(state.lr), state.x[0]
        ```
        """
        async with (
            self._client.safe_malloc(arm_thread_state64_t.SIZE) as p_state,
            self._client.safe_malloc(arm_thread_state64_t.SIZE) as p_thread_state_count,
        ):
            await p_thread_state_count.setindex(0, ARM_THREAD_STATE64_COUNT)
            if await self._client.symbols.thread_get_state(
                self._thread_id, ARMThreadFlavors.ARM_THREAD_STATE64, p_state, p_thread_state_count
            ):
                raise BadReturnValueError("thread_get_state() failed")
            return await p_state.parse(arm_thread_state64_t)

    async def set_state(self, state: BinaryStruct) -> None:
        """Set the ARM64 thread state.

        The thread has to be a control port (see `Process.threads()`): the threads of Apple's own binaries, such
        as `/bin/sleep`, are read-only, and setting their state raises `BadReturnValueError`.

        ```python
        proc = p.processes.get_by_pid(pid)
        proc.suspend()
        thread = proc.threads()[0]
        state = thread.get_state()
        state.x[19] = 0x4141
        thread.set_state(state)
        thread.get_state().x[19]  # 16705
        proc.resume()
        ```
        """
        if await self._client.symbols.thread_set_state(
            self._thread_id,
            ARMThreadFlavors.ARM_THREAD_STATE64,
            state.build(),
            ARM_THREAD_STATE64_COUNT,
        ):
            raise BadReturnValueError("thread_set_state() failed")


@dataclasses.dataclass
class Region(Generic[DarwinSymbolT_co]):
    region_type: str
    start: "ProcessSymbol[DarwinSymbolT_co]"
    end: int
    vsize: str | None
    protection: str
    protection_max: str
    region_detail: str | None

    @property
    def size(self) -> int:
        """Return the region size in bytes.

        ```python
        region = p.processes.get_by_basename("Finder").regions()[0]
        region.size == region.end - region.start  # True
        ```
        """
        return self.end - self.start


@dataclasses.dataclass
class LoadedClass:
    name: str
    type_name: str
    binary_path: str


@dataclasses.dataclass
class Frame:
    depth: int
    address: int
    section: str
    offset: int
    symbol_name: str

    def __repr__(self):
        """Return a formatted frame representation."""
        return (
            f"<{self.__class__.__name__} [{self.depth:3}] 0x{self.address:x} ({self.section} + 0x{self.offset:x}) "
            f"{self.symbol_name}>"
        )


@dataclasses.dataclass(kw_only=True)
class Backtrace:
    flavor: str
    time_start: float | None = None
    time_end: float | None = None
    pid: int
    thread_id: int
    dispatch_queue_serial_num: int
    frames: list[Frame]

    @staticmethod
    async def _from_backtrace(vmu_backtrace: DarwinSymbol) -> "Backtrace":
        """Parse a VMU backtrace description into structured fields."""
        backtrace = await (await vmu_backtrace.objc_call("description")).py(str)
        match = re.match(
            (
                r"VMUBacktrace \(Flavor: (?P<flavor>.+?) Simple Time: (?P<time>.+?) "
                r"Process: (?P<pid>\d+) Thread: (?P<thread_id>.+?)  Dispatch queue serial num: "
                r"(?P<dispatch_queue_serial_num>\d+)\)"
            ),
            backtrace,
        )
        assert match is not None

        return Backtrace(
            flavor=match.group("flavor"),
            pid=int(match.group("pid")),
            thread_id=int(match.group("thread_id"), 16),
            dispatch_queue_serial_num=int(match.group("dispatch_queue_serial_num")),
            frames=[
                Frame(
                    depth=int(frame[0]),
                    address=int(frame[1], 0),
                    section=frame[2],
                    offset=int(frame[3], 0),
                    symbol_name=frame[4],
                )
                for frame in re.findall(_BACKTRACE_FRAME_REGEX, backtrace)
            ],
        )

    def __repr__(self) -> str:
        """Return a formatted backtrace representation."""
        buf = f"<{self.__class__.__name__} PID: {self.pid} TID: {self.thread_id}\n"
        for frame in self.frames:
            buf += f"    {frame}\n"
        buf += ">"
        return buf


class ProcessSymbol(AbstractSymbol, ClientBound["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    def __init__(self, value: int, process: "Process[DarwinSymbolT_co]") -> None:
        self._client: DarwinClient[DarwinSymbolT_co] = process._client
        self.process: Process[DarwinSymbolT_co] = process

    def _symbol_from_value(self, value: int) -> Self:
        """Clone this symbol for the given value."""
        return type(self)(value, self.process)

    async def peek(self, count: int, offset: int = 0) -> bytes:
        r"""Read bytes from process memory at this address.

        ```python
        base = p.processes.get_by_basename("Finder").images()[0].address
        base.peek(4)  # b'\xcf\xfa\xed\xfe'
        base.peek(4, offset=4)  # the same as (base + 4).peek(4)
        ```
        """
        return await self.process.peek(self + offset, count)

    async def poke(self, buf: bytes, offset: int = 0) -> None:
        r"""Write bytes to process memory at this address.

        ```python
        buf = p.processes.get_by_pid(pid).vm_allocate(0x1000)
        buf.poke(b"hello\x00")
        buf.peek(5)  # b'hello'
        ```
        """
        return await self.process.poke(self + offset, buf)

    async def peek_str(self, encoding="utf-8") -> str:
        r"""peek string at given address

        ```python
        buf = p.processes.get_by_pid(pid).vm_allocate(0x1000)
        buf.poke(b"hello\x00")
        buf.peek_str()  # 'hello'
        ```
        """
        return await self.process.peek_str(self, encoding)

    async def dl_info(self) -> Dl_info:
        """Raise because dl_info is not available for remote process symbols."""
        raise NotImplementedError("dl_info isn't implemented for remote process symbols")

    async def name(self) -> str:
        """Return the symbol name for this address.

        ```python
        proc = p.processes.get_by_basename("Finder")
        proc.get_symbol_address("malloc", "libsystem_malloc.dylib").name()  # 'malloc'
        ```
        """
        return await self.process.get_symbol_name(self)

    async def filename(self) -> str:
        """Return the image path containing this symbol.

        ```python
        proc = p.processes.get_by_basename("Finder")
        proc.get_symbol_address("malloc", "libsystem_malloc.dylib").filename()
        # '/usr/lib/system/libsystem_malloc.dylib'
        ```
        """
        return (await self.process.get_symbol_image(await type(self).name(self))).path

    async def get_dl_info(self) -> Dl_info:
        """Return the dladdr() info of this address, as resolved inside the server process.

        The lookup does not run in the target process, so it is only meaningful for addresses the two processes
        share (the dyld shared cache).

        ```python
        proc = p.processes.get_by_basename("Finder")
        info = proc.get_symbol_address("malloc", "libsystem_malloc.dylib").get_dl_info()
        info.dli_sname, info.dli_fname  # ('malloc', '/usr/lib/system/libsystem_malloc.dylib')
        ```
        """
        async with self._client.safe_malloc(DL_INFO_SIZE) as info:
            if await self._client.symbols.dladdr(self, info) == 0:
                await self._client.raise_errno_exception(f"failed to extract info for: {self}")
            return await parse_dl_info(self._client, await info.peek(DL_INFO_SIZE))

    @property
    def arch(self) -> object:
        """Return the architecture of the client this symbol belongs to (an ARCH_* value).

        ```python
        from rpcclient.protos.rpc_pb2 import ARCH_ARM64

        base = p.processes.get_by_basename("Finder").images()[0].address
        base.arch == ARCH_ARM64  # True on Apple silicon
        ```
        """
        return self._client.arch

    @property
    def endianness(self) -> str:
        """Return the byte order of the client this symbol belongs to, as a struct format prefix.

        ```python
        base = p.processes.get_by_basename("Finder").images()[0].address
        base.endianness  # '<'
        ```
        """
        return self._client._endianness

    def call(self, *args, **kwargs) -> NoReturn:
        """Disallow calling a process symbol as a function."""
        raise RpcClientException("ProcessSymbol is not callable")

    __call__ = call


@dataclasses.dataclass
class MachPortThreadInfo:
    thread_ids: list[int]


@dataclasses.dataclass
class MachPortKobjectInfo:
    """Identity of the kernel object a port names (a task, thread, host, clock, IOKit object, ...)."""

    type_id: int  # raw IKOT_* value
    type: str  # human-readable IKOT_* name, e.g. "TASK_CONTROL"
    addr: int  # kernel object address (as reported by mach_port_kernel_object, may be truncated)


@dataclasses.dataclass
class MachPortExceptionInfo:
    """A port registered as an exception handler (for a task or one of its threads)."""

    masks: list[str]  # decoded EXC_MASK_* names this handler is registered for
    behavior: int  # exception_behavior_t (raw, incl. MACH_EXCEPTION_* flags)
    flavor: int  # thread_state_flavor_t (raw)


@dataclasses.dataclass
class MachPortInfo:
    task: int
    pid: int
    name: int
    rights: list[str]
    ipc_object: int
    dead: bool
    proc_name: str | None = None
    thread_info: MachPortThreadInfo | None = None
    kobject: MachPortKobjectInfo | None = None
    exception: MachPortExceptionInfo | None = None

    @property
    def has_recv_right(self) -> bool:
        """Return True if the port has a receive right.

        ```python
        async for port in p.processes.get_pid_mach_ports(1):
            if port.has_recv_right:
                print(hex(port.name), port.rights)
        ```
        """
        return "recv" in self.rights

    @property
    def has_send_right(self) -> bool:
        """Return True if the port has a send right.

        ```python
        async for port in p.processes.get_pid_mach_ports(1):
            if port.has_send_right:
                print(hex(port.name), port.rights)
        ```
        """
        return "send" in self.rights

    @property
    def has_send_once_right(self) -> bool:
        """Return True if the port has a send-once right.

        ```python
        async for port in p.processes.get_pid_mach_ports(1):
            if port.has_send_once_right:
                print(hex(port.name), port.rights)
        ```
        """
        return "send-once" in self.rights


@dataclasses.dataclass
class MachPortCrossRefInfo:
    name: int
    ipc_object: int
    rights: list[str]
    recv_right_pid: int
    recv_right_proc_name: str | None


class SymbolOwner(ClientBound["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    def __init__(
        self,
        client: "DarwinClient[DarwinSymbolT_co]",
        process: "Process[DarwinSymbolT_co]",
        symbol_owner_opaque1: ProcessSymbol[DarwinSymbolT_co],
        symbol_owner_opaque2: ProcessSymbol[DarwinSymbolT_co],
    ) -> None:
        """Initialize a symbol owner wrapper."""
        self._client: DarwinClient[DarwinSymbolT_co] = client
        self._process: Process[DarwinSymbolT_co] = process
        self.symbol_owner_opaque1: ProcessSymbol[DarwinSymbolT_co] = symbol_owner_opaque1
        self.symbol_owner_opaque2: ProcessSymbol[DarwinSymbolT_co] = symbol_owner_opaque2

    async def get_symbol_address(self, name: str) -> ProcessSymbol[DarwinSymbolT_co]:
        """Resolve a symbol address by name.

        ```python
        proc = p.processes.get_by_basename("Finder")
        owner = proc.symbolicator().get_symbol_owner("libsystem_malloc.dylib")
        owner.get_symbol_address("malloc")  # <ProcessSymbol: 0x...>
        ```
        """
        symbol = await self._client.symbols.CSSymbolOwnerGetSymbolWithName(
            self.symbol_owner_opaque1,
            self.symbol_owner_opaque2,
            name,
            return_raw=True,
        )

        return self._process.get_process_symbol(await self._client.symbols.CSSymbolGetRange(symbol.x0, symbol.x1))


class Symbolicator(ClientBound["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    def __init__(
        self,
        client: "DarwinClient[DarwinSymbolT_co]",
        process: "Process[DarwinSymbolT_co]",
        symbolicator_opaque1: ProcessSymbol[DarwinSymbolT_co],
        symbolicator_opaque2: ProcessSymbol[DarwinSymbolT_co],
    ) -> None:
        """Initialize a symbolicator wrapper."""
        self._client: DarwinClient[DarwinSymbolT_co] = client
        self._process: Process[DarwinSymbolT_co] = process
        self.symbolicator_opaque1: ProcessSymbol[DarwinSymbolT_co] = symbolicator_opaque1
        self.symbolicator_opaque2: ProcessSymbol[DarwinSymbolT_co] = symbolicator_opaque2

    async def get_symbol_owner(self, library_basename: str) -> SymbolOwner[DarwinSymbolT_co]:
        """Resolve a symbol owner by library basename.

        ```python
        proc = p.processes.get_by_basename("Finder")
        owner = proc.symbolicator().get_symbol_owner("libsystem_malloc.dylib")
        owner.get_symbol_address("free")
        ```
        """
        symbol_owner = await self._client.symbols.CSSymbolicatorGetSymbolOwnerWithNameAtTime(
            self.symbolicator_opaque1,
            self.symbolicator_opaque2,
            library_basename,
            kCSNow,
            return_raw=True,
        )
        return SymbolOwner(self._client, self._process, symbol_owner.x0, symbol_owner.x1)


class Process(ClientBound["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    PEEK_STR_CHUNK_SIZE = 0x100

    def __init__(self, client: "DarwinClient[DarwinSymbolT_co]", pid: int) -> None:
        """Initialize a process wrapper for a pid."""
        self._client = client
        self._pid: int = pid

        if self._client.arch == ARCH_ARM64:
            self._thread_class = ArmThread64
        else:
            self._thread_class = IntelThread64

    async def kill(self, sig: int = SIGTERM) -> None:
        """Send a signal to the remote process.

        ```python
        result = p.spawn(["/bin/sleep", "60"], stdin="", stdout=None, background=True)
        proc = p.processes.get_by_pid(result.pid)
        proc.kill()  # SIGTERM; pass another signal to override, e.g. proc.kill(SIGKILL)
        ```
        """
        return await self._client.processes.kill(self._pid, sig)

    async def waitpid(self, flags: int = 0) -> int:
        """Wait for the remote process to change state and return its wait status.

        Only children of the server can be waited for, and it reaps the background ones it spawned itself, so
        after such a child exits this raises `BadReturnValueError` (see `Processes.waitpid`). `flags` takes the
        waitpid(2) options (1 is WNOHANG).

        ```python
        proc = p.processes.get_by_pid(pid)
        proc.waitpid(1)  # 0 while the child is still running
        ```
        """
        return await self._client.processes.waitpid(self._pid, flags)

    async def suspend(self) -> None:
        """Suspend the remote process (undo with `resume()`).

        ```python
        proc = p.processes.get_by_pid(pid)
        proc.suspend()
        proc.resume()
        ```
        """
        if await self._client.symbols.pid_suspend(self._pid):
            await self._client.raise_errno_exception(f"pid_suspend({self._pid}) failed")

    async def resume(self) -> None:
        """Resume a process suspended by `suspend()`.

        ```python
        proc = p.processes.get_by_pid(pid)
        proc.suspend()
        proc.resume()
        ```
        """
        if await self._client.symbols.pid_resume(self._pid):
            await self._client.raise_errno_exception(f"pid_resume({self._pid}) failed")

    async def vm_protect(self, address: int, size: int, protection: int, set_maximum: bool = False) -> None:
        """Set the protection (VM_PROT_* bits) of a memory range in the remote process.

        ```python
        proc = p.processes.get_by_pid(pid)
        buf = proc.vm_allocate(0x1000)
        proc.vm_protect(buf, 0x1000, VM_PROT_READ)
        buf.poke(b"x")  # raises BadReturnValueError: the page is read-only now
        ```
        """
        if await self._client.symbols.mach_vm_protect(
            await type(self).task(self), address, size, set_maximum, protection
        ):
            raise BadReturnValueError("mach_vm_protect() failed")

    async def peek(self, address: int, size: int) -> bytes:
        r"""peek at memory address

        ```python
        proc = p.processes.get_by_basename("Finder")
        base = proc.images()[0].address
        proc.peek(base, 4)  # b'\xcf\xfa\xed\xfe'
        ```
        """
        async with self._client.safe_malloc(size) as buf, self._client.safe_malloc(8) as p_size:
            await p_size.setindex(0, size)
            if await self._client.symbols.vm_read_overwrite(
                await type(self).task_read(self), address, size, buf, p_size
            ):
                raise BadReturnValueError("vm_read() failed")
            return await buf.peek(size)

    async def peek_str(self, address: int, encoding="utf-8") -> str:
        r"""peek string at memory address

        ```python
        proc = p.processes.get_by_pid(pid)
        buf = proc.vm_allocate(0x1000)
        proc.poke(buf, b"hello\x00")
        proc.peek_str(buf)  # 'hello'
        ```
        """
        size = self.PEEK_STR_CHUNK_SIZE
        buf = b""

        while size:
            try:
                buf += await self.peek(address, size)
                if b"\x00" in buf:
                    return buf.split(b"\x00", 1)[0].decode(encoding)
                address += size
            except BadReturnValueError:
                size = size // 2
        else:
            raise RuntimeError("Failed to find string terminator")

    async def poke(self, address: int, buf: bytes) -> None:
        r"""poke at memory address

        ```python
        proc = p.processes.get_by_pid(pid)
        buf = proc.vm_allocate(0x1000)
        proc.poke(buf, b"hello\x00")
        proc.peek(buf, 5)  # b'hello'
        ```
        """
        if await self._client.symbols.vm_write(await type(self).task(self), address, buf, len(buf)):
            raise BadReturnValueError("vm_write() failed")

    async def get_symbol_name(self, address: int) -> str:
        """Resolve a symbol name for the given address.

        ```python
        proc = p.processes.get_by_basename("Finder")
        address = proc.get_symbol_address("malloc", "libsystem_malloc.dylib")
        proc.get_symbol_name(address)  # 'malloc'
        ```
        """
        if self._client.arch != ARCH_ARM64:
            raise NotImplementedError("implemented only on ARCH_ARM64")
        result = await (await type(self).vmu_object_identifier(self)).objc_call_raw("symbolForAddress:", address)
        if result.x0 == 0 and result.x1 == 0:
            raise SymbolAbsentError()
        return await (await self._client.symbols.CSSymbolGetName(result.x0, result.x1)).peek_str()

    async def get_symbol_image(self, name: str) -> Image:
        """Find the image containing the named symbol.

        ```python
        proc = p.processes.get_by_basename("Finder")
        proc.get_symbol_image("malloc").path  # '/usr/lib/system/libsystem_malloc.dylib'
        ```
        """
        for image in await type(self).images(self):
            result = await self.get_symbol_address(name, posixpath.basename(image.path))
            if result:
                return image

        raise ProcessSymbolAbsentError()

    async def get_symbol_class_info(self, address: int) -> DarwinSymbolT_co:
        """Return Objective-C class info (a VMUClassInfo) for the object at the given address of the process.

        Only the first 8 bytes of the object are examined, and a class is only reported when its instances fit in
        them. So the result is 0 for a larger object, as it is for memory that is not an Objective-C object. An
        address that cannot be read raises `BadReturnValueError`.
        """
        # classInfoForMemory: reads its argument inside the server, so hand it a copy of the object's isa
        async with self._client.safe_malloc(8) as memory:
            await memory.poke(await self.peek(address, 8))
            return await (await type(self).vmu_object_identifier(self)).objc_call(
                "classInfoForMemory:length:", memory, 8
            )

    async def get_symbol_address(
        self, name: str, lib: str | None = None
    ) -> DarwinSymbolT_co | ProcessSymbol[DarwinSymbolT_co]:
        """Resolve a symbol address, optionally within a library.

        ```python
        proc = p.processes.get_by_basename("Finder")
        proc.get_symbol_address("malloc", "libsystem_malloc.dylib")  # <ProcessSymbol: 0x...>
        proc.get_symbol_address("malloc")  # the same, after searching every loaded image
        ```
        """
        if lib is not None:
            address = (
                await (await type(self).vmu_object_identifier(self)).objc_call("addressOfSymbol:inLibrary:", name, lib)
            ).c_uint64
            if self.pid == await self._client.get_pid():
                return self._client.symbol(address)
            return self.get_process_symbol(address)

        image = await self.get_symbol_image(name)
        return await self.get_symbol_address(name, posixpath.basename(image.path))

    async def loaded_classes(self) -> AsyncGenerator[LoadedClass]:
        """Yield realized Objective-C classes for the process.

        ```python
        proc = p.processes.get_by_basename("Finder")
        async for cls in proc.loaded_classes():
            print(cls.name, cls.type_name, cls.binary_path)
        ```
        """
        realized_classes = await (await type(self).vmu_object_identifier(self)).objc_call("realizedClasses")

        for i in range(1, await realized_classes.objc_call("count") + 1):
            class_info = await realized_classes.objc_call("classInfoForIndex:", i)
            name = await (await class_info.objc_call("className")).py(str)
            type_name = await (await class_info.objc_call("typeName")).py(str)
            binary_path = await (await class_info.objc_call("binaryPath")).py(str)
            yield LoadedClass(name=name, type_name=type_name, binary_path=binary_path)

    async def images(self) -> list[Image]:
        r"""get loaded image list

        ```python
        proc = p.processes.get_by_basename("Finder")
        image = proc.images()[0]
        image.path  # '/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder'
        image.address.peek(4)  # b'\xcf\xfa\xed\xfe'
        ```
        """
        result = []

        async with (
            self._client.safe_malloc(task_dyld_info_data_t.SIZE) as dyld_info,
            self._client.safe_calloc(8) as count,
        ):
            await count.setindex(0, TASK_DYLD_INFO_COUNT)
            if await self._client.symbols.task_info(await type(self).task_read(self), TASK_DYLD_INFO, dyld_info, count):
                raise BadReturnValueError("task_info(TASK_DYLD_INFO) failed")
            dyld_info_data = await dyld_info.parse(task_dyld_info_data_t)

        all_image_infos = all_image_infos_t.parse(
            await self.peek(dyld_info_data.all_image_info_addr, dyld_info_data.all_image_info_size)
        )

        buf = await self.peek(all_image_infos.infoArray, all_image_infos.infoArrayCount * dyld_image_info_t.SIZE)
        for image in Array(dyld_image_info_t, all_image_infos.infoArrayCount).parse(buf):
            path = await self.peek_str(image.imageFilePath)
            result.append(Image(address=self.get_process_symbol(image.imageLoadAddress), path=path))
        return result

    async def app_images(self) -> list[Image]:
        """Return images that belong to the app bundle.

        ```python
        proc = p.processes.get_by_basename("Finder")
        [image.path for image in proc.app_images()]
        # ['/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder']
        ```
        """
        return [image for image in await type(self).images(self) if APP_SUFFIX in image.path]

    async def _is_platform_binary(self) -> bool:
        async with self._client.safe_calloc(4) as flags:
            if await self._client.symbols.csops(self.pid, CS_OPS_STATUS, flags, 4):
                return True  # cannot tell: stay on the safe side
            return bool(struct.unpack("<I", await flags.peek(4))[0] & CS_PLATFORM_BINARY)

    async def threads(self) -> list[Thread]:
        """Return the list of threads in the process.

        The threads are control ports when `task()` is obtainable and the process is not one of Apple's own
        binaries. Otherwise they are read-only ones: their state can be read, but `set_state()` fails.

        ```python
        proc = p.processes.get_by_basename("Finder")
        proc.threads()  # [<ArmThread64 TID:...>, ...]
        ```
        """
        result = []

        # task_threads() hands out thread ports of the same flavor as the task port it is given. Setting the state
        # of a platform binary's thread through a control port does not fail: the kernel kills the caller (us) with
        # a guard exception. So those get read-only ports, on which set_state() fails harmlessly.
        try:
            if await self._is_platform_binary():
                raise BadReturnValueError("platform binary")
            task = await type(self).task(self)
        except BadReturnValueError:
            task = await type(self).task_read(self)

        async with self._client.safe_malloc(8) as threads, self._client.safe_malloc(4) as count:
            count.item_size = 4
            if await self._client.symbols.task_threads(task, threads, count):
                raise BadReturnValueError("task_threads() failed")

            thread_count = (await count.getindex(0)).c_uint32
            for tid in struct.unpack(f"<{thread_count}I", await (await threads.getindex(0)).peek(thread_count * 4)):
                result.append(self._thread_class(self._client, tid))

        return result

    @property
    def pid(self) -> int:
        """get pid

        ```python
        p.processes.get_by_basename("launchd").pid  # 1
        ```
        """
        return self._pid

    async def fds(self) -> list[Fd]:
        """get a list of process opened file descriptors

        ```python
        from rpcclient.clients.darwin.subsystems.processes import FileFd

        proc = p.processes.get_by_basename("Finder")
        [fd.path for fd in proc.fds() if isinstance(fd, FileFd)]
        ```
        """
        result = []
        for fdstruct in await self.fd_structs():
            fd = fdstruct.fd
            parsed = fdstruct.struct

            if fd.proc_fdtype == PROX_FDTYPE_VNODE:
                result.append(FileFd(fd=fd.proc_fd, path=parsed.pvip.vip_path))

            elif fd.proc_fdtype == PROX_FDTYPE_KQUEUE:
                result.append(KQueueFd(fd=fd.proc_fd))

            elif fd.proc_fdtype == PROX_FDTYPE_PIPE:
                result.append(PipeFd(fd=fd.proc_fd))

            elif fd.proc_fdtype == PROX_FDTYPE_PSHM:
                result.append(SharedMemoryFd(fd=fd.proc_fd, path=parsed.pshminfo.pshm_name))

            elif fd.proc_fdtype == PROX_FDTYPE_SOCKET:
                if parsed.psi.soi_kind in (so_kind_t.SOCKINFO_TCP, so_kind_t.SOCKINFO_IN):
                    correct_class = SOCKET_TYPE_DATACLASS[parsed.psi.soi_family][parsed.psi.soi_kind]

                    if parsed.psi.soi_kind == so_kind_t.SOCKINFO_TCP:
                        info = parsed.psi.soi_proto.tcpsi_ini
                    else:
                        info = parsed.psi.soi_proto
                    result.append(
                        correct_class(
                            fd=fd.proc_fd,
                            local_address=info.insi_laddr.ina_46.i46a_addr4,
                            local_port=info.insi_lport,
                            remote_address=info.insi_faddr.ina_46.i46a_addr4,
                            remote_port=info.insi_fport,
                        )
                    )

                elif parsed.psi.soi_kind == so_kind_t.SOCKINFO_UN:
                    result.append(UnixFd(fd=fd.proc_fd, path=parsed.psi.soi_proto.unsi_addr.ua_sun.sun_path))

        return result

    async def fd_structs(self) -> list[FdStruct]:
        """get a list of process opened file descriptors as raw structs

        ```python
        proc = p.processes.get_by_basename("Finder")
        entry = proc.fd_structs()[0]
        entry.fd.proc_fd, entry.fd.proc_fdtype  # (0, 1), 1 being PROX_FDTYPE_VNODE
        entry.struct.pvip.vip_path  # '/dev/null'
        ```
        """
        result = []
        size = await self._client.symbols.proc_pidinfo(self.pid, PROC_PIDLISTFDS, 0, 0, 0)

        vi_size = 8196  # should be enough for all structs
        async with self._client.safe_malloc(vi_size) as vi_buf:
            async with self._client.safe_malloc(size) as fdinfo_buf:
                size = int(await self._client.symbols.proc_pidinfo(self.pid, PROC_PIDLISTFDS, 0, fdinfo_buf, size))
                if not size:
                    raise BadReturnValueError("proc_pidinfo(PROC_PIDLISTFDS) failed")

                for fd in Array(proc_fdinfo, size // proc_fdinfo.SIZE).parse(await fdinfo_buf.peek(size)):
                    if fd.proc_fdtype == PROX_FDTYPE_VNODE:
                        # file
                        vs = await self._client.symbols.proc_pidfdinfo(
                            self.pid, fd.proc_fd, PROC_PIDFDVNODEPATHINFO, vi_buf, vi_size
                        )
                        if not vs:
                            if await self._client.get_errno() == errno.EBADF:
                                # lsof treats this as fine
                                continue
                            raise BadReturnValueError(
                                f"proc_pidinfo(PROC_PIDFDVNODEPATHINFO) failed for fd: {fd.proc_fd} "
                                f"({await self._client.get_last_error()})"
                            )

                        result.append(
                            FdStruct(
                                fd=fd,
                                struct=vnode_fdinfowithpath.parse(await vi_buf.peek(vnode_fdinfowithpath.SIZE)),
                            )
                        )

                    elif fd.proc_fdtype == PROX_FDTYPE_KQUEUE:
                        result.append(FdStruct(fd=fd, struct=None))

                    elif fd.proc_fdtype == PROX_FDTYPE_SOCKET:
                        # socket
                        vs = await self._client.symbols.proc_pidfdinfo(
                            self.pid, fd.proc_fd, PROC_PIDFDSOCKETINFO, vi_buf, vi_size
                        )
                        if not vs:
                            if await self._client.get_errno() == errno.EBADF:
                                # lsof treats this as fine
                                continue
                            raise BadReturnValueError(
                                f"proc_pidinfo(PROC_PIDFDSOCKETINFO) failed ({await self._client.get_last_error()})"
                            )

                        result.append(FdStruct(fd=fd, struct=parse_socket_fdinfo(await vi_buf.peek(vi_size))))

                    elif fd.proc_fdtype == PROX_FDTYPE_PIPE:
                        # pipe
                        vs = await self._client.symbols.proc_pidfdinfo(
                            self.pid, fd.proc_fd, PROC_PIDFDPIPEINFO, vi_buf, vi_size
                        )
                        if not vs:
                            if await self._client.get_errno() == errno.EBADF:
                                # lsof treats this as fine
                                continue
                            raise BadReturnValueError(
                                f"proc_pidinfo(PROC_PIDFDPIPEINFO) failed ({await self._client.get_last_error()})"
                            )

                        result.append(FdStruct(fd=fd, struct=pipe_info.parse(await vi_buf.peek(pipe_info.SIZE))))

                    elif fd.proc_fdtype == PROX_FDTYPE_PSHM:
                        vs = await self._client.symbols.proc_pidfdinfo(
                            self.pid, fd.proc_fd, PROC_PIDFDPSHMINFO, vi_buf, vi_size
                        )
                        if not vs:
                            if await self._client.get_errno() == errno.EBADF:
                                continue
                            raise BadReturnValueError(
                                f"proc_pidinfo(PROC_PIDFDPSHMINFO) failed ({await self._client.get_last_error()})"
                            )

                        result.append(FdStruct(fd=fd, struct=pshm_fdinfo.parse(await vi_buf.peek(pshm_fdinfo.SIZE))))

            return result

    async def task_all_info(self) -> proc_taskallinfo:
        """Return the process's BSD and task info (`proc_taskallinfo`) via proc_pidinfo(PROC_PIDTASKALLINFO).

        ```python
        info = p.processes.get_by_basename("Finder").task_all_info()
        info.pbsd.pbi_name  # 'Finder'
        info.ptinfo.pti_threadnum
        ```
        """
        async with self._client.safe_malloc(proc_taskallinfo.SIZE) as pti:
            if not await self._client.symbols.proc_pidinfo(
                self.pid, PROC_PIDTASKALLINFO, 0, pti, proc_taskallinfo.SIZE
            ):
                raise BadReturnValueError("proc_pidinfo(PROC_PIDTASKALLINFO) failed")
            return await pti.parse(proc_taskallinfo)

    async def task_vm_info(self) -> task_vm_info_data_t:
        """get TASK_VM_INFO via task_info.

        ```python
        info = p.processes.get_by_basename("Finder").task_vm_info()
        info.phys_footprint, info.resident_size, info.region_count
        ```
        """
        async with (
            self._client.safe_malloc(task_vm_info_data_t.SIZE) as vm_info,
            self._client.safe_calloc(8) as count,
        ):
            await count.setindex(0, TASK_VM_INFO_COUNT)
            if await self._client.symbols.task_info(await type(self).task_read(self), TASK_VM_INFO, vm_info, count):
                raise BadReturnValueError("task_info(TASK_VM_INFO) failed")
            return await vm_info.parse(task_vm_info_data_t)

    async def backtraces(self) -> list[Backtrace]:
        """Collect backtraces for all threads in the process.

        ```python
        backtrace = p.processes.get_by_basename("Finder").backtraces()[0]
        backtrace.thread_id
        [frame.symbol_name for frame in backtrace.frames]  # ['mach_msg2_trap', ...]
        ```
        """
        result = []
        backtraces = await (await self._client.symbols.objc_getClass("VMUSampler")).objc_call(
            "sampleAllThreadsOfTask:", await type(self).task_read(self)
        )
        for i in range(await backtraces.objc_call("count")):
            bt = await backtraces.objc_call("objectAtIndex:", i)
            result.append(await Backtrace._from_backtrace(bt))
        return result

    @cached_async_method
    async def vmu_proc_info(self) -> DarwinSymbolT_co:
        """Return the VMUProcInfo object for this task.

        ```python
        info = p.processes.get_by_basename("Finder").vmu_proc_info()
        info.objc_call("arguments").py(list)
        ```
        """
        VMUProcInfo = await self._client.symbols.objc_getClass("VMUProcInfo")
        return await (await (VMUProcInfo).objc_call("alloc")).objc_call(
            "initWithTask:", await type(self).task_read(self)
        )

    async def vmu_region_identifier(self) -> DarwinSymbolT_co:
        """Return a new VMUVMRegionIdentifier object for this task.

        It snapshots the regions when it is created, so every call makes a new one (release it when done).

        ```python
        identifier = p.processes.get_by_basename("Finder").vmu_region_identifier()
        identifier.objc_call("regions").objc_call("count")
        identifier.objc_call("release")
        ```
        """

        VMUVMRegionIdentifier = await self._client.symbols.objc_getClass("VMUVMRegionIdentifier")
        return await (await (VMUVMRegionIdentifier).objc_call("alloc")).objc_call(
            "initWithTask:", await type(self).task_read(self)
        )

    @cached_async_method
    async def vmu_object_identifier(self) -> DarwinSymbolT_co:
        """Return the VMUObjectIdentifier object for this task.

        ```python
        identifier = p.processes.get_by_basename("Finder").vmu_object_identifier()
        identifier.objc_call("realizedClasses").objc_call("count")
        ```
        """
        VMUObjectIdentifier = await self._client.symbols.objc_getClass("VMUObjectIdentifier")
        return await (await (VMUObjectIdentifier).objc_call("alloc")).objc_call(
            "initWithTask:", await type(self).task_read(self)
        )

    @cached_async_method
    async def symbolicator(self) -> Symbolicator[DarwinSymbolT_co]:
        """Return a symbolicator for this task.

        ```python
        symbolicator = p.processes.get_by_basename("Finder").symbolicator()
        symbolicator.get_symbol_owner("libsystem_malloc.dylib").get_symbol_address("malloc")
        ```
        """
        symbolicator = await self._client.symbols.CSSymbolicatorCreateWithTask(
            await type(self).task_read(self), return_raw=True
        )
        return Symbolicator(self._client, self, symbolicator.x0, symbolicator.x1)

    @cached_async_method
    async def task_read(self) -> int:
        """Return the task read port for this process.

        ```python
        task = p.processes.get_by_basename("Finder").task_read()
        task  # a mach port name (int), valid inside the server process
        ```
        """
        self_task_port = await self._client.symbols.mach_task_self()

        if self.pid == await self._client.get_pid():
            return self_task_port

        async with self._client.safe_malloc(8) as p_task:
            ret = await self._client.symbols.task_read_for_pid(self_task_port, self.pid, p_task)
            if ret:
                raise BadReturnValueError("task_read_for_pid() failed")
            return (await p_task.getindex(0)).c_int64

    @cached_async_method
    async def task(self) -> int:
        """Return the full task port for this process.

        ```python
        proc = p.processes.get_by_pid(pid)
        p.symbols.task_suspend(proc.task())
        p.symbols.task_resume(proc.task())
        ```
        """
        self_task_port = await self._client.symbols.mach_task_self()

        if self.pid == await self._client.get_pid():
            return self_task_port

        async with self._client.safe_malloc(8) as p_task:
            if await self._client.symbols.task_for_pid(self_task_port, self.pid, p_task):
                raise BadReturnValueError("task_for_pid() failed")
            return (await p_task.getindex(0)).c_int64

    @cached_async_method
    async def path(self) -> str | None:
        """call proc_pidpath(filename, ...) at remote. review xnu header for more details.

        ```python
        p.processes.get_by_pid(1).path()  # '/sbin/launchd'
        ```
        """
        async with self._client.safe_malloc(MAXPATHLEN) as path:
            path_len = await self._client.symbols.proc_pidpath(self.pid, path, MAXPATHLEN)
            return (await path.peek(path_len)).decode() if path_len else None

    @cached_async_method
    async def basename(self) -> str | None:
        """Return the basename of the process path.

        ```python
        p.processes.get_by_pid(1).basename()  # 'launchd'
        ```
        """
        path = await type(self).path(self)
        return PurePath(path).name if path else None

    @cached_async_method
    async def _get_pbsd(self) -> proc_bsdinfo:
        return (await self.task_all_info()).pbsd

    async def name(self) -> str:
        """Return the process name from task info.

        ```python
        p.processes.get_by_pid(1).name()  # 'launchd'
        ```
        """
        return (await self._get_pbsd()).pbi_name

    async def bundle_id(self) -> str | None:
        """Return the process's code-signing identity via ``csops(CS_OPS_IDENTITY)``.

        For a signed app or daemon this is its bundle identifier (e.g. ``com.apple.CrashReporter``) -
        the domain its ``NSUserDefaults standardUserDefaults`` uses. None if the process is unsigned
        or has no identity. Works for daemons too, unlike ``SBSCopyDisplayIdentifierForProcessID``.

        ```python
        p.processes.get_by_basename("Finder").bundle_id()  # 'com.apple.finder'
        p.processes.get_by_basename("trustd").bundle_id()  # 'com.apple.trustd'
        ```
        """
        size = 1024
        async with self._client.safe_malloc(size) as buf:
            if await self._client.symbols.csops(self.pid, CS_OPS_IDENTITY, buf, size):
                return None
            # blob layout: uint32 type, uint32 length (big-endian), then the identity C-string
            identity = (await buf.peek(size))[8:].split(b"\x00", 1)[0]
        return identity.decode() if identity else None

    async def entitlements(self) -> dict:
        """Return the entitlements the kernel holds for the running process ({} if it has none).

        ```python
        entitlements = p.processes.get_by_basename("trustd").entitlements()
        entitlements["application-identifier"]  # 'com.apple.trustd'
        ```
        """
        size = _CS_BLOB_HEADER_SIZE
        while True:
            async with self._client.safe_calloc(size) as buf:
                if await self._client.symbols.csops(self.pid, CS_OPS_ENTITLEMENTS_BLOB, buf, size) == 0:
                    blob = await buf.peek(size)
                    break
                if await self._client.get_errno() != errno.ERANGE:
                    await self._client.raise_errno_exception(f"csops(CS_OPS_ENTITLEMENTS_BLOB) failed for {self.pid}")
                # on ERANGE the kernel fills just the header, carrying the size it needs
                size = struct.unpack(">I", await buf.peek(4, offset=4))[0]
        length = struct.unpack(">I", blob[4:_CS_BLOB_HEADER_SIZE])[0]
        return (
            plistlib.loads(blob[_CS_BLOB_HEADER_SIZE:length].rstrip(b"\x00")) if length > _CS_BLOB_HEADER_SIZE else {}
        )

    async def is_sandbox_enforced(self) -> bool:
        """Return whether the kernel enforces any sandbox profile on the process.

        This is true for a process under a system profile too, not only for a containerized one.

        ```python
        p.processes.get_by_basename("trustd").is_sandbox_enforced()  # True
        p.processes.get_by_basename("launchd").is_sandbox_enforced()  # False
        ```
        """
        ret = (await self._client.symbols.sandbox_check(self.pid, 0, SANDBOX_FILTER_NONE)).c_int32
        if ret < 0:
            await self._client.raise_errno_exception(f"sandbox_check({self.pid}) failed")
        return ret != 0

    async def sandbox_check(
        self, operation: str, filter_type: int = SANDBOX_FILTER_NONE, argument: str | None = None
    ) -> bool:
        """Return whether the process's sandbox allows `operation` (e.g. "file-read-data", "mach-lookup").

        `filter_type` is one of SANDBOX_FILTER_* and `argument` its value (a path, a mach service name).

        ```python
        proc = p.processes.get_by_basename("trustd")
        proc.sandbox_check("file-write-data", SANDBOX_FILTER_PATH, "/etc/passwd")  # False
        proc.sandbox_check("mach-lookup", SANDBOX_FILTER_GLOBAL_NAME, "com.apple.cfprefsd.daemon")  # True
        ```
        """
        args = [self.pid, operation, filter_type | SANDBOX_CHECK_NO_REPORT]
        if argument is not None:
            args.append(argument)
        ret = (await self._client.symbols.sandbox_check(*args, va_list_index=3)).c_int32
        if ret < 0:
            await self._client.raise_errno_exception(f"sandbox_check({self.pid}, {operation!r}) failed")
        return ret == 0

    async def rusage(self) -> rusage_info_v4:
        """Return the process resource usage (cpu time, footprint, disk io, wakeups) as rusage_info_v4.

        ```python
        usage = p.processes.get_by_basename("Finder").rusage()
        usage.ri_phys_footprint, usage.ri_user_time, usage.ri_system_time
        ```
        """
        async with self._client.safe_malloc(rusage_info_v4.SIZE) as buf:
            if await self._client.symbols.proc_pid_rusage(self.pid, RUSAGE_INFO_V4, buf):
                await self._client.raise_errno_exception(f"proc_pid_rusage({self.pid}) failed")
            return await buf.parse(rusage_info_v4)

    async def jetsam_info(self) -> memorystatus_priority_entry_t:
        """Return the process jetsam priority, memory limit (MB) and state.

        ```python
        info = p.processes.get_by_basename("Finder").jetsam_info()
        info.priority, info.limit, info.state
        ```
        """
        size = memorystatus_priority_entry_t.SIZE
        async with self._client.safe_malloc(size) as buf:
            if (
                await self._client.symbols.memorystatus_control(
                    MEMORYSTATUS_CMD_GET_PRIORITY_LIST, self.pid, 0, buf, size
                )
            ).c_int32 <= 0:
                await self._client.raise_errno_exception(f"memorystatus_control({self.pid}) failed")
            return await buf.parse(memorystatus_priority_entry_t)

    async def cwd(self) -> str:
        """Return the process current working directory.

        ```python
        p.processes.get_by_pid(1).cwd()  # '/'
        ```
        """
        size = proc_vnodepathinfo.SIZE
        async with self._client.safe_malloc(size) as buf:
            if await self._client.symbols.proc_pidinfo(self.pid, PROC_PIDVNODEPATHINFO, 0, buf, size) != size:
                await self._client.raise_errno_exception(f"proc_pidinfo(PROC_PIDVNODEPATHINFO) failed for {self.pid}")
            return (await buf.parse(proc_vnodepathinfo)).pvi_cdir.vip_path

    async def children(self) -> list[Self]:
        """Return the direct children of the process.

        ```python
        p.processes.get_by_pid(1).children()  # [<Process PID:...>, ...]
        ```
        """
        n = (await self._client.symbols.proc_listpids(PROC_PPID_ONLY, self.pid, 0, 0)).c_int32
        async with self._client.safe_malloc(max(n, 1)) as buf:
            n = (await self._client.symbols.proc_listpids(PROC_PPID_ONLY, self.pid, buf, n)).c_int32
            if n < 0:
                await self._client.raise_errno_exception(f"proc_listpids(PROC_PPID_ONLY, {self.pid}) failed")
            pids = struct.unpack(f"<{n // 4}I", await buf.peek(n // 4 * 4))
        return [type(self)(self._client, pid) for pid in pids if pid]

    async def priority(self) -> int:
        """Return the process scheduling priority (nice value).

        ```python
        p.processes.get_by_pid(1).priority()  # 0
        ```
        """
        await self._client.set_errno(0)
        ret = (await self._client.symbols.getpriority(PRIO_PROCESS, self.pid)).c_int32
        if ret == -1 and await self._client.get_errno():
            await self._client.raise_errno_exception(f"getpriority({self.pid}) failed")
        return ret

    async def set_priority(self, priority: int) -> None:
        """Set the process scheduling priority (nice value).

        ```python
        proc = p.processes.get_by_pid(pid)
        proc.set_priority(10)
        proc.priority()  # 10
        ```
        """
        if await self._client.symbols.setpriority(PRIO_PROCESS, self.pid, priority):
            await self._client.raise_errno_exception(f"setpriority({self.pid}, {priority}) failed")

    async def ppid(self) -> int:
        """Return the parent process id.

        ```python
        p.processes.get_by_basename("Finder").ppid()  # 1
        ```
        """
        return (await self._get_pbsd()).pbi_ppid

    async def uid(self) -> int:
        """Return the process user id.

        ```python
        p.processes.get_by_pid(1).uid()  # 0
        ```
        """
        return (await self._get_pbsd()).pbi_uid

    async def gid(self) -> int:
        """Return the process group id.

        ```python
        p.processes.get_by_pid(1).gid()  # 0
        ```
        """
        return (await self._get_pbsd()).pbi_gid

    async def ruid(self) -> int:
        """Return the real user id.

        ```python
        p.processes.get_by_pid(1).ruid()  # 0
        ```
        """
        return (await self._get_pbsd()).pbi_ruid

    async def rgid(self) -> int:
        """Return the real group id.

        ```python
        p.processes.get_by_pid(1).rgid()  # 0
        ```
        """
        return (await self._get_pbsd()).pbi_rgid

    _start_time: datetime | None = None

    async def start_time(self) -> datetime:
        """Return the process start time.

        ```python
        p.processes.get_by_basename("Finder").start_time()  # datetime.datetime(...)
        ```
        """
        if self._start_time is None:
            if self._client.arch != ARCH_ARM64:
                raise NotImplementedError("implemented only on ARCH_ARM64")
            val = await (await type(self).vmu_proc_info(self)).objc_call_raw("startTime")
            tv_sec = val.x0
            tv_nsec = val.x1
            self._start_time = datetime.fromtimestamp(tv_sec + (tv_nsec / (10**9)))

        return self._start_time

    async def parent(self) -> Self:
        """Return a Process wrapper for the parent pid.

        ```python
        p.processes.get_by_basename("Finder").parent().pid  # 1
        ```
        """
        return type(self)(self._client, await type(self).ppid(self))

    async def environ(self) -> dict[str, str]:
        """Return the process environment as a ``KEY -> VALUE`` mapping.

        ```python
        p.processes.get_by_basename("Finder").environ()["HOME"]  # '/Users/...'
        ```
        """
        entries = await (await (await type(self).vmu_proc_info(self)).objc_call("envVars")).py(list)
        return dict(entry.partition("=")[::2] for entry in entries)

    async def arguments(self) -> list[str]:
        """Return the process argument list (without the executable, argv[0]).

        ```python
        result = p.spawn(["/bin/sleep", "60"], stdin="", stdout=None, background=True)
        p.processes.get_by_pid(result.pid).arguments()  # ['60']
        ```
        """
        return await (await (await type(self).vmu_proc_info(self)).objc_call("arguments")).py(list)

    async def raw_procargs2(self) -> bytes:
        r"""Return the raw PROCARGS2 sysctl buffer.

        ```python
        p.processes.get_by_basename("Finder").raw_procargs2()[:4]  # b'\x01\x00\x00\x00', argc
        ```
        """
        return await self._client.sysctl.get(CTL.KERN, KERN.PROCARGS2, self.pid)

    async def procargs2(self) -> procargs2_t:
        """Parse and return the PROCARGS2 buffer.

        ```python
        args = p.processes.get_by_basename("Finder").procargs2()
        args.argc, args.executable  # (1, '/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder')
        ```
        """
        return parse_procargs2(await type(self).raw_procargs2(self))

    def preferences(
        self, application_id: str | None = None, *, any_user: bool = False
    ) -> "ProcessPreferences[DarwinSymbolT_co]":
        """Read/write a preference domain as *this* process resolves it (container, uid).

        With no ``application_id`` this is the process's own bundle-id domain - the
        ``standardUserDefaults`` domain. See ``ProcessPreferences``.

        ```python
        proc = p.processes.get_by_basename("Finder")
        proc.preferences().get_dict()  # the com.apple.finder domain, as a dict
        proc.preferences("com.apple.dock").get_dict()
        ```
        """
        return ProcessPreferences(self, application_id, any_user=any_user)

    async def get_regions(self) -> list[Region[DarwinSymbolT_co]]:
        r"""Return the list of VM regions for the process.

        ```python
        region = p.processes.get_by_basename("Finder").get_regions()[0]
        region.region_type, region.protection, region.protection_max  # ('__TEXT', 'r-x', 'r-x')
        region.start.peek(4)  # b'\xcf\xfa\xed\xfe'
        ```
        """
        result: list[Region[DarwinSymbolT_co]] = []

        # remove the '()' wrapping the list:
        #   (
        #       "item1",
        #       "item2",
        #   )
        identifier = await self.vmu_region_identifier()
        try:
            regions_sym = await identifier.objc_call("regions")
            buf = cast(str, await type(regions_sym).cfdesc(regions_sym)).split("\n")[1:-1]
        finally:
            await identifier.objc_call("release")

        for line in buf:
            # remove line prefix and suffix and split into words
            line = line[_CF_STRING_ARRAY_PREFIX_LEN:-_CF_STRING_ARRAY_SUFFIX_LEN].split()
            i = 0

            region_type = line[i]
            i += 1

            while "-" not in line[i]:
                # skip till address range
                i += 1

            address_range = line[i]
            i += 1
            if not address_range.startswith("0x"):
                continue
            start, end = address_range.split("-")

            start = int(start, 16)
            end = int(end, 16)
            vsize = None
            if "V=" in line[i]:
                vsize = line[i].split("V=", 1)[1].split("]", 1)[0]

            while "/" not in line[i]:
                i += 1

            protection = line[i].split("/")
            i += 1

            region_detail = None
            if len(line) >= i + 1:
                region_detail = line[i]

            result.append(
                Region(
                    region_type=region_type,
                    start=self.get_process_symbol(start),
                    end=end,
                    vsize=vsize,
                    protection=protection[0],
                    protection_max=protection[1],
                    region_detail=region_detail,
                )
            )

        return result

    async def regions(self) -> list[Region[DarwinSymbolT_co]]:
        r"""Return the list of VM regions for the process.

        ```python
        region = p.processes.get_by_basename("Finder").regions()[0]
        region.region_type, region.protection, region.protection_max  # ('__TEXT', 'r-x', 'r-x')
        region.start.peek(4)  # b'\xcf\xfa\xed\xfe'
        ```
        """
        return await self.get_regions()

    async def cdhash(self) -> bytes:
        """Return the code directory hash for the process.

        ```python
        p.processes.get_by_basename("Finder").cdhash().hex()  # 40 hex digits
        ```
        """
        async with self._client.safe_malloc(CDHASH_SIZE) as cdhash:
            # by reversing online-auth-agent
            if await self._client.symbols.csops(self.pid, 5, cdhash, CDHASH_SIZE) != 0:
                raise BadReturnValueError(f"failed to get cdhash for {self.pid}")
            return await cdhash.peek(CDHASH_SIZE)

    def get_process_symbol(self, address: int) -> ProcessSymbol[DarwinSymbolT_co]:
        """Create a process symbol for the given address.

        ```python
        proc = p.processes.get_by_basename("Finder")
        symbol = proc.get_process_symbol(proc.images()[0].address + 0x10)
        symbol.peek(4)
        ```
        """
        return ProcessSymbol(address, self)

    async def vm_allocate(self, size: int) -> ProcessSymbol[DarwinSymbolT_co]:
        r"""Allocate memory in the target task and return its address.

        ```python
        proc = p.processes.get_by_pid(pid)
        buf = proc.vm_allocate(0x1000)
        buf.poke(b"hello\x00")
        buf.peek_str()  # 'hello'
        ```
        """
        async with self._client.safe_malloc(8) as out_address:
            if await self._client.symbols.vm_allocate(
                await type(self).task(self), out_address, size, VM_FLAGS_ANYWHERE
            ):
                raise BadReturnValueError("vm_allocate() failed")
            return self.get_process_symbol(await out_address.getindex(0))

    async def search(self, pattern: bytes) -> list[ProcessSymbol[DarwinSymbolT_co]]:
        """Return every address `pattern` appears at in the readable memory of the process.

        ```python
        proc = p.processes.get_by_pid(pid)
        buf = proc.vm_allocate(0x1000)
        buf.poke(b"rpcclient-needle")
        proc.search(b"rpcclient-needle") == [buf]  # True
        ```
        """
        task = await type(self).task_read(self)
        self_task = await self._client.symbols.mach_task_self()
        result = []
        async with self._client.safe_malloc(8) as p_data, self._client.safe_malloc(8) as p_size:
            for region in await self.regions():
                if not region.protection.startswith("r"):
                    continue
                # map the region into the server and memmem() it there, instead of pulling it all over
                if await self._client.symbols.mach_vm_read(task, region.start, region.size, p_data, p_size):
                    continue
                data = int(await p_data.getindex(0))
                try:
                    offset = 0
                    while hit := int(
                        await self._client.symbols.memmem(data + offset, region.size - offset, pattern, len(pattern))
                    ):
                        result.append(self.get_process_symbol(region.start + hit - data))
                        offset = hit - data + 1
                finally:
                    await self._client.symbols.vm_deallocate(self_task, data, region.size)
        return result

    async def dump_app(self, output_dir: str | PurePath, chunk_size: int = CHUNK_SIZE) -> None:
        """Dump every Mach-O image of the app bundle into the local `output_dir`, decrypted.

        An image that is not encrypted (it has no LC_ENCRYPTION_INFO command) is copied as is.

        Based on:
        https://github.com/AloneMonkey/frida-ios-dump/blob/master/dump.js

        ```python
        proc = p.processes.launch("com.example.app")
        proc.dump_app("~/dumps/example")
        ```
        """
        for image in await type(self).app_images(self):
            relative_name = image.path.split(APP_SUFFIX, 1)[1]
            output_file = Path(output_dir).expanduser() / relative_name
            output_file.parent.mkdir(exist_ok=True, parents=True)
            logger.debug(f"dumping: {output_file}")

            with open(output_file, "wb") as output_file:
                # Symbol reads are async, so fetch the header + load commands first and parse locally.
                # Offsets captured by `Tell` are then relative to the image start.
                header = await image.address.peek(MACH_HEADER_64_SIZE)
                sizeofcmds = mach_header_t.parse(header).sizeofcmds
                macho_in_memory = parse_mach_header(await image.address.peek(MACH_HEADER_64_SIZE + sizeofcmds))

                async with await self._client.fs.open(image.path, "r") as fat_file:
                    # locating the correct MachO offset within the FAT image (if FAT)
                    (magic_in_fs,) = struct.unpack("<I", await fat_file.read(4))
                    await fat_file.seek(0, SEEK_SET)
                    if magic_in_fs in (FAT_CIGAM, FAT_MAGIC):
                        nfat_arch = (await fat_file.parse(fat_header)).nfat_arch
                        await fat_file.seek(0, SEEK_SET)
                        parsed_fat = parse_fat_header(await fat_file.read(fat_header.SIZE + nfat_arch * fat_arch.SIZE))
                        for arch in parsed_fat.archs:
                            if (
                                arch.cputype == macho_in_memory.cputype
                                and arch.cpusubtype == macho_in_memory.cpusubtype
                            ):
                                # correct MachO offset found
                                file_offset = arch.offset
                                break
                        else:
                            raise RuntimeError("Failed to find file offset.")

                        await fat_file.seek(file_offset, SEEK_SET)

                    # perform actual MachO dump
                    output_file.seek(0, SEEK_SET)
                    while True:
                        chunk = await fat_file.read(chunk_size)
                        if len(chunk) == 0:
                            break
                        output_file.write(chunk)

                    # if image is encrypted, patch its encryption loader command (an image without one is dumped as is)
                    for load_command in macho_in_memory.load_commands:
                        if load_command.cmd in (
                            LOAD_COMMAND_TYPE.LC_ENCRYPTION_INFO_64,
                            LOAD_COMMAND_TYPE.LC_ENCRYPTION_INFO,
                        ):
                            crypt_offset = load_command.data.cryptoff
                            # cryptid follows cryptoff and cryptsize in both command variants
                            output_file.seek(load_command.data_offset + 8, SEEK_SET)
                            output_file.write(b"\x00" * 4)  # cryptid = 0
                            output_file.seek(crypt_offset, SEEK_SET)
                            output_file.flush()
                            output_file.write(await image.address.peek(load_command.data.cryptsize, crypt_offset))
                            break

    async def get_mach_ports(
        self, include_thread_info: bool = False, resolve_kobjects: bool = False
    ) -> AsyncGenerator[MachPortInfo]:
        """Enumerate this process's own mach ports, with rights, kobject type and exception handlers.

        ```python
        proc = p.processes.get_by_basename("Finder")
        async for port in proc.get_mach_ports(resolve_kobjects=True):
            print(hex(port.name), port.rights, port.kobject.type if port.kobject else None)
        ```

        :param include_thread_info: also collect this task's thread ids.
        :param resolve_kobjects: resolve each port's kernel-object type (IKOT_*); one extra RPC per
            port, so it is off by default (``MachPortInfo.kobject`` stays ``None`` when disabled).
        """
        async for port in self._client.processes.get_pid_mach_ports(
            self.pid, include_thread_info=include_thread_info, resolve_kobjects=resolve_kobjects
        ):
            yield port

    async def get_mach_port_cross_ref_info(self) -> list[MachPortCrossRefInfo]:
        """Get all allocated mach ports and cross-refs to get the recv right owner

        ```python
        proc = p.processes.get_by_basename("Finder")
        for ref in proc.get_mach_port_cross_ref_info():
            print(hex(ref.name), ref.rights, ref.recv_right_pid, ref.recv_right_proc_name)
        ```
        """
        own_ports: list[MachPortInfo] = []
        cross_refs_info: dict[int, list[MachPortInfo]] = {}
        async for port in self._client.processes.get_mach_ports():
            if port.pid == self.pid:
                own_ports.append(port)
            if port.ipc_object not in cross_refs_info:
                cross_refs_info[port.ipc_object] = []
            cross_refs_info[port.ipc_object].append(port)

        return [
            MachPortCrossRefInfo(
                name=port.name,
                ipc_object=port.ipc_object,
                rights=port.rights,
                recv_right_pid=cross_ref_port_info.pid,
                recv_right_proc_name=cross_ref_port_info.proc_name,
            )
            for port in own_ports
            for cross_ref_port_info in cross_refs_info[port.ipc_object]
            if cross_ref_port_info.has_recv_right
        ]

    async def get_memgraph_snapshot(self) -> bytes:
        """Return a memory graph snapshot as plist bytes.

        ```python
        snapshot = p.processes.get_by_pid(pid).get_memgraph_snapshot()
        snapshot[:8]  # b'bplist00'
        ```
        """
        scanner = None
        try:
            # first attempt via new API
            scanner = await (await self._client.symbols.objc_getClass("VMUProcessObjectGraph")).objc_call(
                "createWithTask:", await type(self).task_read(self)
            )
            snapshot_graph = await (await scanner.objc_call("plistRepresentationWithOptions:", 0)).py(bytes)
        except UnrecognizedSelectorError:
            # if failed, attempt with old API
            scanner = await (
                await (await self._client.symbols.objc_getClass("VMUTaskMemoryScanner")).objc_call("alloc")
            ).objc_call("initWithTask:", await type(self).task_read(self))
            await scanner.objc_call("addRootNodesFromTask")
            await scanner.objc_call("addMallocNodesFromTask")
            snapshot_graph = await (
                await (await scanner.objc_call("processSnapshotGraph")).objc_call("plistRepresentationWithOptions:", 0)
            ).py(bytes)
        finally:
            if scanner is not None:
                # free object scanner so process can resume
                await scanner.objc_call("release")
        return snapshot_graph

    def __repr__(self) -> str:
        """Return a debug representation of the process."""
        path = getattr(self, "_path", "<not cached yet>")

        return f"<{self.__class__.__name__} PID:{self.pid} PATH:{path}>"


class DarwinProcesses(Processes["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    """manage processes"""

    def __init__(self, client: "DarwinClient[DarwinSymbolT_co]") -> None:
        """Initialize the Darwin process subsystem."""
        super().__init__(client)
        client.load_framework_lazy("Symbolication")

    _self_process: Process[DarwinSymbolT_co] | None = None

    async def get_self(self) -> Process[DarwinSymbolT_co]:
        """get self process

        ```python
        proc = p.processes.get_self()
        proc.pid == p.get_pid()  # True
        ```
        """
        if self._self_process is None:
            self._self_process = Process(self._client, await self._client.get_pid())

        return self._self_process

    async def get_by_pid(self, pid: int) -> Process[DarwinSymbolT_co]:
        """get process object by pid

        ```python
        p.processes.get_by_pid(1).path()  # '/sbin/launchd'
        p.processes.get_by_pid(99999999)  # raises ArgumentError
        ```
        """
        proc_list = await self.list()
        for p in proc_list:
            if p.pid == pid:
                return p
        raise ArgumentError(f"failed to locate process with pid: {pid}")

    async def get_by_basename(self, name: str) -> Process[DarwinSymbolT_co]:
        """get process object by basename

        ```python
        p.processes.get_by_basename("launchd").pid  # 1
        ```
        """
        proc_list = await self.list()
        for p in proc_list:
            if await type(p).basename(p) == name:
                return p
        raise ArgumentError(f"failed to locate process with name: {name}")

    async def get_by_name(self, name: str) -> Process[DarwinSymbolT_co]:
        """get process object by name

        ```python
        p.processes.get_by_name("launchd").pid  # 1
        ```
        """
        proc_list = await self.list()
        for p in proc_list:
            if await type(p).name(p) == name:
                return p
        raise ArgumentError(f"failed to locate process with name: {name}")

    async def grep(self, name: str) -> list[Process[DarwinSymbolT_co]]:
        """get process list by basename filter

        ```python
        [proc.basename() for proc in p.processes.grep("Finder")]  # ['Finder']
        ```
        """
        result = []
        proc_list = await self.list()
        for p in proc_list:
            basename = await type(p).basename(p)
            if basename and name in basename:
                result.append(p)
        return result

    async def get_processes_by_listening_port(self, port: int) -> list[Process[DarwinSymbolT_co]]:
        """get a process object listening on the specified port

        ```python
        [proc.basename() for proc in p.processes.get_processes_by_listening_port(5910)]  # ['rpcserver_macosx']
        ```
        """
        listening_processes = []
        for process in await self.list():
            try:
                fds = await type(process).fds(process)
            except BadReturnValueError:
                # it's possible to get error if new processes have since died or the rpcserver
                # doesn't have the required permissions to access all the processes
                continue

            for fd in fds:
                if (isinstance(fd, (Ipv4SocketFd, Ipv6SocketFd))) and fd.local_port == port and fd.remote_port == 0:
                    listening_processes.append(process)
        return listening_processes

    async def lsof(self) -> dict[int, list[Fd]]:
        """get dictionary of pid to its opened fds

        ```python
        fds = p.processes.lsof()  # {pid: [FileFd(...), Ipv6TcpFd(...), ...], ...}
        fds[p.get_pid()]
        ```
        """
        result = {}
        for process in await self.list():
            try:
                fds = await type(process).fds(process)
            except BadReturnValueError:
                # it's possible to get error if new processes have since died or the rpcserver
                # doesn't have the required permissions to access all the processes
                continue

            result[process.pid] = fds
        return result

    async def fuser(self, path: str | PurePath) -> list[Process[DarwinSymbolT_co]]:
        """get a list of all processes have an open hande to the specified path

        ```python
        [proc.pid for proc in p.processes.fuser("/dev/null")]
        ```
        """
        result = []
        proc_list = await self.list()
        for process in proc_list:
            try:
                fds = await type(process).fds(process)
            except BadReturnValueError:
                # it's possible to get error if new processes have since died or the rpcserver
                # doesn't have the required permissions to access all the processes
                continue

            for fd in fds:
                if isinstance(fd, FileFd) and (str(Path(fd.path).absolute()) == str(Path(path).absolute())):
                    result.append(process)

        return result

    async def list(self) -> list[Process[DarwinSymbolT_co]]:
        """list all currently running processes

        ```python
        processes = p.processes.list()
        [proc.pid for proc in processes]
        ```
        """
        n = await self._client.symbols.proc_listallpids(0, 0)
        pid_buf_size = 4 * n
        async with self._client.safe_malloc(pid_buf_size) as pid_buf:
            pid_buf.item_size = 4
            n = await self._client.symbols.proc_listallpids(pid_buf, pid_buf_size)

            result = []
            for i in range(n):
                pid = int(await pid_buf.getindex(i))
                result.append(Process(self._client, pid))
            return result

    async def disable_watchdog(self) -> None:
        """Continuously kill watchdogd to keep it disabled.

        ```python
        p.processes.disable_watchdog()  # never returns: kills watchdogd once a second until interrupted
        ```
        """
        while True:
            with contextlib.suppress(ArgumentError):
                await (await self.get_by_basename("watchdogd")).kill(SIGKILL)

            await asyncio.sleep(1)

    async def get_mach_ports(
        self, include_thread_info: bool = False, resolve_kobjects: bool = False
    ) -> AsyncGenerator[MachPortInfo]:
        """Enumerate all mach ports (heavily inspired by lsmp).

        ```python
        async for port in p.processes.get_mach_ports():
            print(port.pid, port.proc_name, hex(port.name), port.rights)
        ```

        :param include_thread_info: also collect each task's thread ids (costs extra RPCs per thread).
        :param resolve_kobjects: resolve every port's kernel-object type (IKOT_*, e.g. TASK_CONTROL /
            THREAD / HOST / CLOCK / IOKIT_CONNECT). This issues one extra RPC per port, so it is off
            by default; when disabled ``MachPortInfo.kobject`` stays ``None``.
        """
        mach_task_self = await self._client.symbols.mach_task_self()
        for task in await self._list_task_read_ports(mach_task_self):
            async for port in self._dump_task_ipc_space(mach_task_self, task, include_thread_info, resolve_kobjects):
                yield port

    async def get_pid_mach_ports(
        self, pid: int, include_thread_info: bool = False, resolve_kobjects: bool = False
    ) -> AsyncGenerator[MachPortInfo]:
        """Enumerate the mach ports of a single task, addressed by pid.

        Unlike :meth:`get_mach_ports` this reads only the target's own IPC space (no processor-set
        walk), so it needs privilege only to read that one task. See :meth:`get_mach_ports` for the
        meaning of ``include_thread_info`` / ``resolve_kobjects``.

        ```python
        async for port in p.processes.get_pid_mach_ports(1, resolve_kobjects=True):
            print(hex(port.name), port.rights, port.kobject)
        ```
        """
        mach_task_self = await self._client.symbols.mach_task_self()
        async with self._client.safe_malloc(8) as p_task:
            if await self._client.symbols.task_read_for_pid(mach_task_self, pid, p_task) != 0:
                raise BadReturnValueError(f"task_read_for_pid({pid}) failed")
            task = int(await p_task.getindex(0))
        async for port in self._dump_task_ipc_space(mach_task_self, task, include_thread_info, resolve_kobjects):
            yield port

    async def _list_task_read_ports(self, mach_task_self: int) -> Sequence[int]:
        """Return the task read ports to enumerate: every task when privileged, else just our own."""
        if await self._client.symbols.getuid() != 0:
            logger.warning("should run as root for best output (cross-ref to other tasks' ports)")
            async with self._client.safe_malloc(8) as p_task:
                if await self._client.symbols.task_read_for_pid(mach_task_self, (await self.get_self()).pid, p_task):
                    raise BadReturnValueError("task_read_for_pid() failed")
                return [int(await p_task.getindex(0))]

        # privileged: convert the processor set to the full list of task read ports so ports held in
        # other tasks can be cross-referenced
        async with (
            self._client.safe_malloc(8) as p_psets,
            self._client.safe_malloc(8) as p_pset_count,
            self._client.safe_malloc(8) as p_pset_priv,
            self._client.safe_malloc(8) as p_tasks,
            self._client.safe_malloc(8) as p_task_count,
        ):
            host = await self._client.symbols.mach_host_self()
            if await self._client.symbols.host_processor_sets(host, p_psets, p_pset_count) != 0:
                raise BadReturnValueError("host_processor_sets() failed")
            if await p_pset_count.getindex(0) != 1:
                raise BadReturnValueError("Assertion Failure: pset count greater than one")
            if await self._client.symbols.host_processor_set_priv(host, await p_psets.getindex(0, 0), p_pset_priv) != 0:
                raise BadReturnValueError("host_processor_set_priv() failed")

            await self._client.symbols.mach_port_deallocate(mach_task_self, await p_psets.getindex(0, 0))
            await self._client.symbols.vm_deallocate(
                mach_task_self, await p_psets.getindex(0), await p_pset_count.getindex(0) * 4
            )

            if (
                await self._client.symbols.processor_set_tasks_with_flavor(
                    await p_pset_priv.getindex(0), TASK_FLAVOR_READ, p_tasks, p_task_count
                )
                != 0
            ):
                raise BadReturnValueError("processor_set_tasks_with_flavor() failed")
            await self._client.symbols.vm_deallocate(mach_task_self, await p_pset_priv.getindex(0))

            task_count = int(await p_task_count.getindex(0))
            tasks_ptr = await p_tasks.getindex(0)
            tasks = list(struct.unpack(f"<{task_count}I", await tasks_ptr.peek(task_count * 4))) if task_count else []
            await self._client.symbols.vm_deallocate(mach_task_self, tasks_ptr, task_count * 4)

        # move our own task to the end so its (self-referential) ports come last, matching lsmp
        for i, task in enumerate(tasks):
            if await self._client.symbols.mach_task_is_self(task):
                tasks[i], tasks[-1] = tasks[-1], tasks[i]
                break
        return tasks

    async def _dump_task_ipc_space(
        self, mach_task_self: int, task: int, include_thread_info: bool, resolve_kobjects: bool
    ) -> AsyncGenerator[MachPortInfo]:
        """Yield a ``MachPortInfo`` for every named right in a single task's IPC space.

        If the task dies mid-enumeration one of the mach calls fails; we log and stop for that task
        (its port is now dead) instead of aborting the whole walk. The task read port is always
        released via the ``finally``, so repeated calls don't leak a port per task.
        """
        try:
            pid = await self._pid_for_task(task)

            exception_ports = await self._read_exception_ports(self._client.symbols.task_get_exception_ports_info, task)
            if exception_ports is None:
                logger.debug("skipping pid %s: task_get_exception_ports_info() failed (task likely died)", pid)
                return

            thread_info = None
            if include_thread_info:
                thread_info = await self._collect_thread_info(mach_task_self, task, exception_ports)
                if thread_info is None:
                    logger.debug("skipping pid %s: task_threads() failed (task likely died)", pid)
                    return

            entries = await self._read_port_space(mach_task_self, task)
            if entries is None:
                logger.debug("skipping pid %s: mach_port_space_info() failed (task likely died)", pid)
                return

            proc_name = await self._task_proc_name(pid)
            for entry in entries:
                port = await self._classify_port_entry(
                    task, pid, entry, proc_name, thread_info, exception_ports, resolve_kobjects
                )
                if port is not None:
                    yield port
        finally:
            await self._client.symbols.mach_port_deallocate(mach_task_self, task)

    async def _pid_for_task(self, task: int) -> int:
        """Resolve the pid owning a task port."""
        async with self._client.safe_malloc(4) as p_pid:
            p_pid.item_size = 4
            await self._client.symbols.pid_for_task(task, p_pid)
            return int((await p_pid.getindex(0)).c_uint32)

    async def _task_proc_name(self, pid: int) -> str | None:
        """Return the executable name for a pid, or None if it can't be resolved."""
        async with self._client.safe_malloc(100) as proc_name:
            if await self._client.symbols.proc_name(pid, proc_name, 100) == 0:
                return None
            return await proc_name.peek_str()

    async def _read_exception_ports(self, getter, port: int) -> dict[int, MachPortExceptionInfo] | None:
        """Read the exception handler ports of a task or thread via ``getter`` (the ``*_info`` variant).

        Returns a map of ``ipc_object`` -> :class:`MachPortExceptionInfo` so port-table entries can be
        matched to the handler they implement. Returns None if the call fails (port likely died).
        """
        async with (
            self._client.safe_malloc(4) as p_count,
            self._client.safe_malloc(ipc_info_port_t.SIZE * EXC_TYPES_COUNT) as ports_info,
            self._client.safe_malloc(4 * EXC_TYPES_COUNT) as masks,
            self._client.safe_malloc(4 * EXC_TYPES_COUNT) as behaviors,
            self._client.safe_malloc(4 * EXC_TYPES_COUNT) as flavors,
        ):
            p_count.item_size = 4
            if await getter(port, EXC_MASK_ALL, masks, p_count, ports_info, behaviors, flavors) != 0:
                return None

            count = int((await p_count.getindex(0)).c_uint32)
            if not count:
                return {}
            mask_vals = struct.unpack(f"<{count}I", await masks.peek(4 * count))
            behavior_vals = struct.unpack(f"<{count}I", await behaviors.peek(4 * count))
            flavor_vals = struct.unpack(f"<{count}I", await flavors.peek(4 * count))
            port_infos = Array(ipc_info_port_t, count).parse(await ports_info.peek(count * ipc_info_port_t.SIZE))

            result: dict[int, MachPortExceptionInfo] = {}
            for i in range(count):
                obj = port_infos[i].iip_port_object
                if not obj:
                    continue  # no handler registered for this exception slot
                result[obj] = MachPortExceptionInfo(
                    masks=exc_mask_names(mask_vals[i]), behavior=behavior_vals[i], flavor=flavor_vals[i]
                )
            return result

    async def _collect_thread_info(
        self, mach_task_self: int, task: int, exception_ports: dict[int, MachPortExceptionInfo]
    ) -> MachPortThreadInfo | None:
        """Collect a task's thread ids and fold each thread's exception handlers into ``exception_ports``."""
        async with (
            self._client.safe_malloc(8) as p_thread_ports,
            self._client.safe_malloc(4) as p_thread_count,
        ):
            p_thread_count.item_size = 4
            if await self._client.symbols.task_threads(task, p_thread_ports, p_thread_count) != 0:
                return None
            thread_count = int((await p_thread_count.getindex(0)).c_uint32)
            thread_ports = (
                struct.unpack(f"<{thread_count}I", await (await p_thread_ports.getindex(0)).peek(4 * thread_count))
                if thread_count
                else ()
            )

        thread_ids = []
        for thread_port in thread_ports:
            thread_exceptions = await self._read_exception_ports(
                self._client.symbols.thread_get_exception_ports_info, thread_port
            )
            for obj, info in (thread_exceptions or {}).items():
                exception_ports.setdefault(obj, info)

            thread_id = await self._resolve_thread_id(mach_task_self, thread_port)
            if thread_id is not None:
                thread_ids.append(thread_id)
            await self._client.symbols.mach_port_deallocate(mach_task_self, thread_port)
        return MachPortThreadInfo(thread_ids=thread_ids)

    async def _resolve_thread_id(self, mach_task_self: int, thread_port: int) -> int | None:
        """Resolve the kernel thread id behind a thread port, or None if unavailable."""
        async with (
            self._client.safe_malloc(4) as p_kotype,
            self._client.safe_malloc(4) as p_kobject,
            self._client.safe_malloc(thread_identifier_info.SIZE) as th_info,
            self._client.safe_malloc(4) as p_info_count,
        ):
            p_kotype.item_size = 4
            p_info_count.item_size = 4
            await p_info_count.setindex(0, THREAD_IDENTIFIER_INFO_COUNT)
            if (
                await self._client.symbols.mach_port_kernel_object(mach_task_self, thread_port, p_kotype, p_kobject)
                == 0
                and await self._client.symbols.thread_info(thread_port, THREAD_IDENTIFIER_INFO, th_info, p_info_count)
                == 0
            ):
                return (await th_info.parse(thread_identifier_info)).thread_id
        return None

    async def _read_port_space(self, mach_task_self: int, task: int) -> Sequence | None:
        """Parse a task's IPC name table, freeing the kernel-allocated arrays. None if the task died."""
        async with (
            self._client.safe_malloc(200) as space_info,
            self._client.safe_malloc(8) as p_table,
            self._client.safe_malloc(4) as p_table_count,
            self._client.safe_malloc(8) as p_tree,
            self._client.safe_malloc(4) as p_tree_count,
        ):
            p_table_count.item_size = 4
            p_tree_count.item_size = 4
            if (
                await self._client.symbols.mach_port_space_info(
                    task, space_info, p_table, p_table_count, p_tree, p_tree_count
                )
                != 0
            ):
                return None

            table_count = int((await p_table_count.getindex(0)).c_uint32)
            table_ptr = await p_table.getindex(0)
            entries = Array(ipc_info_name_t, table_count).parse(
                await table_ptr.peek(table_count * ipc_info_name_t.SIZE)
            )
            if table_ptr:
                await self._client.symbols.vm_deallocate(mach_task_self, table_ptr, table_count * ipc_info_name_t.SIZE)

            tree_ptr = await p_tree.getindex(0)
            tree_count = int((await p_tree_count.getindex(0)).c_uint32)
            if tree_ptr and tree_count:
                await self._client.symbols.vm_deallocate(mach_task_self, tree_ptr, tree_count * ipc_info_name_t.SIZE)
            return entries

    async def _classify_port_entry(
        self,
        task: int,
        pid: int,
        entry,
        proc_name: str | None,
        thread_info: MachPortThreadInfo | None,
        exception_ports: dict[int, MachPortExceptionInfo],
        resolve_kobjects: bool,
    ) -> MachPortInfo | None:
        """Turn one raw IPC table entry into a :class:`MachPortInfo`, or None for slots to skip."""
        if entry.iin_type & MACH_PORT_TYPE_ALL_RIGHTS == 0:
            return None  # empty table slot
        if entry.iin_type == MACH_PORT_TYPE_PORT_SET:
            return None

        rights = []
        if entry.iin_type & MACH_PORT_TYPE_SEND:
            rights.append("send")
        dead = bool(entry.iin_type & MACH_PORT_TYPE_DNREQUEST)
        if entry.iin_type & MACH_PORT_TYPE_RECEIVE:
            rights.append("recv")
        elif entry.iin_type == MACH_PORT_TYPE_DEAD_NAME:
            return None
        if entry.iin_type & MACH_PORT_TYPE_SEND_ONCE:
            rights.append("send-once")

        kobject = await self._resolve_kobject(task, entry.iin_name) if resolve_kobjects else None
        return MachPortInfo(
            task=task,
            pid=pid,
            name=entry.iin_name,
            rights=rights,
            ipc_object=entry.iin_object,
            dead=dead,
            proc_name=proc_name,
            thread_info=thread_info,
            kobject=kobject,
            exception=exception_ports.get(entry.iin_object),
        )

    async def _resolve_kobject(self, task: int, name: int) -> MachPortKobjectInfo | None:
        """Resolve the kernel-object identity (IKOT_*) a port names, or None if it isn't one.

        Regular (non-kernel) ports report ``IKOT_NONE``; ports the kernel declines to disclose report
        the all-ones sentinel. Both mean "not an identifiable kernel object", so both yield None.
        """
        async with (
            self._client.safe_calloc(4) as p_kotype,
            self._client.safe_calloc(4) as p_kobject,
        ):
            p_kotype.item_size = 4
            p_kobject.item_size = 4
            if await self._client.symbols.mach_port_kernel_object(task, name, p_kotype, p_kobject) != 0:
                return None
            kotype = int((await p_kotype.getindex(0)).c_uint32)
            if kotype in (IKOT_NONE, _IKOT_UNDISCLOSED):
                return None
            addr = int((await p_kobject.getindex(0)).c_uint32)
            return MachPortKobjectInfo(type_id=kotype, type=ikot_name(kotype), addr=addr)
