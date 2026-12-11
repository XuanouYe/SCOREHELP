"""OMR adapter: upstream tools are code, task directories are explicit inputs."""
import os
from pathlib import Path
import sys
from scorehelp.core.settings import ROOT, REPO, OMR_SKILL as SKILL, TASKS, config
from scorehelp.core.process import run as logged_run


def run(args, **kwargs):
    return logged_run(args, cwd=ROOT, header=False, **kwargs)


def tool(name, *args, python=None, **kwargs):
    module = Path(name).stem
    if Path(name).name != name or not (ROOT / 'src/scorehelp/score/tools' / (module + '.py')).is_file():
        raise ValueError('Unknown score tool')
    run([python or sys.executable, '-m', 'scorehelp.score.tools.' + module, *args], **kwargs)


def song_path(value):
    path = Path(value).resolve()
    # Read-only compatibility for retained examples, not a new-task location.
    modern = path.is_relative_to(TASKS.resolve())
    legacy = path.parent == (SKILL / 'songs').resolve()
    if not (modern or legacy) or not (path / 'job.json').is_file():
        raise ValueError('请使用 prepare 返回的曲目目录。')
    return path


def configure_process(required=(), task_id=None):
    cfg = config(required)
    if task_id and cfg.get("WORK_DIR"):
        cfg["WORK_DIR"] = str(Path(cfg["WORK_DIR"]) / task_id)
    if cfg.get('JAVA_HOME'):
        os.environ['JAVA_HOME'] = cfg['JAVA_HOME']
    prefixes = [cfg[k] + ('/bin' if k == 'JAVA_HOME' else '') for k in ('JAVA_HOME', 'POPPLER_BIN') if cfg.get(k)]
    os.environ['PATH'] = os.pathsep.join(prefixes + [os.environ.get('PATH', '')])
    os.environ['PADDLE_PDX_CACHE_HOME'] = str(ROOT / '.runtime/paddlex')
    os.environ['HF_HOME'] = str(ROOT / '.runtime/huggingface')
    os.environ['PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK'] = 'True'
    if cfg.get('WORK_DIR'): os.environ['SCOREFLOW_WORK_DIR'] = cfg['WORK_DIR']
    return cfg
