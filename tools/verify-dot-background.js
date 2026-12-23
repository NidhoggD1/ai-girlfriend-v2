// Service-worker contract tests. No real browser tabs or network requests are made.
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const assert = require('node:assert/strict');
const DOT = 'https://chatgpt.com/dots/home';
const event = () => ({addListener(fn) {this.listener = fn;}});
async function scenario({enabled = true, pending = true, watching = false, tabs = [], managed, failMessage = false} = {}) {
  const saved = {enabled, token: 'test'.repeat(12), baseUrl: 'http://127.0.0.1:8790', managedTabId: managed?.id};
  const created = [], sent = [], alarms = [];
  let fetches = 0;
  const context = vm.createContext({
    URL,
    AbortSignal: {timeout: () => undefined},
    fetch: async () => {fetches++; return {ok: true, json: async () => ({pending, watching})};},
    chrome: {
      storage: {local: {get: async () => saved, set: async data => Object.assign(saved, data)}, onChanged: event()},
      runtime: {getManifest: () => ({version: '0.3.1'}), onMessage: event(), onStartup: event(), onInstalled: event()},
      alarms: {get: async () => null, create: async (name, config) => alarms.push(config), clear: async () => {}, onAlarm: event()},
      action: {setBadgeText: async () => {}},
      tabs: {
        query: async () => tabs,
        get: async () => {if (managed) return managed; throw Error('missing');},
        create: async options => {created.push(options); return {id: 99, url: options.url};},
        sendMessage: async (id, message) => {sent.push({id, message}); if (failMessage) throw Error('no receiver');},
        onUpdated: event()
      }
    }
  });
  const source = fs.readFileSync(path.join(__dirname, 'dot-browser-extension/background.js'), 'utf8');
  vm.runInContext(source, context);
  for (let n = 0; n < 50; n++) await Promise.resolve();
  return {created, sent, saved, alarms, fetches, context};
}
(async () => {
  const disabled = await scenario({enabled: false});
  assert.equal(disabled.fetches, 0); assert.equal(disabled.created.length, 0);
  const waiting = await scenario({pending: false}); assert.equal(waiting.created.length, 0);
  const opened = await scenario();
  assert.equal(opened.created.length, 1); assert.equal(opened.created[0].active, false);
  assert.equal(opened.created[0].url, DOT); assert.equal(opened.alarms[0].periodInMinutes, 0.5);
  const existing = await scenario({tabs: [{id: 7, url: DOT, active: false}]});
  assert.equal(existing.created.length, 0); assert.equal(existing.sent[0].id, 7);
  const watchOnly = await scenario({pending: false, watching: true, tabs: [{id: 7, url: DOT, active: false}]});
  assert.equal(watchOnly.sent.length, 1);
  const login = await scenario({managed: {id: 8, url: 'https://chatgpt.com/auth/login'}});
  assert.equal(login.created.length, 0); assert.match(login.saved.workerStatus, /登录/);
  const stale = await scenario({tabs: [{id: 7, url: DOT}], failMessage: true});
  assert.equal(stale.created.length, 0); assert.match(stale.saved.workerStatus, /刷新/);
  const spa = await scenario({pending: false, managed: {id: 8, url: DOT + '#messages'}});
  const forwarded = await new Promise(resolve => spa.context.chrome.runtime.onMessage.listener(
    {action: 'watch'}, {url: 'https://chatgpt.com/', frameId: 0, tab: {id: 8}}, resolve));
  assert.equal(forwarded.error, undefined); // Original SPA document URL is allowed only on a live Dot tab.
  const notDot = await scenario({pending: false, managed: {id: 8, url: 'https://chatgpt.com/c/unrelated'}});
  const denied = await new Promise(resolve => notDot.context.chrome.runtime.onMessage.listener(
    {action: 'watch'}, {url: 'https://chatgpt.com/', frameId: 0, tab: {id: 8}}, resolve));
  assert.match(denied.error, /Not the active Dot page/);
  console.log('Dot background worker simulated browser: PASS');
})().catch(error => {console.error(error); process.exitCode = 1;});
