import socket as pysock
import sqlite3
import struct
from collections import namedtuple
from typing import TYPE_CHECKING, Generic

from rpcclient.clients.darwin._types import DarwinSymbolT_co
from rpcclient.core.structs.consts import AF_INET, AF_INET6, SIGKILL
from rpcclient.core.subsystems.network import Network


if TYPE_CHECKING:
    from rpcclient.clients.darwin.client import DarwinClient

PINNING_RULED_DB = "/private/var/protected/trustd/pinningrules.sqlite3"
SYSTEM_CONFIGURATION_PLIST = "/private/var/Managed Preferences/mobile/com.apple.SystemConfiguration.plist"


Route = namedtuple("Route", "destination gateway netmask flags interface")
Neighbor = namedtuple("Neighbor", "address mac interface")
InterfaceStats = namedtuple("InterfaceStats", "name index flags mtu ipackets ierrors opackets oerrors ibytes obytes")

CTL_NET = 4
PF_ROUTE = 17
AF_LINK = 18
NET_RT_DUMP = 1
NET_RT_FLAGS = 2
NET_RT_IFLIST2 = 6
RTM_IFINFO2 = 0x12
RTF_GATEWAY = 0x2
RTF_LLINFO = 0x400
RTA_DST = 0x1
RTA_GATEWAY = 0x2
RTA_NETMASK = 0x4
RT_MSGHDR_SIZE = 92  # sizeof(struct rt_msghdr)
IF_MSGHDR2_SIZE = 160  # sizeof(struct if_msghdr2)


def _route_address(data: bytes, family: int) -> str | None:
    """Render a routing-socket sockaddr. The kernel truncates them, so the family comes from the caller."""
    if family == AF_INET:
        return pysock.inet_ntop(pysock.AF_INET, data[4:8].ljust(4, b"\x00"))
    if family == AF_INET6:
        return pysock.inet_ntop(pysock.AF_INET6, data[8:24].ljust(16, b"\x00"))
    if family == AF_LINK and len(data) >= 8:
        # struct sockaddr_dl: the name (sdl_nlen bytes) is followed by the link-layer address (sdl_alen bytes)
        index, name_len, addr_len = struct.unpack("<H", data[2:4])[0], data[5], data[6]
        mac = data[8 + name_len : 8 + name_len + addr_len]
        return mac.hex(":") if mac else f"link#{index}"
    return None


class DarwinNetwork(Network["DarwinClient[DarwinSymbolT_co]"], Generic[DarwinSymbolT_co]):
    """Network utils"""

    def __init__(self, client: "DarwinClient[DarwinSymbolT_co]") -> None:
        super().__init__(client)

    async def _route_sysctl(self, family: int, operation: int, argument: int) -> bytes:
        """Read one of the routing tables: sysctl({CTL_NET, PF_ROUTE, 0, family, operation, argument})."""
        mib = struct.pack("<6i", CTL_NET, PF_ROUTE, 0, family, operation, argument)
        async with self._client.safe_malloc(8) as size:
            await size.setindex(0, 0)
            if await self._client.symbols.sysctl(mib, 6, 0, size, 0, 0):
                await self._client.raise_errno_exception("sysctl() failed")
            capacity = await size.getindex(0) + 0x1000  # slack for entries added between the two calls
            await size.setindex(0, capacity)
            async with self._client.safe_malloc(capacity) as buf:
                if await self._client.symbols.sysctl(mib, 6, buf, size, 0, 0):
                    await self._client.raise_errno_exception("sysctl() failed")
                return await buf.peek(await size.getindex(0))

    async def _route_messages(self, family: int, operation: int, argument: int) -> list[tuple[int, int, dict]]:
        """Read a routing table as (interface index, flags, {RTA_* bit: sockaddr bytes}) entries."""
        messages = []
        data = await self._route_sysctl(family, operation, argument)
        offset = 0
        while offset < len(data):
            length, _, _, index, flags, addrs = struct.unpack_from("<HBBH2xii", data, offset)
            addresses = {}
            position = offset + RT_MSGHDR_SIZE
            for bit in (1 << i for i in range(8)):
                if addrs & bit:
                    sa_len = data[position]
                    addresses[bit] = data[position : position + sa_len]
                    position += max(4, (sa_len + 3) & ~3)  # sockaddrs are padded to 4 bytes
            offset += length
            messages.append((index, flags, addresses))
        return messages

    async def routes(self, family: int = AF_INET) -> list[Route]:
        """Return the routing table for an address family. `netmask` is None for host routes.

        ```python
        for route in p.network.routes():
            print(route.destination, route.gateway, route.netmask, route.interface)  # 0.0.0.0 192.168.64.1 0.0.0.0 en0
        p.network.routes(AF_INET6)
        ```
        """
        names = {stats.index: stats.name for stats in await self.interface_stats()}
        routes = []
        for index, flags, addresses in await self._route_messages(family, NET_RT_DUMP, 0):
            destination = addresses.get(RTA_DST, b"")
            gateway = addresses.get(RTA_GATEWAY, b"")
            destination_family = destination[1] if len(destination) > 1 else family
            netmask = addresses.get(RTA_NETMASK)
            routes.append(
                Route(
                    destination=_route_address(destination, destination_family),
                    gateway=_route_address(gateway, gateway[1]) if len(gateway) > 1 else None,
                    netmask=None if netmask is None else _route_address(netmask, destination_family),
                    flags=flags,
                    interface=names.get(index),
                )
            )
        return routes

    async def default_gateway(self) -> str | None:
        """Return the IPv4 default gateway, or None if there is no default route.

        ```python
        p.network.default_gateway()  # '192.168.64.1'
        ```
        """
        for route in await self.routes():
            if route.flags & RTF_GATEWAY and route.destination == "0.0.0.0" and route.netmask == "0.0.0.0":
                return route.gateway
        return None

    async def arp_table(self) -> list[Neighbor]:
        """Return the IPv4 neighbours the target knows. `mac` is None for an unresolved entry.

        ```python
        for neighbor in p.network.arp_table():
            print(neighbor.address, neighbor.mac, neighbor.interface)
        ```
        """
        names = {stats.index: stats.name for stats in await self.interface_stats()}
        neighbors = []
        for _, _, addresses in await self._route_messages(AF_INET, NET_RT_FLAGS, RTF_LLINFO):
            link = addresses.get(RTA_GATEWAY, b"")
            if len(link) < 8 or link[1] != AF_LINK:
                continue
            # the entry's interface is the link address's, which differs from the route's for our own addresses
            (link_index,) = struct.unpack_from("<H", link, 2)
            mac = _route_address(link, AF_LINK)
            neighbors.append(
                Neighbor(
                    address=_route_address(addresses.get(RTA_DST, b""), AF_INET),
                    mac=None if mac is None or mac.startswith("link#") else mac,
                    interface=names.get(link_index),
                )
            )
        return neighbors

    async def interface_stats(self) -> list[InterfaceStats]:
        """Return the MTU, flags and packet/byte counters of every interface.

        ```python
        for stats in p.network.interface_stats():
            print(stats.name, stats.mtu, stats.ibytes, stats.obytes)  # lo0 16384 23205313 23205313
        ```
        """
        results = []
        data = await self._route_sysctl(0, NET_RT_IFLIST2, 0)
        offset = 0
        while offset < len(data):
            length, _, message_type, _, flags, index = struct.unpack_from("<HBBiiH", data, offset)
            if message_type == RTM_IFINFO2:
                # struct if_data64 starts 32 bytes in: 8 one-byte fields, ifi_mtu, ifi_metric, ifi_baudrate, counters
                mtu, _, _, ipackets, ierrors, opackets, oerrors, _, ibytes, obytes = struct.unpack_from(
                    "<IIQ7Q", data, offset + 40
                )
                link = data[offset + IF_MSGHDR2_SIZE : offset + length]  # struct sockaddr_dl
                name = link[8 : 8 + link[5]].decode()
                results.append(
                    InterfaceStats(name, index, flags, mtu, ipackets, ierrors, opackets, oerrors, ibytes, obytes)
                )
            offset += length
        return results

    async def proxy_settings(self) -> dict:
        """Get proxy settings

        ```python
        p.network.proxy_settings()  # {'FTPPassive': 1, 'ExceptionsList': ['*.local', '169.254/16'], ...}
        ```
        """
        return await (await self._client.symbols.CFNetworkCopySystemProxySettings()).py(dict)

    async def set_http_proxy(self, ip: str, port: int) -> None:
        """Set http proxy

        ```python
        p.network.set_http_proxy("192.168.1.10", 8080)
        ```
        """
        async with await self._client.preferences.sc.open(SYSTEM_CONFIGURATION_PLIST) as config:
            await config.set(
                "Proxies",
                {
                    "HTTPProxyType": 1,
                    "HTTPEnable": 1,
                    "HTTPPort": port,
                    "HTTPSProxy": ip,
                    "HTTPSPort": port,
                    "HTTPProxy": ip,
                    "HTTPSEnable": 1,
                    "BypassAllowed": 0,
                },
            )
        await (await self._client.processes.get_by_basename("configd")).kill(SIGKILL)

    async def remove_http_proxy(self) -> None:
        """Remove http proxy settings

        ```python
        p.network.remove_http_proxy()
        ```
        """
        async with await self._client.preferences.sc.open(SYSTEM_CONFIGURATION_PLIST) as config:
            await config.remove("Proxies")
        await (await self._client.processes.get_by_basename("configd")).kill(SIGKILL)

    async def remove_certificate_pinning(self) -> None:
        """Remove pinning rules from trustd

        ```python
        p.network.remove_certificate_pinning()
        ```
        """
        async with self._client.fs.remote_file(PINNING_RULED_DB) as local_db_file:
            # truncate pinning rules
            conn = sqlite3.connect(local_db_file)
            cursor = conn.cursor()
            cursor.execute("DELETE FROM rules")
            conn.commit()
            conn.close()

            # push new db
            await self._client.fs.push(local_db_file, PINNING_RULED_DB, force=True)

        # restart trustd for changes to take affect
        await self.kill_trustd()

    async def restore_certificate_pinning(self) -> None:
        """Restore pinning rules from trustd

        ```python
        p.network.restore_certificate_pinning()
        ```
        """
        if await self._client.fs.accessible(PINNING_RULED_DB):
            await self._client.fs.remove(PINNING_RULED_DB)

        # Upon startup trustd to reloads pinning rules from the last MobileAsset
        await self.kill_trustd()

    async def kill_trustd(self) -> None:
        """Kill trustd processes

        ```python
        p.network.kill_trustd()
        ```
        """
        for process in await self._client.processes.list():
            if await type(process).basename(process) == "trustd":
                await process.kill(SIGKILL)

    async def flush_dns(self) -> None:
        """Flush DNS cache

        ```python
        p.network.flush_dns()
        ```
        """
        await (await self._client.processes.get_by_basename("mDNSResponder")).kill(SIGKILL)
