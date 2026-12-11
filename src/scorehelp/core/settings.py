"""Single machine configuration; all relative paths resolve from the project root."""
import json
import os
from pathlib import Path
import shutil

from scorehelp.paths import ROOT
REPO = ROOT / 'github-com-hibikiwtnb-audiveris-bandscore-skill/work/audiveris-bandscore'
OMR_SKILL = REPO / 'skill'
VIDEO_SKILL = ROOT / 'skills/score-sync-video'
TASKS = ROOT / 'work/tasks'
CONFIG = ROOT / 'config/tools.json'


def config_file():
    return Path(path(os.environ.get('SCOREFLOW_CONFIG', CONFIG)))

def settings():
    selected = config_file()
    return json.loads(selected.read_text()) if selected.exists() else {}


def path(value):
    p = Path(value).expanduser()
    return str(p if p.is_absolute() else ROOT / p)


def config(required=()):
    values = settings().get('omr', {})
    cfg = {k: (v if k.endswith('_URL') else path(v)) for k, v in values.items() if v}
    missing = [k for k in required if not cfg.get(k)]
    if missing:
        raise ValueError('config/tools.json 缺少本命令需要的配置：' + ', '.join(missing))
    return cfg


def video_environment(require_node=False):
    env = os.environ.copy()
    cfg = settings().get('video', {})
    prefixes = [path(p) for p in cfg.get('path_prepend', [])]
    node = os.environ.get('SCOREFLOW_NODE') or cfg.get('node')
    if node:
        node = path(node)
        if not Path(node).is_file() or not os.access(node, os.X_OK) or Path(node).name != 'node':
            if require_node: raise ValueError(f'Node 配置不可执行：{node}；更新 SCOREFLOW_NODE 或 config/tools.json video.node')
        else:
            prefixes.insert(0, str(Path(node).parent))
    # Child workers inherit this environment; applying it again must not
    # change the approval fingerprint by duplicating configured prefixes.
    env['PATH'] = os.pathsep.join(dict.fromkeys(prefixes + env.get('PATH', '').split(os.pathsep)))
    if cfg.get('chrome'):
        env.setdefault('SCORE_SYNC_CHROME', path(cfg['chrome']))
    env['UV_PYTHON_INSTALL_DIR'] = str(ROOT / '.runtime/video-python')
    env['UV_CACHE_DIR'] = str(ROOT / '.runtime/uv-cache')
    env['UV_SYSTEM_CERTS'] = 'true'
    return env


def video_tools():
    env = video_environment(require_node=True)
    return {name: shutil.which(name, path=env['PATH']) for name in ('node', 'ffmpeg', 'ffprobe')}


def check_workspace(folder):
    folder = Path(folder).absolute()
    if any(p.is_symlink() for p in (folder, *folder.parents)):
        raise ValueError('任务目录不得通过符号链接定位')
    resolved = folder.resolve()
    for forbidden in (ROOT / 'src', REPO.parent.parent, VIDEO_SKILL, ROOT / '.runtime', ROOT / 'output', ROOT / 'input'):
        if resolved.is_relative_to(forbidden.resolve()):
            raise ValueError('新任务不能置于源码、环境、原件或交付目录')
    if resolved == ROOT: raise ValueError('项目根不能用作任务目录')


def video_python():
    return Path(path(settings().get('video', {}).get('python', '.runtime/video/bin/python')))
