"""Single-passage performance comparison. Public schema contains versions, not movements.

Musical decisions are evidence records supplied by the working agent, never guessed
from PDF layout tags or time ratios. Immutable run directories make invalidation explicit.
"""
from pathlib import Path
from fractions import Fraction
import argparse
import copy
import datetime
import hashlib
import html
import json
import math
import re
import shutil
import subprocess
import sys
import uuid

from scorehelp.paths import ROOT
SKILL = ROOT / 'skills/score-sync-video'
from .modes import measure_mode, mode, check_measure_review, component_hash, validate_fast_source, validate_native

from scorehelp.core.lifecycle import read, write, digest, render_lock, local, input_record, register_inputs, state
from scorehelp.video.bridge import accepted_inputs
from scorehelp.core.settings import check_workspace


def key(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def number(value):
    result = float(Fraction(*value) if isinstance(value, list) else Fraction(str(value)))
    require(math.isfinite(result), 'Non-finite number')
    return result


def load(path):
    path = Path(path).resolve(); cfg = read(path); root = path.parent
    require(cfg.get('schema') == 'scorehelp-comparison-1', 'Unknown comparison schema')
    require(str(cfg['id']).isdigit(), 'Invalid task id')
    require('movements' not in cfg, 'Comparison supports exactly one movement')
    cfg['sync_mode']=mode(cfg)
    ids = [v['id'] for v in cfg['versions']]
    require(len(ids) >= 2 and len(set(ids)) == len(ids), 'At least two unique version IDs required')
    require(all(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', i) for i in ids), 'Unsafe version ID')
    require(len(cfg['order']) == len(ids) and set(cfg['order']) == set(ids), 'Order must contain every version exactly once')
    require(set(cfg.get('settings', {})) <= {'chunk_seconds', 'min_free_gib', 'display_clock'}, 'Unsupported render setting')
    require(cfg.get('score') == 'inputs/score.musicxml' and cfg.get('pdf') == 'inputs/score.pdf', 'Use preserved accepted score/PDF copies')
    require(isinstance(cfg['work']['movement'], str), 'Exactly one movement name required')
    for setting, value in cfg.get('settings', {}).items():
        if setting == 'display_clock':
            require(value == 'measure-anchors' and measure_mode(cfg), 'Measure-anchor display requires measure-window mode')
        else:
            require(math.isfinite(float(value)) and float(value) > 0, 'Render settings must be positive finite numbers')
    inputs = read(root / 'inputs.json')
    audio_copies = {i['copy'] for i in inputs} - {cfg['score'], cfg['pdf']}
    for v in cfg['versions']:
        require(set(v) <= {'id', 'name', 'audio', 'audio_range', 'source_route', 'route_evidence', 'occurrence', 'alignment', 'revision', 'gain_db'}, 'Unsupported version option')
        if 'gain_db' in v:
            gain = v['gain_db']
            require(type(gain) in (int, float) and math.isfinite(gain), 'gain_db must be a finite number')
        if 'audio_range' in v:
            span = v['audio_range']
            require(isinstance(span, list) and len(span) == 2 and 0 <= number(span[0]) < number(span[1]), 'audio_range must be increasing nonnegative seconds')
        require(v.get('name', v['id']).strip() and '\n' not in v.get('name', ''), 'Version name must be a nonempty single line')
        require(v['audio'] in audio_copies, 'Version must use a preserved input audio copy')
    for item in inputs:
        require(digest(local(root, item['copy'])) == item['sha256'], 'Input copy changed: ' + item['copy'])
    return cfg, root


def initialize(manifest, song, project=None):
    spec = read(manifest)
    require(set(spec) <= {'work', 'selection', 'versions', 'order', 'settings', 'structure', 'sync_mode', 'cover', 'labels', 'reading_layout'}, 'Unsupported manifest field')
    require(spec.get('work', {}).get('title') and spec['work'].get('movement'), 'Verified title and single movement name required')
    spec.setdefault('sync_mode', 'measure-window')
    mode(spec)
    selection = spec['selection']
    require(selection['kind'] in ('pages', 'text'), 'Selection kind must be pages or text')
    if selection['kind'] == 'pages':
        a, b = selection['pages']; require(isinstance(a, int) and isinstance(b, int) and 1 <= a <= b, 'Physical PDF pages start at 1')
        require(selection.get('pdf', 'score') == 'score', 'Select the accepted PDF for this movement (pdf=score)')
    else:
        require(bool(selection.get('description', '').strip()), 'Text description required')
    song, job, score, pdf = accepted_inputs(song)
    ident = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d%H%M%S%f')
    path = Path(project or ROOT / 'work/tasks/comparison' / ident / 'comparison.json').resolve()
    require(not path.parent.exists(), 'Use a new task directory; existing work is never overwritten')
    require(not path.is_relative_to(SKILL), 'Task must be outside skill installation')
    versions = copy.deepcopy(spec['versions']); source_dir = Path(manifest).resolve().parent
    paths = [('score.musicxml', score), ('score.pdf', pdf)]
    for v in versions:
        require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,63}', v['id']) is not None, 'Unsafe version ID')
        src = (source_dir / v['audio']).resolve(); require(src.is_file(), f'Missing audio: {src}')
        dest = f'{v["id"]}{src.suffix.lower()}'; paths.append((dest, src)); v['audio'] = 'inputs/' + dest
        v.setdefault('name', v['id'])
    ids = [v['id'] for v in versions]
    require(len(ids) >= 2 and len(ids) == len(set(ids)) and sorted(spec['order']) == sorted(ids), 'Unique versions and exact order required')
    check_workspace(path.parent)
    (path.parent / 'inputs').mkdir(parents=True)
    inputs = []
    for name, source in paths:
        target = path.parent / 'inputs' / name
        require(not target.exists(), 'Input filename collision')
        shutil.copy2(source, target)
        inputs.append(input_record(source, target, path.parent))
    register_inputs(path.parent, inputs)
    cfg = {'schema': 'scorehelp-comparison-1', 'id': ident, **spec, 'versions': versions,
           'score': 'inputs/score.musicxml', 'pdf': 'inputs/score.pdf'}
    write(path, cfg)
    write(path.parent / 'source-provenance.json', {'score_task': str(song), 'score_receipt': str(score.parent / 'receipt.json')})
    state(path.parent, 'working')
    load(path)
    return {'project': str(path), 'next': 'locate with actual PDF evidence; prepare each reviewed recording route'}


def source_score(cfg, root):
    from scorehelp.video.engine.score import parse_musicxml, read_xml
    path = root / cfg['score']; count = len(read_xml(path).findall('part')[0].findall('measure'))
    return parse_musicxml(path, list(range(1, count + 1)))[0]


def boundary_q(score, boundary, end=False):
    measure = boundary['measure']
    require(isinstance(measure, int) and 1 <= measure <= len(score['measures']), 'Boundary source measure out of range')
    m = score['measures'][measure - 1]; length = number(m['end']) - number(m['q'])
    offset = number(boundary.get('offset_q', length if end else 0))
    require(0 <= offset <= length, 'Boundary offset_q is quarter-note units from measure start')
    return number(m['q']) + offset


def locate(cfg, root, evidence_path):
    from pypdf import PdfReader
    evidence = read(evidence_path)
    require(evidence.get('pdf_sha256') == digest(root / cfg['pdf']) and
            evidence.get('score_sha256') == digest(root / cfg['score']), 'Locator evidence must bind actual PDF and MusicXML')
    require(evidence.get('reviewed') is True and evidence.get('basis'), 'Agent must read actual score and record localization basis')
    score = source_score(cfg, root); total_pages = len(PdfReader(root / cfg['pdf']).pages)
    candidates = copy.deepcopy(evidence.get('candidates', []))
    selection = cfg['selection']
    if selection['kind'] == 'pages':
        a, b = selection['pages']; require(b <= total_pages, 'Requested physical page outside PDF')
        # PDF maps are agent-read, not inferred from optional MusicXML print tags.
        spans = evidence.get('measure_pages', [])
        require(len(spans) == len(score['measures']) and [x['measure'] for x in spans] == list(range(1, len(spans) + 1)), 'Provide complete source measure -> physical PDF page spans')
        for span in spans:
            require(1 <= span['first_page'] <= span['last_page'] <= total_pages, 'Invalid physical page span')
        require(all(x['first_page'] <= y['first_page'] and x['last_page'] <= y['last_page'] for x,y in zip(spans, spans[1:])), 'Page mapping must follow source order')
        # Include any measure crossing either boundary, in its entirety.
        hits = [x for x in spans if x['last_page'] >= a and x['first_page'] <= b]
        require(hits, 'No measures in selected pages')
        if not candidates:
            require(not evidence.get('ambiguous'), 'Ambiguous layout requires explicit candidates')
            candidates = [{'id': 'pages', 'start': {'measure': hits[0]['measure'], 'offset_q': 0},
                           'end': {'measure': hits[-1]['measure']}, 'pages': list(range(hits[0]['first_page'], hits[-1]['last_page'] + 1)),
                           'explanation': 'Physical page range; complete crossing measures retained'}]
    require(candidates, 'Text descriptions require evidence-based candidates')
    require(len({c['id'] for c in candidates}) == len(candidates), 'Candidate IDs must be unique')
    for c in candidates:
        require(re.fullmatch(r'[A-Za-z0-9_-]+', c['id']) is not None and c.get('explanation') and c.get('pages'), 'Candidate needs safe ID, explanation and PDF pages')
        c['start_q'] = boundary_q(score, c['start']); c['end_q'] = boundary_q(score, c['end'], True)
        require(c['end_q'] > c['start_q'], 'Empty or reversed musical boundary')
        require(all(isinstance(p, int) and 1 <= p <= total_pages for p in c['pages']), 'Candidate evidence pages outside PDF')
    binding = {'selection': selection, 'evidence': evidence, 'candidates': candidates}
    folder = root / 'localization' / key(binding); folder.mkdir(parents=True, exist_ok=True)
    refs = []
    for p in sorted({p for c in candidates for p in c['pages']}):
        prefix = folder / f'page-{p}'
        if not prefix.with_suffix('.png').exists():
            subprocess.run(['pdftoppm', '-f', str(p), '-l', str(p), '-scale-to', '1800', '-png', '-singlefile', str(root / cfg['pdf']), str(prefix)], check=True)
        refs.append({'path': str(prefix.with_suffix('.png').relative_to(root)), 'sha256': digest(prefix.with_suffix('.png'))})
    report = '<meta charset="utf-8"><h1>段落候选（PDF 物理页序）</h1>'
    for c in candidates:
        report += f'<h2>{html.escape(c["id"])}</h2><p>{html.escape(c["explanation"])}</p><pre>{html.escape(json.dumps(c, ensure_ascii=False, indent=2))}</pre>'
        report += ''.join(f'<img style="max-width:100%" src="page-{p}.png">' for p in c['pages'])
    (folder / 'candidates.html').write_text(report)
    record = {**binding, 'artifacts': refs, 'requires_confirmation': len(candidates) > 1 or bool(evidence.get('ambiguous')),
              'report': str((folder / 'candidates.html').relative_to(root))}
    write(root / 'localization.json', record)
    if not record['requires_confirmation']:
        select_segment(cfg, root, candidates[0]['id'], 'Unambiguous agent localization; evidence recorded', automatic=True)
    return record


def select_segment(cfg, root, candidate_id, statement, automatic=False):
    record = read(root / 'localization.json')
    require(record['selection'] == cfg['selection'], 'Selection changed; locate again')
    require(statement.strip(), 'Record actual confirmation statement')
    require(not automatic or not record['requires_confirmation'], 'Ambiguous boundary needs user confirmation')
    matches = [c for c in record['candidates'] if c['id'] == candidate_id]; require(len(matches) == 1, 'Unknown candidate')
    write(root / 'segment.json', {'candidate': matches[0], 'localization_sha256': digest(root / 'localization.json'),
                                'statement': statement, 'user_confirmed': not automatic})
    return matches[0]


def segment(cfg, root):
    s = read(root / 'segment.json'); loc = read(root / 'localization.json')
    require(s['localization_sha256'] == digest(root / 'localization.json') and loc['selection'] == cfg['selection'], 'Stale segment definition; locate/confirm again')
    require(not loc['requires_confirmation'] or s['user_confirmed'], 'Boundary confirmation pending')
    for ref in loc['artifacts']:
        require(digest(local(root, ref['path'])) == ref['sha256'], 'Localization image changed')
    require(loc['evidence']['pdf_sha256'] == digest(root / cfg['pdf']) and loc['evidence']['score_sha256'] == digest(root / cfg['score']), 'Localization source changed')
    return s['candidate']


def version_cfg(cfg, root, version):
    require(version.get('source_route') and version.get('route_evidence'), f'{version["id"]}: record complete heard performance route and evidence before prepare')
    source = {k: version.get(k) for k in ('source_route', 'route_evidence', 'alignment', 'revision')}
    if 'audio_range' in version:
        source['audio_range'] = version['audio_range']
    if measure_mode(cfg): source['sync_mode'] = 'measure-window'
    source.update(score=digest(root / cfg['score']), audio=digest(root / version['audio']))
    # Content-address the complete alignment options, including constraint file contents.
    options = copy.deepcopy(version.get('alignment', {}))
    if isinstance(options.get('constraints'), str):
        p = local(root, options['constraints']); source['constraints_sha256'] = digest(p); options['constraints'] = str(p)
    run = root / 'versions' / version['id'] / key(source)
    m = {'id': 'score', 'title': cfg['work']['movement'], 'score': str(root / cfg['score']), 'pdf': str(root / cfg['pdf']),
         'audio': str(root / version['audio']), 'source_route': version['source_route'], 'alignment': options}
    if 'audio_range' in version:
        m['audio_range'] = version['audio_range']
    adapter = {'sync_mode': mode(cfg), '_root': str(run), 'movements': [m], 'work': cfg['work'], 'settings': {'fps': 60}}
    return adapter, run / '.score-sync/score'


def prepare_shared_score(cfg, root, movement, directory):
    from .engine.score import prepare_score
    identity = key({'score': digest(root / cfg['score']), 'route': movement['source_route'],
                    'engraving': component_hash('score')})
    common = root / 'prepared-scores' / identity
    if not (common / 'complete.json').exists():
        prepare_score(movement, common)
        write(common / 'complete.json', {p.name: digest(p) for p in common.iterdir() if p.is_file()})
    for name, sha in read(common / 'complete.json').items():
        require(digest(common / name) == sha, 'Shared score cache changed')
        shutil.copy2(common / name, directory / name)


def validate_prepared(d):
    stamp = read(d / 'prepared.json')
    require(digest(d / 'score.json') == stamp['score'] and digest(d / 'audio.wav') == stamp['audio'], 'Prepared cache changed')


def run_versions(cfg, root, stage, selected=None):
    from scorehelp.video.engine.score import prepare_score
    from scorehelp.video.engine.audio import prepare_audio
    from scorehelp.video.engine.bindings import validate_alignment_binding
    from scorehelp.video.ordinary import align
    rows = []
    if measure_mode(cfg):
        validate_fast_source(root, [{'score':str(root/cfg['score']),'pdf':str(root/cfg['pdf'])}])
    require(selected is None or any(v['id'] == selected for v in cfg['versions']), 'Unknown version ID')
    for v in cfg['versions']:
        if selected and v['id'] != selected: continue
        try:
            adapter, d = version_cfg(cfg, root, v); d.mkdir(parents=True, exist_ok=True)
            if stage == 'prepare':
                if not (d / 'prepared.json').exists() and measure_mode(cfg):
                    # A finer existing clock is reusable as a candidate, not an approval.
                    _, legacy = version_cfg(dict(cfg,sync_mode='note-precise'),root,v)
                    if (legacy/'prepared.json').exists():
                        validate_prepared(legacy)
                        for p in legacy.iterdir():
                            if p.is_file() and (p.name in ('prepared.json','score.json','geometry.json','score.svg','score.mei','audio.wav','audio.json','alignment.json','alignment-inputs.json') or p.name.startswith('engraving')):
                                shutil.copy2(p,d/p.name)
                if not (d / 'prepared.json').exists():
                    prepare_shared_score(cfg, root, adapter['movements'][0], d)
                    prepare_audio(adapter['movements'][0], d)
                    write(d / 'prepared.json', {'score': digest(d / 'score.json'), 'audio': digest(d / 'audio.wav')})
                validate_prepared(d)
                from scorehelp.score.rhythm import movement_audit
                if not measure_mode(cfg): movement_audit(adapter['movements'][0], d, check=False)
            else:
                require((d / 'prepared.json').exists(), 'Prepare this version first')
                validate_prepared(d)
                from scorehelp.score.rhythm import movement_audit
                if not measure_mode(cfg): movement_audit(adapter['movements'][0], d)
                if not (d / 'alignment-inputs.json').exists():
                    if measure_mode(cfg):
                        from .engine.measure_alignment import align_measures
                        from .engine.bindings import write_alignment_binding
                        target = segment(cfg, root)
                        choices = occurrences(read(d / 'score.json'), target)
                        require(bool(choices), 'Target missing from actual route')
                        align_measures(d, [[c['start_q'], c['end_q']] for c in choices])
                        write_alignment_binding(adapter, adapter['movements'][0])
                    else: align(adapter)
                validate_alignment_binding(adapter, adapter['movements'][0])
            rows.append({'id': v['id'], 'stage': stage, 'path': str(d)})
        except Exception as exc:
            rows.append({'id': v['id'], 'stage': 'failed', 'error': str(exc)})
    write(root / f'{stage}-status.json', rows)
    require(all(r['stage'] != 'failed' for r in rows), json.dumps(rows, ensure_ascii=False))
    return rows


def occurrences(score, s):
    first, last = s['start']['measure'], s['end']['measure']; wanted = list(range(first, last + 1))
    route = score['source_route']; rows = []
    for i, source in enumerate(route):
        if source != first: continue
        for j in range(i, len(route)):
            if route[j] not in wanted: break
            if route[j] != last: continue
            # Repeats/jumps inside the passage are valid only when all selected
            # source measures are present. A missing measure is never interpolated.
            if set(route[i:j + 1]) != set(wanted): continue
            a, b = score['measures'][i], score['measures'][j]
            start = number(a['q']) + number(s['start'].get('offset_q', 0))
            end = number(b['q']) + number(s['end'].get('offset_q', number(b['end']) - number(b['q'])))
            rows.append({'occurrence': len(rows) + 1, 'route_start': i, 'route_end': j + 1,
                         'performed_route': route[i:j + 1], 'start_q': start, 'end_q': end})
            break
    return rows


def at_sample(alignment, q, end=False):
    points = alignment['points']
    require(len(points) >= 2 and all(x[0] < y[0] and x[1] <= y[1] for x,y in zip(points, points[1:])), 'Nonmonotonic alignment')
    require(points[0][1] <= q <= points[-1][1], 'Boundary outside aligned clock; do not extrapolate')
    exact = [p[0] for p in points if p[1] == q]
    # Match upstream note semantics: attack after a dwell; release before tail dwell.
    # These remain proposals until the actual boundary audio has been checked.
    if exact: return round(exact[0] if end else exact[-1])
    for a,b in zip(points, points[1:]):
        if a[1] < q < b[1]: return round(a[0] + (b[0]-a[0]) * (q-a[1]) / (b[1]-a[1]))
    raise ValueError('Unmapped boundary')


def plan(cfg, root):
    from scorehelp.video.engine.bindings import validate_alignment_binding
    s = segment(cfg, root); rows = []
    for v in cfg['versions']:
        try:
            adapter, d = version_cfg(cfg, root, v); validate_prepared(d); validate_alignment_binding(adapter, adapter['movements'][0])
            score = read(d / 'score.json'); a = read(d / 'alignment.json'); choices = occurrences(score, s)
            require(choices, 'Target missing/cut or leaves selected source range; cannot establish the same complete passage')
            for c in choices: c['music_samples'] = [at_sample(a, c['start_q']), at_sample(a, c['end_q'], end=True)]
            chosen = v.get('occurrence', 1 if len(choices) == 1 else None)
            if chosen is None:
                rows.append({'id': v['id'], 'status': 'needs-occurrence', 'candidates': choices}); continue
            require(isinstance(chosen, int) and 1 <= chosen <= len(choices), 'Invalid occurrence selection')
            row = {'id': v['id'], 'status': 'candidate', **choices[chosen - 1], 'sample_rate': a['sample_rate'],
                   'alignment_sha256': digest(d / 'alignment.json'), 'binding_sha256': digest(d / 'alignment-inputs.json'),
                   'segment_sha256': digest(root / 'segment.json'), 'audio_samples': read(d / 'audio.json')['samples']}
            require(0 <= row['music_samples'][0] < row['music_samples'][1] <= row['audio_samples'], 'Invalid mapped audio boundaries')
            row['proposal_key'] = key(row); rows.append(row)
        except Exception as exc:
            rows.append({'id': v['id'], 'status': 'failed', 'error': str(exc)})
    write(root / 'plan.json', {'segment': s, 'versions': rows, 'order': cfg['order']})
    return rows


def review_versions(cfg, root, review_file):
    rows = plan(cfg, root); supplied = read(review_file)
    require(set(supplied) <= {r['id'] for r in rows}, 'Unknown reviewed version')
    results = {}
    for r in rows:
        if r['id'] not in supplied: continue
        review = supplied[r['id']]
        require(r['status'] == 'candidate' and review.get('proposal_key') == r['proposal_key'], 'Review must bind current per-version proposal')
        require(review.get('status') in ('accepted', 'missing', 'low-confidence', 'incompatible'), 'Explicit alignment review status required')
        require(review.get('evidence') and review.get('findings'), 'Save actual audio/score evidence and findings')
        refs = []
        for p in review['evidence']:
            fp = local(root, p); refs.append({'path': p, 'sha256': digest(fp)})
        if review['status'] == 'accepted':
            if measure_mode(cfg): check_measure_review(review, r['start_q'], r['end_q'])
            require(review.get('sync_checked') and review.get('natural_boundaries_checked') and not review.get('unresolved'), 'Actual sync and natural boundary checks required')
            a,b = review['crop_samples']; x,y = r['music_samples']
            require(all(isinstance(i, int) for i in (a,b)) and 0 <= a <= x < y <= b <= r['audio_samples'], 'Crop must enclose music boundaries inside recording')
            require(review.get('next_music_sample') is not None and b <= review['next_music_sample'] <= r['audio_samples'], 'Tail must stop before verified next music onset')
            ranges = sorted(review.get('checked_ranges_samples', [])); cursor = a
            for lo,hi in ranges:
                require(lo <= cursor and hi > lo, 'Sync review has uncovered interval'); cursor = max(cursor, hi)
            require(cursor >= b, 'Sync review must cover entire selected clip')
        folder = root / 'reviews' / r['id']; folder.mkdir(parents=True, exist_ok=True)
        value = {'proposal': r, 'review': review, 'artifacts': refs}
        write(folder / (r['proposal_key'] + '.json'), value); results[r['id']] = review['status']
    return results


def ready(cfg, root):
    from .engine.structure import validate_structure
    selected = segment(cfg, root)
    original = source_score(cfg, root)['measures']
    extent = number(original[selected['end']['measure'] - 1]['end']) - number(original[selected['start']['measure'] - 1]['q'])
    validate_structure(cfg.get('structure'), extent)
    if measure_mode(cfg): validate_fast_source(root, [{'score':str(root/cfg['score']),'pdf':str(root/cfg['pdf'])}])
    rows = plan(cfg, root); result = []
    for r in rows:
        require(r['status'] == 'candidate', f'{r["id"]}: {r.get("error", r["status"])}; no version may be silently omitted')
        value = read(root / 'reviews' / r['id'] / (r['proposal_key'] + '.json'))
        require(value['proposal'] == r and value['review']['status'] == 'accepted', f'{r["id"]}: rejected/unreviewed alignment')
        for ref in value['artifacts']: require(digest(local(root, ref['path'])) == ref['sha256'], 'Review evidence changed')
        result.append(value)
    if measure_mode(cfg):
        for version in cfg['versions']:
            _,directory=version_cfg(cfg,root,version);validate_native(directory)
        for value in result:
            r = value['proposal']; check_measure_review(value['review'], r['start_q'], r['end_q'])
        return result
    from scorehelp.score.rhythm import comparison_video_check
    proposals = {r['id']: r for r in rows}
    for v in cfg['versions']:
        adapter, d = version_cfg(cfg, root, v)
        comparison_video_check(adapter['movements'][0], d, root / 'segment.json', proposals[v['id']])
    return result


def implementation_hash():
    from scorehelp.core.implementation import implementation_refs
    return key(implementation_refs())


def rhythm_refs(cfg, root):
    refs = []
    if measure_mode(cfg): return refs
    for v in cfg['versions']:
        _, d = version_cfg(cfg, root, v)
        refs.extend({'path': str(d / n), 'sha256': digest(d / n)} for n in ('rhythm-review.json', 'rhythm-video-review.json'))
    return refs


def fingerprint(cfg, root):
    from .review_gates import confirmation_refs
    return key({'human_decisions':confirmation_refs(root), 'rhythm': rhythm_refs(cfg, root), 'config': cfg, 'reviews': ready(cfg, root), 'segment': read(root / 'segment.json'), 'code': implementation_hash()})


def approval(cfg, root):
    from .review_gates import require_confirmations
    require_confirmations(cfg,root)
    a = read(root / 'approval.json'); require(a['fingerprint'] == fingerprint(cfg, root), 'Approval stale; update affected inputs and inherit actual authorization')
    if measure_mode(cfg):
        require(a.get('mode') == 'measure-window' and bool(a.get('statement')), 'Measure authorization missing')
        return a
    require(a['preview_sha256'] == digest(root / 'preview.json'), 'Approved preview changed')
    for ref in read(root / 'preview.json')['artifacts']:
        require(digest(local(root, ref['path'])) == ref['sha256'], 'Preview artifact changed')
    require(a['team_sha256'] == digest(root / 'team-review.json'), 'Team review changed')
    return a


def approve(cfg, root, statement, inherit=False):
    from .review_gates import require_confirmations
    require_confirmations(cfg,root)
    require(statement and statement.strip(), 'Actual user statement required')
    h = fingerprint(cfg, root)
    if measure_mode(cfg):
        previous = read(root / 'approval.json') if inherit else None
        if inherit: require(bool(previous.get('statement')), 'Previous authorization missing')
        value = {'mode': 'measure-window', 'fingerprint': h, 'statement': statement, 'inherited': previous}
        write(root / 'approval.json', value); return value
    preview = read(root / 'preview.json'); team = read(root / 'team-review.json')
    require(preview['fingerprint'] == h and team['fingerprint'] == h, 'Preview/team review stale')
    for ref in preview['artifacts']: require(digest(local(root, ref['path'])) == ref['sha256'], 'Preview evidence changed')
    people = {r['name'] for r in team['reviewers'] if r.get('approved') and r.get('scope') == 'whole-program' and not r.get('unresolved')}
    require(len(people) >= 3, 'Three real independent whole-program reviews required')
    previous = read(root / 'approval.json') if inherit else None
    receipt = {'fingerprint': h, 'statement': statement, 'preview_sha256': digest(root / 'preview.json'), 'team_sha256': digest(root / 'team-review.json'), 'inherited': previous}
    write(root / 'approval.json', receipt); return receipt


def clean_candidates(root):
    return [p for folder in ('previews', 'renders') for p in (root / folder).rglob('*')
            if p.is_file() and (p.name.startswith('part-') and p.suffix == '.mov' or p.name == 'final.partial.mov')]


def main(argv=None):
    parser = argparse.ArgumentParser(description='同一乐章、同一段落的版本对比；见 COMPARISON_WORKFLOW.md')
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('init'); p.add_argument('--manifest', required=True); p.add_argument('--song', required=True); p.add_argument('--project')
    for command in ['locate', 'confirm', 'prepare', 'align', 'plan', 'review', 'preview', 'approve', 'render', 'resume', 'deliver', 'status', 'rerun', 'clean', 'covers', 'relabel', 'crop-review', 'confirm-crops', 'structure-review', 'confirm-structure']:
        p = sub.add_parser(command); p.add_argument('--project', required=True)
        if command in ('locate', 'review'): p.add_argument('--evidence', required=True)
        if command == 'confirm': p.add_argument('--candidate', required=True); p.add_argument('--statement', required=True)
        if command in ('prepare', 'align', 'rerun'): p.add_argument('--version', required=command == 'rerun')
        if command == 'approve': p.add_argument('--statement', required=True); p.add_argument('--inherit', action='store_true')
        if command == 'deliver': p.add_argument('--review')
        if command in ('deliver','render','resume'): p.add_argument('--replace-video',metavar='RECEIPT_SHA256')
        if command == 'crop-review': p.add_argument('--evidence')
        if command in ('confirm-crops','confirm-structure'): p.add_argument('--statement',required=True)
        if command in ('render','resume'):
            p.add_argument('--detach',action='store_true');p.add_argument('--deliver',action='store_true')
        if command == 'relabel': p.add_argument('--source', required=True)
        if command == 'clean': p.add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    if args.command == 'init': return initialize(args.manifest, args.song, args.project)
    cfg, root = load(args.project)
    if args.command == 'status':
        from .background import status
        return {'task':read(root/'task.json'),'status':read(root/'status.json') if (root/'status.json').exists() else {},'background':status(root)}
    if args.command in ('crop-review','confirm-crops','structure-review','confirm-structure'):
        from .review_gates import command
        with render_lock(root/'review-gates'):
            return command(cfg,root,args.command,getattr(args,'evidence',None),getattr(args,'statement',None))
    if args.command in ('render','resume'):
        if args.deliver and not args.detach: raise ValueError('--deliver requires --detach')
        if args.replace_video and not args.deliver: raise ValueError('--replace-video requires --deliver')
        if args.detach:
            from .background import start
            return start(args.project,'compare',resume=args.command=='resume',deliver=args.deliver,replace_video_receipt=args.replace_video)
    with render_lock(root):
        if args.command not in ('status', 'clean', 'deliver'):
            task = read(root / 'task.json'); task['status'] = 'working'; write(root / 'task.json', task)
        if args.command == 'locate': return locate(cfg, root, args.evidence)
        if args.command == 'confirm': return select_segment(cfg, root, args.candidate, args.statement)
        if args.command in ('prepare', 'align'): return run_versions(cfg, root, args.command, args.version)
        if args.command == 'plan': return plan(cfg, root)
        if args.command == 'review': return review_versions(cfg, root, args.evidence)
        if args.command == 'approve': return approve(cfg, root, args.statement, args.inherit)
        if args.command == 'rerun':
            matches = [v for v in cfg['versions'] if v['id'] == args.version]; require(matches, 'Unknown version ID')
            matches[0]['revision'] = uuid.uuid4().hex; write(args.project, cfg)
            return run_versions(cfg, root, 'prepare', args.version)
        if args.command == 'clean':
            from scorehelp.core.completion import confirmed_cleanup as cleanup
            return cleanup(root, clean_candidates(root), apply=args.apply)
        if args.command == 'status': return {'task': read(root / 'task.json'), 'status': read(root / 'status.json') if (root / 'status.json').exists() else {'stage': 'working'}}
        from scorehelp.video.comparison_render import render, deliver, comparison_covers
        if args.command == 'relabel':
            from .relabel import relabel
            return relabel(cfg, root, args.source)
        if args.command == 'covers': return {'covers': comparison_covers(cfg, root)}
        if args.command in ('render', 'resume', 'preview'):
            try: return render(cfg, root, preview=args.command == 'preview')
            except BaseException as exc:
                write(root / 'status.json', {'stage': 'paused' if isinstance(exc, KeyboardInterrupt) else 'failed', 'error': str(exc)})
                raise
        if args.command == 'deliver': return deliver(cfg, root, args.review, replace_video_receipt=args.replace_video)
        return {'task': read(root / 'task.json'), 'status': read(root / 'status.json') if (root / 'status.json').exists() else {'stage': 'working'}, 'versions': plan(cfg, root) if (root / 'segment.json').exists() else 'localization pending'}


if __name__ == '__main__':
    try:
        print(json.dumps(main(), ensure_ascii=False, indent=2))
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        sys.exit(f'停止：{exc}')
