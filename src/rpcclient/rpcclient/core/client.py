import abc
import asyncio
import ctypes
import dataclasses
import logging
import os
import struct
import sys
from collections.abc import AsyncGenerator, Callable, Coroutine, Iterable
from contextlib import asynccontextmanager
from enum import Enum, auto
from functools import cached_property, wraps
from pathlib import Path, PurePath
from select import select
from typing import (
    IO,
    Any,
    ClassVar,
    Concatenate,
    Generic,
    Literal,
    NamedTuple,
    ParamSpec,
    TextIO,
    TypeAlias,
    TypeVar,
    cast,
)
from typing_extensions import Buffer, Self, assert_never

from google.protobuf.message import Message

from rpcclient.clients.darwin.consts import BLOCK_IS_GLOBAL
from rpcclient.core.capture_fd import CaptureFD
from rpcclient.core.structs.consts import (
    EAGAIN,
    ECONNREFUSED,
    EEXIST,
    EISDIR,
    ENOENT,
    ENOTDIR,
    ENOTEMPTY,
    EPERM,
    EPIPE,
    RTLD_NEXT,
)
from rpcclient.core.structs.generic import block_descriptor, block_literal
from rpcclient.core.subsystems.decorator import subsystem
from rpcclient.core.subsystems.fs import Fs
from rpcclient.core.subsystems.network import Network
from rpcclient.core.subsystems.processes import Processes
from rpcclient.core.subsystems.sysctl import Sysctl
from rpcclient.core.subsystems.webdav import WebDav
from rpcclient.core.symbol import Symbol
from rpcclient.core.symbols_jar import (
    LazySymbol,
    SymbolsJar,
    SymbolT,
    SymbolT_co,
)
from rpcclient.event_notifier import EventNotifier
from rpcclient.exceptions import (
    ArgumentError,
    BadReturnValueError,
    RpcBrokenPipeError,
    RpcConnectionRefusedError,
    RpcFileExistsError,
    RpcFileNotFoundError,
    RpcIsADirectoryError,
    RpcNotADirectoryError,
    RpcNotEmptyError,
    RpcPermissionError,
    RpcResourceTemporarilyUnavailableError,
    ServerResponseError,
    SpawnError,
    UnexpectedReplyError,
)
from rpcclient.protocol.rpc_bridge import RpcBridge
from rpcclient.protos.rpc_api_pb2 import (
    Argument,
    RequestCall,
    RequestCloseClient,
    RequestDlclose,
    RequestDlopen,
    RequestDlsym,
    RequestExec,
    RequestListDir,
    RequestPeek,
    RequestPoke,
)
from rpcclient.protos.rpc_pb2 import ProtocolConstants


tty_support = False
try:
    import termios
    import tty

    tty_support = True
except ImportError:
    logging.warning("termios not available on your system. some functionality may not work as expected")

StrOrIO = TypeVar("StrOrIO", IO, str)


class SpawnResult(NamedTuple):
    error: object
    pid: int
    stdout: TextIO | None


INVALID_PID = 0xFFFFFFFF
CHUNK_SIZE = 1024

USAGE = """
Welcome to the rpcclient interactive shell! You interactive shell for controlling the remote rpcserver.
Feel free to use the following globals:

🌍 p - the injected process
🌍 symbols - process global symbols

Have a nice flight ✈️!
Starting an IPython shell... 🐍
"""


@dataclasses.dataclass
class ProtocolDitentStat:
    errno: int
    st_dev: int  # device inode resides on
    st_mode: int  # inode protection mode
    st_nlink: int  # number of hard links to the file
    st_ino: int  # inode's number
    st_uid: int  # user-id of owner
    st_gid: int  # group-id of owner
    st_rdev: int  # device type, for special file inode
    st_size: int  # file size, in bytes
    st_blocks: int  # blocks allocated for file
    st_blksize: int  # optimal blocksize for I/O
    st_atime: int
    st_mtime: int
    st_ctime: int


@dataclasses.dataclass
class ProtocolDirent:
    d_inode: int
    d_type: int
    d_name: str
    lstat: ProtocolDitentStat
    stat: ProtocolDitentStat


class ClientEvent(Enum):
    CREATED = auto()
    TERMINATED = auto()


SelfT = TypeVar("SelfT")
P = ParamSpec("P")
ReturnT = TypeVar("ReturnT")


def null_pointer_guard(
    func: Callable[Concatenate[SelfT, int, P], ReturnT],
) -> Callable[Concatenate[SelfT, int, P], ReturnT]:
    """
    A decorator to prevent dereferencing a null pointer by checking if the given
    address is zero before calling the wrapped function. If the address is zero,
    an ArgumentError is raised.

    :param func: The function to be wrapped by the decorator.
    :returns: The wrapped function with null pointer guard applied.
    :raises ArgumentError: If the 'address' argument is zero.
    """

    @wraps(func)
    def wrapper(self: SelfT, /, address: int, *args: P.args, **kwargs: P.kwargs) -> ReturnT:
        if address == 0:
            raise ArgumentError("Unable dereference null pointer.")
        return func(self, address, *args, **kwargs)

    return wrapper


RemoteCallArg: TypeAlias = LazySymbol | float | str | int | bytes | Enum | PurePath


class CoreClient(Generic[SymbolT_co], abc.ABC):
    """Main client interface to access the remote rpcserver"""

    DEFAULT_ARGV: ClassVar[list[str]] = ["/bin/sh"]
    DEFAULT_ENVP: ClassVar[list[str]] = []

    def __init__(self, bridge: RpcBridge, dlsym_global_handle: int = RTLD_NEXT) -> None:
        self._bridge: RpcBridge = bridge
        self._old_settings = None
        self._endianness: Literal["<", ">"] = "<"
        self._dlsym_global_handle: int = dlsym_global_handle
        self._logger: logging.Logger = logging.getLogger(self.__module__)
        self.notifier: EventNotifier = EventNotifier()
        self.pre_rpc_call_hooks: list[Callable[[], Coroutine[Any, Any, object]]] = []
        self._protocol_lock: asyncio.Lock = asyncio.Lock()

    @asynccontextmanager
    async def _acquire_protocol_lock(self) -> AsyncGenerator[None]:
        async with self._protocol_lock:
            yield

    @cached_property
    def symbols(self) -> SymbolsJar[SymbolT_co]:
        """The symbols loaded in the server process: attribute or index access looks a name up with dlsym.

        ```python
        p.symbols.strlen("hello")  # <DarwinSymbol: 0x5>
        p.symbols["getpid"]()
        ```
        """
        return SymbolsJar(self)

    @cached_property
    def null(self) -> SymbolT_co:
        """A symbol for address 0, to pass as NULL or to compare a result against.

        ```python
        p.symbols.getenv("NO_SUCH_VARIABLE") == p.null  # True
        ```
        """
        return self.symbol(0)

    @classmethod
    async def create(cls, bridge: RpcBridge) -> Self:
        """Create the client over a connected `bridge`. `ClientManager.create()` calls this for you."""
        return cls(bridge)

    @subsystem
    @abc.abstractmethod
    def fs(self) -> Fs[Self]: ...

    @subsystem
    def processes(self) -> Processes[Self]:
        return Processes(self)

    @subsystem
    def network(self) -> Network[Self]:
        return Network(self)

    @subsystem
    def sysctl(self) -> Sysctl[Self]:
        return Sysctl(self)

    @subsystem
    def webdav(self) -> WebDav[Self]:
        return WebDav(self)

    async def info(self) -> None:
        """print information about the current target

        ```python
        p.info()  # prints sysname, nodename, release, version, machine, uid, gid, pid, ppid and progname
        ```
        """
        uname = await self.get_uname()
        print("sysname:", uname.sysname)
        print("nodename:", uname.nodename)
        print("release:", uname.release)
        print("version:", uname.version)
        print("machine:", uname.machine)
        print(f"uid: {(await self.symbols.getuid()):d}")
        print(f"gid: {(await self.symbols.getgid()):d}")
        print(f"pid: {await self.get_pid():d}")
        print(f"ppid: {(await self.symbols.getppid()):d}")
        print(f"progname: {await self.get_progname()}")

    _cached_progname: str | None = None

    async def get_progname(self) -> str:
        """get the program name from remote

        The name is fetched once and then cached.

        ```python
        p.get_progname()  # 'rpcserver_macosx'
        ```
        """
        if self._cached_progname is None:
            # bugfix https://github.com/doronz88/rpc-project/issues/405
            # Default Linux libraries don't expose `getprogname()`, so instead we use the `__progname` global symbol.
            # Tested on both macOS and Ubuntu.
            self._cached_progname = await (await self.symbols["__progname"].getindex(0)).peek_str()

        return self._cached_progname

    async def progname(self) -> str:
        """get the program name from remote

        ```python
        p.progname()  # 'rpcserver_macosx'
        ```
        """
        return await self.get_progname()

    @abc.abstractmethod
    async def get_uname(self) -> Any:
        """get the utsname struct from remote"""

    async def uname(self) -> Any:
        """get the utsname struct from remote

        ```python
        p.uname().sysname  # 'Darwin'
        ```
        """
        return await self.get_uname()

    @property
    def id(self) -> int:
        """The id the server gave this connection: the pid of the server process that serves it.

        ```python
        p.id == p.get_pid()  # True
        ```
        """
        return self._bridge.client_id

    @property
    def platform(self) -> str:
        """The platform the server reported in its handshake.

        ```python
        p.platform  # 'osx' on macOS, 'ios' on iOS
        ```
        """
        return self._bridge.platform

    @property
    def sysname(self) -> str:
        """The lower-cased uname sysname the server reported in its handshake.

        ```python
        p.sysname  # 'darwin'
        ```
        """
        return self._bridge.sysname

    @property
    def arch(self) -> int:
        """The server's CPU architecture, one of the `ARCH_*` values of `rpcclient.protos.rpc_pb2`.

        ```python
        from rpcclient.protos.rpc_pb2 import ARCH_ARM64
        p.arch == ARCH_ARM64  # True on Apple silicon
        ```
        """
        return self._bridge.arch

    async def rpc_call(self, request: Message) -> Any:
        """Send a request message (e.g. `RequestDlopen(filename=..., mode=...)`) and return the server's reply.

        The hooks in `self.pre_rpc_call_hooks` run (once) before the request is sent.

        ```python
        from rpcclient.protos.rpc_api_pb2 import RequestDlopen
        reply = p.rpc_call(RequestDlopen(filename="/usr/lib/libz.dylib", mode=RTLD_NOW))
        reply.handle  # the same handle `p.dlopen()` wraps in a symbol
        ```
        """
        # Pop all hooks here, to prevent hooks from running out of order due to recursion.
        hooks, self.pre_rpc_call_hooks[:] = self.pre_rpc_call_hooks[::-1], []
        try:
            while hooks:
                await hooks.pop()()
        finally:
            # In case of failure, re-insert the remaining hooks.
            if hooks:
                self.pre_rpc_call_hooks[:0] = hooks

        try:
            return await self._bridge.rpc_call(request)
        except (ConnectionError, UnexpectedReplyError):
            # After an unexpected reply the stream is out of step with the server, so the connection is unusable too.
            self.notifier.notify(ClientEvent.TERMINATED, self.id)
            self._bridge.close()
            raise
        except ServerResponseError:
            raise

    async def dlopen(self, filename: str, mode: int) -> SymbolT_co:
        """Load a shared library on the remote host and return its handle.

        The handle is 0 when loading failed.

        ```python
        lib = p.dlopen("/usr/lib/libz.dylib", RTLD_NOW)
        p.dlopen("/nonexistent.dylib", RTLD_NOW)  # <DarwinSymbol: 0x0>
        ```
        """
        return self.symbol((await self.rpc_call(RequestDlopen(filename=filename, mode=mode))).handle)

    async def dlclose(self, lib: int) -> int:
        """Close a previously opened remote library handle.

        ```python
        lib = p.dlopen("/usr/lib/libz.dylib", RTLD_NOW)
        p.dlclose(lib)  # 0
        ```
        """
        return (await self.rpc_call(RequestDlclose(handle=ctypes.c_uint64(lib).value))).res

    async def dlsym(self, lib: int, symbol_name: str) -> int:
        """Resolve a symbol name in a remote library handle and return its address.

        The address is a plain `int`, 0 when the symbol was not found. Runs and pops any hooks in
        `self.pre_rpc_call_hooks` first.

        ```python
        lib = p.dlopen("/usr/lib/libz.dylib", RTLD_NOW)
        zlib_version = p.symbol(p.dlsym(lib, "zlibVersion"))
        zlib_version().peek_str()  # e.g. '1.2.12'
        p.dlsym(lib, "no_such_symbol")  # 0
        ```
        """
        return (await self.rpc_call(RequestDlsym(handle=ctypes.c_uint64(lib).value, symbol_name=symbol_name))).ptr

    @null_pointer_guard
    async def call(
        self,
        address: int,
        argv: Iterable[RemoteCallArg] = (),
        return_float64: bool = False,
        return_float32: bool = False,
        return_raw: bool = False,
        va_list_index: int | None = None,
    ) -> float | SymbolT_co | Any:
        """call a remote function and retrieve its return value as a Symbol object

        Calling a symbol (`p.symbols.strlen("hello")`) ends up here. An `address` of 0 raises `ArgumentError`.

        ```python
        p.call(p.symbols.strlen, ["hello"])  # <DarwinSymbol: 0x5>
        p.call(p.symbols.sqrt, [16.0], return_float64=True)  # 4.0
        ```
        """
        if va_list_index is None:
            va_list_index = 0xFFFF

        args: list[Argument] = []
        for arg in argv:
            if isinstance(arg, LazySymbol):
                arg = int(await arg.resolve())

            if isinstance(arg, float):
                args.append(Argument(v_double=arg))
            elif isinstance(arg, str):
                args.append(Argument(v_str=arg))
            elif isinstance(arg, int):
                args.append(Argument(v_int=ctypes.c_uint64(arg).value))
            elif isinstance(arg, bytes):
                args.append(Argument(v_bytes=arg))
            elif isinstance(arg, Enum):
                args.append(Argument(v_int=ctypes.c_uint64(arg.value).value))
            elif isinstance(arg, PurePath):
                args.append(Argument(v_str=str(arg)))
            else:
                assert_never(arg)
                raise ArgumentError(f"Can't serialize object of type {type(arg).__name__}")

        ret = await self.rpc_call(RequestCall(address=address, va_list_index=va_list_index, argv=args))
        if ret.HasField("arm_registers"):
            d0 = ret.arm_registers.d0
            if return_float32:
                # a float is returned in s0: the low 32 bits of the register that d0 was decoded from
                return struct.unpack("<f", struct.pack("<d", d0)[:4])[0]
            if return_float64:
                return d0
            if return_raw:
                return ret.arm_registers
            return self.symbol(ret.arm_registers.x0)
        return self.symbol(ret.return_value)

    @null_pointer_guard
    async def peek(self, address: int, size: int) -> bytes:
        """peek data at the given address

        ```python
        buf = p.symbols.malloc(8)
        p.poke(buf, b"abcd")
        p.peek(buf, 4)  # b'abcd'
        ```
        """
        try:
            return (await self.rpc_call(RequestPeek(address=address, size=size))).data
        except ServerResponseError as e:
            raise ArgumentError() from e

    @null_pointer_guard
    async def poke(self, address: int, data: bytes) -> Any:
        """poke data at a given address

        ```python
        buf = p.symbols.malloc(8)
        p.poke(buf, b"abcd")
        p.peek(buf, 4)  # b'abcd'
        ```
        """
        try:
            return await self.rpc_call(RequestPoke(address=address, data=data))
        except ServerResponseError as e:
            raise ArgumentError() from e

    async def get_dummy_block(self) -> SymbolT_co:
        """Get an address for a stub block containing nothing

        Pass it where a function requires a block argument and you do not need the callback.

        ```python
        block = p.get_dummy_block()
        ```
        """
        block_size = block_literal.SIZE
        desc_size = block_descriptor.SIZE

        descriptor = await self.symbols.malloc(desc_size)
        await descriptor.poke(block_descriptor(reserved=0, size=block_size).build())

        block = await self.symbols.malloc(block_size)
        await block.poke(
            block_literal(
                isa=await self.symbols._NSConcreteGlobalBlock.resolve(),
                flags=BLOCK_IS_GLOBAL,
                reserved=0,
                invoke=await self.symbols.getpid.resolve(),
                descriptor=descriptor,
            ).build(),
        )

        return block

    async def listdir(self, path: str | PurePath) -> list[ProtocolDirent]:
        """List the entries of the directory at `path` ("." and ".." included), each with its lstat and stat results.

        This is the raw request behind `p.fs.listdir()` and `p.fs.scandir()`.

        ```python
        entry = next(e for e in p.listdir("/etc") if e.d_name == "hosts")
        entry.d_type == DT_REG  # True
        entry.lstat.st_size  # its size in bytes
        ```
        """
        entries: list[ProtocolDirent] = []
        try:
            ret = await self.rpc_call(RequestListDir(path=str(path)))
        except ServerResponseError:
            await self.raise_errno_exception(f"failed to listdir: {path}")

        for entry in ret.dir_entries:
            lstat = ProtocolDitentStat(
                errno=entry.lstat.errno1,
                st_blocks=entry.lstat.st_blocks,
                st_blksize=entry.lstat.st_blksize,
                st_atime=entry.lstat.st_atime1,
                st_ctime=entry.lstat.st_ctime1,
                st_mtime=entry.lstat.st_mtime1,
                st_nlink=entry.lstat.st_nlink,
                st_mode=entry.lstat.st_mode,
                st_rdev=entry.lstat.st_rdev,
                st_size=entry.lstat.st_size,
                st_dev=entry.lstat.st_dev,
                st_gid=entry.lstat.st_gid,
                st_ino=entry.lstat.st_ino,
                st_uid=entry.lstat.st_uid,
            )
            stat = ProtocolDitentStat(
                errno=entry.stat.errno1,
                st_blocks=entry.stat.st_blocks,
                st_blksize=entry.stat.st_blksize,
                st_atime=entry.stat.st_atime1,
                st_ctime=entry.stat.st_ctime1,
                st_mtime=entry.stat.st_mtime1,
                st_nlink=entry.stat.st_nlink,
                st_mode=entry.stat.st_mode,
                st_rdev=entry.stat.st_rdev,
                st_size=entry.stat.st_size,
                st_dev=entry.stat.st_dev,
                st_gid=entry.stat.st_gid,
                st_ino=entry.stat.st_ino,
                st_uid=entry.stat.st_uid,
            )
            entries.append(
                ProtocolDirent(
                    d_inode=entry.lstat.st_ino,
                    d_type=entry.d_type,
                    d_name=entry.d_name,
                    lstat=lstat,
                    stat=stat,
                )
            )
        return entries

    async def spawn(
        self,
        argv: list[str] | None = None,
        envp: list[str] | None = None,
        stdin: StrOrIO = sys.stdin,
        stdout=sys.stdout,
        raw_tty=False,
        background=False,
    ) -> SpawnResult:
        """
        spawn a new process and forward its stdin, stdout & stderr

        ```python
        import io
        out = io.StringIO()
        p.spawn(["/bin/echo", "hello"], stdin="", stdout=out).error  # 0, the exit code
        out.getvalue()  # 'hello' and a CR LF line ending, since the process runs on a pty
        p.spawn(["/bin/sleep", "1"], background=True).pid  # returns at once
        ```

        :param argv: argv of the process to be executed
        :param envp: envp of the process to be executed
        :param stdin: either a file object to read from OR a string
        :param stdout: a file object to write both stdout and stderr to. None if background is requested
        :param raw_tty: should enable raw tty mode
        :param background: should execute process in background
        :return: a SpawnResult. error is None if background is requested
        """
        if argv is None:
            argv = self.DEFAULT_ARGV

        if envp is None:
            envp = self.DEFAULT_ENVP

        async with self._acquire_protocol_lock():
            pid = await self._execute(argv, envp, background=background)
            self._logger.info(f"shell process started as pid: {pid}")

            if background:
                return SpawnResult(error=None, pid=pid, stdout=None)

            if raw_tty:
                self._prepare_terminal()
            try:
                error = await self.enter_pty_mode(stdin, stdout)
            except Exception:
                # this is important to really catch every exception here, even exceptions not inheriting from Exception
                # so the controlling terminal will remain working with its previous settings
                if raw_tty:
                    self._restore_terminal()
                raise

        return SpawnResult(error=error, pid=pid, stdout=stdout)

    @abc.abstractmethod
    def symbol(self, symbol: int) -> SymbolT_co:
        """Get a symbol object from a given address"""

    async def get_errno(self) -> int:
        """Get the errno of the thread that serves this client.

        ```python
        p.symbols.open("/nonexistent", O_RDONLY)
        p.get_errno() == ENOENT  # True
        ```
        """
        return await self.symbols.errno.getindex(0)

    async def set_errno(self, value: int) -> None:
        """Set the errno of the thread that serves this client.

        ```python
        p.set_errno(0)
        p.get_errno()  # <DarwinSymbol: 0x0>
        ```
        """
        await self.symbols.errno.setindex(0, value)

    async def get_last_error(self) -> str:
        """get info about the last occurred error

        The result is the errno and its strerror() text, or an empty string when errno is 0.

        ```python
        p.symbols.open("/nonexistent", O_RDONLY)
        p.get_last_error()  # '[0x2] No such file or directory'
        ```
        """
        if not (errno := await self.get_errno()):
            return ""
        err_str_ptr = await self.symbols.strerror(errno)
        err_str = await err_str_ptr.peek_str()
        return f"[{errno}] {err_str}"

    async def environ(self) -> list[str]:
        """Get the environment of the server process as a list of "NAME=value" strings.

        ```python
        [var for var in p.environ() if var.startswith("PATH=")]
        ```
        """
        result = []
        environ = await self.symbols.environ.getindex(0)
        i = 0
        while var_ptr := await environ.getindex(i):
            result.append(await var_ptr.peek_str())
            i += 1
        return result

    async def setenv(self, name: str, value: str) -> None:
        """set process environment variable

        ```python
        p.setenv("RPC_DOC", "1")
        p.getenv("RPC_DOC")  # '1'
        ```
        """
        await (await self.symbols.setenv.resolve()).call(name, value)

    async def getenv(self, name: str) -> str | None:
        """get process environment variable

        ```python
        p.getenv("HOME")
        p.getenv("NO_SUCH_VARIABLE")  # None
        ```
        """
        value = await self.symbols.getenv(name)
        if not isinstance(value, Symbol) or not value:
            return None
        return await value.peek_str()

    _cached_pid: int | None = None

    async def get_pid(self) -> int:
        """Get the pid of the server process that serves this client. It is fetched once and then cached.

        ```python
        p.get_pid() == p.symbols.getpid()  # True
        ```
        """
        if self._cached_pid is None:
            self._cached_pid = int(await self.symbols.getpid())

        return self._cached_pid

    async def pid(self) -> int:
        """Get the pid of the server process that serves this client (same as `get_pid()`).

        ```python
        p.pid() == p.symbols.getpid()  # True
        ```
        """
        return await self.get_pid()

    @asynccontextmanager
    async def safe_calloc(self, size: int) -> AsyncGenerator[SymbolT_co]:
        """Allocate `size` zeroed bytes on the remote for the duration of an `async with` block, then free them.

        ```python
        async with p.safe_calloc(16) as buf:
            print(await buf.peek(16))  # 16 zero bytes
        ```
        """
        async with self.safe_malloc(size) as x:
            await x.poke(b"\x00" * size)
            yield x

    @asynccontextmanager
    async def safe_malloc(self, size: int) -> AsyncGenerator[SymbolT_co]:
        """Allocate `size` bytes on the remote for the duration of an `async with` block, then free them.

        ```python
        async with p.safe_malloc(8) as buf:
            await buf.setindex(0, 0x41)
            print(await buf.peek(8))  # b'A' followed by 7 zero bytes
        ```
        """
        ptr = cast(SymbolT_co, await self.symbols.malloc(size))
        async with self.freeing(ptr) as x:
            yield x

    @asynccontextmanager
    async def freeing(self, symbol: SymbolT) -> AsyncGenerator[SymbolT]:
        """Yield `symbol` for the duration of an `async with` block and free() it on exit, unless it is 0.

        ```python
        async with p.freeing(await p.symbols.strdup("hello")) as s:
            print(await s.peek_str())  # hello
        ```
        """
        try:
            yield symbol
        finally:
            if symbol:
                await self.symbols.free(symbol)

    async def close(self) -> None:
        """Tell the server to end this session and close the connection. The client is unusable afterwards.

        ```python
        p.close()
        ```
        """
        try:
            await self.rpc_call(RequestCloseClient())
        finally:
            self.notifier.notify(ClientEvent.TERMINATED, self.id)
            self._bridge.close()

    async def _execute(self, argv: list[str], envp: list[str], background=False) -> int:
        try:
            return (await self.rpc_call(RequestExec(background=background, argv=argv, envp=envp))).pid
        except ServerResponseError as e:
            raise SpawnError(f"failed to spawn: {argv}") from e

    async def enter_pty_mode(self, stdin=sys.stdin, stdout=sys.stdout):
        """Forward `stdin` to the process just started on the remote and its output to `stdout`, until it exits.

        Returns the exit code. This is the second half of `spawn()`: call `spawn()` instead.
        """
        # the socket must be non-blocking for using select()
        sock = self._bridge.sock.raw_socket
        blocking = sock.getblocking()
        sock.setblocking(False)
        exit_code = None
        try:
            fds = []
            if hasattr(stdin, "fileno"):
                fds.append(stdin)
            else:
                data = stdin
                if isinstance(data, str):
                    data = data.encode()
                sock.sendall(cast(Buffer, data))
            fds.append(sock)

            running = True
            while running:
                rlist, _, _ = select(fds, [], [])
                for fd in rlist:
                    if fd == stdin or (stdin is sys.stdin and fd == sys.stdin):
                        if stdin is sys.stdin:
                            buf = os.read(stdin.fileno(), ProtocolConstants.RPC_PTY_BUFFER_SIZE)
                        else:
                            buf = stdin.read(ProtocolConstants.RPC_PTY_BUFFER_SIZE)
                            if isinstance(buf, str):
                                buf = buf.encode()
                        if buf:
                            sock.sendall(buf)
                    elif fd == sock:
                        try:
                            response = await self._bridge.sock.rpc_msg_recv_pty()
                        except ConnectionResetError:
                            print("Bye. 👋")
                            running = False
                            break
                        msg_type = response.WhichOneof("type")
                        if msg_type == "buffer":
                            stdout.write(response.buffer.decode())
                            if hasattr(stdout, "flush"):
                                stdout.flush()
                        elif msg_type == "exit_code":
                            exit_code = response.exit_code
                            running = False
                            break
        finally:
            sock.setblocking(blocking)
        return exit_code

    def _restore_terminal(self) -> None:
        if not tty_support:
            return
        assert self._old_settings is not None
        termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, self._old_settings)  # pyright: ignore[reportPossiblyUnboundVariable]

    def _prepare_terminal(self):
        if not tty_support:
            return
        fd = sys.stdin
        self._old_settings = termios.tcgetattr(fd)  # pyright: ignore[reportPossiblyUnboundVariable]
        tty.setraw(fd)  # pyright: ignore[reportPossiblyUnboundVariable]

    async def raise_errno_exception(self, message: str):
        """Raise the exception that matches the remote errno, with `message` and the last error appended.

        ENOENT raises `RpcFileNotFoundError`, EPERM `RpcPermissionError` and so on; any other errno raises
        `BadReturnValueError`.

        ```python
        if p.symbols.open("/nonexistent", O_RDONLY).c_int32 == -1:
            p.raise_errno_exception("failed to open")
        # RpcFileNotFoundError: failed to open ([0x2] No such file or directory)
        ```
        """
        message += f" ({await self.get_last_error()})"
        exceptions = {
            EPERM: RpcPermissionError,
            ENOENT: RpcFileNotFoundError,
            EEXIST: RpcFileExistsError,
            EISDIR: RpcIsADirectoryError,
            ENOTDIR: RpcNotADirectoryError,
            EPIPE: RpcBrokenPipeError,
            ENOTEMPTY: RpcNotEmptyError,
            EAGAIN: RpcResourceTemporarilyUnavailableError,
            ECONNREFUSED: RpcConnectionRefusedError,
        }
        exception = exceptions.get(await self.get_errno())
        if exception:
            raise exception(message)
        raise BadReturnValueError(message)

    def capture_fd(self, fd: int, sock_buf_size: int | None = None) -> CaptureFD[SymbolT_co]:
        """
        Get a context manager, capturing output to `fd`. Read from it using the `read()` method

        sock_buf_size is required for captures above 6KB, as any write above this value would block until a read is performed.

        ```python
        async with p.capture_fd(1) as cap:
            await p.symbols.puts("hello")
            await p.symbols.fflush(0)
            print(await cap.read())  # b'hello' and a newline
        ```

        :param fd: FD to capture
        :param sock_buf_size: Buffer size for the capture socket, if not specified, default value is used.
        :return: CaptureFD object
        """
        return CaptureFD(self, fd, sock_buf_size)

    async def last_error(self) -> str:
        """Get info about the last occurred error (same as `get_last_error()`).

        ```python
        p.symbols.open("/nonexistent", O_RDONLY)
        p.last_error()  # '[0x2] No such file or directory'
        ```
        """
        return await self.get_last_error()

    def shell(self) -> None:
        """Start an interactive xonsh shell on this client, whose commands (ls, cd, cat, ...) act on the remote.

        It returns when the shell exits.

        ```python
        p.shell()
        ```
        """
        from xonsh.built_ins import XSH
        from xonsh.main import main as xonsh_main

        self._logger.disabled = True

        args = ["--rc"]
        args.append(str((Path(__file__).parent / "xonshrc.py").absolute()))

        XSH.ctx["_client_to_reuse"] = self

        try:
            logging.getLogger("parso.python.diff").disabled = True
            logging.getLogger("parso.cache").disabled = True
            logging.getLogger("asyncio").disabled = True
            xonsh_main(args)
        except SystemExit:
            self._logger.disabled = False

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.close()

    def __repr__(self) -> str:
        pid = self._cached_pid if self._cached_pid is not None else "?"
        progname = self._cached_progname if self._cached_progname is not None else "?"
        return f"<{self.__class__.__name__}: {pid} | {progname}>"
