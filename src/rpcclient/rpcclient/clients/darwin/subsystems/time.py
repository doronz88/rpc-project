from datetime import datetime
from typing import TYPE_CHECKING, Generic

from rpcclient.clients.darwin._types import DarwinSymbolT_co
from rpcclient.clients.darwin.structs import timeval
from rpcclient.core._types import ClientBound


if TYPE_CHECKING:
    from rpcclient.clients.darwin.client import DarwinClient


class Time(ClientBound["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    def __init__(self, client: "DarwinClient[DarwinSymbolT_co]") -> None:
        """
        :param rpcclient.darwin.client.DarwinClient client:
        """
        self._client = client
        client.load_framework_lazy("CoreTime")

    async def now(self) -> datetime:
        """get current time

        ```python
        p.time.now()  # datetime.datetime(...)
        ```
        """
        async with self._client.safe_calloc(timeval.SIZE) as current:
            await self._client.symbols.gettimeofday(current, 0)
            time_of_day = await current.parse(timeval)
        return datetime.fromtimestamp(time_of_day.tv_sec + (time_of_day.tv_usec / (10**6)))

    async def set_current(self, new_time: datetime) -> None:
        """set current time

        ```python
        from datetime import datetime
        p.time.set_current(datetime(2024, 1, 1, 12, 0))  # also turns the automatic time zone off
        p.time.set_auto()
        ```
        """
        await self._client.symbols.TMSetAutomaticTimeZoneEnabled(0)
        async with self._client.safe_calloc(timeval.SIZE) as current:
            await current.poke(timeval(tv_sec=int(new_time.timestamp()), tv_usec=new_time.microsecond).build())
            await self._client.symbols.settimeofday(current, 0)

    async def set_auto(self) -> None:
        """opt-in automatic time settings

        ```python
        p.time.set_auto()
        p.time.is_set_automatically()  # True
        ```
        """
        await self._client.symbols.TMSetAutomaticTimeZoneEnabled(1)

    async def is_set_automatically(self) -> bool:
        """tell is time settings are set to automatic

        ```python
        p.time.is_set_automatically()
        ```
        """
        return bool(await self._client.symbols.TMIsAutomaticTimeZoneEnabled())

    async def boot_time(self) -> datetime:
        """Return when the target was booted (the `kern.boottime` sysctl).

        ```python
        p.time.boot_time()  # datetime.datetime(...)
        ```
        """
        timestamp = timeval.parse(await self._client.sysctl.get_by_name("kern.boottime")).tv_sec
        return datetime.fromtimestamp(timestamp)
