"""Translate fixed staff identities without editing user MusicXML/PDF."""
import re

_NAMES = [('contrabasses', '低音提琴'), ('contrabass', '低音提琴'), ('double bass', '低音提琴'), ('contrabassi', '低音提琴'),
          ('cbs', '低音提琴'), ('violoncello', '大提琴'), ('violoncelli', '大提琴'), ('cello', '大提琴'), ('vlcs', '大提琴'),
          ('violin', '小提琴'), ('vln', '小提琴'), ('viola', '中提琴'), ('vlas', '中提琴'),
          ('clarinet', '单簧管'), ('cl', '单簧管'), ('bassoon', '大管'), ('fag', '大管'), ('bsn', '大管'),
          ('piccolo', '短笛'), ('flute', '长笛'), ('fl', '长笛'), ('oboe', '双簧管'), ('ob', '双簧管'),
          ('trumpet', '小号'), ('tpt', '小号'), ('trombone', '长号'), ('horn', '圆号'), ('hn', '圆号'), ('cor', '圆号'),
          ('timpani', '定音鼓'), ('timp', '定音鼓'), ('harp', '竖琴'), ('piano', '钢琴')]
_NUM = {'1':'第一','2':'第二','3':'第三','4':'第四','5':'第五','6':'第六'}
_WINDS = {'短笛', '长笛', '双簧管', '单簧管', '大管', '圆号', '小号', '长号'}


def wind_numbering(text):
    """Canonicalize existing Chinese overrides too; string ordinals stay intact."""
    if not any(name in text for name in _WINDS):
        return text
    old = re.match(r'^((?:第[一二三四五六](?:[、,，]\s*)?)+)(.*)$', text)
    if old:
        numbers = [str('一二三四五六'.index(n) + 1) for n in re.findall(r'第([一二三四五六])', old[1])]
        return old[2].strip() + ' ' + compact_numbers(numbers)
    return text


def compact_numbers(numbers):
    numbers = list(dict.fromkeys(numbers))
    if len(numbers) > 1 and all(int(b) == int(a) + 1 for a, b in zip(numbers, numbers[1:])):
        return numbers[0] + '-' + numbers[-1]
    return '、'.join(numbers)

def chinese_label(text):
    if re.search('[\u3400-\u9fff]', text): return wind_numbering(text)
    low = text.lower().strip()
    name = next((zh for en, zh in _NAMES if re.search(r'\b' + re.escape(en) + r'(?:s)?\b', low)), None)
    if name is None: return text  # Explicit labels.json is required for unknown identities.
    nums = re.findall(r'\b[1-6]\b', text)
    if not nums:
        roman = re.findall(r'\b(IV|III|II|I)\b', text)
        nums = [str({'I':1,'II':2,'III':3,'IV':4}[r]) for r in roman]
    prefix = '、'.join(_NUM[n] for n in nums)
    suffix = ''
    if name in _WINDS and nums:
        # Preserve an explicitly written continuous range (including its dash).
        span = re.search(r'\b([1-6])\s*([-–—])\s*([1-6])\b', text)
        suffix = ' ' + (''.join(span.groups()) if span else compact_numbers(nums))
        prefix = ''
    tuning = re.search(r'\bin\s+([A-G])([#♯b♭]?)(?![A-Za-z])', text, re.I)
    if not tuning: tuning = re.match(r'^([A-G])([#♯b♭]?)\s+(?:Clarinet|Cl\.?|Horn|Hn\.?|Trumpet|Tpt\.?)(?![A-Za-z])', text, re.I)
    tone = ''
    if tuning and name in ('单簧管', '圆号', '小号'):
        letter, accidental = tuning.groups(); tone = ('升' if accidental in ('#','♯') else '降' if accidental in ('b','♭') else '') + letter.upper() + '调'
    if name == '定音鼓':
        tuning = re.search(r'\bin\s+([A-G])\s+and\s+([A-G])',text,re.I)
        if tuning: return '定音鼓（'+'、'.join(tuning.groups()).upper()+'）'
    return ('独奏' if re.search(r'\bsolo\b', low) else '') + prefix + tone + name + suffix

def translate_staves(staves, overrides=None, strict=False):
    for staff in staves:
        staff['label'] = chinese_label((overrides or {}).get(staff['id'], staff['label']))
        if strict and not re.search('[\u3400-\u9fff]', staff['label']):
            raise ValueError('Provide a verified Chinese labels.json entry for ' + staff['id'])
