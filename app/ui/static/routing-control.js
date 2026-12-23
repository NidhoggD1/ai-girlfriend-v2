// Manual routing switch. The bridge owns state; never infer routing from text.
(() => {
  const panels = [...document.querySelectorAll('[data-routing-control]')];
  if (!panels.length) return;
  let saving = false, generation = 0;
  function controls(disabled) {
    for (const panel of panels) panel.querySelector('[data-routing-force]').disabled = disabled;
  }
  function notice(text) {
    for (const panel of panels) panel.querySelector('[data-routing-status]').textContent = text;
  }
  function render(data) {
    const forced = data.effectiveMode === 'force';
    globalThis.assistantRoutingState = data;
    for (const panel of panels) {
      panel.classList.toggle('is-forced', forced);
      panel.querySelector('[data-routing-force]').checked = forced;
      panel.querySelector('[data-routing-force]').disabled = !data.enabled;
      panel.querySelector('[data-routing-status]').textContent = !data.enabled ? '通道未启用' :
        forced ? '已开启：每条新消息 → Dot 队列' : '已关闭：当前模型回答';
      panel.querySelector('[data-routing-detail]').textContent =
        (data.valid === false ? '配置异常，已按关闭处理。' : '') +
        (data.cancelledQueued ? `已取消 ${data.cancelledQueued} 条未发送任务。` : '') +
        (data.inFlight ? `另有 ${data.inFlight} 条已发出或发送中，不能撤回。` : '');
    }
    globalThis.dispatchEvent(new CustomEvent('assistant:routing-mode', {detail: data}));
  }
  async function refresh() {
    if (saving) return;
    const request = ++generation;
    try {
      const result = await fetch('/api/routing/settings', {cache: 'no-store'});
      if (!result.ok) throw Error();
      const data = await result.json();
      if (request === generation && !saving) render(data);
    } catch (_) {
      if (request === generation && !saving) {
        controls(true);
        notice('无法读取开关状态，请勿依据界面猜测当前模式');
        globalThis.assistantRoutingState = null;
        globalThis.dispatchEvent(new CustomEvent('assistant:routing-mode', {detail: {effectiveMode: 'unknown'}}));
      }
    }
  }
  for (const panel of panels) panel.querySelector('[data-routing-force]').addEventListener('change', async event => {
    if (saving) return;
    saving = true; ++generation; controls(true); notice('正在保存转发开关……');
    let failed = false;
    try {
      const response = await fetch('/api/routing/settings', {
        method: 'PUT', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({mode: event.target.checked ? 'force' : 'off'})
      });
      if (!response.ok) throw Error();
      render(await response.json());
    } catch (_) {
      failed = true;
      notice('保存结果未确认，正在重新读取服务端状态……');
    } finally {
      saving = false;
      if (failed) await refresh(); // Never retry a possibly successful mutation.
    }
  });
  controls(true);
  void refresh();
  setInterval(() => void refresh(), 4000);
})();
