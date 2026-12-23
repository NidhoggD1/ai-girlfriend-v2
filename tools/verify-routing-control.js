// No browser, real provider, project settings, or real Dot side effects.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const source = fs.readFileSync('app/ui/static/routing-control.js', 'utf8');
const flush = async () => {for (let i = 0; i < 35; i++) await Promise.resolve();};
const deferred = () => {let resolve; const promise = new Promise(r => {resolve = r;}); return {promise, resolve};};
(async () => {
  let timer, serverMode = 'off', failRead = false, loseWriteResponse = false, writes = 0, heldGet = null, heldWrite = null;
  const toggle = {disabled: false, checked: false, addEventListener(_, fn) {this.change = fn;}};
  const status = {}, detail = {}, events = [];
  const panel = {classList: {toggle() {}}, querySelector: key => ({
    '[data-routing-force]': toggle, '[data-routing-status]': status, '[data-routing-detail]': detail
  })[key]};
  const state = () => ({mode: serverMode, effectiveMode: serverMode, enabled: true, valid: true});
  const response = data => ({ok: true, json: async () => data});
  const context = vm.createContext({
    document: {querySelectorAll: () => [panel]},
    CustomEvent: class {constructor(type, options) {this.type = type; this.detail = options.detail;}},
    dispatchEvent: event => events.push(event.detail), setInterval: fn => {timer = fn;},
    fetch: async (url, options) => {
      assert.equal(url, '/api/routing/settings');
      if (options.method === 'PUT') {
        writes++; serverMode = JSON.parse(options.body).mode;
        if (heldWrite) await heldWrite.promise;
        if (loseWriteResponse) throw Error('Response lost after successful write');
        return response({...state(), cancelledQueued: 2, inFlight: 1});
      }
      if (heldGet) {const pending = heldGet; heldGet = null; return pending.promise;}
      if (failRead) throw Error('Offline');
      return response(state());
    }
  });
  vm.runInContext(source, context);
  assert.equal(toggle.disabled, true);
  await flush(); assert.equal(toggle.checked, false); assert.equal(toggle.disabled, false);
  assert.match(status.textContent, /已关闭/);
  // A stale GET response cannot undo a newer user change in the visible UI.
  const stale = deferred(); heldGet = stale; timer(); await flush();
  heldWrite = deferred(); toggle.checked = true;
  const writing = toggle.change({target: toggle}); await flush();
  assert.equal(toggle.disabled, true);
  heldWrite.resolve(); await writing; heldWrite = null;
  assert.equal(toggle.checked, true); assert.equal(writes, 1);
  stale.resolve(response({mode: 'off', effectiveMode: 'off', enabled: true})); await flush();
  assert.equal(toggle.checked, true);
  assert.match(detail.textContent, /2/); assert.match(detail.textContent, /不能撤回/);
  // If mutation response is lost, reconcile by GET; don't retry the mutation.
  loseWriteResponse = true; toggle.checked = false;
  await toggle.change({target: toggle}); await flush();
  assert.equal(writes, 2); assert.equal(toggle.checked, false); assert.equal(toggle.disabled, false);
  loseWriteResponse = false; failRead = true; timer(); await flush();
  assert.equal(toggle.disabled, true); assert.match(status.textContent, /无法读取/);
  assert.equal(events.at(-1).effectiveMode, 'unknown');
  failRead = false; timer(); await flush(); assert.equal(toggle.disabled, false);
  for (const name of ['index.html', 'text.html']) {
    const html = fs.readFileSync('app/ui/static/' + name, 'utf8');
    assert.ok(html.includes('data-routing-control')); assert.ok(html.includes('routing-control.js'));
  }
  console.log('Manual routing control persistence, stale response and failure reconciliation: PASS');
})().catch(error => {console.error(error); process.exitCode = 1;});
