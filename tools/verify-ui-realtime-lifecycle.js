// Feed real Python protocol-handler events (optional argv[2]) into the actual
// frontend handler. Only DOM/media devices are simulated; no saved user data.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync('app/ui/static/app.js', 'utf8');
const a = source.indexOf('function responseIdFromEvent(');
const b = source.indexOf('\n// ── 分段播放队列', a);
assert.ok(a >= 0 && b > a);
const fixture = process.argv[2] ? JSON.parse(fs.readFileSync(process.argv[2], 'utf8')) : [
  {type: 'response.created', response: {id: 'new'}},
  {type: 'response.output_audio_transcript.done', response_id: 'new', transcript: '语音链路测试。', event_id: 't1'},
  {type: 'response.output_audio.delta', response_id: 'new', delta: 'AAA='},
  {type: 'response.done', response: {id: 'new', status: 'completed'}},
];
const classes = {add() {}, remove() {}};
const history = [], audio = [];
const sandbox = {
  Event: class {}, dispatchEvent() {},
  WebSocket: {OPEN: 1},
  state: {activeResponseId: 'old', responseOpen: true, busy: true, lipsyncEnabled: false,
    ignoredResponseIds: new Set(), responseEventIds: new Set(), playbackRequest: 0},
  elements: {resultVideo: {pause() {}}, replayButton: {classList: classes}},
  audioPlayer: {stop() {}, enqueue: async delta => {audio.push(delta);}},
  assistantReplyOutput: {stop() {}}, clearSegmentQueue() {}, sendSocket() {},
  setBusy: value => {sandbox.state.busy = value;}, markVoiceTurnAnswered() {},
  beginAssistantTurn() {}, setPresence() {}, cleanAssistantText: text => text,
  setAssistantText() {}, refreshAffinity() {}, maybeResumeHandsFree() {},
  addHistory: (role, text) => history.push({role, text}),
};
vm.createContext(sandbox);
vm.runInContext(source.slice(a, b), sandbox);
(async () => {
  // Models the stop-on-mic path, including suppress-until-created.
  sandbox.interruptForVoiceInput();
  assert.equal(sandbox.state.suppressResponseUntilCreated, true);
  for (const event of fixture) await sandbox.handleRealtimeEvent(event);
  assert.equal(sandbox.state.suppressResponseUntilCreated, false);
  assert.equal(audio.length, fixture.filter(e => e.type.endsWith('audio.delta')).length);
  assert.ok(audio.length > 0, 'A healthy reply must not be silently filtered');
  assert.equal(history.length, 1);
  assert.ok(history[0].text.includes('语音链路测试。'));
  assert.equal(sandbox.state.busy, false);
  assert.equal(sandbox.state.responseOpen, false);
  await sandbox.handleRealtimeEvent({type: 'response.output_audio.delta', response_id: 'old', delta: 'OLD'});
  assert.ok(!audio.includes('OLD'));
  console.log('Actual UI handler accepts text-first lifecycle after interruption, plays audio and closes turn; stale audio rejected: PASS');
})().catch(error => {console.error(error);process.exitCode = 1;});
