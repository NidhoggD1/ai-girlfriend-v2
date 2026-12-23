"""Sentence splitting that never downloads data at runtime."""

from nltk.tokenize import PunktSentenceTokenizer
import re


_TOKENIZER = PunktSentenceTokenizer()


def sent_tokenize(text: str) -> list[str]:
    """Split streaming text without depending on a user NLTK cache."""

    # Punkt's English boundary rules do not recognize Chinese punctuation without
    # spaces. Keep the final unfinished sentence for the caller's streaming buffer.
    parts = re.findall(r'.+?(?:[。！？；]+[”’」』]*|$)', text, flags=re.S)
    result = []
    for part in parts:
        result.extend(_TOKENIZER.tokenize(part))
    return result


def take_ready_speech(text: str, *, first: bool = False) -> tuple[list[str], str]:
    """Complete clauses only. Do not wait for a token from the next Chinese sentence."""
    sentences=sent_tokenize(text)
    if not sentences:return [],text
    ready=sentences[:-1];tail=sentences[-1]
    if re.search(r'[。！？；][”’」』]*$',tail):
        ready.append(tail);tail=''
    chunks=[];short=''
    for sentence in ready:
        short+=sentence
        if len(short.strip())>=8:
            chunks.append(short);short=''
    tail=short+tail
    # For a long unfinished sentence, an actual comma/colon is a safe early
    # phrase boundary. Never slice a token count through a word or negation.
    threshold=18 if first and not chunks else 48
    while True:
        cut=next((m.end() for m in re.finditer(r'[，,：:]',tail) if m.end()>=threshold),None)
        if cut is None:break
        chunks.append(tail[:cut]);tail=tail[cut:];threshold=48
    return chunks,tail
