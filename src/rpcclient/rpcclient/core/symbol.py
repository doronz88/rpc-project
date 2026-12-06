import abc
import ctypes
import os
import struct
from collections.abc import Coroutine, Generator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any, Literal, TypeVar, cast, final, overload
from typing_extensions import Self

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_LITTLE_ENDIAN, Cs, CsInsn

from rpcclient.core.structs.generic import DL_INFO_SIZE, Dl_info, RecordT, parse_dl_info
from rpcclient.protos.rpc_pb2 import ARCH_ARM64
from rpcclient.utils import readonly


if TYPE_CHECKING:
    from rpcclient.core.client import CoreClient, RemoteCallArg


ADDRESS_SIZE_TO_STRUCT_FORMAT = {1: "B", 2: "H", 4: "I", 8: "Q"}
RETVAL_BIT_COUNT = 64


SymbolT_co = TypeVar("SymbolT_co", bound="Symbol", covariant=True)


class AbstractSymbol(int, abc.ABC):
    """Abstract wrapper for a remote symbol object"""

    @final
    def __new__(cls, value: int, *args, **kwargs) -> Self:
        if not isinstance(value, int):
            raise TypeError(f"expected int, got {type(value).__qualname__}")

        value &= 0xFFFFFFFFFFFFFFFF

        return super().__new__(cls, value)

    @abc.abstractmethod
    def _symbol_from_value(self, value: int) -> Self:
        """
        Returns the given value as a symbol.
        The symbol's type can change depending on the value and/or the symbol's state.

        :param value: Symbol address
        :return: Symbol object.
        :rtype: Symbol
        """

    @contextmanager
    def change_item_size(self, new_item_size: int) -> Generator[None]:
        """
        Temporarily change item size

        The item size is the number of bytes (1, 2, 4 or 8) an index read or write covers.

        ```python
        buf = p.symbols.malloc(8)
        buf.poke(bytes([1, 2, 3, 4, 5, 6, 7, 8]))
        with buf.change_item_size(1):
            print(buf[1])  # 0x2
        buf[0]  # <DarwinSymbol: 0x807060504030201>
        ```

        :param new_item_size: Temporary item size
        """
        save_item_size = self.item_size
        self.item_size = new_item_size
        try:
            yield
        finally:
            self.item_size = save_item_size

    @abc.abstractmethod
    async def peek(self, count: int, offset: int = 0) -> bytes: ...

    @abc.abstractmethod
    async def poke(self, buf: bytes, offset: int = 0) -> Any: ...

    @abc.abstractmethod
    async def peek_str(self, encoding="utf-8") -> str:
        """peek string at given address"""

    def close(self) -> None:
        """Construct compliance."""
        pass

    def seek(self, offset: int, whence: int) -> None:
        """Construct compliance.

        Move the position `read()` and `write()` work at: by `offset` bytes for `os.SEEK_CUR`, or to the absolute
        address `offset` for `os.SEEK_SET`.

        ```python
        import os
        buf = p.symbols.malloc(8)
        buf.poke(b"abcdefgh")
        buf.seek(2, os.SEEK_CUR)
        buf.read(3)  # b'cde'
        buf.seek(buf + 1, os.SEEK_SET)
        buf.read(2)  # b'bc'
        ```
        """
        if whence == os.SEEK_CUR:
            self._offset += offset
        elif whence == os.SEEK_SET:
            self._offset = offset - self
        else:
            raise OSError("Unsupported whence")

    async def read(self, count: int) -> bytes:
        """Construct compliance.

        Peek `count` bytes at the current position and advance it.

        ```python
        buf = p.symbols.malloc(8)
        buf.poke(b"abcdefgh")
        buf.read(3)  # b'abc'
        buf.read(3)  # b'def'
        ```
        """
        val = await (self + self._offset).peek(count)
        self._offset += count
        return val

    async def write(self, buf: bytes) -> None:
        """Construct compliance.

        Poke `buf` at the current position and advance it.

        ```python
        buf = p.symbols.malloc(8)
        buf.write(b"abcd")
        buf.write(b"efgh")
        buf.peek(8)  # b'abcdefgh'
        ```
        """
        val = await (self + self._offset).poke(buf)
        self._offset += len(buf)
        return val

    def tell(self) -> Self:
        """Construct compliance.

        Return the current position as a symbol (an absolute address).

        ```python
        buf = p.symbols.malloc(8)
        buf.read(3)
        buf.tell() - buf  # <DarwinSymbol: 0x3>
        ```
        """
        return self + self._offset

    @property
    @abc.abstractmethod
    def arch(self) -> object: ...

    async def disass(self, size=40) -> list[CsInsn]:
        """peek disassembled lines of 'size' bytes

        The result is a list of capstone instructions (arm64 or x86_64, by the server's architecture).

        ```python
        for insn in p.symbols.getpid.disass(8):
            print(hex(insn.address), insn.mnemonic, insn.op_str)
        ```
        """
        cs = (
            Cs(CS_ARCH_ARM64, CS_MODE_LITTLE_ENDIAN)
            if self.arch == ARCH_ARM64
            # assume x86_64 by default
            else Cs(CS_ARCH_X86, CS_MODE_LITTLE_ENDIAN | CS_MODE_64)
        )

        return list(cs.disasm(await self.peek(size), self))

    @property
    def c_int64(self) -> int:
        """cast to c_int64

        ```python
        p.symbols.open("/nonexistent", O_RDONLY)  # <DarwinSymbol: 0xffffffffffffffff>
        p.symbols.open("/nonexistent", O_RDONLY).c_int64  # -1
        ```
        """
        return ctypes.c_int64(self).value

    @property
    def c_uint64(self) -> int:
        """cast to c_uint64

        ```python
        p.symbol(-1).c_uint64  # 18446744073709551615
        ```
        """
        return ctypes.c_uint64(self).value

    @property
    def c_int32(self) -> int:
        """cast to c_int32

        ```python
        p.symbols.access("/nonexistent", 0).c_int32  # -1
        ```
        """
        return ctypes.c_int32(self).value

    @property
    def c_uint32(self) -> int:
        """cast to c_uint32

        ```python
        p.symbol(0x1FFFFFFFF).c_uint32  # 4294967295
        ```
        """
        return ctypes.c_uint32(self).value

    @property
    def c_int16(self) -> int:
        """cast to c_int16

        ```python
        p.symbol(0x1FFFF).c_int16  # -1
        ```
        """
        return ctypes.c_int16(self).value

    @property
    def c_uint16(self) -> int:
        """cast to c_uint16

        ```python
        p.symbol(0x1FFFF).c_uint16  # 65535
        ```
        """
        return ctypes.c_uint16(self).value

    @property
    def c_bool(self) -> bool:
        """cast to c_bool

        ```python
        p.symbols.isdigit(ord("5")).c_bool  # True
        p.null.c_bool  # False
        ```
        """
        return ctypes.c_bool(self).value

    @abc.abstractmethod
    async def get_dl_info(self) -> Dl_info: ...

    async def dl_info(self) -> Dl_info:
        """Get dladdr()'s answer for this address (same as `get_dl_info()`).

        ```python
        info = p.symbols.malloc.dl_info()
        info.dli_saddr == p.symbols.malloc  # True
        ```
        """
        return await self.get_dl_info()

    async def name(self) -> str:
        """Get the name of the nearest exported symbol at or before this address, as dladdr() reports it.

        ```python
        (p.symbols.malloc + 4).name()  # 'malloc'
        ```
        """
        return (await self.get_dl_info()).dli_sname

    async def filename(self) -> str:
        """Get the path of the image this address is loaded from, as dladdr() reports it.

        ```python
        p.symbols.malloc.filename()  # '/usr/lib/system/libsystem_malloc.dylib'
        ```
        """
        return (await self.get_dl_info()).dli_fname

    @property
    @abc.abstractmethod
    def endianness(self) -> str: ...

    async def getindex(self, index: int, *indices: int) -> Self:
        """Read item `index` (of `item_size` bytes, 8 by default) from this address, as a symbol.

        More indices keep dereferencing: `getindex(0, 1)` is `(*this)[1]`. In the console, `sym[i]` does the same.

        ```python
        buf = p.symbols.malloc(16)
        buf.setindex(1, 0x1122334455667788)
        buf.getindex(1)  # <DarwinSymbol: 0x1122334455667788>
        buf[1]  # <DarwinSymbol: 0x1122334455667788>
        p.symbols.environ.getindex(0, 0).peek_str()  # the first "NAME=value" string of the environment
        ```
        """
        fmt = ADDRESS_SIZE_TO_STRUCT_FORMAT[self.item_size]
        new_symbol = self._symbol_from_value(
            struct.unpack(self.endianness + fmt, await self.peek(self.item_size, offset=index * self.item_size))[0]
        )
        if indices:
            return await new_symbol.getindex(*indices)
        return new_symbol

    async def setindex(self, index: int, value) -> None:
        """Write `value` as item `index` (of `item_size` bytes, 8 by default) at this address.

        In the console, `sym[i] = value` does the same.

        ```python
        buf = p.symbols.malloc(16)
        buf.setindex(1, 5)
        buf[0] = 7
        buf.getindex(0), buf.getindex(1)  # (<DarwinSymbol: 0x7>, <DarwinSymbol: 0x5>)
        ```
        """
        fmt = ADDRESS_SIZE_TO_STRUCT_FORMAT[self.item_size]
        value = struct.pack(self.endianness + fmt, int(value))
        await self.poke(value, offset=index * self.item_size)

    def __getitem__(self, item: int) -> Coroutine[Any, Any, Self]:
        """Read a remote item: ``await sym[i]`` (awaitable alias for ``getindex``)."""
        return self.getindex(item)

    def __setitem__(self, item: int, value) -> None:
        raise TypeError(
            "item assignment can't be awaited; use `await sym.setindex(index, value)` instead of `sym[index] = value`"
        )

    async def parse(self, struct: type[RecordT]) -> RecordT:
        """Parse a fixed-size record from this address.

        ```python
        from rpcclient.clients.darwin.structs import utsname
        buf = p.symbols.malloc(utsname.SIZE)
        p.symbols.uname(buf)
        buf.parse(utsname).sysname  # 'Darwin'
        ```
        """
        return struct.parse(await self.peek(struct.SIZE))

    def __add__(self, other) -> Self:
        try:
            return self._symbol_from_value(int(self) + other)
        except TypeError:
            return int(self) + other

    def __radd__(self, other) -> Self:
        return self.__add__(other)

    def __sub__(self, other) -> Self:
        try:
            return self._symbol_from_value(int(self) - other)
        except TypeError:
            return int(self) - other

    def __rsub__(self, other) -> Self:
        try:
            return self._symbol_from_value(other - int(self))
        except TypeError:
            return other - int(self)

    def __mul__(self, other) -> Self:
        try:
            return self._symbol_from_value(int(self) * other)
        except TypeError:
            return int(self) * other

    def __rmul__(self, other) -> Self:
        return self.__mul__(other)

    def __truediv__(self, other) -> Self:
        return self._symbol_from_value(int(self) / other)

    def __floordiv__(self, other) -> Self:
        return self._symbol_from_value(int(self) // other)

    def __mod__(self, other) -> Self:
        return self._symbol_from_value(int(self) % other)

    def __and__(self, other) -> Self:
        return self._symbol_from_value(int(self) & other)

    def __or__(self, other) -> Self:
        return self._symbol_from_value(int(self) | other)

    def __xor__(self, other) -> Self:
        return self._symbol_from_value(int(self) ^ other)

    def __repr__(self) -> str:
        return f"<{type(self).__name__}: {hex(self)}>"

    def __str__(self) -> str:
        return hex(self)


class Symbol(AbstractSymbol):
    """wrapper for a remote symbol object"""

    @readonly
    def _client(self) -> "CoreClient[Self]": ...

    def __init__(self, value: int, client: "CoreClient[Self]") -> None:
        """
        Create a Symbol object.
        :param value: Symbol address.
        :param client: client.
        :return: Symbol object.
        :rtype: Symbol
        """
        self.retval_bit_count: int = RETVAL_BIT_COUNT
        self.is_retval_signed: bool = True
        self.item_size: int = 8

        # private members
        __class__._client.set(self, client)
        self._offset: int = 0

    def _symbol_from_value(self, value: int) -> Self:
        """
        Returns the given value as a symbol.
        The symbol's type can change depending on the value and/or the symbol's state.

        :param value: Symbol address
        :return: Symbol object.
        :rtype: Symbol
        """
        return type(self)(value, cast("CoreClient", self._client))

    async def peek(self, count: int, offset: int = 0) -> bytes:
        """Read `count` bytes of remote memory, starting `offset` bytes after this address.

        ```python
        buf = p.symbols.malloc(8)
        buf.poke(b"hello")
        buf.peek(3)  # b'hel'
        buf.peek(3, offset=2)  # b'llo'
        ```
        """
        return await self._client.peek(self + offset, count)

    async def poke(self, buf: bytes, offset: int = 0) -> Any:
        """Write `buf` to remote memory, starting `offset` bytes after this address.

        ```python
        buf = p.symbols.malloc(8)
        buf.poke(b"hello")
        buf.poke(b"J", offset=0)
        buf.peek(5)  # b'Jello'
        ```
        """
        return await self._client.poke(self + offset, buf)

    async def peek_str(self, encoding="utf-8") -> str:
        """peek string at given address

        The string is read up to its terminating NUL and decoded with `encoding`.

        ```python
        p.symbols.strerror(ENOENT).peek_str()  # 'No such file or directory'
        ```
        """
        str_len = await self._client.symbols.strlen(self)
        return (await self.peek(str_len)).decode(encoding)

    @property
    def arch(self) -> object:
        """The CPU architecture of the client this symbol belongs to (see `CoreClient.arch`).

        ```python
        p.symbols.malloc.arch == p.arch  # True
        ```
        """
        return self._client.arch

    async def get_dl_info(self) -> Dl_info:
        """Get dladdr()'s answer for this address: the image it is in and the nearest exported symbol.

        An address that is in no loaded image raises (`raise_errno_exception()`).

        ```python
        info = p.symbols.malloc.get_dl_info()
        info.dli_sname  # 'malloc'
        info.dli_fname  # '/usr/lib/system/libsystem_malloc.dylib'
        info.dli_fbase  # the load address of that image, as a symbol
        ```
        """
        async with self._client.safe_malloc(DL_INFO_SIZE) as info:
            if await self._client.symbols.dladdr(self, info) == 0:
                await self._client.raise_errno_exception(f"failed to extract info for: {self}")
            return await parse_dl_info(self._client, await info.peek(DL_INFO_SIZE))

    @property
    def endianness(self) -> str:
        """The `struct` byte-order character index reads and writes use.

        ```python
        p.symbols.malloc.endianness  # '<'
        ```
        """
        return self._client._endianness

    async def resolve(self) -> Self:
        """Return this symbol unchanged.

        This method exists to allow calling `resolve()` on an object that may be either a symbol or a `LazySymbol`.

        ```python
        p.symbols.getpid.resolve() == p.symbols.getpid  # True
        ```
        """
        return self

    @overload
    async def call(
        self,
        *args: "RemoteCallArg",
        return_float64: Literal[False] = False,
        return_float32: Literal[False] = False,
        return_raw: Literal[False] = False,
        va_list_index: int | None = None,
    ) -> Self: ...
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
    async def call(self, *args: "RemoteCallArg", **kwargs) -> "float | Self | Any": ...
    async def call(self, *args: "RemoteCallArg", **kwargs) -> "float | Self | Any":
        """Call this symbol as a function pointer.

        Arguments may be ints (symbols included), floats, strings, bytes, enum members and paths. The result is a
        symbol, unless `return_float64=True` (the function returns a double), `return_float32=True` (a float) or
        `return_raw=True` (get the return registers: `x0`-`x7` and `d0`-`d7` on arm64). For a variadic function, pass
        the index of its first variadic argument as `va_list_index`.

        ```python
        p.symbols.strlen.call("hello")  # <DarwinSymbol: 0x5>
        p.symbols.strlen("hello")  # <DarwinSymbol: 0x5>
        p.symbols.sqrt(16.0, return_float64=True)  # 4.0
        p.symbols.strtof("1.5", 0, return_float32=True)  # 1.5
        out = p.symbols.malloc(64)
        p.symbols.snprintf(out, 64, "%d-%s", 7, "x", va_list_index=3)
        out.peek_str()  # '7-x'
        ```
        """
        return await self._client.call(self, args, **kwargs)

    __call__ = call
