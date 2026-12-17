
import glob
import os
import re

from .commands import STOP_RU, morph

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ESSAYS_DIR = os.path.join(ROOT, 'data', 'essays')

_AUTH = re.compile(r'([А-ЯЁ]\.\s*[А-ЯЁ]\.\s*[А-ЯЁ][а-яё-]+)')


def _surname(name: str) -> str:
    word = name.split()[-1]
    try:
        p = morph().parse(word)[0]
        return p.normal_form.capitalize()
    except Exception:
        return word.capitalize()


def _author(text: str) -> str:
    m = _AUTH.search(text)
    if m:
        return _surname(m.group(1))
    for line in text.splitlines():
        if re.search(r'[А-ЯЁ][а-яё-]+', line) and ('роман' in line or 'поэм' in line or 'драм' in line):
            cand = re.findall(r'[А-ЯЁ]\.\s*[А-ЯЁ]\.\s*[А-ЯЁ][а-яё-]+', line)
            if cand:
                return _surname(cand[0])
    return ''


def _sentences(text: str) -> list[str]:
    parts = re.split(r'(?<=[.!?…])\s+', text.replace('\n', ' '))
    return [p.strip() for p in parts if len(p.strip()) > 20]


def summary(paragraphs: list[str], n: int = 3) -> list[str]:
    
    sents = []
    for p in paragraphs:
        sents += _sentences(p)
    if len(sents) <= n:
        return sents
    m = morph()
    freq: dict[str, int] = {}
    lemmas = []
    for s in sents:
        ls = []
        for w in re.findall(r'[а-яё]+', s.lower()):
            if w in STOP_RU or len(w) < 3:
                continue
            try:
                ls.append(m.parse(w)[0].normal_form)
            except Exception:
                pass
        lemmas.append(ls)
        for w in set(ls):
            freq[w] = freq.get(w, 0) + 1
    weights = []
    for s, ls in zip(sents, lemmas):
        weight = sum(freq[w] for w in set(ls)) / max(len(re.findall(r'[а-яё]+', s.lower())), 1) ** 0.5
        weights.append(weight)
    top = sorted(range(len(sents)), key=lambda i: weights[i], reverse=True)[:n]
    return [sents[i] for i in sorted(top)]


def _parse(path: str) -> dict:
    raw = open(path, encoding='utf-8').read().strip()
    lines = raw.splitlines()
    title = ''
    k = 0
    while k < len(lines) and not lines[k].strip():
        k += 1
    if k < len(lines):
        title = lines[k].strip()
        k += 1
    body = '\n'.join(lines[k:]).strip()
    paragraphs = [p.strip().replace('\n', ' ') for p in re.split(r'\n\s*\n', body) if p.strip()]
    if not paragraphs:
        paragraphs = [body] if body else []
    text = '\n\n'.join(paragraphs)
    return {
        'id': os.path.splitext(os.path.basename(path))[0],
        'title': title,
        'author': _author(raw),
        'paragraphs': paragraphs,
        'text': text,
        'words': len(re.findall(r'[\w-]+', text, re.UNICODE)),
        'summary': summary(paragraphs, 3),
    }


def load_all() -> list[dict]:
    out = [_parse(p) for p in sorted(glob.glob(os.path.join(ESSAYS_DIR, '*.txt')))]
    return out


def get(essay_id: str) -> dict | None:
    path = os.path.join(ESSAYS_DIR, os.path.basename(essay_id) + '.txt')
    if not os.path.exists(path):
        return None
    return _parse(path)
