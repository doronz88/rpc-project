import asyncio
import logging
from pathlib import Path
from typing import Annotated

import coloredlogs
import typer

from rpcclient.client_manager import ClientManager
from rpcclient.clients.darwin.client import DarwinClient
from rpcclient.console.console import Console, disable_loggers
from rpcclient.core.client import ClientEvent, CoreClient
from rpcclient.core.webdav_mount import (
    mount_webdav_volume,
    reveal_in_file_manager,
    unmount_webdav_volume,
    webdav_mount_supported,
)
from rpcclient.transports import DEFAULT_PORT
from rpcclient.utils import run_in_loop


coloredlogs.install(level=logging.DEBUG)

disable_loggers()

HostnameArgument = Annotated[str, typer.Argument(metavar="HOSTNAME")]
PathArgument = Annotated[str, typer.Argument(metavar="[PATH]")]
PortOption = Annotated[int, typer.Option("-p", "--port", help="TCP port to connect to")]
RebindSymbolsOption = Annotated[bool, typer.Option("-r", "--rebind-symbols", help="reload all symbols upon connection")]
LoadAllLibrariesOption = Annotated[bool, typer.Option("-l", "--load-all-libraries", help="load all libraries")]
StartupFilesOption = Annotated[
    list[Path] | None,
    typer.Option(
        "-f",
        "--startup-files",
        exists=True,
        help="File(s) (python) to run on session start. Multiple files can be provided.",
    ),
]
MountOption = Annotated[
    bool, typer.Option("--mount", help="mount the served path locally and reveal it in your file manager")
]
BindHostOption = Annotated[str, typer.Option("--host", help="local interface to bind")]
ReadonlyOption = Annotated[bool, typer.Option("--readonly", help="expose the path read-only")]
_BIND_PORT_HELP = "local TCP port (0 picks a free port)"

# pretty_exceptions_enable=False: keep the plain tracebacks the CLI always had
rpcclient = typer.Typer(add_completion=False, pretty_exceptions_enable=False)
rpclocal = typer.Typer(add_completion=False, pretty_exceptions_enable=False)
rpcdav = typer.Typer(add_completion=False, pretty_exceptions_enable=False)


@rpclocal.command()
def _rpclocal(startup_files: StartupFilesOption = None) -> None:
    """connect to a local machine"""
    manager = ClientManager()

    async def _connect() -> int:
        client = await manager.create(mode="local")
        return client.id

    cid = run_in_loop(_connect())

    Console(manager).interactive(switch_cid=cid, startup_files=tuple(map(str, startup_files or ())))


async def _connect_client(
    manager: ClientManager, hostname: str, port: int, rebind_symbols: bool, load_all_libraries: bool
):
    client = await manager.create(hostname=hostname, port=port)
    if isinstance(client, DarwinClient):
        if rebind_symbols:
            await client.rebind_symbols()
        if load_all_libraries:
            await client.load_all_libraries()
    return client


@rpcclient.callback(invoke_without_command=True)
def _rpcclient(
    ctx: typer.Context,
    hostname: Annotated[str | None, typer.Argument(metavar="[HOSTNAME]")] = None,
    port: PortOption = DEFAULT_PORT,
    rebind_symbols: RebindSymbolsOption = False,
    load_all_libraries: LoadAllLibrariesOption = False,
    startup_files: StartupFilesOption = None,
) -> None:
    """
    Start the console.
    If HOSTNAME is provided, connect immediately.
    Otherwise, start without a connection.
    You can connect later from the console.
    Provide a subcommand (e.g. `webdav`) to run it against HOSTNAME instead of the console.
    """
    manager = ClientManager()
    ctx.obj = {
        "manager": manager,
        "hostname": hostname,
        "port": port,
        "rebind_symbols": rebind_symbols,
        "load_all_libraries": load_all_libraries,
    }

    if ctx.invoked_subcommand is not None:
        return

    cid = None
    if hostname:
        client = run_in_loop(_connect_client(manager, hostname, port, rebind_symbols, load_all_libraries))
        cid = client.id

    Console(manager).interactive(switch_cid=cid, startup_files=tuple(map(str, startup_files or ())))


_DISCONNECT_HEARTBEAT_INTERVAL = 5.0


async def _wait_for_disconnect(client: CoreClient) -> None:
    """Block until the RPC connection to the target drops.

    The WebDAV server bridges every request to ``client``; if the target goes away (device
    reboot, cable pull, server killed) the mount would otherwise keep serving errors until the
    user hits Ctrl-C. ``ClientEvent.TERMINATED`` fires the moment an in-flight call fails, and a
    periodic liveness probe catches a disconnect that happens while the mount is idle.
    """
    loop = asyncio.get_running_loop()
    terminated = asyncio.Event()
    client.notifier.register_once(ClientEvent.TERMINATED, lambda *_: loop.call_soon_threadsafe(terminated.set))
    while not terminated.is_set():
        try:
            await asyncio.wait_for(terminated.wait(), timeout=_DISCONNECT_HEARTBEAT_INTERVAL)
        except asyncio.TimeoutError:
            try:
                await client.symbols.getpid()
            except Exception:
                return


def _require_mount_tool(mount: bool) -> None:
    """Fail early if ``--mount`` was requested but no WebDAV mount tool is available on this host."""
    if mount and not webdav_mount_supported():
        raise typer.BadParameter(
            "unavailable: no supported WebDAV mount tool found (mount_webdav on macOS, net on Windows, gio on Linux)",
            param_hint="--mount",
        )


def _serve_webdav(
    manager: ClientManager,
    hostname: str,
    port: int,
    rebind_symbols: bool,
    load_all_libraries: bool,
    path: str,
    mount: bool,
    bind_host: str,
    bind_port: int,
    readonly: bool,
) -> None:
    """Connect to HOSTNAME, serve PATH over WebDAV, optionally mount, and block until interrupted."""
    _require_mount_tool(mount)

    async def _setup():
        client = await _connect_client(manager, hostname, port, rebind_symbols, load_all_libraries)
        server = await client.webdav.serve(path, host=bind_host, port=bind_port, readonly=readonly)
        mounted = await mount_webdav_volume(server.url, label=f"rpc-{hostname}-{path}") if mount else None
        return client, server, mounted

    client, server, mounted = run_in_loop(_setup())
    typer.echo(f"WebDAV server serving {path!r} at {server.url}")
    if mounted is not None:
        run_in_loop(reveal_in_file_manager(mounted.reveal_target))
        typer.echo(f"Mounted; revealed {mounted.reveal_target}")
    else:
        if mount:
            typer.echo("Automatic mount is unavailable on this host; open the URL below in your file manager.")
        typer.echo(f"Open this WebDAV URL in your file manager: {server.url}")
    typer.echo("Press Ctrl-C to stop.")

    try:
        run_in_loop(_wait_for_disconnect(client))
        typer.echo(f"Connection to {hostname} lost; stopping.")
    except KeyboardInterrupt:
        pass
    finally:

        async def _teardown() -> None:
            if mounted is not None:
                await unmount_webdav_volume(mounted)
            await server.stop()
            await client.close()

        run_in_loop(_teardown())
        typer.echo("stopped.")


@rpcclient.command()
def webdav(
    ctx: typer.Context,
    path: PathArgument = "/",
    mount: MountOption = False,
    bind_host: BindHostOption = "127.0.0.1",
    bind_port: Annotated[int, typer.Option("--port", help=_BIND_PORT_HELP)] = 0,
    readonly: ReadonlyOption = False,
) -> None:
    """Serve a remote PATH (default: /) over WebDAV for local mounting."""
    obj = ctx.obj
    if not obj["hostname"]:
        raise typer.BadParameter("required: rpcclient HOSTNAME webdav [--mount]", param_hint="HOSTNAME")
    _serve_webdav(
        obj["manager"],
        obj["hostname"],
        obj["port"],
        obj["rebind_symbols"],
        obj["load_all_libraries"],
        path,
        mount,
        bind_host,
        bind_port,
        readonly,
    )


@rpcdav.command()
def _rpcdav(
    hostname: HostnameArgument,
    path: PathArgument = "/",
    port: PortOption = DEFAULT_PORT,
    rebind_symbols: RebindSymbolsOption = False,
    load_all_libraries: LoadAllLibrariesOption = False,
    mount: MountOption = False,
    bind_host: BindHostOption = "127.0.0.1",
    bind_port: Annotated[int, typer.Option("--bind-port", help=_BIND_PORT_HELP)] = 0,
    readonly: ReadonlyOption = False,
) -> None:
    """Serve a remote HOSTNAME's PATH (default: /) over WebDAV for local mounting."""
    _serve_webdav(
        ClientManager(),
        hostname,
        port,
        rebind_symbols,
        load_all_libraries,
        path,
        mount,
        bind_host,
        bind_port,
        readonly,
    )


if __name__ == "__main__":
    rpcclient()
