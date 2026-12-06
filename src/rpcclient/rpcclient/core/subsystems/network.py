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
    SHUT_RDWR,
    SO_RCVBUF,
    SO_RCVTIMEO,
    SO_REUSEADDR,
    SO_SNDBUF,
    SO_SNDTIMEO,
    SOCK_DGRAM,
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
Addrinfo = namedtuple("Addrinfo", "family socktype protocol address")

EAI_NONAME = 8
SOCKADDR_MAX = 128  # sizeof(struct sockaddr_storage)
Address = tuple[str, int] | str | None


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


def parse_sockaddr(data: bytes) -> Address:
    """Turn a sockaddr into (host, port), a unix socket path, or None for other families."""
    family = data[1] if len(data) > 1 else None
    if family == AF_INET:
        return pysock.inet_ntop(pysock.AF_INET, data[4:8]), struct.unpack(">H", data[2:4])[0]
    if family == AF_INET6:
        return pysock.inet_ntop(pysock.AF_INET6, data[8:24]), struct.unpack(">H", data[2:4])[0]
    if family == AF_UNIX:
        return data[2:].split(b"\x00")[0].decode()
    return None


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
        r"""
        Send bytes from buf on the remote socket fd.

        ```python
        sock = p.network.tcp_connect("127.0.0.1", 8080)
        sock.send(b"GET / HTTP/1.0\r\n\r\n")  # 18
        ```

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
        r"""Send the entire buffer, retrying until all bytes are written.

        ```python
        sock = p.network.tcp_connect("127.0.0.1", 8080)
        sock.sendall(b"GET / HTTP/1.0\r\n\r\n")
        ```
        """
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
        r"""
        Receive up to size bytes from the remote socket fd.

        ```python
        sock = p.network.tcp_connect("127.0.0.1", 8080)
        sock.sendall(b"GET / HTTP/1.0\r\n\r\n")
        sock.recv(15)  # b'HTTP/1.0 200 OK'
        ```

        :param size: chunk size
        :param flags: flags for recv() syscall. MSG_NOSIGNAL will always be added
        :return: received bytes
        """
        async with self._client.safe_malloc(size) as chunk:
            return await self._recv(chunk, size, flags=flags)

    async def recvall(self, size: int, flags: int = 0) -> bytes:
        r"""recv at remote until all buffer is received

        ```python
        sock = p.network.tcp_connect("127.0.0.1", 8080)
        sock.sendall(b"GET / HTTP/1.0\r\n\r\n")
        sock.recvall(15)  # b'HTTP/1.0 200 OK'
        ```
        """
        buf = b""
        async with self._client.safe_malloc(size) as chunk:
            while len(buf) < size:
                buf += await self._recv(chunk, size - len(buf), flags=flags)
        return buf

    async def _sockaddr_call(self, name: str, *args) -> tuple[int, Address]:
        """Call a libc function whose last two arguments are a sockaddr out-buffer and its length."""
        async with self._client.safe_malloc(SOCKADDR_MAX) as addr, self._client.safe_malloc(4) as addr_len:
            await addr_len.poke(struct.pack("<I", SOCKADDR_MAX))
            result = (await self._client.symbols[name].call(self.fd, *args, addr, addr_len)).c_int64
            if result < 0:
                await self._client.raise_errno_exception(f"{name}() failed for fd: {self.fd}")
            return result, parse_sockaddr(await addr.peek(struct.unpack("<I", await addr_len.peek(4))[0]))

    async def getsockname(self) -> Address:
        """Return the local address: (host, port), or the path of a unix socket.

        ```python
        server = p.network.unix_listen("/tmp/demo/sock")
        server.getsockname()  # '/tmp/demo/sock'
        sock = p.network.tcp_connect("127.0.0.1", 8080)
        sock.getsockname()  # ('127.0.0.1', 58716), the port the system picked
        ```
        """
        return (await self._sockaddr_call("getsockname"))[1]

    async def getpeername(self) -> Address:
        """Return the address of the connected peer.

        ```python
        sock = p.network.tcp_connect("127.0.0.1", 8080)
        sock.getpeername()  # ('127.0.0.1', 8080)
        ```
        """
        return (await self._sockaddr_call("getpeername"))[1]

    async def accept(self) -> "tuple[Socket[ClientT_co], Address]":
        """Wait for a connection on a listening socket. Returns (socket, peer address).

        ```python
        server = p.network.tcp_listen("127.0.0.1", 9000)
        client = p.network.tcp_connect("127.0.0.1", 9000)
        conn, peer = server.accept()
        peer == client.getsockname()  # True
        ```
        """
        fd, address = await self._sockaddr_call("accept")
        return Socket(self._client, fd), address

    async def recvfrom(self, size: int = CHUNK_SIZE, flags: int = 0) -> tuple[bytes, Address]:
        """Receive a datagram. Returns (data, sender address).

        ```python
        receiver = p.network.udp_socket("127.0.0.1", 9001)
        sender = p.network.udp_socket()
        sender.sendto(b"ping", "127.0.0.1", 9001)
        receiver.recvfrom()  # (b'ping', ('127.0.0.1', 61787))
        ```
        """
        async with self._client.safe_malloc(size) as chunk:
            received, address = await self._sockaddr_call("recvfrom", chunk, size, flags)
            return await chunk.peek(received), address

    async def sendto(self, buf: bytes, address: str, port: int, flags: int = 0) -> int:
        """Send a datagram to address:port. Returns how many bytes were sent.

        ```python
        receiver = p.network.udp_socket("127.0.0.1", 9001)
        sender = p.network.udp_socket()
        sender.sendto(b"ping", "127.0.0.1", 9001)  # 4
        ```
        """
        dest = build_sockaddr(address, port)
        sent = (await self._client.symbols.sendto(self.fd, buf, len(buf), flags, dest, len(dest))).c_int64
        if sent < 0:
            await self._client.raise_errno_exception(f"sendto() failed for fd: {self.fd}")
        return sent

    async def shutdown(self, how: int = SHUT_RDWR) -> None:
        r"""Shut down one or both halves of the connection.

        ```python
        sock = p.network.tcp_connect("127.0.0.1", 8080)
        sock.sendall(b"GET / HTTP/1.0\r\n\r\n")
        sock.shutdown(SHUT_WR)  # nothing more to send; the reply can still be read
        sock.recv(15)  # b'HTTP/1.0 200 OK'
        ```
        """
        if (await self._client.symbols.shutdown(self.fd, how)).c_int32 != 0:
            await self._client.raise_errno_exception(f"shutdown() failed for fd: {self.fd}")

    async def getsockopt(self, level: int, option_name: int, size: int = 4) -> bytes:
        """Return the raw value of a socket option.

        ```python
        sock = p.network.udp_socket()
        sock.setbufsize(0x10000)
        int.from_bytes(sock.getsockopt(SOL_SOCKET, SO_RCVBUF), "little")  # 65536
        ```
        """
        async with self._client.safe_malloc(size) as value, self._client.safe_malloc(4) as value_len:
            await value_len.poke(struct.pack("<I", size))
            if (await self._client.symbols.getsockopt(self.fd, level, option_name, value, value_len)).c_int32 != 0:
                await self._client.raise_errno_exception(f"getsockopt() failed for fd: {self.fd}")
            return await value.peek(struct.unpack("<I", await value_len.peek(4))[0])

    async def setsockopt(self, level: int, option_name: int, option_value: bytes):
        """Set a socket option to the raw bytes `option_value`.

        ```python
        sock = p.network.udp_socket()
        sock.setsockopt(SOL_SOCKET, SO_RCVBUF, (0x10000).to_bytes(4, "little"))
        ```
        """
        if await self._client.symbols.setsockopt(self.fd, level, option_name, option_value, len(option_value)) != 0:
            await self._client.raise_errno_exception(f"setsockopt() failed: {await self._client.get_last_error()}")

    async def setbufsize(self, size: int) -> None:
        """Set both the send and the receive buffer size of the socket, in bytes.

        ```python
        sock = p.network.udp_socket()
        sock.setbufsize(0x10000)
        ```
        """
        await self.setsockopt(SOL_SOCKET, SO_SNDBUF, struct.pack("<I", size))
        await self.setsockopt(SOL_SOCKET, SO_RCVBUF, struct.pack("<I", size))

    async def settimeout(self, seconds: int) -> None:
        """Set the timeout of blocking sends and receives, in seconds.

        ```python
        sock = p.network.udp_socket("127.0.0.1", 9001)
        sock.settimeout(1)
        sock.recvfrom()  # raises RpcResourceTemporarilyUnavailableError after a second
        ```
        """
        self._timeout = seconds
        timeout = timeval(tv_sec=seconds, tv_usec=0).build()
        await self.setsockopt(SOL_SOCKET, SO_RCVTIMEO, timeout)
        await self.setsockopt(SOL_SOCKET, SO_SNDTIMEO, timeout)

    async def gettimeout(self) -> int | None:
        """Return the timeout set with `settimeout`, or None if it was never set.

        ```python
        sock = p.network.udp_socket()
        sock.settimeout(5)
        sock.gettimeout()  # 5
        ```
        """
        return self._timeout

    async def setblocking(self, blocking: bool) -> None:
        """Switch the socket between blocking and non-blocking mode.

        ```python
        sock = p.network.udp_socket()
        sock.setblocking(False)
        sock.getblocking()  # False
        ```
        """
        opts = (await self._client.symbols.fcntl(self.fd, F_GETFL, 0)).c_uint64
        if not blocking:
            opts |= O_NONBLOCK
        else:
            opts &= ~O_NONBLOCK
        if await self._client.symbols.fcntl(self.fd, F_SETFL, opts) != 0:
            await self._client.raise_errno_exception(f"fcntl() failed: {await self._client.get_last_error()}")
        self._blocking = blocking

    async def getblocking(self) -> bool:
        """Return True if the socket is in blocking mode.

        ```python
        sock = p.network.udp_socket()
        sock.getblocking()  # True
        ```
        """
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
        """Create a remote socket and return its file descriptor.

        ```python
        fd = p.network.socket(AF_INET, SOCK_DGRAM)
        p.symbols.close(fd)
        ```
        """
        result = (await self._client.symbols.socket(family, socktype, proto)).c_int32
        if result < 0:
            await self._client.raise_errno_exception(f"failed to create socket: {result}")
        return result

    async def tcp_connect(self, address: str, port: int) -> Socket:
        r"""make target connect to given address:port and get socket object

        ```python
        sock = p.network.tcp_connect("127.0.0.1", 8080)
        sock.sendall(b"GET / HTTP/1.0\r\n\r\n")
        sock.recv(15)  # b'HTTP/1.0 200 OK'
        sock.deallocate()
        ```
        """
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
        """make target connect to given unix path and get socket object

        ```python
        server = p.network.unix_listen("/tmp/demo/sock")
        client = p.network.unix_connect("/tmp/demo/sock")
        conn, _ = server.accept()
        client.sendall(b"ping")
        conn.recv()  # b'ping'
        ```
        """
        sockfd = await self.socket(family=AF_UNIX, socktype=SOCK_STREAM, proto=0)
        servaddr = sockaddr_un(sun_path=filename).build()
        await self._client.set_errno(0)
        error = (await self._client.symbols.connect(sockfd, servaddr, len(servaddr))).c_int64
        if error == -1:
            await self._client.symbols.close(sockfd)
            await self._client.raise_errno_exception(f"failed connecting to: {filename}")
        return Socket(self._client, sockfd)

    async def _bind(self, sock: Socket[ClientT_co], address: bytes, description: str) -> None:
        if (await self._client.symbols.bind(sock.fd, address, len(address))).c_int32 != 0:
            errno = await self._client.get_errno()
            await sock.deallocate()
            await self._client.set_errno(errno)
            await self._client.raise_errno_exception(f"failed binding to: {description}")

    async def _listen(self, sock: Socket[ClientT_co], backlog: int) -> Socket[ClientT_co]:
        if (await self._client.symbols.listen(sock.fd, backlog)).c_int32 != 0:
            errno = await self._client.get_errno()
            await sock.deallocate()
            await self._client.set_errno(errno)
            await self._client.raise_errno_exception(f"listen() failed for fd: {sock.fd}")
        return sock

    async def tcp_listen(self, address: str, port: int, backlog: int = 5) -> Socket[ClientT_co]:
        """Make the target listen on address:port (port 0 picks a free one). accept() takes the connections.

        ```python
        server = p.network.tcp_listen("127.0.0.1", 9000)
        client = p.network.tcp_connect("127.0.0.1", 9000)
        conn, peer = server.accept()
        client.sendall(b"ping")
        conn.recv()  # b'ping'
        ```
        """
        family = AF_INET6 if ":" in address else AF_INET
        sock = Socket(self._client, await self.socket(family=family, socktype=SOCK_STREAM, proto=0))
        await sock.setsockopt(SOL_SOCKET, SO_REUSEADDR, struct.pack("<I", 1))
        await self._bind(sock, build_sockaddr(address, port), f"{address}:{port}")
        return await self._listen(sock, backlog)

    async def unix_listen(self, filename: str, backlog: int = 5) -> Socket[ClientT_co]:
        """Make the target listen on a unix socket path.

        ```python
        server = p.network.unix_listen("/tmp/demo/sock")
        server.getsockname()  # '/tmp/demo/sock'
        ```
        """
        sock = Socket(self._client, await self.socket(family=AF_UNIX, socktype=SOCK_STREAM, proto=0))
        await self._bind(sock, sockaddr_un(sun_path=filename).build(), filename)
        return await self._listen(sock, backlog)

    async def udp_socket(self, address: str | None = None, port: int = 0) -> Socket[ClientT_co]:
        """Create a UDP socket on the target, bound to address:port if an address is given.

        ```python
        receiver = p.network.udp_socket("127.0.0.1", 9001)
        sender = p.network.udp_socket()
        sender.sendto(b"ping", "127.0.0.1", 9001)
        receiver.recvfrom()  # (b'ping', ('127.0.0.1', 61787))
        ```
        """
        family = AF_INET6 if address and ":" in address else AF_INET
        sock = Socket(self._client, await self.socket(family=family, socktype=SOCK_DGRAM, proto=0))
        if address is not None:
            await self._bind(sock, build_sockaddr(address, port), f"{address}:{port}")
        return sock

    async def getaddrinfo(self, host: str, port: int | None = None, family: int = 0, socktype: int = 0) -> list:
        """Resolve a host name with the target's resolver (IPv4 and IPv6). Returns [] if it doesn't resolve.

        ```python
        p.network.getaddrinfo("localhost", 80, family=AF_INET, socktype=SOCK_STREAM)
        # [Addrinfo(family=2, socktype=1, protocol=6, address=('127.0.0.1', 80))]
        p.network.getaddrinfo("no-such-host.invalid")  # []
        ```
        """
        results = []
        # struct addrinfo: ai_flags, ai_family, ai_socktype, ai_protocol, ai_addrlen, ai_canonname, ai_addr, ai_next
        layout = "<iiiiI4xQQQ"
        hints = struct.pack(layout, 0, family, socktype, 0, 0, 0, 0, 0)
        async with self._client.safe_calloc(8) as out:
            error = (await self._client.symbols.getaddrinfo(host, 0 if port is None else str(port), hints, out)).c_int32
            if error == EAI_NONAME:
                return results
            if error != 0:
                raise BadReturnValueError(f"getaddrinfo({host!r}) failed: {error}")
            head = await out.getindex(0)
            current = head
            while current:
                _, ai_family, ai_socktype, ai_protocol, addr_len, _, addr, ai_next = struct.unpack(
                    layout, await current.peek(struct.calcsize(layout))
                )
                address = parse_sockaddr(await self._client.symbol(addr).peek(addr_len))
                results.append(Addrinfo(ai_family, ai_socktype, ai_protocol, address))
                current = self._client.symbol(ai_next)
            await self._client.symbols.freeaddrinfo(head)
        return results

    async def gethostbyname(self, name: str) -> Hostentry | None:
        """Query DNS record. Returns None if not found.

        ```python
        p.network.gethostbyname("localhost")  # Hostentry(name='localhost', aliases=[], addresses=['127.0.0.1'])
        ```
        """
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
        """get current interfaces

        ```python
        for interface in p.network.interfaces():
            print(interface.name, interface.address, interface.netmask)  # lo0 127.0.0.1 255.0.0.0
        ```
        """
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
