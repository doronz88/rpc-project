from uuid import UUID

import pytest

from rpcclient.clients.darwin.client import DarwinClient
from rpcclient.core.structs.consts import O_RDONLY


pytestmark = pytest.mark.darwin


async def test_from_xpc_object(client: DarwinClient) -> None:
    criteria = await client.symbols.xpc_dictionary_create(0, 0, 0)
    await client.symbols.xpc_dictionary_set_int64(criteria, "Delay", 5)
    await client.symbols.xpc_dictionary_set_int64(criteria, "GracePeriod", 1)
    await client.symbols.xpc_dictionary_set_string(criteria, "Priority", "Utility")
    assert await client.xpc.decode_xpc_object_using_cf_serialization(criteria) == {
        "Delay": 5,
        "Priority": "Utility",
        "GracePeriod": 1,
    }


async def test_xpc_dictionary_nested_objects(client: DarwinClient) -> None:
    d = await client.xpc.create_xpc_dictionary()
    sub = await client.xpc.create_xpc_dictionary()
    await sub.set_string("k", "v")
    await d.set_dictionary("sub", sub)
    assert await (await d.get_dictionary("sub")).get_string("k") == "v"

    array = await client.xpc.create_xpc_array()
    await array.set_data(b"hello")
    await d.set_object("items", array)
    items = await d.get_object("items")
    assert await items.type() == await client.symbols._xpc_type_array.resolve()
    assert await client.xpc.decode_xpc_object_using_cf_serialization(items) == [b"hello"]


async def test_xpc_dictionary_uuid(client: DarwinClient) -> None:
    uuid = UUID("12345678-1234-5678-1234-567812345678")
    d = await client.xpc.create_xpc_dictionary()
    await d.set_uuid("id", uuid)
    assert await d.get_uuid("id") == uuid


async def test_xpc_dictionary_fd(client: DarwinClient) -> None:
    d = await client.xpc.create_xpc_dictionary()
    assert await d.get_fd("missing") == -1
    fd = (await client.symbols.open("/etc/hosts", O_RDONLY)).c_int32
    assert fd >= 0
    try:
        await d.set_fd("file", fd)
        dup = await d.get_fd("file")
        assert dup >= 0
        assert dup != fd
        await client.symbols.close(dup)
    finally:
        await client.symbols.close(fd)
