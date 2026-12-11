"""Native common engraving, independent clocks, sample-continuous hard cuts."""
from pathlib import Path
from fractions import Fraction
import copy
import hashlib
import json
import math
import shutil
import subprocess
import uuid

from scorehelp.video.comparison import (ROOT, SKILL, read, write, digest, key, require, number, local,
                        segment, ready, version_cfg, fingerprint, approval, implementation_hash)
from scorehelp.video.engine.score import prepare_score
from .modes import measure_mode, mode, component_hash
from scorehelp.video.engine.audio import probe
from scorehelp.video.engine.visual import bundle, frame_state, run_browser, font_css
from scorehelp.video.engine.media import master_audio, write_chapters, final_mux_command, runtime


def excerpt_structure(cfg, canonical):
    """Reviewed canonical-excerpt q coordinates, shared across recordings."""
    total = number(canonical['total_q'])
    from .engine.structure import validate_structure
    structure = copy.deepcopy(cfg.get('structure'))
    validate_structure(structure, total)
    return structure


def performed_structure(sections, canonical, timeline, points):
    """Unfold canonical form labels along this recording's actual route."""
    measures = {m['source_index']: m for m in canonical['measures']}
    leaves = [(i, j, parent, child) for i, parent in enumerate(sections)
              for j, child in enumerate(parent.get('children') or [parent])]
    result = []; child_occurrences = []; previous_source_end = None; previous_identity = None
    for measure in timeline:
        source = measures[measure['source_index']]
        source_start = number(source['q']); source_end = number(source['end'])
        for i, j, parent, child in leaves:
            a = max(source_start, number(child['start_q']))
            z = min(source_end, number(child['end_q']))
            lo = max(number(points[0][1]), number(measure['q']) + a - source_start)
            hi = min(number(points[-1][1]), number(measure['q']) + z - source_start)
            if z <= a or hi <= lo: continue
            if not result or previous_identity[0] != i:
                result.append({k: v for k, v in parent.items() if k not in ('children', 'start_q', 'end_q')})
                result[-1].update(start_q=lo, end_q=hi, children=[])
                child_occurrences.append([])
            group = result[-1]; group['end_q'] = hi
            if previous_identity == (i, j) and a >= previous_source_end - 1e-8:
                group['children'][-1]['end_q'] = hi
            else:
                group['children'].append({**{k: v for k, v in child.items() if k not in ('start_q', 'end_q', 'repeat_pass')},
                                          'start_q': lo, 'end_q': hi})
                child_occurrences[-1].append(j)
            previous_identity = (i, j); previous_source_end = source_start + hi - number(measure['q'])
    require(bool(result), 'No reviewed structure intersects this performance')
    for group, indices in zip(result, child_occurrences, strict=True):
        seen = set()
        for child, index in zip(group['children'], indices, strict=True):
            if index in seen:
                child['repeat_pass'] = 'repeat'
            seen.add(index)
    return result


def make_excerpts(cfg, root):
    s = segment(cfg, root); reviews = ready(cfg, root)
    reading_layout = cfg.get('reading_layout', {})
    if reading_layout:
        require(measure_mode(cfg), 'Shared-staff reading layout requires measure-window mode')
        require({'groups', 'boundaries_q'} <= set(reading_layout) <=
                {'groups', 'boundaries_q', 'hairpin_repairs', 'dynamic_repairs', 'repeat_barlines'},
                'Reading layout needs groups and phrase boundaries')
    repeat_barlines = reading_layout.get('repeat_barlines', [])
    layout_key = key({'segment': s, 'score': digest(root / cfg['score']), 'code': component_hash('score'),
                      'groups': reading_layout.get('groups', []),
                      'hairpin_repairs': reading_layout.get('hairpin_repairs', []),
                      'dynamic_repairs': reading_layout.get('dynamic_repairs', []),
                      'repeat_barlines': repeat_barlines})
    common = root / 'layout' / layout_key
    if not (common / 'complete.json').exists():
        prepare_score({'score': str(root / cfg['score']), 'pdf': str(root / cfg['pdf']),
                       'source_route': list(range(s['start']['measure'], s['end']['measure'] + 1)),
                       'staff_groups': reading_layout.get('groups', []),
                       'hairpin_repairs': reading_layout.get('hairpin_repairs', []),
                       'dynamic_repairs': reading_layout.get('dynamic_repairs', []),
                       'repeat_barlines': repeat_barlines}, common)
        write(common / 'complete.json', {p.name: digest(p) for p in common.iterdir() if p.is_file()})
    for name,h in read(common / 'complete.json').items(): require(digest(common / name) == h, 'Common layout cache changed')
    canonical = read(common / 'score.json'); structure = excerpt_structure(cfg, canonical); rows = []
    for item in reviews:
        r, review = item['proposal'], item['review']; v = next(v for v in cfg['versions'] if v['id'] == r['id'])
        _, source = version_cfg(cfg, root, v)
        h = key({'layout': layout_key, 'alignment': r['alignment_sha256'], 'crop': review['crop_samples'], 'mode': mode(cfg)})
        d = root / 'excerpts' / v['id'] / h / 'score'
        if not (d / 'complete.json').exists():
            d.mkdir(parents=True, exist_ok=True)
            for p in common.iterdir():
                if p.is_file() and p.name != 'complete.json': shutil.copy2(p, d / p.name)
            old = read(source / 'alignment.json'); old_score = read(source / 'score.json'); audio = read(source / 'audio.json')
            start, end = review['crop_samples']; rate = audio['sample_rate']
            require(old['sample_rate'] == rate, 'Alignment/PCM rate mismatch')
            q0 = number(old_score['measures'][r['route_start']]['q'])
            qlo = r['start_q'] - q0; qhi = r['end_q'] - q0
            mapping = {e['source_id']: e['id'] for e in canonical['events']}
            old_events = {e['id']: e for e in old_score['events']}
            notes = []
            for n in old['notes']:
                e = old_events[n['id']]
                if r['route_start'] < e['measure'] <= r['route_end']:
                    notes.append({**n, 'id': mapping[e['source_id']], 'range': [n['range'][0] - start, n['range'][1] - start]})
            required = {e['id'] for e in canonical['events'] if e['kind'] != 'rest' and e.get('visible', True)}
            if not measure_mode(cfg): require(required <= {n['id'] for n in notes}, 'Excerpt missing timed native notes')
            import numpy as np
            points = old['points']
            def local_q(sample):
                # Pre-roll/tail holds at the reviewed musical boundary, never enters next music.
                return max(qlo, min(qhi, float(np.interp(sample, [p[0] for p in points], [p[1] for p in points])) - q0))
            times = sorted({start, end} | {p[0] for p in points if start < p[0] < end})
            aligned = {**old, 'points': [[t - start, local_q(t)] for t in times], 'notes': notes,
                       'samples': end - start, 'sample_rate': rate,
                       'comparison_projection': {'source_alignment_sha256': r['alignment_sha256'], 'crop_samples': [start, end], 'q_offset': q0,
                           'performance_measures': [dict(m, q=number(m['q'])-q0, end=number(m['end'])-q0) for m in old_score['measures'][r['route_start']:r['route_end']]]}}
            write(d / 'alignment.json', aligned)
            cmd = ['ffmpeg', '-v', 'error', '-nostdin', '-y', '-i', str(source / 'audio.wav'), '-map', '0:a:0',
                   '-af', f'atrim=start_sample={start}:end_sample={end},asetpts=PTS-STARTPTS',
                   '-c:a', f'pcm_s{audio["bits"]}le', '-rf64', 'auto', str(d / 'audio.wav')]
            subprocess.run(cmd, check=True)
            stream = probe(d / 'audio.wav')['streams'][0]
            samples = round(int(stream['duration_ts']) * Fraction(stream['time_base']) * rate)
            require(samples == end - start, 'Sample crop mismatch')
            write(d / 'audio.json', {**audio, 'samples': samples, 'prepared_sha256': digest(d / 'audio.wav'), 'crop_samples': [start, end], 'crop_recipe': cmd})
            write(d / 'structure.json', structure)
            write(d / 'materials.json', {'assignments': {}})
            write(d / 'complete.json', {p.name: digest(p) for p in d.iterdir() if p.is_file()})
        for name, sha in read(d / 'complete.json').items(): require(digest(d / name) == sha, 'Excerpt cache changed')
        scene_key=key({'core':h,'structure':structure,'reading_layout':reading_layout})
        scene=root/'scenes'/v['id']/scene_key/'score'
        if not (scene/'complete.json').exists():
            scene.mkdir(parents=True,exist_ok=True)
            import os
            for p in d.iterdir():
                if p.is_file() and p.name not in ('complete.json','structure.json'):
                    if not (scene/p.name).exists():os.link(p,scene/p.name)
            write(scene/'structure.json',structure)
            write(scene/'complete.json',{p.name:digest(p) for p in scene.iterdir() if p.is_file()})
        for name,sha in read(scene/'complete.json').items():require(digest(scene/name)==sha,'Scene cache changed')
        row = {'id': v['id'], 'name': v.get('name', v['id']), 'dir': str(scene), 'audio_key':h, 'key': scene_key, 'review': item}
        if v.get('gain_db'):
            row['gain_db'] = v['gain_db']
        rows.append(row)
    return [next(r for r in rows if r['id'] == i) for i in cfg['order']]


def recording_layout(stream, directory, root):
    """Recover missing WAV layout metadata from the preserved, hashed source."""
    channels = stream['channels']
    layout = stream.get('channel_layout')
    if layout and layout != 'unknown':
        return channels, layout
    metadata = read(Path(directory) / 'audio.json')
    for item in read(Path(root) / 'inputs.json'):
        if item['sha256'] != metadata['source_sha256']:
            continue
        source = local(root, item['copy'])
        require(digest(source) == item['sha256'], 'Source audio changed while resolving channel layout')
        original = probe(source)['streams'][0]
        require(original['channels'] == channels, 'Decoded channel count differs from preserved source')
        layout = original.get('channel_layout')
        require(layout and layout != 'unknown', 'Preserved source has no verified channel layout')
        return channels, layout
    raise ValueError('No preserved source for missing WAV channel layout')


def stage_master_audio(row, dest):
    source = Path(row['dir'])
    gain = row.get('gain_db', 0)
    if not gain:
        for name in ('audio.json', 'audio.wav'):
            shutil.copy2(source / name, dest / name)
        return

    audio = read(source / 'audio.json')
    temporary = dest / 'audio-gain.partial.wav'
    target = dest / 'audio.wav'
    filters = f'volume={gain}dB:precision=double,astats=measure_perchannel=none:measure_overall=Peak_level'
    cmd = ['ffmpeg', '-hide_banner', '-nostdin', '-nostats', '-y', '-i', str(source / 'audio.wav'),
           '-map', '0:a:0', '-af', filters, '-c:a', f'pcm_s{audio["bits"]}le', '-rf64', 'auto', str(temporary)]
    try:
        result = subprocess.run(cmd, check=True, capture_output=True, text=True)
        peaks = [float(line.rsplit('Peak level dB:', 1)[1]) for line in result.stderr.splitlines() if 'Peak level dB:' in line]
        require(peaks and max(peaks) < 0, f'{row["id"]}: requested gain would clip or peak could not be verified')
        stream = probe(temporary)['streams'][0]
        rate = int(stream['sample_rate'])
        samples = int(stream['duration_ts']) * Fraction(stream['time_base']) * rate
        require((samples, rate, stream['channels']) == (audio['samples'], audio['sample_rate'], audio['channels']),
                'Gain adjustment changed sample count, rate or channels')
        temporary.replace(target)
        write(dest / 'audio.json', {**audio, 'prepared_sha256': digest(target), 'gain_db': gain,
                                    'gain_input_sha256': audio['prepared_sha256'], 'gain_recipe': cmd})
    finally:
        temporary.unlink(missing_ok=True)


def build_master(rows, root):
    # Private adapter to the existing verified PCM assembler, no public movement API.
    specs = [probe(Path(r['dir']) / 'audio.wav')['streams'][0] for r in rows]
    layouts = {(s['channels'], s.get('channel_layout') or 'unspecified') for s in specs}
    if len(layouts) > 1:
        layouts = {recording_layout(s, r['dir'], root) for s, r in zip(specs, rows)}
    require(len(layouts) == 1, 'Different channel layouts require explicit source adaptation; no automatic downmix')
    audio_inputs = [{'id':r['id'],'audio':r.get('audio_key',r['key'])} for r in rows]
    gains = {r['id']: r['gain_db'] for r in rows if r.get('gain_db')}
    h = key({'inputs': audio_inputs, 'gain_db': gains, 'gain_method': 'ffmpeg-volume-double'} if gains else audio_inputs)
    folder = root / 'masters' / h; folder.mkdir(parents=True, exist_ok=True)
    if not (folder / 'complete.json').exists():
        adapter = {'_root': str(folder), 'movements': []}
        for r in rows:
            dest = folder / '.score-sync' / r['id']; dest.mkdir(parents=True, exist_ok=True)
            stage_master_audio(r, dest)
            adapter['movements'].append({'id': r['id'], 'title': r['name']})
        target = master_audio(adapter, folder)
        if gains:
            manifest = read(folder / 'audio-manifest.json')
            manifest['gain_db'] = gains
            write(folder / 'audio-manifest.json', manifest)
        write(folder / 'complete.json', {'file': target.name, 'sha256': digest(target), 'manifest_sha256': digest(folder / 'audio-manifest.json')})
    completed = read(folder / 'complete.json')
    require(digest(folder / completed['file']) == completed['sha256'] and digest(folder / 'audio-manifest.json') == completed['manifest_sha256'], 'Master cache changed')
    manifest=read(folder/'audio-manifest.json')
    for chapter,row in zip(manifest['chapters'],rows):chapter['title']=row['name']
    return folder / completed['file'], manifest


def frame_ranges(manifest, fps=60):
    rate = manifest['sample_rate']
    return [(math.ceil(Fraction(c['start_sample'] * fps, rate)), math.ceil(Fraction(c['end_sample'] * fps, rate))) for c in manifest['chapters']]


def comparison_bundle(cfg, row):
    d = Path(row['dir'])
    adapter = {'sync_mode': mode(cfg), 'labels': cfg.get('labels', {}), 'work': cfg['work'], 'movements': [{'id': 'score', 'title': row['name']}], 'settings': {'fps': 60}}
    b = bundle(adapter, d)
    # Playback q remains monotone even when source q jumps for a repeat. Project
    # each performed measure onto the SAME canonical geometry; never fit a
    # backwards jump into a monotone score/audio clock or slide across the jump.
    import numpy as np
    from scorehelp.video.engine.navigation import build_navigation
    timeline = b['alignment']['comparison_projection']['performance_measures']
    canonical = {m['source_index']: m for m in b['score']['measures']}
    pp = np.asarray(b['alignment']['points']); axis = b['axis']
    def source_q(t, points=pp):
        performed = float(np.interp(t * b['alignment']['sample_rate'], points[:, 0], points[:, 1]))
        m = next((m for m in reversed(timeline) if number(m['q']) <= performed), timeline[0])
        return number(canonical[m['source_index']]['q']) + min(number(m['end'])-number(m['q']), max(0, performed-number(m['q'])))
    b['source_q'] = source_q
    b['curve'] = lambda t: float(np.interp(source_q(t), [p[0] for p in axis], [p[1] for p in axis]))
    if measure_mode(cfg):
        from .engine.motion import measure_anchor_clock, measure_motion
        jumps = []
        for previous, current in zip(timeline, timeline[1:]):
            before = number(canonical[previous['source_index']]['end'])
            after = number(canonical[current['source_index']]['q'])
            if abs(before-after) > 1e-8:
                jumps.append((b['time_at'](current['q']), before, after))
        clock = b['alignment']
        motion_source_q = source_q
        if cfg.get('settings', {}).get('display_clock') == 'measure-anchors':
            clock = measure_anchor_clock(clock, timeline)
            motion_points = np.asarray(clock['points'])
            motion_source_q = lambda t: source_q(t, motion_points)
        b['curve'] = measure_motion(clock, b['geometry'], motion_source_q, jumps)
        if clock is not b['alignment']:
            b['curve'].diagnostics['display_clock'] = 'measure-anchors'
    b['sections'] = performed_structure(b['sections'], b['score'], timeline, pp)
    b['navigation_data'] = build_navigation(b['sections'], b['time_at'], b['alignment']['samples'], b['alignment']['sample_rate'])
    b['movement_label'] = row['name']
    b['fonts'] = font_css(b['svg'] + json.dumps(cfg['work'], ensure_ascii=False) + row['name'] + json.dumps(b['sections'], ensure_ascii=False) + json.dumps(b['geometry']['staves'], ensure_ascii=False))
    # One canonical score and one fixed participating-staff set for every recording.
    # Retain cross-staff dependencies already present in canonical geometry.
    reading_layout = cfg.get('reading_layout')
    if reading_layout:
        from .engine.shared_staves import phrase_staves
        boundaries = [number(q) for q in reading_layout['boundaries_q']]
        b['phrase_cohorts'] = phrase_staves(b['score'], b['geometry'], boundaries)
    else:
        b['cohorts'] = [{'start': -10, 'end': b['duration'] + 10, 'staves': [st['id'] for st in b['geometry']['staves']]}]
    return b


def chunk_spec(b, start, count, height):
    spec = {k: v for k,v in b.items() if not callable(v) and k not in ('curve', 'time_at', 'score', 'alignment', 'audio', 'notes')}
    spec.update({'frames': [frame_state(b, float(start + Fraction(i, 60))) for i in range(count)],
                 'height': height, 'width': round(height * 16 / 9), 'fps': 60, 'start_seconds': 0,
                 'duration': count / 60, 'silent': True, 'final': height == 2160})
    return spec


def probe_video(path):
    return json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams', '-show_chapters', '-of', 'json', str(path)]))


def check_pcm(path, manifest):
    p = subprocess.Popen(['ffmpeg', '-v', 'error', '-nostdin', '-i', str(path), '-map', '0:a:0', '-c:a', 'pcm_s32le', '-f', 's32le', 'pipe:1'], stdout=subprocess.PIPE)
    h = hashlib.sha256(); size = 0
    try:
        for block in iter(lambda: p.stdout.read(1024 * 1024), b''): h.update(block); size += len(block)
        require(p.wait() == 0, 'Final audio decode failed')
    finally:
        p.stdout.close()
        if p.poll() is None: p.terminate(); p.wait()
    require(size == manifest['samples'] * manifest['channels'] * 4 and h.hexdigest() == manifest['sha256_pcm_s32'], 'Final PCM differs from sequential source crops')
    return {'samples': manifest['samples'], 'sha256_pcm_s32': h.hexdigest(), 'no_added_gap': True}


def validate_final(path, manifest, frames, production=True):
    meta = probe_video(path); v = next(x for x in meta['streams'] if x['codec_type'] == 'video'); a = next(x for x in meta['streams'] if x['codec_type'] == 'audio')
    require(int(v['nb_frames']) == frames and Fraction(v['r_frame_rate']) == 60, 'Final frame count/rate mismatch')
    if production:
        require((v['width'], v['height'], v['codec_name'], v['pix_fmt']) == (3840, 2160, 'hevc', 'yuv444p10le'), 'Production video format mismatch')
    require(int(a['sample_rate']) == manifest['sample_rate'] and a['channels'] == manifest['channels'], 'Final audio format mismatch')
    require(0 <= Fraction(frames, 60) - Fraction(manifest['samples'], manifest['sample_rate']) < Fraction(1, 60), 'Audio/video duration drift')
    chapters = meta.get('chapters', []); require(len(chapters) == len(manifest['chapters']), 'Chapter count mismatch')
    for actual, expected in zip(chapters, manifest['chapters']):
        require(actual.get('tags', {}).get('title') == expected['title'], 'Chapter order/name mismatch')
        for field in ['start', 'end']:
            require(abs(float(actual[field + '_time']) - expected[field + '_sample'] / manifest['sample_rate']) <= .002, 'Chapter boundary mismatch')
    return {'frames': frames, 'encoding': {k: v[k] for k in ['codec_name', 'pix_fmt', 'width', 'height', 'r_frame_rate']}, 'pcm': check_pcm(path, manifest), 'chapters': chapters}


def trim_video_frames(source, target, count, production):
    """Re-encode only a terminal block when global allocation needs one less frame.

    Source rendering is on a version-local 60Hz grid, so reorder never requires a
    browser render. Global frame counts come from PCM boundaries; a fixed <1-frame
    sampling phase within each version cannot accumulate into long-term drift.
    """
    encoding = (['-c:v','libx265','-preset','medium','-crf','16','-profile:v','main444-10',
                 '-maxrate','16M','-bufsize','32M','-x265-params',
                 'pools=4:frame-threads=2:log-level=error:open-gop=0:cbqpoffs=-8:crqpoffs=-8',
                 '-pix_fmt','yuv444p10le','-tag:v','hvc1'] if production else
                ['-c:v','libx264','-preset','fast','-crf','20','-pix_fmt','yuv420p'])
    subprocess.run(['ffmpeg','-v','error','-nostdin','-y','-i',str(source),'-map','0:v:0','-an',
                    '-frames:v',str(count),*encoding,'-color_primaries','bt709','-color_trc','bt709',
                    '-colorspace','bt709',str(target)], check=True)


def label_chunk(source, label, height, production, runs):
    """Static version text uses FFmpeg; renaming never launches Chromium."""
    from .engine.version_labels import PRIMARY, FALLBACK, label_strip
    inputs = {'video':digest(source),'label':label,'height':height,'production':production,
              'font':digest(PRIMARY)}
    if any(path == FALLBACK for path, _ in runs):
        inputs['fallback_font'] = digest(FALLBACK)
    identity = key(inputs)
    target=source.parent/('label-'+identity+'.mov');stamp=target.with_suffix('.json')
    if stamp.exists() and digest(target)==read(stamp)['sha256']:return target
    # Rasterize only the small text strip with the bundled font. This avoids a
    # Chromium pass and works with FFmpeg builds that omit the drawtext filter.
    from PIL import Image
    strip=source.parent/('label-'+identity+'.png')
    image = label_strip(runs)
    image.resize((round(height*16/9),round(96*height/2160)),Image.Resampling.LANCZOS).save(strip)
    encoding=(['-c:v','libx265','-preset','medium','-crf','16','-pix_fmt','yuv444p10le','-tag:v','hvc1','-x265-params','pools=4:frame-threads=2:log-level=error:open-gop=0:cbqpoffs=-8:crqpoffs=-8','-maxrate','16M','-bufsize','32M'] if production else ['-c:v','libx264','-preset','fast','-crf','20','-pix_fmt','yuv420p'])
    partial=target.with_suffix('.partial.mov')
    subprocess.run(['ffmpeg','-v','error','-nostdin','-y','-i',str(source),'-i',str(strip),'-filter_complex','[0:v][1:v]overlay=0:0:eof_action=repeat[v]','-map','[v]','-an',*encoding,
                    '-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709',str(partial)],check=True)
    partial.replace(target);write(stamp,{'sha256':digest(target)});return target



def render_browser_chunk(spec, target, attempts=3):
    """Retry an uncommitted chunk in a fresh owned browser, never whole versions."""
    for attempt in range(1, attempts+1):
        try:
            run_browser(spec, target)
            return
        except subprocess.CalledProcessError:
            if attempt == attempts:
                raise
            print(f'Browser chunk attempt {attempt}/{attempts} failed; restarting this uncommitted chunk', flush=True)


def render(cfg, root, preview=False):
    from .review_gates import require_confirmations
    from .engine.version_labels import FALLBACK, font_runs
    require_confirmations(cfg,root)
    h = fingerprint(cfg, root)
    if not preview: approval(cfg, root)
    rows = make_excerpts(cfg, root); audio, manifest = build_master(rows, root)
    credit_runs = {row['id']: font_runs(row['name']) for row in rows}
    height = 360 if preview else 2160; environment = runtime()
    folder = root / ('previews' if preview else 'renders') / h; folder.mkdir(parents=True, exist_ok=True)
    previous_runtime = None
    if not preview and (root / 'render.json').is_file():
        last_render = read(root / 'render.json')
        previous = last_render.get('reused_browser_chunks', {}).get('runtime', last_render['runtime'])
        if (previous != environment and
                {**previous, 'chrome': environment['chrome']} == environment and
                previous['chrome'].rsplit('.', 1)[0] == environment['chrome'].rsplit('.', 1)[0]):
            previous_runtime = previous
    reused_browser_chunks = 0
    ranges = frame_ranges(manifest); all_parts = []; artifacts = []
    # Solve every version's display trajectory before expensive browser encoding.
    # A later version must not reveal a deterministic motion failure hours in.
    bundles = {}
    for row in rows:
        bundles[row['id']] = comparison_bundle(cfg, row)
        if measure_mode(cfg):
            write(folder / ('motion-' + row['id'] + '.json'), bundles[row['id']]['curve'].diagnostics)
    for row, chapter, (first, last) in zip(rows, manifest['chapters'], ranges):
        # Cache a local frame grid independently of order. Allocate the exact
        # number of global frames, dropping at most one terminal cached frame.
        local_frames = math.ceil(Fraction((chapter['end_sample']-chapter['start_sample'])*60, manifest['sample_rate']))
        require(last > first, 'Version shorter than one display frame; cannot show its name')
        render_inputs = {'excerpt': row['key'], 'labels':cfg.get('labels',{}), 'mode':mode(cfg), 'work': cfg['work'], 'frames': local_frames, 'height': height, 'code': component_hash('visual'), 'runtime': environment,
                         'display_clock': cfg.get('settings', {}).get('display_clock')}
        parts = root / 'chunks' / row['id'] / key(render_inputs); parts.mkdir(parents=True, exist_ok=True)
        previous_parts = (parts.with_name(key({**render_inputs, 'runtime': previous_runtime}))
                          if previous_runtime else parts)
        b = bundles[row['id']]; chunk = round(cfg.get('settings', {}).get('chunk_seconds', 30) * 60)
        require(chunk > 0, 'chunk_seconds must be positive')
        for offset in range(0, local_frames, chunk):
            count = min(chunk, local_frames-offset); target = parts / f'{offset:09d}.mov'; stamp = target.with_suffix('.json')
            previous_target = previous_parts / target.name
            if not stamp.exists() and previous_target.with_suffix('.json').exists():
                # Reuse verified video bytes from the prior patch of the same
                # browser build without relabeling them as a new browser render.
                target = previous_target
                stamp = target.with_suffix('.json')
                reused_browser_chunks += 1
            if stamp.exists():
                saved = read(stamp); require(saved['frames'] == count and digest(target) == saved['sha256'], 'Chunk checkpoint changed')
            else:
                require(shutil.disk_usage(root).free >= cfg.get('settings', {}).get('min_free_gib', 25) * 2**30, 'Insufficient disk space; chunks retained')
                write(root / 'status.json', {'stage': 'previewing' if preview else 'rendering', 'version': row['id'], 'global_frame': first + offset, 'total_frames': ranges[-1][1]})
                temporary = target.with_suffix('.partial.mov')
                render_browser_chunk(chunk_spec(b, Fraction(offset, 60), count, height), temporary)
                stream = next(s for s in probe_video(temporary)['streams'] if s['codec_type'] == 'video')
                require(int(stream['nb_frames']) == count, 'Chunk frame count mismatch')
                temporary.replace(target); write(stamp, {'frames': count, 'sha256': digest(target), 'label':row['name']})
            used = min(count, last-first-offset)
            if used <= 0: continue
            selected = target
            if used != count:
                selected = parts / f'{offset:09d}-trim-{used}.mov'
                trim_stamp = selected.with_suffix('.json')
                if trim_stamp.exists():
                    require(digest(selected) == read(trim_stamp)['sha256'], 'Trimmed checkpoint changed')
                else:
                    trim_video_frames(target, selected, used, not preview)
                    require(int(next(s for s in probe_video(selected)['streams'] if s['codec_type']=='video')['nb_frames']) == used, 'Terminal frame trim mismatch')
                    write(trim_stamp, {'frames': used, 'sha256': digest(selected)})
            runs = credit_runs[row['id']]
            if read(stamp).get('label') != row['name'] or any(path == FALLBACK for path, _ in runs):
                selected = label_chunk(selected, row['name'], height, not preview, runs)
            dest = folder / f'part-{len(all_parts):06d}.mov'
            # Keep concat paths safe without shell/ffconcat escaping of user filenames.
            if not dest.exists() or digest(dest) != digest(selected): shutil.copy2(selected, dest)
            all_parts.append(dest)
    require(fingerprint(cfg, root) == h, 'Inputs changed during render')
    listing = folder / 'concat.txt'; listing.write_text(''.join(f"file '{p.name}'\n" for p in all_parts))
    chapters = write_chapters(manifest, folder); target = folder / '版本对比.mov'; temporary = folder / 'final.partial.mov'
    command = final_mux_command(listing, audio, chapters, temporary, manifest)
    if preview:
        # The shared helper tags HEVC; preview uses H.264.
        index = command.index('-tag:v'); command[index + 1] = 'avc1'
    subprocess.run(command, check=True)
    checks = validate_final(temporary, manifest, ranges[-1][1], production=not preview)
    temporary.replace(target)
    result = {'fingerprint': h, 'video': str(target.relative_to(root)), 'sha256': digest(target), 'manifest': manifest, 'checks': checks,
              'versions': [{**r, 'dir': str(Path(r['dir']).relative_to(root))} for r in rows], 'runtime': environment}
    if reused_browser_chunks:
        result['reused_browser_chunks'] = {'count': reused_browser_chunks, 'runtime': previous_runtime}
    write(folder / 'render.json', result)
    if not preview:
        identity=key({'video':digest(target),'manifest':manifest,'frames':checks['frames'],'runtime':runtime(),'validator':digest(Path(__file__))})
        write(root/'checks'/(identity+'.json'),{'identity':identity,'checks':checks})
    if preview:
        artifacts = [{'path': str(target.relative_to(root)), 'sha256': digest(target)}]
        # Entire selected passage for every version, including every cut.
        write(root / 'preview.json', {'fingerprint': h, 'artifacts': artifacts, 'render': str((folder / 'render.json').relative_to(root))})
        if not measure_mode(cfg) and not (root / 'team-review.json').exists(): write(root / 'team-review.json', {'fingerprint': h, 'reviewers': []})
    else: write(root / 'render.json', result)
    write(root / 'status.json', {'stage': 'awaiting-preview-review' if preview else ('ready-to-deliver' if measure_mode(cfg) else 'awaiting-final-review'), 'video': str(target)})
    return {'video': str(target), 'stage': 'preview' if preview else 'rendered', 'fingerprint': h}


def reproducible(cfg, root, result):
    files = ['inputs.json', 'source-provenance.json', 'localization.json', 'segment.json', 'approval.json', 'team-review.json']
    records = {p: read(root / p) for p in files}
    for v in cfg['versions']:
        _, d = version_cfg(cfg, root, v)
        for p in sorted(d.glob('*.json')): records[str(p.relative_to(root))] = read(p)
        constraint = v.get('alignment', {}).get('constraints')
        if isinstance(constraint, str): records[constraint] = read(local(root, constraint))
    return {'schema': 1, 'config': cfg, 'workspace': str(root), 'records': records,
            'reviews': ready(cfg, root), 'render': result,
            'source_requirement': 'Use preserved inputs with exact hashes from inputs.json; full recordings remain in the task workspace. No fresh alignment is implied by replay.',
            'environment': __import__('scorehelp.core.settings', fromlist=['settings']).settings().get('video', {})}


def final_checks(cfg, root, movie, result):
    """Full PCM decode once per immutable MOV/manifest/runtime identity."""
    identity = key({'video': digest(movie), 'manifest': result['manifest'],
                    'frames': result['checks']['frames'], 'runtime': runtime(), 'validator': digest(Path(__file__))})
    cache = root / 'checks' / (identity + '.json')
    if cache.exists():
        saved = read(cache)
        # Hash-bound results originate only from this validator; no mode/review shortcut.
        if saved.get('identity') == identity: return saved['checks']
    checks = validate_final(movie, result['manifest'], result['checks']['frames'])
    write(cache, {'identity': identity, 'checks': checks})
    return checks


def comparison_covers(cfg, root, rows=None):
    from .engine.covers import build_cover_specs
    from .engine.visual import run_browser
    rows = rows or make_excerpts(cfg, root)
    identity=key({'score':digest(Path(rows[0]['dir'])/'score.svg'),'geometry':digest(Path(rows[0]['dir'])/'geometry.json'),
                  'row':rows[0]['key'],'work':cfg['work'],'cover':cfg.get('cover',{}),'labels':cfg.get('labels',{}),
                  'mode':mode(cfg),'code':component_hash('visual'),'runtime':runtime()})
    stamp=root/'covers/complete.json'
    if stamp.exists() and read(stamp).get('identity')==identity:
        paths=read(stamp)['files']
        if all(Path(p).is_file() and digest(p)==sha for p,sha in paths.items()):return list(paths)
    b = comparison_bundle(cfg, rows[0])
    cover = copy.deepcopy(cfg.get('cover', {}))
    measures = b['geometry']['measures']; first = measures[0]['source_index']
    cover.setdefault('first_measure', first)
    cover.setdefault('last_measure', min(first + 3, measures[-1]['source_index']))
    cover.setdefault('sample_q', number(measures[0]['q']) + min(.5, (number(measures[0]['end'])-number(measures[0]['q']))/2))
    sounding = {e['staff'] for e in b['score']['events'] if e['kind'] != 'rest' and e.get('is_player',True)}
    cover.setdefault('staves', [s['id'] for s in b['geometry']['staves'] if s['id'] in sounding][:3])
    words = cover.setdefault('words', {})
    words.setdefault('composer_zh',cfg['work'].get('composer',''))
    for word in ('composer_en','composer_zh','performer_zh','ensemble_zh','performer_en','ensemble_en'):
        words.setdefault(word, '')
    words.setdefault('work_type_en','')
    for word in ('performer_zh','ensemble_zh','performer_en','ensemble_en'): words[word] = ''
    cover_cfg = {**cfg, 'cover': cover, 'work': {**cfg['work'], 'performer':'', 'ensemble':''}}
    folder = root / 'covers'; folder.mkdir(exist_ok=True)
    paths = []
    for tag, spec in build_cover_specs(cover_cfg, b).items():
        target = folder / f'封面-{tag}.png'
        run_browser(spec, target, 'cover-png'); paths.append(str(target))
    write(stamp,{'identity':identity,'files':{p:digest(p) for p in paths}})
    return paths


def deliver(cfg, root, review_path=None, *, replace_video_receipt=None):
    from scorehelp.core.lifecycle import publish, state
    state(root, "validating")
    approval(cfg, root); result = read(root / 'render.json'); h = fingerprint(cfg, root)
    require(result['fingerprint'] == h, 'Render stale')
    movie = local(root, result['video']); require(digest(movie) == result['sha256'], 'Rendered video changed')
    if not measure_mode(cfg):
        require(review_path is not None, 'Precise mode needs a final actual review')
        review = read(review_path)
        require(review.get('video_sha256') == result['sha256'] and review.get('fingerprint') == h, 'Final review must bind actual final encode')
        require(review.get('reviewed') and review.get('sync_checked') and review.get('cuts_checked') and review.get('findings') and not review.get('unresolved'), 'Final visual/acoustic review pending')
        require(review.get('version_order') == cfg['order'] and review.get('versions_checked') == cfg['order'], 'Final review must cover exact order')
        write(root / 'final-review.json', review)
    checks = final_checks(cfg, root, movie, result)
    check_path = root / 'checks' / ('delivery-' + h + '.json')
    write(check_path, checks)
    from .output import media_files, conductor_name
    selection=segment(cfg,root)
    from .output import delivery_title, printed_measure_range, has_initial_pickup
    from .comparison import source_score
    first,last=printed_measure_range(source_score(cfg,root)['measures'],selection['start']['measure'],selection['end']['measure'],
                                    initial_pickup=has_initial_pickup(root/cfg['score']))
    title=delivery_title(cfg['work'],{'title':cfg['work']['movement']},first,last)
    names = {v['id']: conductor_name(v) for v in cfg['versions']}
    files = media_files(title, movie, result['manifest'], names, root)
    from scorehelp.video.comparison import rhythm_refs
    from .review_gates import evidence_refs
    evidence = [{'path': str(check_path), 'sha256': digest(check_path)}] + evidence_refs(cfg,root)
    if not measure_mode(cfg): evidence.append({'path':str(root/'final-review.json'),'sha256':digest(root/'final-review.json')})
    target = publish(ROOT, root, title, cfg['id'], files, policy='video',
                     checks=['current-approval', 'video-frames', 'chapters', 'PCM-hash', 'chapter-text'],
                     evidence=evidence + rhythm_refs(cfg, root), replace_video_receipt=replace_video_receipt)
    return {'delivery': str(target), 'completion': 'awaiting_confirmation', 'question': '最终文件已输出，这个任务是否结束？肯定答复后执行 scoreflow finish。'}


def clean(root, apply=False):
    from scorehelp.core.completion import confirmed_cleanup as cleanup
    from scorehelp.video.comparison import clean_candidates
    return cleanup(root, clean_candidates(root), apply=apply)
