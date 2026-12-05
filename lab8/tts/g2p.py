import re

from . import phones as P
from .phones import Phone
from .stress import word_stress, PROCLITICS, ENCLITICS, STRESSABLE_CLITICS, VOWEL_LETTERS

CONS = {'б': 'b', 'в': 'v', 'г': 'g', 'д': 'd', 'ж': 'zh', 'з': 'z', 'й': 'j', 'к': 'k', 'л': 'l', 'м': 'm',
        'н': 'n', 'п': 'p', 'р': 'r', 'с': 's', 'т': 't', 'ф': 'f', 'х': 'x', 'ц': 'ts', 'ч': 'ch',
        'ш': 'sh', 'щ': 'sch'}
ALWAYS_HARD = {'zh', 'sh', 'ts'}
SOFTENING = set('еёюяиь')
IOTATED = set('еёюя')
VOWEL_CLASS = {'а': 'A', 'я': 'A', 'о': 'O', 'ё': 'O', 'е': 'E', 'э': 'E', 'у': 'U', 'ю': 'U', 'ы': 'Y', 'и': 'I'}

CHN_SHN = {'конечно', 'скучно', 'скучный', 'нарочно', 'яичница', 'скворечник', 'прачечная', 'горчичник',
           'пустячный', 'девичник', 'подсвечник', 'ильинична', 'никитична', 'саввична', 'фоминична'}
OGO_EXCEPT = {'много', 'немного', 'строго', 'дорого', 'недорого', 'убого', 'полого', 'отлого', 'благо',
              'итого', 'немало', 'пирога', 'порога', 'берега', 'стога', 'налога', 'диалога', 'отрога'}
CLUSTERS = [('вств', 'ств'), ('стн', 'сн'), ('здн', 'зн'), ('лнц', 'нц'), ('рдц', 'рц'), ('стл', 'сл'),
            ('ндск', 'нск'), ('нтск', 'нск'), ('стск', 'ск'), ('нтг', 'нг'), ('ндш', 'нш'),
            ('сч', 'щ'), ('зч', 'щ'), ('жч', 'щ'), ('сш', 'ш'), ('зш', 'ш'), ('сж', 'ж'), ('зж', 'ж'),
            ('тц', 'ц'), ('дц', 'ц'), ('тч', 'ч'), ('дч', 'ч'), ('тьс', 'ц')]


def _orth_rewrite(word: str, pos_tags: set) -> str:
    w = word
    bare = w.replace('+', '')
    if re.search(r'ть?ся$', bare):
        w = re.sub(r'ть?ся$', 'ца', w)
    if re.fullmatch(r'(ни|кое-?)?что(бы?)?', bare):
        w = w.replace('ч', 'ш', 1)
    if bare in CHN_SHN:
        w = w.replace('чн', 'шн')
    if bare.startswith('сегодня'):
        w = w.replace('г', 'в', 1)
    if (re.search(r'[ое]\+?го$', w) and bare not in OGO_EXCEPT and len(bare) > 3
            and pos_tags & {'ADJF', 'NPRO', 'PRTF', 'NUMR', 'Apro'}):
        w = re.sub(r'([ое]\+?)го$', r'\1во', w)
    elif bare in ('его', 'того', 'сего', 'него', 'кого', 'чего', 'ничего', 'никого', 'всего', 'какого'):
        w = re.sub(r'([ое]\+?)го$', r'\1во', w)
    if 'гк' in w or 'гч' in w:
        w = w.replace('гк', 'хк').replace('гч', 'хч')
    for a, b in CLUSTERS:
        w = w.replace(a, b)
    w = re.sub(r'([бвгджзклмнпрстфхцчшщ])\1', r'\1', w)
    return w.replace('-', '')


def _letters_to_phones(letters: list[tuple[str, int, bool]]) -> list[Phone]:
    n = len(letters)
    vowel_idx = [i for i, (ch, _, _) in enumerate(letters) if ch in VOWEL_LETTERS]
    stressed_k = next((k for k, i in enumerate(vowel_idx) if letters[i][2]), None)
    out: list[Phone] = []
    for i, (ch, w, st) in enumerate(letters):
        nxt = letters[i + 1][0] if i + 1 < n else ''
        prev = letters[i - 1][0] if i else ''
        if ch in CONS:
            ph = CONS[ch]
            if ph in P.PAIRED and nxt in SOFTENING:
                ph = P.soft(ph)
            out.append(Phone(ph, word=w))
        elif ch in VOWEL_LETTERS:
            if (ch in IOTATED and (i == 0 or prev in VOWEL_LETTERS or prev in 'ьъ')) or (ch == 'и' and prev == 'ь'):
                out.append(Phone('j', word=w))
            k = vowel_idx.index(i)
            last = out[-1].label if out else None
            if last is None or P.is_vowel(last):
                ctx = 'start'
            elif last in ALWAYS_HARD:
                ctx = 'hush'
            elif P.is_soft(last):
                ctx = 'soft'
            else:
                ctx = 'hard'
            if stressed_k is None:
                pos = 'pre1'
            elif k == stressed_k:
                pos = 'stressed'
            elif k == stressed_k - 1:
                pos = 'pre1'
            else:
                pos = 'other'
            final = (k == len(vowel_idx) - 1) and all(c not in VOWEL_LETTERS for c, _, _ in letters[i + 1:])
            out.append(Phone(_vowel(VOWEL_CLASS[ch], ctx, pos, final, ch), stressed=pos == 'stressed', word=w))
    return out


def _vowel(q: str, ctx: str, pos: str, final: bool, letter: str) -> str:
    if q == 'U':
        return 'u'
    if q == 'Y':
        return 'y'
    if q == 'I':
        return 'y' if ctx == 'hush' else 'i'
    if pos == 'stressed':
        return {'A': 'a', 'O': 'o', 'E': 'e'}[q]
    if q in ('A', 'O'):
        if ctx == 'soft':
            return '@' if final else 'i'
        if pos == 'pre1' or ctx == 'start':
            return 'a'
        return '@'
    if ctx == 'hush':
        return 'y' if pos == 'pre1' else '@'
    if ctx == 'start' and letter == 'э':
        return 'i'
    return 'i'


def _assimilate(ph: list[Phone], group_ends: set[int]) -> None:
    n = len(ph)
    for i in range(n - 1, -1, -1):
        cur = ph[i].label
        nxt = ph[i + 1].label if i + 1 < n else '_'
        if cur in P.VOICED_OBSTRUENTS or cur in P.VOICELESS_OBSTRUENTS:
            if nxt in P.VOICELESS_OBSTRUENTS:
                ph[i].label = P.VOICED_TO_VOICELESS.get(cur, cur)
            elif nxt in P.VOICED_OBSTRUENTS and P.hard(nxt) != 'v':
                ph[i].label = P.VOICELESS_TO_VOICED.get(cur, cur)
            elif i in group_ends:
                ph[i].label = P.VOICED_TO_VOICELESS.get(cur, cur)
    for i in range(n - 1):
        cur, nxt = ph[i].label, ph[i + 1].label
        if i in group_ends:
            continue
        if i == 0 or ph[i - 1].word != ph[i].word:
            continue
        if cur in ('s', 'z') and nxt in ("t'", "d'", "s'", "z'", "n'", "l'"):
            ph[i].label = cur + "'"
        elif cur == 'n' and nxt in ('ch', 'sch', "t'", "d'"):
            ph[i].label = "n'"


def transcribe(words: list[str]) -> list[Phone]:
    lw = [w.lower() for w in words]
    stressed = []
    for i, w in enumerate(lw):
        prev = lw[i - 1] if i else None
        nxt = lw[i + 1] if i + 1 < len(lw) else None
        stressed.append(word_stress(w, prev, nxt))
    for i, w in enumerate(lw):
        if w in STRESSABLE_CLITICS and i > 0:
            stressed[i] = (stressed[i][0], None)
    groups: list[list[int]] = []
    pending: list[int] = []
    for i, (w, st) in enumerate(stressed):
        bare = w
        if st is None and bare in ENCLITICS and groups and not pending:
            groups[-1].append(i)
        elif st is None:
            pending.append(i)
        else:
            groups.append(pending + [i])
            pending = []
    if pending:
        if groups and len(pending) == 1 and stressed[pending[0]][0] in ENCLITICS:
            groups[-1] += pending
        else:
            groups.append(pending)
    from .stress import morph
    result: list[Phone] = []
    group_ends: set[int] = set()
    for g in groups:
        letters = []
        for i in g:
            w, st = stressed[i]
            tags = set()
            if len(w) > 3 and w.endswith(('ого', 'его')):
                p = morph.parse(w)[0]
                tags = set(p.tag.grammemes) | {p.tag.POS or ''}
            marked = w
            if st is not None:
                vp = [k for k, ch in enumerate(w) if ch in VOWEL_LETTERS]
                marked = w[:vp[st] + 1] + '+' + w[vp[st] + 1:]
            rw = _orth_rewrite(marked, tags)
            seen_plus = False
            for ch in rw:
                if ch == '+':
                    seen_plus = True
                    letters[-1] = (letters[-1][0], letters[-1][1], True)
                    continue
                letters.append((ch, i, False))
            del seen_plus
        ph = _letters_to_phones(letters)
        if ph:
            result += ph
            group_ends.add(len(result) - 1)
    _assimilate(result, group_ends)
    return result
