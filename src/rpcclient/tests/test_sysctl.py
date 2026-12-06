import pytest

from rpcclient.core.subsystems.sysctl import CTL, KERN
from tests._types import SyncClient


async def test_get_int_by_name(client: SyncClient) -> None:
    assert await client.sysctl.get_int_by_name("hw.ncpu") > 0  # 4 bytes
    assert await client.sysctl.get_int_by_name("hw.pagesize") in (0x1000, 0x4000)  # 8 bytes


@pytest.mark.ios
async def test_set(client: SyncClient) -> None:
    name = "kern.maxfilesperproc"
    original = await client.sysctl.get_int_by_name(name)
    try:
        await client.sysctl.set(CTL.KERN, KERN.MAXFILESPERPROC, (original + 1).to_bytes(4, "little"))
        assert await client.sysctl.get_int_by_name(name) == original + 1
        await client.sysctl.set_int_by_name(name, original + 2)
        assert await client.sysctl.get_int_by_name(name) == original + 2
    finally:
        await client.sysctl.set_by_name(name, original.to_bytes(4, "little"))
    assert await client.sysctl.get_int_by_name(name) == original
