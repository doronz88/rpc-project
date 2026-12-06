import contextlib

import pytest

from rpcclient.clients.darwin.client import DarwinClient
from rpcclient.exceptions import BadReturnValueError, RpcPermissionError


pytestmark = pytest.mark.darwin


async def test_query_certificates(client: DarwinClient) -> None:
    with contextlib.suppress(RpcPermissionError):
        assert len(await client.keychain.query_certificates()) > 1


async def test_query_keys(client: DarwinClient) -> None:
    with contextlib.suppress(RpcPermissionError):
        assert len(await client.keychain.query_keys()) > 1


@pytest.mark.parametrize("query", ["query_internet_passwords", "query_generic_passwords"])
async def test_query_passwords(client: DarwinClient, query: str) -> None:
    try:
        items = await getattr(client.keychain, query)()
    except RpcPermissionError:
        return
    except BadReturnValueError as e:
        # errSecItemNotFound: a keychain without such items
        assert "-25300" in str(e)
        return
    assert all(isinstance(item, dict) for item in items)
