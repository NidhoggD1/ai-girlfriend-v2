const enabled = document.querySelector('#enabled');
const state = document.querySelector('#state');
chrome.storage.local.get(['enabled', 'token', 'workerStatus']).then(config => {
  enabled.checked = Boolean(config.enabled);
  state.textContent = config.token ? (config.workerStatus || '已配对（不代表 Dot 已连接）') : '请先导入配对文件';
}).catch(() => {state.textContent = '扩展存储不可用，请在扩展管理页重新加载扩展后再试';});
document.querySelector('#pair').addEventListener('change', async event => {
  const file = event.target.files?.[0];
  if (!file) return;
  let text;
  try {
    text = await file.text();
  } catch (_) {
    state.textContent = '无法读取所选文件，请选择本机 runtime/dot-browser-pairing.json';
    return;
  }
  let config;
  try {config = JSON.parse(text.replace(/^\uFEFF/, '').trim());}
  catch (_) {state.textContent = '文件不是有效 JSON，请选择 dot-browser-pairing.json，而非文件夹或其他文件'; return;}
  if (!config || typeof config !== 'object' || Array.isArray(config)) {
    state.textContent = 'JSON 内容不是配对配置对象'; return;
  }
  // Accept either the generated portable pairing file or this project's browser-mode local config.
  const localConfig = config.mode === 'browser';
  const baseUrl = localConfig ? 'http://127.0.0.1:8790' : config.baseUrl;
  const token = localConfig ? config.browser_token : config.token;
  if (baseUrl !== 'http://127.0.0.1:8790') {
    state.textContent = '所选文件缺少正确的 baseUrl，请选择 runtime/dot-browser-pairing.json'; return;
  }
  if (typeof token !== 'string' || token.length < 32 || token.length > 256 || /\s/.test(token)) {
    state.textContent = '所选文件缺少有效配对令牌，请重新运行配对脚本生成文件'; return;
  }
  try {
    await chrome.storage.local.set({baseUrl, token, enabled: false});
    enabled.checked = false;
    state.textContent = '已配对；勾选启用后，仅将新任务发送给当前账号的 Your dot';
  } catch (_) {state.textContent = '文件有效，但保存配置失败；请在 chrome://extensions 重新加载扩展后再试';}
  finally {event.target.value = '';}
});
enabled.addEventListener('change', async () => {
  try {
    const config = await chrome.storage.local.get('token');
    if (!config.token) {enabled.checked = false; state.textContent = '请先配对'; return;}
    await chrome.storage.local.set({enabled: enabled.checked});
    state.textContent = enabled.checked ? '后台桥接已开启；无需手动打开 Dot，首次更新请刷新已有 Dot 网页' : '已停用';
  } catch (_) {enabled.checked = false; state.textContent = '扩展配置保存失败，请重新加载扩展';}
});
