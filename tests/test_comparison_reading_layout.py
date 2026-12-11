from copy import deepcopy
from xml.etree import ElementTree as ET

import pytest

from scorehelp.video.engine.score import XMLID, parse_musicxml
from scorehelp.video.engine.shared_staves import (
    MEI, combine_staves, phrase_staves, repair_dynamics, repair_hairpins, restore_repeat_barlines,
)


def test_shared_staves_preserve_layers_and_only_omit_redundant_whole_bar_rests():
    mei = '''<mei xmlns="http://www.music-encoding.org/ns/mei">
      <scoreDef><staffGrp><staffDef n="1"/><staffDef n="2"/></staffGrp></scoreDef>
      <measure n="1">
        <staff n="1"><layer n="1"><note xml:id="upper" pname="c" oct="5" dur="4"/></layer></staff>
        <staff n="2"><layer n="1"><note xml:id="lower" pname="e" oct="4" dur="4"/></layer></staff>
        <dynam staff="1" tstamp="1" vgrp="10">p</dynam>
        <dynam staff="2" tstamp="1" vgrp="20">p</dynam>
        <slur staff="2" startid="#lower" endid="#next"/>
      </measure>
      <measure n="2">
        <staff n="1"><layer n="1"><mRest xml:id="idle"/></layer></staff>
        <staff n="2"><layer n="1"><note xml:id="next" pname="f" oct="4" dur="4"/></layer></staff>
      </measure>
    </mei>'''
    score = {'staves': [{'id': 'P1:1'}, {'id': 'P2:1'}], 'events': [
        {'id': 'upper', 'staff': 'P1:1', 'kind': 'pitched', 'q': [0, 1], 'duration': [1, 1], 'visible': True},
        {'id': 'lower', 'staff': 'P2:1', 'kind': 'pitched', 'q': [0, 1], 'duration': [1, 1], 'visible': True},
        {'id': 'idle', 'staff': 'P1:1', 'kind': 'rest', 'q': [1, 1], 'duration': [1, 1], 'visible': True},
        {'id': 'next', 'staff': 'P2:1', 'kind': 'pitched', 'q': [1, 1], 'duration': [1, 1], 'visible': True},
    ]}
    before = deepcopy(score)
    root = ET.fromstring(combine_staves(mei, score, [['P1:1', 'P2:1']]))
    assert len(list(root.iter(MEI + 'staffDef'))) == 1
    assert [el.get(XMLID) for el in root.iter(MEI + 'note')] == ['upper', 'lower', 'next']
    assert len(list(root.iter(MEI + 'dynam'))) == 1
    assert next(root.iter(MEI + 'slur')).get('staff') == '1'
    assert [e['visible'] for e in score['events']] == [True, True, False, True]
    for old, new in zip(before['events'], score['events'], strict=True):
        assert {**old, 'staff': 'P1:1', 'visible': new['visible']} == new


def test_shared_octave_doubling_preserves_sound_and_prints_one_slur():
    mei = '''<mei xmlns="http://www.music-encoding.org/ns/mei">
      <scoreDef><staffGrp>
        <staffDef n="1"><clef shape="F" line="4"/></staffDef>
        <staffDef n="2"><clef shape="F" line="4" dis="8" dis.place="below"/></staffDef>
      </staffGrp></scoreDef>
      <measure n="1">
        <staff n="1"><layer n="1"><note xml:id="low" pname="e" oct="3" dur="4"/>
          <note xml:id="next" pname="f" oct="3" dur="4"/></layer></staff>
        <staff n="2"><layer n="1"><note xml:id="octave" pname="e" oct="2" dur="4"/>
          <note xml:id="oct-next" pname="f" oct="2" dur="4"/></layer></staff>
        <slur startid="#low" endid="#next"/>
        <slur startid="#octave" endid="#oct-next"/>
      </measure>
    </mei>'''
    score = {'staves': [{'id': 'cello'}, {'id': 'bass'}], 'events': [
        {'id': identity, 'staff': staff, 'kind': 'pitched', 'pitch': pitch, 'visible': True}
        for identity, staff, pitch in [('low', 'cello', 52), ('next', 'cello', 53),
                                       ('octave', 'bass', 40), ('oct-next', 'bass', 41)]
    ]}
    root = ET.fromstring(combine_staves(mei, score, [['cello', 'bass']]))
    assert [n.get(XMLID) for n in root.iter(MEI + 'note')] == ['low', 'next']
    assert len(list(root.iter(MEI + 'slur'))) == 1
    assert [e['pitch'] for e in score['events']] == [52, 53, 40, 41]
    assert [e['visible'] for e in score['events']] == [True, True, False, False]


def test_phrase_staves_keep_late_entrances_held_notes_and_cross_staff_dependencies():
    def event(staff, start, duration, kind='pitched'):
        return {'staff': staff, 'q': start, 'duration': duration, 'kind': kind, 'grace': False}

    score = {'total_q': [8, 1], 'events': [
        event('lead', 0, 3), event('held', 3, 2), event('late', 7, 1), event('rest', 0, 8, 'rest'),
    ]}
    geometry = {'staff_dependencies': [{'staves': ['late', 'storage']}]}
    assert phrase_staves(score, geometry, [0, 4, 8]) == [
        {'start': 0, 'staves': ['held', 'lead']},
        {'start': 4, 'staves': ['held', 'late', 'storage']},
    ]
    with pytest.raises(ValueError, match='complete excerpt'):
        phrase_staves(score, geometry, [0, 4, 7])


def test_hairpin_repair_requires_exact_native_match_and_preserves_end():
    mei = '''<mei xmlns="http://www.music-encoding.org/ns/mei">
      <scoreDef><staffDef n="1"/></scoreDef>
      <measure n="2"><hairpin staff="1" form="dim" tstamp="5.3642" tstamp2="0m+4"/></measure>
    </mei>'''
    score = {'staves': [{'id': 'horn:1'}]}
    repair = {'measure': 2, 'staff': 'horn:1', 'form': 'dim', 'before': '5.3642', 'start': '3', 'end': '4'}
    fixed = ET.fromstring(repair_hairpins(mei, score, [repair]))
    mark = next(fixed.iter(MEI + 'hairpin'))
    assert (mark.get('tstamp'), mark.get('tstamp2')) == ('3', '0m+4')
    with pytest.raises(ValueError, match='no longer matches'):
        repair_hairpins(mei, score, [{**repair, 'before': '5'}])


def test_dynamic_repair_only_replaces_the_matching_placeholder():
    mei = '''<mei xmlns="http://www.music-encoding.org/ns/mei">
      <scoreDef><staffDef n="1"/></scoreDef>
      <measure n="2">
        <dynam staff="1" tstamp="1" val="33"><rend>other-dynamics</rend></dynam>
        <dynam staff="1" tstamp="2">f</dynam>
      </measure>
    </mei>'''
    score = {'staves': [{'id': 'timpani:1'}]}
    repair = {'measure': 2, 'staff': 'timpani:1', 'beat': '1', 'symbol': 'p'}
    fixed = ET.fromstring(repair_dynamics(mei, score, [repair]))
    mark, following = list(fixed.iter(MEI + 'dynam'))
    assert (mark.text, list(mark), mark.get('val')) == ('p', [], '33')
    assert following.text == 'f'
    with pytest.raises(ValueError, match='no longer matches'):
        repair_dynamics(mei, score, [{**repair, 'beat': '2'}])


def test_dynamic_repair_restores_sfp_and_removes_only_the_reviewed_duplicate():
    mei = '''<mei xmlns="http://www.music-encoding.org/ns/mei">
      <scoreDef><staffDef n="1"/></scoreDef>
      <measure n="2">
        <dynam staff="1" tstamp="1">other-dynamics</dynam>
        <dynam staff="1" tstamp="1">p</dynam>
        <dynam staff="1" tstamp="2">p</dynam>
      </measure>
    </mei>'''
    score = {'staves': [{'id': 'bass:1'}]}
    location = {'measure': 2, 'staff': 'bass:1', 'beat': '1'}
    repairs = [{**location, 'symbol': 'sfp'}, {**location, 'before': 'p', 'symbol': None}]
    root = ET.fromstring(repair_dynamics(mei, score, repairs))
    assert [(mark.get('tstamp'), mark.text) for mark in root.iter(MEI + 'dynam')] == [
        ('1', 'sfp'), ('2', 'p')
    ]


def test_dynamic_repair_projects_one_placeholder_to_two_reviewed_staff_positions():
    mei = '''<mei xmlns="http://www.music-encoding.org/ns/mei">
      <scoreDef><staffDef n="1"/><staffDef n="2"/></scoreDef>
      <measure n="2"><dynam xml:id="dynamic" staff="1" tstamp="2.875">other-dynamics</dynam></measure>
      <measure n="3"/>
    </mei>'''
    score = {'staves': [{'id': 'upper'}, {'id': 'lower'}]}
    repair = {'measure': 2, 'staff': 'upper', 'beat': '2.875', 'symbol': 'f', 'positions': [
        {'measure': 2, 'staff': 'lower', 'beat': '2.875'},
        {'measure': 3, 'staff': 'upper', 'beat': '1'},
    ]}
    root = ET.fromstring(repair_dynamics(mei, score, [repair]))
    first, second = [m.find(MEI + 'dynam') for m in root.iter(MEI + 'measure')]
    assert (first.get('staff'), first.get('tstamp'), first.text) == ('2', '2.875', 'f')
    assert (second.get('staff'), second.get('tstamp'), second.text) == ('1', '1', 'f')
    assert first.get(XMLID) != second.get(XMLID)


def test_repeat_signs_restore_barlines_without_unfolding_display_score():
    mei = '''<mei xmlns="http://www.music-encoding.org/ns/mei"><section>
      <measure n="1"><staff n="1"/></measure><measure n="2"/>
      <measure n="3" right="end"/>
    </section></mei>'''
    score = ET.fromstring(restore_repeat_barlines(mei, [[1, 2]]))
    bars = list(score.iter(MEI + 'measure'))
    assert [bar.attrib for bar in bars] == [
        {'n': '1', 'left': 'rptstart'}, {'n': '2', 'right': 'rptend'}, {'n': '3', 'right': 'end'},
    ]
    assert bars[0].find(MEI + 'staff').get('n') == '1'
    with pytest.raises(ValueError, match='conflicts'):
        restore_repeat_barlines(mei, [[1, 3]])


def test_expanded_repeat_style_cannot_masquerade_as_a_final_barline(tmp_path):
    score = tmp_path / 'repeats.musicxml'
    score.write_text('''<score-partwise>
      <part-list><score-part id="P1"><part-name>Flute</part-name></score-part></part-list>
      <part id="P1">
        <measure number="1"><barline location="left"><bar-style>heavy-light</bar-style><repeat direction="forward"/></barline></measure>
        <measure number="2"><barline location="right"><bar-style>light-heavy</bar-style><repeat direction="backward"/></barline></measure>
        <measure number="3"><barline location="right"><bar-style>light-heavy</bar-style></barline></measure>
      </part>
    </score-partwise>''')
    _, xml = parse_musicxml(score, [1, 2, 1, 2, 3])
    assert [style.text for style in ET.fromstring(xml).iter('bar-style')] == ['light-heavy']
