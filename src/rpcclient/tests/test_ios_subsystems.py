from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from rpcclient.clients.darwin.symbol import DarwinSymbol
from rpcclient.clients.ios.client import IosClient
from rpcclient.clients.ios.subsystems.accessibility import AXElement
from rpcclient.clients.ios.subsystems.backlight import Backlight
from rpcclient.clients.ios.subsystems.lockdown import Lockdown
from rpcclient.clients.ios.subsystems.managed_preferences import ManagedRestrictions
from rpcclient.clients.ios.subsystems.screen_capture import ScreenCapture
from rpcclient.clients.ios.subsystems.springboard import SpringBoard
from rpcclient.exceptions import BadReturnValueError, RpcClientException


def _fake_client() -> Any:
    """a client that never reaches a server: symbols are real DarwinSymbol objects bound to it"""
    client = MagicMock()
    client.symbol = lambda value: DarwinSymbol(value, client)
    client.cf = AsyncMock(return_value=0)
    return client


# offline


@pytest.mark.parametrize(("raw", "expected"), [(0, False), (1, True), (2, False)])
@pytest.mark.parametrize("method", ["effective_bool", "default_bool"])
async def test_restrictions_bool_tri_state(method: str, raw: int, expected: bool) -> None:
    restrictions = ManagedRestrictions(_fake_client())
    connection = SimpleNamespace(objc_call=AsyncMock(return_value=raw))
    restrictions._shared_connection = AsyncMock(return_value=connection)  # type: ignore[method-assign]
    assert await getattr(restrictions, method)("forceEncryptedBackup") is expected


@pytest.mark.parametrize(
    ("subsystem", "framework"),
    [(SpringBoard, "SpringBoardServices"), (ScreenCapture, "QuartzCore"), (Backlight, "CoreBrightness")],
)
def test_subsystem_registers_its_framework(subsystem: Any, framework: str) -> None:
    client = _fake_client()
    subsystem(client)
    client.load_framework_lazy.assert_called_once_with(framework)


async def test_screenshot_loads_uikit() -> None:
    client = _fake_client()
    client.load_framework = AsyncMock()
    client.symbols._UICreateScreenUIImage = AsyncMock(return_value=0)
    client.symbols.UIImagePNGRepresentation = AsyncMock(return_value=SimpleNamespace(py=AsyncMock(return_value=b"x")))
    assert await ScreenCapture(client).screenshot() == b"x"
    client.load_framework.assert_awaited_once_with("UIKit")


async def test_screen_capture_bounds_are_corners() -> None:
    client = _fake_client()
    display = SimpleNamespace(
        objc_call_raw=AsyncMock(return_value=SimpleNamespace(d0=10.0, d1=20.0, d2=100.0, d3=200.0))
    )
    client.symbols.objc_getClass = AsyncMock(return_value=SimpleNamespace(objc_call=AsyncMock(return_value=display)))
    bounds = await ScreenCapture(client).bounds()
    assert tuple(bounds) == (10.0, 20.0, 110.0, 220.0)


async def test_backlight_missing_class() -> None:
    client = _fake_client()
    client.symbols.objc_getClass = AsyncMock(return_value=client.symbol(0))
    with pytest.raises(RpcClientException, match="BrightnessSystemClient is unavailable"):
        await Backlight(client).get_brightness()


async def test_backlight_no_brightness_property() -> None:
    client = _fake_client()
    brightness_client = SimpleNamespace(objc_call=AsyncMock(return_value=client.symbol(0)))
    brightness_class = SimpleNamespace(objc_call=AsyncMock(return_value=brightness_client))
    client.symbols.objc_getClass = AsyncMock(return_value=brightness_class)
    with pytest.raises(BadReturnValueError, match="DisplayBrightness"):
        await Backlight(client).get_brightness()


@pytest.mark.parametrize("name", ["label", "identifier", "url", "value", "bundle_identifier", "process_name"])
async def test_axelement_nil_string_is_none(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    client = _fake_client()
    monkeypatch.setattr(DarwinSymbol, "objc_call", AsyncMock(return_value=client.symbol(0)))
    assert await getattr(AXElement(0x1000, client), name)() is None


async def test_axelement_pid_is_32_bit(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _fake_client()
    monkeypatch.setattr(DarwinSymbol, "objc_call", AsyncMock(return_value=client.symbol(100000)))
    assert await AXElement(0x1000, client).pid() == 100000


@pytest.mark.parametrize("pair_record", [{"HostID": "x", "HostPrivateKey": b"secret"}, {"HostID": "x"}])
async def test_add_pair_record_private_key_is_optional(pair_record: dict) -> None:
    import plistlib
    from datetime import datetime

    client = _fake_client()
    client.fs.write_file = AsyncMock()
    client.preferences.cf.set = AsyncMock()
    original = dict(pair_record)
    await Lockdown(client).add_pair_record(pair_record, datetime(2026, 1, 1), hostname="host.local")
    assert pair_record == original
    path, data = client.fs.write_file.await_args_list[0].args
    assert path.endswith(f"/{Lockdown.get_host_id('host.local')}.plist")
    assert plistlib.loads(data) == {"HostID": "x"}
    client.preferences.cf.set.assert_awaited_once()


# on the device (read-only)


@pytest.mark.ios
async def test_restrictions_bool_matches_parameters(client: IosClient) -> None:
    restricted = client.preferences.managed.restricted
    settings = (await restricted.effective_restrictions())["restrictedBool"]
    assert settings
    for setting in settings:
        # no parameters, or parameters without a value, is a setting with no value: that is False too
        expected = (await restricted.effective_parameters(setting) or {}).get("value", False)
        assert await restricted.effective_bool(setting) is expected, setting
        expected = (await restricted.default_parameters(setting) or {}).get("value", False)
        assert await restricted.default_bool(setting) is expected, setting
    assert await restricted.effective_bool("noSuchSetting") is False
    assert await restricted.default_bool("noSuchSetting") is False


@pytest.mark.ios
async def test_springboard_loads_its_framework(client: IosClient) -> None:
    assert await client.springboard.get_spring_board_server_port() != 0
    status = await client.springboard.get_screen_lock_status()
    assert isinstance(status.lock, bool)
    assert isinstance(status.passcode, bool)


@pytest.mark.ios
async def test_screen_capture_loads_its_frameworks(client: IosClient) -> None:
    bounds = await client.screen_capture.bounds()
    assert (bounds.x0, bounds.y0) == (0, 0)
    assert bounds.x1 > 0
    assert bounds.y1 > 0
    assert (await client.screen_capture.screenshot()).startswith(b"\x89PNG")


@pytest.mark.ios
async def test_backlight_loads_its_framework(client: IosClient) -> None:
    try:
        assert 0.0 <= await client.backlight.get_brightness() <= 1.0
    except BadReturnValueError as e:
        # no backlight hardware (e.g. a VM)
        assert "DisplayBrightness" in str(e)


@pytest.mark.ios
async def test_axelement_nil_attributes(client: IosClient) -> None:
    element = client.accessibility.axelement(
        await (await client.symbols.objc_getClass("AXElement")).objc_call("systemWideElement")
    )
    for name in ("label", "identifier", "url", "value", "bundle_identifier", "process_name"):
        result = await getattr(element, name)()
        assert result is None or isinstance(result, str), name
    assert isinstance(await element.pid(), int)
