// No browser, microphone, paid API call, or production memory access.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync('app/ui/static/app.js', 'utf8');
const start = source.indexOf('async function submitText()');
const end = source.indexOf('\nfunction uploadAvatar(', start);
assert.ok(start >= 0 && end > start);
const requests = [], events = [], history = [];
const sandbox = {
  state: {busy: false, config: {services: {realtime: false}}, systemPrompt: 'test persona'},
  elements: {messageInput: {value: 'test message', style: {}}},
  WebSocket: {OPEN: 1}, clearVoiceResultTimeout() {}, expandDialogue() {},
  audioPlayer: {activate: async () => {}},
  sendSocket() { throw new Error('Text fallback must not depend on the voice socket'); },
  addHistory(role, text) { history.push({role, text}); }, setTurnLabel() {}, setPresence() {},
  ensureResponseOpen() { sandbox.state.busy = true; },
  async handleRealtimeEvent(event) { events.push(event); if (event.type === 'response.done') sandbox.state.busy = false; },
  setBusy(value) { sandbox.state.busy = value; }, setAssistantText() {}, showToast() {},
  fetch: async (url, options) => {
    requests.push({url, body: JSON.parse(options.body)});
    return {ok: true, json: async () => ({choices: [{message: {content: 'test reply'}}]})};
  },
};
vm.createContext(sandbox);
vm.runInContext(source.slice(start, end), sandbox);
(async () => {
  await sandbox.submitText();
  assert.equal(requests.length, 1);
  assert.equal(requests[0].url, '/api/llm/v1/chat/completions');
  assert.equal(requests[0].body.messages.at(-1).content, 'test message');
  assert.equal(events[0].transcript, 'test reply');
  assert.equal(events.at(-1).type, 'response.done');
  assert.equal(history[0].role, 'user');
  sandbox.state.busy = true;
  sandbox.elements.messageInput.value = 'duplicate';
  await sandbox.submitText();
  assert.equal(requests.length, 1);
  console.log('Main-page text fallback: PASS');
})().catch(error => { console.error(error); process.exitCode = 1; });
