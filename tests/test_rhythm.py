"""Regression: equal bar length/pitches must not hide reordered rests."""
from pathlib import Path
import sys
import copy
import pytest
from scorehelp.core.lifecycle import write
import scorehelp.score.rhythm as rhythm


def score(tmp_path, body):
    p = tmp_path / 'score.musicxml'
    p.write_text('<score-partwise><part id="P1"><measure number="1"><attributes><divisions>2</divisions></attributes>' + body + '</measure></part></score-partwise>')
    return p


def note(rest=False, voice='1', duration=2):
    return f'<note>{"<rest/>" if rest else "<pitch><step>C</step><octave>4</octave></pitch>"}<duration>{duration}</duration><voice>{voice}</voice></note>'


def accepted(inv):
    r = copy.deepcopy(inv); r['unresolved'] = []
    for row in r['rows'] + r['changes']:
        row.update(checked=True, pdf_page=1, evidence='Synthetic test fixture; not real PDF approval')
    return r


def test_rest_reordering_equal_duration_rejected_even_with_updated_hash(tmp_path):
    p = score(tmp_path, note(True) + note())
    pdf = tmp_path / 'a.pdf'; pdf.write_bytes(b'fixture')
    inv = rhythm.inventory(p, pdf); review = accepted(inv)
    path = tmp_path / 'review.json'; write(path, review)
    rhythm.validate_review(inv, path)
    p = score(tmp_path, note() + note(True))
    current = rhythm.inventory(p, pdf)
    review['score_sha256'] = current['score_sha256']; write(path, review)
    with pytest.raises(ValueError, match='sequence'): rhythm.validate_review(current, path)


def test_backup_forward_voice_positions_and_chord(tmp_path):
    p = score(tmp_path, note(True) + note() + '<backup><duration>4</duration></backup><forward><duration>1</duration></forward>' + note(False, '2') + '<note><chord/><pitch><step>E</step><octave>4</octave></pitch><duration>2</duration><voice>2</voice></note>')
    rows = rhythm.source_rows(p)
    assert [e['q'] for e in rows[0]['events']] == ['0', '1']
    assert [e['q'] for e in rows[1]['events']] == ['1/2', '1/2']


def test_missing_coverage_and_unreviewed_change_block(tmp_path):
    p = score(tmp_path, note(True) + note())
    pdf = tmp_path / 'a.pdf'; pdf.write_bytes(b'fixture')
    log = tmp_path / 'log'; log.write_text('trim_rest: 1\n    page1 m1 P1 v1\npadded: 0\n')
    inv = rhythm.inventory(p, pdf, log); r = accepted(inv); path = tmp_path / 'r.json'
    r['changes'][0]['checked'] = False; write(path, r)
    with pytest.raises(ValueError, match='evidence'): rhythm.validate_review(inv, path)
    r = accepted(inv); r['rows'] = []; write(path, r)
    with pytest.raises(ValueError, match='Incomplete'): rhythm.validate_review(inv, path)


def test_projected_rest_shift_rejected(tmp_path):
    p = score(tmp_path, note(True) + note())
    pdf = tmp_path / 'a.pdf'; pdf.write_bytes(b'fixture'); inv = rhythm.inventory(p, pdf)
    data = {'measures': [{'index': 1, 'source_index': 1, 'q': [0, 1]}], 'events': []}
    for e in inv['rows'][0]['events']:
        data['events'].append(dict(source_id=e['source_id'], measure=1, q=[int(e['q']), 1], duration=[1, 1], kind=e['kind'], voice='1', staff='P1:1'))
    rhythm.validate_projection(inv, data)
    data['events'][0]['q'] = [1, 2]
    with pytest.raises(ValueError, match='differs'): rhythm.validate_projection(inv, data)


def test_entry_detection_first_rest_and_gap():
    events = [dict(id=str(i), staff='P1:1', voice='1', q=[q, 1], duration=[1, 1], kind=k) for i, (q,k) in enumerate([(0,'pitched'),(1,'rest'),(2,'pitched'),(4,'pitched')])]
    assert rhythm.entry_ids({'events': events}) == ['0', '2', '3']
