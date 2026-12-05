import re

import pymorphy3

morph = pymorphy3.MorphAnalyzer()

UNITS = ['ноль', 'один', 'два', 'три', 'четыре', 'пять', 'шесть', 'семь', 'восемь', 'девять']
TEENS = ['десять', 'одиннадцать', 'двенадцать', 'тринадцать', 'четырнадцать', 'пятнадцать',
         'шестнадцать', 'семнадцать', 'восемнадцать', 'девятнадцать']
TENS = ['', '', 'двадцать', 'тридцать', 'сорок', 'пятьдесят', 'шестьдесят', 'семьдесят',
        'восемьдесят', 'девяносто']
HUNDREDS = ['', 'сто', 'двести', 'триста', 'четыреста', 'пятьсот', 'шестьсот', 'семьсот',
            'восемьсот', 'девятьсот']
ORD_UNITS = ['нулевой', 'первый', 'второй', 'третий', 'четвёртый', 'пятый', 'шестой', 'седьмой',
             'восьмой', 'девятый']
ORD_TEENS = ['десятый', 'одиннадцатый', 'двенадцатый', 'тринадцатый', 'четырнадцатый', 'пятнадцатый',
             'шестнадцатый', 'семнадцатый', 'восемнадцатый', 'девятнадцатый']
ORD_TENS = ['', '', 'двадцатый', 'тридцатый', 'сороковой', 'пятидесятый', 'шестидесятый',
            'семидесятый', 'восьмидесятый', 'девяностый']
ORD_HUNDREDS = ['', 'сотый', 'двухсотый', 'трёхсотый', 'четырёхсотый', 'пятисотый', 'шестисотый',
                'семисотый', 'восьмисотый', 'девятисотый']
SCALES = [None, ('тысяча', 'тысячи', 'тысяч'), ('миллион', 'миллиона', 'миллионов'),
          ('миллиард', 'миллиарда', 'миллиардов')]
SCALE_FEM = [False, True, False, False]


def _inflect(word: str, grams: set) -> str:
    if not grams:
        return word
    for p in morph.parse(word):
        if p.tag.POS in ('NUMR', 'ADJF', 'NOUN') and p.normal_form == morph.parse(word)[0].normal_form:
            f = p.inflect(grams)
            if f:
                return f.word
    return word


def _triple_words(n: int, fem: bool) -> list[str]:
    words = []
    if n >= 100:
        words.append(HUNDREDS[n // 100])
        n %= 100
    if 10 <= n < 20:
        words.append(TEENS[n - 10])
    else:
        if n >= 20:
            words.append(TENS[n // 10])
            n %= 10
        if n:
            w = UNITS[n]
            if fem and n == 1:
                w = 'одна'
            elif fem and n == 2:
                w = 'две'
            words.append(w)
    return words


def _plural_form(n: int) -> int:
    if n % 10 == 1 and n % 100 != 11:
        return 0
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return 1
    return 2


def cardinal(n: int, case: str = 'nomn', gender: str = 'masc') -> str:
    if n == 0:
        return _inflect('ноль', {case}) if case != 'nomn' else 'ноль'
    if n < 0:
        return 'минус ' + cardinal(-n, case, gender)
    groups = []
    scale = 0
    while n:
        groups.append((scale, n % 1000))
        n //= 1000
        scale += 1
    out = []
    for scale, g in reversed(groups):
        if not g:
            continue
        fem = SCALE_FEM[scale] if scale else gender == 'femn'
        words = _triple_words(g, fem)
        if scale and g == 1:
            words = []
        if words and case not in ('nomn', 'accs') or (case == 'accs' and words[-1] in ('один', 'одна') and gender == 'masc'):
            g_ = 'femn' if fem else ('neut' if gender == 'neut' and not scale else 'masc')
            infl = []
            for w in words:
                grams = {case}
                if w in ('один', 'одна', 'одно', 'два', 'две'):
                    grams |= {g_} if w not in ('два', 'две') else set()
                infl.append(_inflect(w, grams))
            words = infl
        elif words and not scale and gender == 'neut' and words[-1] == 'один':
            words[-1] = 'одно'
        out += words
        if scale:
            forms = SCALES[scale]
            if case in ('nomn', 'accs'):
                out.append(forms[_plural_form(g)])
            else:
                num = 'sing' if _plural_form(g) == 0 else 'plur'
                out.append(_inflect(forms[0], {case, num}))
    return ' '.join(out)


def ordinal(n: int, case: str = 'nomn', gender: str = 'masc', number: str = 'sing') -> str:
    if n == 0:
        last, prefix = 'нулевой', []
    elif n % 1000 == 0:
        scale, m = 0, n
        while m % 1000 == 0:
            m //= 1000
            scale += 1
        head = m % 1000
        root = {1: 'тысячный', 2: 'миллионный', 3: 'миллиардный'}[scale]
        if head == 1:
            last = root
        else:
            last = ''.join(cardinal(head, 'gent').split()).replace('одного', '') + root
        rest = m - head
        prefix = cardinal(rest * 1000 ** scale).split() if rest else []
    else:
        rest, low = divmod(n, 1000)
        prefix = cardinal(rest * 1000).split() if rest else []
        if low % 100 == 0:
            last = ORD_HUNDREDS[low // 100]
        else:
            if low >= 100:
                prefix.append(HUNDREDS[low // 100])
            t = low % 100
            if 10 <= t < 20:
                last = ORD_TEENS[t - 10]
            elif t % 10 == 0:
                last = ORD_TENS[t // 10]
            else:
                if t >= 20:
                    prefix.append(TENS[t // 10])
                last = ORD_UNITS[t % 10]
    grams = {case}
    grams |= {'plur'} if number == 'plur' else {gender, 'sing'}
    if grams != {'nomn', 'masc', 'sing'}:
        p = morph.parse(last)
        p = next((x for x in p if x.tag.POS == 'ADJF'), p[0])
        f = p.inflect(grams)
        last = f.word if f else last
    return ' '.join(prefix + [last])


def roman_to_int(s: str) -> int | None:
    vals = {'I': 1, 'V': 5, 'X': 10, 'L': 50, 'C': 100, 'D': 500, 'M': 1000}
    total, prev = 0, 0
    for ch in reversed(s):
        v = vals[ch]
        total = total - v if v < prev else total + v
        prev = max(prev, v)
    return total if 0 < total < 4000 and _int_to_roman(total) == s else None


def _int_to_roman(n: int) -> str:
    out = ''
    for v, r in [(1000, 'M'), (900, 'CM'), (500, 'D'), (400, 'CD'), (100, 'C'), (90, 'XC'), (50, 'L'),
                 (40, 'XL'), (10, 'X'), (9, 'IX'), (5, 'V'), (4, 'IV'), (1, 'I')]:
        while n >= v:
            out += r
            n -= v
    return out


ABBREV = [
    (r'\bи\s?т\.\s?д\.', 'и так далее'), (r'\bи\s?т\.\s?п\.', 'и тому подобное'),
    (r'\bт\.\s?е\.', 'то есть'), (r'\bт\.\s?к\.', 'так как'), (r'\bт\.\s?н\.', 'так называемый'),
    (r'\bи\s?др\.', 'и другие'), (r'\bи\s?пр\.', 'и прочее'), (r'\bсм\.', 'смотри'),
    (r'\bнапр\.', 'например'), (r'\bстр\.', 'страница'), (r'\bрис\.', 'рисунок'), (r'\bгл\.', 'глава'),
    (r'\bим\.', 'имени'), (r'\bок\.', 'около'), (r'\bприм\.', 'примечание'), (r'\bср\.', 'сравни'),
    (r'\bтыс\.', 'тысяч'), (r'\bмлн\b\.?', 'миллионов'), (r'\bмлрд\b\.?', 'миллиардов'),
    (r'\bруб\.', 'рублей'), (r'\bкоп\.', 'копеек'), (r'\bнач\.', 'начало'), (r'\bкон\.', 'конец'),
]
SYMBOLS = {'&': ' и ', '§': ' параграф ', '№': ' номер ', '=': ' равно ', '°': ' градусов '}
LETTER_NAMES = {'а': 'а', 'б': 'бэ', 'в': 'вэ', 'г': 'гэ', 'д': 'дэ', 'е': 'е', 'ё': 'ё', 'ж': 'жэ', 'з': 'зэ',
                'и': 'и', 'й': 'й', 'к': 'ка', 'л': 'эль', 'м': 'эм', 'н': 'эн', 'о': 'о', 'п': 'пэ', 'р': 'эр',
                'с': 'эс', 'т': 'тэ', 'у': 'у', 'ф': 'эф', 'х': 'ха', 'ц': 'цэ', 'ч': 'че', 'ш': 'ша', 'щ': 'ща',
                'ъ': 'твёрдый знак', 'ы': 'ы', 'ь': 'мягкий знак', 'э': 'э', 'ю': 'ю', 'я': 'я'}
LATIN = [('sch', 'ш'), ('tch', 'ч'), ('ch', 'ч'), ('sh', 'ш'), ('th', 'т'), ('ph', 'ф'), ('qu', 'кв'),
         ('oo', 'у'), ('ee', 'и'), ('ou', 'у'), ('au', 'ау'), ('ck', 'к'), ('kh', 'х'), ('zh', 'ж'),
         ('ya', 'я'), ('yu', 'ю'), ('yo', 'ё'), ('a', 'а'), ('b', 'б'), ('c', 'к'), ('d', 'д'), ('e', 'е'),
         ('f', 'ф'), ('g', 'г'), ('h', 'х'), ('i', 'и'), ('j', 'дж'), ('k', 'к'), ('l', 'л'), ('m', 'м'),
         ('n', 'н'), ('o', 'о'), ('p', 'п'), ('q', 'к'), ('r', 'р'), ('s', 'с'), ('t', 'т'), ('u', 'у'),
         ('v', 'в'), ('w', 'в'), ('x', 'кс'), ('y', 'и'), ('z', 'з')]
MONTHS = {'января', 'февраля', 'марта', 'апреля', 'мая', 'июня', 'июля', 'августа', 'сентября',
          'октября', 'ноября', 'декабря'}
ORDINAL_NOUNS = {'год', 'век', 'столетие', 'класс', 'курс', 'этаж', 'тысячелетие', 'съезд'}
PREP_CASE = {'с': 'gent', 'со': 'gent', 'до': 'gent', 'от': 'gent', 'из': 'gent', 'без': 'gent',
             'около': 'gent', 'после': 'gent', 'кроме': 'gent', 'для': 'gent', 'у': 'gent', 'среди': 'gent',
             'к': 'datv', 'ко': 'datv', 'по': 'datv', 'о': 'loct', 'об': 'loct', 'при': 'loct',
             'в': 'loct', 'во': 'loct', 'на': 'loct', 'над': 'ablt', 'под': 'ablt', 'перед': 'ablt',
             'между': 'ablt', 'за': 'ablt'}

TOKEN_RE = re.compile(r"\d+(?:[.,]\d+)?|[A-Za-z]+|[А-Яа-яЁё]+(?:[-+́][А-Яа-яЁё]*)*|\.\.\.|…|[^\sA-Za-zА-Яа-яЁё\d]")


def _noun_info(word: str | None):
    if not word:
        return None
    for p in morph.parse(word):
        if p.tag.POS == 'NOUN':
            return p.tag.case, p.tag.gender, p.tag.number, p.normal_form
    return None


def _is_ordinal_context(n: int, info) -> bool:
    if not info or info[3] not in ORDINAL_NOUNS or info[2] != 'sing':
        return False
    case = info[0]
    if case in ('gent', 'gen2') and 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return False
    if info[3] == 'год' and not 1000 <= n <= 2100:
        return False
    return True


def _num_to_words(n: int, prev: str | None, nxt: str | None, force_ordinal=False) -> str:
    info = _noun_info(nxt)
    case = PREP_CASE.get(prev or '', 'nomn')
    if nxt in MONTHS:
        c = 'gent' if case in ('nomn', 'loct', 'gent') else case
        return ordinal(n, c, 'neut')
    if force_ordinal or _is_ordinal_context(n, info):
        if info:
            c, g, num, _ = info
            if prev in PREP_CASE and prev not in ('в', 'во', 'на'):
                c = case
            c = {'loc2': 'loct', 'gen2': 'gent', 'acc2': 'accs'}.get(c, c)
            return ordinal(n, c or case, g or 'masc', num or 'sing')
        return ordinal(n, case)
    gender = info[1] if info and info[1] else 'masc'
    return cardinal(n, case, gender)


def _normalize_tokens(text: str) -> str:
    t = text.replace(' ', ' ').replace('\t', ' ')
    t = re.sub(r'[‐‑‒]', '-', t)
    t = t.replace('ё', 'ё')
    for pat, rep in ABBREV:
        t = re.sub(pat + r'(?=\s*(?:$|[А-ЯЁ]))', rep + '.', t, flags=re.IGNORECASE)
        t = re.sub(pat, rep, t, flags=re.IGNORECASE)
    for s, rep in SYMBOLS.items():
        t = t.replace(s, rep)
    t = re.sub(r'(?:(\S+)\s+)?(\d+)\s*%', _percent, t)
    t = re.sub(r'\b([А-ЯЁ])\.\s*(?=[А-ЯЁ])', lambda m: LETTER_NAMES[m.group(1).lower()] + ' ', t)
    tokens = TOKEN_RE.findall(t)
    out = []
    for i, tok in enumerate(tokens):
        prev = out[-1].lower() if out else None
        nxt = tokens[i + 1].lower() if i + 1 < len(tokens) else None
        if tok[0].isdigit():
            out.append(_read_number(tok, prev, nxt, tokens, i))
        elif re.fullmatch(r'[IVXLCDM]+', tok) and roman_to_int(tok) and (len(tok) > 1 or nxt or i):
            n = roman_to_int(tok)
            info = _noun_info(nxt)
            if info and info[3] in ORDINAL_NOUNS:
                out.append(_num_to_words(n, prev, nxt, force_ordinal=True))
            else:
                pinfo = _noun_info(prev)
                c = pinfo[0] if pinfo and pinfo[0] else 'nomn'
                g = pinfo[1] if pinfo and pinfo[1] else 'masc'
                out.append(ordinal(n, c, g))
        elif re.fullmatch(r'[A-Za-z]+', tok):
            out.append(_translit(tok))
        elif re.fullmatch(r'[А-ЯЁ]{2,6}', tok) and not _is_word(tok):
            out.append(' '.join(LETTER_NAMES[c] for c in tok.lower()))
        elif tok == '...':
            out.append('…')
        else:
            out.append(tok)
    s = ' '.join(out)
    s = re.sub(r'\s+([,.!?;:…»)])', r'\1', s)
    s = re.sub(r'([«(])\s+', r'\1', s)
    return re.sub(r'\s+', ' ', s).strip()


def _read_number(tok, prev, nxt, tokens, i):
    if ',' in tok or ('.' in tok and not tok.endswith('.')):
        a, b = re.split(r'[.,]', tok)
        frac = {1: 'десятых', 2: 'сотых', 3: 'тысячных'}.get(len(b), 'тысячных')
        whole = 'целая' if _plural_form(int(a)) == 0 else 'целых'
        return f"{cardinal(int(a), 'nomn', 'femn')} {whole} {cardinal(int(b), 'nomn', 'femn')} {frac}"
    return _num_to_words(int(tok), prev, nxt)


def _percent(m) -> str:
    prev, n = m.group(1), int(m.group(2))
    case = PREP_CASE.get((prev or '').lower(), 'nomn')
    p = morph.parse('процент')[0]
    if case in ('nomn', 'accs'):
        word = p.make_agree_with_number(n).word
    else:
        word = p.inflect({case, 'sing' if _plural_form(n) == 0 else 'plur'}).word
    return (prev + ' ' if prev else '') + cardinal(n, case) + ' ' + word


def _years(m) -> str:
    a, b, kind = m.group(1), m.group(2), m.group(3)
    nums = [x for x in (a, b) if x]
    vals = [str(roman_to_int(x)) if not x.isdigit() else x for x in nums]
    noun_word = {'г': 'год', 'гг': 'год', 'в': 'век', 'вв': 'век'}[kind]
    tag = '§ORD§'
    joined = ' – '.join(tag + v for v in vals)
    return f'{joined} {noun_word}{"§PL" if kind in ("гг", "вв") else ""}'


def _is_word(tok: str) -> bool:
    w = tok.lower()
    vowels = sum(ch in 'аеёиоуыэюя' for ch in w)
    if not vowels or len(w) < 4:
        return False
    return not re.search(r'[^аеёиоуыэюя]{3}', w)


def _translit(word: str) -> str:
    w = word.lower()
    out = ''
    i = 0
    while i < len(w):
        for lat, cyr in LATIN:
            if w.startswith(lat, i):
                out += cyr
                i += len(lat)
                break
        else:
            i += 1
    return out


_ORD_RE = re.compile(r'(?:(\S+)\s+)?((?:§ORD§\d+(?:\s–\s)?)+)\s(год|век)(§PL)?')


def _fix_years(text: str) -> str:
    def rep(m):
        prev, nums, noun, pl = m.group(1), m.group(2), m.group(3), m.group(4)
        case = PREP_CASE.get((prev or '').lower(), 'nomn')
        if prev and prev.lower() in ('в', 'во') and noun == 'год':
            case = 'loct'
        if pl and prev and prev.lower() in ('в', 'во'):
            case = 'loct'
        if prev and prev.lower() == 'по':
            case = 'accs'
        number = 'plur' if pl else 'sing'
        vals = re.findall(r'§ORD§(\d+)', nums)
        words = ' – '.join(ordinal(int(v), case, 'masc', number) for v in vals)
        n = morph.parse(noun)[0]
        grams = {case, number}
        if case == 'loct' and noun == 'год' and number == 'sing':
            grams = {'loc2', 'sing'}
        f = n.inflect(grams) or n.inflect({case, number})
        return (prev + ' ' if prev else '') + words + ' ' + (f.word if f else noun)
    return _ORD_RE.sub(rep, text)


YEAR_ABBR_RE = re.compile(r'(\d+|[IVXLCDM]+)\s*(?:[-–—]\s*(\d+|[IVXLCDM]+)\s*)?(гг|вв|г|в)\.')


def normalize(text: str) -> str:
    pre = re.sub(r'\b([Сс]о?)\s+(\d{4})\s+по\s+(\d{4})\s*(?:гг?\.|годы?)',
                 lambda m: f"{m.group(1)} {ordinal(int(m.group(2)), 'gent')} по {ordinal(int(m.group(3)), 'accs', 'masc')} год",
                 text)
    pre = YEAR_ABBR_RE.sub(_years, pre)
    pre = _fix_years(pre)
    return _normalize_tokens(pre)
