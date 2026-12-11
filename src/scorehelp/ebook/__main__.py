"""CLI orchestration; AI review runs in the invoking Codex conversation, not an API."""
import argparse
import importlib.metadata
import json
import os
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

from scorehelp.paths import ROOT
from scorehelp.core.lifecycle import (digest, input_record, local, publish, read,
    register_inputs, render_lock, state, validate_inputs, write)
from scorehelp.core.settings import check_workspace, path, settings


def config():
    return settings().get('ebook', {})


def executable(name, default):
    value=config().get(name,default)
    return path(value) if '/' in value else (shutil.which(value) or value)


def load(folder):
    from pypdf import PdfReader
    root=Path(folder).absolute()
    local(root,'.'); validate_inputs(root)
    book=read(root/'book.json')
    if book['page_count']!=len(PdfReader(root/'input/book.pdf').pages):
        raise ValueError('页数与原始 PDF 不一致')
    if [p['number'] for p in book['pages']]!=list(range(1,book['page_count']+1)):
        raise ValueError('页清单必须覆盖每一物理页且按顺序排列')
    for page in book['pages']:
        n=page['number']
        expected={'raw':f'raw/p{n:04d}/p{n:04d}.md','text':f'text/p{n:04d}.md','image':f'pages/p{n:04d}.png'}
        if any(page.get(k)!=v for k,v in expected.items()):
            raise ValueError('页面来源路径被改动，不能替换或重复页映射')
    return root,book


def page_numbers(value,count):
    result=set()
    for part in value.split(','):
        bounds=part.split('-')
        if len(bounds)>2: raise ValueError('页码格式为 1,3-5')
        first=int(bounds[0]);last=int(bounds[-1])
        if not 1<=first<=last<=count: raise ValueError('页码越界')
        result.update(range(first,last+1))
    return sorted(result)


def prepare(source,project=None):
    from pypdf import PdfReader
    source=Path(source).expanduser().resolve()
    if source.suffix.lower()!='.pdf': raise ValueError('输入必须为 PDF')
    reader=PdfReader(source)
    if reader.is_encrypted: raise ValueError('请提供可读取的未加密 PDF')
    count=len(reader.pages)
    if not count: raise ValueError('PDF无页面')
    root=Path(project).absolute() if project else ROOT/'work/tasks/ebook'/uuid.uuid4().hex[:12]
    check_workspace(root)
    if root.exists(): raise ValueError('任务目录已存在；恢复时直接使用该目录')
    root.mkdir(parents=True)
    for name in ('input','raw','text','pages','review','scratch','logs'):
        (root/name).mkdir()
    copy=root/'input/book.pdf';shutil.copy2(source,copy)
    register_inputs(root,[input_record(source,copy,root)])
    pages=[{'number':i,'raw':f'raw/p{i:04d}/p{i:04d}.md','text':f'text/p{i:04d}.md',
            'image':f'pages/p{i:04d}.png','join_next':False} for i in range(1,count+1)]
    write(root/'book.json',{'schema':1,'kind':'ebook','title':source.stem,'author':'','language':'und',
                          'page_count':count,'pages':pages,'chapters':[]})
    state(root,'working',kind='ebook')
    return {'project':str(root),'pages':count,'next':'ocr；render；逐页校对 text/；填写 book.json 元数据与章节；review-page；review-book；build；verify；deliver'}


def render(root,book,numbers):
    for number in numbers:
        page=book['pages'][number-1];image=local(root,page['image'])
        if not image.exists():
            subprocess.run([executable('pdftoppm','/opt/homebrew/bin/pdftoppm'),'-f',str(number),'-l',str(number),
                            '-r','160','-singlefile','-png',str(root/'input/book.pdf'),str(image.with_suffix(''))],check=True)
    return {'images':[str(local(root,book['pages'][i-1]['image'])) for i in numbers]}


def page_binding(root,book,page):
    checkpoint=read(local(root,page['raw']).parent/'complete.json')
    if checkpoint['raw_sha256']!=digest(local(root,page['raw'])): raise ValueError('原始OCR页被修改')
    return {'source_sha256':digest(root/'input/book.pdf'),'page':page['number'],
            'raw_sha256':digest(local(root,page['raw'])),'text_sha256':digest(local(root,page['text'])),
            'image_sha256':digest(local(root,page['image'])),'join_next':page.get('join_next',False)}


def review_page(root,book,number,note,blank=False):
    page=book['pages'][number-1]
    if not note.strip(): raise ValueError('必须记录实际对照原页的校对依据')
    text=local(root,page['text']).read_text()
    if not text.strip() and not blank: raise ValueError('空页必须通过 --blank 明确记录已看原页为空白')
    if blank and text.strip(): raise ValueError('非空文字页不能标为空白页')
    write(root/f'review/p{number:04d}.json',{**page_binding(root,book,page),
        'reviewer':'current-codex-session','note':note.strip(),'blank':blank,'unresolved':[]})
    return {'reviewed_page':number}


def fingerprint(root,book,include_reviews=True):
    records={'book.json':digest(root/'book.json'),'inputs.json':digest(root/'inputs.json'),
             'ocr-engine.json':digest(root/'ocr-engine.json')}
    # Include extracted assets, since changing an illustration must invalidate validation.
    for area in ('raw','text','pages'):
        for item in sorted((root/area).rglob('*')):
            if item.is_file():
                safe=local(root,item.relative_to(root));records[str(item.relative_to(root))]=digest(safe)
    if include_reviews:
        for page in book['pages']:
            name=f'review/p{page["number"]:04d}.json'
            record=read(local(root,name))
            binding=page_binding(root,book,page)
            if any(record.get(k)!=v for k,v in binding.items()) or record.get('unresolved')!=[] or not record.get('note','').strip():
                raise ValueError(f'第 {page["number"]} 页审核缺失或已失效')
            records[name]=digest(local(root,name))
    return records


def review_book(root,book,note):
    from .epub import chapter_ranges
    if not note.strip(): raise ValueError('需记录实际目录层级、阅读顺序、跨页段落、脚注图片与元数据核查依据')
    chapter_ranges(book)
    write(root/'review/book.json',{'files':fingerprint(root,book),'reviewer':'current-codex-session',
        'note':note.strip(),'unresolved':[]})
    return {'reviewed_book':True}


def require_review(root,book):
    record=read(root/'review/book.json')
    if record.get('files')!=fingerprint(root,book) or record.get('unresolved')!=[]:
        raise ValueError('整书审核已失效；完成页面及目录复核后重新 review-book')
    return digest(root/'review/book.json')


def build_book(root,book):
    from .epub import build
    binding=require_review(root,book)
    output=root/'scratch/book.epub'
    report=build(root,book,output)
    write(root/'build.json',{'review_sha256':binding,'epub_sha256':digest(output),
        'implementation':implementation(),'checks':report})
    # A browser-readable preview shares the exact XHTML and assets in the EPUB.
    import zipfile
    with zipfile.ZipFile(output) as archive:
        for name in archive.namelist():
            dest=local(root,'scratch/preview/'+name);dest.parent.mkdir(parents=True,exist_ok=True)
            dest.write_bytes(archive.read(name))
    return {'epub':str(output),'preview':str(root/'scratch/preview/EPUB/nav.xhtml'),
            'next':'用浏览器检查实际 XHTML 排版后 preview-review；verify；deliver','checks':report}


def implementation():
    return {p.name:digest(p) for p in sorted(Path(__file__).parent.glob('*.py'))}


def preview_binding(root,book):
    require_review(root,book)
    output=root/'scratch/book.epub'
    build=read(root/'build.json')
    if build.get('implementation')!=implementation():
        raise ValueError('电子书实现改变；须重新构建并核查排版')
    if build['review_sha256']!=digest(root/'review/book.json') or build['epub_sha256']!=digest(output):
        raise ValueError('构建已失效，须重新 build')
    # Preview must be byte-identical to the book being approved, with no edited CSS/XHTML.
    import zipfile
    with zipfile.ZipFile(output) as archive:
        for name in archive.namelist():
            if local(root,'scratch/preview/'+name).read_bytes()!=archive.read(name):
                raise ValueError('预览文件与 EPUB 不一致')
    return {'epub_sha256':digest(output),'build_sha256':digest(root/'build.json')}


def verify(root,book):
    from .epub import validate
    binding=preview_binding(root,book)
    visual=read(root/'review/preview.json')
    if any(visual.get(k)!=v for k,v in binding.items()) or not visual.get('note','').strip():
        raise ValueError('当前EPUB缺少实际排版审核')
    checks=validate(root/'scratch/book.epub')
    java=executable('java','java'); jar=executable('epubcheck_jar','.runtime/ebook-tools/epubcheck/epubcheck.jar')
    if not Path(jar).is_file(): raise ValueError('缺少 EPUBCheck；配置 ebook.epubcheck_jar 后重新 verify')
    command=[java,'-jar',jar,str(root/'scratch/book.epub'),'--json',str(root/'logs/epubcheck.json')]
    result=subprocess.run(command,text=True,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    (root/'logs/epubcheck.log').write_text(result.stdout)
    if result.returncode: raise ValueError('EPUBCheck未通过；查看 logs/epubcheck.log')
    report=read(root/'logs/epubcheck.json')
    severe=[m for m in report.get('messages',[]) if m.get('severity') in ('ERROR','FATAL')]
    if severe: raise ValueError('EPUBCheck包含错误')
    evidence=fingerprint(root,book)
    for name in ('review/book.json','review/preview.json','build.json','logs/epubcheck.json','logs/epubcheck.log'):
        evidence[name]=digest(root/name)
    write(root/'validation.json',{'files':evidence,'epub_sha256':digest(root/'scratch/book.epub'),
        'checks':checks,'epubcheck':True,'warnings':[m for m in report.get('messages',[]) if m.get('severity')=='WARNING']})
    return read(root/'validation.json')


def deliver(root,book):
    require_review(root,book)
    preview_binding(root,book)
    validation=read(root/'validation.json')
    if not validation.get('epubcheck') or validation['epub_sha256']!=digest(root/'scratch/book.epub'):
        raise ValueError('EPUB验收缺失或失效')
    for name,sha in validation['files'].items():
        if digest(local(root,name))!=sha: raise ValueError('验收证据改变：'+name)
    if any(validation['files'].get(n)!=s for n,s in fingerprint(root,book).items()):
        raise ValueError('验收文件清单改变')
    evidence=[{'path':str(local(root,n)),'sha256':sha} for n,sha in validation['files'].items()]
    evidence.append({'path':str(root/'validation.json'),'sha256':digest(root/'validation.json')})
    target=publish(ROOT,root,book['title'],root.name,{'book.epub':root/'scratch/book.epub'},
        policy='ebook',checks=['epubcheck','all-pages-agent-reviewed','toc-reviewed','visual-reviewed'],evidence=evidence)
    from scorehelp.core.lifecycle import verify_delivery
    receipt=verify_delivery(root)
    return {'epub':str(target/receipt['files'][0]['path']),
            'question':'最终文件已输出，这个任务是否结束？确认结束后将清理中间文件。'}


def main(argv=None):
    p=argparse.ArgumentParser(description='扫描书→可重排EPUB；本地Marker OCR＋当前Codex会话校对，无模型API密钥。')
    sub=p.add_subparsers(dest='command',required=True)
    sub.add_parser('doctor')
    init=sub.add_parser('prepare');init.add_argument('pdf');init.add_argument('--project')
    for name in ('ocr','render','review-page','review-book','build','preview-review','verify','deliver','status'):
        child=sub.add_parser(name);child.add_argument('project')
        if name=='render': child.add_argument('--pages',required=True)
        if name=='review-page':
            child.add_argument('--page',type=int,required=True);child.add_argument('--blank',action='store_true')
        if name in ('review-page','review-book','preview-review'): child.add_argument('--note',required=True)
    args=p.parse_args(argv)
    if args.command=='doctor':
        import torch
        return {'marker':importlib.metadata.version('marker-pdf'),'python':sys.executable,
            'device':'mps' if torch.backends.mps.is_available() else 'cpu',
            'epubcheck_jar':Path(executable('epubcheck_jar','.runtime/ebook-tools/epubcheck/epubcheck.jar')).is_file(),
            'pdftoppm':Path(executable('pdftoppm','/opt/homebrew/bin/pdftoppm')).is_file(),
            'llama_server':Path(executable('llama_server','.runtime/ebook-tools/llama/llama-b12068/llama-server')).is_file(),
            'model_weights':'首次OCR时下载；doctor不代表OCR推理已通过','llm':'current Codex session; no API'}
    if args.command=='prepare': return prepare(args.pdf,args.project)
    root,book=load(args.project)
    if args.command=='status':
        reviewed=[]
        for page in book['pages']:
            try:
                r=read(root/f'review/p{page["number"]:04d}.json')
                if all(r.get(k)==v for k,v in page_binding(root,book,page).items()): reviewed.append(page['number'])
            except (OSError,ValueError,KeyError): pass
        return {'project':str(root),'pages':book['page_count'],'reviewed_pages':reviewed,'task':read(root/'task.json')}
    with render_lock(root):
        if args.command not in ('deliver',): state(root,'working')
        if args.command=='ocr':
            env=os.environ.copy();env.update(HF_HOME=str(ROOT/'.runtime/ebook-models/huggingface'),
                XDG_CACHE_HOME=str(ROOT/'.runtime/ebook-models'),PYTORCH_ENABLE_MPS_FALLBACK='1',
                HF_HUB_DISABLE_XET='1',
                MODEL_CACHE_DIR=str(ROOT/'.runtime/ebook-models/datalab'),
                LLAMA_CPP_BINARY=executable('llama_server','.runtime/ebook-tools/llama/llama-b12068/llama-server'),
                SURYA_INFERENCE_BACKEND='llamacpp',SURYA_INFERENCE_PARALLEL='1',SURYA_INFERENCE_URL='')
            subprocess.run([sys.executable,'-m','scorehelp.ebook.worker',str(root)],check=True,env=env)
            return {'ocr':'complete','next':'render；逐页查看PNG并编辑text/；审核book.json'}
        if args.command=='render': return render(root,book,page_numbers(args.pages,book['page_count']))
        if args.command=='review-page':
            if not 1<=args.page<=book['page_count']: raise ValueError('页码越界')
            return review_page(root,book,args.page,args.note,args.blank)
        if args.command=='review-book': return review_book(root,book,args.note)
        if args.command=='build': return build_book(root,book)
        if args.command=='preview-review':
            binding=preview_binding(root,book)
            if not args.note.strip(): raise ValueError('需记录实际预览页面和排版核查结果')
            write(root/'review/preview.json',{**binding,'note':args.note,'reviewer':'current-codex-session'})
            return {'preview_reviewed':True}
        if args.command=='verify': return verify(root,book)
        if args.command=='deliver': return deliver(root,book)


if __name__=='__main__':
    try:
        print(json.dumps(main(),ensure_ascii=False,indent=2))
    except (ValueError,OSError,KeyError,subprocess.SubprocessError) as exc:
        sys.exit(f'停止：{exc}')
