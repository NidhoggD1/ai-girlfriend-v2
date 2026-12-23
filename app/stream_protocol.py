"""Observe completion without buffering/reordering the forwarded SSE bytes."""
import codecs
import json
from fastapi.responses import StreamingResponse


class CompletionObserver:
    def __init__(self):
        self.decoder=codecs.getincrementaldecoder('utf-8')()
        self.tail='';self.data=[];self.text=False;self.stop=False;self.error=False;self.done=False
    def feed(self,chunk):
        if self.done:return False
        try:
            self.tail+=self.decoder.decode(chunk)
            if len(self.tail)+sum(map(len,self.data))>1048576:raise ValueError('Oversized event')
            while '\n' in self.tail:
                line,self.tail=self.tail.split('\n',1);line=line.rstrip('\r')
                if line.startswith('data:'):self.data.append(line[5:].lstrip())
                elif not line and self.data:
                    event='\n'.join(self.data);self.data=[]
                    if event=='[DONE]':
                        self.done=True
                        return self.text and self.stop and not self.error
                    payload=json.loads(event)
                    if payload.get('error'):self.error=True
                    for choice in payload.get('choices',[]):
                        self.text=self.text or bool((choice.get('delta') or {}).get('content'))
                        if choice.get('finish_reason'):
                            self.stop=choice['finish_reason']=='stop'
            return False
        except (ValueError,TypeError,KeyError,UnicodeError):
            self.error=True;self.done=True;return False


class ClosingProxyResponse(StreamingResponse):
    def __init__(self,content,upstream,client,**kwargs):
        self.upstream=upstream;self.client=client
        super().__init__(content,**kwargs)
    async def __call__(self,scope,receive,send):
        try:await super().__call__(scope,receive,send)
        finally:
            import anyio
            with anyio.CancelScope(shield=True):
                try:await self.upstream.aclose()
                finally:await self.client.aclose()
