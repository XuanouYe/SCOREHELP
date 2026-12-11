"""Files which invalidate production review when implementation/configuration changes."""
from scorehelp.paths import ROOT, PACKAGE
from .lifecycle import digest

def implementation_refs():
    files = [p for p in PACKAGE.rglob('*') if p.is_file() and '__pycache__' not in p.parts]
    files += [ROOT / 'config/tools.json', ROOT / 'requirements/video.lock']
    refs = {str(p.relative_to(ROOT)): digest(p) for p in sorted(files) if p.is_file()}
    from .settings import config_file, video_environment, video_python
    selected = config_file()
    if selected.is_file(): refs['selected_configuration'] = digest(selected)
    import hashlib, json
    env = video_environment()
    refs['effective_tools'] = hashlib.sha256(json.dumps({'python': str(video_python()), 'PATH': env['PATH'], 'chrome': env.get('SCORE_SYNC_CHROME')}, sort_keys=True).encode()).hexdigest()
    return refs
