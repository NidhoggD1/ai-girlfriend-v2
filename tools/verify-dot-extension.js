// Isolated DOM/queue contract check, not a substitute for testing the installed extension.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const path = require('node:path');
async function run({draft = '', focused = false, hidden = false, editorRejects = false, missingEcho = false} = {}) {
  let tick, sends = 0, claimed = 0, ack;
  const posted = [];
  const box = {innerText: draft, getClientRects: () => [1], getAttribute: () => '消息',
    focus() {}, blur() {}};
  const send = {disabled: false, getClientRects: () => [1],
    getAttribute: name => name === 'aria-label' ? '发送' : 'false',
    click() {
      sends++;
      if (!missingEcho) posted.push({children: [], textContent: box.innerText, innerText: box.innerText,
        closest: () => null, getClientRects: () => [1]});
      box.innerText = '';
    }};
  const document = {visibilityState: hidden ? 'hidden' : 'visible', hasFocus: () => !hidden,
    activeElement: focused ? box : null, documentElement: {},
    querySelectorAll: selector => selector.startsWith('[contenteditable') ? [box] : selector.startsWith('button') ? [send] : posted,
    execCommand(command, ignored, value) {if (editorRejects) return false; box.innerText = value; return true;}};
  const context = {document, URL, location: {href: 'https://chatgpt.com/dots/home'},
    setInterval: callback => {tick = callback;}, setTimeout: callback => {callback();}, clearTimeout: () => {},
    MutationObserver: class {observe() {} disconnect() {}},
    chrome: {runtime: {onMessage: {addListener: () => {}}, sendMessage: async ({action, data}) => {
      if (action === 'watch') return {tasks: []};
      if (action === 'heartbeat') return {ok: true};
      if (action === 'claim') {claimed++; return {task: claimed === 1 ? {id: '123-abcdef01', message: 'test', reply_token: 'a'.repeat(32)} : null};}
      ack = data; return {ok: true};
    }}}};
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, 'dot-browser-extension/protocol.js'), 'utf8'), context);
  vm.runInContext(fs.readFileSync(path.join(__dirname, 'dot-browser-extension/content.js'), 'utf8'), context);
  await tick(); await tick();
  return {sends, claimed, ack};
}
async function importPairing(text, storageFailure = false) {
  const handlers = {};
  let saved;
  const elements = {
    '#enabled': {addEventListener: () => {}}, '#state': {},
    '#pair': {addEventListener: (event, fn) => {handlers[event] = fn;}}
  };
  vm.runInNewContext(fs.readFileSync(path.join(__dirname, 'dot-browser-extension/popup.js'), 'utf8'), {
    document: {querySelector: selector => elements[selector]},
    chrome: {storage: {local: {get: async () => ({}), set: async config => {
      if (storageFailure) throw Error('test');
      saved = config;
    }}}}
  });
  await Promise.resolve();
  await handlers.change({target: {files: [{text: async () => text}], value: 'test'}});
  return {saved, message: elements['#state'].textContent};
}
(async () => {
  const protocolContext = vm.createContext({});
  vm.runInContext(fs.readFileSync(path.join(__dirname, 'dot-browser-extension/protocol.js'), 'utf8'), protocolContext);
  const protocol = protocolContext.DotReplyProtocol;
  const task = {id: '123-abcdef01', reply_token: 'a'.repeat(32), message: 'test'};
  const tagged = `[[AA_REPLY ${task.id} ${task.reply_token} completed]]\nexact answer\n[[AA_END ${task.id} ${task.reply_token}]]`;
  assert.equal(protocol.parse(tagged, [task])[0].text, 'exact answer');
  assert.equal(protocol.parse('ordinary unrelated notification', [task]).length, 0);
  assert.equal(protocol.parse(tagged, [{...task, id: '124-abcdef01'}]).length, 0);
  assert.equal(protocol.parse(tagged, [{...task, reply_token: 'b'.repeat(32)}]).length, 0);
  assert.equal(protocol.parse(tagged.split('[[AA_END')[0], [task]).length, 0);
  assert.equal(protocol.parse('another notice\n' + tagged + '\nprivate unrelated notice', [task])[0].text, 'exact answer');
  const ok = await run(); assert.equal(ok.sends, 1); assert.equal(ok.ack.status, 'sent_to_dot');
  assert.equal((await run({draft: 'user draft'})).claimed, 0);
  assert.equal((await run({focused: true})).sends, 1); // Empty auto-focused composer must not block forever.
  const hidden = await run({focused: true, hidden: true});
  assert.equal(hidden.sends, 1); assert.equal(hidden.ack.status, 'sent_to_dot');
  assert.equal((await run({draft: 'background draft', hidden: true})).claimed, 0);
  const blocked = await run({editorRejects: true}); assert.equal(blocked.sends, 0); assert.equal(blocked.ack.status, 'browser_blocked');
  const unknown = await run({missingEcho: true}); assert.equal(unknown.sends, 1); assert.equal(unknown.ack.status, 'delivery_unknown');
  const pairing = {baseUrl: 'http://127.0.0.1:8790', token: 'a'.repeat(43)};
  assert.equal((await importPairing(JSON.stringify(pairing))).saved.enabled, false);
  assert.equal((await importPairing('\uFEFF' + JSON.stringify(pairing))).saved.token.length, 43);
  assert.equal((await importPairing(JSON.stringify({mode: 'browser', browser_token: pairing.token}))).saved.token.length, 43);
  assert.match((await importPairing('{}')).message, /baseUrl/);
  assert.match((await importPairing('not json')).message, /JSON/);
  assert.match((await importPairing(JSON.stringify(pairing), true)).message, /保存配置失败/);
  console.log('Dot extension simulated DOM: PASS');
})().catch(error => {console.error(error); process.exitCode = 1;});
