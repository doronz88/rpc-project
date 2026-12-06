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
        """Wait for a remote process to change state and return status.

        Only children of the server can be waited for. `flags` takes the waitpid(2) options (1 is WNOHANG).

        ```python
        p.processes.waitpid(pid, 1)  # 0 while the child is still running
        ```
        """
        async with self._client.safe_malloc(8) as stat_loc:
            err = (await self._client.symbols.waitpid(pid, stat_loc, flags)).c_int64
            if err == -1:
                raise BadReturnValueError(f"waitpid(): returned {err} ({await self._client.get_last_error()})")
            return int(await stat_loc.getindex(0))
