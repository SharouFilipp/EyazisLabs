from dataclasses import dataclass, field

VOWELS = ['a', 'o', 'u', 'i', 'y', 'e', '@']

PAIRED = ['p', 'b', 't', 'd', 'k', 'g', 'f', 'v', 's', 'z', 'm', 'n', 'l', 'r', 'x']
CONSONANTS = (PAIRED + [c + "'" for c in PAIRED]
              + ['j', 'ts', 'ch', 'sh', 'zh', 'sch'])
PAUSE = '_'
ALL = VOWELS + CONSONANTS + [PAUSE]

VOICED_TO_VOICELESS = {'b': 'p', 'd': 't', 'g': 'k', 'z': 's', 'zh': 'sh', 'v': 'f'}
VOICED_TO_VOICELESS.update({k + "'": v + "'" for k, v in VOICED_TO_VOICELESS.items() if k != 'zh'})
VOICELESS_TO_VOICED = {v: k for k, v in VOICED_TO_VOICELESS.items()}

VOICED_OBSTRUENTS = set(VOICED_TO_VOICELESS)
VOICELESS_OBSTRUENTS = set(VOICELESS_TO_VOICED) | {'ts', 'ch', 'x', "x'", 'sch'}
SONORANTS = {'m', "m'", 'n', "n'", 'l', "l'", 'r', "r'", 'j'}

MANNER = {}
for _c in ['p', 't', 'k', 'b', 'd', 'g']:
    MANNER[_c] = MANNER[_c + "'"] = 'stop'
for _c in ['f', 's', 'x', 'v', 'z']:
    MANNER[_c] = MANNER[_c + "'"] = 'fric'
for _c in ['m', 'n']:
    MANNER[_c] = MANNER[_c + "'"] = 'nasal'
MANNER.update({'l': 'liquid', "l'": 'liquid', 'r': 'trill', "r'": 'trill', 'j': 'glide',
               'ts': 'affr', 'ch': 'affr', 'sh': 'fric', 'zh': 'fric', 'sch': 'fric', '_': 'pause'})
for _v in VOWELS:
    MANNER[_v] = 'vowel'


def is_vowel(p: str) -> bool:
    return p in VOWELS


def is_soft(p: str) -> bool:
    return p.endswith("'") or p in ('ch', 'sch', 'j')


def hard(p: str) -> str:
    return p[:-1] if p.endswith("'") else p


def soft(p: str) -> str:
    return p + "'" if p in PAIRED else p


def voiced(p: str) -> bool:
    return p in VOICED_OBSTRUENTS or p in SONORANTS or is_vowel(p)


@dataclass
class Phone:
    label: str
    stressed: bool = False
    word: int = -1
    dur: float = 0.0
    f0: list = field(default_factory=list)

    def __repr__(self):
        return self.label + ('ˈ' if self.stressed else '')


READABLE = {'a': 'а', 'o': 'о', 'u': 'у', 'i': 'и', 'y': 'ы', 'e': 'э', '@': 'ъ',
            'p': 'п', 'b': 'б', 't': 'т', 'd': 'д', 'k': 'к', 'g': 'г', 'f': 'ф', 'v': 'в',
            's': 'с', 'z': 'з', 'm': 'м', 'n': 'н', 'l': 'л', 'r': 'р', 'x': 'х',
            'j': 'й', 'ts': 'ц', 'ch': "ч'", 'sh': 'ш', 'zh': 'ж', 'sch': "щ'", '_': '|'}


def readable(phones) -> str:
    out = []
    for p in phones:
        base = READABLE.get(hard(p.label), p.label)
        if p.label.endswith("'"):
            base += "'"
        if p.stressed:
            base += '́'
        out.append(base)
    return ''.join(out)
