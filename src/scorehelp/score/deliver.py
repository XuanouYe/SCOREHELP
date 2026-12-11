import json
from pathlib import Path
from scorehelp.adapters.audiveris import ROOT
from scorehelp.core.lifecycle import digest, read, write, publish, state, receipt


def deliver(song, job, *, user_output=False):
    state(song, 'validating')
    validation = json.loads((song / 'validation.json').read_text())
    merged = Path(job['merged'])
    if validation.get('status') != 'programmatic_checks_passed':
        raise ValueError('程序验收未通过，不能交付。')
    if digest(merged) != validation.get('musicxml_sha256'):
        raise ValueError('MusicXML 在验收后有改动，请重新 verify。')
    from scorehelp.score.same_source import is_fast, review_path
    fast = is_fast(job)
    if validation.get('review_mode', 'full') != ('same_source_export' if fast else 'full'):
        raise ValueError('审核模式在验收后变化，请重新 verify。')
    from scorehelp.score.rhythm import score_audit
    score_audit(song, job)
    if validation.get('rhythm_review_sha256') != digest(review_path(song, job)):
        raise ValueError('节奏审核在验收后变化，请重新 verify。')
    report = song / 'omr_report.md'
    if not report.is_file() or not report.read_text().strip():
        raise ValueError('先完成日志和质量核查，并写 omr_report.md。')
    quality = song / (job['id'] + '_quality.txt')
    if not quality.is_file():
        raise ValueError('缺少质量报告。')
    if Path(job['output_name']).name != job['output_name'] or not job['id'].isdigit():
        raise ValueError('job.json 中的输出文件名或编号无效。')
    evidence_names = ['validation.json', 'omr_report.md', job['id'] + '_quality.txt', 'context/rhythm-inventory.json', str(review_path(song, job).relative_to(song))]
    if fast:
        evidence_names += ['context/score_structure.json', 'context/review.md']
    target = publish(ROOT, song, Path(job['output_name']).stem, job['id'],
                     {job['output_name']: merged},
                     None,
                     '合并 MusicXML 已生成，等待试听。乐章顺序以谱内顺序为准。已知限制及核查范围见工作目录 omr_report.md。\n\n' + report.read_text(), checks=['DTD', 'MuseScore-roundtrip', 'score-structure', 'same-source-export-and-PDF-completeness' if fast else 'PDF-rhythm-evidence'],
                     evidence=[{'path': str(song / n), 'sha256': digest(song / n)} for n in evidence_names],
                     policy='musicxml' if user_output else 'standard')
    if user_output:
        print(f'已验收MusicXML已输出：{target / receipt(song)["files"][0]["path"]}')
        print('最终文件已输出，这个任务是否结束？确认结束后将清理中间文件。')
        return
    print(f'已验收谱源已在任务内部归档：{target / job["output_name"]}')
    print("谱源不输出到output；如有视频请求，继续视频流程，最终媒体交付后再确认任务结束。")
