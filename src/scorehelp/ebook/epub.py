"""EPUB 3 with semantic XHTML, local assets, nested navigation and no fixed layout."""
import datetime
import hashlib
import posixpath
import re
import uuid
import zipfile
from pathlib import Path
from urllib.parse import unquote, urlsplit
from xml.etree import ElementTree as ET

from scorehelp.core.lifecycle import local

XHTML = 'http://www.w3.org/1999/xhtml'
EPUB = 'http://www.idpf.org/2007/ops'
OPF = 'http://www.idpf.org/2007/opf'
DC = 'http://purl.org/dc/elements/1.1/'
CSS = '''body { line-height: 1.5; margin: 0 4%; } p { margin: .4em 0; }
h1,h2,h3,h4 { text-align: left; page-break-after: avoid; }
img { max-width: 100%; height: auto; } table { border-collapse: collapse; max-width: 100%; }
td,th { border: 1px solid; padding: .25em; } pre { white-space: pre-wrap; }
blockquote { margin: 1em; } .pagebreak { display: none; }
'''
TAGS = {'p','br','h1','h2','h3','h4','h5','h6','em','strong','b','i','s','del','sup','sub',
        'blockquote','ul','ol','li','a','img','table','thead','tbody','tfoot','tr','th','td',
        'caption','pre','code','hr','div','span','dl','dt','dd'}


def xml_bytes(node):
    return ET.tostring(node, encoding='utf-8', xml_declaration=True)


def xhtml(title, lang, body):
    root = ET.Element('html', {'xmlns': XHTML, 'xmlns:epub': EPUB, 'lang': lang,
                               '{http://www.w3.org/XML/1998/namespace}lang': lang})
    head = ET.SubElement(root, 'head')
    ET.SubElement(head, 'title').text = title
    ET.SubElement(head, 'link', {'rel':'stylesheet', 'type':'text/css', 'href':'style.css'})
    out = ET.SubElement(root, 'body')
    for child in body:
        out.append(child)
    return xml_bytes(root)


def page_fragment(root, page, start, end, assets):
    import bleach
    import markdown
    from lxml import html, etree
    text = local(root, page['text']).read_text()
    part = '\n'.join(text.splitlines()[start - 1:end])
    rendered = markdown.markdown(part, extensions=['tables','footnotes','fenced_code','toc'],
                                 output_format='xhtml')
    cleaned = bleach.clean(rendered, tags=TAGS,
        attributes={'*':['id'], 'a':['href','title'], 'img':['src','alt','title'],
                    'td':['colspan','rowspan'], 'th':['colspan','rowspan']},
        protocols=['http','https','mailto'], strip=True)
    fragment = html.fragment_fromstring(cleaned, create_parent='div')
    prefix = f'p{page["number"]}-{start}-'
    for elem in fragment.iter():
        if elem.get('id'):
            elem.set('id', prefix + elem.get('id'))
        if elem.tag == 'img':
            ref = urlsplit(elem.get('src',''))
            if ref.scheme or ref.netloc or not ref.path or ref.query or ref.fragment:
                raise ValueError('EPUB 图片必须是当前任务内的本地图片')
            asset = (local(root, page['raw']).parent / unquote(ref.path)).absolute()
            asset = local(root, asset.relative_to(root))
            if not asset.is_file():
                raise ValueError(f'缺少图片：{asset}')
            # Normalize image formats for reader compatibility and strip metadata.
            from PIL import Image, ImageOps
            import io
            with Image.open(asset) as image:
                image = ImageOps.exif_transpose(image)
                if image.mode not in ('RGB','RGBA','L','LA'):
                    image = image.convert('RGB')
                buf = io.BytesIO(); image.save(buf, format='PNG')
            payload = buf.getvalue()
            name = 'images/' + hashlib.sha256(payload).hexdigest()[:24] + '.png'
            assets[name] = payload
            elem.set('src', name)
        elif elem.tag == 'a':
            href = elem.get('href','')
            ref = urlsplit(href)
            if href.startswith('#'):
                elem.set('href', '#' + prefix + href[1:])
            elif not ref.scheme or ref.scheme not in ('http','https','mailto'):
                raise ValueError(f'未解析的书内链接：{href}；须在校对中修正')
    # lxml HTML parsing closes raw tables correctly; serialize valid XML afterwards.
    result = []
    for child in fragment:
        result.append(ET.fromstring(etree.tostring(child, encoding='utf-8', method='xml', with_tail=False)))
    return result


def chapter_ranges(book):
    pages = book['pages']
    starts = []
    for chapter in book['chapters']:
        number, line = chapter['page'], chapter.get('line', 1)
        if not 1 <= number <= len(pages) or line < 1:
            raise ValueError('章节页码或行号越界')
        if not chapter['title'].strip() or chapter.get('level',1) not in (1,2,3):
            raise ValueError('章节必须有标题，目录层级为 1–3')
        starts.append((number,line))
    if not starts or starts[0] != (1,1) or starts != sorted(set(starts)):
        raise ValueError('章节边界须有序且不重复，首段从 PDF 第1页第1行开始（可命名为封面/前言）')
    if book['chapters'][0].get('level',1) != 1:
        raise ValueError('目录第一项必须为第1级')
    previous = 1
    for chapter in book['chapters']:
        level = chapter.get('level',1)
        if level > previous + 1:
            raise ValueError('目录层级不能跳级')
        previous = level
    return starts + [(len(pages)+1,1)]


def build(root, book, output):
    root = Path(root).resolve()
    title, lang = book['title'].strip(), book['language'].strip()
    if not title or lang=='und' or not re.fullmatch(r'[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*',lang):
        raise ValueError('缺少书名或有效语言代码')
    bounds = chapter_ranges(book)
    assets, sections = {}, []
    for index, chapter in enumerate(book['chapters']):
        first, last = bounds[index], bounds[index+1]
        body = []; previous_page = None
        for number in range(first[0], min(last[0],len(book['pages']))+1):
            page = book['pages'][number-1]
            lines = local(root,page['text']).read_text().splitlines()
            start = first[1] if number == first[0] else 1
            end = last[1]-1 if number == last[0] else len(lines)
            if start > max(1,len(lines)) or (number == last[0] and last[1] > max(1,len(lines))):
                raise ValueError(f'章节边界行号超出第 {number} 页')
            if end < start:
                continue
            fragment = page_fragment(root,page,start,end,assets)
            if (previous_page and previous_page.get('join_next') and body and fragment
                    and body[-1].tag == 'p' and fragment[0].tag == 'p'):
                merged = fragment.pop(0)
                # Transfer inline children without discarding emphasis/links.
                target = body[-1]
                separator = '' if lang.lower().startswith(('zh','ja')) else ' '
                addition = separator + (merged.text or '')
                if len(target):
                    target[-1].tail = (target[-1].tail or '') + addition
                else:
                    target.text = (target.text or '') + addition
                for child in list(merged): target.append(child)
            body.extend(fragment); previous_page = page
        sections.append((f'chapter-{index+1:04d}.xhtml',xhtml(chapter['title'],lang,body)))
    nav = ET.Element('nav', {'{'+EPUB+'}type':'toc', 'id':'toc'})
    ET.SubElement(nav,'h1').text = '目录' if lang.startswith('zh') else 'Contents'
    lists = [ET.SubElement(nav,'ol')]
    previous_item = None
    for chapter,(name,_) in zip(book['chapters'],sections):
        level = chapter.get('level',1)
        while len(lists)>level: lists.pop()
        if len(lists)<level: lists.append(ET.SubElement(previous_item,'ol'))
        previous_item=ET.SubElement(lists[-1],'li')
        ET.SubElement(previous_item,'a',{'href':name}).text=chapter['title']
    uid = 'urn:uuid:' + str(uuid.uuid4())
    package = ET.Element('package', {'xmlns':OPF,'version':'3.0','unique-identifier':'book-id'})
    metadata=ET.SubElement(package,'metadata',{'xmlns:dc':DC})
    ET.SubElement(metadata,'dc:identifier',{'id':'book-id'}).text=uid
    ET.SubElement(metadata,'dc:title').text=title
    ET.SubElement(metadata,'dc:language').text=lang
    if book.get('author'): ET.SubElement(metadata,'dc:creator').text=book['author']
    ET.SubElement(metadata,'meta',{'property':'dcterms:modified'}).text=datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    ET.SubElement(metadata,'meta',{'property':'rendition:layout'}).text='reflowable'
    manifest=ET.SubElement(package,'manifest')
    ET.SubElement(manifest,'item',{'id':'nav','href':'nav.xhtml','media-type':'application/xhtml+xml','properties':'nav'})
    ET.SubElement(manifest,'item',{'id':'css','href':'style.css','media-type':'text/css'})
    spine=ET.SubElement(package,'spine')
    for i,(name,_) in enumerate(sections):
        ident=f'c{i+1}'
        ET.SubElement(manifest,'item',{'id':ident,'href':name,'media-type':'application/xhtml+xml'})
        ET.SubElement(spine,'itemref',{'idref':ident})
    for i,name in enumerate(assets):
        ET.SubElement(manifest,'item',{'id':f'image{i}','href':name,'media-type':'image/png'})
    container=ET.Element('container',{'version':'1.0','xmlns':'urn:oasis:names:tc:opendocument:xmlns:container'})
    ET.SubElement(ET.SubElement(container,'rootfiles'),'rootfile',{'full-path':'EPUB/package.opf','media-type':'application/oebps-package+xml'})
    output=Path(output); output.parent.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('mimetype','application/epub+zip',compress_type=zipfile.ZIP_STORED)
        archive.writestr('META-INF/container.xml',xml_bytes(container))
        archive.writestr('EPUB/package.opf',xml_bytes(package))
        archive.writestr('EPUB/nav.xhtml',xhtml('目录' if lang.startswith('zh') else 'Contents',lang,[nav]))
        archive.writestr('EPUB/style.css',CSS)
        for name,data in [*sections,*assets.items()]: archive.writestr('EPUB/'+name,data)
    return validate(output)


def validate(path):
    with zipfile.ZipFile(path) as z:
        names=z.namelist()
        if len(names)!=len(set(names)) or z.testzip(): raise ValueError('EPUB ZIP损坏或重复路径')
        if names[0]!='mimetype' or z.getinfo('mimetype').compress_type!=zipfile.ZIP_STORED or z.read('mimetype')!=b'application/epub+zip':
            raise ValueError('EPUB mimetype 无效')
        documents={name:ET.fromstring(z.read(name)) for name in names if name.endswith(('.xhtml','.opf','.xml'))}
        package=documents['EPUB/package.opf']
        items=package.findall('{'+OPF+'}manifest/{'+OPF+'}item')
        item_ids={i.get('id') for i in items}
        for item in items:
            if 'EPUB/'+item.get('href') not in names: raise ValueError('清单资源缺失')
        for item in package.findall('{'+OPF+'}spine/{'+OPF+'}itemref'):
            if item.get('idref') not in item_ids: raise ValueError('阅读顺序引用缺失')
        for name,doc in documents.items():
            ids=[e.get('id') for e in doc.iter() if e.get('id')]
            if len(ids)!=len(set(ids)): raise ValueError('重复 XHTML id：'+name)
            if not name.endswith('.xhtml'): continue
            for elem in doc.iter():
                for attr in ('src','href'):
                    value=elem.get(attr)
                    if not value: continue
                    ref=urlsplit(value)
                    if ref.scheme:
                        if attr=='src' or ref.scheme not in ('http','https','mailto'): raise ValueError('不允许的外部资源')
                        continue
                    target=posixpath.normpath(posixpath.join(posixpath.dirname(name),unquote(ref.path))) if ref.path else name
                    if target not in names: raise ValueError(f'失效书内链接：{name}: {value}')
                    if ref.fragment and (target not in documents or not any(e.get('id')==unquote(ref.fragment) for e in documents[target].iter())):
                        raise ValueError(f'失效书内锚点：{name}: {value}')
        text=''.join(''.join(doc.find('{'+XHTML+'}body').itertext()) for name,doc in documents.items() if 'chapter-' in name)
        if not text.strip(): raise ValueError('EPUB没有可选择正文')
        return {'zip':True,'xml':True,'local_links':True,'reflowable':True,'text_characters':len(text),'chapters':len(package.findall('{'+OPF+'}spine/{'+OPF+'}itemref'))}
