import socket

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
