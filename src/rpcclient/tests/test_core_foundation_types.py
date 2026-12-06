import datetime

import pytest

from rpcclient.clients.darwin.client import DarwinClient
from rpcclient.clients.darwin.common import CfSerializable


pytestmark = pytest.mark.darwin


@pytest.mark.parametrize(
    "data",
    [
        None,
        True,
        False,
        datetime.datetime(1967, 5, 4, 3, 2, 1),
        "string",
        b"bytes",
        123,
        0.1,
        [0, 1, "abc"],
        {"key": "value"},
        [{"key": "value"}, [1, 2]],
    ],
)
async def test_serialization(client: DarwinClient, data: CfSerializable) -> None:
    assert await (await client.cf(data)).py() == data


async def test_py_inside_autorelease_pool(client: DarwinClient) -> None:
    # py() must not release the autoreleased objects it reads: draining the pool then crashed the server
    async with await client.create_autorelease_pool_ctx() as ctx:
        obj = await client.cf({"key": ["value"]})
        assert await obj.py() == {"key": ["value"]}
        # nothing but `obj` was left in the pool
        assert await ctx.get_autorelease_pool() == [obj]
    assert await client.symbols.getpid() == await client.get_pid()
