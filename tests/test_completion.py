import os
import shutil
from pathlib import Path
import pytest
from scorehelp.core import lifecycle as life
from scorehelp.core.completion import finish, confirmed_cleanup


@pytest.fixture
def completed(tmp_path):
    work = tmp_path / 'tasks/comparison/example'; work.mkdir(parents=True)
    original = tmp_path / 'original.wav'; original.write_bytes(b'original audio')
    copied = work / 'inputs/audio.wav'; copied.parent.mkdir(); shutil.copy2(original, copied)
    life.register_inputs(work, [life.input_record(original, copied, work)])
    life.write(work / 'comparison.json', {'versions': [{'audio': 'inputs/audio.wav'}]})
    evidence = work / 'versions/one/review.json'; life.write(evidence, {'reviewed': True})
    caches = []
    for name in ['chunks/one.mov', 'versions/one/audio.wav', 'versions/one/geometry.json',
                 'renders/final.mov', 'review-drafts/draft.mov', 'masters/audio.m4a']:
        p = work / name; p.parent.mkdir(parents=True, exist_ok=True); p.write_bytes(b'cache'); caches.append(p)
    life.write(work / 'versions/one/alignment.json', {'clock': [1, 2]})
    movie = caches[3]
    target = life.publish(tmp_path, work, 'piece', 'example',
                          {'piece.mov': movie, '章节.txt': movie}, policy='video',
                          evidence=[{'path': str(evidence), 'sha256': life.digest(evidence)}])
    return tmp_path, work, original, copied, evidence, caches, target


def test_output_awaits_conversation_and_no_cleanup_before_confirmation(completed):
    root, work, _, _, _, caches, _ = completed
    assert life.read(work/'task.json')['completion']['status'] == 'awaiting_confirmation'
    assert finish(work, task_root=root/'tasks')['status'] == 'awaiting_confirmation'
    with pytest.raises(ValueError, match='尚未在会话中确认'):
        confirmed_cleanup(work, caches)
    with pytest.raises(ValueError, match='原话'):
        finish(work, confirmed=True, task_root=root/'tasks')
    assert all(p.exists() for p in caches)


def test_finish_removes_large_derivatives_preserves_provenance_and_is_retryable(completed):
    root, work, original, copied, evidence, caches, target = completed
    # Another task has adopted a generated file as its input: never delete its source.
    other = root/'tasks/comparison/other'; other.mkdir()
    life.write(other/'inputs.json', [{'source': str(caches[0]), 'copy': None, 'sha256': life.digest(caches[0])}])
    backup = work/'review-drafts/unknown.backup'; backup.write_bytes(b'unique')
    result = finish(work, confirmed=True, statement='任务结束', task_root=root/'tasks')
    assert result['status'] == 'closed' and result['removed_bytes'] > 0
    assert caches[0].exists() and all(not p.exists() for p in caches[1:])
    assert all(p.exists() for p in [original, evidence, backup, work/'versions/one/alignment.json'])
    assert not copied.exists()
    with pytest.raises(FileNotFoundError):
        life.validate_inputs(work)
    life.validate_inputs(work, allow_discarded=True)
    assert len(list(target.iterdir())) == 2
    life.verify_delivery(work)
    assert finish(work, confirmed=True, statement='任务结束', task_root=root/'tasks')['removed_bytes'] == 0


def test_unsafe_path_and_tampered_output_block_whole_deletion(completed):
    root, work, original, _, _, caches, target = completed
    link = work/'renders/unsafe'; link.symlink_to(original)
    with pytest.raises(ValueError, match='符号链接'):
        finish(work, confirmed=True, statement='结束', task_root=root/'tasks')
    assert all(p.exists() for p in caches)
    link.unlink(); next(target.glob('*.mov')).write_bytes(b'changed')
    with pytest.raises(ValueError, match='交付文件改变'):
        finish(work, confirmed=True, statement='结束', task_root=root/'tasks')
    assert all(p.exists() for p in caches)


def test_republication_requires_new_end_confirmation(completed):
    root, work, original, copied, _, caches, _ = completed
    finish(work, confirmed=True, statement='结束', task_root=root/'tasks')
    shutil.copy2(original, copied)
    movie = work/'renders/new.mov'; movie.write_bytes(b'new')
    life.publish(root, work, 'piece', 'example', {'p.mov':movie,'章节.txt':movie}, policy='video')
    with pytest.raises(ValueError, match='尚未在会话中确认'):
        confirmed_cleanup(work, [movie])
    assert movie.exists()


def test_score_completion_cleans_omr_pages_but_keeps_final_revision(tmp_path):
    work = tmp_path/'tasks/score'; work.mkdir(parents=True)
    original = tmp_path/'original.pdf'; original.write_bytes(b'PDF')
    life.register_inputs(work, life.sources([original]))
    xml = work/'checked.musicxml'; xml.write_text('<score-partwise><part id="P1"/></score-partwise>')
    life.write(work/'job.json', {'merged':str(xml)})
    cache = work/'raw/one.omr'; cache.parent.mkdir(); cache.write_bytes(b'rebuildable')
    page = work/'pages/one.png'; page.parent.mkdir(); page.write_bytes(b'page')
    life.publish(tmp_path, work, 'score', '123', {'score.musicxml':xml})
    finish(work, confirmed=True, statement='结束', task_root=tmp_path/'tasks')
    assert not cache.exists() and not page.exists() and original.exists() and xml.exists()


def test_finish_cleans_scripts_reports_and_prepared_scores_but_keeps_evidence(completed):
    root, work, _, _, _, _, _ = completed
    disposable = []
    for name in ['scratch/check.py', 'review/check.sh', 'final_visual_check.py',
                 'records/extract-final.py', 'revisions/layout/render_qa.py',
                 'review/CONTINUE.md', 'review-drafts/one/审查说明.md',
                 'prepared-scores/one/normalized.musicxml',
                 'review-candidates/native/engraving.musicxml',
                 'scenes/one/audio.json', 'scenes/one/engraving-hidden-beams.json',
                 'prepared-scores/one/complete.json', 'versions/one/prepared.json',
                 'chunks/one/000001800-trim-12.json', 'masters/one/chapters.ffmetadata',
                 '__pycache__/final_visual_check.cpython-314.pyc',
                 'review/__pycache__/check.cpython-314.pyc']:
        p = work / name; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b'rebuildable'); disposable.append(p)
    kept = []
    for name in ['review/actual-listening.md', 'review-gates/crops/review.html',
                 'revisions/layout/unique.musicxml', 'scratch/unknown.backup',
                 'versions/one/structure.json', 'versions/one/rhythm-review.json',
                 'chunks/one/unknown.json',
                 'review/audit.py', 'review/验收报告.md']:
        p = work / name; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b'keep'); kept.append(p)
    # Both direct evidence and files in an older publication stay protected.
    life.write(work/'records/old/receipt.json', {
        'delivery': str(work/'review'),
        'files': [{'path': '验收报告.md'}],
        'evidence': [{'path': str(work/'review/audit.py')}],
    })
    finish(work, confirmed=True, statement='结束', task_root=root/'tasks')
    assert all(not p.exists() for p in disposable)
    assert all(p.exists() for p in kept)


def test_finish_cleans_complete_cache_hardlink_groups_only(completed):
    root, work, original, _, evidence, _, _ = completed
    first = work/'prepared-scores/one/engraving.musicxml'
    second = work/'scenes/one/engraving.musicxml'
    first.parent.mkdir(parents=True); second.parent.mkdir(parents=True)
    first.write_bytes(b'derived'); os.link(first, second)
    unknown = work/'scenes/one/unknown.wav'
    os.link(original, unknown)
    audit = work/'scenes/one/protected.json'
    os.link(evidence, audit)
    # One candidate itself is protected by an input ledger: keep both links.
    protected = work/'scenes/one/source.musicxml'
    twin = work/'scenes/one/normalized.musicxml'
    protected.write_bytes(b'input'); os.link(protected, twin)
    other = root/'tasks/other'; other.mkdir()
    life.write(other/'inputs.json', life.sources([protected]))
    finish(work, confirmed=True, statement='结束', task_root=root/'tasks')
    assert not first.exists() and not second.exists()
    assert all(p.exists() for p in [original, unknown, evidence, audit, protected, twin])


def test_finish_preserves_input_still_used_by_an_active_task(completed):
    root, work, original, copied, _, _, _ = completed
    other = root/'tasks/active'; other.mkdir()
    life.write(other/'task.json', {'status': 'working'})
    life.register_inputs(other, life.sources([copied]))
    finish(work, confirmed=True, statement='结束', task_root=root/'tasks')
    assert copied.exists() and original.exists()
    life.validate_inputs(other)


def test_finish_discards_task_local_original_and_allows_same_receipt_retry(tmp_path):
    work = tmp_path/'tasks/example'; work.mkdir(parents=True)
    original = work/'input/original.wav'; original.parent.mkdir()
    original.write_bytes(b'original')
    life.register_inputs(work, life.sources([original]))
    life.write(work/'project.json', {'audio': 'input/original.wav'})
    movie = work/'renders/final.mov'; movie.parent.mkdir(); movie.write_bytes(b'video')
    target = life.publish(tmp_path, work, 'piece', 'example',
                          {'piece.mov': movie, 'piece.txt': movie}, policy='video')
    finish(work, confirmed=True, statement='结束并清理输入', task_root=tmp_path/'tasks')
    assert not original.exists() and (target/'piece.mov').exists()
    assert finish(work, confirmed=True, statement='结束并清理输入', task_root=tmp_path/'tasks')['removed_bytes'] == 0
    with pytest.raises(FileNotFoundError):
        life.validate_inputs(work)
