"""Native streaming response lifecycle: lock, upstream cancellation, atomic history."""
import asyncio
import json
import logging
import time
import uuid
from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from native_backend import prepare_turn, save_completed, save_incomplete
from text_provider import prepare_request, generate_stream, StreamEnd

logger=logging.getLogger('dsh-bridge')


class OwnedStreamResponse(StreamingResponse):
    def __init__(self,content,release):
        self.release=release
        super().__init__(content,media_type='text/event-stream',headers={'Cache-Control':'no-cache','X-Accel-Buffering':'no'})
    async def __call__(self,scope,receive,send):
        try:
            await super().__call__(scope,receive,send)
        finally:
            # Also covers failure/disconnect before the generator ever starts.
            try: await self.body_iterator.aclose()
            finally: self.release()


def response(*,lock,path,persona,prompt,background,recalled,options,on_completed,trusted_context=''):
    """Caller already owns lock. Validation/prepare failures release it as well."""
    released=False
    def release():
        nonlocal released
        if not released:
            released=True;lock.release()
    try:
        prepare_request(**options)  # Fail with HTTP status before streaming headers.
        state,messages=prepare_turn(path=path,persona=persona,prompt=prompt,background=background,recalled=recalled,
                                   base_url=options['base_url'],model=options['model'],trusted_context=trusted_context)
        options={**options,'messages':messages}
    except BaseException:
        release();raise
    async def body():
        started=time.perf_counter();partial='';committed=False;status='cancelled';source=None;pending=None
        cid='chatcmpl-'+uuid.uuid4().hex[:16];created=int(time.time())
        def frame(delta,finish=None):
            return 'data: '+json.dumps({'id':cid,'object':'chat.completion.chunk','created':created,
                'model':options['model'],'choices':[{'index':0,'delta':delta,'finish_reason':finish}]},ensure_ascii=False)+'\n\n'
        try:
            yield frame({'role':'assistant','content':''})
            from reply_policy import uses_compact_local_context
            from local_responses import local_response
            calculated=local_response(prompt) if uses_compact_local_context(options['base_url'],options['model']) else None
            if calculated:
                async def calculated_stream():
                    yield calculated.answer
                    yield StreamEnd('stop')
                logger.info('native_answer source=%s outcome=%s reason=%s',calculated.source,
                            getattr(calculated,'outcome','computed'),getattr(calculated,'reason',None))
                source=calculated_stream()
            else:
                source=generate_stream(**options)
            while True:
                pending=asyncio.create_task(anext(source))
                while not pending.done():
                    done,_=await asyncio.wait({pending},timeout=.25)
                    if not done:
                        # Empty SDK-visible frames keep cancellation responsive even
                        # while the model is loading/prefilling and emits no tokens.
                        yield frame({})
                item=pending.result();pending=None
                if isinstance(item,StreamEnd):
                    if item.reason=='stop':
                        # No await between completion validation and commit.
                        save_completed(path,state,prompt,partial)
                        committed=True
                        try: on_completed(state['session_id'],partial)
                        except Exception: logger.warning('Durable reply saved; auxiliary memory update failed')
                    else:
                        status=item.reason
                        yield 'data: '+json.dumps({'error':{'message':'回复未完整生成，已保留部分输出。','type':'native_stream_error','code':item.reason}},ensure_ascii=False)+'\n\n'
                        return
                    yield frame({},finish=item.reason)
                    yield 'data: [DONE]\n\n'
                    return
                if not partial:
                    logger.info('speech_timing stage=native_first_text elapsed_ms=%.0f',(time.perf_counter()-started)*1000)
                partial+=item
                yield frame({'content':item})
        except asyncio.CancelledError:
            status='cancelled';raise
        except Exception as exc:
            status='upstream_error'
            message=exc.detail if isinstance(exc,HTTPException) else '流式回复暂不可用，本轮未确认完成。'
            logger.warning('Native stream failed (%s); no automatic retry',type(exc).__name__)
            yield 'data: '+json.dumps({'error':{'message':message,'type':'native_stream_error','code':'incomplete_reply'}},ensure_ascii=False)+'\n\n'
        finally:
            import anyio
            with anyio.CancelScope(shield=True):
                if pending is not None:
                    pending.cancel()
                    try: await pending
                    except (asyncio.CancelledError,StopAsyncIteration): pass
                    except Exception: pass
                if source is not None:
                    try: await source.aclose()
                    except Exception: logger.warning('Upstream stream close reported an error')
            if not committed:
                try: save_incomplete(path,state['session_id'],prompt,partial,status)
                except Exception: logger.warning('Incomplete reply audit could not be saved')
            logger.info('speech_timing stage=native_stream_end elapsed_ms=%.0f chars=%d committed=%s status=%s',
                        (time.perf_counter()-started)*1000,len(partial),committed,'generated' if committed else status)
            release()
    return OwnedStreamResponse(body(),release)
