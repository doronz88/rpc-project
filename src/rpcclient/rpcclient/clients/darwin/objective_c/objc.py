from collections import namedtuple
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Generic

from objc_types_decoder.decode import decode as decode_type
from objc_types_decoder.decode import decode_with_tail

from rpcclient.clients.darwin._types import DarwinSymbolT, DarwinSymbolT_co


if TYPE_CHECKING:
    from rpcclient.clients.darwin.client import DarwinClient


Property = namedtuple("Property", "name attributes")
PropertyAttributes = namedtuple("PropertyAttributes", "synthesize type_ list")


def convert_encoded_property_attributes(encoded) -> PropertyAttributes:
    """Decode an Objective-C property attributes string (as property_getAttributes() returns it).

    ```python
    from rpcclient.clients.darwin.objective_c.objc import convert_encoded_property_attributes
    convert_encoded_property_attributes('T@"NSString",R,C,N,V_name')
    # PropertyAttributes(synthesize='_name', type_='NSString *', list=['readonly', 'copy', 'nonatomic'])
    ```
    """
    conversions = {
        "R": lambda x: "readonly",
        "C": lambda x: "copy",
        "&": lambda x: "strong",
        "N": lambda x: "nonatomic",
        "G": lambda x: "getter=" + x[1:],
        "S": lambda x: "setter=" + x[1:],
        "d": lambda x: "dynamic",
        "W": lambda x: "weak",
        "P": lambda x: "<garbage-collected>",
        "t": lambda x: "encoding=" + x[1:],
    }

    type_, tail = decode_with_tail(encoded[1:])
    attributes = []
    synthesize = None
    for attr in filter(None, tail.lstrip(",").split(",")):
        if attr[0] in conversions:
            attributes.append(conversions[attr[0]](attr))
        elif attr[0] == "V":
            synthesize = attr[1:]

    return PropertyAttributes(type_=type_, synthesize=synthesize, list=attributes)


@dataclass
class Method(Generic[DarwinSymbolT_co]):
    name: str
    client: "DarwinClient[DarwinSymbolT_co]" = field(compare=False)
    address: int = field(compare=False)
    imp: int = field(compare=False)
    type_: str = field(compare=False)
    return_type: str = field(compare=False)
    is_class: bool = field(compare=False)
    args_types: list = field(compare=False)

    @staticmethod
    def from_data(data: dict, client: "DarwinClient[DarwinSymbolT]") -> "Method[DarwinSymbolT]":
        """
        Create Method object from raw data.

        ```python
        from rpcclient.clients.darwin.objective_c.objc import Method
        description = p.showclass(p.symbols.objc_getClass("NSNull"))
        method = Method.from_data(description["methods"][0], p)
        method.name, method.is_class, method.return_type, method.args_types
        ```

        :param data: Data as loaded from get_objectivec_symbol_data.m.
        :param rpcclient.darwin.client.DarwinClient client: Darwin client.
        """
        return Method(
            name=data["name"],
            client=client,
            address=client.symbol(data["address"]),
            imp=client.symbol(data["imp"]),
            type_=data["type"],
            return_type=decode_type(data["return_type"]),
            is_class=data["is_class"],
            args_types=list(map(decode_type, data["args_types"])),
        )

    async def set_implementation(self, new_imp: int) -> None:
        """Replace the method's implementation (method_setImplementation) with the function at `new_imp`.

        The change applies to the whole server process. Keep the old `imp` to be able to restore it.

        ```python
        method = p.objc_get_class("NSString").get_method("isAbsolutePath")
        original = method.imp
        method.set_implementation(p.symbols.get_true)
        p.cf("relative").objc_call("isAbsolutePath")  # <DarwinSymbol: 0x1>
        method.set_implementation(original)
        ```
        """
        await self.client.symbols.method_setImplementation(self.address, new_imp)
        self.imp = self.client.symbol(new_imp)

    async def always_return(self, value: bool) -> None:
        """
        Patch the method to always return the given value.

        ```python
        method = p.objc_get_class("NSString").get_method("isAbsolutePath")
        original = method.imp
        method.always_return(True)
        p.cf("relative").objc_call("isAbsolutePath")  # <DarwinSymbol: 0x1>
        method.set_implementation(original)
        ```
        """
        # Exported from rpcserver binary
        ret_val = await self.client.symbols["get_true" if value else "get_false"].resolve()
        await self.set_implementation(ret_val)

    def __str__(self) -> str:
        if ":" in self.name:
            args_names = self.name.split(":")
            name = " ".join(["{}:({})".format(*arg) for arg in zip(args_names, self.args_types[2:], strict=False)])
        else:
            name = self.name
        prefix = "+" if self.is_class else "-"
        return f"{prefix} {name}; // 0x{self.address:x} (returns: {self.return_type})\n"
