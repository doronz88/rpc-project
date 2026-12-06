import asyncio
import socket
import sys
from collections.abc import AsyncGenerator
from io import StringIO
from pathlib import Path, PurePath
from uuid import uuid4

import pytest
import pytest_asyncio

from rpcclient.clients.darwin.client import DarwinClient
from rpcclient.clients.darwin.consts import SANDBOX_FILTER_PATH
from rpcclient.clients.darwin.structs import (
    PROX_FDTYPE_SOCKET,
    arm_thread_state64_t,
    pbi_flags_t,
    so_kind_t,
    x86_thread_state64_t,
)
from rpcclient.clients.darwin.subsystems.processes import (
    FileFd,
    Ipv4TcpFd,
    Process,
    SharedMemoryFd,
)
from rpcclient.clients.ios.client import IosClient
from rpcclient.core.structs.consts import O_CREAT, O_RDWR, SIGKILL
from rpcclient.core.subsystems.fs import RemotePath
from rpcclient.exceptions import BadReturnValueError, LaunchError
from rpcclient.transports import DEFAULT_PORT


LAUNCHD_PID = 1
LAUNCHD_PATH = "/sbin/launchd"


@pytest.mark.darwin
async def test_list_sanity(client: DarwinClient) -> None:
    processes = await client.processes.list()
    assert len(processes) > 2  # at least launchd and us should be running
    for p in processes:
        if p.pid == LAUNCHD_PID:
            assert await p.path() == LAUNCHD_PATH


@pytest.mark.darwin
async def test_get_process_by_listening_port(client: DarwinClient) -> None:
    # there should only be one process listening on this port and that's us
    worker_process = await client.processes.get_by_pid(await client.get_pid())
    listening = await client.processes.get_processes_by_listening_port(DEFAULT_PORT)
    assert listening[0].pid == await worker_process.ppid()


@pytest.mark.darwin
async def test_process_object(client: DarwinClient) -> None:
    server = await client.processes.get_self()
    assert server.pid > 0
    images = await server.images()
    assert len(images) > 0
    server_path = await server.path()
    assert server_path is not None
    assert len([img for img in images if Path(img.path).name == Path(server_path).name]) > 0
    fds = await server.fds()
    assert fds[0].fd == 0
    assert fds[1].fd == 1
    assert fds[2].fd == 2


@pytest.mark.darwin
async def test_process_object_includes_shared_memory_fd(client: DarwinClient) -> None:
    shm_name = f"/rpc-{uuid4().hex[:8]}"
    fd = (await client.symbols.shm_open(shm_name, O_RDWR | O_CREAT, 0o600)).c_int32
    if fd < 0:
        await client.raise_errno_exception(f"shm_open({shm_name}) failed")

    try:
        server = await client.processes.get_self()
        shm_fds = [item for item in await server.fds() if isinstance(item, SharedMemoryFd)]
        assert any(item.fd == fd and item.path == shm_name for item in shm_fds)
    finally:
        if await client.symbols.close(fd) != 0:
            await client.raise_errno_exception(f"close({fd}) failed")
        if await client.symbols.shm_unlink(shm_name) != 0:
            await client.raise_errno_exception(f"shm_unlink({shm_name}) failed")


@pytest.mark.darwin
async def test_get_memgraph_snapshot(client: DarwinClient) -> None:
    server = await client.processes.get_self()
    parent = await server.parent()
    assert len(await parent.get_memgraph_snapshot()) > 0


@pytest_asyncio.fixture
async def busy_process(client: DarwinClient) -> AsyncGenerator[Process]:
    """A child of the server that keeps burning cpu."""
    pid = (await client.spawn(["/usr/bin/yes"], stdout=StringIO(), stdin="", background=True)).pid
    try:
        yield await client.processes.get_by_pid(pid)
    finally:
        await client.processes.kill(pid, SIGKILL)


async def _cpu_time_delta(process: Process) -> int:
    before = (await process.rusage()).ri_user_time
    await asyncio.sleep(0.2)
    return (await process.rusage()).ri_user_time - before


@pytest.mark.darwin
async def test_suspend_resume(busy_process: Process) -> None:
    assert await _cpu_time_delta(busy_process) > 0
    await busy_process.suspend()
    assert await _cpu_time_delta(busy_process) == 0
    await busy_process.resume()
    assert await _cpu_time_delta(busy_process) > 0


@pytest.mark.darwin
async def test_cwd_and_children(client: DarwinClient, busy_process: Process) -> None:
    assert await busy_process.cwd() == await client.fs.pwd()
    assert busy_process.pid in [child.pid for child in await (await busy_process.parent()).children()]
    assert await busy_process.children() == []


@pytest.mark.darwin
async def test_priority(busy_process: Process) -> None:
    await busy_process.set_priority(7)
    assert await busy_process.priority() == 7


@pytest.mark.darwin
async def test_jetsam_info(busy_process: Process) -> None:
    assert (await busy_process.jetsam_info()).pid == busy_process.pid


@pytest.mark.darwin
async def test_entitlements(client: DarwinClient, busy_process: Process) -> None:
    assert await busy_process.entitlements() == {}
    assert await (await client.processes.get_by_basename("trustd")).entitlements()


@pytest.mark.darwin
async def test_sandbox(client: DarwinClient, busy_process: Process) -> None:
    assert not await busy_process.is_sandbox_enforced()
    assert await busy_process.sandbox_check("file-write-data", SANDBOX_FILTER_PATH, "/etc/passwd")
    trustd = await client.processes.get_by_basename("trustd")
    assert await trustd.is_sandbox_enforced()
    assert await trustd.sandbox_check("file-read-data", SANDBOX_FILTER_PATH, "/etc/passwd")
    assert not await trustd.sandbox_check("file-write-data", SANDBOX_FILTER_PATH, "/etc/passwd")


@pytest.mark.darwin
async def test_vm_protect_and_search(busy_process: Process) -> None:
    needle = uuid4().bytes
    await busy_process.regions()  # memory allocated after a first listing has to be seen too
    address = await busy_process.vm_allocate(0x4000)
    await busy_process.poke(address + 0x10, needle)
    assert await busy_process.search(needle) == [address + 0x10]

    await busy_process.vm_protect(address, 0x4000, 1)  # VM_PROT_READ
    with pytest.raises(BadReturnValueError):
        await busy_process.poke(address, b"x")
    await busy_process.vm_protect(address, 0x4000, 3)  # VM_PROT_READ | VM_PROT_WRITE
    await busy_process.poke(address, b"x")


@pytest.mark.ios
async def test_launch_process(client: IosClient) -> None:
    process = await client.processes.launch("com.apple.calculator")
    await process.kill()


@pytest.mark.ios
async def test_launch_invalid_process(client: IosClient) -> None:
    with pytest.raises(LaunchError):
        await client.processes.launch("com.apple.cyber")


@pytest.mark.darwin
async def test_fds_describe_sockets_and_files(client: DarwinClient, tmp_path: RemotePath[DarwinClient]) -> None:
    server = await client.processes.get_self()
    path = str(tmp_path / "file")
    # the test binds this one itself, so it has to be a path both sides resolve alike
    unix_path = f"/tmp/{uuid4().hex}.sock"
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)
    port = listener.getsockname()[1]
    unix_listener = socket.socket(socket.AF_UNIX)
    unix_listener.bind(unix_path)
    unix_listener.listen(1)
    try:
        async with (
            await client.fs.open(path, "w") as file,
            await client.network.tcp_connect("127.0.0.1", port) as tcp,
            await client.network.unix_connect(unix_path),
        ):
            accepted, (_, local_port) = listener.accept()
            accepted.close()
            fds = {fd.fd: fd for fd in await server.fds()}
            file_fd, tcp_fd = fds[file.fd], fds[tcp.fd]
            assert isinstance(file_fd, FileFd)
            assert file_fd.path.endswith(path)
            assert isinstance(tcp_fd, Ipv4TcpFd)
            assert (tcp_fd.remote_address, tcp_fd.remote_port) == ("127.0.0.1", port)
            assert (tcp_fd.local_address, tcp_fd.local_port) == ("127.0.0.1", local_port)
            # a connected unix socket has no path of its own; the listener's is the peer address
            unix = [struct for struct in await server.fd_structs() if struct.fd.proc_fdtype == PROX_FDTYPE_SOCKET]
            assert any(
                item.struct.psi.soi_kind == so_kind_t.SOCKINFO_UN
                and item.struct.psi.soi_proto.unsi_caddr.ua_sun.sun_path == unix_path
                for item in unix
            )
    finally:
        listener.close()
        unix_listener.close()
        Path(unix_path).unlink()


@pytest.mark.darwin
async def test_task_info(client: DarwinClient) -> None:
    server = await client.processes.get_self()
    info = await server.task_all_info()
    assert info.pbsd.pbi_pid == server.pid
    assert info.pbsd.pbi_ppid == await server.ppid()
    assert info.pbsd.pbi_comm.startswith("rpcserver")
    assert pbi_flags_t.PROC_FLAG_LP64 in info.pbsd.pbi_flags
    assert info.ptinfo.pti_threadnum == len(await server.threads())
    vm_info = await server.task_vm_info()
    assert vm_info.page_size in (0x1000, 0x4000)
    assert 0 < vm_info.phys_footprint < vm_info.virtual_size


@pytest.mark.darwin
async def test_procargs2(client: DarwinClient) -> None:
    server = await client.processes.get_self()
    args = await server.procargs2()
    assert args.argc == len(args.argv) >= 1
    assert PurePath(args.executable).name == PurePath(await server.path() or "").name
    assert args.environ_apple


@pytest.mark.darwin
async def test_thread_state(busy_process: Process) -> None:
    await busy_process.suspend()
    try:
        state = await (await busy_process.threads())[0].get_state()
    finally:
        await busy_process.resume()
    if isinstance(state, arm_thread_state64_t):
        assert state.pc
        assert state.sp
        assert len(state.x) == 29
    else:
        assert isinstance(state, x86_thread_state64_t)
        assert state.rip
        assert state.rsp
    assert type(state).parse(state.build()) == state


@pytest.mark.darwin
async def test_threads_are_listed_without_the_control_port(
    busy_process: Process, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def refuse(self: Process) -> int:
        raise BadReturnValueError("task_for_pid() failed")

    monkeypatch.setattr(Process, "task", refuse)
    await busy_process.suspend()
    thread = (await busy_process.threads())[0]
    state = await thread.get_state()
    with pytest.raises(BadReturnValueError):
        await thread.set_state(state)  # a read-only thread port


@pytest.mark.darwin
@pytest.mark.local_machine
async def test_thread_set_state(client: DarwinClient) -> None:
    # the kernel refuses to set the thread state of Apple's own binaries, so the target is this interpreter
    argv = [sys.executable, "-c", "import time; time.sleep(1000)"]
    process = await client.processes.get_by_pid(
        (await client.spawn(argv, stdout=StringIO(), stdin="", background=True)).pid
    )
    try:
        await process.suspend()
        thread = (await process.threads())[0]
        state = await thread.get_state()
        if isinstance(state, arm_thread_state64_t):
            state.x[19] = 0x4141
        else:
            assert isinstance(state, x86_thread_state64_t)
            state.r15 = 0x4141
        await thread.set_state(state)
        assert await thread.get_state() == state
        await thread.suspend()
        await thread.resume()
        await process.resume()
    finally:
        await process.kill(SIGKILL)


@pytest.mark.darwin
async def test_thread_set_state_of_platform_binary_fails_harmlessly(
    client: DarwinClient, busy_process: Process
) -> None:
    # busy_process is /usr/bin/yes, one of Apple's binaries: through a control port the kernel would kill the server
    await busy_process.suspend()
    try:
        thread = (await busy_process.threads())[0]
        with pytest.raises(BadReturnValueError):
            await thread.set_state(await thread.get_state())
    finally:
        await busy_process.resume()
    assert await client.symbols.getpid()


@pytest.mark.darwin
async def test_get_symbol_class_info_of_memory_that_is_not_an_object(busy_process: Process) -> None:
    address = await busy_process.vm_allocate(0x4000)
    assert await busy_process.get_symbol_class_info(address) == 0
    with pytest.raises(BadReturnValueError):
        await busy_process.get_symbol_class_info(0x4141414140)  # not mapped
    assert await busy_process.name() == "yes"  # the connection survived


@pytest.mark.darwin
async def test_procargs2_of_spawned_process(client: DarwinClient) -> None:
    # the kernel pads the executable path of this one with six NULs
    pid = (await client.spawn(["/bin/sleep", "1000"], stdout=StringIO(), stdin="", background=True)).pid
    try:
        process = await client.processes.get_by_pid(pid)
        args = await process.procargs2()
        assert (args.argc, args.executable, args.argv) == (2, "/bin/sleep", ["/bin/sleep", "1000"])
        assert await process.arguments() == ["1000"]
    finally:
        await client.processes.kill(pid, SIGKILL)


@pytest.mark.darwin
async def test_waitpid_of_background_child(client: DarwinClient) -> None:
    pid = (await client.spawn(["/bin/sleep", "1000"], stdout=StringIO(), stdin="", background=True)).pid
    process = await client.processes.get_by_pid(pid)
    assert await process.waitpid(1) == 0  # WNOHANG: still running
    await process.kill(SIGKILL)
    # the server reaps the child itself, so all that is left to see is that it is gone
    with pytest.raises(BadReturnValueError, match="No child processes"):
        for _ in range(50):
            await process.waitpid(1)
            await asyncio.sleep(0.1)


@pytest.mark.darwin
async def test_dump_app_of_unencrypted_image(
    client: DarwinClient, tmp_path: RemotePath[DarwinClient], tmp_path_factory: pytest.TempPathFactory
) -> None:
    executable = tmp_path / "Test.app" / "sleep"
    await executable.parent.mkdir()
    await client.fs.write_file(executable, await client.fs.read_file("/bin/sleep"))
    pid = (await client.spawn([str(executable), "1000"], stdout=StringIO(), stdin="", background=True)).pid
    try:
        output_dir = tmp_path_factory.mktemp("dump")
        await (await client.processes.get_by_pid(pid)).dump_app(output_dir)
        # the slice of the (universal) file that is loaded, untouched as it has no LC_ENCRYPTION_INFO
        assert (output_dir / "sleep").read_bytes()[:4] == b"\xcf\xfa\xed\xfe"
    finally:
        await client.processes.kill(pid, SIGKILL)


@pytest.mark.darwin
async def test_dl_info(client: DarwinClient) -> None:
    malloc = await client.symbols.malloc.resolve()
    info = await malloc.dl_info()
    assert info.dli_sname == "malloc"
    assert info.dli_fname.endswith("libsystem_malloc.dylib")
    assert info.dli_saddr == malloc
    assert info.dli_fbase < info.dli_saddr
    assert await malloc.name() == "malloc"
