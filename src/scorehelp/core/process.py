"""Shared command logging; caller chooses interpreter, environment and cwd."""
import json
from pathlib import Path
import subprocess


def run(args, log=None, timeout=None, cwd=None, env=None, header=True):
    args = list(map(str, args))
    print('+', ' '.join(args), flush=True)
    if log is None:
        return subprocess.run(args, cwd=cwd, env=env, timeout=timeout, check=True)
    log = Path(log); log.parent.mkdir(parents=True, exist_ok=True)
    with log.open('w') as out:
        if header: out.write(json.dumps(args, ensure_ascii=False) + '\n')
        out.flush()
        if timeout is not None:
            result = subprocess.run(args, stdout=out, stderr=subprocess.STDOUT, cwd=cwd, env=env, timeout=timeout)
            result.check_returncode()
        else:
            with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=cwd, env=env, bufsize=1) as proc:
                try:
                    for line in proc.stdout:
                        print(line, end='', flush=True); out.write(line); out.flush()
                    code = proc.wait()
                except BaseException:
                    proc.terminate(); proc.wait(); raise
                if code:
                    raise subprocess.CalledProcessError(code, args)
