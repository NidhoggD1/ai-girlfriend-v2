// Local queue + normal Dot webpage only. Never read cookies or account API tokens.
const DOT_URL = 'https://chatgpt.com/dots/home';
const ALARM = 'dot-queue';
function isDotPage(url) {
  try {const parsed = new URL(url); return parsed.origin === 'https://chatgpt.com' && parsed.pathname.replace(/\/$/, '') === '/dots/home';}
  catch (_) {return false;}
}
let waking = false;
async function config() {
  return chrome.storage.local.get(['enabled', 'token', 'baseUrl', 'managedTabId']);
}
async function bridge(action, data = {}) {
  const saved = await config();
  if (!saved.enabled || !saved.token || saved.baseUrl !== 'http://127.0.0.1:8790') return {disabled: true};
  const response = await fetch(`${saved.baseUrl}/dot/browser/${action}`, {
    method: 'POST', headers: {'Content-Type': 'application/json', 'Authorization': `Bearer ${saved.token}`},
    body: JSON.stringify({...data, _client_version: chrome.runtime.getManifest().version}), signal: AbortSignal.timeout(8000), redirect: 'error'
  });
  if (!response.ok) throw Error(`Bridge HTTP ${response.status}`);
  return response.json();
}
async function report(text, badge = '') {
  await chrome.storage.local.set({workerStatus: text});
  await chrome.action.setBadgeText({text: badge});
}
async function wake() {
  if (waking) return;
  waking = true;
  try {
    const saved = await config();
    if (!saved.enabled) return;
    const pending = await bridge('pending');
    if (!pending.pending && !pending.watching) {await report('后台桥接已开启，等待新任务'); return;}
    const tabs = (await chrome.tabs.query({url: DOT_URL + '*'})).filter(tab => isDotPage(tab.url));
    let tab = tabs.find(tab => tab.id === saved.managedTabId) || tabs.find(tab => !tab.active) || tabs[0];
    if (!tab && saved.managedTabId) {
      let existing;
      try {existing = await chrome.tabs.get(saved.managedTabId);} catch (_) {}
      if (existing) {await report('后台 Dot 页面需要登录或已离开，请打开该标签页检查', '!'); return;}
    }
    if (!tab) {
      tab = await chrome.tabs.create({url: DOT_URL, active: false});
      await chrome.storage.local.set({managedTabId: tab.id});
      await report('已打开后台 Dot 页面，等待加载');
      return;
    }
    try {
      await chrome.tabs.sendMessage(tab.id, {type: 'dot-queue-tick'});
      await report('已唤醒后台 Dot 页面');
    } catch (_) {
      await report('请刷新一次 Dot 网页以加载新版桥接；之后可留在后台', '!');
    }
  } catch (_) {await report('本机桥接暂不可达，请确认项目正在运行', '!');}
  finally {waking = false;}
}
async function arm() {
  const saved = await config();
  if (saved.enabled) {
    if (!await chrome.alarms.get(ALARM)) await chrome.alarms.create(ALARM, {periodInMinutes: 0.5});
    await wake();
  } else {
    await chrome.alarms.clear(ALARM);
    await report('后台桥接已停用');
  }
}
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  // sender.url can retain the original document URL after ChatGPT SPA navigation.
  let sameOrigin = false;
  try {sameOrigin = new URL(sender.url).origin === 'https://chatgpt.com';} catch (_) {}
  if (!sender.tab || sender.frameId > 0 || !sameOrigin || !['claim', 'ack', 'watch', 'result', 'heartbeat'].includes(message.action)) return;
  (async () => {
    const live = await chrome.tabs.get(sender.tab.id);
    if (!isDotPage(live.url)) return {error: 'Not the active Dot page'};
    return bridge(message.action, message.data);
  })().then(sendResponse).catch(() => sendResponse({error: 'Local bridge unavailable'}));
  return true;
});
chrome.alarms.onAlarm.addListener(alarm => {if (alarm.name === ALARM) void wake();});
chrome.runtime.onInstalled.addListener(() => {void arm();});
chrome.runtime.onStartup.addListener(() => {void arm();});
chrome.storage.onChanged.addListener((changes, area) => {
  if (area === 'local' && ['enabled', 'token', 'baseUrl'].some(key => changes[key])) void arm();
});
chrome.tabs.onUpdated.addListener((id, change, tab) => {
  if (change.status === 'complete' && isDotPage(tab.url)) void wake();
});
void arm();
