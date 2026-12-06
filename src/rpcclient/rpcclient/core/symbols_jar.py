from collections.abc import Iterator
from typing import TYPE_CHECKING, Any, Final, Generic, Literal, TypeVar, overload
from typing_extensions import Self

from rpcclient.core._types import ClientBound
from rpcclient.core.symbol import Symbol
from rpcclient.exceptions import SymbolAbsentError


if TYPE_CHECKING:
    from rpcclient.core.client import CoreClient, RemoteCallArg


SymbolT = TypeVar("SymbolT", bound=Symbol)
SymbolT_co = TypeVar("SymbolT_co", bound=Symbol, covariant=True)


class SymbolsJar(ClientBound["CoreClient[SymbolT_co]"], Generic[SymbolT_co]):
    """The symbols of a client, by name. A name that was not looked up yet gives a `LazySymbol`.

    A `LazySymbol` asks the server (dlsym) when it is first used, and the result is then cached in the jar. Assigning
    an address to a name stores it as a symbol.

    ```python
    p.symbols.strlen("hello")  # <DarwinSymbol: 0x5>
    p.symbols["strlen"]("hello")  # <DarwinSymbol: 0x5>
    p.symbols.my_buf = p.symbols.malloc(8)
    p.symbols["my_buf"] = p.symbols.malloc(8)  # the same
    "my_buf" in p.symbols  # True
    del p.symbols.my_buf
    ```
    """

    __slots__ = ("_client", "_dict")

    def __init__(self, client: "CoreClient[SymbolT_co]") -> None:
        self._client = client
        self._dict: dict[str, SymbolT_co] = {}

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self._dict!r}>"

    async def get_lazy(self, name: str) -> SymbolT_co:
        """Look `name` up on the server now, cache it in the jar and return it.

        A name that is not loaded raises `SymbolAbsentError`.

        ```python
        p.symbols.get_lazy("getpid")  # <DarwinSymbol: 0x18bf64164>
        p.symbols.get_lazy("no_such_symbol")  # SymbolAbsentError: no such loaded symbol: no_such_symbol
        ```
        """
        sym = await self._client.dlsym(self._client._dlsym_global_handle, name)
        if sym == 0:
            raise SymbolAbsentError(f"no such loaded symbol: {name}")
        self._dict[name] = self._client.symbol(sym)
        return self._dict[name]

    def __iter__(self) -> Iterator[str]:
        return iter(self._dict)

    def __len__(self) -> int:
        return len(self._dict)

    def __getitem__(self, key: str) -> "SymbolT_co | LazySymbol[SymbolT_co]":
        if key not in self._dict:
            return LazySymbol(self._client, key)
        return self._dict[key]

    def __getattr__(self, key: str) -> "SymbolT_co | LazySymbol[SymbolT_co]":
        if key == "setindex":
            # the console turns `jar[name] = value` into `jar.setindex(name, value)` if there is such an attribute
            raise AttributeError(key)
        return self.__getitem__(key)

    def __setitem__(self, key: str, value: int) -> None:
        if key in self.__slots__:
            super().__setattr__(key, value)
        else:
            self._dict[key] = self._client.symbol(value)

    __setattr__ = __setitem__

    def __delitem__(self, key: str) -> None:
        del self._dict[key]

    __delattr__ = __delitem__

    def __sub__(self, other: Self) -> Self:
        retval = type(self)(self._client)
        for k1, v1 in self._dict.items():
            if k1 not in other:
                retval._dict[k1] = v1
        return retval

    def __add__(self, other: Self) -> Self:
        retval = type(self)(self._client)
        retval._dict.update(other._dict)
        retval._dict.update(self._dict)
        return retval


class LazySymbol(Generic[SymbolT_co]):
    """A symbol name that is looked up on the server only when it is used: called, indexed, resolved or awaited.

    This is what `p.symbols.<name>` gives in a script. The console resolves it for you, so there `p.symbols.getpid`
    is already a symbol; wrap the expression in `...( )` to keep the lazy handle.

    ```python
    lazy = ...(p.symbols.getpgrp)
    lazy  # <LazySymbol 'getpgrp' of <MacosClient: 28239 | rpcserver_macosx>>
    lazy.name  # 'getpgrp'
    ```
    """

    def __init__(self, client: "CoreClient[SymbolT_co]", name: str) -> None:
        self._client: Final[CoreClient[SymbolT_co]] = client
        self.name: Final[str] = name

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.name!r} of {self._client}>"

    def __await__(self):
        # Make the lazy handle a first-class awaitable so `await p.symbols.errno` yields the
        # resolved symbol, and so the REPL (smart_await) auto-resolves it into a real symbol.
        return self.resolve().__await__()

    async def resolve(self) -> SymbolT_co:
        """Look the name up on the server and return the symbol. An unknown name raises `SymbolAbsentError`.

        ```python
        lazy = ...(p.symbols.getpgrp)
        lazy.resolve()  # <DarwinSymbol: 0x18bf6584c>
        ```
        """
        return await self._client.symbols.get_lazy(self.name)

    async def getindex(self, index: int, *indices: int) -> SymbolT_co:
        """Resolve the symbol and read item `index` from it (see `Symbol.getindex()`).

        ```python
        lazy = ...(p.symbols.errno)
        lazy.getindex(0)  # the current errno, as a symbol
        ```
        """
        return await (await self.resolve()).getindex(index, *indices)

    async def setindex(self, index: int, value) -> None:
        """Resolve the symbol and write `value` as item `index` of it (see `Symbol.setindex()`).

        ```python
        lazy = ...(p.symbols.errno)
        lazy.setindex(0, 0)
        lazy.getindex(0)  # <DarwinSymbol: 0x0>
        ```
        """
        await (await self.resolve()).setindex(index, value)

    @overload
    async def call(
        self,
        *args: "RemoteCallArg",
        return_float64: Literal[False] = False,
        return_float32: Literal[False] = False,
        return_raw: Literal[False] = False,
        va_list_index: int | None = None,
    ) -> SymbolT_co: ...
    @overload
    async def call(
        self, *args: "RemoteCallArg", return_float64: Literal[True], va_list_index: int | None = None
    ) -> float: ...
    @overload
    async def call(
        self, *args: "RemoteCallArg", return_float32: Literal[True], va_list_index: int | None = None
    ) -> float: ...
    @overload
    async def call(
        self, *args: "RemoteCallArg", return_raw: Literal[True], va_list_index: int | None = None
    ) -> Any: ...
    @overload
    async def call(self, *args: "RemoteCallArg", **kwargs) -> float | Self | Any: ...
    async def call(self, *args: "RemoteCallArg", **kwargs) -> float | Self | Any:
        """Resolve the symbol and call it as a function (see `Symbol.call()`). Calling the object does the same.

        ```python
        lazy = ...(p.symbols.strlen)
        lazy.call("hello")  # <DarwinSymbol: 0x5>
        lazy("hello")  # <DarwinSymbol: 0x5>
        ```
        """
        sym = await self.resolve()
        return await sym.call(*args, **kwargs)

    __call__ = call
