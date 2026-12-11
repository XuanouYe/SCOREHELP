import json
from scorehelp.core.lifecycle import digest
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from scorehelp.adapters.audiveris import run, tool
from scorehelp.paths import RESOURCES


def verify(song, job, cfg):
    merged = Path(job['merged'])
    if not merged.is_file():
        raise ValueError('没有待验收 MusicXML；OMR 曲目请先 postprocess，导入曲目请检查工作副本。')
    logs = song / 'logs'
    status = song / 'validation.json'
    status.write_text(json.dumps({'status': 'running'}))
    try:
        from scorehelp.score.same_source import is_fast, validate, review_path
        fast = is_fast(job)
        if fast:
            validate(song, job)
        tool('dtd_order_check.py', merged, log=logs / '05-order.log')
        if (logs / '05-order.log').read_text().strip() != 'violations: 0':
            raise ValueError('MusicXML 元素顺序检查未通过。')
        run([Path(cfg['JAVA_HOME']) / 'bin/java', RESOURCES / 'DtdValidate.java',
             merged, RESOURCES / 'dtd'], log=logs / '05-dtd.log', timeout=120)
        rendered = song / 'preview.pdf'
        rendered.unlink(missing_ok=True)
        run([cfg['MUSESCORE_BIN'], '-o', rendered, merged], log=logs / '05-musescore.log', timeout=180)
        if not rendered.is_file() or rendered.stat().st_size == 0:
            raise ValueError('MuseScore 未生成 PDF。')
        tool('verify_musescore.py', merged, log=logs / '05-verify.log', timeout=180)
        if job.get('input_mode') == 'pdf_musicxml':
            review = song / 'context/review.md'
            if not review.is_file() or not review.read_text().strip():
                raise ValueError('请先对照全部 PDF，并在 context/review.md 记录核查依据。')
            structure = json.loads((song / 'context/score_structure.json').read_text())
            expected = structure.get('staves_per_part')
            if (not structure.get('reason', '').strip() or not isinstance(expected, list)
                    or not expected or any(type(n) is not int or n < 1 for n in expected)):
                raise ValueError('score_structure.json 需要原谱依据 reason 和正整数列表 staves_per_part。')
            tool('score_quality.py', merged, log=song / (job['id'] + '_quality.txt'))
        else:
            hints = (song / 'context/audiveris_hints.txt').read_text()
            value = re.search(r'^org\.audiveris\.omr\.score\.PartCollation\.partsHint=(.+)$', hints, re.M)
            if value is None:
                raise ValueError('缺少 partsHint，无法验收声部结构。')
            expected = [int(re.search(r':(\d+)(?::|$)', part.strip())[1]) for part in value[1].split(';') if part.strip()]
        split_file = song / 'context/staff_splits.json'
        splits = json.loads(split_file.read_text()) if split_file.exists() else {'parts': {}}
        if splits['parts'] and not splits.get('reason', '').strip():
            raise ValueError('谱表拆分需要原谱依据。')
        if set(splits['parts']) - {f'P{i}' for i in range(1, len(expected) + 1)}:
            raise ValueError('谱表拆分引用了配置中不存在的声部。')
        output_expected, split_names = [], []
        for i, count in enumerate(expected, 1):
            names = splits['parts'].get(f'P{i}')
            if names is None:
                output_expected.append(count)
            else:
                if len(names) != count or count < 2:
                    raise ValueError(f'P{i} 的拆分必须保留全部谱表。')
                output_expected.extend([1] * count)
                split_names.extend((f'P{i}{chr(97+j)}', name) for j, name in enumerate(names))
        expected = output_expected
        root = ET.parse(merged).getroot()
        names = {p.get('id'): p.findtext('part-name') for p in root.findall('part-list/score-part')}
        if any(names.get(pid) != name for pid, name in split_names):
            raise ValueError('拆分后声部身份与配置不符。')
        parts = ET.parse(merged).getroot().findall('part')
        actual = [max([int(e.text) for e in part.iter('staves')] or [1]) for part in parts]
        if actual != expected:
            raise ValueError(f'声部/谱表数与读谱配置不符：预期 {expected}，实际 {actual}；不能交付。')
        from scorehelp.score.rhythm import score_audit
        score_audit(song, job)
        status.write_text(json.dumps({'status': 'programmatic_checks_passed',
                                     'review_mode': 'same_source_export' if fast else 'full',
                                     'rhythm_review_sha256': digest(review_path(song, job)),
                                     'musicxml_sha256': digest(merged),
                                     'review': '仍需 AI 检查日志警告、quality [issues] 并写 omr_report.md；用户试听。'}, ensure_ascii=False, indent=2))
    except Exception:
        status.write_text(json.dumps({'status': 'failed', 'logs': str(logs)}))
        raise
    print(f'程序检查完成。请核查 {logs} 和 quality 报告，按 WORKFLOW.md 写 omr_report.md 后交付。')
