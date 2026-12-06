import pytest

from rpcclient.clients.darwin.client import DarwinClient
from rpcclient.clients.darwin.consts import OsLogLevel


pytestmark = pytest.mark.darwin


async def test_preferences_manager(client: DarwinClient) -> None:
    manager = await client.syslog.preferences_manager()
    assert isinstance(await manager.get_enabled_level(), OsLogLevel)
    assert isinstance(await manager.get_persisted_level(), OsLogLevel)
    # `OSLogPreferencesManager` has no name and no default levels
    for unsupported in ("name", "default_enabled_level", "default_persisted_level"):
        assert not hasattr(manager, unsupported)


async def test_preferences_subsystem(client: DarwinClient) -> None:
    subsystem = await (await client.syslog.preferences_manager()).get_subsystem("com.apple.CFNetwork")
    assert await subsystem.name() == "com.apple.CFNetwork"
    assert isinstance(await subsystem.default_enabled_level(), OsLogLevel)
    assert isinstance(await subsystem.default_persisted_level(), OsLogLevel)
    for category in await subsystem.categories():
        assert await category.name() in await subsystem.category_strings()
        assert isinstance(await category.default_enabled_level(), OsLogLevel)
