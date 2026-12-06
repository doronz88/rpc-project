from datetime import datetime

import pytest

from rpcclient.clients.darwin.client import DarwinClient
from rpcclient.clients.darwin.subsystems.duet import KnowledgeStoreContext, KnowledgeStoreXPC


pytestmark = pytest.mark.darwin


async def test_get_streams(client: DarwinClient) -> None:
    assert "/app/usage" in await KnowledgeStoreContext.get_streams(client)


async def test_duet_knowledge_store(client: DarwinClient) -> None:
    async with await client.duet.knowledge_store() as ctx:
        assert await ctx.query_events("/app/usage") is not None
        events = await ctx.query_events_streams()
        for stream, stream_events in events.items():
            event = stream_events[0]
            assert await event.stream() == stream
            assert isinstance(await event.start(), datetime)
            assert isinstance(await event.end(), datetime)
            assert isinstance(await event.metadata(), (str, type(None)))
            assert (await event.description()).startswith(f"DKEvent - {stream}\n")


async def test_knowledge_store_xpc_does_not_release_the_store(client: DarwinClient) -> None:
    # draining the pool crashes the server if the autoreleased store was released on deallocation
    async with await client.create_autorelease_pool_ctx():
        store = await client.duet.DKKnowledgeStore_cls.objc_call("knowledgeStore")
        async with KnowledgeStoreXPC(client, {}, store):
            pass
    assert await client.get_pid() > 0
