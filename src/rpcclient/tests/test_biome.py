from datetime import datetime

import pytest

from rpcclient.clients.darwin.client import DarwinClient


pytestmark = pytest.mark.darwin


async def test_read_stream(client: DarwinClient) -> None:
    async with client.biome.create_library() as library:
        assert await library.read_stream("No.Such.Stream") == []
        for stream in sorted(await library.streams())[:5]:
            for event in await library.read_stream(stream):
                assert isinstance(event.data, dict)
                assert event.stream == stream
                if "eventTimestamp" in event.data:
                    assert isinstance(event.timestamp, datetime)
