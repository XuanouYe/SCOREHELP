"""Local fork provenance and reproducible build receipts; never commits or pushes."""
import argparse
import os
import subprocess
from scorehelp.paths import ROOT
from scorehelp.core.settings import config
from scorehelp.core.lifecycle import read, write, digest
from scorehelp.core.process import run

SOURCES = ROOT / 'maintenance/sources.json'


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()


def identity(repo):
    return {'commit': git(repo, 'rev-parse', 'HEAD'),
            'engine_tree': git(repo, 'rev-parse', 'HEAD:app/src'),
            'branch': git(repo, 'branch', '--show-current'),
            'remote': git(repo, 'remote', 'get-url', 'origin'),
            'working_tree': git(repo, 'status', '--porcelain')}


def check():
    data = read(SOURCES)['audiveris']; repo = ROOT / data['repository']
    actual = identity(repo); expected = data.get('build', {})
    problems = []
    for key in ('commit', 'engine_tree'):
        if actual[key] != expected.get(key): problems.append(f'{key} differs from last verified build')
    if actual['working_tree']: problems.append('fork working tree is not clean')
    for name, sha in expected.get('artifacts', {}).items():
        file = ROOT / name
        if not file.is_file() or digest(file) != sha: problems.append(f'build artifact changed: {name}')
    log = ROOT / expected.get('log', 'missing-build-log')
    if not log.is_file() or digest(log) != expected.get('log_sha256'): problems.append('build log changed or missing')
    if not expected.get('artifacts'): problems.append('no build artifacts recorded')
    return {'ok': not problems, 'actual': actual, 'problems': problems}


def build():
    data = read(SOURCES); repo = ROOT / data['audiveris']['repository']; source = identity(repo)
    if source['working_tree']: raise ValueError('Review and commit fork changes before recording a reproducible build')
    env = os.environ.copy(); env['JAVA_HOME'] = config(('JAVA_HOME',))['JAVA_HOME']
    env['GRADLE_USER_HOME'] = str(ROOT / '.runtime/gradle')
    command = ['./gradlew', '--offline', '--no-daemon', ':app:installDist', '-x', 'test']
    log = ROOT / 'maintenance/builds/audiveris-local-fork.log'
    run(command, cwd=repo, env=env, log=log)
    if identity(repo) != source: raise ValueError('Source changed during build; no receipt written')
    install = repo / 'app/build/install/app'
    artifacts = [f for f in install.rglob('*') if f.is_file()]
    data['audiveris']['build'] = dict(source, command=command, log=str(log.relative_to(ROOT)),
        log_sha256=digest(log), artifacts={str(f.relative_to(ROOT)): digest(f) for f in artifacts})
    write(SOURCES, data)
    return check()


def main(argv):
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['check', 'build'])
    args = parser.parse_args(argv)
    result = build() if args.action == 'build' else check()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not result['ok']: raise ValueError('Fork/build provenance check failed')
