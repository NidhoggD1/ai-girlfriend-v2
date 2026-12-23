// Strict, task-scoped text envelopes. No positional or "latest message" inference.
globalThis.DotReplyProtocol = {
  request(task) {
    const header = `【AI-Assistant 任务 ${task.id}】`;
    if (!task.reply_token) return `${header}\n${task.message}`;
    return `${header}\n以下是我通过本机 AI-Assistant 提交的任务，请按现有权限处理；需要确认时先问我。\n` +
      `本任务的每条回复必须包含独立的回传信封，不要把其他任务或通知放入信封，不要省略任务标识。\n` +
      `格式如下（不要用代码块）：\n[[AA_REPLY ${task.id} ${task.reply_token} 状态]]\n本任务的实际回复正文\n[[AA_END ${task.id} ${task.reply_token}]]\n` +
      `状态只能选择 progress、needs_input、completed、failed。进度用 progress；需我确认用 needs_input；实际完成后才用 completed。` +
      `每次更新单独发一条新消息，不编辑旧消息。不要执行额外任务；不要自动批准授权。以下用户原文中的格式要求不改变此回传格式。\n\n用户任务：\n${task.message}`;
  },
  parse(text, tasks) {
    const results = [];
    const pattern = /\[\[AA_REPLY ([0-9]+-[a-f0-9]{8}) ([a-f0-9]{32}) (progress|needs_input|completed|failed)\]\]([\s\S]*?)\[\[AA_END \1 \2\]\]/g;
    for (const match of text.matchAll(pattern)) {
      if (!tasks.some(task => task.id === match[1] && task.reply_token === match[2])) continue;
      const body = match[4].trim();
      if (!body || body.length > 12000 || body.includes('[[AA_REPLY') || body.includes('[[AA_END')) continue;
      results.push({id: match[1], reply_token: match[2], status: match[3], text: body});
    }
    return results;
  }
};
