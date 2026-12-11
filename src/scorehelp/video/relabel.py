"""Fixed staff-label revision of an accepted comparison, without new alignment."""
from pathlib import Path
import copy
import json
import subprocess

from .comparison import read, write, digest, key, require, local, approval, fingerprint
from .comparison_render import (make_excerpts, build_master, comparison_bundle, chunk_spec,
                                validate_final)
from .engine.visual import run_browser, font_css
from .engine.media import runtime
from .modes import measure_mode


def check_source(cfg, source):
    """Only labels may differ; clocks, source, selection, order and design stay bound."""
    old = source['config']
    require({k:v for k,v in cfg.items() if k != 'labels'} ==
            {k:v for k,v in old.items() if k != 'labels'}, 'Relabel only accepts staff-label changes')
    for path, sha in source['scene_sources'].items():
        require(digest(Path(path)) == sha, 'Scene implementation changed; use a full render')


def relabel(cfg, root, source_path):
    from PIL import Image, ImageChops
    approval(cfg, root)
    require(measure_mode(cfg), 'Fixed-label revision requires measure-window mode')
    source = read(source_path); check_source(cfg, source)
    previous = source['render']; movie = local(root, previous['video'])
    require(digest(movie) == previous['sha256'], 'Source movie changed')
    receipt = read(source['receipt'])
    require(receipt['status'] == 'accepted' and any(f['sha256'] == previous['sha256']
            and f['path'].endswith('.mov') for f in receipt['files']), 'Relabel requires an accepted movie')
    require(previous['runtime'] == runtime(), 'Media runtime changed; use a full render')
    rows = make_excerpts(cfg, root); _, manifest = build_master(rows, root)
    require(manifest == previous['manifest'], 'Audio clock changed; use a full render')
    require([(r['id'],r['key']) for r in rows] == [(r['id'],r['key']) for r in previous['versions']],
            'Engraving/alignment changed; use a full render')
    h = fingerprint(cfg, root)
    folder = root/'renders'/h; folder.mkdir(parents=True, exist_ok=True)
    b = comparison_bundle(cfg, rows[0]); before = copy.deepcopy(b)
    for staff in before['geometry']['staves']:
        staff['label'] = source['config']['labels'].get(staff['id'], staff['label'])
    before['fonts'] = font_css(before['svg'] + json.dumps(cfg['work'],ensure_ascii=False) + rows[0]['name'] + json.dumps(before['sections'],ensure_ascii=False) + json.dumps(before['geometry']['staves'],ensure_ascii=False))
    # Native renderer supplies exact label positions, colors, glyphs and baselines.
    # This comparison branch always uses one fixed cohort for every recording.
    old_frame = folder/'labels-before.png'; new_frame = folder/'labels-after.png'
    run_browser(chunk_spec(before, 1, 1, 2160), old_frame, 'frame')
    run_browser(chunk_spec(b, 1, 1, 2160), new_frame, 'frame')
    box = (0,96,380,1810)
    with Image.open(old_frame) as im: old = im.convert('RGB')
    with Image.open(new_frame) as im: new = im.convert('RGB')
    require(old.size == new.size == (3840,2160), 'Native label frame dimensions changed')
    delta = ImageChops.difference(old,new); outside = delta.copy()
    outside.paste((0,0,0),box)
    require(outside.getbbox() is None, 'Label revision affects music, navigation or title')
    strip = folder/'staff-labels.png'; new.crop(box).save(strip)
    target = folder/'版本对比.mov'; partial = folder/'final.partial.mov'
    stamp = folder/'relabel.json'
    identity = key({'source':previous['sha256'],'labels':cfg.get('labels'), 'strip':digest(strip),
                    'fingerprint':h})
    if not (stamp.exists() and target.exists() and read(stamp).get('identity') == identity
            and read(stamp).get('sha256') == digest(target)):
        write(root/'status.json', {'stage':'rendering-labels','source':str(movie),'video':str(target)})
        # Copy the original audio stream and exact chapter metadata; only video is encoded.
        subprocess.run(['ffmpeg','-v','error','-nostdin','-y','-i',str(movie),'-i',str(strip),
            '-filter_complex','[0:v][1:v]overlay=0:96:eof_action=repeat:format=yuv444p10[v]',
            '-map','[v]','-map','0:a:0','-map_metadata','0','-map_chapters','0','-c:a','copy',
            '-c:v','libx265','-preset','ultrafast','-crf','16','-profile:v','main444-10',
            '-pix_fmt','yuv444p10le','-tag:v','hvc1','-maxrate','16M','-bufsize','32M',
            '-x265-params','pools=6:frame-threads=3:log-level=error:open-gop=0:cbqpoffs=-8:crqpoffs=-8',
            '-progress',str(folder/'encoding-progress.txt'),'-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709',str(partial)],check=True)
        require(fingerprint(cfg,root) == h, 'Inputs changed during label revision')
        partial.replace(target)
        write(stamp, {'identity':identity,'sha256':digest(target),'source':str(source_path),
                      'source_sha256':digest(source_path),'label_box':box})
    checks = validate_final(target,manifest,previous['checks']['frames'])
    result = {**previous,'fingerprint':h,'video':str(target.relative_to(root)),
              'sha256':digest(target),'checks':checks,'label_revision':read(stamp)}
    write(folder/'render.json',result); write(root/'render.json',result)
    write(root/'status.json',{'stage':'ready-to-deliver','video':str(target)})
    return {'video':str(target),'fingerprint':h}
