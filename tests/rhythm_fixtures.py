"""Synthetic approvals for generated test data ONLY; never production review."""
from scorehelp.core.lifecycle import read, write, digest
from scorehelp.score.rhythm import movement_audit, entry_ids


def approve_source(current, path):
    current['unresolved'] = []
    for row in current['rows'] + current['changes']:
        row.update(checked=True, pdf_page=1, evidence='CONSTRUCTED TEST ONLY, no real PDF review')
    write(path, current)


def approve_movement(m, d, video=True):
    current = movement_audit(m, d, check=False)
    approve_source(current, d / 'rhythm-review.json')
    if not video: return
    names = ('score.json', 'geometry.json', 'score.svg', 'score.mei', 'alignment.json', 'alignment-inputs.json')
    write(d / 'rhythm-video-review.json', {
        'bindings': {n: digest(d / n) for n in names}, 'unresolved': [],
        'engraving_rows': [r['id'] for r in current['rows']],
        'engraving_evidence': 'CONSTRUCTED TEST ONLY, not actual visual acceptance',
        'entries': [dict(id=i, checked=True, pdf_page=1, evidence='Generated fixture',
                         audio_evidence='Known synthetic schedule', visual_evidence='Generated fixture')
                    for i in entry_ids(read(d / 'score.json'))]})


def approve_comparison(m, d, segment_path, proposal):
    """Constructed comparison schedule only, never actual acoustic approval."""
    from scorehelp.score.rhythm import comparison_review_scope
    scope = comparison_review_scope(m, d, segment_path, proposal)
    names = ('score.json', 'geometry.json', 'score.svg', 'score.mei', 'alignment.json', 'alignment-inputs.json')
    row = lambda i: dict(id=i, checked=True, pdf_page=1, evidence='CONSTRUCTED fixture',
                         audio_evidence='Known generated schedule', visual_evidence='Generated geometry')
    write(d / 'rhythm-video-review.json', dict(
        bindings={n: digest(d / n) for n in names}, unresolved=[], scope=scope,
        engraving_rows=scope['engraving_rows'], engraving_evidence='CONSTRUCTED fixture only',
        entries=[row(i) for i in scope['entry_ids']],
        boundary_notes=[row(i) for i in sorted(set(scope['entering_held_note_ids'] + scope['leaving_held_note_ids']))]))
