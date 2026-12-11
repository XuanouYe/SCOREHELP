"""Project reviewed single-staff parts onto shared display staves."""
from copy import deepcopy
import xml.etree.ElementTree as ET

from .score import XMLID
from .structure import position


MEI = '{http://www.music-encoding.org/ns/mei}'


def restore_repeat_barlines(mei, repeat_ranges):
    """Restore source-verified repeat signs in the display score."""
    root = ET.fromstring(mei)
    measures = {int(m.get('n')): m for m in root.iter(MEI + 'measure')}
    for first, last in repeat_ranges:
        if (type(first) is not int or type(last) is not int or first > last
                or first not in measures or last not in measures):
            raise ValueError(f'Invalid engraving repeat range: {first}, {last}')
        for index, edge, mark in ((first, 'left', 'rptstart'), (last, 'right', 'rptend')):
            measure = measures[index]
            if measure.get(edge) not in (None, 'single', mark):
                raise ValueError(f'Repeat sign conflicts with engraved barline at measure {index}')
            measure.set(edge, mark)
    return ET.tostring(root, encoding='unicode')


def repair_hairpins(mei, score, repairs):
    """Apply reviewed same-measure timestamps to specific native hairpins."""
    root = ET.fromstring(mei)
    definitions = list(root.iter(MEI + 'staffDef'))
    numbers = {staff['id']: definition.get('n')
               for staff, definition in zip(score['staves'], definitions, strict=True)}
    for repair in repairs:
        index = repair['measure']
        measure = next(m for m in root.iter(MEI + 'measure') if m.get('n') == str(index))
        end = repair['end']
        matches = [hp for hp in measure.findall(MEI + 'hairpin')
                   if hp.get('staff') == numbers[repair['staff']]
                   and hp.get('form') == repair['form']
                   and hp.get('tstamp') == repair['before']
                   and hp.get('tstamp2') == f'0m+{end}']
        if len(matches) != 1 or not 1 <= position(repair['start']) < position(end):
            raise ValueError(f'Reviewed hairpin correction no longer matches: {repair}')
        matches[0].set('tstamp', repair['start'])
    return ET.tostring(root, encoding='unicode')


def repair_dynamics(mei, score, repairs):
    """Apply source-verified edits to exact native dynamic marks."""
    root = ET.fromstring(mei)
    definitions = list(root.iter(MEI + 'staffDef'))
    numbers = {staff['id']: definition.get('n')
               for staff, definition in zip(score['staves'], definitions, strict=True)}
    measures = {m.get('n'): m for m in root.iter(MEI + 'measure')}
    for repair in repairs:
        measure = measures.get(str(repair['measure']))
        before = repair.get('before', 'other-dynamics')
        candidates = [] if measure is None else measure.findall(MEI + 'dynam')
        matches = [mark for mark in candidates
                   if mark.get('staff') == numbers.get(repair['staff'])
                   and mark.get('tstamp') == repair['beat']
                   and ''.join(mark.itertext()).strip() == before]
        symbol = repair['symbol']
        if len(matches) != 1:
            raise ValueError(f'Reviewed dynamic correction no longer matches: {repair}')
        mark = matches[0]
        if symbol is None and 'positions' not in repair:
            measure.remove(mark)
            continue
        if symbol not in ('ppp', 'pp', 'p', 'mp', 'mf', 'f', 'ff', 'fff', 'fp', 'mfp', 'sf', 'sfp', 'sfz'):
            raise ValueError(f'Unsupported reviewed dynamic symbol: {repair}')
        for child in list(mark):
            mark.remove(child)
        mark.text = symbol
        if 'positions' in repair:
            targets = [(str(p['measure']), numbers.get(p['staff']), p['beat']) for p in repair['positions']]
            if not targets or len(set(targets)) != len(targets):
                raise ValueError(f'Provide distinct reviewed dynamic positions: {repair}')
            measure.remove(mark)
            for index, (measure_number, staff, beat) in enumerate(targets):
                destination = measures.get(measure_number)
                if destination is None or staff is None or position(beat) < 1:
                    raise ValueError(f'Invalid reviewed dynamic position: {repair}')
                if any(n.get('staff') == staff and n.get('tstamp') == beat
                       for n in destination.findall(MEI + 'dynam')):
                    raise ValueError(f'Reviewed dynamic position is already occupied: {repair}')
                projected = deepcopy(mark)
                projected.set('staff', staff)
                projected.set('tstamp', beat)
                if index and projected.get(XMLID):
                    projected.set(XMLID, f'{projected.get(XMLID)}-copy{index}')
                destination.append(projected)
    return ET.tostring(root, encoding='unicode')


def clef_octaves(clef):
    if clef is None or 'dis' not in clef.attrib:
        return 0
    octaves = {'8': 1, '15': 2, '22': 3}[clef.get('dis')]
    return -octaves if clef.get('dis.place') == 'below' else octaves


def written_notation(node, octaves):
    attrs = {key: value for key, value in node.attrib.items() if key != XMLID}
    if node.tag == MEI + 'note' and 'oct' in attrs:
        attrs['oct'] = str(int(attrs['oct']) - octaves)
    if node.tag == MEI + 'clef' and clef_octaves(node) == octaves:
        attrs.pop('dis', None)
        attrs.pop('dis.place', None)
    return node.tag, attrs, (node.text or '').strip(), [written_notation(child, octaves) for child in node]


def remap_doubled_controls(measure, aliases):
    """Point octave-doubled controls at the shared ink and remove identical copies."""
    redirected = []
    original = []
    for control in measure:
        if control.tag == MEI + 'staff':
            continue
        changed = False
        for attr in ('startid', 'endid', 'plist'):
            value = control.get(attr)
            if value is None:
                continue
            tokens = [aliases.get(token, token) for token in value.split()]
            if tokens != value.split():
                control.set(attr, ' '.join(tokens))
                changed = True
        (redirected if changed else original).append(control)
    for control in redirected:
        signature = written_notation(control, 0)
        if any(written_notation(other, 0) == signature for other in original):
            measure.remove(control)
        else:
            original.append(control)


def combine_staves(mei, score, groups):
    root = ET.fromstring(mei)
    source = {staff['id']: staff for staff in score['staves']}
    owners = {sid: sid for sid in source}
    claimed = set()
    for group in groups:
        if len(group) < 2 or len(set(group)) != len(group) or set(group) - source.keys() or claimed.intersection(group):
            raise ValueError(f'Invalid shared staff group: {group}')
        claimed.update(group)
        owners.update(dict.fromkeys(group, group[0]))
    definitions = list(root.iter(MEI + 'staffDef'))
    if len(definitions) != len(source):
        raise ValueError('Shared staves require one stable source definition per staff')
    numbers = dict(zip(source, (d.get('n') for d in definitions), strict=True))
    clefs = {sid: definition.find(MEI + 'clef') for sid, definition in zip(source, definitions, strict=True)}
    visible = [sid for sid, owner in owners.items() if sid == owner]
    compact = {sid: str(i) for i, sid in enumerate(visible, 1)}
    number_map = {numbers[sid]: compact[owner] for sid, owner in owners.items()}
    parents = {child: parent for parent in root.iter() for child in parent}
    for sid, definition in zip(source, definitions, strict=True):
        if sid in compact:
            definition.set('n', compact[sid])
        else:
            parents[definition].remove(definition)

    omitted_rests = set()
    doubled = {}
    measures = list(root.iter(MEI + 'measure'))
    for measure in measures:
        staves = {staff.get('n'): staff for staff in measure.findall(MEI + 'staff')}
        for group in groups:
            base, *others = [staves[numbers[sid]] for sid in group]
            base_layers = base.findall(MEI + 'layer')
            layers = list(base_layers)
            base_clef = clefs[group[0]]
            base_octaves = clef_octaves(base_clef)
            for sid, staff in zip(group[1:], others, strict=True):
                staff_layers = staff.findall(MEI + 'layer')
                clef = clefs[sid]
                octaves = clef_octaves(clef)
                # The original combined staff can use one line of ink for
                # instruments whose written notes agree in octave-shifted clefs.
                if (clef is not None and base_clef is not None and octaves != base_octaves
                        and all(clef.get(attr) == base_clef.get(attr) for attr in ('shape', 'line'))
                        and [written_notation(layer, octaves) for layer in staff_layers]
                        == [written_notation(layer, base_octaves) for layer in base_layers]):
                    for base_layer, staff_layer in zip(base_layers, staff_layers, strict=True):
                        for kept, duplicate in zip(base_layer.iter(), staff_layer.iter(), strict=True):
                            if kept.get(XMLID) and duplicate.get(XMLID):
                                doubled['#' + duplicate.get(XMLID)] = '#' + kept.get(XMLID)
                else:
                    layers.extend(staff_layers)
            # A silent player's whole-bar rest is redundant on a shared staff.
            rests = [layer for layer in layers if len(layer) == 1 and layer[0].tag in (MEI + 'mRest', MEI + 'mSpace')]
            drop = rests if len(rests) < len(layers) else rests[1:]
            for layer in drop:
                omitted_rests.update(node.get(XMLID) for node in layer.iter() if node.get(XMLID))
            for layer in list(base):
                if layer.tag == MEI + 'layer':
                    base.remove(layer)
            for i, layer in enumerate((layer for layer in layers if layer not in drop), 1):
                layer.set('n', str(i))
                base.append(layer)
            for staff in others:
                measure.remove(staff)
        for staff in measure.findall(MEI + 'staff'):
            staff.set('n', number_map[staff.get('n')])
        remap_controls(measure, number_map)
    if doubled:
        for measure in measures:
            remap_doubled_controls(measure, doubled)
    for event in score['events']:
        event['staff'] = owners[event['staff']]
        if event['id'] in omitted_rests:
            if event['kind'] != 'rest':
                raise ValueError('Shared staff projection tried to hide a sounding event')
            event['visible'] = False
        if '#' + event['id'] in doubled:
            event['visible'] = False
    score['staves'] = [source[sid] for sid in visible]
    return ET.tostring(root, encoding='unicode')


def remap_controls(measure, number_map):
    """A shared instruction needs one copy when former parts agree."""
    seen = {}
    for node in list(measure):
        if 'staff' not in node.attrib:
            continue
        old_staff = node.get('staff')
        target = [number_map.get(n, n) for n in old_staff.split()]
        node.set('staff', ' '.join(dict.fromkeys(target)))
        if node.tag not in (MEI + 'dir', MEI + 'dynam', MEI + 'hairpin') or len(target) != 1:
            continue
        attrs = tuple(sorted((k, v) for k, v in node.attrib.items() if k not in (XMLID, 'vgrp')))
        text = ' '.join(''.join(node.itertext()).split())
        signature = (node.tag, attrs, text)
        previous = seen.setdefault(signature, old_staff)
        if previous != old_staff:
            measure.remove(node)
    for child in measure:
        for node in child.iter():
            if node is not child and 'staff' in node.attrib:
                target = [number_map.get(n, n) for n in node.get('staff').split()]
                node.set('staff', ' '.join(dict.fromkeys(target)))


def phrase_staves(score, geometry, boundaries):
    if (len(boundaries) < 2 or boundaries[0] != 0 or boundaries[-1] != position(score['total_q'])
            or any(b <= a for a, b in zip(boundaries, boundaries[1:]))):
        raise ValueError('Reading layout boundaries must cover the complete excerpt')
    events = [(e['staff'], position(e['q']), position(e['duration']), e['grace'])
              for e in score['events'] if e['kind'] != 'rest' and e.get('is_player', True)]
    dependencies = [set(d['staves']) for d in geometry['staff_dependencies']]
    result = []
    for start, end in zip(boundaries, boundaries[1:]):
        active = {staff for staff, q, duration, grace in events if q < end
                  and (q + duration > start or grace and q >= start)}
        before = -1
        while len(active) != before:
            before = len(active)
            for group in dependencies:
                if group & active:
                    active.update(group)
        if not active:
            raise ValueError('Reading layout phrase has no sounding staff')
        result.append({'start': start, 'staves': sorted(active)})
    return result
