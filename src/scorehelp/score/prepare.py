import datetime
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from scorehelp.adapters.audiveris import ROOT, SKILL, tool
from scorehelp.core.settings import TASKS
from scorehelp.core.lifecycle import register_inputs, input_record, state


def prepare(value, musicxml=None, same_source_export=False):
    if same_source_export and not musicxml:
        raise ValueError("--same-source-export 必须同时提供 --musicxml。")
    source = Path(value).resolve()
    if not source.is_file() or source.suffix.lower() != '.pdf':
        raise ValueError('输入必须是可读取的 PDF 文件。')
    with source.open('rb') as file:
        if not file.read(1024).lstrip().startswith(b'%PDF-'):
            raise ValueError('文件没有有效的 PDF 文件头。')
    supplied = Path(musicxml).resolve() if musicxml else None
    if supplied:
        if not supplied.is_file() or supplied.suffix.lower() not in {'.musicxml', '.xml'}:
            raise ValueError('请提供可读取的未压缩 .musicxml 或 .xml 文件。')
        try:
            root = ET.parse(supplied).getroot()
        except ET.ParseError as exc:
            raise ValueError(f'MusicXML 解析失败：{exc}') from exc
        if root.tag != 'score-partwise' or not root.findall('part'):
            raise ValueError('输入必须是含声部的 partwise MusicXML。')
    # 每份输入独立编号；原文件名只用作交付文件名。
    ident = datetime.datetime.now().strftime('%Y%m%d%H%M%S%f')
    song = TASKS / ('score-review' if supplied else 'omr') / ident / (ident + '_score')
    (song / 'input').mkdir(parents=True)
    (song / 'context').mkdir()
    (song / 'logs').mkdir()
    (song / 'scratch').mkdir()
    state(song, 'working')
    shutil.copy2(source, song / 'input/score.pdf')
    info = subprocess.check_output(['pdfinfo', str(source)], text=True)
    count = int(re.search(r'^Pages:\s+(\d+)', info, re.M)[1])
    if supplied:
        # Preserve both originals; verification and corrections use a separate copy.
        shutil.copy2(supplied, song / 'input/source.musicxml')
        register_inputs(song, [input_record(source, song / 'input/score.pdf', song), input_record(supplied, song / 'input/source.musicxml', song)])
        merged = song / 'checked.musicxml'
        shutil.copy2(supplied, merged)
        job = dict(source_pdf=str(source), source_musicxml=str(supplied),
                   input_mode='pdf_musicxml', output_name=source.stem + '.musicxml',
                   pages=count, id=ident, merged=str(merged))
        (song / 'job.json').write_text(json.dumps(job, ensure_ascii=False, indent=2))
        (song / 'context/review.md').write_text('')
        if same_source_export:
            from scorehelp.score.same_source import template
            job['review_mode'] = 'same_source_export'
            (song / 'job.json').write_text(json.dumps(job, ensure_ascii=False, indent=2))
            template(song)
            print(f'同源导出快速分支待审核：填写 context/same-source-review.json、score_structure.json 和 review.md；不自动批准。\n曲目目录：{song}')
            return
        print(f'\nPDF + MusicXML 已导入，未运行 OMR。下一步：按 WORKFLOW.md 对照全部 PDF，'
              f'填写 context/score_structure.json 和 review.md，再执行 verify、deliver。\n曲目目录：{song}')
        return
    register_inputs(song, [input_record(source, song / 'input/score.pdf', song)])
    listing = subprocess.check_output(['pdfimages', '-list', str(source)], text=True)
    (song / 'logs/pdf-images.txt').write_text(listing)
    rows = [line.split() for line in listing.splitlines() if re.match(r'^\s*\d+\s+\d+\s', line)]
    # 上游把每张嵌入图片当成一页；只接受一页一张完整图的扫描 PDF。
    pages = [int(row[0]) for row in rows]
    if pages != list(range(1, count + 1)) or any(row[2] != 'image' for row in rows):
        raise ValueError(f'PDF 不是每页一张内嵌原图，需人工检查页面映射：{song}/logs/pdf-images.txt；未运行 OMR。')
    metadata = f'- pdf: {ident}.pdf\n- Title: 待读谱确认\n\n原始文件名：{source.name}\n'
    (song / 'context/song_metadata.md').write_text(metadata)
    (song / 'context/audiveris_hints.txt').write_text('# Step 1：AI 读谱后填写完整常数名；不预设拍号或声部。\n')
    job = dict(source_pdf=str(source), output_name=source.stem + '.musicxml',
               pages=count, id=ident, merged=str(song.parent / (ident + '.musicxml')))
    (song / 'job.json').write_text(json.dumps(job, ensure_ascii=False, indent=2))
    tool('prepare_pages.py', song, log=song / 'logs/00-prepare.log')
    images = sorted((song / 'input/omr_in').glob('*.png'))
    if len(images) != count:
        raise ValueError('准备后的页数与 PDF 不符，请检查日志。')
    from PIL import Image
    for path in images:
        with Image.open(path) as image:
            if image.width * image.height >= 20_000_000:
                raise ValueError(f'页面超过 20MP：{path}')
    print(f'\nStep 0 完成。下一步：读取 WORKFLOW.md，执行 regions 并由 AI 核对曲谱。\n曲目目录：{song}')
