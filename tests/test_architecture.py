"""Integration regressions for task isolation, lazy dependencies and common safety."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import pytest
import scorehelp.core.lifecycle as life
import scorehelp.score.prepare as prepare
import scorehelp.core.settings as settings

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize('fast', [False, True])
def test_existing_xml_real_entry_without_omr_configuration(tmp_path, fast):
    from pypdf import PdfWriter
    pdf = tmp_path / 'original.pdf'; w = PdfWriter(); w.add_blank_page(width=200, height=200); w.write(pdf)
    xml = tmp_path / 'original.musicxml'; xml.write_text('<score-partwise><part id="P1"><measure number="1"/></part></score-partwise>')
    cfg = tmp_path / 'tools.json'; cfg.write_text(json.dumps({'omr': {'POPPLER_BIN': '/opt/homebrew/bin'}}))
    code = f'''import sys
from scorehelp.score import prepare
from scorehelp import cli as scoreflow
from pathlib import Path
prepare.TASKS = Path({str(tmp_path / 'tasks')!r})
sys.argv = ['scoreflow', 'prepare', {str(pdf)!r}, '--musicxml', {str(xml)!r}] + {(['--same-source-export'] if fast else [])!r}
scoreflow.main()
assert 'PIL' not in sys.modules and 'env' not in sys.modules
'''
    env = dict(os.environ, SCOREFLOW_CONFIG=str(cfg))
    subprocess.run([sys.executable, '-S', '-c', code], env=env, check=True, capture_output=True)
    song = next((tmp_path / 'tasks').glob('score-review/*/*_score'))
    assert not song.is_relative_to(prepare.SKILL)
    assert (song / 'context/same-source-review.json').exists() is fast
    records = life.validate_inputs(song)
    assert len(records) == 2 and all(r['copy'] for r in records)
    assert xml.read_bytes() == (song / 'input/source.musicxml').read_bytes()
    # Verification still needs its actual Java / MuseScore dependencies.
    import unittest.mock
    with unittest.mock.patch.dict(os.environ, {'SCOREFLOW_CONFIG': str(cfg)}):
        with pytest.raises(ValueError, match='JAVA_HOME'):
            settings.config(('JAVA_HOME', 'MUSESCORE_BIN'))


def test_real_upstream_prepares_task_outside_its_source(tmp_path, monkeypatch):
    from scorehelp.adapters.audiveris import configure_process
    cfg = tmp_path / 'tools.json'; life.write(cfg, {'omr': {'POPPLER_BIN': '/opt/homebrew/bin'}})
    monkeypatch.setenv('SCOREFLOW_CONFIG', str(cfg)); monkeypatch.setattr(prepare, 'TASKS', tmp_path / 'tasks')
    configure_process()
    fixture_path = ROOT / 'examples/hove-scan.pdf'
    if not fixture_path.is_file():
        pytest.skip('Optional upstream scan fixture not distributed with public source snapshot')
    source = tmp_path / 'scan.pdf'; shutil.copy2(fixture_path, source)
    before = life.digest(source)
    prepare.prepare(source)
    song = next((tmp_path / 'tasks').glob('omr/*/*_score')); job = life.read(song / 'job.json')
    assert list((song / 'input/omr_in').glob('*.png'))
    assert Path(job['merged']).parent == song.parent
    assert not song.is_relative_to(prepare.SKILL) and life.digest(source) == before


def fixture(tmp_path):
    work = tmp_path / 'work'; work.mkdir()
    original = tmp_path / 'original.xml'; original.write_text('<score-partwise><part id="P1"/></score-partwise>')
    copy = work / 'inputs/score.xml'; copy.parent.mkdir(); shutil.copy2(original, copy)
    life.register_inputs(work, [life.input_record(original, copy, work)])
    return work, original, copy


@pytest.mark.parametrize('policy', ['standard', 'comparison'])
def test_shared_publication_policies_and_immutable_receipt(tmp_path, policy):
    work, original, copy = fixture(tmp_path)
    target = life.publish(tmp_path, work, 'Test Piece', '123', {'score.musicxml': copy}, policy=policy)
    assert target.is_relative_to(work/'records/score-delivery')
    assert not (tmp_path/'output').exists()
    frozen = (target / 'receipt.json').read_bytes(); ledger = (work / 'inputs.json').read_bytes()
    tmp = work / 'cache'; tmp.write_text('disposable')
    result = life.cleanup(work, [tmp, copy])
    assert not tmp.exists() and copy.exists() and original.exists()
    assert str(copy) in result['protected']
    assert ledger == (work / 'inputs.json').read_bytes() and frozen == (target / 'receipt.json').read_bytes()
    next_target=life.publish(tmp_path, work, 'Test Piece', '123', {'score.musicxml': copy}, policy=policy)
    assert next_target!=target and frozen==(target/'receipt.json').read_bytes()


def test_receipt_ledger_and_delivery_tampering_all_block_cleanup(tmp_path):
    work, original, copy = fixture(tmp_path)
    target = life.publish(tmp_path, work, 'Test', '123', {'score.musicxml': copy})
    cache = work / 'cache'; cache.write_text('keep')
    for path in (target / 'receipt.json', work / 'inputs.json', target / 'score.musicxml'):
        data = path.read_bytes(); path.write_bytes(data + b' ')
        with pytest.raises(ValueError): life.cleanup(work, [cache])
        assert cache.exists()
        path.write_bytes(data)


def test_failures_do_not_publish_and_directory_links_do_not_escape(tmp_path):
    work, original, copy = fixture(tmp_path)
    invalid = work / 'broken.musicxml'; invalid.write_text('invalid')
    with pytest.raises(Exception): life.publish(tmp_path, work, 'Test', '123', {'score.musicxml': invalid}, policy='comparison')
    assert not (tmp_path / 'output/123').exists()
    assert list((work / 'scratch').iterdir())
    target = life.publish(tmp_path, work, 'Test', '123', {'score.musicxml': copy}, policy='comparison')
    outside = tmp_path / 'outside'; outside.mkdir(); file = outside / 'keep'; file.write_text('protected')
    (work / 'linked').symlink_to(outside, target_is_directory=True)
    for candidate in (work / 'linked/keep', work / '../outside/keep'):
        with pytest.raises(ValueError): life.cleanup(work, [candidate])
    assert file.exists()


def test_help_and_comparison_cleanup_imports_are_stdlib_only(tmp_path):
    cfg = tmp_path / 'empty.json'; cfg.write_text('{}')
    for args in (['--help'], ['video', '--help'], ['compare', '--help']):
        subprocess.run([sys.executable, '-S', '-m', 'scorehelp', *args],
                       env=dict(os.environ, SCOREFLOW_CONFIG=str(cfg)), capture_output=True, check=True)


def test_node_resolution_is_configurable_and_diagnoses_stale_path(tmp_path, monkeypatch):
    cfg = tmp_path / 'tools.json'; life.write(cfg, {'video': {'node': str(tmp_path / 'removed-node')}})
    monkeypatch.setenv('SCOREFLOW_CONFIG', str(cfg)); monkeypatch.delenv('SCOREFLOW_NODE', raising=False)
    settings.video_environment()  # Non-Node commands must not depend on it.
    with pytest.raises(ValueError, match='Node 配置不可执行'): settings.video_environment(require_node=True)
    node = shutil.which('node', path=os.environ['PATH'])
    if node:
        monkeypatch.setenv('SCOREFLOW_NODE', node)
        assert settings.video_tools()['node'] == node


def test_video_movement_registration_keeps_original_ledger_and_working_score(tmp_path):
    import scorehelp.video.bridge as video
    work, original, copy = fixture(tmp_path)
    (work / 'scores').mkdir(); working = work / 'scores/score.musicxml'; shutil.copy2(original, working)
    audio = tmp_path / 'audio.wav'; audio.write_bytes(b'fixture recording')
    life.write(work / 'project.json', {'movements': [{'score': str(working), 'pdf': str(copy), 'audio': str(audio)}]})
    old = life.read(work / 'inputs.json')
    video.register_project(work / 'project.json')
    assert life.read(work / 'inputs.json')[:len(old)] == old
    assert len(life.read(work / 'inputs.json')) == 2
    working.write_text('edited derivative')
    life.validate_inputs(work)  # Source snapshots are immutable; derivative remains editable.
    video.register_project(work / 'project.json')
    assert len(life.read(work / 'inputs.json')) == 2
    assert original.read_bytes() == copy.read_bytes()


def test_cleanup_lock_cannot_write_through_symlink(tmp_path):
    work = tmp_path / 'work'; work.mkdir(); outside = tmp_path / 'outside'; outside.mkdir()
    (work / 'linked').symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        with life.render_lock(work / 'linked'): pass
    assert not (outside / 'render.lock').exists()


def test_video_environment_is_stable_in_detached_workers(tmp_path, monkeypatch):
    from scorehelp.core.implementation import implementation_refs
    cfg = tmp_path / 'tools.json'
    life.write(cfg, {'video': {'path_prepend': ['/opt/homebrew/bin']}})
    monkeypatch.setenv('SCOREFLOW_CONFIG', str(cfg))
    monkeypatch.delenv('SCOREFLOW_NODE', raising=False)
    monkeypatch.setenv('PATH', '/usr/bin:/bin:/opt/homebrew/bin')
    parent = settings.video_environment()
    expected = implementation_refs()['effective_tools']
    for key, value in parent.items():
        monkeypatch.setenv(key, value)
    child = settings.video_environment()
    assert child == parent
    assert implementation_refs()['effective_tools'] == expected
    assert child['PATH'] == '/opt/homebrew/bin:/usr/bin:/bin'
