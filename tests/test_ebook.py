"""Behavioral checks for source fidelity, real navigation and review invalidation."""
import json
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
import pytest
from PIL import Image
from pypdf import PdfWriter
from scorehelp.core.lifecycle import digest, read, write
from scorehelp.ebook import __main__ as flow
from scorehelp.ebook.epub import build, validate, XHTML, EPUB


@pytest.fixture
def project(tmp_path):
    original=tmp_path/'original.pdf'
    writer=PdfWriter();writer.add_blank_page(width=300,height=400);writer.add_blank_page(width=300,height=400)
    writer.write(original)
    root=Path(flow.prepare(original,tmp_path/'task')['project'])
    book=read(root/'book.json');book.update(title='测试书',language='zh-CN',author='测试作者',chapters=[
        {'title':'第一章','page':1,'line':1,'level':1},
        {'title':'第二节','page':2,'line':3,'level':2}])
    contents=['# 第一章\n\n跨页的**文字**', '继续文字。\n\n## 第二节\n\n注释[^1]。\n\n[^1]: 脚注内容。\n\n![插图](image.png)']
    book['pages'][0]['join_next']=True
    write(root/'book.json',book)
    write(root/'ocr-engine.json',{'name':'test-fixture'})
    for page,text in zip(book['pages'],contents):
        raw=root/page['raw'];raw.parent.mkdir(parents=True);raw.write_text(text)
        (root/page['text']).write_text(text)
        write(raw.parent/'complete.json',{'raw_sha256':digest(raw)})
        Image.new('RGB',(20,20),'white').save(root/page['image'])
        Image.new('RGB',(10,10),'red').save(raw.parent/'image.png')
        flow.review_page(root,book,page['number'],'synthetic fixture inspection')
    flow.review_book(root,book,'Synthetic fixture with known contents and chapter boundaries')
    return root,book,original


def test_reflow_links_images_and_nested_toc(project):
    root,book,_=project
    output=root/'scratch/test.epub';report=build(root,book,output)
    assert report['chapters']==2
    with zipfile.ZipFile(output) as archive:
        nav=ET.fromstring(archive.read('EPUB/nav.xhtml'))
        ns={'x':XHTML,'e':EPUB}
        assert nav.find('.//x:nav/x:ol/x:li/x:ol/x:li/x:a',ns).text=='第二节'
        first=ET.fromstring(archive.read('EPUB/chapter-0001.xhtml'))
        paragraphs=first.findall('.//{'+XHTML+'}p')
        assert ''.join(paragraphs[0].itertext())=='跨页的文字继续文字。'
        assert len(archive.read(next(n for n in archive.namelist() if n.endswith('.png'))))>0
        assert b'reflowable' in archive.read('EPUB/package.opf')


def test_review_expires_on_correction_and_illustration_change(project):
    root,book,_=project
    flow.require_review(root,book)
    (root/book['pages'][0]['text']).write_text('edited')
    with pytest.raises(ValueError,match='审核'): flow.require_review(root,book)


def test_asset_change_invalidates_whole_book(project):
    root,book,_=project
    raw=root/book['pages'][1]['raw']
    Image.new('RGB',(10,10),'blue').save(raw.parent/'image.png')
    with pytest.raises(ValueError,match='审核'): flow.require_review(root,book)


def test_missing_or_external_images_rejected(project):
    root,book,_=project
    book['chapters']=book['chapters'][:1]
    (root/book['pages'][1]['text']).write_text('![missing](missing.png)')
    with pytest.raises(ValueError,match='缺少图片'): build(root,book,root/'scratch/test.epub')
    (root/book['pages'][1]['text']).write_text('![remote](https://example.com/image.png)')
    with pytest.raises(ValueError,match='本地图片'): build(root,book,root/'scratch/test.epub')


def test_navigation_cannot_skip_front_matter(project):
    root,book,_=project
    book['chapters'][0]['page']=2
    with pytest.raises(ValueError,match='首段'): build(root,book,root/'scratch/test.epub')


def test_original_immutable_and_no_publish_before_verify(project,monkeypatch,tmp_path):
    root,book,original=project
    before=digest(original)
    flow.build_book(root,book)
    assert digest(original)==before
    monkeypatch.setattr(flow,'ROOT',tmp_path)
    with pytest.raises(FileNotFoundError): flow.deliver(root,book)
    assert not (tmp_path/'output').exists()


def test_preview_changes_are_rejected(project):
    root,book,_=project
    flow.build_book(root,book)
    (root/'scratch/preview/EPUB/style.css').write_text('body{}')
    with pytest.raises(ValueError,match='预览'): flow.preview_binding(root,book)


def test_book_input_manifest_cannot_drop_a_page(project):
    root,book,_=project
    book['pages'].pop();write(root/'book.json',book)
    with pytest.raises(ValueError,match='每一物理页'): flow.load(root)


def test_epubcheck_accepts_generated_book(project):
    import subprocess
    from scorehelp.paths import ROOT
    jar=ROOT/'.runtime/ebook-tools/epubcheck/epubcheck.jar'
    if not jar.exists(): pytest.skip('EPUBCheck environment not installed')
    root,book,_=project
    output=root/'scratch/test.epub';build(root,book,output)
    result=subprocess.run([flow.executable('java','java'),'-jar',str(jar),str(output)],
                          text=True,capture_output=True)
    assert result.returncode==0,result.stdout+result.stderr


def test_cannot_change_declared_page_count_to_hide_missing_page(project):
    root,book,_=project
    book['pages'].pop();book['page_count']=1;write(root/'book.json',book)
    with pytest.raises(ValueError,match='原始 PDF'): flow.load(root)


def test_verified_ebook_publishes_without_overwrite_and_requires_end_confirmation(project,tmp_path,monkeypatch):
    from scorehelp.paths import ROOT
    from scorehelp.core.lifecycle import verify_delivery
    from scorehelp.core.completion import finish
    if not (ROOT/'.runtime/ebook-tools/epubcheck/epubcheck.jar').is_file():
        pytest.skip('EPUBCheck environment not installed')
    root,book,original=project
    flow.build_book(root,book)
    write(root/'review/preview.json',{**flow.preview_binding(root,book),'note':'Synthetic fixture review record'})
    flow.verify(root,book)
    monkeypatch.setattr(flow,'ROOT',tmp_path)
    first=Path(flow.deliver(root,book)['epub']);first_sha=digest(first)
    second=Path(flow.deliver(root,book)['epub'])
    assert second!=first and digest(first)==first_sha
    assert second.name=='测试书（版本02）.epub'
    assert verify_delivery(root)['policy']=='ebook'
    listing=finish(root,task_root=tmp_path)
    assert listing['status']=='awaiting_confirmation'
    assert (root/'scratch/book.epub').exists()
    assert original.exists() and (root/'text/p0001.md').exists()
