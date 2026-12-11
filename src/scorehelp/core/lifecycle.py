"""Task I/O, immutable delivery receipts, publication policies and bounded cleanup."""
import datetime
import fcntl
import hashlib
import json
import re
import shutil
import uuid
import xml.etree.ElementTree as ET
from collections import defaultdict
from contextlib import contextmanager
from pathlib import Path
from zoneinfo import ZoneInfo


def digest(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def read(path):
    return json.loads(Path(path).read_text())


def write(path, data):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.' + uuid.uuid4().hex + '.tmp')
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def render_lock(root):
    root = Path(root).absolute(); local(root, '.')
    root.mkdir(parents=True, exist_ok=True)
    with (root / 'render.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def local(root, name):
    root = Path(root).absolute(); rel = Path(name); p = root / rel
    if rel.is_absolute() or '..' in rel.parts or not p.resolve().is_relative_to(root.resolve()) or any(x.is_symlink() for x in (p, *p.parents)):
        raise ValueError(f'Unsafe task path / 拒绝符号链接或越界：{p}')
    return p


def safe_file(path, root):
    path = Path(path).absolute(); root = Path(root).absolute()
    try: p = local(root, path.relative_to(root))
    except ValueError: raise ValueError(f'拒绝符号链接或越界路径：{path}')
    if not p.is_file() or not p.stat().st_size:
        raise ValueError(f'缺少或空文件：{p}')
    return p


def xml_check(path):
    root = ET.parse(path).getroot()
    if root.tag != 'score-partwise' or not root.findall('part'):
        raise ValueError('交付 MusicXML 缺少声部')


def input_record(source, copy=None, workspace=None):
    source = Path(source).resolve()
    dest = Path(copy).resolve() if copy else source
    sha = digest(source)
    if digest(dest) != sha:
        raise ValueError('输入副本与来源哈希不符')
    return {'source': str(source), 'copy': str(dest.relative_to(Path(workspace).resolve())) if copy else None,
            'sha256': sha}


def sources(paths):
    return [input_record(p) for p in dict.fromkeys(paths) if p and Path(p).is_file()]


def register_inputs(workspace, records):
    """inputs.json is the sole input ledger. Never rewrite it during cleanup."""
    path = Path(workspace) / 'inputs.json'
    if path.exists() and read(path) != records:
        raise ValueError('输入登记已存在；新增/替换输入须建立新任务')
    write(path, records)


def validate_inputs(workspace, *, allow_discarded=False):
    records = read(Path(workspace) / 'inputs.json')
    discarded = {}
    if allow_discarded and (Path(workspace) / 'task.json').exists():
        task = read(Path(workspace) / 'task.json')
        marker = task.get('discarded_inputs', {})
        if (task.get('completion', {}).get('status') in {'confirmed', 'closed'} and
                marker.get('receipt_sha256') == task.get('receipt', {}).get('sha256') and
                marker.get('inputs_ledger_sha256') == digest(Path(workspace) / 'inputs.json')):
            discarded = marker.get('paths', {})
    for item in records:
        source = item['source']
        if not Path(source).is_absolute() or not isinstance(item['sha256'], str):
            raise ValueError('输入记录格式无效')
        # Source may have been disconnected; preserved copy is sufficient for replay.
        p = local(workspace, item['copy']) if item['copy'] else Path(source)
        if not item['copy'] and (Path(workspace)/'task.json').exists():
            from .relocation import publication_path
            p=publication_path(workspace,p)
        if not p.exists() and discarded.get(str(p.absolute())) == item['sha256']:
            continue
        if digest(p) != item['sha256']:
            raise ValueError('Input copy changed: ' + str(p))
    return records


def state(workspace, status, **extra):
    path = Path(workspace) / 'task.json'
    record = read(path) if path.exists() else {'workspace': str(Path(workspace).resolve())}
    record.update(status=status, **extra)
    write(path, record)
    return record


def receipt(workspace):
    task = read(Path(workspace) / 'task.json')
    ref = task['receipt']
    from .relocation import publication_path
    receipt_path=publication_path(workspace,ref['path'])
    if digest(receipt_path) != ref['sha256']:
        raise ValueError('交付收据改变')
    record = read(receipt_path)
    if record['workspace'] != str(Path(workspace).resolve()):
        raise ValueError('交付收据不属于当前任务')
    return record


def publish(root, workspace, title, ident, files, inputs=None, notes='', *, policy='standard', checks=(), evidence=(), replace_video_receipt=None):
    """All policies share staging, hash checks and exclusive publication lock."""
    root, workspace = Path(root).resolve(), Path(workspace).resolve()
    if inputs is not None: register_inputs(workspace, inputs)
    validate_inputs(workspace)
    date = datetime.datetime.now(ZoneInfo('Europe/Berlin')).strftime('%Y-%m-%d')
    slug = re.sub(r'[^\w-]+', '-', title).strip('-')[:70] or 'score'
    if not re.fullmatch(r'[\w-]+', str(ident)): raise ValueError('不安全的任务编号')
    if replace_video_receipt and policy != 'video': raise ValueError('仅视频交付支持替换')
    if policy in ('video', 'ebook', 'musicxml'):
        from .flat_output import publish_flat
        return publish_flat(root,workspace,title,files,checks,evidence,date,kind=policy,replace_video_receipt=replace_video_receipt)
    if policy in ('standard','comparison'):
        base=workspace/'records/score-delivery';name=uuid.uuid4().hex
    else:raise ValueError('未知交付策略')
    local(root, base.relative_to(root))
    base.mkdir(parents=True, exist_ok=True)
    target = base / name
    with render_lock(root / '.runtime/locks/publication'):
        if target.exists():raise ValueError('Delivery already exists; never overwrite accepted output')
        stage = base / ('.' + name + '-' + uuid.uuid4().hex + '.staging'); stage.mkdir()
        refs = []
        try:
            for name, source in files.items():
                if name in ('receipt.json', '使用说明.md'): raise ValueError('保留的交付文件名')
                dest = local(stage, name); source = Path(source)
                if not source.is_file() or not source.stat().st_size: raise ValueError(f'缺少或空文件：{source}')
                sha = digest(source); dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, dest)
                if digest(dest) != sha: raise ValueError('归档校验失败')
                if dest.suffix.lower() in ('.xml', '.musicxml'): xml_check(dest)
                refs.append({'path': name, 'sha256': sha, 'bytes': dest.stat().st_size})
            record = {'schema': 2, 'status': 'accepted', 'policy': policy, 'workspace': str(workspace),
                      'delivery': str(target), 'completed_date': date, 'files': refs,
                      'inputs_ledger_sha256': digest(workspace / 'inputs.json'),
                      'checks': ['readable', 'sha256-copy-match', *checks], 'evidence': list(evidence)}
            receipt_path = stage / 'receipt.json'
            write(receipt_path, record)
            stage.rename(target)
            receipt_path = target / 'receipt.json'
            state(workspace, 'accepted', receipt={'path': str(receipt_path), 'sha256': digest(receipt_path)}, cleanup={'status': 'pending'}, completion={'status': 'awaiting_confirmation', 'question': '最终文件已输出，这个任务是否结束？'})
        except BaseException:
            # Unpublished staging is task-owned diagnostic data, not a delivery.
            failure = workspace / 'scratch' / stage.name
            failure.parent.mkdir(exist_ok=True)
            if stage.exists(): shutil.move(str(stage), failure)
            raise
    return target


def verify_delivery(workspace):
    workspace = Path(workspace).absolute()
    local(workspace, '.')
    task = read(workspace / 'task.json')
    if task.get('status') != 'accepted' or task.get('workspace') != str(workspace.resolve()):
        raise ValueError('任务未验收，不能清理或接续')
    record = receipt(workspace); target = Path(record['delivery'])
    if digest(workspace / 'inputs.json') != record['inputs_ledger_sha256']:
        raise ValueError('输入记录改变，禁止清理或接续')
    from .relocation import publication_path
    located=[]
    for item in record['files']:
        old=local(target,item['path']);actual=publication_path(workspace,old)
        if digest(safe_file(actual,actual.parent))!=item['sha256']:
            raise ValueError('交付文件改变，禁止清理或接续（验收后改变）')
        located.append((item,actual))
    for item in record.get('evidence', []):
        if digest(publication_path(workspace,item['path'])) != item['sha256']:
            raise ValueError('验收证据改变，需重新验收')
    parents={path.parent for _,path in located}
    if len(parents)==1:
        actual_target=next(iter(parents))
        record={**record,'delivery':str(actual_target),'files':[{**item,'path':path.name} for item,path in located]}
    return record


def cleanup(workspace, candidates=(), protected=(), apply=True):
    workspace = Path(workspace).absolute()
    record = verify_delivery(workspace)
    task = read(workspace / 'task.json')
    inputs = validate_inputs(workspace, allow_discarded=True)
    protected = {Path(p).resolve() for p in protected}
    protected |= {Path(i['source']).resolve() for i in inputs}
    protected |= {local(workspace, i['copy']).resolve() for i in inputs if i['copy']}
    protected.add(Path(task['receipt']['path']).resolve())
    protected |= {workspace / n for n in ('inputs.json', 'task.json', 'job.json', 'project.json', 'comparison.json')}
    protected |= {Path(i['path']).resolve() for i in record.get('evidence', [])}
    eligible, skipped = [], []
    linked = defaultdict(list)
    for value in dict.fromkeys(candidates):
        path = Path(value).absolute()
        if not path.exists() and not path.is_symlink(): continue
        safe_file(path, workspace)
        if path.resolve() in protected:
            skipped.append(str(path)); continue
        stat = path.stat()
        if stat.st_nlink != 1:
            linked[(stat.st_dev, stat.st_ino)].append(path)
        else:
            eligible.append(path)
    # Generated scene/excerpt caches share hard links. Unlink a group only when
    # every link is in this workspace's deletion list and none is protected.
    # An input, publication or unknown link outside the list keeps the whole group.
    for paths in linked.values():
        if all(path.stat().st_nlink == len(paths) for path in paths):
            eligible.extend(paths)
        else:
            skipped.extend(str(path) for path in paths)
    removed = []
    old = task.get('cleanup', {})
    try:
        if apply:
            for path in eligible:
                # Recheck immediately before unlink; never recursively remove directories.
                safe_file(path, workspace)
                path.unlink(); removed.append(str(path))
    finally:
        task['cleanup'] = {'status': 'complete' if apply and len(removed) == len(eligible) else 'listed' if not apply else 'partial',
                           'removed': list(dict.fromkeys(old.get('removed', []) + removed)),
                           'candidates': [str(p) for p in eligible], 'protected': skipped}
        write(workspace / 'task.json', task)
    return task['cleanup']
