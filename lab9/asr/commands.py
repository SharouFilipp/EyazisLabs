
import difflib
import json
import os
import re
from dataclasses import dataclass, field

from .decoder import Phrase
from .lab8_bridge import normalize, transcribe

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMANDS_FILE = os.path.join(ROOT, 'data', 'commands.json')

STOP_RU = {'и', 'в', 'во', 'на', 'с', 'со', 'к', 'ко', 'по', 'о', 'об', 'от', 'до', 'за', 'из', 'у',
           'не', 'что', 'как', 'это', 'про', 'мне', 'ты', 'вы', 'мы', 'а', 'но', 'или', 'же', 'бы',
           'для', 'при', 'над', 'под', 'без', 'через', 'ли', 'то', 'все', 'всё'}

_morph = None


def morph():
    global _morph
    if _morph is None:
        import pymorphy3
        _morph = pymorphy3.MorphAnalyzer()
    return _morph


@dataclass
class Command:
    id: str
    action: str
    param: str | None
    ru: list[str]
    en: list[str] = field(default_factory=list)


def load_commands(path: str = COMMANDS_FILE) -> list[Command]:
    data = json.load(open(path, encoding='utf-8'))
    out = []
    for c in data['commands']:
        out.append(Command(c['id'], c['action'], c.get('param'), list(c.get('ru', []))))
    return out


def save_commands(commands: list[Command], path: str = COMMANDS_FILE):
    data = {'version': 1,
            'commands': [{'id': c.id, 'action': c.action, 'param': c.param, 'ru': c.ru}
                         for c in commands]}
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _words(text: str) -> list[str]:
    text = normalize(text)
    return re.findall(r'[а-яё]+', text.lower())


def phrase_phones(text: str) -> list[str]:
    
    words = _words(text)
    if not words:
        return []
    try:
        return [p.label for p in transcribe(words) if p.label != '_']
    except Exception:
        return []


def to_phrases(commands: list[Command], lang: str = 'ru') -> list[Phrase]:
    out = []
    for c in commands:
        for text in c.ru:
            phones = phrase_phones(text)
            if phones:
                out.append(Phrase(c.id, text, phones))
    return out


def command_phrases(commands: list[Command], lang: str = 'ru') -> list[tuple[Command, str]]:
    return [(c, t) for c in commands for t in c.ru]


def _lemmas(text: str) -> list[str]:
    words = _words(text)
    out = []
    m = morph()
    for w in words:
        if w in STOP_RU:
            continue
        out.append(m.parse(w)[0].normal_form)
    return out or words


def _dice(a: list[str], b: list[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return 2 * len(sa & sb) / (len(sa) + len(sb))


def _chars(text: str) -> str:
    return ' '.join(_lemmas(text))


def similarity(text: str, phrase: str) -> float:
    lem_a, lem_b = _lemmas(text), _lemmas(phrase)
    dice = _dice(lem_a, lem_b)
    ca, cb = _chars(text), _chars(phrase)
    char = difflib.SequenceMatcher(None, ca, cb).ratio()
    return 0.7 * dice + 0.3 * char


def match_text(text: str, commands: list[Command], lang: str = 'ru',
               threshold: float = 0.55):
    
    if not text.strip():
        return None, 0.0, ''
    best = (None, 0.0, '')
    for c in commands:
        for phrase in c.ru:
            s = similarity(text, phrase)
            if s > best[1]:
                best = (c, s, phrase)
    if best[1] < threshold:
        return None, best[1], best[2]
    return best
