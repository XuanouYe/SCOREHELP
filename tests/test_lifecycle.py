import sys
from pathlib import Path
import pytest
from scorehelp.core.lifecycle import publish, cleanup, sources, read, write

@pytest.fixture
def task(tmp_path):
    work = tmp_path / 'work'; work.mkdir()
    original = tmp_path / 'input.pdf'; original.write_bytes(b'%PDF-original')
    xml = work / 'score.musicxml'; xml.write_text('<score-partwise><part id="P1"/></score-partwise>')
    scratch = work / 'scratch'; scratch.mkdir()
    cache = scratch / 'temp'; cache.write_text('cache')
    return tmp_path, work, original, xml, cache

def archive(task):
    root, work, original, xml, cache = task
    return publish(root, work, '同名曲目', '123', {'score.musicxml': xml}, sources([original]), '已知限制：测试')

def test_archive_clean_preserves_original_and_records(task):
    target = archive(task)
    root, work, original, xml, cache = task
    cleanup(work, [cache])
    assert original.read_bytes() == b'%PDF-original'
    assert xml.exists() and not cache.exists()
    assert read(work / 'task.json')['cleanup']['status'] == 'complete'
    assert not (target / 'B站章节.txt').exists()

def test_same_name_never_overwrites(task):
    a = archive(task); b = archive(task)
    assert a != b and (a / 'score.musicxml').exists()

def test_failed_validation_never_cleans(task):
    target = archive(task); (target / 'score.musicxml').write_text('broken')
    with pytest.raises(ValueError): cleanup(task[1], [task[4]])
    assert task[4].exists()

@pytest.mark.parametrize('state', ['paused', 'failed', 'awaiting_review'])
def test_incomplete_keeps_resume_material(task, state):
    archive(task); record = read(task[1] / 'task.json'); record['status'] = state
    write(task[1] / 'task.json', record)
    with pytest.raises(ValueError): cleanup(task[1], [task[4]])
    assert task[4].exists()

def test_outside_and_symlink_rejected_before_any_deletion(task):
    archive(task)
    with pytest.raises(ValueError): cleanup(task[1], [task[4], task[2]])
    assert task[4].exists() and task[2].exists()
    link = task[1] / 'scratch/link'; link.symlink_to(task[2])
    with pytest.raises(ValueError): cleanup(task[1], [task[4], link])
    assert task[4].exists() and task[2].exists()

def test_input_inside_work_is_protected(task):
    archive(task)
    cleanup(task[1], [task[4]], protected=[task[4]])
    assert task[4].exists()

def test_invalid_xml_not_published(task):
    task[3].write_text('broken')
    with pytest.raises(Exception): archive(task)
    assert not (task[1] / 'task.json').exists() and task[4].exists()


def test_symlink_parent_and_hardlink_are_safe(task):
    archive(task)
    directory = task[1] / 'linked'; directory.symlink_to(task[0], target_is_directory=True)
    with pytest.raises(ValueError): cleanup(task[1], [directory / 'input.pdf'])
    import os
    hard = task[1] / 'scratch/hard'; os.link(task[2], hard)
    cleanup(task[1], [hard])
    assert hard.exists() and task[2].exists()

def test_dry_run_and_retry(task):
    archive(task)
    cleanup(task[1], [task[4]], apply=False)
    assert task[4].exists()
    cleanup(task[1], [task[4]])
    cleanup(task[1], [task[4]])
    assert read(task[1] / 'task.json')['cleanup']['status'] == 'complete'
