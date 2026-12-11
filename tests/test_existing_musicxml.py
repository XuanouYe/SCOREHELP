"""Existing scores bypass OMR but retain acceptance and video handoff checks."""
import json
from pathlib import Path
import sys

import pytest

import scorehelp.adapters.audiveris as common
import scorehelp.score.deliver as deliver
import scorehelp.score.prepare as prepare
import scorehelp.score.verify as verify
import scorehelp.video.bridge as video


@pytest.fixture
def imported(tmp_path, monkeypatch):
    pdf = tmp_path / 'original.pdf'
    pdf.write_bytes(b'%PDF-1.4\nvector score fixture')
    xml = tmp_path / 'original.musicxml'
    xml.write_text('<score-partwise><part-list/><part id="flute"><measure number="1"/></part></score-partwise>')
    monkeypatch.setattr(prepare, 'TASKS', tmp_path / 'tasks')

    def pdfinfo(command, **kwargs):
        assert command[0] == 'pdfinfo', 'Imported scores must not extract images'
        return 'Pages: 1\n'

    monkeypatch.setattr(prepare.subprocess, 'check_output', pdfinfo)
    monkeypatch.setattr(prepare, 'tool', lambda *a, **k: pytest.fail('OMR must not run'))
    prepare.prepare(str(pdf), str(xml))
    song = next((tmp_path / 'tasks').glob('*/*/*_score'))
    job = json.loads((song / 'job.json').read_text())
    return song, job, pdf, xml


def mock_verification(monkeypatch):
    def tool(name, *args, log=None, **kwargs):
        log.write_text('violations: 0' if name == 'dtd_order_check.py' else 'checked')

    def run(args, log=None, **kwargs):
        log.write_text('checked')
        if '-o' in args:
            Path(args[args.index('-o') + 1]).write_bytes(b'%PDF-rendered')

    monkeypatch.setattr(verify, 'tool', tool)
    monkeypatch.setattr(verify, 'run', run)
    return {'JAVA_HOME': '/java', 'MUSESCORE_BIN': '/musescore'}


def reviewed(song, staves):
    (song / 'context/review.md').write_text('Fixture review of all pages')
    (song / 'context/score_structure.json').write_text(json.dumps({
        'reason': 'PDF structure fixture', 'staves_per_part': staves}))


def test_preserves_originals_and_creates_independent_work_copy(imported):
    song, job, pdf, xml = imported
    assert job['input_mode'] == 'pdf_musicxml'
    assert (song / 'input/score.pdf').read_bytes() == pdf.read_bytes()
    assert (song / 'input/source.musicxml').read_bytes() == xml.read_bytes()
    Path(job['merged']).write_text('working edit')
    assert (song / 'input/source.musicxml').read_bytes() == xml.read_bytes()
    assert not (song / 'input/omr_in').exists()


@pytest.mark.parametrize('content', ['<broken', '<score-timewise/>', '<score-partwise/>'])
def test_invalid_musicxml_does_not_create_job(tmp_path, monkeypatch, content):
    pdf = tmp_path / 'score.pdf'
    pdf.write_bytes(b'%PDF-1.4')
    xml = tmp_path / 'score.xml'
    xml.write_text(content)
    monkeypatch.setattr(prepare, 'TASKS', tmp_path / 'tasks')
    with pytest.raises(ValueError):
        prepare.prepare(str(pdf), str(xml))
    assert not (tmp_path / 'tasks').exists()


def test_import_requires_pdf_review(imported, monkeypatch):
    song, job, _, _ = imported
    with pytest.raises(ValueError, match='对照全部 PDF'):
        verify.verify(song, job, mock_verification(monkeypatch))
    assert json.loads((song / 'validation.json').read_text())['status'] == 'failed'


def test_import_rejects_pdf_structure_mismatch(imported, monkeypatch):
    song, job, _, _ = imported
    reviewed(song, [2])
    with pytest.raises(ValueError, match='声部/谱表数'):
        verify.verify(song, job, mock_verification(monkeypatch))
    assert json.loads((song / 'validation.json').read_text())['status'] == 'failed'


def test_import_delivers_into_existing_video_boundary(imported, monkeypatch, tmp_path):
    song, job, _, _ = imported
    reviewed(song, [1])
    from scorehelp.score.rhythm import score_audit
    from scorehelp.core.lifecycle import write
    audit = score_audit(song, job, check=False)
    audit['unresolved'] = []
    for row in audit['rows']:
        row.update(checked=True, pdf_page=1, evidence='Synthetic fixture review')
    write(song / 'context/rhythm-review.json', audit)
    verify.verify(song, job, mock_verification(monkeypatch))
    (song / 'omr_report.md').write_text('Fixture: supplied XML, no OMR; review recorded')
    monkeypatch.setattr(deliver, 'ROOT', tmp_path)
    (tmp_path / 'output').mkdir()
    deliver.deliver(song, job)
    monkeypatch.setattr(video, 'ROOT', tmp_path)
    monkeypatch.setattr(common, 'song_path', lambda value: song)
    _, actual_job, score, pdf = video.accepted_inputs(song)
    assert actual_job['input_mode'] == 'pdf_musicxml'
    assert score.read_bytes() == Path(job['merged']).read_bytes()
    assert pdf == song / 'input/score.pdf'
    score.write_text('changed after verification')
    with pytest.raises(ValueError, match='验收后改变'):
        video.accepted_inputs(song)


def test_pdf_only_still_prepares_omr_pages(tmp_path, monkeypatch):
    from PIL import Image
    pdf = tmp_path / 'scan.pdf'
    pdf.write_bytes(b'%PDF-1.4\nscan fixture')
    monkeypatch.setattr(prepare, 'TASKS', tmp_path / 'tasks')

    def info(command, **kwargs):
        return 'Pages: 1\n' if command[0] == 'pdfinfo' else '1 0 image\n'

    calls = []

    def prepare_pages(name, song, **kwargs):
        calls.append(name)
        images = song / 'input/omr_in'
        images.mkdir()
        Image.new('RGB', (100, 100), 'white').save(images / 'page.png')

    monkeypatch.setattr(prepare.subprocess, 'check_output', info)
    monkeypatch.setattr(prepare, 'tool', prepare_pages)
    prepare.prepare(str(pdf))
    song = next((tmp_path / 'tasks').glob('*/*/*_score'))
    assert calls == ['prepare_pages.py']
    assert (song / 'context/audiveris_hints.txt').exists()
    assert not (song / 'input/source.musicxml').exists()


def fast_reviewed(song, job):
    from scorehelp.core.lifecycle import write
    from scorehelp.score.same_source import bindings, template
    job['review_mode'] = 'same_source_export'
    write(song / 'job.json', job)
    reviewed(song, [1])
    template(song)
    review = json.loads((song / 'context/same-source-review.json').read_text())
    review.update(bindings=bindings(song, job), provenance='Synthetic test: exporter confirms direct import of supplied XML, no edits.',
                  direct_from_supplied_xml=True, no_edits_before_pdf_export=True,
                  full_score_export=True, unresolved=[],
                  pages=[dict(pdf_page=1, checked=True, evidence='Synthetic PDF: full score, correct order, no clipping, opening and ending complete.')])
    write(song / 'context/same-source-review.json', review)
    return review


def test_fast_branch_delivers_with_explicit_evidence_without_full_rhythm_review(imported, monkeypatch, tmp_path):
    from scorehelp.core.lifecycle import read, receipt
    song, job, _, _ = imported
    fast_reviewed(song, job)
    verify.verify(song, job, mock_verification(monkeypatch))
    assert not (song / 'context/rhythm-review.json').exists()
    assert read(song / 'validation.json')['review_mode'] == 'same_source_export'
    (song / 'omr_report.md').write_text('Synthetic direct export; full note review exempt, completeness checked; no OMR.')
    monkeypatch.setattr(deliver, 'ROOT', tmp_path)
    deliver.deliver(song, job)
    published = receipt(song)
    assert 'same-source-export-and-PDF-completeness' in published['checks']
    assert any(e['path'].endswith('same-source-review.json') for e in published['evidence'])


@pytest.mark.parametrize('change', ['xml', 'pdf', 'structure', 'review', 'job', 'ledger', 'provenance', 'pages', 'partial', 'unresolved'])
def test_fast_branch_rejects_stale_or_incomplete_evidence(imported, monkeypatch, change):
    from scorehelp.core.lifecycle import write
    song, job, _, _ = imported
    r = fast_reviewed(song, job)
    files = {'xml': Path(job['merged']), 'pdf': song / 'input/score.pdf',
             'structure': song / 'context/score_structure.json', 'review': song / 'context/review.md',
             'job': song / 'job.json', 'ledger': song / 'inputs.json'}
    if change in files:
        with files[change].open('a') as f: f.write(' ')
    else:
        if change == 'provenance': r['provenance'] = ''
        if change == 'pages': r['pages'] = []
        if change == 'partial': r['full_score_export'] = False
        if change == 'unresolved': r['unresolved'] = ['uncertain']
        write(song / 'context/same-source-review.json', r)
    with pytest.raises(ValueError):
        verify.verify(song, job, mock_verification(monkeypatch))
    assert json.loads((song / 'validation.json').read_text())['status'] == 'failed'


def test_fast_deliver_rejects_changed_evidence_and_mode(imported, monkeypatch):
    from scorehelp.core.lifecycle import write
    song, job, _, _ = imported
    r = fast_reviewed(song, job)
    verify.verify(song, job, mock_verification(monkeypatch))
    r['provenance'] += ' updated'
    write(song / 'context/same-source-review.json', r)
    with pytest.raises(ValueError, match='审核在验收后变化'):
        deliver.deliver(song, job)
    job['review_mode'] = 'full'
    with pytest.raises(ValueError, match='审核模式'):
        deliver.deliver(song, job)


def test_fast_prepare_creates_unapproved_template(imported):
    from scorehelp.score.same_source import validate
    song, job, pdf, xml = imported
    prepare.prepare(str(pdf), str(xml), same_source_export=True)
    fast_song = [p for p in song.parents[1].glob('*/*_score') if p != song][0]
    fast_job = json.loads((fast_song / 'job.json').read_text())
    assert fast_job['review_mode'] == 'same_source_export'
    r = json.loads((fast_song / 'context/same-source-review.json').read_text())
    assert r['direct_from_supplied_xml'] is False and r['pages'] == []
    with pytest.raises((ValueError, FileNotFoundError)):
        validate(fast_song, fast_job)


def test_fast_flag_requires_musicxml(tmp_path):
    with pytest.raises(ValueError, match='必须同时提供'):
        prepare.prepare(tmp_path / 'unused.pdf', same_source_export=True)
