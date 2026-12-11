"""Explicit precision profiles and concise, source-bound measure review."""
from pathlib import Path
import hashlib
import json
from scorehelp.core.lifecycle import read, write, digest

MODES = ('note-precise', 'measure-window')

def mode(cfg):
    value = cfg.get('sync_mode', 'measure-window')
    if value not in MODES: raise ValueError('sync_mode must be note-precise or measure-window')
    return value

def measure_mode(cfg): return mode(cfg) == 'measure-window'

def key(value): return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

def measure_bindings(directory):
    d = Path(directory)
    if digest(d/'audio.wav') != read(d/'audio.json').get('prepared_sha256'):
        raise ValueError('Prepared PCM changed since decoding')
    return {n: digest(d / n) for n in ('score.json', 'alignment.json', 'alignment-inputs.json', 'audio.json')}

def check_measure_review(review, start, end):
    """One real passage-level check, never manufactured per-note approvals."""
    from .comparison import number
    if review.get('mode') != 'measure-window' or review.get('reviewed') is not True or not review.get('findings') or review.get('unresolved'):
        raise ValueError('A real measure-window review with findings and no unresolved issues is required')
    error = number(review.get('max_error_measures', 2))
    if not 0 <= error <= 1: raise ValueError('Measure review exceeds one-measure tolerance')
    cursor = start
    for a, b in sorted(review.get('checked_ranges_q', []), key=lambda r: number(r[0])):
        a, b = number(a), number(b)
        if a > cursor + 1e-8 or b <= a: raise ValueError('Measure review has uncovered score interval')
        cursor = max(cursor, b)
    if cursor < end - 1e-8: raise ValueError('Measure review must cover the selected passage')
    if not review.get('route_checked') or not review.get('natural_boundaries_checked'):
        raise ValueError('Check real route and crop boundaries once')

def ordinary_review(directory):
    from .comparison import number
    d = Path(directory); data = read(d / 'measure-review.json'); score = read(d / 'score.json')
    if data.get('bindings') != measure_bindings(d): raise ValueError('Measure review source/clock changed')
    check_measure_review(data, 0, number(score['total_q']))
    return d / 'measure-review.json'

def component_hash(component):
    """Only execution dependencies of a cache, not unrelated publication code."""
    from scorehelp.paths import PACKAGE, VIDEO_RESOURCES
    groups = {
        'score': ['video/engine/score.py', 'video/engine/shared_staves.py', 'video/engine/dashes.py', 'video/engine/hidden_ink.py',
                  'video/engine/engraving_overrides.py', 'video/engine/layout_overrides.py'],
        'visual': ['video/engine/visual.py', 'video/engine/navigation.py', 'video/engine/structure.py', 'video/engine/covers.py',
                   'video/engine/labels.py', 'video/engine/motion.py', 'video/comparison_render.py', 'video/modes.py'],
        'clock': ['video/engine/measure_alignment.py', 'video/engine/alignment.py'],
    }
    files = [PACKAGE / p for p in groups[component]]
    if component in ('score', 'visual'):
        files += [p for p in (VIDEO_RESOURCES / ('scripts' if component == 'visual' else 'assets')).rglob('*') if p.is_file()]
    refs={str(p):digest(p) for p in files if p.is_file()}
    if component=='visual':
        import ast
        p=PACKAGE/'video/comparison_render.py';tree=ast.parse(p.read_text())
        nodes=[n for n in tree.body if isinstance(n,(ast.Import,ast.ImportFrom)) or isinstance(n,ast.FunctionDef) and n.name in ('comparison_bundle','chunk_spec','performed_structure')]
        refs[str(p)]=key([ast.dump(n,include_attributes=False) for n in nodes])
    return key(refs)

def validate_fast_source(root, movements):
    """Reuse an actual accepted source receipt, never a self-declared fast pass."""
    from .bridge import accepted_inputs
    root = Path(root); provenance = read(root / 'source-provenance.json')
    _, _, score, pdf = accepted_inputs(provenance['score_task'])
    for m in movements:
        if digest(m['score']) != digest(score) or digest(m['pdf']) != digest(pdf):
            raise ValueError('Fast mode requires the exact accepted score/PDF; verify edited sources separately')

def validate_native(directory):
    """Mechanical native coverage remains mandatory without note listening forms."""
    import math
    d=Path(directory);score=read(d/'score.json');geo=read(d/'geometry.json')
    ids=[n['id'] for n in geo['notes']]
    required={e['id'] for e in score['events'] if e['kind']!='rest' and e.get('visible',True)}
    if len(ids)!=len(set(ids)) or not required<=set(ids):raise ValueError('Native engraving misses or duplicates visible source events')
    if not geo['measures'] or not geo['staves']:raise ValueError('Native engraving lacks measures/staves')
    if any(not math.isfinite(float(m['x'])) or float(m['width'])<=0 for m in geo['measures']):
        raise ValueError('Invalid native measure geometry')
