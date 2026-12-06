import socket

import pytest

from rpcclient.clients.darwin.client import DarwinClient
from rpcclient.clients.darwin.subsystems.network import AF_LINK, _route_address
from rpcclient.core.structs.consts import AF_INET, AF_INET6, AF_UNIX, SO_REUSEADDR, SOCK_STREAM, SOL_SOCKET
from rpcclient.core.subsystems.fs import RemotePath
from rpcclient.core.subsystems.network import Socket, build_sockaddr, parse_sockaddr
from rpcclient.exceptions import BadReturnValueError
from tests._types import SyncClient


async def test_valid_gethostbyname(client: SyncClient) -> None:
    assert await client.network.gethostbyname("google.com") is not None


async def test_invalid_gethostbyname(client: SyncClient) -> None:
    assert await client.network.gethostbyname("google.com1") is None


async def test_interfaces(client: SyncClient) -> None:
    interfaces = await client.network.interfaces()
    assert any(interface.address == "127.0.0.1" for interface in interfaces)


async def test_tcp_connect_ipv6(client: SyncClient) -> None:
    with socket.socket(socket.AF_INET6) as listener:
        listener.bind(("::1", 0))
        listener.listen(1)
        async with await client.network.tcp_connect("::1", listener.getsockname()[1]) as sock:
            accepted = listener.accept()[0]
            await sock.sendall(b"ping")
            assert accepted.recv(4) == b"ping"
            accepted.close()


async def test_getaddrinfo(client: SyncClient) -> None:
    results = await client.network.getaddrinfo("localhost", 80, socktype=SOCK_STREAM)
    assert (AF_INET, ("127.0.0.1", 80)) in [(r.family, r.address) for r in results]
    assert (AF_INET6, ("::1", 80)) in [(r.family, r.address) for r in results]
    assert await client.network.getaddrinfo("google.com1") == []


async def _port(sock: Socket) -> int:
    address = await sock.getsockname()
    assert isinstance(address, tuple)
    return address[1]


@pytest.mark.parametrize("address", ["127.0.0.1", "::1"])
async def test_tcp_listen_accept(client: SyncClient, address: str) -> None:
    async with await client.network.tcp_listen(address, 0) as server:
        assert int.from_bytes(await server.getsockopt(SOL_SOCKET, SO_REUSEADDR), "little")
        port = await _port(server)
        assert await server.getsockname() == (address, port)
        async with await client.network.tcp_connect(address, port) as peer:
            connection, peer_address = await server.accept()
            async with connection:
                assert peer_address == await peer.getsockname()
                assert await peer.getpeername() == (address, port)
                await peer.sendall(b"ping")
                assert await connection.recvall(4) == b"ping"
                await peer.shutdown()
                assert await connection.send(b"pong") == 4


@pytest.mark.darwin
async def test_tcp_listen_on_a_used_port_fails(client: DarwinClient) -> None:
    async with await client.network.tcp_listen("127.0.0.1", 0) as server:
        fds = len(await (await client.processes.get_self()).fds())
        with pytest.raises(BadReturnValueError):
            await client.network.tcp_listen("127.0.0.1", await _port(server))
        # the socket of the failed attempt was closed
        assert len(await (await client.processes.get_self()).fds()) == fds


async def test_unix_listen_accept(client: SyncClient, tmp_path: RemotePath[SyncClient]) -> None:
    path = str(tmp_path / "sock")
    async with await client.network.unix_listen(path) as server:
        assert await server.getsockname() == path
        async with await client.network.unix_connect(path) as peer:
            connection, _ = await server.accept()
            async with connection:
                await peer.sendall(b"ping")
                assert await connection.recvall(4) == b"ping"


@pytest.mark.parametrize("address", ["127.0.0.1", "::1"])
async def test_udp(client: SyncClient, address: str) -> None:
    async with await client.network.udp_socket(address) as receiver, await client.network.udp_socket(address) as sender:
        assert await sender.sendto(b"ping", address, await _port(receiver)) == 4
        assert await receiver.recvfrom() == (b"ping", (address, await _port(sender)))


async def test_udp_socket_unbound(client: SyncClient) -> None:
    async with await client.network.udp_socket("127.0.0.1") as receiver, await client.network.udp_socket() as sender:
        await sender.sendto(b"ping", "127.0.0.1", await _port(receiver))
        data, source = await receiver.recvfrom()
        assert data == b"ping"
        assert isinstance(source, tuple)
        assert source[0] == "127.0.0.1"


def test_sockaddr_helpers() -> None:
    assert parse_sockaddr(bytes([16, AF_INET, 0x1F, 0x90, 10, 0, 0, 1]) + bytes(8)) == ("10.0.0.1", 8080)
    assert parse_sockaddr(build_sockaddr("fe80::1", 443)) == ("fe80::1", 443)
    assert build_sockaddr("fe80::1", 443)[:2] == bytes([28, AF_INET6])
    assert parse_sockaddr(bytes([0, AF_UNIX]) + b"/tmp/s\x00junk") == "/tmp/s"
    assert parse_sockaddr(bytes([20, 18]) + bytes(18)) is None
    assert parse_sockaddr(b"") is None


@pytest.mark.darwin
async def test_routes(client: DarwinClient) -> None:
    routes = await client.network.routes()
    assert any(route.destination == "127.0.0.1" and route.interface == "lo0" for route in routes)
    assert any(route.interface for route in await client.network.routes(AF_INET6))
    gateway = await client.network.default_gateway()
    assert gateway is None or gateway in [route.gateway for route in routes]


@pytest.mark.darwin
async def test_arp_table(client: DarwinClient) -> None:
    for neighbor in await client.network.arp_table():
        assert neighbor.address.count(".") == 3
        assert neighbor.mac is None or neighbor.mac.count(":") == 5


@pytest.mark.darwin
async def test_interface_stats(client: DarwinClient) -> None:
    loopback = next(stats for stats in await client.network.interface_stats() if stats.name == "lo0")
    assert loopback.mtu > 0
    assert loopback.ipackets > 0


def test_route_address() -> None:
    assert _route_address(bytes([16, AF_INET, 0, 0, 10, 0, 0, 1]) + bytes(8), AF_INET) == "10.0.0.1"
    # the kernel truncates netmasks, down to nothing for the default route
    assert _route_address(bytes([7, 0, 0, 0, 255, 255, 255]), AF_INET) == "255.255.255.0"
    assert _route_address(b"", AF_INET) == "0.0.0.0"
    assert _route_address(bytes([28, AF_INET6, 0, 0, 0, 0, 0, 0]) + bytes(15) + b"\x01" + bytes(4), AF_INET6) == "::1"
    link = bytes([20, AF_LINK, 11, 0, 6, 3, 6, 0]) + b"en0" + bytes.fromhex("aabbccddeeff") + bytes(3)
    assert _route_address(link, AF_LINK) == "aa:bb:cc:dd:ee:ff"
    assert _route_address(bytes([20, AF_LINK, 11, 0, 6, 0, 0, 0]) + bytes(12), AF_LINK) == "link#11"
    assert _route_address(bytes(16), 99) is None
