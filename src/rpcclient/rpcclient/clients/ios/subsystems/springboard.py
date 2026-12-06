from collections import namedtuple
from typing import TYPE_CHECKING, Generic

from rpcclient.clients.darwin._types import DarwinSymbolT_co
from rpcclient.core._types import ClientBound
from rpcclient.exceptions import RpcFailedLaunchingAppError


if TYPE_CHECKING:
    from rpcclient.clients.ios.client import IosClient

ScreenLockStatus = namedtuple("ScreenLockStatus", ["lock", "passcode"])


class SpringBoard(ClientBound["IosClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    """SpringBoardServices helpers."""

    def __init__(self, client: "IosClient[DarwinSymbolT_co]") -> None:
        self._client = client

    async def get_spring_board_server_port(self) -> int:
        """Return the SpringBoard server port.

        ```python
        p.load_framework("SpringBoardServices")  # the subsystem does not load it
        p.springboard.get_spring_board_server_port()  # a mach port name, e.g. 0xf13
        ```
        """
        return await self._client.symbols.SBSSpringBoardServerPort()

    async def launch_application(self, bundle_identifier: str) -> None:
        """Launch an app via SpringBoardServices.

        Raises RpcFailedLaunchingAppError when SpringBoard refuses to launch it.

        ```python
        p.load_framework("SpringBoardServices")  # the subsystem does not load it
        p.springboard.launch_application("com.apple.Preferences")
        ```
        """
        err = await self._client.symbols.SBSLaunchApplicationWithIdentifier(await self._client.cf(bundle_identifier), 0)
        if err != 0:
            raise RpcFailedLaunchingAppError(
                f"SBSLaunchApplicationWithIdentifier failed with: error code {err} - "
                f"{await (await self._client.symbols.SBSApplicationLaunchingErrorString(err)).py()}"
            )

    async def get_screen_lock_status(self) -> ScreenLockStatus:
        """Return lockscreen and passcode status via SpringBoardServices.

        ```python
        p.load_framework("SpringBoardServices")  # the subsystem does not load it
        status = p.springboard.get_screen_lock_status()  # e.g. ScreenLockStatus(lock=True, passcode=False)
        status.lock
        ```
        """
        server_port = await self.get_spring_board_server_port()
        async with self._client.safe_malloc(8) as p_is_lock, self._client.safe_malloc(8) as p_is_passcode:
            await p_is_lock.setindex(0, 0)
            await p_is_passcode.setindex(0, 0)
            await self._client.symbols.SBGetScreenLockStatus(server_port, p_is_lock, p_is_passcode)
            return ScreenLockStatus(await p_is_lock.getindex(0) == 1, await p_is_passcode.getindex(0) == 1)

    async def open_sensitive_url_and_unlock(self, url: str, unlock: bool = True) -> None:
        """Open a URL with the system handler, optionally unlocking.

        ```python
        p.load_framework("SpringBoardServices")  # the subsystem does not load it
        p.springboard.open_sensitive_url_and_unlock("prefs:root=General")
        ```
        """
        screen_lock_status = await self.get_screen_lock_status()
        if not unlock and screen_lock_status.lock:
            if screen_lock_status.passcode:
                raise RpcFailedLaunchingAppError(
                    "cannot open url while screen is locked with passcode. you must unlock device first"
                )
            raise RpcFailedLaunchingAppError("cannot open url while screen is locked, use unlock=True parameter")
        cf_url_ref = await (await self._client.symbols.objc_getClass("NSURL")).objc_call(
            "URLWithString:", await self._client.cf(url)
        )
        if not await self._client.symbols.SBSOpenSensitiveURLAndUnlock(cf_url_ref, unlock):
            raise RpcFailedLaunchingAppError("SBSOpenSensitiveURLAndUnlock failed")
