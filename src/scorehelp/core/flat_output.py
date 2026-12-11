"""Flat user output with collision-safe paired names and task-owned receipts."""
from pathlib import Path
import os
import errno
import shutil
import uuid
from .lifecycle import local,write,digest,state,render_lock,xml_check,read,receipt,safe_file


def filename_stem(value):
    if not isinstance(value,str) or not value.strip() or any(c in value for c in '/\\\r\n\0') or value.strip() in ('.','..'):
        raise ValueError('Invalid output title')
    return value.strip()


def replacement_targets(workspace, base, expected_receipt, staged):
    current = read(workspace/'task.json').get('receipt', {})
    if current.get('sha256') != expected_receipt:
        raise ValueError('替换目标收据已变更')
    prior = receipt(workspace)
    if prior.get('policy') != 'video' or Path(prior['delivery']) != base:
        raise ValueError('只能替换本任务在 output 中交付的视频')
    targets = {}
    for item in prior['files']:
        path = safe_file(local(base, item['path']), base)
        if path.parent != base or digest(path) != item['sha256']:
            raise ValueError('替换前核对发现已交付文件有变化')
        targets[path.suffix.lower()] = path
    if set(targets) != set(staged) or staged['.txt'][1] != digest(targets['.txt']):
        raise ValueError('替换视频要求同名章节TXT逐字节一致')
    return targets


def publish_flat(root,workspace,title,files,checks,evidence,date,*,kind='video',replace_video_receipt=None):
    base=local(root,'output');base.mkdir(exist_ok=True)
    names=list(files)
    if kind == 'video' and (len(names)!=2 or {Path(n).suffix.lower() for n in names}!={'.mov','.txt'}):
        raise ValueError('视频交付只含一个MOV及一个章节TXT')
    if kind == 'ebook' and (len(names)!=1 or Path(names[0]).suffix.lower()!='.epub'):
        raise ValueError('电子书交付只含一个EPUB')
    if kind == 'musicxml' and (len(names)!=1 or Path(names[0]).suffix.lower()!='.musicxml'):
        raise ValueError('曲谱交付只含一个MusicXML')
    if kind not in ('video','ebook','musicxml'):
        raise ValueError('未知平铺交付策略')
    stem=filename_stem(title);record_dir=local(workspace,'records/delivery/'+uuid.uuid4().hex)
    stage=record_dir/'staging';stage.mkdir(parents=True)
    refs=[]
    staged={}
    for name,source in files.items():
        suffix=Path(name).suffix.lower();source=Path(source)
        if not source.is_file() or not source.stat().st_size:raise ValueError('缺少或空交付文件')
        dest=stage/('artifact'+suffix);sha=digest(source)
        shutil.copy2(source,dest)
        if digest(dest)!=sha:raise ValueError('归档校验失败')
        if kind == 'musicxml':xml_check(dest)
        staged[suffix]=(dest,sha)
    with render_lock(root/'.runtime/locks/publication'):
        if replace_video_receipt:
            targets = replacement_targets(workspace, base, replace_video_receipt, staged)
        else:
            serial=1
            while True:
                candidate=stem if serial==1 else f'{stem}（版本{serial:02d}）'
                targets={ext:base/(candidate+ext) for ext in staged}
                reserved = ('.mov','.txt','.png','.psd') if kind == 'video' else ('.epub',) if kind == 'ebook' else ('.musicxml',)
                if not any((base/(candidate+ext)).exists() for ext in reserved):break
                serial+=1
        backup = stage/'previous.mov'
        published=[]
        replaced=False
        try:
            for ext,(source,sha) in staged.items():
                target=targets[ext]
                if replace_video_receipt:
                    if ext == '.mov':
                        os.link(target, backup)
                        source.replace(target)
                        replaced=True
                else:
                    try:
                        os.link(source,target);published.append(target)
                    except OSError as exc:
                        if exc.errno!=errno.EXDEV:raise
                        with target.open('xb') as destination:
                            published.append(target)
                            with source.open('rb') as stream:shutil.copyfileobj(stream,destination)
                        if digest(target)!=sha:raise ValueError('Cross-device publication copy mismatch')
                refs.append({'path':target.name,'sha256':sha,'bytes':target.stat().st_size})
            receipt_path=record_dir/'receipt.json'
            prior = {'replaces_video_receipt_sha256':replace_video_receipt} if replace_video_receipt else {}
            write(receipt_path,{'schema':3,'status':'accepted','policy':kind,'workspace':str(workspace),
                'delivery':str(base),'completed_date':date,'files':refs,
                'inputs_ledger_sha256':digest(workspace/'inputs.json'),
                'checks':['readable','sha256-copy-match',*checks],'evidence':list(evidence), **prior})
            state(workspace,'accepted',receipt={'path':str(receipt_path),'sha256':digest(receipt_path)},
                cleanup={'status':'pending'},completion={'status':'awaiting_confirmation','question':'最终文件已输出，这个任务是否结束？'})
        except BaseException:
            if replaced:
                backup.replace(targets['.mov'])
            else:
                backup.unlink(missing_ok=True)
            for p in published:p.unlink()
            raise
    try:
        for source,_ in staged.values():source.unlink(missing_ok=True)
        backup.unlink(missing_ok=True)
        stage.rmdir()
    except OSError:pass  # Accepted output remains valid; task-owned staging can be retried.
    return base
