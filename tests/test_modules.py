"""Real package boundaries and resource/subprocess regressions; synthetic music only."""
import os
from pathlib import Path
import subprocess
import sys
import zipfile
import json
from scorehelp.paths import ROOT, PACKAGE, RESOURCES, VIDEO_RESOURCES


def test_launcher_from_foreign_cwd(tmp_path):
    env = dict(os.environ, SCOREFLOW_PYTHON=sys.executable)
    env.pop('PYTHONPATH', None)
    for args in (['--help'], ['video', '--help'], ['compare', '--help'], ['maintenance', 'check']):
        subprocess.run([str(ROOT/'scoreflow'), *args], cwd=tmp_path, env=env, check=True, capture_output=True)
    code = 'from scorehelp.video.engine.visual import font_css; from scorehelp.paths import RESOURCES; assert "base64" in font_css("测试"); assert (RESOURCES/"dtd/partwise.dtd").is_file()'
    subprocess.run([sys.executable, '-c', code], cwd=tmp_path, check=True)


def test_postprocess_runs_packaged_children_without_source_cwd(tmp_path):
    song = tmp_path/'123_score'
    (song/'raw').mkdir(parents=True); (song/'context').mkdir()
    xml = '''<score-partwise version="4.0"><defaults><page-layout><page-height>1000</page-height><page-width>700</page-width></page-layout></defaults><part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list><part id="P1"><measure number="1"><attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>4</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes><note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><type>whole</type></note></measure></part></score-partwise>'''
    with zipfile.ZipFile(song/'raw/123_p01.mxl', 'w') as z: z.writestr('score.xml', xml)
    (song/'context/song_metadata.md').write_text('- pdf: 123.pdf\n- Title: Synthetic\n')
    subprocess.run([str(ROOT/'scoreflow'),'tool','bandscore_postprocess',str(song)], cwd=tmp_path,
                   env=dict(os.environ,SCOREFLOW_PYTHON=sys.executable),check=True,capture_output=True)
    assert (tmp_path/'123.musicxml').is_file()
    assert (song/'123_quality.txt').is_file()
    assert not list((song/'scratch').rglob('*.py'))


def test_shared_fingerprint_covers_code_and_configuration(tmp_path, monkeypatch):
    from scorehelp.core import implementation
    package=tmp_path/'src/scorehelp';package.mkdir(parents=True)
    code=package/'ordinary.py';code.write_text('first')
    config=tmp_path/'config/tools.json';config.parent.mkdir();config.write_text('{}')
    monkeypatch.setattr(implementation,'ROOT',tmp_path);monkeypatch.setattr(implementation,'PACKAGE',package)
    first=implementation.implementation_refs();code.write_text('second')
    second=implementation.implementation_refs();assert first!=second
    config.write_text('{"video":{}}');assert second!=implementation.implementation_refs()


def test_no_legacy_import_injection_or_executable_copies():
    for source in PACKAGE.rglob('*.py'):
        assert 'sys.path.insert' not in source.read_text()
    assert not (ROOT/'scripts/scoreflow.py').exists()
    assert not (ROOT/'skills/score-sync-video/scripts/score_sync.py').exists()
    assert not (ROOT/'github-com-hibikiwtnb-audiveris-bandscore-skill/work/audiveris-bandscore/skill/tools/run_audiveris.py').exists()


def test_unaccepted_engine_cleanup_uses_shared_guard(tmp_path):
    import pytest
    from scorehelp.video.ordinary import clean
    render=tmp_path/'.score-sync/render';render.mkdir(parents=True)
    fragment=render/'chunk.mov';fragment.write_bytes(b'unfinished')
    with pytest.raises((ValueError, FileNotFoundError)):
        clean({'_root':str(tmp_path)},apply=True)
    assert fragment.read_bytes()==b'unfinished'
