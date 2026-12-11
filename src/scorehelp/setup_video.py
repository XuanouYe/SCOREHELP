"""Rebuild an isolated video environment at its configured location; never move it."""
import shutil, subprocess
from scorehelp.core.settings import video_python, video_environment
from scorehelp.paths import ROOT

def main():
    python = video_python()
    uv = shutil.which('uv')
    if not uv: raise ValueError('Install uv before setup-video')
    env = video_environment(require_node=True)
    if not python.exists():
        subprocess.run([uv, 'venv', '--python', '3.14', str(python.parent.parent)], env=env, check=True)
    subprocess.run([uv, 'pip', 'install', '--python', str(python), '-r', str(ROOT / 'requirements/video.lock')], env=env, check=True)
    print(python)
