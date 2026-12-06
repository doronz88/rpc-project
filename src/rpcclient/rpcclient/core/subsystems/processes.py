from rpcclient.core._types import ClientBound, ClientT_co
from rpcclient.core.structs.consts import SIGTERM
from rpcclient.exceptions import BadReturnValueError


class Processes(ClientBound[ClientT_co]):
    def __init__(self, client: ClientT_co) -> None:
        """
        process manager
        :param rpcclient.darwin_client.Client client: client
        """
        self._client = client

    async def kill(self, pid: int, sig: int = SIGTERM) -> None:
        """Send a signal to a remote process.

        ```python
        result = p.spawn(["/bin/sleep", "60"], stdin="", stdout=None, background=True)
        p.processes.kill(result.pid, SIGKILL)  # SIGTERM when no signal is given
        ```
        """
        if await self._client.symbols.kill(pid, sig) != 0:
            raise BadReturnValueError(f"kill({pid}, {sig}) failed ({await self._client.get_last_error()})")

    async def waitpid(self, pid: int, flags: int = 0) -> int:
        """Wait for a child of the server to change state and return its wait status, as waitpid(2) fills it.

        `flags` takes the waitpid(2) options (1 is WNOHANG, which gives 0 while the child is still running).

        The server reaps the children of `spawn(..., background=True)` itself, so their status is normally lost:
        once such a child has exited this raises `BadReturnValueError` (No child processes). A blocking call does
        return when the child exits, by raising that error, unless it happens to collect the status before the
        server does. The status of a foreground `spawn()` is the `error` of its result.

        ```python
        p.processes.waitpid(pid, 1)  # 0 while the child is still running
        ```
        """
        # zeroed: with WNOHANG nothing is written while the child is still running
        async with self._client.safe_calloc(8) as stat_loc:
            err = (await self._client.symbols.waitpid(pid, stat_loc, flags)).c_int64
            if err == -1:
                raise BadReturnValueError(f"waitpid(): returned {err} ({await self._client.get_last_error()})")
            return int(await stat_loc.getindex(0))
