import platform
import plistlib
import posixpath
import uuid
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Generic

from rpcclient.clients.darwin._types import DarwinSymbolT_co
from rpcclient.clients.darwin.subsystems.scpreferences import SCPreference
from rpcclient.core._types import ClientBound


if TYPE_CHECKING:
    from rpcclient.clients.ios.client import IosClient

PAIR_RECORD_PATH = "/var/root/Library/Lockdown/pair_records"
DATA_ARK_PATH = "/var/root/Library/Lockdown/data_ark.plist"
FAR_FUTURE_DATE = datetime(9999, 1, 1)


class PairRecord(ClientBound["IosClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    """Represents a Lockdown pairing record for a host."""

    def __init__(self, client: "IosClient[DarwinSymbolT_co]", host_id: str) -> None:
        self._client = client
        self._host_id: str = host_id

    @property
    def host_id(self) -> str:
        """Return the host ID for this pairing record."""
        return self._host_id

    async def record(self) -> dict:
        """Return the raw pairing record plist as a dictionary.

        ```python
        p.lockdown.pair_records()[0].record()["HostName"]  # the name of the paired host
        ```
        """
        return plistlib.loads(
            await self._client.fs.read_file(posixpath.join(PAIR_RECORD_PATH, f"{self._host_id}.plist"))
        )

    async def get_date(self) -> datetime:
        """Return the pairing date for this host.

        ```python
        p.lockdown.pair_records()[0].get_date()  # a datetime.datetime
        ```
        """
        return (await type(self._client.lockdown).pair_dates(self._client.lockdown))[self._host_id]

    async def set_date(self, value: datetime) -> None:
        """Set the pairing date for this host.

        ```python
        from datetime import datetime

        p.lockdown.pair_records()[0].set_date(datetime.now())
        ```
        """
        await self._client.lockdown.set_pair_date(self._host_id, value)

    async def expiration_date(self) -> datetime:
        """Return the pairing expiration date (pairing date + 30 days).

        ```python
        p.lockdown.pair_records()[0].expiration_date()  # a datetime.datetime
        ```
        """
        return await type(self).get_date(self) + timedelta(days=30)

    async def disable_expiration(self) -> None:
        """Disable expiration by setting the date far in the future.

        ```python
        p.lockdown.get_self_pair_record().disable_expiration()
        ```
        """
        await type(self).set_date(self, FAR_FUTURE_DATE)

    def __repr__(self) -> str:
        exp_str = ""
        return f"<{self.__class__.__name__} HOST_ID:{self.host_id}{exp_str}>"


class Lockdown(ClientBound["IosClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    """Access and manage Lockdown pairing records and data ark."""

    def __init__(self, client: "IosClient[DarwinSymbolT_co]") -> None:
        self._client = client

    @staticmethod
    def get_host_id(hostname: str | None = None) -> str:
        """Return the uppercase host ID for a hostname (default: local hostname).

        ```python
        p.lockdown.get_host_id("my-mac.local")  # 'DAA522D5-90B8-3817-84EB-CF33C46E40B1'
        ```
        """
        hostname = platform.node() if hostname is None else hostname
        host_id = uuid.uuid3(uuid.NAMESPACE_DNS, hostname)
        return str(host_id).upper()

    async def pair_records(self) -> list[PairRecord]:
        """Return the list of existing pairing records.

        ```python
        p.lockdown.pair_records()  # e.g. [<PairRecord HOST_ID:D8A37E5D-7747-4C5B-9D9D-A3368006FAB8>]
        ```
        """
        return [
            PairRecord(self._client, filename.split(".")[0])
            for filename in await self._client.fs.listdir(PAIR_RECORD_PATH)
        ]

    async def pair_dates(self) -> dict:
        """Return a mapping of host_id -> pairing date.

        ```python
        p.lockdown.pair_dates()  # e.g. {'D8A37E5D-7747-4C5B-9D9D-A3368006FAB8': datetime.datetime(2026, 12, 6, 8, 40)}
        ```
        """
        raw = await self._client.preferences.cf.get_dict("com.apple.mobile.ldpair", "mobile", "kCFPreferencesAnyHost")
        return {host_id: datetime.fromtimestamp(timestmap) for host_id, timestmap in raw.items()}

    async def data_ark(self) -> SCPreference[DarwinSymbolT_co]:
        """Return the data_ark plist as an SCPreference handle.

        ```python
        async with await p.lockdown.data_ark() as data_ark:
            print(await data_ark.get("-DeviceName"))  # e.g. iPhone
        ```
        """
        return await self._client.preferences.sc.open(DATA_ARK_PATH)

    async def set_pair_date(self, host_id: str, date: datetime) -> None:
        """Set the pairing date for a given host ID.

        ```python
        from datetime import datetime

        p.lockdown.set_pair_date(p.lockdown.get_host_id(), datetime.now())
        ```
        """
        await self._client.preferences.cf.set(
            host_id, int(date.timestamp()), "com.apple.mobile.ldpair", "mobile", "kCFPreferencesAnyHost"
        )

    async def get_pair_record_by_host_id(self, host_id: str) -> PairRecord[DarwinSymbolT_co]:
        """Return the PairRecord for a specific host ID.

        ```python
        p.lockdown.get_pair_record_by_host_id("D8A37E5D-7747-4C5B-9D9D-A3368006FAB8").get_date()
        ```
        """
        return PairRecord(self._client, host_id)

    async def get_pair_record_by_hostname(self, hostname: str) -> PairRecord[DarwinSymbolT_co]:
        """Return the PairRecord for a hostname.

        ```python
        p.lockdown.get_pair_record_by_hostname("my-mac.local")
        # <PairRecord HOST_ID:DAA522D5-90B8-3817-84EB-CF33C46E40B1>
        ```
        """
        return PairRecord(self._client, self.get_host_id(hostname))

    async def get_self_pair_record(self) -> PairRecord[DarwinSymbolT_co]:
        """Return the PairRecord for the current host.

        ```python
        p.lockdown.get_self_pair_record().host_id  # same as p.lockdown.get_host_id()
        ```
        """
        return await self.get_pair_record_by_host_id(self.get_host_id())

    async def add_pair_record(self, pair_record: dict, date: datetime, hostname: str | None = None) -> None:
        """Add a new pairing record and set its pairing date.

        `HostPrivateKey`, if present, is dropped before the record is written (`pair_record` itself is left intact). The record
        is stored under the host ID of `hostname` (default: the local hostname).

        ```python
        import plistlib
        from datetime import datetime

        pair_record = plistlib.loads(open("pair_record.plist", "rb").read())
        p.lockdown.add_pair_record(pair_record, datetime.now())
        ```
        """
        pair_record = dict(pair_record)
        # remove private key from pair record before adding it
        pair_record.pop("HostPrivateKey", None)

        host_id = self.get_host_id(hostname)
        await self._client.fs.write_file(
            posixpath.join(PAIR_RECORD_PATH, f"{host_id}.plist"), plistlib.dumps(pair_record)
        )
        await self.set_pair_date(host_id, date)

    async def disable_expiration_for_all_existing_pair_records(self) -> None:
        """Disable expiration for all existing pairing records.

        ```python
        p.lockdown.disable_expiration_for_all_existing_pair_records()
        ```
        """
        for record in await type(self).pair_records(self):
            await record.disable_expiration()
