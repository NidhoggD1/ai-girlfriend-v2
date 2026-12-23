const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync('app/ui/static/app.js', 'utf8');
function section(from, to) {
  const a = source.indexOf(from), b = source.indexOf(to, a);
  assert.ok(a >= 0 && b > a); return source.slice(a, b);
}
const flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
(async () => {
  const order = [], sent = [], classes = {toggle() {}, remove() {}, add() {}};
  let resolveMic, trackStopped = false;
  const sandbox = {Event: class {}, WebSocket: {OPEN: 1},
    dispatchEvent: () => order.push('input-event'),
    state: {activeResponseId: 'old', responseOpen: true, busy: true, ignoredResponseIds: new Set(),
      socket: {readyState: 1}, recordingRequested: true, recording: false, recordingStarting: false,
      stoppingRecording: false, playbackRequest: 0, config: {services: {realtime: true}}},
    elements: {resultVideo: {pause: () => order.push('video-stop')}, voiceLabel: {},
      voiceButton: {}, messageInput: {}, sendButton: {}, composer: {classList: classes}, composerHint: {}},
    audioPlayer: {sources: new Set([1]), stop: () => order.push('pcm-stop'), activate: async () => {}},
    assistantReplyOutput: {stop: () => order.push('shared-stop')},
    clearSegmentQueue: () => order.push('video-queue-clear'), clearVoiceResultTimeout() {}, expandDialogue() {},
    sendSocket: message => {sent.push(message); order.push('cancel');},
    navigator: {mediaDevices: {getUserMedia: () => {order.push('mic-open');return new Promise(resolve => {resolveMic = resolve;});}}}
  };
  vm.createContext(sandbox);
  vm.runInContext(section('function setBusy(', '\nfunction socketUrl(') +
    section('function responseIdFromEvent(', '\nfunction isCurrentResponseEvent(') +
    section('async function startRecording(', '\nasync function stopRecording('), sandbox);
  sandbox.setBusy(true);
  assert.equal(sandbox.elements.voiceButton.disabled, false, 'Busy must not disable barge-in');
  const starting = sandbox.startRecording(); await flush();
  assert.ok(order.indexOf('pcm-stop') < order.indexOf('mic-open'));
  assert.ok(order.indexOf('cancel') < order.indexOf('mic-open'));
  assert.equal(sent.length, 1); assert.equal(sent[0].type, 'response.cancel');
  assert.equal(sandbox.shouldIgnoreResponseEvent({type: 'response.audio.delta', response_id: 'old'}), true);
  assert.equal(sandbox.shouldIgnoreResponseEvent({type: 'response.done', response: {id: 'old'}}), true);
  assert.equal(sandbox.shouldIgnoreResponseEvent({type: 'response.audio.delta'}), true);
  assert.equal(sandbox.shouldIgnoreResponseEvent({type: 'response.created', response: {id: 'new'}}), false);
  sandbox.state.suppressResponseUntilCreated = false;
  assert.equal(sandbox.shouldIgnoreResponseEvent({type: 'response.audio.delta', response_id: 'new'}), false);
  sandbox.state.recordingRequested = false;
  resolveMic({getTracks: () => [{stop() {trackStopped = true;}}]}); await starting;
  assert.equal(trackStopped, true);
  // Automatic hands-free resume must not interrupt the reply it just resumed from.
  assert.ok(section('function startHandsFree(', '\n/**').includes('startRecording({interrupt: false})'));

  let resolveResume, buffers = 0, starts = 0, stops = 0;
  const context = {state: 'suspended', currentTime: 0, destination: {},
    resume: () => new Promise(resolve => {resolveResume = () => {context.state = 'running';resolve();};}),
    createBuffer(channels, count) {buffers++;return {getChannelData: () => new Float32Array(count), duration: count / 16000};},
    createBufferSource() {return {connect() {}, start() {starts++;}, stop() {stops++;}, addEventListener() {}};}};
  const playerSandbox = {AudioContext: function () {return context;}, atob};
  vm.createContext(playerSandbox);
  vm.runInContext(section('class PcmStreamPlayer', '\nconst audioPlayer =') + '\nglobalThis.Player=PcmStreamPlayer;', playerSandbox);
  const player = new playerSandbox.Player();
  const pending = player.enqueue('AAA='); player.stop(); resolveResume(); await pending;
  assert.equal(buffers, 0, 'An old enqueue awaiting audio activation must not revive after stop');
  await player.enqueue('AAA='); assert.equal(starts, 1);
  player.stop(); assert.equal(stops, 1); assert.equal(player.sources.size, 0);
  console.log('Voice barge-in stops output before microphone opens, cancels old response, rejects stale events and pending PCM: PASS');
})().catch(error => {console.error(error);process.exitCode = 1;});
