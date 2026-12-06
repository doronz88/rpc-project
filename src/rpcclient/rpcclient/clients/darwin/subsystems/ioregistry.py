from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING, Generic, TypeVar, cast
from typing_extensions import Self

from rpcclient.clients.darwin._types import DarwinSymbolT_co
from rpcclient.clients.darwin.common import CfSerializable
from rpcclient.clients.darwin.consts import MACH_PORT_NULL, kCFAllocatorDefault, kIOServicePlane
from rpcclient.clients.darwin.structs import IO_NAME_SIZE
from rpcclient.core._types import ClientBound
from rpcclient.core.allocated import Allocated
from rpcclient.exceptions import BadReturnValueError, RpcClientException


if TYPE_CHECKING:
    from rpcclient.clients.darwin.client import DarwinClient


CfSerializableT = TypeVar("CfSerializableT", bound=CfSerializable)
_CfSerializableAny = cast(type[CfSerializable], object)


class IOService(Allocated["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    """representation of a remote IOService"""

    def __init__(self, client: "DarwinClient[DarwinSymbolT_co]", service: DarwinSymbolT_co, name: str) -> None:
        super().__init__()
        self._client = client
        self._service: DarwinSymbolT_co = service
        self.name: str = name

    @classmethod
    async def create(cls, client: "DarwinClient[DarwinSymbolT_co]", service: int) -> Self:
        """Wrap the registry entry `service` (an `io_registry_entry_t`), reading its name.

        ```python
        from rpcclient.clients.darwin.subsystems.ioregistry import IOService
        entry = p.symbols.IOServiceGetMatchingService(0, p.symbols.IOServiceMatching("IOPMPowerSource"))
        service = IOService.create(p, entry)
        service.name  # e.g. 'AppleSmartBattery'
        ```
        """
        async with client.safe_malloc(IO_NAME_SIZE) as name:
            if await client.symbols.IORegistryEntryGetName(service, name):
                raise BadReturnValueError("IORegistryEntryGetName failed")
            name = await name.peek_str()

        return cls(client, client.symbol(service), name)

    async def properties(self) -> dict:
        """Return all of the entry's properties.

        ```python
        root = p.ioregistry.root()
        root.properties()["IOKitBuildVersion"]  # 'Darwin Kernel Version ...'
        ```
        """
        async with self._client.safe_malloc(8) as p_properties:
            if await self._client.symbols.IORegistryEntryCreateCFProperties(
                self._service, p_properties, kCFAllocatorDefault, 0
            ):
                raise BadReturnValueError("IORegistryEntryCreateCFProperties failed")
            return await (await p_properties.getindex(0)).py(dict)

    async def _iter(self) -> "AsyncGenerator[IOService[DarwinSymbolT_co]]":
        async with self._client.safe_malloc(8) as p_child_iter:
            if await self._client.symbols.IORegistryEntryGetChildIterator(self._service, kIOServicePlane, p_child_iter):
                raise BadReturnValueError("IORegistryEntryGetChildIterator failed")
            child_iter = await p_child_iter.getindex(0)

        while child := await self._client.symbols.IOIteratorNext(child_iter):
            yield await IOService.create(self._client, child)

    def __aiter__(self) -> "AsyncGenerator[IOService[DarwinSymbolT_co]]":
        return self._iter()

    async def set(self, properties: dict) -> None:
        """Set properties of the entry (`IORegistryEntrySetCFProperties`).

        ```python
        power_source = p.ioregistry.power_source()
        power_source.set({"CurrentCapacity": 50})
        ```
        """
        await self._client.symbols.IORegistryEntrySetCFProperties(self._service, await self._client.cf(properties))

    async def get(
        self, key: str, typ: type[CfSerializableT] | tuple[type[CfSerializableT], ...] = _CfSerializableAny
    ) -> CfSerializableT:
        """Return the entry's property `key`, or None if it has none. With `typ`, assert the value is of that type.

        ```python
        root = p.ioregistry.root()
        root.get("IOKitBuildVersion", str)  # 'Darwin Kernel Version ...'
        ```
        """
        return await (
            await self._client.symbols.IORegistryEntryCreateCFProperty(
                self._service, await self._client.cf(key), kCFAllocatorDefault, 0
            )
        ).py(typ)

    async def _deallocate(self) -> None:
        await self._client.symbols.IOObjectRelease(self._service)

    def __repr__(self):
        return f"<{self.__class__.__name__} NAME:{self.name}>"


class BacklightControlService(IOService[DarwinSymbolT_co]):
    async def display_parameters(self) -> dict:
        """Return the `IODisplayParameters` property: the display's parameters, such as `brightness`.

        ```python
        backlight = p.ioregistry.backlight_control()
        backlight.display_parameters()["brightness"]["value"]
        ```
        """
        return await self.get("IODisplayParameters", dict)

    async def get_brightness(self) -> int:
        """Return the raw brightness value.

        ```python
        backlight = p.ioregistry.backlight_control()
        backlight.get_brightness()
        ```
        """
        return (await type(self).display_parameters(self))["brightness"]["value"]

    async def set_brightness(self, value: int) -> None:
        """Set the raw brightness value; 0 also turns the backlight off.

        ```python
        backlight = p.ioregistry.backlight_control()
        backlight.set_brightness(backlight.get_brightness() // 2)
        ```
        """
        await self.set({"EnableBacklight": bool(value)})
        await self.set({"brightness": value})


class PowerSourceService(IOService[DarwinSymbolT_co]):
    async def battery_voltage(self) -> int:
        """Return the battery's raw voltage (the `AppleRawBatteryVoltage` property).

        ```python
        power_source = p.ioregistry.power_source()
        power_source.battery_voltage()
        ```
        """
        return await self.get("AppleRawBatteryVoltage", int)

    async def get_charging(self) -> bool:
        """Return whether the battery is charging.

        ```python
        power_source = p.ioregistry.power_source()
        power_source.get_charging()
        ```
        """
        return await self.get("IsCharging", bool)

    async def set_charging(self, value: bool) -> None:
        """Make the power source report that it is charging and connected to external power, or neither.

        ```python
        power_source = p.ioregistry.power_source()
        power_source.set_charging(False)
        ```
        """
        await self.set({"IsCharging": value, "ExternalConnected": value})

    async def get_external_connected(self) -> bool:
        """Return whether external power is connected.

        ```python
        power_source = p.ioregistry.power_source()
        power_source.get_external_connected()
        ```
        """
        return await self.get("ExternalConnected", bool)

    async def set_external_connected(self, value: bool) -> None:
        """Make the power source report whether external power is connected.

        ```python
        power_source = p.ioregistry.power_source()
        power_source.set_external_connected(False)
        ```
        """
        await self.set({"ExternalConnected": value})

    async def get_current_capacity(self) -> int:
        """Return the battery's current capacity (the `CurrentCapacity` property).

        ```python
        power_source = p.ioregistry.power_source()
        power_source.get_current_capacity()
        ```
        """
        return await self.get("CurrentCapacity", int)

    async def set_current_capacity(self, value: int) -> None:
        """Make the power source report the given current capacity.

        ```python
        power_source = p.ioregistry.power_source()
        power_source.set_current_capacity(50)
        ```
        """
        await self.set({"CurrentCapacity": value})

    async def get_at_warn_level(self) -> bool:
        """Return whether the battery is at its low-battery warning level.

        ```python
        power_source = p.ioregistry.power_source()
        power_source.get_at_warn_level()
        ```
        """
        return await self.get("AtWarnLevel", bool)

    async def set_at_warn_level(self, value: bool) -> None:
        """Make the power source report whether the battery is at its low-battery warning level.

        ```python
        power_source = p.ioregistry.power_source()
        power_source.set_at_warn_level(True)
        ```
        """
        await self.set({"AtWarnLevel": value})

    async def time_remaining(self) -> int:
        """Return the `TimeRemaining` property of the power source.

        ```python
        power_source = p.ioregistry.power_source()
        power_source.time_remaining()
        ```
        """
        return await self.get("TimeRemaining", int)

    async def get_temperature(self) -> int:
        """Return the battery's temperature (the `Temperature` property).

        ```python
        power_source = p.ioregistry.power_source()
        power_source.get_temperature()
        ```
        """
        return await self.get("Temperature", int)

    async def set_temperature(self, value: int) -> None:
        """Make the power source report the given temperature.

        ```python
        power_source = p.ioregistry.power_source()
        power_source.set_temperature(3000)
        ```
        """
        await self.set({"Temperature": value})


class IORegistry(ClientBound["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    """
    IORegistry utils
    https://developer.apple.com/library/archive/documentation/DeviceDrivers/Conceptual/IOKitFundamentals/TheRegistry/TheRegistry.html
    """

    def __init__(self, client: "DarwinClient[DarwinSymbolT_co]") -> None:
        """
        :param rpcclient.darwin.client.DarwinClient client:
        """
        self._client = client

    async def backlight_control(self) -> BacklightControlService[DarwinSymbolT_co]:
        """Return the service that controls the display's backlight (the one with a `backlight-control` property).

        ```python
        backlight = p.ioregistry.backlight_control()
        backlight.get_brightness()
        ```
        """
        service = await self._client.symbols.IOServiceGetMatchingService(
            0, await self._client.cf({"IOPropertyMatch": {"backlight-control": True}})
        )
        if not service:
            raise RpcClientException("IOServiceGetMatchingService failed")
        return await BacklightControlService.create(self._client, service)

    async def power_source(self) -> PowerSourceService[DarwinSymbolT_co]:
        """Return the `IOPMPowerSource` service: the battery.

        ```python
        power_source = p.ioregistry.power_source()
        power_source.name  # e.g. 'AppleSmartBattery'
        power_source.get_external_connected()
        ```
        """
        service = await self._client.symbols.IOServiceGetMatchingService(
            0, await self._client.symbols.IOServiceMatching("IOPMPowerSource")
        )
        if not service:
            raise RpcClientException("IOServiceGetMatchingService failed")
        return await PowerSourceService.create(self._client, service)

    async def root(self) -> IOService[DarwinSymbolT_co]:
        """Return the root entry of the registry. Iterate an entry with `async for` to get its children.

        ```python
        root = await p.ioregistry.root()
        async for child in root:
            print(child.name, len(await child.properties()))
        ```
        """
        async with self._client.safe_malloc(4) as p_master_port:
            await self._client.symbols.IOMasterPort(MACH_PORT_NULL, p_master_port)
            return await IOService.create(
                self._client, await self._client.symbols.IORegistryGetRootEntry(await p_master_port.getindex(0))
            )
