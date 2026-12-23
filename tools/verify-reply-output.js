const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync('app/ui/static/reply-output.js', 'utf8');
const flush = async () => {for (let i = 0; i < 50; i++) await Promise.resolve();};
(async () => {
  let video = 0, audio = 0, shown = 0, autoEnd = true, failVideo = false;
  const calls = [], handlers = {}, instances = [];
  class Audio {
    constructor(url) {this.url = url; this.listeners = {}; instances.push(this);}
    addEventListener(name, fn) {this.listeners[name] = fn;}
    removeEventListener(name) {delete this.listeners[name];}
    pause() {this.paused = true;}
    async play() {audio++; if (autoEnd) queueMicrotask(() => this.listeners.ended?.());}
  }
  const context = vm.createContext({Audio, AbortController,
    addEventListener: (type, fn) => {handlers[type] = fn;},
    assistantShowExternalReply: () => {shown++;},
    assistantPlayReplyVideo: async () => {video++; if (failVideo) throw Error('not ready');},
    fetch: async (url, options) => {
      calls.push({url, body: JSON.parse(options.body)});
      return {ok: true, json: async () => ({audioUrl: '/media/audio/generated.wav',
        videoUrl: calls.length === 1 ? '/media/result/generated' : null})};
    }
  });
  vm.runInContext(source, context);
  const output = {source: 'dot', id: 'known-event', text: '本地过渡语 + Dot 原文',
    segments: ['first', 'second'], mediaUrl: '/api/dot/events/known/media'};
  await context.assistantReplyOutput.play(output);
  assert.equal(video, 1); assert.equal(audio, 1); assert.equal(shown, 1);
  assert.deepEqual(calls.map(c => c.body.segment), [0, 1]);
  assert.equal(context.assistantReplyOutput.busy, false);
  calls.length = 0; failVideo = true;
  await context.assistantReplyOutput.play({...output, segments: ['only']});
  assert.equal(audio, 2); // Video failure falls back to audio, never loses text.
  calls.length = 0; autoEnd = false;
  const controller = new AbortController();
  const pending = context.assistantReplyOutput.play(output, {signal: controller.signal});
  await flush(); assert.equal(context.assistantReplyOutput.busy, true);
  controller.abort(); await assert.rejects(pending, /停止/);
  assert.equal(instances.at(-1).paused, true); assert.equal(calls.length, 1);
  assert.equal(context.assistantReplyOutput.busy, false);
  calls.length = 0; autoEnd = true; failVideo = false;
  await context.assistantReplyOutput.play({source: 'local', text: 'native answer',
    segments: ['native answer'], mediaUrl: '/api/output/media'});
  assert.deepEqual(calls[0].body, {text: 'native answer', avatar: true});
  const count = calls.length;
  await assert.rejects(context.assistantReplyOutput.play({...output, mediaUrl: 'https://example.com/not-local'}), /清单/);
  assert.equal(calls.length, count);
  assert.ok(handlers['assistant:user-input']);
  console.log('Unified reply audio/avatar playback, segmentation, fallback and interruption: PASS');
})().catch(error => {console.error(error); process.exitCode = 1;});
