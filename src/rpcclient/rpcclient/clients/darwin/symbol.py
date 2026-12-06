from typing import TYPE_CHECKING, Any
from typing_extensions import Self

from osstatus.cache import ErrorCode, get_possible_error_codes

from rpcclient.clients.darwin.common import CfSerializable, CfSerializableAny, CfSerializableT
from rpcclient.core.client import RemoteCallArg
from rpcclient.core.symbol import AbstractSymbol, Symbol
from rpcclient.exceptions import UnrecognizedSelectorError
from rpcclient.utils import assert_cast, readonly


if TYPE_CHECKING:
    from rpcclient.clients.darwin.client import DarwinClient
    from rpcclient.clients.darwin.objective_c.objective_c_symbol import ObjectiveCSymbol
    from rpcclient.clients.darwin.subsystems.processes import Region


class AbstractDarwinSymbol(AbstractSymbol):
    @readonly
    def _client(self) -> "DarwinClient[DarwinSymbol]": ...

    async def _objc_call(self, selector: str, *params, **kwargs) -> Any:
        """call an objc method on a given object"""
        sel = await self._client.symbols.sel_getUid(selector)
        if not await self._client.symbols.objc_msgSend(
            self, await self._client.symbols.sel_getUid("respondsToSelector:"), sel
        ):
            raise UnrecognizedSelectorError(f"unrecognized selector '{selector}' sent to class")

        return await self._client.symbols.objc_msgSend(self, sel, *params, **kwargs)

    async def objc_call(self, selector: str, *params: RemoteCallArg, va_list_index: int | None = None) -> Self:
        """call an objc method on a given object and return a symbol

        A selector the object does not respond to raises `UnrecognizedSelectorError`.

        ```python
        s = p.cf("a,b")
        s.objc_call("length")  # <DarwinSymbol: 0x3>
        s.objc_call("uppercaseString").py()  # 'A,B'
        s.objc_call("componentsSeparatedByString:", p.cf(",")).py()  # ['a', 'b']
        ```
        """
        return await self._objc_call(selector, *params, va_list_index=va_list_index)

    async def objc_call_raw(self, selector: str, *params: RemoteCallArg, **kwargs) -> Any:
        """call an objc method on a given object and return the raw return registers

        Use it for methods that return a float or a small struct: on arm64 the result has `x0`-`x7` and `d0`-`d7`.

        ```python
        p.cf(1.5).objc_call_raw("doubleValue").d0  # 1.5
        ```
        """
        return await self._objc_call(selector, *params, **kwargs, return_raw=True)

    async def py(
        self, typ: type[CfSerializableT] | tuple[type[CfSerializableT], ...] = CfSerializableAny
    ) -> CfSerializableT:
        """get a python object from a core foundation one

        The object has to be made of plist types (see `DarwinClient.decode_cf()`). Address 0 gives None.

        ```python
        p.cf({"a": [1, 2.5, True]}).py()  # {'a': [1, 2.5, True]}
        p.cf(5).py(int)  # 5
        p.cf(5).py(str)  # AssertionError
        ```

        :param typ: Ensure that the returned Python object is of the given type.
        """
        return assert_cast(typ, await self._client.decode_cf(self) if self != 0 else None)

    async def region(self) -> "Region | None":
        """get corresponding region

        This is the memory region of the server process that holds this address, or None if there is none.

        ```python
        region = p.symbols.malloc(8).region()
        region.region_type  # 'Malloc'
        region.protection  # 'rw-'
        ```
        """
        proc = await self._client.processes.get_by_pid(await self._client.get_pid())
        for region in await proc.get_regions():
            if (self >= region.start) and (self <= region.end):
                return region

    async def get_cfdesc(self, typ: type[CfSerializableT] = CfSerializableAny) -> CfSerializableT:
        """
        Get output from CFCopyDescription()

        Address 0 gives None.

        ```python
        p.cf("hello").get_cfdesc(str)  # '<CFString 0x1031cde40 [0x1edd4cfc8]>{contents = "hello"}'
        ```

        :return: CFCopyDescription()'s output as a string
        """
        if self == 0:
            return assert_cast(typ, None)
        return await (await self._client.symbols.CFCopyDescription(self)).py(typ)

    async def cfdesc(self) -> CfSerializable:
        """
        Get output from CFCopyDescription()

        ```python
        p.cf("hello").cfdesc()  # '<CFString 0x1031cde40 [0x1edd4cfc8]>{contents = "hello"}'
        ```

        :return: CFCopyDescription()'s output as a string
        """
        return await self.get_cfdesc()

    @property
    def osstatus(self) -> list[ErrorCode] | None:
        """Get possible translation to given error code by querying osstatus

        The result is a list of `osstatus` `ErrorCode` records, or None when the value is no known error code.

        ```python
        [code.name for code in p.symbol(0xE00002C2).osstatus]  # ['kIOReturnBadArgument']
        "paramErr" in [code.name for code in p.symbol(-50).osstatus]  # True
        ```
        """
        # error codes are mostly negative, while a symbol holds the unsigned 64-bit value
        candidates = [int(self), self.c_int64]
        if self <= 0xFFFFFFFF:
            candidates.append(self.c_int32)
        for candidate in candidates:
            if (codes := get_possible_error_codes(candidate)) is not None:
                return codes
        return None


class DarwinSymbol(Symbol, AbstractDarwinSymbol):
    @readonly
    def _client(self) -> "DarwinClient[Self]": ...

    def __init__(self, value: int, client: "DarwinClient[Self]") -> None:
        super().__init__(value, client)

    @property
    def objc_symbol(self) -> "ObjectiveCSymbol[Self]":
        """
        Get an ObjectiveC symbol of the same address

        ```python
        d = p.cf({"a": 1}).objc_symbol
        d.objectForKey_(p.cf("a")).py()  # 1
        ```

        :return: Object representing the ObjectiveC symbol
        """
        return self._client.objc_symbol(self)

    @property
    def stripped_value(self) -> Self:
        """Remove PAC upper bits

        ```python
        p.symbol(0x8000000180001234).stripped_value  # <DarwinSymbol: 0x180001234>
        ```
        """
        return self._client.symbol(self & 0xFFFFFFFFF)
