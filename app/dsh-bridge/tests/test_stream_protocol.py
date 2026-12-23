from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from stream_protocol import CompletionObserver, ClosingProxyResponse

class ProtocolTests(unittest.IsolatedAsyncioTestCase):
    def test_multibyte_and_split_frames_count_only_once(self):
        data=('data: {"choices":[{"delta":{"content":"你好。"},"finish_reason":null}]}\r\n\r\n'
              'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}\n\n'
              'data: [DONE]\n\n').encode()
        observer=CompletionObserver()
        self.assertEqual(sum(observer.feed(bytes([x])) for x in data),1)
        self.assertFalse(observer.feed(data))

    def test_partial_error_or_length_never_counted(self):
        prefix=b'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
        for suffix in [b'',b'data: {"error":{"message":"failed"}}\n\ndata: [DONE]\n\n',
                       b'data: {"choices":[{"delta":{},"finish_reason":"length"}]}\n\ndata: [DONE]\n\n']:
            self.assertFalse(CompletionObserver().feed(prefix+suffix))

    async def test_proxy_closes_upstream_if_client_dies_before_body(self):
        upstream=AsyncMock();client=AsyncMock()
        async def body():yield b'data'
        async def send(message):raise OSError('gone')
        async def receive():raise AssertionError('Unexpected receive')
        with self.assertRaises(Exception):
            await ClosingProxyResponse(body(),upstream,client)({'type':'http','asgi':{'spec_version':'2.4'}},receive,send)
        upstream.aclose.assert_awaited_once();client.aclose.assert_awaited_once()
