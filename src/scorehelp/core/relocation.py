"""Recorded publication moves preserve immutable receipts and closed-task history."""
from pathlib import Path
import uuid
import os
from contextlib import ExitStack
from .lifecycle import read,write,digest,local,render_lock


def publication_path(workspace,path):
    path=Path(path);task=read(Path(workspace)/'task.json')
    ref=task.get('publication_locations')
    if not ref:return path
    manifest=Path(ref['path'])
    if digest(manifest)!=ref['sha256']:raise ValueError('Publication relocation record changed')
    entries=read(manifest)['moves'];seen=set();expected=[]
    while str(path) in entries:
        if str(path) in seen:raise ValueError('Cyclic publication relocation')
        seen.add(str(path));entry=entries[str(path)];path=Path(entry['destination'])
        expected.append(entry['sha256'])
    if expected and any(digest(path)!=sha for sha in expected):raise ValueError('Relocated publication changed')
    return path


def move_exclusive(source,destination):
    os.link(source,destination)
    try:source.unlink()
    except BaseException:
        destination.unlink();raise


def relocate(root,moves,statement,*,apply=False):
    """Preflight all exact moves, rename without overwrite, rollback on failure.

    `moves` explicitly maps original public files to flat output or task archives.
    No heuristic deletion or rewriting of receipts, ledgers or user media.
    """
    root=Path(root).resolve();output=local(root,'output');planned={};destinations=set()
    for source,destination in moves.items():
        source=Path(source).absolute();destination=Path(destination).absolute()
        local(root,source.relative_to(root));local(root,destination.relative_to(root))
        if not source.is_relative_to(output) or not source.is_file():raise ValueError('Move source must be an existing output file')
        if not (destination.parent==output or destination.is_relative_to(root/'work/tasks') and 'records' in destination.relative_to(root/'work/tasks').parts or destination.is_relative_to(root/'work/records')):raise ValueError('Move destination must be flat output or a task records archive')
        if source==destination:continue
        if destination.exists() or destination in destinations:raise ValueError('Relocation refuses an occupied destination')
        destinations.add(destination);planned[str(source)]={'destination':str(destination),'sha256':digest(source)}
    if not apply:return planned
    if not statement.strip():raise ValueError('Actual user relocation instruction required')
    # Preserve earlier move mappings when a publication is reorganized again.
    workspaces=[];merged={}
    for taskfile in (root/'work/tasks').rglob('task.json'):
        task=read(taskfile)
        if task.get('receipt') and task.get('workspace')==str(taskfile.parent.resolve()):
            old=task.get('publication_locations')
            if old:
                if digest(old['path'])!=old['sha256']:raise ValueError('Old relocation record changed')
                merged.update(read(old['path'])['moves'])
            receipt_path=publication_path(taskfile.parent,task['receipt']['path'])
            affected=str(receipt_path) in planned or task['receipt']['path'] in planned
            if receipt_path.exists():
                record=read(receipt_path)
                affected=affected or any(str(Path(record['delivery'])/f['path']) in planned for f in record['files'])
            ledger=taskfile.parent/'inputs.json'
            if ledger.exists():affected=affected or any(not item['copy'] and item['source'] in planned for item in read(ledger))
            if affected or old:workspaces.append((taskfile,task))
    merged.update(planned)
    folder=local(root,'work/records/output-migrations/'+uuid.uuid4().hex)
    manifest=folder/'manifest.json';done=[];updated=[]
    with ExitStack() as locks:
        for taskfile,_ in sorted(workspaces,key=lambda row:str(row[0])):locks.enter_context(render_lock(taskfile.parent))
        locks.enter_context(render_lock(root/'.runtime/locks/publication'))
        workspaces=[(f,read(f)) for f,_ in workspaces]
        try:
            for source,item in planned.items():
                src=Path(source);dest=Path(item['destination'])
                if digest(src)!=item['sha256'] or dest.exists():raise ValueError('Publication changed during relocation')
                dest.parent.mkdir(parents=True,exist_ok=True);move_exclusive(src,dest);done.append((src,dest))
                if digest(dest)!=item['sha256']:raise ValueError('Move hash mismatch')
            write(manifest,{'schema':'scorehelp-output-relocations-1','statement':statement,'moves':merged})
            ref={'path':str(manifest),'sha256':digest(manifest)}
            for taskfile,task in workspaces:
                updated.append((taskfile,task));write(taskfile,{**task,'publication_locations':ref})
        except BaseException:
            for taskfile,task in reversed(updated):write(taskfile,task)
            for src,dest in reversed(done):src.parent.mkdir(parents=True,exist_ok=True);move_exclusive(dest,src)
            raise
    # Only directories made empty by these exact moves may be removed.
    parents={p for source in planned for p in Path(source).parents if p!=output and p.is_relative_to(output)}
    for directory in sorted(parents,key=lambda p:len(p.parts),reverse=True):
        try:directory.rmdir()
        except OSError:pass
    return {'moved_files':len(planned),'manifest':str(manifest)}


def main(argv=None):
    import argparse,json
    from scorehelp.paths import ROOT
    parser=argparse.ArgumentParser(description='明确清单迁移output；默认预检，--apply执行并记录路径映射')
    parser.add_argument('command',choices=['migrate'])
    parser.add_argument('--plan',type=Path,required=True)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--statement',default='')
    args=parser.parse_args(argv)
    print(json.dumps(relocate(ROOT,read(args.plan),args.statement,apply=args.apply),ensure_ascii=False,indent=2))
