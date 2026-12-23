// Separate asynchronous Dot task lane: never overwrite an active framework response.
(() => {
  const list = document.querySelector('#dotReplyList');
  const hint = document.querySelector('#dotReplyHint');
  const toggle = document.querySelector('#dotAutoSpeak');
  if (!list || !hint || !toggle) return;
  const labels = {progress: '任务进度', needs_input: '需要你确认', completed: 'Dot 报告完成', failed: 'Dot 报告失败'};
  let initialized = false, cursor = '', polling = false, speaking = false;
  let controller = null, queue = [];
  const presentations = new Map();
  function presentation(event) {
    if (!presentations.has(event.id)) {
      const request = fetch(`/api/dot/events/${event.id}/presentation`, {method: 'POST'})
        .then(async response => {if (!response.ok) throw Error('Dot 回复整理暂不可用，原文已保留'); return response.json();})
        .catch(error => {presentations.delete(event.id); throw error;});
      presentations.set(event.id, request);
    }
    return presentations.get(event.id);
  }
  let forwardingEnabled = globalThis.assistantRoutingState?.effectiveMode === 'force';
  const followupButtons = new Set();
  const followupBusy = new Set(), cardButtons = new WeakMap();
  globalThis.addEventListener('assistant:routing-mode', event => {
    forwardingEnabled = event.detail?.effectiveMode === 'force';
    for (const button of followupButtons) button.disabled = !forwardingEnabled || followupBusy.has(button);
  });
  const seen = new Set();
  toggle.checked = localStorage.getItem('dot-auto-speak') !== '0';
  function idle() {
    if (globalThis.assistantReplyOutput?.busy) return false;
    // The standalone text client has no microphone/video runtime.
    if (typeof globalThis.assistantDotIsIdle === 'function') return globalThis.assistantDotIsIdle();
    return !state.busy && !state.recording && !state.recordingStarting && !state.stoppingRecording
      && !segmentPlaying && !audioPlayer.sources.size && (!elements.resultVideo || elements.resultVideo.paused);
  }
  function stop() {
    controller?.abort();
    if (speaking) hint.textContent = '播报已停止；文字结果已保留，可手动重播。';
  }
  async function play(event, automatic, button) {
    if (speaking || !idle()) {
      button.disabled = false;
      hint.textContent = '正在录音或对话，Dot 播报暂缓；免提聆听时请先暂停。'; return;
    }
    speaking = true; controller = new AbortController();
    const signal = controller.signal;
    try {
      if (automatic) {
        const claim = await fetch(`/api/dot/events/${event.id}/claim`, {method: 'POST', signal});
        if (!claim.ok || !(await claim.json()).claimed) return;
      }
      hint.textContent = '正在准备本地过渡语与 Dot 回复……';
      const output = await presentation(event);
      if (signal.aborted || !idle()) return;
      if (!globalThis.assistantReplyOutput) throw Error('回复播放器未加载，请刷新页面');
      await globalThis.assistantReplyOutput.play(output, {signal, onStatus: text => {hint.textContent = text;}});
      if (!signal.aborted) hint.textContent = 'Dot 回复已播报。';
    } catch (error) {
      if (!signal.aborted) hint.textContent = error.message;
    } finally {
      controller = null; speaking = false;
      button.disabled = false;
    }
  }
  function render(event, fresh) {
    if (seen.has(event.id)) return;
    seen.add(event.id);
    const card = document.createElement('article'); card.className = 'dot-reply-card'; card.dataset.eventId = event.id;
    const meta = document.createElement('small'); meta.textContent = `${labels[event.status] || event.status} · 任务 ${event.taskId}`;
    const text = document.createElement('p'); text.textContent = event.composition?.text || event.text;
    if (fresh && event.status !== 'progress') {
      void presentation(event).then(output => {text.textContent = output.text;}).catch(() => {});
    }
    const button = document.createElement('button'); button.type = 'button'; button.className = 'quiet-button'; button.textContent = '播放 / 重播';
    button.addEventListener('click', () => {button.disabled = true; void play(event, false, button);});
    const form = document.createElement('form');
    const input = document.createElement('input'); input.type = 'text'; input.maxLength = 4000;
    input.placeholder = '补充此 Dot 任务，点击后发送给 Dot（不会自动确认）'; input.setAttribute('aria-label', '回复 Dot 任务');
    const send = document.createElement('button'); send.type = 'submit'; send.className = 'quiet-button'; send.textContent = '发送给 Dot';
    send.disabled = !forwardingEnabled;
    send.title = '需先开启“强制转发给 Dot”开关'; followupButtons.add(send);
    cardButtons.set(card, send);
    form.append(input, send);
    form.addEventListener('submit', async e => {
      e.preventDefault(); if (!input.value.trim() || send.disabled) return;
      if (!forwardingEnabled) {hint.textContent = '转发已关闭，请先开启“强制转发给 Dot”。'; return;}
      stop(); send.disabled = true; followupBusy.add(send);
      try {
        const response = await fetch(`/api/dot/events/${event.id}/reply`, {
          method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({text: input.value.trim()})
        });
        if (response.status === 409) throw Error('转发已关闭，补充文字已保留；请先开启强制转发。');
        if (!response.ok) throw Error('补充提交失败，文字已保留，没有自动重试。');
        const result = await response.json();
        input.value = '';
        hint.textContent = result.status === 'queued' ? '补充已进入 Dot 队列，尚未确认发送。' : '补充未确认发送，请查看转交状态。';
      } catch (error) {hint.textContent = error.message || '补充提交失败，文字已保留，没有自动重试。';}
      finally {followupBusy.delete(send); send.disabled = !forwardingEnabled;}
    });
    card.append(meta, text, button, form); list.prepend(card);
    while (list.children.length > 30) {
      const old = list.lastElementChild;
      followupButtons.delete(cardButtons.get(old)); presentations.delete(old.dataset.eventId); old.remove();
    }
    if (fresh && event.status !== 'progress' && !event.speech_claimed && toggle.checked) {
      queue = queue.filter(item => item.event.taskId !== event.taskId);
      queue.push({event, button});
    }
  }
  async function poll() {
    if (polling) return;
    polling = true;
    try {
      const response = await fetch('/api/dot/events' + (initialized ? '?after=' + encodeURIComponent(cursor) : ''), {cache: 'no-store'});
      if (!response.ok) throw Error();
      const data = await response.json();
      for (const event of data.events || []) render(event, initialized);
      cursor = data.cursor || cursor;
      initialized = true; // Initial history is shown but never auto-spoken after refresh.
    } catch (_) { /* An outage must not reset the cursor or replay history. */ }
    finally {polling = false;}
  }
  async function drain() {
    if (!toggle.checked || speaking || !idle() || !queue.length) return;
    const item = queue.shift(); await play(item.event, true, item.button);
  }
  toggle.addEventListener('change', () => {
    localStorage.setItem('dot-auto-speak', toggle.checked ? '1' : '0');
    if (!toggle.checked) {queue = []; stop();}
  });
  document.querySelector('#dotStopSpeech')?.addEventListener('click', () => {
    queue = []; stop(); globalThis.assistantReplyOutput?.stop();
  });
  globalThis.addEventListener('assistant:user-input', stop);
  setInterval(async () => {await poll(); await drain();}, 2500);
  void poll();
})();
