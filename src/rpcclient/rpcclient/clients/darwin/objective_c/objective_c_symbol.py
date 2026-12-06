import asyncio
import concurrent.futures
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic

from pygments import highlight
from pygments.formatters import TerminalTrueColorFormatter
from pygments.lexers import ObjectiveCLexer

from rpcclient.clients.darwin._types import DarwinSymbolT, DarwinSymbolT_co
from rpcclient.clients.darwin.objective_c import objc
from rpcclient.clients.darwin.objective_c.objc import Method
from rpcclient.clients.darwin.objective_c.objective_c_class import BoundObjectiveCMethod, Class
from rpcclient.clients.darwin.symbol import AbstractDarwinSymbol
from rpcclient.core.client import RemoteCallArg
from rpcclient.core.structs.generic import Dl_info
from rpcclient.core.symbols_jar import SymbolsJar
from rpcclient.exceptions import RpcClientException
from rpcclient.utils import get_asyncio_loop, readonly, run_in_loop


if TYPE_CHECKING:
    from rpcclient.clients.darwin.client import DarwinClient


class SettingIvarError(RpcClientException):
    """Raise when trying to set an Ivar too early or when the Ivar doesn't exist."""

    pass


@dataclass
class Ivar(Generic[DarwinSymbolT_co]):
    name: str
    value: DarwinSymbolT_co
    type_: str
    offset: int


class ObjectiveCSymbol(AbstractDarwinSymbol, Generic[DarwinSymbolT_co]):
    """
    Wrapper object for an objective-c symbol.
    Allowing easier access to its properties, methods and ivars.

    An attribute is looked up as an ivar, then a property, then a method of the object, with `_` for each `:` of a
    selector. The class description is loaded on first use (or by `reload()`).

    ```python
    d = p.cf({"a": 1}).objc_symbol
    d.count  # <DarwinSymbol: 0x1>
    d.setObject_forKey_(p.cf(2), p.cf("b"))
    d.py()  # {'a': 1, 'b': 2}
    ```
    """

    _attrs = frozenset({
        "_client",
        "_sym",
        "class_",
        "ivars",
        "methods",
        "properties",
    })

    @readonly
    def _client(self) -> "DarwinClient[DarwinSymbolT_co]": ...

    def __init__(self, value: int, client: "DarwinClient[DarwinSymbolT_co]") -> None:
        """
        Create an ObjectiveCSymbol object.
        :param value: Symbol address.
        :param rpcclient.darwin.client.Client client: client.
        :return: ObjectiveCSymbol object.
        :rtype: ObjectiveCSymbol
        """
        __class__._client.set(self, client)
        self._sym: DarwinSymbolT_co = client.symbol(value)
        self.item_size: int = 8
        self._offset: int = 0
        self.ivars: list[Ivar[DarwinSymbolT_co]] = []
        self.methods: list[Method[DarwinSymbolT_co]] = []
        self.properties: list[objc.Property] = []
        self.class_: Class[DarwinSymbolT_co] | None = None

    def _symbol_from_value(self, value: int) -> DarwinSymbolT_co:
        """
        Returns the gives value as as a DarwinSymbol.
        This static behvaior is needed, as no value can definitely be a valid objc object.
        Because treating a value as an objc address may lead to a segmentation fault, it is safer to treat it as a more general symbol.

        :param value: Symbol address
        :return: DarwinSymbol object.
        :rtype: DarwinSymbol
        """
        return self._client.symbol(value)

    async def peek(self, count: int, offset: int = 0) -> bytes:
        """Read `count` bytes of remote memory, starting `offset` bytes after this address.

        ```python
        utf8 = p.objc_symbol(p.cf("hello").objc_call("UTF8String"))
        utf8.peek(5)  # b'hello'
        ```
        """
        return await self._sym.peek(count, offset)

    async def poke(self, buf: bytes, offset: int = 0) -> Any:
        """Write `buf` to remote memory, starting `offset` bytes after this address.

        ```python
        buf = p.objc_symbol(p.symbols.malloc(8))
        buf.poke(b"abc")
        buf.peek(3)  # b'abc'
        ```
        """
        return await self._sym.poke(buf, offset)

    async def peek_str(self, encoding="utf-8") -> str:
        """peek string at given address

        ```python
        utf8 = p.objc_symbol(p.cf("hello").objc_call("UTF8String"))
        utf8.peek_str()  # 'hello'
        ```
        """
        return await self._sym.peek_str(encoding=encoding)

    @property
    def arch(self) -> object:
        """The CPU architecture of the client this symbol belongs to (see `CoreClient.arch`).

        ```python
        p.cf("hello").objc_symbol.arch == p.arch  # True
        ```
        """
        return self._client.arch

    @property
    def endianness(self) -> str:
        """The `struct` byte-order character of the client this symbol belongs to.

        ```python
        p.cf("hello").objc_symbol.endianness  # '<'
        ```
        """
        return self._client._endianness

    async def get_dl_info(self) -> Dl_info:
        """Get dladdr()'s answer for this address (see `Symbol.get_dl_info()`).

        ```python
        p.objc_symbol(p.symbols.malloc).get_dl_info().dli_sname  # 'malloc'
        ```
        """
        return await self._sym.get_dl_info()

    async def reload(self) -> None:
        """
        Reload object's in-memory layout.

        This fills `class_`, `ivars` (with their current values), `properties` and `methods`.

        ```python
        d = p.cf({"a": 1}).objc_symbol  # <ObjectiveCSymbol 0x65909f0e0 Class: <not loaded>>
        d.reload()
        d.class_.name  # '__NSDictionaryM'
        [ivar.name for ivar in d.ivars]  # the names of its instance variables
        ```
        """
        object_data = await self._client.showobject(self)

        ivars_list = [
            Ivar(name=ivar["name"], type_=ivar["type"], offset=ivar["offset"], value=self._client.symbol(ivar["value"]))
            for ivar in object_data["ivars"]
        ]
        methods_list = [objc.Method.from_data(method, self._client) for method in object_data["methods"]]
        properties_list = [
            objc.Property(name=prop["name"], attributes=objc.convert_encoded_property_attributes(prop["attributes"]))
            for prop in object_data["properties"]
        ]

        class_object = self._client.symbol(object_data["class_address"])
        class_wrapper = Class(self._client, class_object, lazy=True)
        await class_wrapper.reload()

        self.ivars = ivars_list
        self.methods = methods_list
        self.properties = properties_list
        self.class_ = class_wrapper

    async def show(self, dump_to: str | None = None, recursive: bool = False) -> None:
        """
        Print to terminal the highlighted class description.

        The ivars are printed with their current values. With `dump_to`, the description is also written to
        `<dump_to>/<class name>.m` on the local machine.

        ```python
        null = p.objc_get_class("NSNull").objc_call("null").objc_symbol
        null.show()  # prints "@interface NSNull: NSObject <NSCopying,NSSecureCoding> ..."
        null.show(recursive=True)  # with the methods of NSObject too
        ```

        :param dump_to: directory to dump.
        :param recursive: Show methods of super classes.
        """
        if self.class_ is None:
            await self.reload()

        assert self.class_ is not None

        formatted = self._to_str(recursive)
        print(highlight(formatted, ObjectiveCLexer(), TerminalTrueColorFormatter(style="native")))

        if dump_to is None:
            return
        (Path(dump_to) / f"{self.class_.name}.m").expanduser().write_text(formatted)

    async def objc_call(self, selector: str, *params, **kwargs) -> Any:
        """
        Make objc_call() from self return ObjectiveCSymbol when it's an objc symbol.

        That is the case when the object was loaded (`reload()`) and its own class implements `selector` with the
        return type `id`; otherwise the result is a plain symbol.

        ```python
        d = p.cf({"a": 1}).objc_symbol
        d.reload()
        d.objc_call("objectForKey:", p.cf("a"))  # <ObjectiveCSymbol 0xb092d53dcf64a3ec Class: <not loaded>>
        d.objc_call("count")  # <DarwinSymbol: 0x1>
        ```

        :param selector: Selector to execute.
        :param params: Additional parameters.
        :return: ObjectiveCSymbol when return type is an objc symbol.
        """
        symbol = await self._sym.objc_call(selector, *params, **kwargs)
        try:
            is_objc_type = self.get_method(selector).return_type == "id"
        except AttributeError:
            is_objc_type = False
        return symbol.objc_symbol if is_objc_type else symbol

    def get_method(self, name: str) -> Method[DarwinSymbolT_co]:
        """Get the method named `name` (a selector) that the object's own class implements.

        The object has to be loaded first (`reload()`). A selector that is not found raises `AttributeError`.

        ```python
        d = p.cf({"a": 1}).objc_symbol
        d.reload()
        d.get_method("count").return_type  # 'unsigned long long'
        ```
        """
        for method in self.methods:
            if method.name == name:
                return method
        raise AttributeError(f'Method "{name}" does not exist')

    async def set_ivar(self: "ObjectiveCSymbol[DarwinSymbolT]", name: str, value: DarwinSymbolT) -> None:
        """Write `value` into the instance variable `name` of the object.

        The object has to be loaded first (`reload()`). An unknown name raises `SettingIvarError`. The value is
        written as it is: an object is not retained, and the one it replaces is not released.

        ```python
        NSException = p.objc_get_class("NSException")
        e = NSException.exceptionWithName_reason_userInfo_(p.cf("name"), p.cf("first"), 0).objc_symbol
        e.reload()
        e.set_ivar("reason", p.cf("second"))
        e.objc_call("reason").py()  # 'second'
        ```
        """
        try:
            ivars = self.ivars
            assert self.class_ is not None
            class_name = self.class_.name
        except AttributeError as e:
            raise SettingIvarError from e

        for ivar in ivars:
            if ivar.name == name:
                # the ivars are not listed by offset: the ones of the super classes come last
                next_offset = min((other.offset for other in ivars if other.offset > ivar.offset), default=None)
                size = self.item_size if next_offset is None else next_offset - ivar.offset
                with self.change_item_size(size):
                    await self.setindex(ivar.offset // size, value)
                    ivar.value = value
                return

        raise SettingIvarError(f"Ivar {name!r} does not exist in {class_name!r}")

    def _to_str(self, recursive: bool = False) -> str:
        if self.class_ is None:
            return f"<{type(self).__name__} {hex(self)} (not loaded)>"

        protocols_buf = f"<{','.join(self.class_.protocols)}>" if self.class_.protocols else ""

        if self.class_.super is not None:
            buf = f"@interface {self.class_.name}: {self.class_.super.name} {protocols_buf}\n"
        else:
            buf = f"@interface {self.class_.name} {protocols_buf}\n"

        # Add ivars
        buf += "{\n"
        for ivar in self.ivars:
            buf += f"\t{ivar.type_} {ivar.name} = 0x{int(ivar.value):x}; // 0x{ivar.offset:x}\n"
        buf += "}\n"

        # Add properties
        for prop in self.properties:
            attrs = prop.attributes
            buf += f"@property ({','.join(attrs.list)}) {prop.attributes.type_} {prop.name};\n"

            if attrs.synthesize is not None:
                buf += f"@synthesize {prop.name} = {attrs.synthesize};\n"

        # Add methods
        methods = self.methods.copy()

        # Add super methods.
        if recursive:
            for sup in self.class_.iter_supers():
                for method in filter(lambda m: m not in methods, sup.methods):
                    methods.append(method)

        # Print class methods first.
        methods.sort(key=lambda m: not m.is_class)

        for method in methods:
            buf += str(method)

        buf += "@end"
        return buf

    @property
    def symbols_jar(self) -> SymbolsJar[DarwinSymbolT_co]:
        """Get a BaseSymbolsJar object for quick operations on all methods

        The jar maps each selector the object's own class implements to its runtime `Method` handle
        (`method.address`, not its implementation). The object has to be loaded first (`reload()`).

        ```python
        d = p.cf({"a": 1}).objc_symbol
        d.reload()
        d.symbols_jar["count"] == d.get_method("count").address  # True
        ```
        """
        jar = SymbolsJar(self._client)

        for m in self.methods:
            jar[m.name] = m.address

        return jar

    def _ensure_class_loaded_for_dir(self) -> None:
        """Load the class synchronously so completions list selectors on the first TAB.

        Introspection (`__dir__`) is synchronous, but loading the class is async and the RPC I/O is
        bound to the shared loop (see `rpcclient.utils.get_asyncio_loop`). Three cases:

        - No loop running in this thread (CLI / startup): drive the shared loop directly.
        - A *different* loop is running here — typically prompt_toolkit's during tab-completion. We
          can't nest `run_until_complete` on it, but the shared loop is idle, so drive the load to
          completion on a worker thread and block. This is what makes selectors show on the *first*
          TAB instead of only after dismissing the menu and pressing TAB again.
        - We're inside the shared loop itself (can't block it): fall back to a background task, so
          completions populate on a subsequent introspection.

        Either way the coroutine is always consumed, so no "never awaited" warning.
        """
        if self.class_ is not None or getattr(self, "_loading_class", False):
            return
        coro = self.reload()
        shared_loop = get_asyncio_loop()
        try:
            running_loop = asyncio.get_running_loop()
        except RuntimeError:
            running_loop = None

        if running_loop is None:
            try:
                run_in_loop(coro)
            except Exception:
                coro.close()
            return

        if running_loop is not shared_loop:
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
                    executor.submit(shared_loop.run_until_complete, coro).result()
            except Exception:
                coro.close()
            return

        self._loading_class = True

        def _done(task: asyncio.Task) -> None:
            self._loading_class = False
            # Retrieve any error (e.g. not a real ObjC object) so asyncio doesn't log it.
            if not task.cancelled():
                task.exception()

        shared_loop.create_task(coro).add_done_callback(_done)

    def __dir__(self):
        self._ensure_class_loaded_for_dir()

        result = set()

        for ivar in self.ivars:
            result.add(ivar.name)

        # Properties (e.g. `length`) are resolved by `get`/`__getattr__`, so surface them too.
        for prop in self.properties:
            result.add(prop.name)

        for method in self.methods:
            result.add(method.name.replace(":", "_"))

        if self.class_ is not None:
            for sup in self.class_.iter_supers():
                for method in sup.methods:
                    result.add(method.name.replace(":", "_"))

        result.update(list(super().__dir__()))
        return list(result)

    async def get(
        self, name: str
    ) -> "ObjectiveCSymbol[DarwinSymbolT_co] | DarwinSymbolT_co | Any | BoundObjectiveCMethod[DarwinSymbolT_co]":
        """Get the member `name` (an ivar name, a property name or a selector) of the object.

        An ivar gives its value (as an `ObjectiveCSymbol` when it is an object), a property the result of calling its getter, and a method an object to call with
        the arguments. The object is loaded first if needed. Attribute access does the same, except for names that
        start with `_`: those are reachable only through `get()`. An unknown name raises `AttributeError`.

        ```python
        d = p.cf({"a": 1}).objc_symbol
        d.get("count")  # <DarwinSymbol: 0x1>
        d.get("objectForKey:")(p.cf("a")).py()  # 1
        ```
        """
        if self.class_ is None:
            await self.reload()
            assert self.class_ is not None

        # Ivars
        for ivar in self.ivars:
            if ivar.name == name:
                if await self._client.is_objc_type(ivar.value):
                    return ivar.value.objc_symbol
                return ivar.value

        # Properties
        for prop in self.properties:
            if prop.name == name:
                return await self.objc_call(name)

        # Methods
        for method in self.methods:
            if method.name == name:
                return (
                    BoundObjectiveCMethod(self.class_, name) if method.is_class else BoundObjectiveCMethod(self, name)
                )

        for sup in self.class_.iter_supers():
            for method in sup.methods:
                if method.name == name:
                    return (
                        BoundObjectiveCMethod(self.class_, name)
                        if method.is_class
                        else BoundObjectiveCMethod(self, name)
                    )

        raise AttributeError(f"{self.class_.name!r} has no attribute {name!r}")

    def _has_member(self, name: str) -> bool:
        """Whether `name` (an ObjC selector/ivar/property name) is a member of the loaded class."""
        if any(ivar.name == name for ivar in self.ivars):
            return True
        if any(prop.name == name for prop in self.properties):
            return True
        if any(method.name == name for method in self.methods):
            return True
        if self.class_ is not None:
            for sup in self.class_.iter_supers():
                if any(method.name == name for method in sup.methods):
                    return True
        return False

    def __getattr__(self, name: str) -> Any:
        """Resolve a missing attribute as an ObjC member (awaitable).

        Returns the coroutine produced by `get`, which loads the class on first access and resolves
        `name` to an ivar value, a property invocation, or a bound method. Designed to be awaited
        automatically by the `smart_await` IPython extension (``obj.selector``).

        Raises `AttributeError` synchronously for dunder / introspection names, and — once the class
        is loaded — for names that aren't real members, so `repr`/`hasattr`/IPython introspection
        don't receive stray coroutines. Private (`_`-prefixed) selectors remain reachable via
        ``await obj.get(...)`` / ``await obj.objc_call(...)``.
        """
        if name.startswith("_"):
            raise AttributeError(name)
        sanitized = Class.sanitize_name(name)
        if self.class_ is not None and not self._has_member(sanitized):
            raise AttributeError(name)
        return self.get(sanitized)

    def __str__(self):
        return self._to_str(False)

    def __repr__(self) -> str:
        class_name = self.class_.name if self.class_ is not None else "<not loaded>"
        return f"<{self.__class__.__name__} 0x{int(self):x} Class: {class_name}>"

    async def call(self, *args: RemoteCallArg) -> DarwinSymbolT_co:
        """Call this address as a function pointer (see `Symbol.call()`). Calling the object does the same.

        ```python
        getpid = p.objc_symbol(p.symbols.getpid)
        getpid.call() == p.get_pid()  # True
        ```
        """
        return await self._sym.call(*args)

    async def __call__(self, *args: RemoteCallArg) -> DarwinSymbolT_co:
        return await self.call(*args)
