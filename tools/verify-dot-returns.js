const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const root = path.join(__dirname, '..');
const flush = async () => {for (let n = 0; n < 70; n++) await Promise.resolve();};
async function scannerTest() {
  const task = {id: '123-abcdef01', reply_token: 'a'.repeat(32)};
  const tagged = `[[AA_REPLY ${task.id} ${task.reply_token} completed]]\nmatched answer\n[[AA_END ${task.id} ${task.reply_token}]]`;
  let tick, now = 0, selector;
  const returned = [];
  const row = (id, text) => ({getAttribute: () => id, querySelectorAll: () => [{innerText: text}]});
  const context = vm.createContext({
    Date: {now: () => now}, URL, location: {href: 'https://chatgpt.com/dots/home'},
    document: {hasFocus: () => false, querySelectorAll: value => {
      if (!value.startsWith('article')) return [];
      selector = value;
      return [row('notice', 'unrelated private notification'), row('match', 'other notice\n' + tagged + '\nmore notice')];
    }},
    setInterval: fn => {tick = fn;},
    chrome: {runtime: {onMessage: {addListener() {}}, sendMessage: async ({action, data}) => {
      if (action === 'watch') return {tasks: [task]};
      if (action === 'heartbeat') return {ok: true};
      if (action === 'result') {returned.push(data); return {ok: true};}
      throw Error('Should not claim without a composer');
    }}}
  });
  vm.runInContext(fs.readFileSync(path.join(root, 'tools/dot-browser-extension/protocol.js'), 'utf8'), context);
  vm.runInContext(fs.readFileSync(path.join(root, 'tools/dot-browser-extension/content.js'), 'utf8'), context);
  await tick(); await flush();
  assert.equal(returned.length, 0); // Stability/closing marker gate.
  now = 2000; await tick(); await flush();
  await tick(); await flush();
  assert.match(selector, /:not\(\.self\)/);
  assert.equal(returned.length, 1);
  assert.equal(returned[0].text, 'matched answer');
  assert.equal(JSON.stringify(returned).includes('private notification'), false);
}
async function uiTest(standalone = false) {
  const handlers = {};
  const element = () => ({children: [], dataset: {}, disabled: false,
    setAttribute() {},
    addEventListener(name, fn) {this[name] = fn;},
    append(...nodes) {this.children.push(...nodes);},
    prepend(node) {this.children.unshift(node);},
    remove() {}});
  const list = element(), hint = element(), toggle = element(), stop = element();
  const nodes = {'#dotReplyList': list, '#dotReplyHint': hint, '#dotAutoSpeak': toggle, '#dotStopSpeech': stop};
  let timer, plays = 0, tts = 0;
  let completeFollowup;
  const followupResponse = new Promise(resolve => {completeFollowup = resolve;});
  const old = {id: 'a'.repeat(32), taskId: '1-abcdef01', status: 'completed', text: 'old answer', cursor: '1'};
  const progress = {id: 'b'.repeat(32), taskId: '2-abcdef01', status: 'progress', text: 'progress', cursor: '2'};
  const fresh = {id: 'c'.repeat(32), taskId: '2-abcdef01', status: 'needs_input', text: '<script>not HTML</script>', cursor: '3'};
  let feed = [old];
  const claims = new Set();
  class Audio {
    constructor() {this.listeners = {};}
    addEventListener(name, fn) {this.listeners[name] = fn;}
    dispatchEvent(event) {this.listeners[event.type]?.();}
    pause() {}
    async play() {plays++; queueMicrotask(() => this.listeners.ended?.());}
  }
  const state = {busy: false, recording: false};
  const context = vm.createContext({
    document: {querySelector: name => nodes[name], createElement: element},
    localStorage: {getItem: () => null, setItem() {}},
    state, segmentPlaying: false, audioPlayer: {sources: new Set()}, elements: {resultVideo: {paused: true}},
    Event, AbortController, Audio, URL: {createObjectURL: () => 'blob:unit-test', revokeObjectURL() {}},
    addEventListener: (name, fn) => {handlers[name] = fn;}, setInterval: fn => {timer = fn;},
    fetch: async url => {
      if (url.startsWith('/api/dot/events?') || url === '/api/dot/events') return {ok: true, json: async () => ({events: feed, cursor: feed.at(-1)?.cursor || '1'})};
      if (url.endsWith('/claim')) {
        const claimed = !claims.has(url); claims.add(url);
        return {ok: true, json: async () => ({claimed})};
      }
      if (url.endsWith('/presentation')) {
        const event = [old, progress, fresh].find(event => url.includes(event.id));
        return {ok: true, json: async () => ({source: 'dot', id: event.id, taskId: event.taskId,
          text: '本地过渡语\n' + event.text, segments: [event.text], mediaUrl: `/api/dot/events/${event.id}/media`})};
      }
      if (url.endsWith('/media')) {tts++; return {ok: true, json: async () => ({audioUrl: '/media/audio/test.wav'})};}
      if (url.endsWith('/reply')) return followupResponse;
      throw Error('Unexpected URL');
    }
  });
  if (standalone) {
    // No app.js globals exist on /text.html; exercise the text client's idle adapter.
    delete context.state; delete context.segmentPlaying; delete context.audioPlayer; delete context.elements;
    context.assistantDotIsIdle = () => !state.recording;
    const html = fs.readFileSync(path.join(root, 'app/ui/static/text.html'), 'utf8');
    for (const id of Object.keys(nodes)) assert.ok(html.includes(`id="${id.slice(1)}"`));
    assert.ok(html.includes('src="/dot-replies.js"'));
    assert.ok(html.includes("dispatchEvent(new Event('assistant:user-input'))"));
  }
  vm.runInContext(fs.readFileSync(path.join(root, 'app/ui/static/reply-output.js'), 'utf8'), context);
  vm.runInContext(fs.readFileSync(path.join(root, 'app/ui/static/dot-replies.js'), 'utf8'), context);
  await flush(); timer(); await flush();
  assert.equal(plays, 0); // Refresh does not speak history.
  feed = [progress]; timer(); await flush(); timer(); await flush(); assert.equal(plays, 0);
  state.recording = true;
  feed = [fresh]; timer(); await flush(); timer(); await flush(); assert.equal(plays, 0);
  state.recording = false;
  timer(); await flush(); assert.equal(plays, 1); assert.equal(tts, 1);
  timer(); await flush(); assert.equal(plays, 1); // Duplicate feed never repeats speech.
  const latest = list.children[0]; assert.equal(latest.children[1].textContent, '本地过渡语\n<script>not HTML</script>');
  assert.equal(latest.children[1].innerHTML, undefined);
  assert.ok(handlers['assistant:user-input']);
  const form = latest.children[3], input = form.children[0], send = form.children[1];
  assert.equal(send.disabled, true); // Closed/unknown mode blocks outbound followups.
  handlers['assistant:routing-mode']({detail: {effectiveMode: 'force'}});
  assert.equal(send.disabled, false); input.value = 'explicit task supplement';
  const sending = form.submit({preventDefault() {}}); await flush();
  assert.equal(send.disabled, true);
  handlers['assistant:routing-mode']({detail: {effectiveMode: 'force'}});
  assert.equal(send.disabled, true); // Periodic mode refresh must not re-enable a pending submit.
  completeFollowup({ok: true, json: async () => ({status: 'queued'})}); await sending;
  assert.equal(send.disabled, false);
  handlers['assistant:routing-mode']({detail: {effectiveMode: 'off'}});
  assert.equal(send.disabled, true);
}
(async () => {
  await scannerTest(); await uiTest(); await uiTest(true);
  console.log('Dot return correlation, privacy, and speech queue simulated UI: PASS');
})().catch(error => {console.error(error); process.exitCode = 1;});
