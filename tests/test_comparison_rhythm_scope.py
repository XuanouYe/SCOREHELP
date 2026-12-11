"""Constructed partial-measure evidence tests; no real listening approval."""
import copy
import pytest

from scorehelp.core.lifecycle import digest, read, write
from scorehelp.score import rhythm
from scorehelp.video.engine.score import parse_musicxml
from rhythm_fixtures import approve_source


@pytest.fixture
def scoped(tmp_path):
    score = tmp_path / 'source.musicxml'
    score.write_text('''<score-partwise><part-list><score-part id="P1"><part-name>Test</part-name></score-part></part-list><part id="P1">
    <measure number="1"><attributes><divisions>1</divisions></attributes>
    <note><pitch><step>C</step><octave>4</octave></pitch><duration>4</duration><voice>1</voice></note>
    <backup><duration>4</duration></backup>
    <note><rest/><duration>2</duration><voice>2</voice></note>
    <note><pitch><step>E</step><octave>4</octave></pitch><duration>1</duration><voice>2</voice></note>
    <note><rest/><duration>1</duration><voice>2</voice></note></measure>
    <measure number="2"><note><rest/><duration>1</duration><voice>1</voice></note><note><pitch><step>D</step><octave>4</octave></pitch><duration>3</duration><voice>1</voice></note></measure>
    </part></score-partwise>''')
    pdf = tmp_path / 'source.pdf'; pdf.write_bytes(b'SYNTHETIC')
    d = tmp_path / 'prepared'; d.mkdir()
    data, xml = parse_musicxml(score)
    write(d / 'score.json', dict(data, source_sha256=digest(score)))
    write(d / 'geometry.json', {'notes': [dict(id=e['id'], svg_id=e['id'], staff=e['staff']) for e in data['events']]})
    (d / 'score.svg').write_text('<svg>' + ''.join(f'<g id="{e["id"]}"/>' for e in data['events']) + '</svg>')
    (d / 'score.mei').write_text('<mei/>')
    write(d / 'alignment.json', {}); write(d / 'alignment-inputs.json', {})
    m = {'score': str(score), 'pdf': str(pdf)}
    approve_source(rhythm.movement_audit(m, d, check=False), d / 'rhythm-review.json')
    segment = tmp_path / 'segment.json'
    write(segment, {'candidate': {'start': {'measure': 1, 'offset_q': 1}, 'end': {'measure': 1, 'offset_q': 3}}})
    proposal = dict(id='test', segment_sha256=digest(segment), route_start=0, route_end=1,
                    performed_route=[1], start_q=1.0, end_q=3.0, occurrence=1, proposal_key='fixture-only')
    scope = rhythm.comparison_review_scope(m, d, segment, proposal)
    ev = lambda i: dict(id=i, checked=True, pdf_page=1, evidence='Synthetic PDF schedule',
                        audio_evidence='Constructed signal only', visual_evidence='Generated geometry')
    names = ('score.json', 'geometry.json', 'score.svg', 'score.mei', 'alignment.json', 'alignment-inputs.json')
    review = dict(bindings={n: digest(d / n) for n in names}, unresolved=[], scope=scope,
                  engraving_rows=scope['engraving_rows'], engraving_evidence='Constructed native event schedule',
                  entries=[ev(i) for i in scope['entry_ids']],
                  boundary_notes=[ev(i) for i in sorted(set(scope['entering_held_note_ids'] + scope['leaving_held_note_ids']))])
    write(d / 'rhythm-video-review.json', review)
    return m, d, segment, proposal, review


def test_partial_measure_includes_crossing_sustain_rest_and_after_rest_entry(scoped):
    m, d, segment, proposal, review = scoped
    scope = review['scope']
    assert scope['event_ids'] == ['s-p1-m1-n1-o1', 's-p1-m1-n2-o1', 's-p1-m1-n3-o1']
    assert scope['entering_held_note_ids'] == scope['leaving_held_note_ids'] == ['s-p1-m1-n1-o1']
    assert scope['entry_ids'] == ['s-p1-m1-n1-o1', 's-p1-m1-n3-o1']
    assert scope['excluded_event_ids'] == ['s-p1-m1-n4-o1', 's-p1-m2-n1-o2', 's-p1-m2-n2-o2']
    assert scope['excluded_entry_ids'] == ['s-p1-m2-n2-o2']
    assert len(scope['engraving_rows']) == 2
    rhythm.comparison_video_check(m, d, segment, proposal)
    # The same partial review must never satisfy ordinary full-movement video.
    with pytest.raises(ValueError, match='every voice entry'):
        rhythm.video_check(m, d)


@pytest.mark.parametrize('field', ['scope', 'entries', 'boundary_notes', 'engraving_rows'])
def test_omitted_or_forged_selected_coverage_rejected(scoped, field):
    m, d, segment, proposal, review = scoped
    if field == 'scope': review['scope']['event_ids'].pop()
    else: review[field].pop()
    write(d / 'rhythm-video-review.json', review)
    with pytest.raises(ValueError): rhythm.comparison_video_check(m, d, segment, proposal)


def test_old_segment_or_different_occurrence_cannot_reuse_review(scoped):
    m, d, segment, proposal, review = scoped
    other = copy.deepcopy(proposal); other['proposal_key'] = 'new-clock-or-occurrence'
    with pytest.raises(ValueError, match='scope differs'):
        rhythm.comparison_video_check(m, d, segment, other)
    write(segment, {'candidate': {'start': {'measure': 1}, 'end': {'measure': 1}}})
    with pytest.raises(ValueError, match='segment changed'):
        rhythm.comparison_video_check(m, d, segment, proposal)


def test_supplied_performed_range_cannot_shrink_selected_segment(scoped):
    m, d, segment, proposal, review = scoped
    proposal['end_q'] = 2.0
    with pytest.raises(ValueError, match='q bounds'):
        rhythm.comparison_video_check(m, d, segment, proposal)


def test_updated_hash_does_not_hide_missing_crossing_note_geometry(scoped):
    m, d, segment, proposal, review = scoped
    geometry = read(d / 'geometry.json'); geometry['notes'].pop(0)
    write(d / 'geometry.json', geometry)
    review['bindings']['geometry.json'] = digest(d / 'geometry.json')
    write(d / 'rhythm-video-review.json', review)
    with pytest.raises(ValueError, match='geometry'):
        rhythm.comparison_video_check(m, d, segment, proposal)


def test_exact_boundary_tie_continuations_still_require_sustain_evidence(scoped):
    m, d, segment, proposal, review = scoped
    data = read(d / 'score.json')
    data['events'][0].update(tie_stop=True, tie_start=True)
    write(d / 'score.json', data)
    write(segment, {'candidate': {'start': {'measure': 1}, 'end': {'measure': 1}}})
    proposal.update(segment_sha256=digest(segment), start_q=0.0, end_q=4.0)
    scope = rhythm.comparison_review_scope(m, d, segment, proposal)
    assert scope['entering_held_note_ids'] == ['s-p1-m1-n1-o1']
    assert scope['leaving_held_note_ids'] == ['s-p1-m1-n1-o1']


def test_scoped_audio_does_not_bypass_full_source_rhythm_evidence(scoped):
    m, d, segment, proposal, review = scoped
    source_review = read(d / 'rhythm-review.json'); source_review['rows'].pop()
    write(d / 'rhythm-review.json', source_review)
    with pytest.raises(ValueError, match='Incomplete rhythm review'):
        rhythm.comparison_video_check(m, d, segment, proposal)
