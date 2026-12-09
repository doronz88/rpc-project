# Platform clients

Each platform exposes a concrete `Client` built on top of `CoreClient`.

## Linux

## rpcclient.clients.linux.client

### LinuxClient

Bases: `CoreClient[SymbolT_co]`

Source code in `src/rpcclient/rpcclient/clients/linux/client.py`

````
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
````

#### get_uname

```
get_uname() -> utsname
```

Get the utsname struct from remote. It is fetched once and then cached.

```
uname = p.get_uname()
uname.sysname  # 'Linux'
uname.machine  # e.g. 'x86_64'
```

Source code in `src/rpcclient/rpcclient/clients/linux/client.py`

````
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
````

#### symbol

```
symbol(symbol: int) -> SymbolT_co
```

Get a `Symbol` for the given address (or any integer value).

```
p.symbol(0x100000000)  # <Symbol: 0x100000000>
```

Source code in `src/rpcclient/rpcclient/clients/linux/client.py`

````
def symbol(self, symbol: int) -> SymbolT_co:
    """Get a `Symbol` for the given address (or any integer value).

    ```python
    p.symbol(0x100000000)  # <Symbol: 0x100000000>
    ```
    """
    return cast(SymbolT_co, Symbol(symbol, self))
````

## macOS

## rpcclient.clients.macos.client

### MacosClient

Bases: `DarwinClient[DarwinSymbolT_co]`

Source code in `src/rpcclient/rpcclient/clients/macos/client.py`

````
class MacosClient(DarwinClient[DarwinSymbolT_co]):
    @subsystem
    def reports(self) -> Reports:
        return Reports(self, CRASH_REPORTS_DIR)

    @subsystem
    def apple_script(self) -> AppleScript[DarwinSymbolT_co]:
        return AppleScript(self)

    async def roots(self) -> list[str]:
        """get a list of all accessible darwin roots when used for lookup of files/preferences/...

        These are the system roots and every directory of `/Users` the server can access.

        ```python
        p.roots()  # ['/', '/var/root', ...] and then the home directories, such as '/Users/Shared'
        ```
        """

        result = await super().roots()
        for username in await self.fs.scandir("/Users"):
            if not await username.is_dir() or not await self.fs.accessible(username.path):
                continue
            result.append(username.path)
        return result
````

#### roots

```
roots() -> list[str]
```

get a list of all accessible darwin roots when used for lookup of files/preferences/...

These are the system roots and every directory of `/Users` the server can access.

```
p.roots()  # ['/', '/var/root', ...] and then the home directories, such as '/Users/Shared'
```

Source code in `src/rpcclient/rpcclient/clients/macos/client.py`

````
async def roots(self) -> list[str]:
    """get a list of all accessible darwin roots when used for lookup of files/preferences/...

    These are the system roots and every directory of `/Users` the server can access.

    ```python
    p.roots()  # ['/', '/var/root', ...] and then the home directories, such as '/Users/Shared'
    ```
    """

    result = await super().roots()
    for username in await self.fs.scandir("/Users"):
        if not await username.is_dir() or not await self.fs.accessible(username.path):
            continue
        result.append(username.path)
    return result
````

## Darwin (shared macOS/iOS base)

## rpcclient.clients.darwin.client

### DarwinClient

Bases: `CoreClient[DarwinSymbolT_co]`

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### symbol

```
symbol(symbol: int) -> DarwinSymbolT_co
```

Get a `DarwinSymbol` for the given address (or any integer value).

```
p.symbol(0x100000000)  # <DarwinSymbol: 0x100000000>
p.symbol(-1)  # <DarwinSymbol: 0xffffffffffffffff>
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
def symbol(self, symbol: int) -> DarwinSymbolT_co:
    """Get a `DarwinSymbol` for the given address (or any integer value).

    ```python
    p.symbol(0x100000000)  # <DarwinSymbol: 0x100000000>
    p.symbol(-1)  # <DarwinSymbol: 0xffffffffffffffff>
    ```
    """
    return cast(DarwinSymbolT_co, DarwinSymbol(symbol, self))
````

#### create

```
create(bridge: RpcBridge) -> Self
```

Create the client over a connected `bridge` and load CoreFoundation on the remote.

`ClientManager.create()` calls this for you.

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

```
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
```

#### get_images

```
get_images() -> list[DyldImage]
```

List the images (the executable, dylibs, frameworks) dyld has loaded into the server process.

```
image = p.get_images()[0]
image.name  # the path of the server executable
image.base_address  # the address of its Mach-O header, as a symbol
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### images

```
images() -> list[DyldImage]
```

List the images dyld has loaded into the server process (same as `get_images()`).

```
[image for image in p.images() if image.name.endswith("/CoreFoundation")]
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
async def images(self) -> list[DyldImage]:
    """List the images dyld has loaded into the server process (same as `get_images()`).

    ```python
    [image for image in p.images() if image.name.endswith("/CoreFoundation")]
    ```
    """
    return await self.get_images()
````

#### get_uname

```
get_uname() -> utsname
```

Get the utsname struct from remote. It is fetched once and then cached.

```
uname = p.get_uname()
uname.sysname  # 'Darwin'
uname.machine  # 'arm64' on an Apple silicon Mac, a model such as 'iPhone17,3' on iOS
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### is_idevice

```
is_idevice() -> bool
```

Return whether the remote is an iDevice: whether its uname machine starts with "i" (iPhone, iPad, ...).

```
p.is_idevice()  # False on a Mac, True on an iPhone
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
async def is_idevice(self) -> bool:
    """Return whether the remote is an iDevice: whether its uname machine starts with "i" (iPhone, iPad, ...).

    ```python
    p.is_idevice()  # False on a Mac, True on an iPhone
    ```
    """
    return (await self.get_uname()).machine.startswith("i")
````

#### roots

```
roots() -> list[str]
```

get a list of all accessible darwin roots when used for lookup of files/preferences/...

```
p.roots()  # ['/', '/var/root'], and the platform's home directories
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
async def roots(self) -> list[str]:
    """get a list of all accessible darwin roots when used for lookup of files/preferences/...

    ```python
    p.roots()  # ['/', '/var/root'], and the platform's home directories
    ```
    """
    return ["/", "/var/root"]
````

#### showobject

```
showobject(object_address: int) -> dict
```

Describe the Objective-C object at `object_address`: its class, ivars (with values), properties and methods.

The keys are `class_name`, `class_address`, `class_super`, `ivars`, `protocols`, `properties` and `methods`. `ObjectiveCSymbol` is the convenient wrapper around this.

```
p.showobject(p.cf("hello"))["class_name"]  # '__NSCFString'
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
async def showobject(self, object_address: int) -> dict:
    """Describe the Objective-C object at `object_address`: its class, ivars (with values), properties and methods.

    The keys are `class_name`, `class_address`, `class_super`, `ivars`, `protocols`, `properties` and `methods`.
    `ObjectiveCSymbol` is the convenient wrapper around this.

    ```python
    p.showobject(p.cf("hello"))["class_name"]  # '__NSCFString'
    ```
    """
    return json.loads((await self.rpc_call(RequestShowObject(address=object_address))).description)
````

#### showclass

```
showclass(class_address: int) -> dict
```

Describe the Objective-C class at `class_address`: its super class, ivars, properties and methods.

The keys are `name`, `address`, `super`, `ivars`, `protocols`, `properties` and `methods`. `objc_get_class()` is the convenient wrapper around this.

```
description = p.showclass(p.symbols.objc_getClass("NSObject"))
description["name"]  # 'NSObject'
description["super"]  # 0
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### get_class_list

```
get_class_list() -> dict[str, objective_c_class.Class]
```

Get every Objective-C class registered in the server process, by name.

The `Class` objects are not loaded yet (their name and methods are empty): call `reload()` on one to fill it.

```
classes = p.get_class_list()
"NSString" in classes  # True
ns_string = classes["NSString"]
ns_string.reload()
ns_string.name  # 'NSString'
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### decode_cf

```
decode_cf(symbol: int) -> CfSerializable
```

Convert the CoreFoundation / Foundation object at `symbol` to a python object.

The object goes through a binary property list, so it has to be made of plist types (strings, numbers, booleans, dates, data, arrays and dictionaries); anything else raises `CfSerializationError`. kCFNull gives None. `symbol.py()` is the shorter way to call it.

```
p.decode_cf(p.cf({"a": [1, 2.5, True]}))  # {'a': [1, 2.5, True]}
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### cf

```
cf(o: CfSerializable) -> DarwinSymbolT_co
```

construct a CFObject from a given python object

The object goes through a binary property list, so it has to be made of plist types. Containers are created mutable, and None gives kCFNull.

```
s = p.cf("hello")
s.objc_call("length")  # <DarwinSymbol: 0x5>
p.cf({"a": [1, 2.5, True], "b": b"x"}).py()  # {'a': [1, 2.5, True], 'b': b'x'}
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### objc_symbol

```
objc_symbol(address) -> ObjectiveCSymbol[DarwinSymbolT_co]
```

Get objc symbol wrapper for given address

```
d = p.objc_symbol(p.cf({"a": 1}))
d.objc_call("objectForKey:", p.cf("a")).py()  # 1
```

Parameters:

| Name      | Type | Description | Default    |
| --------- | ---- | ----------- | ---------- |
| `address` |      |             | *required* |

Returns:

| Type                                 | Description              |
| ------------------------------------ | ------------------------ |
| `ObjectiveCSymbol[DarwinSymbolT_co]` | ObjectiveC symbol object |

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### objc_get_class

```
objc_get_class(name: str) -> objective_c_class.Class[DarwinSymbolT_co]
```

Get ObjC class object

The class description is loaded once per name and cached. A class that is not loaded in the server process raises `GettingObjectiveCClassError`. Its class methods can be called as attributes, with `_` for each `:`.

```
NSString = p.objc_get_class("NSString")  # <objC Class "NSString">
NSString.stringWithUTF8String_("hi").py()  # 'hi'
NSString.objc_call("stringWithUTF8String:", "hi").py()  # 'hi'
```

Parameters:

| Name   | Type  | Description | Default    |
| ------ | ----- | ----------- | ---------- |
| `name` | `str` |             | *required* |

Returns:

| Type                      | Description |
| ------------------------- | ----------- |
| `Class[DarwinSymbolT_co]` |             |

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### objc_get_class_lazy

```
objc_get_class_lazy(name: str) -> LazyObjectiveCClassSymbol[DarwinSymbolT_co]
```

Get a handle to the class `name` that is looked up (objc_getClass) only when it is first used.

Unlike `objc_get_class()`, nothing is sent now and the class description is never loaded. In the console the result is resolved to the class symbol at once; wrap the call in `...( )` to keep the lazy handle.

```
NSString = ...(p.objc_get_class_lazy("NSString"))
NSString.objc_call("stringWithUTF8String:", "hi").py()  # 'hi'
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### is_objc_type

```
is_objc_type(symbol: DarwinSymbol) -> bool
```

Test if a given symbol represents an objc object

Any value may be tested: it is read only if it is a malloc block or part of a loaded image. Classes, blocks and tagged pointers are objects too, so an integer that happens to be a valid tagged pointer passes.

```
p.is_objc_type(p.cf("hello"))  # True
p.is_objc_type(p.cf(5))  # True, a tagged pointer
p.is_objc_type(p.symbols.malloc(8))  # False
```

Parameters:

| Name     | Type           | Description | Default    |
| -------- | -------------- | ----------- | ---------- |
| `symbol` | `DarwinSymbol` |             | *required* |

Returns:

| Type   | Description |
| ------ | ----------- |
| `bool` |             |

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### rebind_symbols

```
rebind_symbols(populate_global_scope: bool = True) -> None
```

Refresh `loaded_objc_classes`, the names of all Objective-C classes registered in the server process.

With `populate_global_scope` every class also becomes a global of the console, loaded on first use. Works only inside the console (IPython); elsewhere it raises `RuntimeError`.

```
p.load_framework("Foundation")
p.rebind_symbols()
"NSProcessInfo" in p.loaded_objc_classes  # True
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### load_framework

```
load_framework(name: str) -> None
```

Load a framework into the server process by name, from the public frameworks or else the private ones.

A name found in neither raises `MissingLibraryError`.

```
p.load_framework("Foundation")
p.symbols.objc_getClass("NSProcessInfo") != 0  # True
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### load_framework_lazy

```
load_framework_lazy(name: str) -> None
```

Register a framework to be loaded at the beginning of the next RPC call operation.

```
p.load_framework_lazy("SystemConfiguration")  # nothing is sent yet
p.symbols.SCDynamicStoreCopyComputerName(0, 0).py()  # the framework is loaded first; gives the computer name
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
def load_framework_lazy(self, name: str) -> None:
    """Register a framework to be loaded at the beginning of the next RPC call operation.

    ```python
    p.load_framework_lazy("SystemConfiguration")  # nothing is sent yet
    p.symbols.SCDynamicStoreCopyComputerName(0, 0).py()  # the framework is loaded first; gives the computer name
    ```
    """
    self.pre_rpc_call_hooks.append(partial(self.load_framework, name=name))
````

#### load_all_libraries

```
load_all_libraries(rebind_symbols: bool = True) -> None
```

Load every framework, private framework and `/usr/lib` dylib into the server process (this takes a while).

A few frameworks known to misbehave are skipped. With `rebind_symbols`, `rebind_symbols()` runs afterwards, so every Objective-C class becomes a console global; that part works only inside the console.

```
p.load_all_libraries()
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### create_autorelease_pool_ctx

```
create_autorelease_pool_ctx() -> autorelease_pool.AutorelesePoolCtx
```

Create `AutoreleasePoolCtx` representing an Objective-C `NSAutoreleasePool`. The pool is pushed when entering an `async with` block and drained when leaving it; `drain()` does nothing before that.

```
async with await p.create_autorelease_pool_ctx() as ctx:
    await p.cf("temp")  # autoreleased objects created here are released when the block ends
    print(await ctx.get_autorelease_pool())  # <AutoreleasePool 0x7689010058 contains 1 objects>
```

Returns:

| Type                | Description       |
| ------------------- | ----------------- |
| `AutorelesePoolCtx` | AutorelesePoolCtx |

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### get_autorelease_pools

```
get_autorelease_pools() -> list[autorelease_pool.AutoreleasePool]
```

Get all autorelease pools currently in the thread. The list is empty when no pool was pushed.

```
async with await p.create_autorelease_pool_ctx():
    await p.cf("temp")
    print(await p.get_autorelease_pools())  # [..., <AutoreleasePool 0x7b4f27f100 contains 1 objects>]
```

Returns:

| Type                    | Description                                         |
| ----------------------- | --------------------------------------------------- |
| `list[AutoreleasePool]` | List of AutoreleasePool instances found in the dump |

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### get_current_autorelease_pool

```
get_current_autorelease_pool() -> autorelease_pool.AutoreleasePool
```

Get the most recently created autorelease pool.

```
async with await p.create_autorelease_pool_ctx():
    await p.cf("temp")
    pool = await p.get_current_autorelease_pool()
    print(await pool.display())  # one line per object: its index, address and class name
```

Returns:

| Type              | Description                                        |
| ----------------- | -------------------------------------------------- |
| `AutoreleasePool` | The last AutoreleasePool in the list (most recent) |

Raises:

| Type         | Description           |
| ------------ | --------------------- |
| `IndexError` | if no pools are found |

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

### LazyObjectiveCClassSymbol

Bases: `LazySymbol[DarwinSymbolT_co]`

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

#### resolve

```
resolve() -> DarwinSymbolT_co
```

Look the class up (objc_getClass) and return its symbol, 0 if there is no such class. The result is cached.

```
NSString = ...(p.objc_get_class_lazy("NSString"))
NSString.resolve() == p.symbols.objc_getClass("NSString")  # True
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
@cached_async_method
async def resolve(self) -> DarwinSymbolT_co:
    """Look the class up (objc_getClass) and return its symbol, 0 if there is no such class. The result is cached.

    ```python
    NSString = ...(p.objc_get_class_lazy("NSString"))
    NSString.resolve() == p.symbols.objc_getClass("NSString")  # True
    ```
    """
    return await self._client.symbols.objc_getClass(self.name)
````

#### objc_call

```
objc_call(selector: str, *params: RemoteCallArg, va_list_index: int | None = None) -> DarwinSymbolT_co
```

call an objc method on a given object and return a symbol

```
NSString = ...(p.objc_get_class_lazy("NSString"))
NSString.objc_call("stringWithUTF8String:", "hi").py()  # 'hi'
```

Source code in `src/rpcclient/rpcclient/clients/darwin/client.py`

````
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
````

## iOS

## rpcclient.clients.ios.client

### IosClient

Bases: `DarwinClient[DarwinSymbolT_co]`

Source code in `src/rpcclient/rpcclient/clients/ios/client.py`

````
class IosClient(DarwinClient[DarwinSymbolT_co]):
    @subsystem
    def backlight(self) -> Backlight[DarwinSymbolT_co]:
        return Backlight(self)

    @subsystem
    def reports(self) -> Reports[DarwinSymbolT_co]:
        return Reports(self, CRASH_REPORTS_DIR)

    @subsystem
    def mobile_gestalt(self) -> MobileGestalt[DarwinSymbolT_co]:
        return MobileGestalt(self)

    @subsystem
    def processes(self) -> IosProcesses[DarwinSymbolT_co]:
        return IosProcesses(self)

    @subsystem
    def preferences(self) -> IosPreferences[DarwinSymbolT_co]:
        return IosPreferences(self)

    @subsystem
    def lockdown(self) -> Lockdown[DarwinSymbolT_co]:
        return Lockdown(self)

    @subsystem
    def telephony(self) -> Telephony[DarwinSymbolT_co]:
        return Telephony(self)

    @subsystem
    def screen_capture(self) -> ScreenCapture[DarwinSymbolT_co]:
        return ScreenCapture(self)

    @subsystem
    def accessibility(self) -> Accessibility[DarwinSymbolT_co]:
        return Accessibility(self)

    @subsystem
    def wifi(self) -> IosWifi[DarwinSymbolT_co]:
        return IosWifi(self)

    @subsystem
    def springboard(self) -> SpringBoard[DarwinSymbolT_co]:
        return SpringBoard(self)

    @subsystem
    def amfi(self) -> Amfi[DarwinSymbolT_co]:
        return Amfi(self)

    @subsystem
    def installations(self) -> Installations[DarwinSymbolT_co]:
        return Installations(self)

    async def roots(self) -> list[str]:
        """get a list of all accessible darwin roots when used for lookup of files/preferences/...

        ```python
        p.roots()  # ['/', '/var/root', '/var/mobile']
        ```
        """
        return [*(await super().roots()), "/var/mobile"]

    async def get_airplane_mode(self) -> bool:
        """Return whether the device is in airplane mode.

        ```python
        p.get_airplane_mode()  # False
        ```
        """
        # use MobileGestalt for a more accurate result
        return await type(self.mobile_gestalt).AirplaneMode(self.mobile_gestalt)

    async def set_airplane_mode(self, value: bool) -> None:
        """set whether the device should enter airplane mode (turns off baseband, bt, etc...)

        ```python
        p.set_airplane_mode(True)
        p.get_airplane_mode()  # True
        ```
        """
        radio_preferences = await (await self.symbols.objc_getClass("RadiosPreferences")).objc_call("new")
        await radio_preferences.objc_call("setAirplaneMode:", value)
        await radio_preferences.objc_call("synchronize")
````

#### roots

```
roots() -> list[str]
```

get a list of all accessible darwin roots when used for lookup of files/preferences/...

```
p.roots()  # ['/', '/var/root', '/var/mobile']
```

Source code in `src/rpcclient/rpcclient/clients/ios/client.py`

````
async def roots(self) -> list[str]:
    """get a list of all accessible darwin roots when used for lookup of files/preferences/...

    ```python
    p.roots()  # ['/', '/var/root', '/var/mobile']
    ```
    """
    return [*(await super().roots()), "/var/mobile"]
````

#### get_airplane_mode

```
get_airplane_mode() -> bool
```

Return whether the device is in airplane mode.

```
p.get_airplane_mode()  # False
```

Source code in `src/rpcclient/rpcclient/clients/ios/client.py`

````
async def get_airplane_mode(self) -> bool:
    """Return whether the device is in airplane mode.

    ```python
    p.get_airplane_mode()  # False
    ```
    """
    # use MobileGestalt for a more accurate result
    return await type(self.mobile_gestalt).AirplaneMode(self.mobile_gestalt)
````

#### set_airplane_mode

```
set_airplane_mode(value: bool) -> None
```

set whether the device should enter airplane mode (turns off baseband, bt, etc...)

```
p.set_airplane_mode(True)
p.get_airplane_mode()  # True
```

Source code in `src/rpcclient/rpcclient/clients/ios/client.py`

````
async def set_airplane_mode(self, value: bool) -> None:
    """set whether the device should enter airplane mode (turns off baseband, bt, etc...)

    ```python
    p.set_airplane_mode(True)
    p.get_airplane_mode()  # True
    ```
    """
    radio_preferences = await (await self.symbols.objc_getClass("RadiosPreferences")).objc_call("new")
    await radio_preferences.objc_call("setAirplaneMode:", value)
    await radio_preferences.objc_call("synchronize")
````
