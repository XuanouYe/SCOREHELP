import pytest


def sample():
    note = '<note><rest><display-step>B</display-step><display-octave>2</display-octave></rest><duration>24</duration><voice>1</voice><type>quarter</type></note>'
    xml = '<score-partwise><part id="P2">' + ''.join('<measure>' + note.replace('<note>', f'<note id="s-p2-m5-n1-o{i}">') + '</measure>' for i in (5, 11)) + '</part></score-partwise>'
    return xml, {'schema': 1, 'source_score_sha256': 'source', 'operations': [
        {'source_id': 's-p2-m5-n1', 'before_note_xml': note,
         'changes': {'rest/display-step': ['B', 'F'], 'rest/display-octave': ['2', '3']}}]}


def test_rest_display_override_expands_occurrences_without_changing_music():
    from scorehelp.video.engine.engraving_overrides import apply_engraving_overrides
    from xml.etree import ElementTree as ET
    xml, manifest = sample(); actual, report = apply_engraving_overrides(xml, manifest, 'source')
    assert report['applied'] == 2
    root = ET.fromstring(actual)
    for n in root.findall('.//note'):
        assert n.findtext('rest/display-step') == 'F'
        assert n.findtext('rest/display-octave') == '3'
        assert n.findtext('duration') == '24' and n.findtext('voice') == '1'
    assert '<display-step>B</display-step>' in xml


def test_changed_source_note_or_musical_field_cannot_be_overridden():
    from scorehelp.video.engine.engraving_overrides import apply_engraving_overrides
    xml, manifest = sample()
    with pytest.raises(ValueError, match='source'): apply_engraving_overrides(xml, manifest, 'other')
    with pytest.raises(ValueError, match='identity'): apply_engraving_overrides(xml.replace('<duration>24', '<duration>12'), manifest, 'source')
    manifest['operations'][0]['changes']['duration'] = ['24', '12']
    with pytest.raises(ValueError, match='display'): apply_engraving_overrides(xml, manifest, 'source')


def octave_sample():
    note = '<note><pitch><step>C</step><octave>7</octave></pitch><duration>24</duration><voice>1</voice><type>quarter</type></note>'
    xml = '<score-partwise><part id="P9">' + ''.join(
        '<measure>' + note.replace('<note>', f'<note id="s-p9-m404-n1-o{i}">') + '</measure>'
        for i in (404, 450)) + '</part></score-partwise>'
    return xml, {'schema': 1, 'source_score_sha256': 'source', 'operations': [
        {'type': 'octave_display', 'source_id': 's-p9-m404-n1',
         'before_note_xml': note, 'changes': {'pitch/octave': ['7', '6']},
         'reason': 'Native importer retained sounding octave under an 8va line.',
         'evidence': 'PDF page 102, first violin measure 404.'}]}


def test_octave_display_only_changes_engraving_pitch_in_each_occurrence():
    from scorehelp.video.engine.engraving_overrides import apply_engraving_overrides
    from xml.etree import ElementTree as ET
    xml, manifest = octave_sample()
    actual, report = apply_engraving_overrides(xml, manifest, 'source')
    assert report['octave_display_overrides'] == ['s-p9-m404-n1-o404', 's-p9-m404-n1-o450']
    assert report['rest_display_overrides'] == []
    for n in ET.fromstring(actual).findall('.//note'):
        n.find('pitch/octave').text = '7'
        original = next(o for o in ET.fromstring(xml).findall('.//note') if o.get('id') == n.get('id'))
        assert ET.tostring(n) == ET.tostring(original)
    assert all(n.findtext('pitch/octave') == '7' for n in ET.fromstring(xml).findall('.//note'))


@pytest.mark.parametrize('change', ['reason', 'evidence', 'two_octaves', 'other_pitch', 'identity', 'source'])
def test_octave_display_rejects_unsubstantiated_or_changed_notes(change):
    from scorehelp.video.engine.engraving_overrides import apply_engraving_overrides
    xml, manifest = octave_sample(); op = manifest['operations'][0]
    if change in ('reason', 'evidence'): op[change] = ' '
    elif change == 'two_octaves': op['changes']['pitch/octave'][1] = '5'
    elif change == 'other_pitch': op['changes']['pitch/step'] = ['C', 'D']
    elif change == 'identity': xml = xml.replace('<duration>24', '<duration>12')
    elif change == 'source': manifest['source_score_sha256'] = 'other'
    with pytest.raises(ValueError): apply_engraving_overrides(xml, manifest, 'source')
