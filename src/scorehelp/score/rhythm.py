"""SCOREHELP rhythm evidence gates. Never infer PDF approval from XML validity."""
from fractions import Fraction as F
from pathlib import Path
import re
import xml.etree.ElementTree as ET
import zipfile
from scorehelp.core.lifecycle import digest, read, write


def source_rows(path):
    path = Path(path)
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            container = ET.fromstring(z.read('META-INF/container.xml'))
            name = next(e.get('full-path') for e in container.iter() if e.tag.endswith('rootfile'))
            root = ET.fromstring(z.read(name))
    else:
        root = ET.parse(path).getroot()
    for e in root.iter():
        e.tag = e.tag.split('}')[-1]
    if root.tag != 'score-partwise':
        raise ValueError('Rhythm audit requires partwise MusicXML')
    rows = []
    for pi, part in enumerate(root.findall('part'), 1):
        div = F(1)
        for mi, measure in enumerate(part.findall('measure'), 1):
            cursor = previous = F(0); ordinal = 0; groups = {}
            for e in measure:
                if e.tag == 'attributes' and e.find('divisions') is not None:
                    div = F(e.findtext('divisions'))
                    if div <= 0: raise ValueError('Invalid divisions')
                elif e.tag in ('backup', 'forward'):
                    duration = F(e.findtext('duration', '0')) / div
                    if duration < 0: raise ValueError('Negative cursor duration')
                    cursor += duration * (-1 if e.tag == 'backup' else 1)
                    if cursor < 0: raise ValueError('Negative voice cursor')
                elif e.tag == 'note':
                    ordinal += 1
                    grace = e.find('grace') is not None
                    chord = e.find('chord') is not None
                    duration = F(0) if grace else F(e.findtext('duration', '0')) / div
                    if duration < 0: raise ValueError('Negative note duration')
                    q = previous if chord else cursor
                    previous = q
                    staff, voice = e.findtext('staff', '1'), e.findtext('voice', '1')
                    event = dict(source_id=f's-p{pi}-m{mi}-n{ordinal}', q=str(q), duration=str(duration),
                                 kind='rest' if e.find('rest') is not None else ('pitched' if e.find('pitch') is not None else 'unpitched'),
                                 grace=grace, chord=chord, visible=e.get('print-object') != 'no',
                                 cue=e.find('cue') is not None,
                                 ties=sorted({x.get('type') for x in e.findall('tie') + e.findall('./notations/tied')}))
                    groups.setdefault((staff, voice), []).append(event)
                    if not chord: cursor += duration
            # Empty measures must also be explicitly reconciled with the PDF.
            if not groups: groups[('1', '1')] = []
            for (staff, voice), events in groups.items():
                rows.append(dict(id=f'p{pi}/m{mi}/s{staff}/v{voice}', part=part.get('id'),
                                 measure=mi, label=measure.get('number'), staff=staff, voice=voice, events=events))
    if not rows: raise ValueError('Empty rhythm inventory')
    return rows


def changes(log):
    if log is None: return []
    result = []; section = None
    for line in Path(log).read_text().splitlines():
        match = re.match(r'^(drop_dot|trim_gap|trim_rest|trim_note|padded|extended|overflow_cut): (\d+)', line)
        if match:
            section = match[1]; continue
        if section and line.startswith('    ') and line.strip():
            result.append(dict(id=f'change-{len(result)+1}', operation=section, detail=line.strip()))
        elif line.strip():
            section = None
        if line.startswith('pages:'):
            result.append(dict(id=f'change-{len(result)+1}', operation='empty/divisions-summary', detail=line))
    return result


def inventory(score, pdf, log=None):
    return dict(schema=1, score_sha256=digest(score), pdf_sha256=digest(pdf),
                postprocess_sha256=digest(log) if log else None,
                rows=source_rows(score), changes=changes(log))


def evidence(row):
    return (row.get('checked') is True and type(row.get('pdf_page')) is int and row['pdf_page'] > 0
            and isinstance(row.get('evidence'), str) and bool(row['evidence'].strip()))


def validate_review(current, path):
    if not Path(path).is_file():
        raise ValueError('Missing rhythm review: ' + str(path) + '; see RHYTHM_REVIEW.md')
    review = read(path)
    if review.get('schema') != 1 or review.get('unresolved') != []:
        raise ValueError('Rhythm review requires schema=1 and unresolved=[]')
    for k in ('score_sha256', 'pdf_sha256', 'postprocess_sha256'):
        if review.get(k) != current[k]: raise ValueError('Rhythm review stale: ' + k)
    for key in ('rows', 'changes'):
        actual = review.get(key, [])
        if not isinstance(actual, list) or len(actual) != len(current[key]):
            raise ValueError('Incomplete rhythm review: ' + key)
        indexed = {r['id']: r for r in actual}
        if len(indexed) != len(actual): raise ValueError('Duplicate rhythm review rows')
        for expected in current[key]:
            row = indexed.get(expected['id'], {})
            if not evidence(row): raise ValueError('Missing PDF rhythm evidence: ' + expected['id'])
            field = 'events' if key == 'rows' else 'detail'
            if row.get(field) != expected[field]:
                raise ValueError('PDF rhythm sequence/change differs: ' + expected['id'])
    return review


def score_audit(song, job, check=True):
    log = None if job.get('input_mode') == 'pdf_musicxml' else song / 'logs/03-postprocess.log'
    current = inventory(job['merged'], song / 'input/score.pdf', log)
    write(song / 'context/rhythm-inventory.json', current)
    if check:
        from scorehelp.score.same_source import is_fast, validate
        if is_fast(job):
            validate(song, job)
        else:
            validate_review(current, song / 'context/rhythm-review.json')
    return current


def validate_projection(current, data):
    """Compare every expanded event, including rests, against source musical time."""
    expected = {e['source_id']: (row, e) for row in current['rows'] for e in row['events']}
    actual = {}
    for e in data['events']:
        key = (e['measure'], e['source_id'])
        if key in actual: raise ValueError('Duplicate projected rhythm event')
        actual[key] = e
    count = 0
    for m in data['measures']:
        for sid, (row, e) in expected.items():
            if row['measure'] != m['source_index']: continue
            count += 1; item = actual.get((m['index'], sid))
            if item is None: raise ValueError('Missing projected rest/note: ' + sid)
            if (F(*item['q']) - F(*m['q']) != F(e['q']) or F(*item['duration']) != F(e['duration'])
                    or item['kind'] != e['kind'] or item['voice'] != row['voice']
                    or item['staff'] != f"{row['part']}:{row['staff']}"):
                raise ValueError('Projected rhythm differs: ' + sid)
    if len(actual) != count: raise ValueError('Unexpected projected rhythm events')


def movement_audit(m, d, check=True):
    current = inventory(m['score'], m['pdf'])
    data = read(d / 'score.json')
    if data.get('source_sha256') != current['score_sha256']:
        raise ValueError('Prepared score stale; run prepare')
    validate_projection(current, data)
    write(d / 'rhythm-inventory.json', current)
    if data.get('source_route') != (m.get('source_route') or list(range(1, max(r['measure'] for r in current['rows']) + 1))):
        raise ValueError('Prepared performance route stale; run prepare')
    if check: validate_review(current, d / 'rhythm-review.json')
    return current


def entry_ids(data):
    """All sounding entries, including first entries and entries after implicit gaps."""
    groups = {}
    for e in data['events']:
        groups.setdefault((e['staff'], e['voice']), []).append(e)
    result = []
    for events in groups.values():
        end = None; resting = False
        for e in sorted(events, key=lambda x: F(*x['q'])):
            if e.get('grace') or not e.get('is_player', True): continue
            q, duration = F(*e['q']), F(*e['duration'])
            if e['kind'] == 'rest': resting = True; continue
            if end is None or resting or q > end: result.append(e['id'])
            end = max(end or q, q + duration); resting = False
    return sorted(result)


def video_check(m, d):
    movement_audit(m, d)
    if not (d / 'rhythm-video-review.json').is_file():
        raise ValueError('Missing rhythm-video-review.json; see RHYTHM_REVIEW.md')
    review = read(d / 'rhythm-video-review.json')
    names = ('score.json', 'geometry.json', 'score.svg', 'score.mei', 'alignment.json', 'alignment-inputs.json')
    if review.get('bindings') != {n: digest(d / n) for n in names} or review.get('unresolved') != []:
        raise ValueError('Video rhythm review missing/stale')
    entries = entry_ids(read(d / 'score.json'))
    rows = review.get('entries', [])
    if sorted(r.get('id', '') for r in rows) != entries:
        raise ValueError('Review every voice entry after rests, including first entries')
    for r in rows:
        if not evidence(r) or not r.get('audio_evidence') or not r.get('visual_evidence'):
            raise ValueError('Entry needs PDF, actual recording and rendered score evidence')
    # Full source coverage also checks native rest order even in bars without an entry.
    if review.get('engraving_rows') != [r['id'] for r in source_rows(m['score'])] or not review.get('engraving_evidence'):
        raise ValueError('Review full native engraving rhythm coverage')
    return [d / 'rhythm-review.json', d / 'rhythm-video-review.json']


def comparison_review_scope(m, d, segment_path, proposal):
    """Derive the exported occurrence from bound source boundaries, never review input.

    Includes rests and held notes intersecting a partial measure. Acoustic entry
    evidence is scoped, while the upstream source/projection audit remains full.
    """
    segment_path = Path(segment_path)
    if proposal.get('segment_sha256') != digest(segment_path):
        raise ValueError('Comparison rhythm segment changed')
    data = read(d / 'score.json'); segment = read(segment_path)['candidate']
    measures = data['measures']; a, b = proposal['route_start'], proposal['route_end']
    if not (type(a) is int and type(b) is int and 0 <= a < b <= len(measures)):
        raise ValueError('Invalid comparison performed route bounds')
    route = data['source_route'][a:b]
    first, last = segment['start']['measure'], segment['end']['measure']
    if (route != proposal['performed_route'] or route[0] != first or route[-1] != last
            or set(route) != set(range(first, last + 1))):
        raise ValueError('Comparison rhythm route differs from selected source segment')
    start = F(*measures[a]['q']) + F(str(segment['start'].get('offset_q', 0)))
    end = F(*measures[b - 1]['q']) + F(str(segment['end'].get(
        'offset_q', F(*measures[b - 1]['end']) - F(*measures[b - 1]['q']))))
    if (not F(*measures[a]['q']) <= start < end <= F(*measures[b - 1]['end'])
            or float(start) != proposal['start_q'] or float(end) != proposal['end_q']):
        raise ValueError('Comparison rhythm performed q bounds differ from segment')
    events = data['events']; ids = [e['id'] for e in events]
    if len(set(ids)) != len(ids): raise ValueError('Duplicate comparison event IDs')
    selected = []; entering = []; leaving = []
    for e in events:
        q, length = F(*e['q']), F(*e['duration']); stop = q + length
        overlaps = start <= q < end if length == 0 else q < end and stop > start
        if not overlaps: continue
        selected.append(e)
        if e['kind'] == 'rest' or e.get('grace') or not e.get('is_player', True): continue
        if q < start or (q == start and e.get('tie_stop')): entering.append(e['id'])
        if stop > end or (stop == end and e.get('tie_start')): leaving.append(e['id'])
    selected_ids = [e['id'] for e in selected]; selected_set = set(selected_ids)
    source_measures = {e['source_measure'] for e in selected}
    # Rows without events still belong to any performed measure intersecting scope.
    source_measures.update(mm['source_index'] for mm in measures[a:b]
                           if F(*mm['q']) < end and F(*mm['end']) > start)
    visible = [e['id'] for e in selected if e.get('visible', True)]
    geometry = read(d / 'geometry.json'); nodes = geometry['notes']
    by_id = {n['id']: n for n in nodes}
    if len(by_id) != len(nodes): raise ValueError('Duplicate comparison geometry IDs')
    svg_ids = {n.get('id') for n in ET.parse(d / 'score.svg').getroot().iter() if n.get('id')}
    for e in selected:
        if not e.get('visible', True): continue
        node = by_id.get(e['id'], {})
        if node.get('staff') != e['staff'] or node.get('svg_id') not in svg_ids:
            raise ValueError('Missing comparison exported note/rest geometry: ' + e['id'])
    entries = entry_ids(data)
    return dict(schema='comparison-segment-rhythm-1', segment_sha256=digest(segment_path),
                proposal_key=proposal['proposal_key'], version_id=proposal['id'],
                occurrence=proposal['occurrence'], performed_q=[str(start), str(end)],
                performed_route=route, event_ids=selected_ids, visible_event_ids=visible,
                entry_ids=[i for i in entries if i in selected_set],
                entering_held_note_ids=entering, leaving_held_note_ids=leaving,
                engraving_rows=[r['id'] for r in source_rows(m['score']) if r['measure'] in source_measures],
                excluded_event_ids=[i for i in ids if i not in selected_set],
                excluded_entry_ids=[i for i in entries if i not in selected_set],
                exclusion_reason='Outside exported performed segment; no acoustic review claimed')


def comparison_video_check(m, d, segment_path, proposal):
    """Comparison-only segment gate; ordinary video_check stays full-movement."""
    movement_audit(m, d)
    review = read(d / 'rhythm-video-review.json')
    names = ('score.json', 'geometry.json', 'score.svg', 'score.mei', 'alignment.json', 'alignment-inputs.json')
    if review.get('bindings') != {n: digest(d / n) for n in names} or review.get('unresolved') != []:
        raise ValueError('Comparison video rhythm review missing/stale')
    scope = comparison_review_scope(m, d, segment_path, proposal)
    if review.get('scope') != scope:
        raise ValueError('Comparison rhythm scope differs; rebuild after segment/proposal change')
    if review.get('engraving_rows') != scope['engraving_rows'] or not review.get('engraving_evidence'):
        raise ValueError('Review all exported comparison engraving rhythm rows')
    boundary = sorted(set(scope['entering_held_note_ids'] + scope['leaving_held_note_ids']))
    for field, expected in (('entries', scope['entry_ids']), ('boundary_notes', boundary)):
        rows = review.get(field, [])
        if not isinstance(rows, list) or sorted(r.get('id', '') for r in rows) != sorted(expected):
            raise ValueError('Review every comparison ' + field + ', including boundary held notes')
        for row in rows:
            if not evidence(row) or not row.get('audio_evidence') or not row.get('visual_evidence'):
                raise ValueError('Comparison entry/boundary needs actual PDF, recording and geometry evidence')
    return [d / 'rhythm-review.json', d / 'rhythm-video-review.json']


def project_check(project, stage):
    cfg = read(project); root = Path(project).resolve().parent
    from scorehelp.video.modes import measure_mode
    if measure_mode(cfg):
        from scorehelp.video.ordinary import load_project, validate_ready
        cfg=load_project(project)
        if stage not in ('align','rhythm-audit'):validate_ready(cfg)
        return {'mode':'measure-window','stage':stage,'note_entries_required':False}
    for raw in cfg['movements']:
        m = dict(raw)
        for k in ('score', 'pdf'): m[k] = str((root / m[k]).resolve())
        d = root / '.score-sync' / m['id']
        if stage == 'rhythm-audit':
            current = movement_audit(m, d, check=False)
            names = ('score.json', 'geometry.json', 'score.svg', 'score.mei', 'alignment.json', 'alignment-inputs.json')
            if all((d / n).is_file() for n in names):
                write(d / 'rhythm-video-inventory.json', dict(
                    bindings={n: digest(d / n) for n in names},
                    engraving_rows=[r['id'] for r in current['rows']],
                    entries=[{'id': i, 'checked': False} for i in entry_ids(read(d / 'score.json'))]))
        elif stage == 'align': movement_audit(m, d)
        else: video_check(m, d)
