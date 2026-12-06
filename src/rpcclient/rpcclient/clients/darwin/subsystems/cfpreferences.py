from contextlib import suppress
from typing import TYPE_CHECKING, Generic

from rpcclient.clients.darwin._types import DarwinSymbolT_co
from rpcclient.clients.darwin.common import CfSerializable, CfSerializableAny, CfSerializableT
from rpcclient.core._types import ClientBound
from rpcclient.exceptions import BadReturnValueError, NoSuchPreferenceError, RpcClientException


if TYPE_CHECKING:
    from rpcclient.clients.darwin.client import DarwinClient

kCFPreferencesCurrentUser = "kCFPreferencesCurrentUser"
kCFPreferencesAnyUser = "kCFPreferencesAnyUser"
kCFPreferencesCurrentHost = "kCFPreferencesCurrentHost"
kCFPreferencesAnyHost = "kCFPreferencesAnyHost"
GLOBAL_DOMAIN = "Apple Global Domain"


class CFPreferences(ClientBound["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    """
    API to the CFPreferences* functions - preferences managed by cfprefsd.
    https://developer.apple.com/documentation/corefoundation/preferences_utilities?language=objc
    """

    def __init__(self, client: "DarwinClient[DarwinSymbolT_co]") -> None:
        self._client = client

    async def get_keys(
        self, application_id: str, username: str = kCFPreferencesCurrentUser, hostname: str = kCFPreferencesAnyHost
    ) -> list[str]:
        """wrapper for CFPreferencesCopyKeyList

        ```python
        p.preferences.cf.get_keys("com.apple.xpc.activity2", "root")  # ['ProductBuildVersion', ...]
        ```
        """
        keys = await (
            await self._client.symbols.CFPreferencesCopyKeyList(
                await self._client.cf(application_id),
                await self._client.cf(username),
                await self._client.cf(hostname),
            )
        ).py()

        if keys is None:
            raise NoSuchPreferenceError()

        assert isinstance(keys, list)
        return keys

    async def get_value(
        self,
        key: str,
        application_id: str,
        username: str = kCFPreferencesCurrentUser,
        hostname: str = kCFPreferencesAnyHost,
        typ: type[CfSerializableT] | tuple[type[CfSerializableT], ...] = CfSerializableAny,
    ) -> CfSerializableT:
        """wrapper for CFPreferencesCopyValue

        ```python
        p.preferences.cf.get_value("AppleLocale", "Apple Global Domain", "mobile")  # e.g. 'en_US'
        p.preferences.cf.get_value("ProductBuildVersion", "com.apple.xpc.activity2", "root", typ=str)
        p.preferences.cf.get_value("missing", "com.apple.xpc.activity2", "root")  # None
        ```
        """
        value = await (
            await self._client.symbols.CFPreferencesCopyValue(
                await self._client.cf(key),
                await self._client.cf(application_id),
                await self._client.cf(username),
                await self._client.cf(hostname),
            )
        ).py(typ)

        return value

    async def get_dict(
        self, application_id: str, username: str = kCFPreferencesCurrentUser, hostname: str = kCFPreferencesAnyHost
    ) -> dict:
        """get a dictionary representation of given preference

        ```python
        p.preferences.cf.get_dict("com.apple.xpc.activity2", "root")["ActivityBaseDates"]  # {name: datetime, ...}
        ```
        """
        key_list = await self.get_keys(application_id, username, hostname)
        if not key_list:
            raise RpcClientException(f"failed to get key list for: {application_id}/{username}/{hostname}")

        return {k: await self.get_value(k, application_id, username, hostname) for k in key_list}

    async def set(
        self,
        key: str,
        value: CfSerializable,
        application_id: str,
        username: str = kCFPreferencesCurrentUser,
        hostname: str = kCFPreferencesAnyHost,
    ):
        """wrapper for CFPreferencesSetValue

        ```python
        p.preferences.cf.set("greeting", "hello", "com.example.app")
        p.preferences.cf.get_value("greeting", "com.example.app")  # 'hello'
        ```
        """
        await self._client.symbols.CFPreferencesSetValue(
            await self._client.cf(key),
            await self._client.cf(value),
            await self._client.cf(application_id),
            await self._client.cf(username),
            await self._client.cf(hostname),
        )

    async def remove(
        self,
        key: str,
        application_id: str,
        username: str = kCFPreferencesCurrentUser,
        hostname: str = kCFPreferencesAnyHost,
    ):
        """remove a given key from a preference

        ```python
        p.preferences.cf.remove("greeting", "com.example.app")
        ```
        """
        await self._client.symbols.CFPreferencesSetValue(
            await self._client.cf(key),
            0,
            await self._client.cf(application_id),
            await self._client.cf(username),
            await self._client.cf(hostname),
        )

    async def set_dict(
        self,
        d: dict,
        application_id: str,
        username: str = kCFPreferencesCurrentUser,
        hostname: str = kCFPreferencesAnyHost,
    ):
        """set entire preference dictionary (erase first if exists)

        ```python
        p.preferences.cf.set_dict({"enabled": True, "names": ["a", "b"]}, "com.example.app")
        p.preferences.cf.get_dict("com.example.app")  # {'enabled': True, 'names': ['a', 'b']}
        ```
        """
        with suppress(NoSuchPreferenceError):
            await self.clear(application_id, username, hostname)
        await self.update_dict(d, application_id, username, hostname)

    async def update_dict(
        self,
        d: dict,
        application_id: str,
        username: str = kCFPreferencesCurrentUser,
        hostname: str = kCFPreferencesAnyHost,
    ):
        """update preference dictionary

        ```python
        p.preferences.cf.set("greeting", "hello", "com.example.app")
        p.preferences.cf.update_dict({"count": 5}, "com.example.app")
        p.preferences.cf.get_dict("com.example.app")  # {'count': 5, 'greeting': 'hello'}
        ```
        """
        for k, v in d.items():
            await self.set(k, v, application_id, username, hostname)

    async def clear(
        self, application_id: str, username: str = kCFPreferencesCurrentUser, hostname: str = kCFPreferencesAnyHost
    ):
        """remove all values from given preference

        ```python
        p.preferences.cf.clear("com.example.app")
        ```
        """
        for k in await self.get_keys(application_id, username, hostname):
            await self.remove(k, application_id, username, hostname)

    async def sync(
        self, application_id: str, username: str = kCFPreferencesCurrentUser, hostname: str = kCFPreferencesAnyHost
    ):
        """Write pending changes of the preference to permanent storage and read the latest values from it
        (`CFPreferencesSynchronize`).

        ```python
        p.preferences.cf.set("greeting", "hello", "com.example.app")
        p.preferences.cf.sync("com.example.app")
        ```
        """
        if not await self._client.symbols.CFPreferencesSynchronize(
            await self._client.cf(application_id),
            await self._client.cf(username),
            await self._client.cf(hostname),
        ):
            raise BadReturnValueError("CFPreferencesSynchronize() failed")
