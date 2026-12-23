// Shared text -> TTS -> optional avatar output, never routes text back to an LLM.
(() => {
  let current = null, sounding = null;
  const stop = () => current?.abort();
  const localUrl = value => typeof value === 'string' && value.startsWith('/') && !value.startsWith('//');
  async function audioPlayback(url, signal) {
    const audio = new Audio(url);
    await new Promise((resolve, reject) => {
      const finish = error => {
        if (sounding === audio) { sounding = null; globalThis.rolePoseChanged?.(); }
        audio.pause();
        signal.removeEventListener('abort', abort);
        audio.removeEventListener?.('ended', ended);
        audio.removeEventListener?.('error', failed);
        error ? reject(error) : resolve();
      };
      const ended = () => finish(), failed = () => finish(Error('音频播放失败，文字已保留'));
      const abort = () => finish(Error('播报已停止'));
      audio.addEventListener('ended', ended, {once: true});
      audio.addEventListener('error', failed, {once: true});
      signal.addEventListener('abort', abort, {once: true});
      if (signal.aborted) return abort();
      audio.addEventListener('playing', () => { if (!signal.aborted) { sounding = audio; globalThis.rolePoseChanged?.(); } }, {once:true});
      audio.play().catch(() => finish(Error('浏览器未允许自动播放，请点击“播放 / 重播”')));
    });
  }
  async function play(presentation, options = {}) {
    stop();
    const controller = new AbortController(); current = controller;
    const signal = controller.signal, abort = () => controller.abort();
    options.signal?.addEventListener('abort', abort, {once: true});
    if (options.signal?.aborted) abort();
    try {
      if (!localUrl(presentation.mediaUrl) || !Array.isArray(presentation.segments)) throw Error('无效的输出清单');
      if (signal.aborted) throw Error('播报已停止');
      if (presentation.source === 'dot') globalThis.assistantShowExternalReply?.(presentation);
      for (let index = 0; index < presentation.segments.length; index++) {
        if (signal.aborted) throw Error('播报已停止');
        options.onStatus?.(`正在合成回复 ${index + 1}/${presentation.segments.length}……`);
        const response = await fetch(presentation.mediaUrl, {
          method: 'POST', headers: {'Content-Type': 'application/json'}, signal,
          body: JSON.stringify({... (presentation.source === 'dot' ? {segment: index} : {text: presentation.segments[index]}),
            avatar: !globalThis.readRolePose && typeof globalThis.assistantPlayReplyVideo === 'function'})
        });
        if (!response.ok) throw Error('声音暂不可用，文字已保留，可点击重播');
        const media = await response.json();
        if (signal.aborted) throw Error('播报已停止');
        if (!localUrl(media.audioUrl)) throw Error('无效的回复音频');
        options.onStatus?.(`正在播放回复 ${index + 1}/${presentation.segments.length}`);
        if (localUrl(media.videoUrl) && typeof globalThis.assistantPlayReplyVideo === 'function') {
          try {
            await globalThis.assistantPlayReplyVideo(media.videoUrl, signal);
            continue;
          } catch (_) {
            if (signal.aborted) throw Error('播报已停止');
            options.onStatus?.('数字人播放不可用，改为语音播报。');
          }
        }
        await audioPlayback(media.audioUrl, signal);
      }
    } finally {
      options.signal?.removeEventListener('abort', abort);
      if (current === controller) current = null;
    }
  }
  globalThis.assistantReplyOutput = {play, stop, get playingAudio() {return sounding !== null;}, get busy() {return current !== null;}};
  globalThis.addEventListener('assistant:user-input', stop);
})();
