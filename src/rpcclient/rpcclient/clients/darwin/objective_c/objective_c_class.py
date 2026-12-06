from collections import namedtuple
from pathlib import Path
from typing import TYPE_CHECKING, Any, Generic, Literal, overload

from pygments import highlight
from pygments.formatters import TerminalTrueColorFormatter
from pygments.lexers import ObjectiveCLexer

from rpcclient.clients.darwin._types import DarwinSymbolT, DarwinSymbolT_co
from rpcclient.clients.darwin.objective_c import objc
from rpcclient.core._types import ClientBound
from rpcclient.core.client import RemoteCallArg
from rpcclient.core.symbols_jar import SymbolsJar
from rpcclient.exceptions import GettingObjectiveCClassError


if TYPE_CHECKING:
    from rpcclient.clients.darwin.client import DarwinClient
    from rpcclient.clients.darwin.objective_c.objective_c_symbol import ObjectiveCSymbol


Ivar = namedtuple("Ivar", "name type_ offset")


class Class(ClientBound["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    """
    Wrapper for ObjectiveC Class object.

    `name`, `super`, `protocols`, `ivars`, `properties` and `methods` describe the class. A class method can be
    called as an attribute, with `_` for each `:` of its selector, or looked up by selector with `[]`.

    ```python
    NSString = p.objc_get_class("NSString")
    NSString.stringWithUTF8String_("hi").py()  # 'hi'
    NSString["stringWithUTF8String:"]("hi").py()  # 'hi'
    NSString.super  # <objC Class "NSObject">
    ```
    """

    def __init__(
        self,
        client: "DarwinClient[DarwinSymbolT_co]",
        class_object: int = 0,
        class_data: dict | None = None,
        lazy: bool = False,
    ) -> None:
        """
        :param rpcclient.darwin.client.DarwinClient client: Darwin client.
        :param rpcclient.darwin.objective_c_symbol.Symbol class_object:
        """
        self._client = client
        self._class_object: DarwinSymbolT_co = client.symbol(class_object)
        self.protocols = []
        self.ivars = []
        self.properties = []
        self.methods: list[objc.Method[DarwinSymbolT_co]] = []
        self.name: str = ""
        self.super = None
        if not lazy:
            if class_data is None:
                raise TypeError(
                    "non-lazy initialization without class_data is not supported; use lazy=True and await reload()"
                )
            self._load_class_data(class_data)

    @staticmethod
    async def from_class_name(client: "DarwinClient[DarwinSymbolT]", class_name: str) -> "Class[DarwinSymbolT]":
        """
        Create ObjectiveC Class from given class name.

        A class that is not loaded in the server process raises `GettingObjectiveCClassError`.
        `p.objc_get_class()` does the same and caches the result.

        ```python
        from rpcclient.clients.darwin.objective_c.objective_c_class import Class
        Class.from_class_name(p, "NSDate")  # <objC Class "NSDate">
        ```

        :param rpcclient.darwin.client.DarwinClient client: Darwin client.
        :param class_name: Class name.
        """
        class_object = await client.symbols.objc_getClass(class_name)
        if not class_object:
            raise GettingObjectiveCClassError()
        class_symbol = Class(client, class_object, lazy=True)
        await class_symbol.reload()
        if class_symbol.name != class_name:
            raise GettingObjectiveCClassError()
        return class_symbol

    @staticmethod
    def sanitize_name(name: str) -> str:
        """
        Sanitize python name to ObjectiveC name.

        Each `_` becomes a `:`, except a leading one.

        ```python
        from rpcclient.clients.darwin.objective_c.objective_c_class import Class
        Class.sanitize_name("stringWithUTF8String_")  # 'stringWithUTF8String:'
        Class.sanitize_name("_setObject_forKey_")  # '_setObject:forKey:'
        ```
        """
        name = "_" + name[1:].replace("_", ":") if name.startswith("_") else name.replace("_", ":")
        return name

    async def reload(self) -> None:
        """
        Reload class object data.
        Should be used whenever the class layout changes (for example, during method swizzling)

        ```python
        NSString = p.get_class_list()["NSString"]  # not loaded yet: <objC Class "">
        NSString.reload()
        NSString  # <objC Class "NSString">
        ```
        """
        objc_class = self._class_object if self._class_object else await self._client.symbols.objc_getClass(self.name)
        class_description = await self._client.showclass(objc_class)

        self.super = Class(self._client, class_description["super"], lazy=True) if class_description["super"] else None
        if self.super is not None:
            await self.super.reload()
        self.name = class_description["name"]
        self.protocols = class_description["protocols"]
        self.ivars = [
            Ivar(name=ivar["name"], type_=ivar["type"], offset=ivar["offset"]) for ivar in class_description["ivars"]
        ]
        self.properties = [
            objc.Property(name=prop["name"], attributes=objc.convert_encoded_property_attributes(prop["attributes"]))
            for prop in class_description["properties"]
        ]
        self.methods = [objc.Method.from_data(method, self._client) for method in class_description["methods"]]

    def show(self, dump_to: str | None = None) -> None:
        """
        Print to terminal the highlighted class description.

        With `dump_to`, the description is also written to `<dump_to>/<class name>.m` on the local machine.

        ```python
        p.objc_get_class("NSNull").show()  # prints "@interface NSNull: NSObject <NSCopying,NSSecureCoding> ..."
        ```

        :param dump_to: directory to dump.
        """
        formatted = str(self)
        print(highlight(formatted, ObjectiveCLexer(), TerminalTrueColorFormatter(style="native")))

        if dump_to is None:
            return
        (Path(dump_to) / f"{self.name}.m").expanduser().write_text(formatted)

    async def objc_call(self, sel: str, *args, **kwargs) -> DarwinSymbolT_co:
        """
        Invoke a selector on the given class object.

        ```python
        NSString = p.objc_get_class("NSString")
        NSString.objc_call("stringWithUTF8String:", "hi").py()  # 'hi'
        ```

        :param sel: Selector name.
        :return: whatever the selector returned as a symbol.
        """
        return await self._class_object.objc_call(sel, *args, **kwargs)

    def get_method(self, name: str) -> objc.Method[DarwinSymbolT_co] | None:
        """
        Get a specific method implementation.

        Only the methods the class itself implements are searched, not those of its super classes. None is returned
        when there is no such method.

        ```python
        method = p.objc_get_class("NSString").get_method("stringWithUTF8String:")
        method.is_class  # True
        method.return_type  # 'id'
        method.args_types  # ['id', 'SEL', 'const char *']
        method.imp  # the address of its implementation, as a symbol
        ```

        :param name: Method name.
        :return: Method.
        """
        for method in self.methods:
            if method.name == name:
                return method

    def iter_supers(self):
        """
        Iterate over the super classes of the class.

        ```python
        [c.name for c in p.objc_get_class("NSMutableDictionary").iter_supers()]  # ['NSDictionary', 'NSObject']
        ```
        """
        sup = self.super
        while sup is not None:
            yield sup
            sup = sup.super

    def _load_class_data(self, data: dict) -> None:
        self._class_object = self._client.symbol(data["address"])
        self.super = Class(self._client, data["super"]) if data["super"] else None
        self.name = data["name"]
        self.protocols = data["protocols"]
        self.ivars = [Ivar(name=ivar["name"], type_=ivar["type"], offset=ivar["offset"]) for ivar in data["ivars"]]
        self.properties = data["properties"]
        self.methods = data["methods"]

    @property
    def symbols_jar(self: "Class[DarwinSymbolT_co]") -> SymbolsJar[DarwinSymbolT_co]:
        """Get a BaseSymbolsJar object for quick operations on all methods

        The jar maps `[ClassName selector]` to the runtime `Method` handle (`method.address`, not its implementation)
        of each method the class itself implements.

        ```python
        jar = p.objc_get_class("NSMutableDictionary").symbols_jar
        jar["[NSMutableDictionary dictionaryWithCapacity:]"]  # <DarwinSymbol: 0x1ab103541>
        ```
        """
        jar = SymbolsJar(self._client)

        for m in self.methods:
            jar[f"[{self.name} {m.name}]"] = m.address

        return jar

    async def bundle_path(self) -> Path:
        """Get the path of the bundle (framework) the class is defined in.

        ```python
        p.objc_get_class("NSString").bundle_path()  # PosixPath('/System/Library/Frameworks/Foundation.framework')
        ```
        """
        return Path(
            str(
                await (
                    await (
                        await (await self._client.symbols.objc_getClass("NSBundle")).objc_call(
                            "bundleForClass:", self._class_object
                        )
                    ).objc_call("bundlePath")
                ).py()
            )
        )

    def __dir__(self):
        result = set()

        for method in self.methods:
            if method.is_class:
                result.add(method.name.replace(":", "_"))

        for sup in self.iter_supers():
            for method in sup.methods:
                if method.is_class:
                    result.add(method.name.replace(":", "_"))

        result.update(list(super().__dir__()))
        return list(result)

    def __str__(self):
        protocol_buf = f"<{','.join(self.protocols)}>" if self.protocols else ""

        if self.super is not None:
            buf = f"@interface {self.name}: {self.super.name} {protocol_buf}\n"
        else:
            buf = f"@interface {self.name} {protocol_buf}\n"

        # Add ivars
        buf += "{\n"
        for ivar in self.ivars:
            buf += f"\t{ivar.type_} {ivar.name}; // 0x{ivar.offset:x}\n"
        buf += "}\n"

        # Add properties
        for prop in self.properties:
            buf += f"@property ({','.join(prop.attributes.list)}) {prop.attributes.type_} {prop.name};\n"

            if prop.attributes.synthesize is not None:
                buf += f"@synthesize {prop.name} = {prop.attributes.synthesize};\n"

        # Add methods
        for method in self.methods:
            buf += str(method)

        buf += "@end"
        return buf

    def __repr__(self):
        return f'<objC Class "{self.name}">'

    def __getitem__(self, item: str) -> "BoundObjectiveCMethod[DarwinSymbolT_co]":
        for method in self.methods:
            if method.name == item:
                if method.is_class:
                    return BoundObjectiveCMethod(self, item)
                else:
                    raise AttributeError(f"{self.name} class has an instance method named {item}, not a class method")

        for sup in self.iter_supers():
            for method in sup.methods:
                if method.name == item:
                    if method.is_class:
                        return BoundObjectiveCMethod(self, item)
                    else:
                        raise AttributeError(
                            f"{self.name} class has an instance method named {item}, not a class method"
                        )

        raise AttributeError(f"{self.name!r} class has no attribute {item!r}")

    def __getattr__(self, item: str):
        return self[self.sanitize_name(item)]


class BoundObjectiveCMethod(Generic[DarwinSymbolT_co]):
    def __init__(self, target: "Class[DarwinSymbolT_co] | ObjectiveCSymbol[DarwinSymbolT_co]", sel: str) -> None:
        self.target: Class[DarwinSymbolT_co] | ObjectiveCSymbol[DarwinSymbolT_co] = target
        self.sel: str = sel

    @overload
    async def __call__(
        self,
        *args: "RemoteCallArg",
        return_float64: Literal[False] = False,
        return_float32: Literal[False] = False,
        return_raw: Literal[False] = False,
        va_list_index: int | None = None,
    ) -> DarwinSymbolT_co: ...
    @overload
    async def __call__(
        self, *args: "RemoteCallArg", return_float64: Literal[True], va_list_index: int | None = None
    ) -> float: ...
    @overload
    async def __call__(
        self, *args: "RemoteCallArg", return_float32: Literal[True], va_list_index: int | None = None
    ) -> float: ...
    @overload
    async def __call__(
        self, *args: "RemoteCallArg", return_raw: Literal[True], va_list_index: int | None = None
    ) -> Any: ...
    @overload
    async def __call__(self, *args: "RemoteCallArg", **kwargs) -> "float | DarwinSymbolT_co | Any": ...
    async def __call__(self, *args: "RemoteCallArg", **kwargs) -> "float | DarwinSymbolT_co | Any":
        return await self.target.objc_call(self.sel, *args, **kwargs)
