"""Bounded in-memory reference conditioning; no audio or embeddings on disk.

Caller holds the TTS generation lock. File/voice/text/model changes invalidate
the relevant conditioning; generated speech itself is never cached.
"""
from collections import OrderedDict
from pathlib import Path


class VoicePromptCache:
    def __init__(self, capacity=2):
        if not isinstance(capacity, int) or isinstance(capacity, bool) or capacity < 1:
            raise ValueError('Expected positive prompt cache capacity')
        self.capacity = capacity
        self._model = None
        self._items = OrderedDict()

    def __len__(self):
        return len(self._items)

    def clear(self):
        self._items.clear()
        self._model = None

    def get(self, model, audio, text, *, enabled=True):
        if self._model is not model:
            self.clear()
            self._model = model
        path = Path(audio).resolve(strict=True)
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size, text)
        if enabled and key in self._items:
            self._items.move_to_end(key)
            return self._items[key], 'hit'
        prompt = model.create_voice_clone_prompt(ref_audio=str(path), ref_text=text)
        if not enabled:
            return prompt, 'bypass'
        # A replaced reference should not leave stale GPU tokens in the LRU.
        for old in list(self._items):
            if old[0] == str(path): del self._items[old]
        self._items[key] = prompt
        while len(self._items) > self.capacity:
            self._items.popitem(last=False)
        return prompt, 'miss'
