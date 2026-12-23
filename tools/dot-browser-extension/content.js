// Experimental UI adapter: stop on ambiguity, never resend a claimed task automatically.
(() => {
  let busy = false;
  let scanning = false;
  const stable = new Map();
  const delivered = new Set();
  const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
  const call = (action, data) => chrome.runtime.sendMessage({action, data});
  const visible = el => el && el.getClientRects().length > 0;
  const onDotPage = () => {
    const url = new URL(location.href);
    return url.origin === 'https://chatgpt.com' && url.pathname.replace(/\/$/, '') === '/dots/home';
  };
  async function scanReplies() {
    if (scanning || !onDotPage()) return;
    scanning = true;
    try {
      const watched = await call('watch');
      if (!watched?.tasks?.length) return;
      // Observed Dot author boundary: self=user; never capture our own outgoing template.
      const rows = document.querySelectorAll('article.message-row[data-message-id]:not(.self)');
      for (const row of rows) {
        const messageId = row.getAttribute('data-message-id');
        const blocks = [...row.querySelectorAll('.message-text')];
        if (!messageId || !blocks.length) continue;
        const text = blocks.map(block => block.innerText).join('\n');
        const replies = DotReplyProtocol.parse(text, watched.tasks);
        if (!replies.length) continue; // Other notifications never leave this page.
        const previous = stable.get(messageId);
        if (!previous || previous.text !== text) {
          stable.set(messageId, {text, since: Date.now()});
          continue;
        }
        if (Date.now() - previous.since < 1000) continue;
        for (const reply of replies) {
          const key = `${messageId}:${reply.id}`;
          if (delivered.has(key)) continue;
          const result = await call('result', {...reply, message_id: messageId});
          if (result?.ok) delivered.add(key);
        }
      }
      while (stable.size > 300) stable.delete(stable.keys().next().value);
      while (delivered.size > 500) delivered.delete(delivered.values().next().value);
    } catch (_) { /* Retry collection, never message sending, on the next wake. */ }
    finally {scanning = false;}
  }
  // DOM changes are observable in a background tab without a tight timer polling chain.
  function waitFor(predicate, timeoutMs) {
    if (predicate()) return Promise.resolve(true);
    return new Promise(resolve => {
      let timer;
      const finish = value => {observer.disconnect(); if (timer !== undefined) clearTimeout(timer); resolve(value);};
      const observer = new MutationObserver(() => {if (predicate()) finish(true);});
      observer.observe(document.documentElement, {subtree: true, childList: true, characterData: true, attributes: true});
      timer = setTimeout(() => finish(false), timeoutMs);
    });
  }
  function controls() {
    const boxes = [...document.querySelectorAll('[contenteditable="true"][role="textbox"]')]
      .filter(el => visible(el) && ['消息', 'Message'].includes(el.getAttribute('aria-label')));
    const buttons = [...document.querySelectorAll('button[aria-label]')]
      .filter(el => visible(el) && ['发送', 'Send', 'Send message'].includes(el.getAttribute('aria-label')));
    return boxes.length === 1 && buttons.length === 1 ? {box: boxes[0], send: buttons[0]} : null;
  }
  async function tick() {
    void scanReplies();
    if (busy || !onDotPage()) return;
    const initial = controls();
    // Do not claim work while the user has an unsent draft or is editing the composer.
    const stage = !initial ? 'composer_missing' : initial.box.innerText.trim() ? 'user_draft' : 'ready';
    void call('heartbeat', {stage}).catch(() => {});
    if (stage !== 'ready') return;
    busy = true;
    let task, state = 'browser_blocked', clicked = false;
    try {
      const result = await call('claim');
      task = result?.task;
      if (!task) return;
      const current = controls();
      if (!current || current.box.innerText.trim()) {
        throw new Error('Composer unavailable');
      }
      const marker = `【AI-Assistant 任务 ${task.id}】`;
      const text = DotReplyProtocol.request(task);
      current.box.focus();
      // Use the editor's normal input pipeline instead of replacing its HTML/state.
      if (!document.execCommand('insertText', false, text)) throw new Error('Editor rejected input');
      await waitFor(() => {
        const candidate = controls();
        return candidate && !candidate.send.disabled && candidate.send.getAttribute('aria-disabled') !== 'true';
      }, 8000);
      const ready = controls();
      const normalized = value => value.replace(/\s+/g, ' ').trim();
      if (!onDotPage() || !ready || normalized(ready.box.innerText) !== normalized(text)
          || ready.send.disabled || ready.send.getAttribute('aria-disabled') === 'true') {
        throw new Error('Send not ready; draft left for user');
      }
      ready.send.click(); clicked = true; state = 'delivery_unknown';
      const confirmed = await waitFor(() => {
        const next = controls();
        // The marker must appear outside all editors, not merely remain in the draft.
        const posted = [...document.querySelectorAll('article.message-row.self[data-message-id] .message-text')].some(el =>
          visible(el) && el.innerText.includes(marker));
        return posted && next && !next.box.innerText.trim();
      }, 12000);
      if (confirmed) state = 'sent_to_dot';
    } catch (_) {
      state = clicked ? 'delivery_unknown' : 'browser_blocked';
    } finally {
      if (task) {
        // Retrying an acknowledgement is safe; the message itself is never retried.
        for (let n = 0; n < 3; n++) {
          try {const ack = await call('ack', {id: task.id, status: state}); if (ack?.ok) break;} catch (_) {}
          await pause(1000);
        }
        const box = controls()?.box;
        if (box && document.activeElement === box && !document.hasFocus()) box.blur();
      }
      busy = false;
    }
  }
  setInterval(tick, 4000);
  chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
    if (message.type !== 'dot-queue-tick') return;
    void tick();
    sendResponse({ok: true});
  });
})();
