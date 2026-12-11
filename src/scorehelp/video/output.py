"""Minimal video deliverables; production checks stay inside the task."""
import re
from scorehelp.core.lifecycle import safe_file


def conductor_name(record):
    name = record.get('conductor') or record.get('performer')
    if not name:
        label = record.get('name', '')
        if '｜' in label and ' - ' in label:
            name = label.split('｜', 1)[1].split(' - ', 1)[0]
    if not isinstance(name, str) or not name.strip() or any(c in name for c in '\r\n'):
        raise ValueError('章节需要已核实的指挥姓名（conductor/performer）')
    return name.strip()


def media_files(title, movie, manifest, names, workspace):
    from scorehelp.core.flat_output import filename_stem
    stem = filename_stem(title)
    movie = safe_file(movie, workspace)
    rate = manifest['sample_rate']
    rows = manifest['chapters']
    if rate <= 0 or not rows or rows[0]['start_sample'] != 0:
        raise ValueError('章节必须从实际音频的零样本开始')
    lines = []; previous = -1
    for row in rows:
        start = row['start_sample']
        if start <= previous:
            raise ValueError('章节起点必须递增')
        previous = start
        name = conductor_name({'conductor': names[row['id']]})
        seconds = start // rate
        lines.append(f'{seconds//60:02d}:{seconds%60:02d} {name}')
    folder = workspace / 'delivery-bundle'; folder.mkdir(exist_ok=True)
    text = folder / (stem + '.txt')
    text.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return {stem + '.mov': movie, text.name: safe_file(text, workspace)}


def roman(number):
    if type(number) is not int or not 1<=number<=3999:raise ValueError('Invalid movement number')
    result=''
    for value,text in [(1000,'M'),(900,'CM'),(500,'D'),(400,'CD'),(100,'C'),(90,'XC'),(50,'L'),(40,'XL'),(10,'X'),(9,'IX'),(5,'V'),(4,'IV'),(1,'I')]:
        count,number=divmod(number,value);result+=text*count
    return result


def has_initial_pickup(path):
    """Only explicit, consistently numbered MusicXML pickups may be omitted in names."""
    from .engine.score import read_xml
    parts=read_xml(path).findall('part')
    return bool(parts) and all(
        (first:=part.find('measure')) is not None
        and first.get('number')=='0' and first.get('implicit')=='yes'
        for part in parts)


def printed_measure_range(measures, start, end, *, initial_pickup=False):
    """Name an excerpt by its printed bars, including excerpt-only XML inputs."""
    labels = [str(m['label']) for m in measures[start - 1:end]]
    if len(labels) != end - start + 1:
        raise ValueError('交付小节范围超出源谱')
    if initial_pickup and start==1 and labels and labels[0]=='0':
        labels=labels[1:]
    if not labels or any(not n.isdigit() or int(n) < 1 for n in labels):
        raise ValueError('交付小节范围需要明确的原谱正整数小节号')
    numbers = [int(n) for n in labels]
    if any(b != a + 1 for a, b in zip(numbers, numbers[1:])):
        raise ValueError('原谱小节号不连续，不能以连续范围命名交付文件')
    return numbers[0], numbers[-1]


def delivery_title(work,movement=None,start=None,end=None):
    """Verified Chinese display metadata; do not guess a composer's translation."""
    composer=work.get('composer_zh');title=work.get('title_zh')
    # Existing verified Chinese display fields need no second translation.
    if not composer and re.fullmatch(r'[\u3400-\u9fff· ]+',work.get('composer','')):
        composer=work['composer']
    if not title and re.search(r'[\u3400-\u9fff]',work.get('title','')):
        title=work['title']
    legacy=re.fullmatch(r'([^《》]+?)-((?:第.+)?交响曲)',work.get('title',''))
    if legacy:
        composer=composer or legacy[1];title=title or legacy[2]
    if not composer or not title:raise ValueError('Fill verified work.composer_zh and work.title_zh for the simple output name')
    result=f'{composer}《{title}》'
    if movement is not None:
        number=movement.get('number') or work.get('movement_number')
        label=movement.get('title') or work.get('movement','')
        if isinstance(number,int) or isinstance(number,str) and number.isdigit():text=roman(int(number))
        elif isinstance(number,str) and re.fullmatch('[IVXLCDM]+',number):text=number
        elif re.fullmatch('[IVXLCDM]+',label):text=label
        else:
            found=re.search(r'第([一二三四五六七八九十]+)乐章',label)
            digits={'一':1,'二':2,'三':3,'四':4,'五':5,'六':6,'七':7,'八':8,'九':9,'十':10}
            if not found or found[1] not in digits:raise ValueError('Fill verified movement number for the output name')
            text=roman(digits[found[1]])
        result+=text
    if start is not None or end is not None:
        if type(start) is not int or type(end) is not int or not 1<=start<=end:raise ValueError('Invalid measure range')
        result+=f', mm.{start}-{end}'
    return result
