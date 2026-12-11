"""Conversation-confirmed task completion; no media runtime is needed."""
import argparse
import datetime
import json
import re
from contextlib import ExitStack
from pathlib import Path

from .lifecycle import (cleanup, digest, local, read, render_lock, safe_file,
                        validate_inputs, verify_delivery, write)

# Enumerated reproducible areas, never an entire workspace or arbitrary extension search.
VIDEO_AREAS = ('.score-sync', 'output', 'chunks', 'excerpts', 'layout', 'localization',
               'masters', 'previews', 'renders', 'versions', 'scenes', 'covers',
               'review', 'review-drafts', 'review-candidates', 'prepared-scores',
               'evidence', 'scratch', 'delivery-bundle')
SCORE_AREAS = ('scratch', 'raw', 'pages', 'crop_meta', 'input/omr_in')
MEDIA = {'.mov', '.mp4', '.m4a', '.wav', '.flac', '.mp3', '.f32', '.npz', '.gz', '.svg', '.png',
         '.jpg', '.jpeg', '.html', '.pdf', '.mei', '.musicxml'}
DERIVED_JSON = {'materials.json', 'geometry.json', 'score.json', 'events.json',
                'analysis.json', 'alignment-features.json', 'audio.json',
                'prepared.json', 'complete.json', 'draft-complete.json',
                'alignment-inputs.json', 'alignment-features-key.json',
                'engraving-dashes.json', 'engraving-hidden-beams.json',
                'engraving-hidden-spanners.json'}
TEMP_SCRIPTS = {'.py', '.sh', '.zsh'}
PROCESS_REPORTS = {'CONTINUE.md', 'omr_report.md', 'video_report.md',
                   '审查说明.md', '预览说明.md', '播放与版本说明.md', '验收报告.md'}


def candidates(workspace):
    workspace = Path(workspace).absolute()
    video = (workspace / 'comparison.json').exists() or (workspace / 'project.json').exists()
    result = []
    for name in VIDEO_AREAS if video else SCORE_AREAS:
        folder = local(workspace, name)
        for path in folder.rglob('*'):
            # Reject links before deleting any candidate, including linked directories.
            if path.is_symlink():
                raise ValueError(f'结束清理拒绝符号链接：{path}')
            if not path.is_file() or not path.stat().st_size:
                continue
            if (path.suffix.lower() in MEDIA | TEMP_SCRIPTS or
                    path.name in DERIVED_JSON | PROCESS_REPORTS or
                    (video and name == 'chunks' and re.fullmatch(r'\d+(?:-trim-\d+)?\.json', path.name)) or
                    (video and path.suffix == '.ffmetadata') or
                    ('__pycache__' in path.parts and path.suffix == '.pyc') or
                    (not video and path.suffix.lower() in {'.omr', '.mxl', '.json'}) or
                    (not video and name == 'scratch')):
                result.append(path)
    # Older tasks left one-off inspection scripts at the root or in records/revisions.
    # Do not treat arbitrary Markdown, unique revisions or backups as disposable.
    extras = list(workspace.iterdir())
    extras.extend(local(workspace, '__pycache__').rglob('*'))
    if video:
        for name in ('records', 'revisions'):
            extras.extend(local(workspace, name).rglob('*'))
    for path in extras:
        if path.is_symlink():
            raise ValueError(f'结束清理拒绝符号链接：{path}')
        if path.is_file() and path.stat().st_size and (
                path.suffix.lower() in TEMP_SCRIPTS or path.name in PROCESS_REPORTS or
                ('__pycache__' in path.parts and path.suffix == '.pyc')):
            result.append(path)
    return result


def protected_files(workspace, task_root=None, *, discard_own_inputs=False):
    """Include cross-task inputs and historical receipts, without editing their ledgers."""
    workspace = Path(workspace).absolute()
    if task_root is None:
        from scorehelp.core.settings import TASKS
        task_root = TASKS
    roots = {workspace, Path(task_root).absolute()}
    protected = {workspace / 'render.lock', workspace / '.score-sync/render/render.lock'}
    for root in roots:
        for ledger in root.rglob('inputs.json'):
            safe_file(ledger, root)
            if discard_own_inputs:
                statefile = ledger.parent / 'task.json'
                state = read(statefile) if statefile.exists() else {}
                if (ledger.parent == workspace or state.get('status') == 'retired' or
                        state.get('completion', {}).get('status') == 'closed'):
                    continue
            for item in read(ledger):
                protected.add(Path(item['source']).resolve())
                if item.get('copy'):
                    protected.add(local(ledger.parent, item['copy']).resolve())
        for receipt in root.rglob('receipt.json'):
            safe_file(receipt, root)
            protected.add(receipt.resolve())
            record = read(receipt)
            protected.update(Path(i['path']).resolve() for i in record.get('evidence', []))
            protected.update((Path(record['delivery']) / i['path']).resolve()
                             for i in record.get('files', []))
    # Source revisions are intentionally outside VIDEO_AREAS. Protect any explicit config
    # input too, including a custom score or audio placed inside a generated area.
    for name in ('project.json', 'comparison.json'):
        if discard_own_inputs:
            continue
        config = workspace / name
        if not config.exists():
            continue
        cfg = read(config)
        for entry in [cfg, *cfg.get('movements', []), *cfg.get('versions', [])]:
            for key in ('score', 'pdf', 'audio'):
                if entry.get(key):
                    protected.add((workspace / entry[key]).resolve())
    return protected


def input_candidates(workspace, task_root=None):
    """Only task-local ledger inputs; external originals are outside finish's scope."""
    workspace = Path(workspace).absolute()
    protected = protected_files(workspace, task_root, discard_own_inputs=True)
    result = {}
    for item in read(workspace / 'inputs.json'):
        paths = [Path(item['source']).absolute()]
        if item.get('copy'):
            paths.append(local(workspace, item['copy']))
        for path in paths:
            if not path.is_relative_to(workspace) or not path.exists():
                continue
            safe_file(path, workspace)
            if path.resolve() not in protected and path.stat().st_nlink == 1:
                if digest(path) != item['sha256']:
                    raise ValueError(f'输入改变，禁止结束清理：{path}')
                result[path] = item['sha256']
    return result


def discard_inputs(workspace, paths):
    require_confirmation(workspace)
    task = read(workspace / 'task.json')
    marker = task.get('discarded_inputs', {})
    known = marker.get('paths', {}) if marker.get('receipt_sha256') == task['receipt']['sha256'] else {}
    task['discarded_inputs'] = {
        'receipt_sha256': task['receipt']['sha256'],
        'inputs_ledger_sha256': digest(workspace / 'inputs.json'),
        'paths': {**known, **{str(p): sha for p, sha in paths.items()}},
        'statement': task['completion']['statement'], 'status': 'discarding',
    }
    # Authorize the exact hashes before unlinking so an interrupted finish can retry.
    write(workspace / 'task.json', task)
    for path, sha in paths.items():
        safe_file(path, workspace)
        if path.stat().st_nlink != 1 or digest(path) != sha:
            raise ValueError(f'输入在清理前改变：{path}')
        path.unlink()
    task = read(workspace / 'task.json')
    task['discarded_inputs']['status'] = 'complete'
    write(workspace / 'task.json', task)


def require_confirmation(workspace):
    task = read(Path(workspace) / 'task.json')
    closure = task.get('completion', {})
    if (closure.get('status') not in {'confirmed', 'closed'} or
            not closure.get('statement', '').strip() or
            closure.get('receipt_sha256') != task.get('receipt', {}).get('sha256')):
        raise ValueError('尚未在会话中确认任务结束；先询问用户，得到肯定答复后运行 scoreflow finish --confirmed --statement 原话')


def confirmed_cleanup(workspace, candidates=(), protected=(), apply=True):
    # Validate corruption first, then refuse premature deletion.
    verify_delivery(workspace)
    if apply:
        require_confirmation(workspace)
    return cleanup(workspace, candidates, protected, apply=apply)


def finish(workspace, *, confirmed=False, statement='', task_root=None):
    workspace = Path(workspace).absolute()
    local(workspace, '.')
    if confirmed and not statement.strip():
        raise ValueError('必须记录用户在会话中确认任务结束的原话')
    with ExitStack() as stack:
        stack.enter_context(render_lock(workspace))
        if (workspace / 'project.json').exists():
            stack.enter_context(render_lock(workspace / '.score-sync/render'))
        verify_delivery(workspace)
        validate_inputs(workspace, allow_discarded=True)
        protected = protected_files(workspace, task_root)
        paths = candidates(workspace)
        # Preflight the entire bounded list before recording confirmation or deleting.
        listing = cleanup(workspace, paths, protected, apply=False)
        size = sum(Path(p).stat().st_size for p in listing['candidates'])
        inputs = input_candidates(workspace, task_root)
        input_size = sum(path.stat().st_size for path in inputs)
        task = read(workspace / 'task.json')
        if not confirmed:
            return {'status': 'awaiting_confirmation', 'question': '最终文件已输出，这个任务是否结束？确认结束后将清理中间文件。',
                    'candidate_files': len(listing['candidates']) + len(inputs), 'candidate_bytes': size + input_size}
        task['completion'] = {'status': 'confirmed', 'statement': statement.strip(),
                              'confirmed_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
                              'receipt_sha256': task['receipt']['sha256']}
        write(workspace / 'task.json', task)
        result = confirmed_cleanup(workspace, paths, protected, apply=True)
        verify_delivery(workspace)
        validate_inputs(workspace, allow_discarded=True)
        discard_inputs(workspace, inputs)
        validate_inputs(workspace, allow_discarded=True)
        task = read(workspace / 'task.json')
        task['completion'].update(status='closed', cleaned_bytes=size + input_size,
                                  note='中间文件及任务内输入已清理；保留最终交付和必要记录。重做需重新提供输入、准备及审核。')
        write(workspace / 'task.json', task)
        return {'status': 'closed', 'removed_files': len(result['candidates']) + len(inputs), 'removed_bytes': size + input_size,
                'delivery': verify_delivery(workspace)['delivery']}


def main(argv=None):
    parser = argparse.ArgumentParser(description='最终文件输出后，先在会话中询问任务是否结束；肯定答复后清理中间文件。')
    parser.add_argument('--project', type=Path, required=True, help='任务目录或 job.json/project.json/comparison.json')
    parser.add_argument('--confirmed', action='store_true', help='仅收到用户在会话中的肯定答复后使用')
    parser.add_argument('--statement', default='', help='用户确认结束的实际原话')
    args = parser.parse_args(argv)
    workspace = args.project.parent if args.project.is_file() else args.project
    print(json.dumps(finish(workspace, confirmed=args.confirmed, statement=args.statement), ensure_ascii=False, indent=2))
