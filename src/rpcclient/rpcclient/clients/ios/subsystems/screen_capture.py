from collections import namedtuple
from typing import TYPE_CHECKING, Generic

from rpcclient.clients.darwin._types import DarwinSymbolT_co
from rpcclient.core._types import ClientBound


if TYPE_CHECKING:
    from rpcclient.clients.ios.client import IosClient

CGRect = namedtuple("CGRect", "x0 y0 x1 y1")


class ScreenCapture(ClientBound["IosClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    """Screen capture utilities."""

    def __init__(self, client: "IosClient[DarwinSymbolT_co]") -> None:
        self._client = client

    async def main_display(self) -> DarwinSymbolT_co:
        """Return the main CADisplay instance.

        ```python
        p.load_framework("QuartzCore")  # the subsystem does not load it
        p.screen_capture.main_display().objc_call("name").py()  # 'LCD'
        ```
        """
        return await (await self._client.symbols.objc_getClass("CADisplay")).objc_call("mainDisplay")

    async def bounds(self) -> CGRect:
        """Return the main display bounds.

        `x0`/`y0` are the origin; `x1`/`y1` hold the width and height, in pixels.

        ```python
        p.load_framework("QuartzCore")  # the subsystem does not load it
        p.screen_capture.bounds()  # e.g. CGRect(x0=0.0, y0=0.0, x1=1290.0, y1=2796.0)
        ```
        """
        result = await (await type(self).main_display(self)).objc_call_raw("bounds")
        return CGRect(x0=result.d0, y0=result.d1, x1=result.d2, y1=result.d3)

    async def screenshot(self) -> bytes:
        """Return a PNG screenshot of the current screen.

        ```python
        p.load_framework("UIKit")  # the subsystem does not load it
        open("/tmp/screen.png", "wb").write(p.screen_capture.screenshot())
        ```
        """
        return await (
            await self._client.symbols.UIImagePNGRepresentation(await self._client.symbols._UICreateScreenUIImage())
        ).py(bytes)
