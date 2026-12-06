import socket as pysock
import struct
from collections import namedtuple
from typing import TYPE_CHECKING

from rpcclient.clients.darwin.structs import timeval
from rpcclient.core._types import ClientBound, ClientT_co
from rpcclient.core.allocated import Allocated
from rpcclient.core.structs.consts import (
    AF_INET,
    AF_INET6,
    AF_UNIX,
    EPIPE,
    F_GETFL,
    F_SETFL,
    MSG_NOSIGNAL,
    O_NONBLOCK,
    SO_RCVBUF,
    SO_RCVTIMEO,
    SO_SNDBUF,
    SO_SNDTIMEO,
    SOCK_STREAM,
    SOL_SOCKET,
)
from rpcclient.core.structs.generic import hostent, ifaddrs, sockaddr, sockaddr_in, sockaddr_in6, sockaddr_un
from rpcclient.core.symbol import Symbol
from rpcclient.exceptions import BadReturnValueError


if TYPE_CHECKING:
    pass


Interface = namedtuple("Interface", "name address netmask broadcast")
Hostentry = namedtuple("Hostentry", "name aliases addresses")


def build_sockaddr(address: str, port: int) -> bytes:
    """Build a sockaddr for an IPv4 or IPv6 literal."""
    if ":" in address:
        # sin6_len and sin6_family share the 16-bit field; the kernel insists on both for IPv6
        return sockaddr_in6(
            sin6_family=AF_INET6 << 8 | sockaddr_in6.SIZE,
            sin6_addr=pysock.inet_pton(pysock.AF_INET6, address),
            sin6_port=port,
        ).build()
    return sockaddr_in(sin_addr=pysock.inet_pton(pysock.AF_INET, address), sin_port=port).build()


class Socket(Allocated[ClientT_co]):
    CHUNK_SIZE = 1024

    def __init__(self, client: ClientT_co, fd: int) -> None:
        """
        :param rpcclient.client.client.Client client:
        :param fd:
        """
        super().__init__()
        self._client = client
        self.fd: int = fd
        self._blocking: bool | None = None
        self._timeout = None

    async def _deallocate(self) -> None:
        """Close the remote socket file descriptor."""
        fd = (await self._client.symbols.close(self.fd)).c_int32
        if fd < 0:
            raise BadReturnValueError(f"failed to close fd: {fd}")

    async def send(self, buf: bytes | Symbol, size: int | None = None, flags: int = 0) -> int:
        """
        Send bytes from buf on the remote socket fd.

        :param buf: buffer to send
        :param size: If None, use len(buf)
        :param flags: flags for send() syscall. MSG_NOSIGNAL will always be added
        :return: how many bytes were sent
        """
        if size is None:
            if isinstance(buf, Symbol):
                raise ValueError("cannot calculate size argument for Symbol objects")
            size = len(buf)
        n = (await self._client.symbols.send(self.fd, buf, size, MSG_NOSIGNAL | flags)).c_int64
        if n < 0:
            if await self._client.get_errno() == EPIPE:
                await self.deallocate()
            await self._client.raise_errno_exception(f"failed to send on fd: {self.fd}")
        return n

    async def sendall(self, buf: bytes, flags: int = 0) -> None:
        """Send the entire buffer, retrying until all bytes are written."""
        size = len(buf)
        offset = 0
        async with self._client.safe_malloc(size) as block:
            await block.poke(buf)
            while offset < size:
                sent = await self.send(block + offset, size - offset, flags=flags)
                offset += sent

    async def _recv(self, chunk: Symbol, size: int, flags: int = 0) -> bytes:
        err = (await self._client.symbols.recv(self.fd, chunk, size, MSG_NOSIGNAL | flags)).c_int64
        if err < 0:
            await self._client.raise_errno_exception(f"recv() failed for fd: {self.fd}")
        elif err == 0:
            await self._client.raise_errno_exception(f"recv() failed for fd: {self.fd} (peer closed)")
        return await chunk.peek(err)

    async def recv(self, size: int = CHUNK_SIZE, flags: int = 0) -> bytes:
        """
        Receive up to size bytes from the remote socket fd.

        :param size: chunk size
        :param flags: flags for recv() syscall. MSG_NOSIGNAL will always be added
        :return: received bytes
        """
        async with self._client.safe_malloc(size) as chunk:
            return await self._recv(chunk, size, flags=flags)

    async def recvall(self, size: int, flags: int = 0) -> bytes:
        """recv at remote until all buffer is received"""
        buf = b""
        async with self._client.safe_malloc(size) as chunk:
            while len(buf) < size:
                buf += await self._recv(chunk, size - len(buf), flags=flags)
        return buf

    async def setsockopt(self, level: int, option_name: int, option_value: bytes):
        if await self._client.symbols.setsockopt(self.fd, level, option_name, option_value, len(option_value)) != 0:
            await self._client.raise_errno_exception(f"setsockopt() failed: {await self._client.get_last_error()}")

    async def setbufsize(self, size: int) -> None:
        await self.setsockopt(SOL_SOCKET, SO_SNDBUF, struct.pack("<I", size))
        await self.setsockopt(SOL_SOCKET, SO_RCVBUF, struct.pack("<I", size))

    async def settimeout(self, seconds: int) -> None:
        self._timeout = seconds
        timeout = timeval(tv_sec=seconds, tv_usec=0).build()
        await self.setsockopt(SOL_SOCKET, SO_RCVTIMEO, timeout)
        await self.setsockopt(SOL_SOCKET, SO_SNDTIMEO, timeout)

    async def gettimeout(self) -> int | None:
        return self._timeout

    async def setblocking(self, blocking: bool) -> None:
        opts = (await self._client.symbols.fcntl(self.fd, F_GETFL, 0)).c_uint64
        if not blocking:
            opts |= O_NONBLOCK
        else:
            opts &= ~O_NONBLOCK
        if await self._client.symbols.fcntl(self.fd, F_SETFL, opts) != 0:
            await self._client.raise_errno_exception(f"fcntl() failed: {await self._client.get_last_error()}")
        self._blocking = blocking

    async def getblocking(self) -> bool:
        if self._blocking is None:
            self._blocking = await self._getblocking()

        return self._blocking

    async def _getblocking(self) -> bool:
        return not bool(await self._client.symbols.fcntl(self.fd, F_GETFL, 0) & O_NONBLOCK)

    def __repr__(self) -> str:
        blocking = self._blocking if self._blocking is not None else "<unknown>"
        return f"<{self.__class__.__name__} FD:{self.fd} BLOCKING:{blocking}>"


class Network(ClientBound[ClientT_co]):
    def __init__(self, client: ClientT_co) -> None:
        """
        :param rpcclient.client.client.Client client:
        """
        self._client = client

    async def socket(self, family=AF_INET, socktype=SOCK_STREAM, proto=0) -> int:
        """Create a remote socket and return its file descriptor."""
        result = (await self._client.symbols.socket(family, socktype, proto)).c_int32
        if result < 0:
            await self._client.raise_errno_exception(f"failed to create socket: {result}")
        return result

    async def tcp_connect(self, address: str, port: int) -> Socket:
        """make target connect to given address:port and get socket object"""
        family = AF_INET6 if ":" in address else AF_INET
        sockfd = await self.socket(family=family, socktype=SOCK_STREAM, proto=0)
        servaddr = build_sockaddr(address, port)
        await self._client.set_errno(0)
        error = (await self._client.symbols.connect(sockfd, servaddr, len(servaddr))).c_int64
        if error == -1:
            await self._client.symbols.close(sockfd)
            await self._client.raise_errno_exception(f"failed connecting to: {address}:{port}")
        return Socket(self._client, sockfd)

    async def unix_connect(self, filename: str) -> Socket:
        """make target connect to given unix path and get socket object"""
        sockfd = await self.socket(family=AF_UNIX, socktype=SOCK_STREAM, proto=0)
        servaddr = sockaddr_un(sun_path=filename).build()
        await self._client.set_errno(0)
        error = (await self._client.symbols.connect(sockfd, servaddr, len(servaddr))).c_int64
        if error == -1:
            await self._client.symbols.close(sockfd)
            await self._client.raise_errno_exception(f"failed connecting to: {filename}")
        return Socket(self._client, sockfd)

    async def gethostbyname(self, name: str) -> Hostentry | None:
        """Query DNS record. Returns None if not found."""
        aliases = []
        addresses = []
        result = await self._client.symbols.gethostbyname(name)
        if result == 0:
            return None
        result = await result.parse(hostent)
        p_aliases = self._client.symbol(result.h_aliases)

        i = 0
        while alias := await p_aliases.getindex(i):
            aliases.append(await alias.peek_str())
            i += 1

        addr_list = self._client.symbol(result.h_addr_list)

        i = 0
        while addr := await addr_list.getindex(i):
            addresses.append(pysock.inet_ntoa(await addr.peek(4)))
            i += 1

        name = await self._client.symbol(result.h_name).peek_str()
        return Hostentry(name=name, aliases=aliases, addresses=addresses)

    async def interfaces(self) -> list[Interface]:
        """get current interfaces"""
        results = []
        async with self._client.safe_calloc(8) as addresses:
            if (await self._client.symbols.getifaddrs(addresses)).c_int64 < 0:
                await self._client.raise_errno_exception("getifaddrs failed")

            symbol = self._client.symbol
            current = await addresses.getindex(0)
            while current:
                entry = await current.parse(ifaddrs)
                family = (await symbol(entry.ifa_addr).parse(sockaddr)).sa_family if entry.ifa_addr else None

                if family == AF_INET:
                    address = pysock.inet_ntoa((await symbol(entry.ifa_addr).parse(sockaddr_in)).sin_addr)
                    netmask = pysock.inet_ntoa((await symbol(entry.ifa_netmask).parse(sockaddr_in)).sin_addr)
                    broadcast = None
                    if entry.ifa_dstaddr:
                        broadcast = pysock.inet_ntoa((await symbol(entry.ifa_dstaddr).parse(sockaddr_in)).sin_addr)
                    name = await symbol(entry.ifa_name).peek_str()
                    results.append(Interface(name=name, address=address, netmask=netmask, broadcast=broadcast))

                current = symbol(entry.ifa_next)

            await self._client.symbols.freeifaddrs(await addresses.getindex(0))
        return results
