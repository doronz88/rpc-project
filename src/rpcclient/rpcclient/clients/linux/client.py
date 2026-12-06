from typing import cast

from rpcclient.clients.linux.structs import utsname
from rpcclient.core._types import SymbolT_co
from rpcclient.core.client import CoreClient
from rpcclient.core.symbol import Symbol
from rpcclient.utils import cached_async_method


class LinuxClient(CoreClient[SymbolT_co]):
    @cached_async_method
    async def get_uname(self) -> utsname:
        """Get the utsname struct from remote. It is fetched once and then cached.

        ```python
        uname = p.get_uname()
        uname.sysname  # 'Linux'
        uname.machine  # e.g. 'x86_64'
        ```
        """
        async with self.safe_calloc(utsname.SIZE) as uname:
            assert await self.symbols.uname(uname) == 0
            return await uname.parse(utsname)

    def symbol(self, symbol: int) -> SymbolT_co:
        """Get a `Symbol` for the given address (or any integer value).

        ```python
        p.symbol(0x100000000)  # <Symbol: 0x100000000>
        ```
        """
        return cast(SymbolT_co, Symbol(symbol, self))
