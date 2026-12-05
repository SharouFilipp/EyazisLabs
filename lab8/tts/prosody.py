import re
from dataclasses import dataclass, field

import numpy as np

from .g2p import transcribe
from .phones import Phone, MANNER, is_vowel
from .stress import morph

BASE_DUR = {'a': 85, 'o': 85, 'e': 80, 'u': 75, 'i': 70, 'y': 75, '@': 50,
            'stop': 75, 'fric': 95, 'affr': 105, 'nasal': 65, 'liquid': 60, 'trill': 60, 'glide': 50}
SPECIAL_DUR = {'sch': 140, 'v': 60, "v'": 60, 'z': 80, "z'": 80, 'zh': 85, 'x': 85, "x'": 85}
PAUSES = {',': 170, ';': 300, ':': 260, '—': 220, '–': 220, '(': 180, ')': 180, '«': 120, '»': 150, '"': 120,
          '.': 450, '?': 450, '!': 450, '…': 600, 'line': 380, 'stanza': 750, 'para': 700}
QUESTION_WORDS = {'кто', 'что', 'где', 'когда', 'почему', 'зачем', 'как', 'какой', 'какая', 'какое', 'какие',
                  'каком', 'какую', 'каких', 'чей', 'чья', 'чьё', 'чьи', 'сколько', 'куда', 'откуда', 'отчего',
                  'каков', 'какова', 'каковы', 'кого', 'кому', 'кем', 'чем', 'чего', 'чему', 'ком', 'чём', 'разве'}
FUNCTION_POS = {'PREP', 'CONJ', 'PRCL', 'INTJ'}


@dataclass
class ProsodyParams:
    tempo: float = 1.0
    f0_base: float = 110.0
    pitch_shift: float = 0.0
    range_scale: float = 1.0
    pause_scale: float = 1.0
    poem: bool = False
    speaker_dur: dict | None = None


@dataclass
class Word:
    text: str
    start: float
    end: float
    sentence: int


@dataclass
class Utterance:
    phones: list[Phone] = field(default_factory=list)
    f0_t: list[float] = field(default_factory=list)
    f0_v: list[float] = field(default_factory=list)
    words: list[Word] = field(default_factory=list)
    syntagmas: list[dict] = field(default_factory=list)

    @property
    def duration(self) -> float:
        return sum(p.dur for p in self.phones)

    def f0_at(self, t_ms):
        if not self.f0_t:
            return np.full(np.shape(t_ms), 110.0)
        return np.exp(np.interp(t_ms, self.f0_t, np.log(self.f0_v)))

    def boundaries(self):
        return np.concatenate([[0.0], np.cumsum([p.dur for p in self.phones])])


TOKEN_RE = re.compile(r"[А-Яа-яЁёA-Za-ź+]+(?:-[А-Яа-яЁё́+]+)*|\.\.\.|[.,!?;:…—–()«»\"\n]")


def split_syntagmas(text: str, poem: bool = False):
    tokens = TOKEN_RE.findall(text.replace('...', '…'))
    sentences, synt, words = [], [], []

    def close(mark):
        nonlocal words, synt
        if words:
            synt.append((words, mark))
            words = []
        elif synt and mark in PAUSES and PAUSES[mark] > PAUSES.get(synt[-1][1], 0):
            synt[-1] = (synt[-1][0], mark)

    def end_sentence():
        nonlocal synt
        if synt:
            sentences.append(synt)
            synt = []

    prev_nl = False
    for tok in tokens:
        if tok == '\n':
            if poem:
                close('stanza' if prev_nl else 'line')
                if prev_nl:
                    end_sentence()
            elif prev_nl:
                close('para')
                end_sentence()
            prev_nl = True
            continue
        prev_nl = False
        if tok in '.!?…':
            close(tok)
            end_sentence()
        elif tok in PAUSES:
            close(tok)
        else:
            words.append(tok)
    close('.')
    end_sentence()
    return sentences


def _phone_dur(p: Phone, speaker: dict | None = None) -> float:
    if is_vowel(p.label):
        d = BASE_DUR[p.label]
    else:
        d = SPECIAL_DUR.get(p.label, BASE_DUR.get(MANNER.get(p.label, 'stop'), 70))
    if speaker and speaker.get(p.label):
        d = (d * speaker[p.label]) ** 0.5
    return d * 1.45 if is_vowel(p.label) and p.stressed else d


def _sentence_type(sent) -> str:
    marks = [m for _, m in sent]
    for m in reversed(marks):
        if m in ('.', '?', '!', '…'):
            return m
    return '.'


def _content(word: str) -> bool:
    p = morph.parse(word.lower().replace('+', '').replace('́', ''))[0]
    return p.tag.POS not in FUNCTION_POS and p.tag.POS != 'NPRO'


def build(text: str, prm: ProsodyParams | None = None) -> Utterance:
    prm = prm or ProsodyParams()
    utt = Utterance()
    base = prm.f0_base * 2 ** (prm.pitch_shift / 12)
    t = 0.0
    lead = Phone('_', dur=120 / prm.tempo)
    utt.phones.append(lead)
    t += lead.dur
    f0_pts: list[tuple[float, float]] = [(0.0, base)]
    sentences = split_syntagmas(text, prm.poem)
    for si, sent in enumerate(sentences):
        stype = _sentence_type(sent)
        n_syn = len(sent)
        for ki, (words, mark) in enumerate(sent):
            last_in_sentence = ki == n_syn - 1
            phs = transcribe(words)
            if not phs:
                continue
            vowel_ix = [i for i, p in enumerate(phs) if is_vowel(p.label)]
            final_syl_start = vowel_ix[-1] if vowel_ix else len(phs)
            for i, p in enumerate(phs):
                d = _phone_dur(p, prm.speaker_dur)
                if not is_vowel(p.label):
                    neighbours = [phs[j].label for j in (i - 1, i + 1) if 0 <= j < len(phs)]
                    if any(not is_vowel(x) for x in neighbours):
                        d *= 0.85
                if i >= final_syl_start:
                    d *= 1.5 if last_in_sentence else 1.3
                p.dur = d / prm.tempo
            if not last_in_sentence and mark not in ('.', '?', '!', '…'):
                ik = 'ИК-3н' if mark != 'line' or ki < n_syn - 1 else 'ИК-1'
            elif stype == '?':
                ik = 'ИК-2' if any(w.lower() in QUESTION_WORDS for w in words[:2]) else 'ИК-3'
            elif stype == '!':
                ik = 'ИК-5'
            elif stype == '…':
                ik = 'ИК-1м'
            else:
                ik = 'ИК-1'
            stressed = [i for i in vowel_ix if phs[i].stressed]
            if not stressed:
                stressed = vowel_ix[-1:] if vowel_ix else []
            content_stressed = [i for i in stressed if _content(words[phs[i].word])] or stressed
            if ik == 'ИК-2':
                q = next((k for k, w in enumerate(words[:2]) if w.lower() in QUESTION_WORDS), 0)
                center = next((i for i in stressed if phs[i].word == q), stressed[0] if stressed else None)
            elif ik == 'ИК-3':
                li = next((k for k, w in enumerate(words) if w.lower() in ('ли', 'ль')), None)
                if li:
                    center = next((i for i in stressed if phs[i].word == li - 1), None)
                else:
                    verbs = [i for i in content_stressed
                             if morph.parse(words[phs[i].word].lower())[0].tag.POS in ('VERB', 'INFN', 'PRED')]
                    center = verbs[0] if verbs else (content_stressed[-1] if content_stressed else None)
            elif ik == 'ИК-5':
                center = content_stressed[0] if content_stressed else None
            else:
                center = content_stressed[-1] if content_stressed else None
            t0 = t
            starts = np.concatenate([[0.0], np.cumsum([p.dur for p in phs])]) + t0
            t_end = starts[-1]
            R = prm.range_scale

            def at(rel):
                return 1.06 - 0.12 * rel

            def pt(time, k):
                f0_pts.append((float(time), float(base * k)))

            span = max(t_end - t0, 1.0)
            pt(t0, at(0) * (1.03 if ki == 0 else 1.0))
            for i in stressed:
                vs, ve = starts[i], starts[i + 1]
                rel = (vs - t0) / span
                if i == center:
                    if ik in ('ИК-1', 'ИК-1м'):
                        drop = 0.10 if ik == 'ИК-1м' else 0.20
                        pt(vs, at(rel) * (1 + 0.08 * R))
                        pt(ve, at(rel) * (1 - drop * R))
                    elif ik == 'ИК-2':
                        pt(vs, at(rel) * (1 + 0.30 * R))
                        pt(ve, at(rel) * (1 + 0.05 * R))
                    elif ik == 'ИК-3':
                        pt(vs, at(rel) * (1 - 0.03 * R))
                        pt(vs + 0.7 * (ve - vs), at(rel) * (1 + 0.40 * R))
                        pt(ve, at(rel) * (1 + 0.30 * R))
                    elif ik == 'ИК-3н':
                        pt(vs, at(rel) * 0.98)
                        pt(ve, at(rel) * (1 + 0.18 * R))
                    elif ik == 'ИК-5':
                        pt(vs, at(rel) * (1 + 0.05 * R))
                        pt(ve, at(rel) * (1 + 0.28 * R))
                elif center is not None and i > center:
                    if ik == 'ИК-5':
                        last = i == stressed[-1]
                        pt(vs, at(rel) * (1 + 0.25 * R))
                        pt(ve, at(rel) * ((1 - 0.18 * R) if last else (1 + 0.22 * R)))
                    elif ik == 'ИК-3н':
                        pt(vs, at(rel) * (1 + 0.15 * R))
                    else:
                        pt((vs + ve) / 2, at(rel) * (1 - (0.20 if ik != 'ИК-1м' else 0.10) * R))
                else:
                    pt(vs, at(rel))
                    pt((vs + ve) / 2, at(rel) * (1 + 0.06 * R))
                    pt(ve, at(rel) * (1 + 0.02 * R))
            if ik == 'ИК-3' and center is not None and center == stressed[-1] and center >= len(phs) - 2:
                pt(t_end, at(1) * (1 + 0.35 * R))
            elif ik == 'ИК-3':
                pt(t_end, at(1) * (1 - 0.10 * R))
            elif ik == 'ИК-3н':
                pt(t_end, at(1) * (1 + 0.14 * R))
            elif ik == 'ИК-5' and center == stressed[-1]:
                pt(t_end, at(1) * (1 - 0.15 * R))
            else:
                pt(t_end, at(1) * (1 - 0.22 * R if ik != 'ИК-1м' else 1 - 0.12 * R))
            for wi, w in enumerate(words):
                idx = [i for i, p in enumerate(phs) if p.word == wi]
                if idx:
                    utt.words.append(Word(w, float(starts[idx[0]]), float(starts[idx[-1] + 1]), si))
            utt.syntagmas.append({'text': ' '.join(words), 'mark': mark, 'ik': ik,
                                  'center': words[phs[center].word] if center is not None else '',
                                  'start': float(t0), 'end': float(t_end)})
            utt.phones += phs
            t = t_end
            pd = PAUSES.get(mark, 150) * prm.pause_scale / prm.tempo
            if not last_in_sentence or si < len(sentences) - 1:
                utt.phones.append(Phone('_', dur=pd))
                t += pd
                f0_pts.append((t, base * at(1)))
    tail = Phone('_', dur=150 / prm.tempo)
    utt.phones.append(tail)
    t += tail.dur
    f0_pts.sort(key=lambda x: x[0])
    f0_pts.append((t, f0_pts[-1][1]))
    f0_pts.sort(key=lambda x: x[0])
    ts, vs = [], []
    for tt, vv in f0_pts:
        if ts and abs(tt - ts[-1]) < 1e-6:
            vs[-1] = vv
        else:
            ts.append(tt)
            vs.append(max(vv, 40.0))
    utt.f0_t, utt.f0_v = ts, vs
    return utt
