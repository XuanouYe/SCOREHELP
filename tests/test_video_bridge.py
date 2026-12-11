"""Guard the OMR acceptance boundary before video project creation."""
import hashlib
import json
from pathlib import Path
import sys

import pytest

import scorehelp.adapters.audiveris as common
import scorehelp.video.bridge as video


@pytest.fixture
def accepted(tmp_path, monkeypatch):
    song = tmp_path / 'song'
    (song / 'input').mkdir(parents=True)
    (song / 'input/score.pdf').write_bytes(b'%PDF-original')
    job = {'input_mode': 'pdf_musicxml', 'id': '123', 'output_name': '已验收.musicxml'}
    (song / 'job.json').write_text(json.dumps(job))
    delivered = tmp_path / 'output/123'
    delivered.mkdir(parents=True)
    score = delivered / job['output_name']
    score.write_bytes(b'<score-partwise><part id="P1"><measure number="1"/></part></score-partwise>')
    from scorehelp.score.rhythm import score_audit
    from rhythm_fixtures import approve_source
    audit = score_audit(song, dict(job, merged=str(score)), check=False)
    approve_source(audit, song / 'context/rhythm-review.json')
    validation = {'status': 'programmatic_checks_passed',
                  'musicxml_sha256': hashlib.sha256(score.read_bytes()).hexdigest()}
    (delivered / 'validation.json').write_text(json.dumps(validation))
    for name in ('quality.txt', 'omr_report.md'):
        (delivered / name).write_text('Actual review record')
    monkeypatch.setattr(video, 'ROOT', tmp_path)
    monkeypatch.setattr(common, 'song_path', lambda value: song)
    return song, delivered, score


def test_uses_delivered_score_and_preserved_pdf(accepted):
    song, delivered, score = accepted
    _, _, actual, pdf = video.accepted_inputs(song)
    assert actual == score
    assert pdf == song / 'input/score.pdf'


def test_rejects_failed_omr(accepted):
    song, delivered, _ = accepted
    (delivered / 'validation.json').write_text('{"status":"failed"}')
    with pytest.raises(ValueError, match='尚未通过验收'):
        video.accepted_inputs(song)


def test_rejects_score_changed_after_acceptance(accepted):
    song, _, score = accepted
    score.write_bytes(b'<score-partwise>changed</score-partwise>')
    with pytest.raises(ValueError, match='验收后改变'):
        video.accepted_inputs(song)


def test_rejects_missing_human_report(accepted):
    song, delivered, _ = accepted
    (delivered / 'omr_report.md').unlink()
    with pytest.raises(ValueError, match='omr_report'):
        video.accepted_inputs(song)


def test_refuses_existing_project_without_modifying_it(accepted, tmp_path):
    song, _, score = accepted
    project = tmp_path / 'project.json'
    project.write_text('existing project')
    audio = tmp_path / 'recording.wav'
    audio.write_bytes(b'audio')
    with pytest.raises(ValueError, match='不覆盖旧工作'):
        video.initialize(['--song', str(song), '--audio', str(audio), '--title', 'Example',
                          '--project', str(project)])
    assert project.read_text() == 'existing project'
    assert score.read_bytes() == b'<score-partwise><part id="P1"><measure number="1"/></part></score-partwise>'


def test_missing_recording_does_not_create_project(accepted, tmp_path):
    song, _, _ = accepted
    project = tmp_path / 'new/project.json'
    with pytest.raises(ValueError, match='录音不存在'):
        video.initialize(['--song', str(song), '--audio', str(tmp_path / 'missing.wav'),
                          '--title', 'Example', '--project', str(project)])
    assert not project.parent.exists()


def test_relative_project_path_works_through_real_upstream_cli(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(video, 'ROOT', tmp_path)
    (tmp_path / 'project.json').write_text(json.dumps({
        'schema': 1, 'work': {'title': 'Path regression'},
        'movements': [{'id': 'm1', 'score': 'a.xml', 'pdf': 'a.pdf', 'audio': 'a.wav'}]}))
    video.upstream(['status', '--project', 'project.json'])
    assert 'not-rendering' in capsys.readouterr().out
