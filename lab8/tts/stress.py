import ctypes
import functools
import re
import threading

import pymorphy3

VOWEL_LETTERS = 'аеёиоуыэюя'
ACUTE = '́'

PROCLITICS = {'в', 'во', 'на', 'по', 'за', 'из', 'изо', 'от', 'ото', 'до', 'под', 'подо', 'над', 'надо',
              'при', 'про', 'без', 'безо', 'для', 'у', 'к', 'ко', 'с', 'со', 'о', 'об', 'обо', 'не',
              'ни', 'и', 'а', 'но', 'да', 'что', 'чтоб', 'чтобы', 'как', 'же', 'ли', 'бы', 'б', 'ль', 'ж'}
ENCLITICS = {'же', 'ж', 'ли', 'ль', 'бы', 'б', 'то', 'ка', 'таки'}
STRESSABLE_CLITICS = {'что', 'как'}

morph = pymorphy3.MorphAnalyzer()
_lock = threading.Lock()


def vowel_positions(word: str) -> list[int]:
    return [i for i, ch in enumerate(word) if ch in VOWEL_LETTERS]


class EspeakDict:

    IPA_VOWELS = set('aɑoɔuiɪeɛyɨʌəɐɵæʊ')

    def __init__(self):
        self.lib = None
        try:
            import espeakng_loader
            lib = ctypes.CDLL(espeakng_loader.get_library_path())
            lib.espeak_Initialize.restype = ctypes.c_int
            if lib.espeak_Initialize(1, 0, espeakng_loader.get_data_path().encode(), 0) <= 0:
                return
            lib.espeak_SetVoiceByName(b'ru')
            lib.espeak_TextToPhonemes.restype = ctypes.c_char_p
            lib.espeak_TextToPhonemes.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_int, ctypes.c_int]
            self.lib = lib
        except OSError:
            self.lib = None

    @functools.lru_cache(maxsize=200_000)
    def stress_index(self, word: str):
        if self.lib is None:
            return None
        with _lock:
            buf = ctypes.create_string_buffer(word.encode('utf-8'))
            ptr = ctypes.c_void_p(ctypes.addressof(buf))
            res = self.lib.espeak_TextToPhonemes(ctypes.byref(ptr), 1, 2)
        ipa = res.decode('utf-8') if res else ''
        mark = ipa.find('ˈ')
        if mark < 0:
            return None
        return sum(1 for ch in ipa[:mark] if ch in self.IPA_VOWELS)


espeak = EspeakDict()

CASE_HOMOGRAPHS = {
    'слова': (0, 1), 'руки': (1, 0), 'ноги': (1, 0), 'горы': (1, 0), 'стены': (1, 0),
    'зимы': (1, 0), 'воды': (1, 0), 'головы': (2, 0), 'дома': (0, 1), 'леса': (0, 1),
    'города': (0, 2), 'берега': (0, 2), 'глаза': (0, 1), 'голоса': (0, 2), 'края': (0, 1),
    'части': (0, 1), 'души': (1, 0), 'реки': (1, 0), 'земли': (1, 0), 'звезды': (1, 0),
    'вечера': (0, 2), 'облака': (0, 2), 'острова': (0, 2), 'учителя': (0, 2), 'доктора': (0, 2),
}


def _load_user_dict():
    import os
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'data', 'stress_dict.txt')
    out = {}
    if os.path.exists(path):
        for line in open(path, encoding='utf-8'):
            w = line.strip().lower()
            if w and not w.startswith('#') and '+' in w:
                out[w.replace('+', '')] = sum(1 for ch in w[:w.index('+')] if ch in VOWEL_LETTERS) - 1
    return out


USER_DICT = _load_user_dict()
GEN_SG_TRIGGERS = {'без', 'ни', 'из', 'у', 'для', 'от', 'до', 'около', 'возле', 'кроме', 'среди', 'два', 'три',
                   'четыре', 'оба', 'обе', 'нет', 'полтора', 'вокруг', 'после', 'против', 'мимо'}
VSYO_NEXT = {'это', 'равно', 'ещё', 'еще', 'время', 'же', 'таки', 'то', 'что', 'остальное', 'было', 'будет',
             'стало', 'кончено', 'понятно', 'ясно', 'хорошо', 'плохо', 'больше', 'меньше', 'сильнее', 'чаще',
             'реже', 'лучше', 'хуже', 'дальше', 'выше', 'ниже', 'сильней', 'тише', 'громче'}


def _vse(prev: str | None, nxt: str | None) -> int | None:
    if nxt is None:
        return 1
    if nxt in VSYO_NEXT:
        return 1
    p = morph.parse(nxt)[0]
    if {'COMP'} & set(p.tag.grammemes) or 'Cmp2' in p.tag:
        return 1
    if p.tag.POS in ('VERB',) and 'sing' in p.tag and ('neut' in p.tag or '3per' in p.tag):
        return 1
    if p.tag.POS in ('VERB', 'INFN') and 'plur' in p.tag:
        return None
    if p.tag.POS in ('NOUN', 'ADJF', 'NPRO', 'PRTF') and 'plur' in p.tag:
        return None
    return None


def word_stress(word: str, prev: str | None = None, nxt: str | None = None) -> tuple[str, int | None]:
    w = word.lower()
    if '+' in w or ACUTE in w:
        mark = w.find('+') if '+' in w else w.find(ACUTE)
        clean = w.replace('+', '').replace(ACUTE, '')
        before = sum(1 for ch in w[:mark] if ch in VOWEL_LETTERS)
        return clean, max(before - 1, 0)
    vows = vowel_positions(w)
    if not vows:
        return w, None
    if 'ё' in w:
        return w, vows.index(w.index('ё'))
    if w in PROCLITICS and w not in STRESSABLE_CLITICS:
        return w, None
    if w in ENCLITICS:
        return w, None
    if w == 'все':
        if _vse(prev, nxt):
            return 'всё', 0
        return w, 0
    if w in USER_DICT:
        return w, USER_DICT[w]
    if w in CASE_HOMOGRAPHS:
        gen_sg, pl = CASE_HOMOGRAPHS[w]
        return w, gen_sg if prev in GEN_SG_TRIGGERS else pl
    parses = morph.parse(w)
    prev_loc = prev in ('в', 'во', 'на') or (
        prev and any(p.tag.POS in ('ADJF', 'PRTF', 'NUMR') and 'loct' in p.tag for p in morph.parse(prev)[:2]))
    if prev_loc and w.endswith(('у', 'ю')) and any('loc2' in p.tag for p in parses):
        return w, len(vows) - 1
    if parses and 'ё' in parses[0].word and len(parses[0].word) == len(w) and parses[0].score > 0.3:
        w2 = parses[0].word
        return w2, vowel_positions(w2).index(w2.index('ё'))
    if len(vows) == 1:
        return w, 0
    idx = espeak.stress_index(w)
    if idx is not None and idx < len(vows):
        return w, idx
    return w, max(len(vows) - 2, 0)
