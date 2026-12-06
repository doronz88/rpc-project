import json
import logging
import plistlib
from collections import namedtuple
from dataclasses import dataclass
from functools import partial
from typing import cast
from typing_extensions import Self

from IPython.core.getipython import get_ipython
from tqdm import tqdm

from rpcclient.clients.darwin._types import DarwinSymbolT_co
from rpcclient.clients.darwin.common import CfSerializable
from rpcclient.clients.darwin.consts import CFPropertyListFormat, CFPropertyListMutabilityOptions, kCFAllocatorDefault
from rpcclient.clients.darwin.objective_c import autorelease_pool, objective_c_class
from rpcclient.clients.darwin.objective_c.objective_c_symbol import ObjectiveCSymbol
from rpcclient.clients.darwin.structs import utsname
from rpcclient.clients.darwin.subsystems.biome import Biome
from rpcclient.clients.darwin.subsystems.bluetooth import Bluetooth
from rpcclient.clients.darwin.subsystems.core_graphics import CoreGraphics
from rpcclient.clients.darwin.subsystems.dns import Dns
from rpcclient.clients.darwin.subsystems.duet import Duet
from rpcclient.clients.darwin.subsystems.fs import DarwinFs
from rpcclient.clients.darwin.subsystems.hid import Hid
from rpcclient.clients.darwin.subsystems.ioregistry import IORegistry
from rpcclient.clients.darwin.subsystems.keychain import Keychain
from rpcclient.clients.darwin.subsystems.location import Location
from rpcclient.clients.darwin.subsystems.media import DarwinMedia
from rpcclient.clients.darwin.subsystems.network import DarwinNetwork
from rpcclient.clients.darwin.subsystems.power import Power
from rpcclient.clients.darwin.subsystems.preferences import Preferences
from rpcclient.clients.darwin.subsystems.processes import DarwinProcesses
from rpcclient.clients.darwin.subsystems.syslog import Syslog
from rpcclient.clients.darwin.subsystems.time import Time
from rpcclient.clients.darwin.subsystems.xpc import Xpc
from rpcclient.clients.darwin.symbol import DarwinSymbol
from rpcclient.core.client import CoreClient, RemoteCallArg
from rpcclient.core.structs.consts import RTLD_GLOBAL, RTLD_NOW
from rpcclient.core.structs.generic import DL_INFO_SIZE
from rpcclient.core.subsystems.decorator import subsystem
from rpcclient.core.symbols_jar import LazySymbol
from rpcclient.exceptions import CfSerializationError, MissingLibraryError
from rpcclient.protocol.rpc_bridge import RpcBridge
from rpcclient.protos.rpc_api_pb2 import RequestGetClassList, RequestShowClass, RequestShowObject
from rpcclient.utils import cached_async_method


IsaMagic = namedtuple("IsaMagic", "mask value")
ISA_MAGICS = [
    # ARM64
    IsaMagic(mask=0x000003F000000001, value=0x000001A000000001),
    # X86_64
    IsaMagic(mask=0x001F800000000001, value=0x001D800000000001),
]
# Mask for tagged pointer, from objc-internal.h
OBJC_TAG_MASK = 1 << 63

FRAMEWORKS_PATH = "/System/Library/Frameworks"
PRIVATE_FRAMEWORKS_PATH = "/System/Library/PrivateFrameworks"
LIB_PATH = "/usr/lib"

FRAMEWORKS_BLACKLIST = (
    "PowerlogLiteOperators.framework",
    "PowerlogCore.framework",
    "PowerlogHelperdOperators.framework",
    "PowerlogFullOperators.framework",
    "PowerlogAccounting.framework",
    "JavaVM.framework",
    "ActionKit.framework",
    "DashBoard.framework",
    "CoverSheet.framework",
    "StoreKitMacHelper.framework",
    "ReplayKitMacHelper.framework",
    "PassKitMacHelper.framework",
)

logger = logging.getLogger(__name__)


@dataclass
class DyldImage:
    name: str
    base_address: int


class DarwinClient(CoreClient[DarwinSymbolT_co]):
    loaded_objc_classes: list
    _NSPropertyListSerialization: DarwinSymbolT_co
    _CFNullTypeID: object

    def __init__(self, bridge: RpcBridge) -> None:
        super().__init__(bridge, RTLD_GLOBAL)
        self._objc_class_cache: dict[str, objective_c_class.Class[DarwinSymbolT_co]] = {}

    def symbol(self, symbol: int) -> DarwinSymbolT_co:
        """Get a `DarwinSymbol` for the given address (or any integer value).

        ```python
        p.symbol(0x100000000)  # <DarwinSymbol: 0x100000000>
        p.symbol(-1)  # <DarwinSymbol: 0xffffffffffffffff>
        ```
        """
        return cast(DarwinSymbolT_co, DarwinSymbol(symbol, self))

    @classmethod
    async def create(cls, bridge: RpcBridge) -> Self:
        """Create the client over a connected `bridge` and load CoreFoundation on the remote.

        `ClientManager.create()` calls this for you.
        """
        self = cls(bridge)
        if (
            await self.dlopen(
                "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation",
                RTLD_NOW,
            )
            == 0
        ):
            raise MissingLibraryError("failed to load CoreFoundation")

        self.loaded_objc_classes = []
        self._NSPropertyListSerialization = await self.symbols.objc_getClass("NSPropertyListSerialization")
        self._CFNullTypeID = await self.symbols.CFNullGetTypeID()

        return self

    @subsystem
    def biome(self) -> Biome[DarwinSymbolT_co]:
        return Biome(self)

    @subsystem
    def duet(self) -> Duet[DarwinSymbolT_co]:
        return Duet(self)

    @subsystem
    def fs(self) -> DarwinFs[DarwinSymbolT_co]:
        return DarwinFs(self)

    @subsystem
    def preferences(self) -> Preferences[DarwinSymbolT_co]:
        return Preferences(self)

    @subsystem
    def processes(self) -> DarwinProcesses[DarwinSymbolT_co]:
        return DarwinProcesses(self)

    @subsystem
    def media(self) -> DarwinMedia[DarwinSymbolT_co]:
        return DarwinMedia(self)

    @subsystem
    def ioregistry(self) -> IORegistry[DarwinSymbolT_co]:
        return IORegistry(self)

    @subsystem
    def xpc(self) -> Xpc[DarwinSymbolT_co]:
        return Xpc(self)

    @subsystem
    def syslog(self) -> Syslog[DarwinSymbolT_co]:
        return Syslog(self)

    @subsystem
    def time(self) -> Time[DarwinSymbolT_co]:
        return Time(self)

    @subsystem
    def hid(self) -> Hid[DarwinSymbolT_co]:
        return Hid(self)

    @subsystem
    def bluetooth(self) -> Bluetooth[DarwinSymbolT_co]:
        return Bluetooth(self)

    @subsystem
    def core_graphics(self) -> CoreGraphics[DarwinSymbolT_co]:
        return CoreGraphics(self)

    @subsystem
    def keychain(self) -> Keychain[DarwinSymbolT_co]:
        return Keychain(self)

    @subsystem
    def network(self) -> DarwinNetwork[DarwinSymbolT_co]:
        return DarwinNetwork(self)

    @subsystem
    def dns(self) -> Dns[DarwinSymbolT_co]:
        return Dns(self)

    @subsystem
    def power(self) -> Power[DarwinSymbolT_co]:
        return Power(self)

    @subsystem
    def location(self) -> Location[DarwinSymbolT_co]:
        return Location(self)

    async def get_images(self) -> list[DyldImage]:
        """List the images (the executable, dylibs, frameworks) dyld has loaded into the server process.

        ```python
        image = p.get_images()[0]
        image.name  # the path of the server executable
        image.base_address  # the address of its Mach-O header, as a symbol
        ```
        """
        m = []
        for i in range(await self.symbols._dyld_image_count()):
            module_name = await (await self.symbols._dyld_get_image_name(i)).peek_str()
            base_address = await self.symbols._dyld_get_image_header(i)
            m.append(DyldImage(module_name, base_address))
        return m

    async def images(self) -> list[DyldImage]:
        """List the images dyld has loaded into the server process (same as `get_images()`).

        ```python
        [image for image in p.images() if image.name.endswith("/CoreFoundation")]
        ```
        """
        return await self.get_images()

    @cached_async_method
    async def get_uname(self) -> utsname:
        """Get the utsname struct from remote. It is fetched once and then cached.

        ```python
        uname = p.get_uname()
        uname.sysname  # 'Darwin'
        uname.machine  # 'arm64' on an Apple silicon Mac, a model such as 'iPhone17,3' on iOS
        ```
        """
        async with self.safe_calloc(utsname.SIZE) as uname:
            assert await self.symbols.uname(uname) == 0
            return await uname.parse(utsname)

    async def is_idevice(self) -> bool:
        """Return whether the remote is an iDevice: whether its uname machine starts with "i" (iPhone, iPad, ...).

        ```python
        p.is_idevice()  # False on a Mac, True on an iPhone
        ```
        """
        return (await self.get_uname()).machine.startswith("i")

    async def roots(self) -> list[str]:
        """get a list of all accessible darwin roots when used for lookup of files/preferences/...

        ```python
        p.roots()  # ['/', '/var/root'], and the platform's home directories
        ```
        """
        return ["/", "/var/root"]

    async def showobject(self, object_address: int) -> dict:
        """Describe the Objective-C object at `object_address`: its class, ivars (with values), properties and methods.

        The keys are `class_name`, `class_address`, `class_super`, `ivars`, `protocols`, `properties` and `methods`.
        `ObjectiveCSymbol` is the convenient wrapper around this.

        ```python
        p.showobject(p.cf("hello"))["class_name"]  # '__NSCFString'
        ```
        """
        return json.loads((await self.rpc_call(RequestShowObject(address=object_address))).description)

    async def showclass(self, class_address: int) -> dict:
        """Describe the Objective-C class at `class_address`: its super class, ivars, properties and methods.

        The keys are `name`, `address`, `super`, `ivars`, `protocols`, `properties` and `methods`. `objc_get_class()`
        is the convenient wrapper around this.

        ```python
        description = p.showclass(p.symbols.objc_getClass("NSObject"))
        description["name"]  # 'NSObject'
        description["super"]  # 0
        ```
        """
        return json.loads((await self.rpc_call(RequestShowClass(address=class_address))).description)

    async def get_class_list(self) -> dict[str, objective_c_class.Class]:
        """Get every Objective-C class registered in the server process, by name.

        The `Class` objects are not loaded yet (their name and methods are empty): call `reload()` on one to fill it.

        ```python
        classes = p.get_class_list()
        "NSString" in classes  # True
        ns_string = classes["NSString"]
        ns_string.reload()
        ns_string.name  # 'NSString'
        ```
        """
        ret = await self.rpc_call(RequestGetClassList())
        result = {}
        for _class in ret.classes:
            result[_class.name] = objective_c_class.Class(self, self.symbol(_class.address), lazy=True)
        return result

    async def decode_cf(self, symbol: int) -> CfSerializable:
        """Convert the CoreFoundation / Foundation object at `symbol` to a python object.

        The object goes through a binary property list, so it has to be made of plist types (strings, numbers,
        booleans, dates, data, arrays and dictionaries); anything else raises `CfSerializationError`. kCFNull gives
        None. `symbol.py()` is the shorter way to call it.

        ```python
        p.decode_cf(p.cf({"a": [1, 2.5, True]}))  # {'a': [1, 2.5, True]}
        ```
        """
        if await self.symbols.CFGetTypeID(symbol) == self._CFNullTypeID:
            return None

        async with self.safe_malloc(8) as p_error:
            await p_error.setindex(0, 0)
            # a Create function, so that the data is ours to release: the one NSPropertyListSerialization gives is
            # autoreleased, and releasing that one crashes when its pool is drained
            objc_data = await self.symbols.CFPropertyListCreateData(
                kCFAllocatorDefault, symbol, CFPropertyListFormat.kCFPropertyListBinaryFormat_v1_0, 0, p_error
            )
            if await p_error.getindex(0) != 0:
                raise CfSerializationError()
        if objc_data == 0:
            return None
        count = await self.symbols.CFDataGetLength(objc_data)
        async with self.safe_malloc(count) as buf:
            await self.symbols.CFDataGetBytes(objc_data, 0, count, buf)
            result = plistlib.loads(await buf.peek(count))
        await self.symbols.CFRelease(objc_data)
        return result

    async def cf(self, o: CfSerializable) -> DarwinSymbolT_co:
        """construct a CFObject from a given python object

        The object goes through a binary property list, so it has to be made of plist types. Containers are created
        mutable, and None gives kCFNull.

        ```python
        s = p.cf("hello")
        s.objc_call("length")  # <DarwinSymbol: 0x5>
        p.cf({"a": [1, 2.5, True], "b": b"x"}).py()  # {'a': [1, 2.5, True], 'b': b'x'}
        ```
        """
        if o is None:
            return await self.symbols.kCFNull.getindex(0)

        plist_bytes = plistlib.dumps(o, fmt=plistlib.FMT_BINARY)
        plist_objc_bytes = await self.symbols.CFDataCreate(kCFAllocatorDefault, plist_bytes, len(plist_bytes))
        async with self.safe_malloc(8) as p_error:
            await p_error.setindex(0, 0)
            result = await self._NSPropertyListSerialization.objc_call(
                "propertyListWithData:options:format:error:",
                plist_objc_bytes,
                CFPropertyListMutabilityOptions.kCFPropertyListMutableContainersAndLeaves,
                0,
                p_error,
            )
            await self.symbols.CFRelease(plist_objc_bytes)
            if await p_error.getindex(0) != 0:
                raise CfSerializationError()
            return result

    def objc_symbol(self, address) -> ObjectiveCSymbol[DarwinSymbolT_co]:
        """
        Get objc symbol wrapper for given address

        ```python
        d = p.objc_symbol(p.cf({"a": 1}))
        d.objc_call("objectForKey:", p.cf("a")).py()  # 1
        ```

        :param address:
        :return: ObjectiveC symbol object
        """
        return ObjectiveCSymbol(int(address), self)

    async def objc_get_class(self, name: str) -> objective_c_class.Class[DarwinSymbolT_co]:
        """
        Get ObjC class object

        The class description is loaded once per name and cached. A class that is not loaded in the server process
        raises `GettingObjectiveCClassError`. Its class methods can be called as attributes, with `_` for each `:`.

        ```python
        NSString = p.objc_get_class("NSString")  # <objC Class "NSString">
        NSString.stringWithUTF8String_("hi").py()  # 'hi'
        NSString.objc_call("stringWithUTF8String:", "hi").py()  # 'hi'
        ```

        :param name:
        :return:
        """
        if name not in self._objc_class_cache:
            self._objc_class_cache[name] = await objective_c_class.Class.from_class_name(self, name)

        return self._objc_class_cache[name]

    def objc_get_class_lazy(self, name: str) -> "LazyObjectiveCClassSymbol[DarwinSymbolT_co]":
        """Get a handle to the class `name` that is looked up (objc_getClass) only when it is first used.

        Unlike `objc_get_class()`, nothing is sent now and the class description is never loaded. In the console the
        result is resolved to the class symbol at once; wrap the call in `...( )` to keep the lazy handle.

        ```python
        NSString = ...(p.objc_get_class_lazy("NSString"))
        NSString.objc_call("stringWithUTF8String:", "hi").py()  # 'hi'
        ```
        """
        return LazyObjectiveCClassSymbol(self, name)

    async def is_objc_type(self, symbol: DarwinSymbol) -> bool:
        """
        Test if a given symbol represents an objc object

        Any value may be tested: it is read only if it is a malloc block or part of a loaded image. Classes, blocks
        and tagged pointers are objects too, so an integer that happens to be a valid tagged pointer passes.

        ```python
        p.is_objc_type(p.cf("hello"))  # True
        p.is_objc_type(p.cf(5))  # True, a tagged pointer
        p.is_objc_type(p.symbols.malloc(8))  # False
        ```

        :param symbol:
        :return:
        """
        if symbol == 0:
            return False

        if symbol & await self.symbols.objc_debug_taggedpointer_mask.getindex(0):
            # the runtime does not dereference a tagged pointer: it looks its class up by the tag bits
            class_ = await self.symbols.object_getClass(symbol)
            if class_ == 0:
                return False
            return await (await self.symbols.class_getName(class_)).peek_str() != "__NSUnrecognizedTaggedPointer"

        # The isa of an object leads to its class, then to the metaclass and then to the root metaclass, which is its
        # own isa. Each of them is read only once it is known to be mapped, so that any value can be tested.
        isa_mask = await self.symbols.objc_debug_isa_class_mask.getindex(0) & 0x7FFFFFFFFFF8
        chain = [symbol]
        async with self.safe_malloc(DL_INFO_SIZE) as info:
            for depth in range(4):
                current = chain[-1]
                # dladdr() ignores the upper bits of an address, so they are checked here
                if current % 8 or current >> 47:
                    return False
                if await self.symbols.malloc_size(current) < 16 and not await self.symbols.dladdr(current, info):
                    return False
                # a metaclass always has a super class; a root class has none, and without this check a pointer to
                # an instance of one would pass for an object
                if depth == 2 and await current.getindex(1) == 0:
                    return False
                chain.append(await current.getindex(0) & isa_mask)
        return chain[4] == chain[3]

    async def rebind_symbols(self, populate_global_scope: bool = True) -> None:
        """Refresh `loaded_objc_classes`, the names of all Objective-C classes registered in the server process.

        With `populate_global_scope` every class also becomes a global of the console, loaded on first use. Works
        only inside the console (IPython); elsewhere it raises `RuntimeError`.

        ```python
        p.load_framework("Foundation")
        p.rebind_symbols()
        "NSProcessInfo" in p.loaded_objc_classes  # True
        ```
        """
        ip = get_ipython()
        if ip is None:
            raise RuntimeError("ipython is not running")
        logger.debug("rebinding symbols")
        self.loaded_objc_classes.clear()

        # enumerate all loaded objc classes
        for name, class_ in (await self.get_class_list()).items():
            self.loaded_objc_classes.append(name)
            if populate_global_scope:
                ip.user_ns[name] = class_

    async def load_framework(self, name: str) -> None:
        """Load a framework into the server process by name, from the public frameworks or else the private ones.

        A name found in neither raises `MissingLibraryError`.

        ```python
        p.load_framework("Foundation")
        p.symbols.objc_getClass("NSProcessInfo") != 0  # True
        ```
        """
        lib = await self.dlopen(f"{FRAMEWORKS_PATH}/{name}.framework/{name}", RTLD_NOW)
        if lib == 0:
            lib = await self.dlopen(f"{PRIVATE_FRAMEWORKS_PATH}/{name}.framework/{name}", RTLD_NOW)
        if lib == 0:
            raise MissingLibraryError(f"failed to load {name}")

    def load_framework_lazy(self, name: str) -> None:
        """Register a framework to be loaded at the beginning of the next RPC call operation.

        ```python
        p.load_framework_lazy("SystemConfiguration")  # nothing is sent yet
        p.symbols.SCDynamicStoreCopyComputerName(0, 0).py()  # the framework is loaded first; gives the computer name
        ```
        """
        self.pre_rpc_call_hooks.append(partial(self.load_framework, name=name))

    async def load_all_libraries(self, rebind_symbols: bool = True) -> None:
        """Load every framework, private framework and `/usr/lib` dylib into the server process (this takes a while).

        A few frameworks known to misbehave are skipped. With `rebind_symbols`, `rebind_symbols()` runs afterwards, so
        every Objective-C class becomes a console global; that part works only inside the console.

        ```python
        p.load_all_libraries()
        ```
        """
        logger.debug(f"loading frameworks: {FRAMEWORKS_PATH}")
        await self._load_frameworks(FRAMEWORKS_PATH)
        logger.debug(f"loading frameworks: {PRIVATE_FRAMEWORKS_PATH}")
        await self._load_frameworks(PRIVATE_FRAMEWORKS_PATH)

        logger.debug(f"loading libraries: {LIB_PATH}")
        for filename in tqdm(await self.fs.listdir(LIB_PATH)):
            if not filename.endswith(".dylib"):
                continue
            await self.dlopen(f"{LIB_PATH}/{filename}", RTLD_NOW)

        if rebind_symbols:
            await self.rebind_symbols()

    async def _load_frameworks(self, frameworks_path: str) -> None:
        for filename in tqdm(await self.fs.listdir(frameworks_path)):
            if filename in FRAMEWORKS_BLACKLIST:
                continue
            if "SpringBoard" in filename or "UI" in filename:
                continue
            await self.dlopen(f"{frameworks_path}/{filename}/{filename.split('.', 1)[0]}", RTLD_NOW)

    async def create_autorelease_pool_ctx(self) -> autorelease_pool.AutorelesePoolCtx:
        """
        Create `AutoreleasePoolCtx` representing an Objective-C `NSAutoreleasePool`.
        The pool is pushed when entering an `async with` block and drained when
        leaving it; `drain()` does nothing before that.

        ```python
        async with await p.create_autorelease_pool_ctx() as ctx:
            await p.cf("temp")  # autoreleased objects created here are released when the block ends
            print(await ctx.get_autorelease_pool())  # <AutoreleasePool 0x7689010058 contains 1 objects>
        ```

        :return: `AutorelesePoolCtx`
        """
        return autorelease_pool.AutorelesePoolCtx(self)

    async def get_autorelease_pools(self) -> list[autorelease_pool.AutoreleasePool]:
        """
        Get all autorelease pools currently in the thread. The list is empty when no pool was pushed.

        ```python
        async with await p.create_autorelease_pool_ctx():
            await p.cf("temp")
            print(await p.get_autorelease_pools())  # [..., <AutoreleasePool 0x7b4f27f100 contains 1 objects>]
        ```

        :return: List of `AutoreleasePool` instances found in the dump
        """
        return await autorelease_pool.get_autorelease_pools(self)

    async def get_current_autorelease_pool(self) -> autorelease_pool.AutoreleasePool:
        """
        Get the most recently created autorelease pool.

        ```python
        async with await p.create_autorelease_pool_ctx():
            await p.cf("temp")
            pool = await p.get_current_autorelease_pool()
            print(await pool.display())  # one line per object: its index, address and class name
        ```

        :return: The last `AutoreleasePool` in the list (most recent)
        :raises IndexError: if no pools are found
        """
        return await autorelease_pool.get_current_autorelease_pool(self)


class LazyObjectiveCClassSymbol(LazySymbol[DarwinSymbolT_co]):
    @cached_async_method
    async def resolve(self) -> DarwinSymbolT_co:
        """Look the class up (objc_getClass) and return its symbol, 0 if there is no such class. The result is cached.

        ```python
        NSString = ...(p.objc_get_class_lazy("NSString"))
        NSString.resolve() == p.symbols.objc_getClass("NSString")  # True
        ```
        """
        return await self._client.symbols.objc_getClass(self.name)

    async def objc_call(
        self, selector: str, *params: RemoteCallArg, va_list_index: int | None = None
    ) -> DarwinSymbolT_co:
        """call an objc method on a given object and return a symbol

        ```python
        NSString = ...(p.objc_get_class_lazy("NSString"))
        NSString.objc_call("stringWithUTF8String:", "hi").py()  # 'hi'
        ```
        """
        return await (await self.resolve())._objc_call(selector, *params, va_list_index=va_list_index)
