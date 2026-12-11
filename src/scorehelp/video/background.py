"""Detached local rendering, durable state and explicit on-demand status.

No polling messages, scheduled chat wakeups, task-end confirmation or cleanup.
"""
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import uuid

from scorehelp.core.lifecycle import read, write, render_lock, local
from scorehelp.core.settings import video_environment, video_python
from scorehelp.paths import ROOT


def now():
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def alive(pid):
    try: os.kill(pid,0); return True
    except PermissionError: return True  # Sandboxed read-only callers cannot signal an existing worker.
    except (OSError,TypeError): return False


def status(root):
    root=Path(root); pointer=root/'background-job.json'
    if not pointer.exists(): return {'stage':'none'}
    ref=read(pointer); directory=local(root,ref['directory'])
    current=read(directory/'status.json')
    if current['stage'] in ('queued','running','waiting-for-existing-render') and not alive(ref['pid']):
        current={**current,'recorded_stage':current['stage'],'stage':'interrupted'}
    return {**current,'pid':ref['pid'],'process_alive':alive(ref['pid']),
            'job':str(directory/'job.json'),'log':str(local(root,ref['log']))}


def authorized(project,branch):
    if branch=='compare':
        from .comparison import load, approval
        cfg,root=load(project); record=approval(cfg,root)
    elif branch=='video':
        from .ordinary import load_project, require_approval
        cfg=load_project(project);root=Path(cfg['_root']);record=require_approval(cfg)
    else: raise ValueError('Unknown video branch')
    return cfg,root,record['fingerprint']


def check_source_layouts(cfg, root, branch):
    """Reject source layout conflicts before reporting a successful launch."""
    from .engine.audio import probe
    sources = ([local(root, v['audio']) for v in cfg['versions']] if branch == 'compare'
               else [Path(m['audio']) for m in cfg['movements']])
    streams = [probe(source)['streams'][0] for source in sources]
    layouts = {(s['channels'], s.get('channel_layout') or 'unspecified') for s in streams}
    if len(layouts) != 1:
        raise ValueError('Different source channel layouts require explicit source adaptation; no automatic downmix')


def start(project,branch,resume=False,deliver=False,replace_video_receipt=None):
    project=Path(project).resolve();cfg,root,fingerprint=authorized(project,branch)
    if deliver and cfg.get('sync_mode')!='measure-window':
        raise ValueError('Automatic delivery requires measure-window mode; precise final review remains required')
    if replace_video_receipt:
        if branch!='compare' or not deliver or read(root/'task.json').get('receipt',{}).get('sha256')!=replace_video_receipt:
            raise ValueError('Replacement requires the current comparison delivery receipt')
    with render_lock(root/'records/background'):
        previous=status(root)
        if previous['stage'] in ('queued','running','rendered') and previous.get('process_alive'):
            raise ValueError('A detached job is already running; use status')
        # Check before returning a successful launch; the renderer takes its own lock.
        lock=root if branch=='compare' else root/'.score-sync/render'
        with render_lock(lock): check_source_layouts(cfg, root, branch)
        ident=uuid.uuid4().hex;directory=root/'records/background'/ident
        log=root/'logs'/('background-'+ident+'.log');log.parent.mkdir(parents=True,exist_ok=True)
        descriptor={'schema':'scorehelp-background-1','project':str(project),'branch':branch,
                    'fingerprint':fingerprint,'resume':bool(resume),'deliver':bool(deliver),'created_at':now()}
        if replace_video_receipt: descriptor['replace_video_receipt']=replace_video_receipt
        write(directory/'job.json',descriptor);write(directory/'status.json',{'stage':'queued','updated_at':now()})
        env=video_environment(require_node=True)
        env['PYTHONPATH']=str(ROOT/'src')+os.pathsep+env.get('PYTHONPATH','')
        try:
            with log.open('ab') as output:
                process=subprocess.Popen([str(video_python()),'-u','-m','scorehelp.video.background',str(directory/'job.json')],
                    stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.STDOUT,
                    env=env,cwd=ROOT,start_new_session=True,close_fds=True)
        except BaseException as exc:
            write(directory/'status.json',{'stage':'failed','error':str(exc),'updated_at':now()});raise
        write(root/'background-job.json',{'directory':str(directory.relative_to(root)),'log':str(log.relative_to(root)),'pid':process.pid})
        return {'stage':'launched','pid':process.pid,'job':str(directory/'job.json'),'log':str(log),
                'message':'Local background rendering continues after this chat turn. Query status when needed; cleanup requires explicit task-end confirmation.'}


def worker(path):
    path=Path(path);job=read(path);state_path=path.parent/'status.json'
    def update(stage,**extra): write(state_path,{'stage':stage,'updated_at':now(),**extra})
    try:
        update('running')
        _,_,current=authorized(job['project'],job['branch'])
        if current!=job['fingerprint']: raise ValueError('Production approval changed after launch')
        module='scorehelp.video.comparison' if job['branch']=='compare' else 'scorehelp.video.engine.cli'
        action='resume' if job['resume'] else 'render'
        subprocess.run([sys.executable,'-u','-m',module,action,'--project',job['project']],check=True)
        update('rendered')
        if job['deliver']:
            module='scorehelp.video.comparison' if job['branch']=='compare' else 'scorehelp.video.delivery'
            command = [sys.executable,'-u','-m',module,'deliver','--project',job['project']]
            if job.get('replace_video_receipt'): command.extend(['--replace-video',job['replace_video_receipt']])
            subprocess.run(command,check=True)
            update('delivered',completion='awaiting_confirmation')
    except BaseException as exc:
        update('failed',error=str(exc),checkpoints_retained=True)
        raise


if __name__=='__main__': worker(sys.argv[1])
