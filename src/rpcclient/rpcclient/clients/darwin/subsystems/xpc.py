from datetime import datetime
from typing import TYPE_CHECKING, Any, Generic
from uuid import UUID

from rpcclient.clients.darwin._types import DarwinSymbolT_co
from rpcclient.clients.darwin.common import CfSerializable
from rpcclient.clients.darwin.consts import XPC_ARRAY_APPEND
from rpcclient.clients.darwin.symbol import AbstractDarwinSymbol
from rpcclient.core._types import ClientBound
from rpcclient.core.structs.generic import Dl_info
from rpcclient.exceptions import BadReturnValueError, RpcXpcSerializationError
from rpcclient.utils import readonly


if TYPE_CHECKING:
    from rpcclient.clients.darwin.client import DarwinClient


class XPCObject(AbstractDarwinSymbol, Generic[DarwinSymbolT_co]):
    @readonly
    def _client(self) -> "DarwinClient[DarwinSymbolT_co]": ...

    def __init__(self, value: int, client: "DarwinClient[DarwinSymbolT_co]") -> None:
        XPCObject._client.set(self, client)
        self._sym: DarwinSymbolT_co = client.symbol(value)

    def _symbol_from_value(self, value: int) -> DarwinSymbolT_co:
        return self._client.symbol(value)

    async def peek(self, count: int, offset: int = 0) -> bytes:
        """Read `count` bytes of the object's memory, starting at `offset`.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.peek(8)
        ```
        """
        return await self._sym.peek(count, offset)

    async def poke(self, buf: bytes, offset: int = 0) -> Any:
        """Write `buf` into the object's memory, starting at `offset`.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.poke(d.peek(8))  # write the first 8 bytes back, unchanged
        ```
        """
        return await self._sym.poke(buf, offset)

    async def peek_str(self, encoding="utf-8") -> str:
        """peek string at given address

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.peek_str(encoding="latin-1")
        ```
        """
        return await self._sym.peek_str(encoding=encoding)

    @property
    def arch(self) -> object:
        return self._client.arch

    @property
    def endianness(self) -> str:
        return self._client._endianness

    async def get_dl_info(self) -> Dl_info:
        """Return the dladdr() info (image and nearest symbol) of the object's address."""
        return await self._sym.get_dl_info()

    async def type(self) -> int:
        """Return the object's XPC type (`xpc_get_type`), comparable with the `_xpc_type_*` symbols.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.type() == p.symbols._xpc_type_dictionary  # True
        ```
        """
        return await self._client.symbols.xpc_get_type(self)

    async def release(self) -> None:
        """
        See https://developer.apple.com/documentation/xpc/xpc_release(_:)?language=objc

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.release()
        ```
        """
        await self._client.symbols.xpc_release(self)


class XPCArray(XPCObject[DarwinSymbolT_co]):
    async def set_data(self, buf: bytes, index: int = XPC_ARRAY_APPEND) -> None:
        """
        See https://developer.apple.com/documentation/xpc/1505937-xpc_array_set_data?language=objc

        ```python
        array = p.xpc.create_xpc_array()
        array.set_data(b"hello")  # appended; pass an index to replace an existing element
        p.xpc.decode_xpc_object_using_cf_serialization(array)  # [b'hello']
        ```
        """
        await self._client.symbols.xpc_array_set_data(self, index, buf, len(buf))


class XPCDictionary(XPCObject[DarwinSymbolT_co]):
    async def set_string(self, key: str, value: str) -> None:
        """Set `key` to a string.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.set_string("name", "value")
        d.get_string("name")  # 'value'
        ```
        """
        await self._client.symbols.xpc_dictionary_set_string(self, key, value)

    async def set_int64(self, key: str, value: int) -> None:
        """Set `key` to a signed 64-bit integer.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.set_int64("delta", -5)
        d.get_int64("delta")  # -5
        ```
        """
        await self._client.symbols.xpc_dictionary_set_int64(self, key, value)

    async def set_uint64(self, key: str, value: int) -> None:
        """Set `key` to an unsigned 64-bit integer.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.set_uint64("count", 5)
        d.get_uint64("count")  # 5
        ```
        """
        await self._client.symbols.xpc_dictionary_set_uint64(self, key, value)

    async def set_bool(self, key: str, value: bool) -> None:
        """Set `key` to a boolean.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.set_bool("enabled", True)
        d.get_bool("enabled")  # True
        ```
        """
        await self._client.symbols.xpc_dictionary_set_bool(self, key, value)

    async def set_data(self, key: str, value: bytes) -> None:
        """Set `key` to a data (bytes) value.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.set_data("blob", b"hello")
        d.get_data("blob")  # b'hello'
        ```
        """
        await self._client.symbols.xpc_dictionary_set_data(self, key, value, len(value))

    async def set_fd(self, key: str, value: int) -> None:
        """Set `key` to a duplicate of `value`, a file descriptor of the server process.

        ```python
        fd = p.symbols.open("/etc/hosts", O_RDONLY)
        d = p.xpc.create_xpc_dictionary()
        d.set_fd("file", fd)
        ```
        """
        await self._client.symbols.xpc_dictionary_set_fd(self, key, value)

    async def set_uuid(self, key: str, value: UUID) -> None:
        """Set `key` to a UUID.

        ```python
        from uuid import UUID
        d = p.xpc.create_xpc_dictionary()
        d.set_uuid("id", UUID("12345678-1234-5678-1234-567812345678"))
        ```
        """
        await self._client.symbols.xpc_dictionary_set_uuid(self, key, value.bytes)

    async def set_dictionary(self, key: str, value: int) -> None:
        """Set `key` to another XPC dictionary.

        ```python
        d = p.xpc.create_xpc_dictionary()
        sub = p.xpc.create_xpc_dictionary()
        sub.set_string("k", "v")
        d.set_dictionary("sub", sub)
        d.get_dictionary("sub").get_string("k")  # 'v'
        ```
        """
        await self._client.symbols.xpc_dictionary_set_value(self, key, value)

    async def set_object(self, key: str, obj: XPCObject) -> None:
        """Set `key` to any XPC object. Same as `set_value()`.

        ```python
        d = p.xpc.create_xpc_dictionary()
        array = p.xpc.create_xpc_array()
        array.set_data(b"hello")
        d.set_object("items", array)
        p.xpc.decode_xpc_object_using_cf_serialization(d.get_object("items"))  # [b'hello']
        ```
        """
        await self._client.symbols.xpc_dictionary_set_value(self, key, obj)

    async def set_value(self, key: str, obj: XPCObject) -> None:
        """Set `key` to any XPC object (`xpc_dictionary_set_value`), e.g. another dictionary or an array.

        ```python
        d = p.xpc.create_xpc_dictionary()
        sub = p.xpc.create_xpc_dictionary()
        sub.set_string("k", "v")
        d.set_value("sub", sub)
        p.xpc.decode_xpc_object_using_cf_serialization(d.get_value("sub"))  # {'k': 'v'}
        ```
        """
        await self._client.symbols.xpc_dictionary_set_value(self, key, obj)

    async def get_string(self, key: str) -> str:
        """Return the string stored under `key`.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.set_string("name", "value")
        d.get_string("name")  # 'value'
        ```
        """
        return await (await self._client.symbols.xpc_dictionary_get_string(self, key)).peek_str()

    async def get_int64(self, key: str) -> int:
        """Return the signed 64-bit integer stored under `key`.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.set_int64("delta", -5)
        d.get_int64("delta")  # -5
        ```
        """
        return (await self._client.symbols.xpc_dictionary_get_int64(self, key)).c_int64

    async def get_uint64(self, key: str) -> int:
        """Return the unsigned 64-bit integer stored under `key`.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.set_uint64("count", 5)
        d.get_uint64("count")  # 5
        ```
        """
        return (await self._client.symbols.xpc_dictionary_get_uint64(self, key)).c_uint64

    async def get_bool(self, key: str) -> bool:
        """Return the boolean stored under `key`.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.set_bool("enabled", True)
        d.get_bool("enabled")  # True
        ```
        """
        return (await self._client.symbols.xpc_dictionary_get_bool(self, key)).c_bool

    async def get_data(self, key: str) -> bytes:
        """Return the data (bytes) stored under `key`.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.set_data("blob", b"hello")
        d.get_data("blob")  # b'hello'
        ```
        """
        async with self._client.safe_malloc(8) as p_length:
            return await (await self._client.symbols.xpc_dictionary_get_data(self, key, p_length)).peek(
                await p_length.getindex(0)
            )

    async def get_fd(self, key: str) -> int:
        """Return a new file descriptor (`xpc_dictionary_dup_fd`) of the server process for the one stored under
        `key`, or -1 if there is none. Close it when done.

        ```python
        fd = p.symbols.open("/etc/hosts", O_RDONLY)
        d = p.xpc.create_xpc_dictionary()
        d.set_fd("file", fd)
        dup = d.get_fd("file")  # another descriptor of the same open file
        p.symbols.close(dup)
        ```
        """
        return (await self._client.symbols.xpc_dictionary_dup_fd(self, key)).c_int32

    async def get_uuid(self, key: str) -> UUID:
        """Return the UUID stored under `key`.

        ```python
        from uuid import UUID
        d = p.xpc.create_xpc_dictionary()
        d.set_uuid("id", UUID("12345678-1234-5678-1234-567812345678"))
        d.get_uuid("id")  # UUID('12345678-1234-5678-1234-567812345678')
        ```
        """
        return UUID(bytes=await (await self._client.symbols.xpc_dictionary_get_uuid(self, key)).peek(16))

    async def get_dictionary(self, key: str) -> "XPCDictionary":
        """Return the dictionary stored under `key`.

        ```python
        d = p.xpc.create_xpc_dictionary()
        sub = p.xpc.create_xpc_dictionary()
        sub.set_string("k", "v")
        d.set_value("sub", sub)
        d.get_dictionary("sub").get_string("k")  # 'v'
        ```
        """
        return XPCDictionary(await self._client.symbols.xpc_dictionary_get_dictionary(self, key), self._client)

    async def get_object(self, key: str) -> XPCObject:
        """Return the XPC object stored under `key`. Same as `get_value()`.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.set_string("name", "value")
        d.get_object("name").type() == p.symbols._xpc_type_string  # True
        ```
        """
        return XPCObject(await self._client.symbols.xpc_dictionary_get_value(self, key), self._client)

    async def get_value(self, key: str) -> XPCObject:
        """Return the XPC object stored under `key` (`xpc_dictionary_get_value`). It equals 0 if there is no such key.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.set_string("name", "value")
        d.get_value("name") != 0  # True
        d.get_value("missing") == 0  # True
        ```
        """
        return XPCObject(await self._client.symbols.xpc_dictionary_get_value(self, key), self._client)


class Xpc(ClientBound["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    def __init__(self, client: "DarwinClient[DarwinSymbolT_co]") -> None:
        """
        :param rpcclient.darwin.client.DarwinClient client:
        """
        self._client = client
        self._client.load_framework_lazy("DuetActivityScheduler")
        self._service_cache: dict[str, DarwinSymbolT_co] = {}

    async def sharedScheduler(self) -> DarwinSymbolT_co:
        """Return the shared `_DASScheduler` object of the DuetActivityScheduler framework.

        ```python
        scheduler = p.xpc.sharedScheduler()
        ```
        """
        return await (await self._client.symbols.objc_getClass("_DASScheduler")).objc_call("sharedScheduler")

    async def create_xpc_dictionary(self) -> XPCDictionary:
        """Create an empty XPC dictionary on the target.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.set_string("name", "value")
        p.xpc.decode_xpc_object_using_cf_serialization(d)  # {'name': 'value'}
        ```
        """
        return XPCDictionary(await self._client.symbols.xpc_dictionary_create(0, 0, 0), self._client)

    async def create_xpc_array(self) -> XPCArray:
        """Create an empty XPC array on the target.

        ```python
        array = p.xpc.create_xpc_array()
        array.set_data(b"hello")
        ```
        """
        return XPCArray(await self._client.symbols.xpc_array_create_empty(), self._client)

    async def send_xpc_dictionary(self, service_name: str, message: XPCDictionary) -> XPCDictionary:
        """
        Send a native XPC dictionary to a XPC service synchronously and return result.

        ```python
        message = p.xpc.create_xpc_dictionary()
        message.set_uint64("mDNSResponderStateDump", 1)
        reply = p.xpc.send_xpc_dictionary("com.apple.mDNSResponder.log_utility", message)
        reply.get_uint64("DaemonReplyStatusToClient")
        ```

        :param service_name: mach service name
        :param message: xpc message to send
        :return: received response
        """
        return XPCDictionary(await self.send_message_raw(service_name, message), self._client)

    async def send_message_using_cf_serialization(
        self, service_name: str, message: CfSerializable, decode_cf: bool = True
    ) -> CfSerializable:
        """
        Send a CFObject serialized over an XPC object to a XPC service synchronously and return reply.

        ```python
        p.xpc.send_message_using_cf_serialization("com.apple.example.service", {"Command": "Status"})
        ```

        :param service_name: mach service name
        :param message: xpc message to send
        :param decode_cf: should response be decoded as CFObject-over-XPCObject or a native XPC object
        :return: received response
        """
        message_raw = await self.encode_xpc_message_using_cf_serialization(message)
        if message_raw == 0:
            raise RpcXpcSerializationError
        response = await self.send_message_raw(service_name, message_raw)
        if response == 0:
            raise RpcXpcSerializationError
        return (
            await self.decode_xpc_message_using_cf_serialization(response)
            if decode_cf
            else await self.decode_xpc_object_using_cf_serialization(response)
        )

    async def send_object_using_cf_serialization(self, service_name: str, message: CfSerializable) -> CfSerializable:
        """
        Send a native XPC object serialized over a CFObject to a XPC service synchronously and return reply.

        ```python
        p.xpc.send_object_using_cf_serialization("com.apple.example.service", {"Command": "Status"})
        ```

        :param service_name: mach service name
        :param message: xpc message to send
        :return: received response
        """
        message_raw = await self.encode_xpc_object_using_cf_serialization(message)
        if message_raw == 0:
            raise RpcXpcSerializationError()
        response = await self.send_message_raw(service_name, message_raw)
        if response == 0:
            raise RpcXpcSerializationError()
        return await self.decode_xpc_object_using_cf_serialization(response)

    async def decode_xpc_object_using_cf_serialization(self, address: int) -> CfSerializable:
        """
        Convert XPC object to python object using CF serialization.

        ```python
        d = p.xpc.create_xpc_dictionary()
        d.set_int64("Delay", 5)
        p.xpc.decode_xpc_object_using_cf_serialization(d)  # {'Delay': 5}
        ```
        """
        return await (await self._client.symbols._CFXPCCreateCFObjectFromXPCObject(address)).py()

    async def encode_xpc_object_using_cf_serialization(self, obj: CfSerializable) -> DarwinSymbolT_co:
        """
        Convert python object to XPC object using CF conversion.

        ```python
        obj = p.xpc.encode_xpc_object_using_cf_serialization({"Delay": 5, "Priority": "Utility"})
        p.xpc.decode_xpc_object_using_cf_serialization(obj)  # {'Delay': 5, 'Priority': 'Utility'}
        ```
        """
        return await self._client.symbols._CFXPCCreateXPCObjectFromCFObject(await self._client.cf(obj))

    async def decode_xpc_message_using_cf_serialization(self, address: int) -> CfSerializable:
        """
        Convert a CFObject serialized over an XPCObject to python object

        ```python
        message = p.xpc.encode_xpc_message_using_cf_serialization({"Delay": 5})
        p.xpc.decode_xpc_message_using_cf_serialization(message)  # {'Delay': 5}
        ```
        """
        return await (await self._client.symbols._CFXPCCreateCFObjectFromXPCMessage(address)).py()

    async def encode_xpc_message_using_cf_serialization(self, obj: CfSerializable) -> DarwinSymbolT_co:
        """
        Convert python object to a CFObject serialized over an XPCObject

        ```python
        message = p.xpc.encode_xpc_message_using_cf_serialization({"Delay": 5})
        p.xpc.decode_xpc_message_using_cf_serialization(message)  # {'Delay': 5}
        ```
        """
        return await self._client.symbols._CFXPCCreateXPCMessageWithCFObject(await self._client.cf(obj))

    async def send_message_raw(self, service_name: str, message_raw: int) -> DarwinSymbolT_co:
        """Send a RAW xpc object to given service_name and wait reply.

        ```python
        message = p.xpc.create_xpc_dictionary()
        message.set_uint64("mDNSResponderStateDump", 1)
        reply = p.xpc.send_message_raw("com.apple.mDNSResponder.log_utility", message)  # the reply's symbol
        ```
        """
        conn = await self._connect_to_mach_service(service_name)
        return await self._client.symbols.xpc_connection_send_message_with_reply_sync(conn, message_raw)

    async def force_run_activities(self, activities: list[str]) -> None:
        """Ask the DuetActivityScheduler to run the given activities right away.

        ```python
        p.xpc.force_run_activities(["com.apple.example.activity"])
        ```
        """
        await (await type(self).sharedScheduler(self)).objc_call(
            "forceRunActivities:", await self._client.cf(activities)
        )

    async def loaded_activities(self) -> dict:
        """Return root's `com.apple.xpc.activity2` preferences: the state of the XPC activities.

        ```python
        activities = p.xpc.loaded_activities()
        activities["ActivityBaseDates"]  # {activity name: datetime, ...}
        ```
        """
        return await self._client.preferences.cf.get_dict("com.apple.xpc.activity2", "root")

    async def set_activity_base_date(self, name: str, date: datetime) -> None:
        """Set the entry of the activity `name` in the `ActivityBaseDates` of the XPC activities preferences.

        ```python
        from datetime import datetime
        p.xpc.set_activity_base_date("com.apple.example.activity", datetime(2024, 1, 1))
        ```
        """
        activity_base_dates = (await type(self).loaded_activities(self))["ActivityBaseDates"]
        activity_base_dates[name] = date
        await self._client.preferences.cf.set(
            "ActivityBaseDates", activity_base_dates, "com.apple.xpc.activity2", "root"
        )

    async def _connect_to_mach_service(self, service_name: str) -> DarwinSymbolT_co:
        if service_name not in self._service_cache:
            conn = await self._client.symbols.xpc_connection_create_mach_service(service_name, 0, 0)
            if conn == 0:
                raise BadReturnValueError("failed to create xpc connection")
            await self._client.symbols.xpc_connection_set_event_handler(conn, await self._client.get_dummy_block())
            await self._client.symbols.xpc_connection_resume(conn)
            self._service_cache[service_name] = conn

        return self._service_cache[service_name]
