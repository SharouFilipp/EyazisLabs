import re
from dataclasses import dataclass, field

from .stress import morph

SPEECH_VERBS = {
    'сказать', 'говорить', 'ответить', 'отвечать', 'спросить', 'спрашивать', 'крикнуть', 'кричать',
    'воскликнуть', 'восклицать', 'прошептать', 'шептать', 'зашептать', 'произнести', 'заметить', 'добавить',
    'продолжить', 'продолжать', 'пробормотать', 'бормотать', 'буркнуть', 'вздохнуть', 'засмеяться',
    'рассмеяться', 'улыбнуться', 'усмехнуться', 'поинтересоваться', 'возразить', 'перебить', 'подумать',
    'сообщить', 'объяснить', 'позвать', 'проговорить', 'протянуть', 'отозваться', 'согласиться', 'предложить',
    'попросить', 'просить', 'приказать', 'рявкнуть', 'всхлипнуть', 'простонать', 'пропищать', 'выдохнуть',
    'обрадоваться', 'удивиться', 'закричать', 'заорать', 'промолвить', 'молвить', 'пошутить', 'признаться',
    'напомнить', 'повторить', 'подтвердить', 'вскрикнуть', 'спохватиться', 'сострить', 'вмешаться',
    'объявить', 'начать', 'перебивать', 'шепнуть', 'взмолиться', 'возмутиться', 'фыркнуть', 'хмыкнуть',
}
MANNER = {
    'whisper': {'прошептать', 'шептать', 'зашептать', 'шепнуть'},
    'loud': {'крикнуть', 'кричать', 'воскликнуть', 'закричать', 'заорать', 'рявкнуть', 'вскрикнуть',
             'восклицать', 'возмутиться'},
    'soft': {'пробормотать', 'бормотать', 'буркнуть', 'вздохнуть', 'простонать', 'всхлипнуть', 'выдохнуть',
             'протянуть'},
    'bright': {'засмеяться', 'рассмеяться', 'улыбнуться', 'усмехнуться', 'обрадоваться', 'пошутить',
               'сострить', 'хмыкнуть', 'фыркнуть'},
}
DASH = r'[—–]'


@dataclass
class Segment:
    text: str
    role: str = 'narrator'
    speaker: str = 'автор'
    gender: str = ''
    manner: str = 'normal'
    poem: bool = False
    voice_variant: int = 0


@dataclass
class _Ctx:
    characters: dict = field(default_factory=dict)
    last: list = field(default_factory=list)
    mentioned: list = field(default_factory=list)


def is_poem(text: str) -> bool:
    lines = [l.strip() for l in text.strip().split('\n') if l.strip()]
    if len(lines) < 4:
        return False
    short = sum(len(l) < 60 for l in lines) / len(lines)
    caps = sum(l[0].isupper() or l[0] in '—–«' for l in lines) / len(lines)
    return short > 0.8 and caps > 0.8 and max(len(l) for l in lines) < 90


def _attribution(part: str):
    words = re.findall(r'[А-Яа-яЁё]+', part)
    verb, gender, manner = None, '', 'normal'
    for w in words[:6]:
        for p in morph.parse(w.lower())[:2]:
            if p.tag.POS == 'VERB' and p.normal_form in SPEECH_VERBS:
                verb = p.normal_form
                gender = 'femn' if 'femn' in p.tag else ('masc' if 'masc' in p.tag else '')
                break
            if p.tag.POS == 'VERB' and p.normal_form.removesuffix('ся') in SPEECH_VERBS:
                verb = p.normal_form.removesuffix('ся')
                gender = 'femn' if 'femn' in p.tag else ('masc' if 'masc' in p.tag else '')
                break
        if verb:
            break
    if not verb:
        return None
    for m, vs in MANNER.items():
        if verb in vs:
            manner = m
    speaker = None
    for w in words[:8]:
        lw = w.lower()
        if lw in ('он', 'она'):
            speaker = lw
            gender = gender or ('femn' if lw == 'она' else 'masc')
            break
        for p in morph.parse(lw)[:2]:
            if p.tag.POS == 'NOUN' and 'nomn' in p.tag and ('anim' in p.tag or 'Name' in p.tag):
                speaker = w[0].upper() + w[1:] if 'Name' in p.tag or 'Surn' in p.tag else p.normal_form
                if not gender and p.tag.gender in ('masc', 'femn'):
                    gender = p.tag.gender
                break
        if speaker:
            break
    return verb, speaker, gender, manner


def _mentions(par: str, ctx: _Ctx):
    for w in re.findall(r'[А-Яа-яЁё]+', par):
        for p in morph.parse(w.lower())[:1]:
            if p.tag.POS == 'NOUN' and 'nomn' in p.tag and 'anim' in p.tag and p.tag.gender in ('masc', 'femn'):
                name = w if ('Name' in p.tag or 'Surn' in p.tag) else p.normal_form
                if name not in ctx.characters:
                    same = sum(1 for g, _ in ctx.characters.values() if g == p.tag.gender)
                    ctx.characters[name] = (p.tag.gender, same)
                ctx.mentioned.append(name)


def _speaker(ctx: _Ctx, name, gender):
    if name in ('он', 'она'):
        for prev in reversed(ctx.mentioned + ctx.last[-1:]):
            if ctx.characters.get(prev, ('',))[0] == gender:
                return prev
        name = 'незнакомка' if gender == 'femn' else 'незнакомец'
    if name not in ctx.characters:
        same = sum(1 for g, _ in ctx.characters.values() if g == gender)
        ctx.characters[name] = (gender, same)
    return name


def _dialogue(par: str, ctx: _Ctx) -> list[Segment]:
    body = re.sub(r'^\s*' + DASH + r'\s*', '', par)
    parts = re.split(r'\s' + DASH + r'\s', body)
    replicas, authors = [parts[0]], []
    i = 1
    while i < len(parts):
        att = _attribution(parts[i])
        if att:
            authors.append((parts[i], att))
            replicas.append(parts[i + 1] if i + 1 < len(parts) else '')
            i += 2
        else:
            replicas[-1] += ' — ' + parts[i]
            i += 1
    att = authors[0][1] if authors else None
    if att and att[1]:
        who = _speaker(ctx, att[1], att[2])
    elif att:
        who = _speaker(ctx, 'он' if att[2] != 'femn' else 'она', att[2] or 'masc')
    else:
        who = ctx.last[-2] if len(ctx.last) >= 2 else (ctx.last[-1] if ctx.last else _speaker(ctx, 'собеседник', 'masc'))
    gender, variant = ctx.characters.get(who, ('masc', 0))
    manner = att[3] if att else 'normal'
    ctx.last.append(who)
    ctx.mentioned.append(who)
    out = []
    for k, rep in enumerate(replicas):
        rep = rep.strip()
        if rep:
            out.append(Segment(rep, 'character', who, gender, manner, voice_variant=variant))
        if k < len(authors):
            out.append(Segment(authors[k][0].strip().rstrip(' —'), 'narrator'))
    return out


def _quotes(par: str, ctx: _Ctx) -> list[Segment]:
    out = []
    pos = 0
    for m in re.finditer(r':\s*«([^»]+)»', par):
        before = par[pos:m.start() + 1]
        att = _attribution(before[-80:])
        if not att:
            continue
        out.append(Segment(before.strip(), 'narrator'))
        who = _speaker(ctx, att[1] or ('она' if att[2] == 'femn' else 'он'), att[2] or 'masc')
        g, v = ctx.characters.get(who, ('masc', 0))
        ctx.last.append(who)
        out.append(Segment(m.group(1).strip(), 'character', who, g, att[3], voice_variant=v))
        pos = m.end()
    rest = par[pos:].strip()
    if rest:
        out.append(Segment(rest, 'narrator'))
    return out


def segment(text: str) -> list[Segment]:
    ctx = _Ctx()
    out: list[Segment] = []
    blocks = re.split(r'\n\s*\n', text.strip())
    if is_poem(text):
        body = [b for b in blocks if not re.search(r'\d{4}\s*$', b.strip()) or len(b.split('\n')) > 2]
        sign = [b for b in blocks if b not in body]
        out.append(Segment('\n\n'.join(body), poem=True))
        out += [Segment(s) for s in sign]
        return out
    for block in blocks:
        for par in block.split('\n'):
            par = par.strip()
            if not par:
                continue
            if re.match(r'^' + DASH + r'\s', par):
                out += _dialogue(par, ctx)
            elif '«' in par and ':' in par:
                out += _quotes(par, ctx)
            else:
                _mentions(par, ctx)
                out.append(Segment(par))
    merged: list[Segment] = []
    for s in out:
        if merged and s.role == 'narrator' == merged[-1].role and not s.poem and not merged[-1].poem:
            merged[-1].text += '\n' + s.text
        else:
            merged.append(s)
    return merged
