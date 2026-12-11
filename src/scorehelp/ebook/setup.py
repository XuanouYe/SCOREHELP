"""Reproducible local dependencies; no task data or API credentials."""
import hashlib
import io
import json
import subprocess
import sys
import ssl
import tarfile
import urllib.request
import zipfile
from pathlib import Path
from scorehelp.paths import ROOT
from scorehelp.core.lifecycle import write
from scorehelp.core.settings import settings, path

EPUBCHECK_URL='https://github.com/w3c/epubcheck/releases/download/v5.4.0/epubcheck-5.4.0.zip'
EPUBCHECK_SHA='33350c61038e71dfb3d45a76aed04bf5481e6d5500cb780f6e98db8bbd15a28c'
LLAMA_URL='https://github.com/ggml-org/llama.cpp/releases/download/b12068/llama-b12068-bin-macos-arm64.tar.gz'
LLAMA_SHA='0b12600a3f04acc4d74e876cbe4ca70be8fe04093bb19d825828bb4f49048936'


def llama():
    import certifi
    target=ROOT/'.runtime/ebook-tools/llama'
    with urllib.request.urlopen(LLAMA_URL,timeout=120,context=ssl.create_default_context(cafile=certifi.where())) as response:
        data=response.read()
    if hashlib.sha256(data).hexdigest()!=LLAMA_SHA: raise ValueError('llama.cpp 下载哈希不匹配')
    target.mkdir(parents=True,exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        archive.extractall(target,filter='data')
    binaries=list(target.rglob('llama-server'))
    if len(binaries)!=1: raise ValueError('llama.cpp 包结构改变')
    sources=ROOT/'maintenance/ebook-sources.json'
    record=json.loads(sources.read_text()) if sources.exists() else {}
    record['llama.cpp']={'url':LLAMA_URL,'archive_sha256':LLAMA_SHA,'binary':str(binaries[0].relative_to(ROOT))}
    write(sources,record)
    print(binaries[0])


def epubcheck():
    target=ROOT/'.runtime/ebook-tools/epubcheck'
    if (target/'epubcheck.jar').exists(): return
    import certifi
    with urllib.request.urlopen(EPUBCHECK_URL,timeout=120,context=ssl.create_default_context(cafile=certifi.where())) as response:
        data=response.read()
    if hashlib.sha256(data).hexdigest()!=EPUBCHECK_SHA:
        raise ValueError('EPUBCheck 下载哈希不匹配')
    target.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for member in archive.infolist():
            parts=Path(member.filename).parts[1:]
            if not parts: continue
            rel=Path(*parts)
            if rel.is_absolute() or '..' in rel.parts: raise ValueError('ZIP 越界')
            dest=target/rel
            if member.is_dir(): dest.mkdir(parents=True,exist_ok=True)
            else:
                dest.parent.mkdir(parents=True,exist_ok=True)
                dest.write_bytes(archive.read(member))
    if not (target/'epubcheck.jar').is_file(): raise ValueError('EPUBCheck 包结构改变')
    write(ROOT/'maintenance/ebook-sources.json',{'marker':{'repository':'https://github.com/datalab-to/marker','version':'2.1.0'},
        'epubcheck':{'url':EPUBCHECK_URL,'archive_sha256':EPUBCHECK_SHA,'jar_sha256':hashlib.sha256((target/'epubcheck.jar').read_bytes()).hexdigest()}})


def main():
    cfg=settings().get('ebook',{})
    python=Path(path(cfg.get('python','.runtime/ebook/bin/python')))
    if not python.exists():
        creator=cfg.get('setup_python',sys.executable)
        subprocess.run([creator,'-m','venv',str(python.parent.parent)],check=True)
    lock=ROOT/'requirements/ebook.lock'
    requirements=lock if lock.is_file() else ROOT/'requirements/ebook.txt'
    subprocess.run([str(python),'-m','pip','install','--cache-dir',str(ROOT/'.runtime/pip-cache'),'-r',str(requirements)],check=True)
    subprocess.run([str(python),'-m','scorehelp.ebook.setup','--epubcheck-only'],check=True)
    if not Path(path(cfg.get('llama_server','.runtime/ebook-tools/llama/llama-b12068/llama-server'))).is_file():
        subprocess.run([str(python),'-m','scorehelp.ebook.setup','--llama-only'],check=True)
    print('电子书依赖已安装；模型权重会在首次 OCR 时下载。')


if __name__=='__main__':
    if '--epubcheck-only' in sys.argv: epubcheck()
    elif '--llama-only' in sys.argv: llama()
    else: main()
