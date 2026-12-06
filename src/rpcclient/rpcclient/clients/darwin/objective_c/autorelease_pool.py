from collections import UserList
from dataclasses import dataclass
from typing import TYPE_CHECKING, Annotated
from typing_extensions import Self

from bytestruct import BinaryStruct, PaddedString, u32, u64

from rpcclient.clients.darwin._types import DarwinClientT_co, DarwinSymbolT, DarwinSymbolT_co
from rpcclient.core._types import ClientBound


if TYPE_CHECKING:
    from rpcclient.clients.darwin.client import DarwinClient


SIZEOF_PAGE_DATA = 0x38


@dataclass
class AutoreleasePoolPageData(BinaryStruct):
    m0: u32
    m1: Annotated[str, PaddedString(12)]
    next: u64
    thread: u64
    parent: u64
    child: u64
    depth: u32
    hiwat: u32


class AutoreleasePool(UserList[DarwinSymbolT], ClientBound["DarwinClient[DarwinSymbolT]"]):
    """
    A list-like container for `DarwinSymbol` objects representing one Objective-C autorelease pool.
    """

    def __init__(self, client: "DarwinClient[DarwinSymbolT]", address: DarwinSymbolT, mask: int) -> None:
        """
        Initialize `AutoreleasePool`.

        :param client:
        :param address: address of the pool start.
        """
        super().__init__()
        self._client = client
        self.address: DarwinSymbolT = address
        self.end: DarwinSymbolT = address + 8
        self._mask: int = mask

    @classmethod
    async def create(
        cls, client: "DarwinClient[DarwinSymbolT]", address: DarwinSymbolT
    ) -> "AutoreleasePool[DarwinSymbolT]":
        """Create an `AutoreleasePool` for the pool that starts at `address` (a pool token) and read its objects.

        `AutorelesePoolCtx.get_autorelease_pool()` and `p.get_autorelease_pools()` call this for you.

        ```python
        from rpcclient.clients.darwin.objective_c.autorelease_pool import AutoreleasePool
        token = p.symbols.objc_autoreleasePoolPush()
        p.cf("temp")
        AutoreleasePool.create(p, token)  # <AutoreleasePool 0x7689010058 contains 1 objects>
        p.symbols.objc_autoreleasePoolPop(token)
        ```
        """
        mask = await client.symbols.objc_debug_autoreleasepoolpage_ptr_mask.getindex(0)
        pool = cls(client, address, mask)
        await pool.refresh()
        return pool

    async def refresh(self) -> None:
        """
        refresh the content of of the `AutoreleasePool` object to reflect the current state of the actual pool

        ```python
        async with await p.create_autorelease_pool_ctx() as ctx:
            pool = await ctx.get_autorelease_pool()
            await p.cf("temp")
            await pool.refresh()
            print(len(pool))  # 1
        ```
        """
        self.clear()
        await get_autorelease_pool_end(self._client)  # to solve autorelease pool bug
        page_sym = await find_page_for_address(self.address)
        page = await page_sym.parse(AutoreleasePoolPageData)
        next_address = self.address + 8
        while (await next_address.getindex(0)).c_int64 not in [
            0,
            0xA3A3A3A3,
            0xA3A3A3A3A3A3A3A3,
        ] or next_address == page.next:
            if next_address == page.next:
                if page.child == 0:
                    break
                child = self._client.symbol(page.child)
                next_address = child + SIZEOF_PAGE_DATA
                page = await child.parse(AutoreleasePoolPageData)
                continue
            self.append(await next_address.getindex(0) & self._mask)
            next_address += 8
        self.end = next_address

    def __repr__(self) -> str:
        """
        Return human-readable representation showing pool name and object count.

        :return: String representation of the pool
        """
        return f"<{self.__class__.__name__} {hex(self.address)} contains {len(self)} objects>"

    async def display(self) -> str:
        """Describe the pool: a header line, then one line per object with its index, address and class name.

        ```python
        async with await p.create_autorelease_pool_ctx() as ctx:
            await p.cf("temp")
            pool = await ctx.get_autorelease_pool()
            print(await pool.display())
        # AutoreleasePool 0xad90803e8:
        # #0:     0xad908c0f0     __NSCFString
        ```
        """
        output = f"{self.__class__.__name__} {hex(self.address)}:\n"
        for idx, sym in enumerate(self):
            class_name = await (await self._client.symbols.class_getName(await sym.objc_call("class"))).peek_str()
            output += f"#{idx}:\t0x{sym:x}\t{class_name}\n"

        return output

    def __str__(self) -> str:
        """
        Return string representation showing pool name all of the objects inside.

        :return: String representation of the pool
        """
        return self.__repr__()


class AutorelesePoolCtx(ClientBound[DarwinClientT_co]):
    """
    Context manager to create and drain an Objective-C `NSAutoreleasePool`.

    On enter: creates a new pool.
    On exit: drains (releases) the pool.

    ```python
    async with await p.create_autorelease_pool_ctx() as ctx:
        await p.cf("temp")  # autoreleased objects created here are released when the block ends
    ```
    """

    def __init__(self, client: DarwinClientT_co) -> None:
        """
        Initialize `AutorelesePoolCtx`.

        :param client:
        """
        self._client = client
        self._pool = None

    async def __aenter__(self) -> Self:
        """
        Ensure a fresh pool exists when entering `with` block.

        :return: Self reference for the context manager
        """
        await self._create()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        """
        Drain the pool when exiting `with` block.
        """
        await self.drain()

    async def _create(self) -> None:
        """
        Create the pool if not already present.
        """
        if self._pool is None:
            self._pool = await self._client.symbols.objc_autoreleasePoolPush()

    async def drain(self) -> None:
        """
        Drain (release) the current autorelease pool if it exists, then clear it.

        Leaving the `async with` block calls it; call it yourself to drain earlier.

        ```python
        async with await p.create_autorelease_pool_ctx() as ctx:
            await p.cf("temp")
            await ctx.drain()
            print(await ctx.get_autorelease_pool())  # None
        ```
        """
        if self._pool is not None:
            await self._client.symbols.objc_autoreleasePoolPop(self._pool)
            self._pool = None

    async def get_autorelease_pool(self) -> AutoreleasePool | None:
        """
        Return an `AutoreleasePool` object representing the current pool.

        The result is a list of the objects in the pool, as symbols.

        ```python
        async with await p.create_autorelease_pool_ctx() as ctx:
            await p.cf("temp")
            pool = await ctx.get_autorelease_pool()
            print(pool)  # <AutoreleasePool 0x7689010058 contains 1 objects>
            print(await pool[0].objc_call("length"))  # 0x4
        ```

        :return: `AutoreleasePool` instance if pool is initialized, else None
        """
        if self._pool is not None:
            return await AutoreleasePool.create(self._client, self._pool)
        return None


async def get_autorelease_pool_end(client: "DarwinClient[DarwinSymbolT_co]") -> "DarwinSymbolT_co":
    """
    Retreive the end of the autorelease pool.

    :param client:
    :return: `DarwinSymbol` representing the end of the pool
    """
    end = await client.symbols.objc_autoreleasePoolPush()
    await client.symbols.objc_autoreleasePoolPop(end)
    return end


async def find_page_for_address(address: "DarwinSymbolT_co") -> "DarwinSymbolT_co":
    """
    Find the page for a given address inside of the thread's autorelease pool.

    :param client:
    :param address: An address inside of the autorelease pool
    :return: `DarwinSymbol` representing page
    """
    current = address - SIZEOF_PAGE_DATA
    while await current.peek(4) != b"\xa1\xa1\xa1\xa1":
        current -= 8
    return current


async def find_hot_page(client: "DarwinClient[DarwinSymbolT_co]") -> DarwinSymbolT_co:
    """
    Find the current hot page of the thread's autorelease pool.

    :param client:
    :return: `DarwinSymbol` representing the end of the pool
    """
    return await find_page_for_address(await get_autorelease_pool_end(client))


async def find_first_page(client: "DarwinClient[DarwinSymbolT_co]") -> DarwinSymbolT_co:
    """
    Find the current first page of the thread's autorelease pool.

    :param client:
    :return: `DarwinSymbol` representing the end of the pool
    """
    page_sym = await find_hot_page(client)
    page = await page_sym.parse(AutoreleasePoolPageData)
    while page.parent != 0:
        page_sym = client.symbol(page.parent)
        page = await page_sym.parse(AutoreleasePoolPageData)
    return page_sym


async def get_autorelease_pools(client: "DarwinClient[DarwinSymbolT]") -> list[AutoreleasePool[DarwinSymbolT]]:
    """
    Get and parse all autorelease pools currently in the thread.

    :param client:
    :return: List of `AutoreleasePool` instances found in the dump
    """
    end = await get_autorelease_pool_end(client)
    page_sym = await find_first_page(client)
    if page_sym + SIZEOF_PAGE_DATA == end:
        # nothing was pushed: reading a pool here would walk past the end and never get back to it
        return []
    pool = await AutoreleasePool.create(client, page_sym + SIZEOF_PAGE_DATA)
    pools: list[AutoreleasePool] = [pool]
    while pool.end != end:
        pool = await AutoreleasePool.create(client, pool.end)
        pools.append(pool)
    return pools


async def get_current_autorelease_pool(client: "DarwinClient[DarwinSymbolT]") -> AutoreleasePool[DarwinSymbolT]:
    """
    Get the most recently created autorelease pool.

    :param client:
    :return: The last `AutoreleasePool` in the list (most recent)
    :raises IndexError: if no pools are found
    """
    return (await get_autorelease_pools(client))[-1]
