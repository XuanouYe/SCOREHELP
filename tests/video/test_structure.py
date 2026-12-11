"""Musical-role declarations and actual SVG navigation, not musical truth tests."""
import xml.etree.ElementTree as ET

import pytest

from scorehelp.video.engine.structure import validate_structure
from scorehelp.video.engine.navigation import build_navigation, navigation_states, render_navigation
from scorehelp.video.comparison_render import excerpt_structure


def structure():
    return {'reviewed': True, 'basis': 'Constructed theme, phrase and return boundaries', 'sections': [
        {'label': '展开部', 'start_q': 0, 'end_q': '3/2', 'children': [
            {'label': '动机发展与收束', 'start_q': 0, 'end_q': '3/2'}]},
        {'label': '再现部准备', 'start_q': '3/2', 'end_q': 3, 'children': [
            {'label': '木管与圆号的舒缓乐句', 'start_q': '3/2', 'end_q': 3}]},
        {'label': '再现部', 'start_q': 3, 'end_q': 4, 'children': [
            {'label': '主部主题材料回归', 'start_q': 3, 'end_q': 4}]}]}


@pytest.mark.parametrize('level', ['function', 'content'])
@pytest.mark.parametrize('label', ['Poco meno presto', 'Tempo I（199–213）', 'Allegro giocoso', 'ma ben marc.', '稍慢'])
def test_tempo_alone_cannot_name_either_role(level, label):
    data = structure(); row = data['sections'][0]
    if level == 'content': row = row['children'][0]
    row['label'] = label
    with pytest.raises(ValueError, match='tempo-only'): validate_structure(data, 4)


def test_evidence_explicit_content_and_full_coverage_required():
    validate_structure(structure(), 4)
    for change in ['basis', 'content', 'duplicate', 'gap']:
        data = structure()
        if change == 'basis': data.pop('basis')
        if change == 'content': data['sections'][0].pop('children')
        if change == 'duplicate': data['sections'][0]['children'][0]['label'] = '展开部'
        if change == 'gap': data['sections'][1]['start_q'] = 2
        with pytest.raises(ValueError): validate_structure(data, 4)
    with pytest.raises(ValueError, match='musically reviewed'): excerpt_structure({}, {'total_q': 4})


def test_content_is_a_separate_smaller_chinese_line_and_tracks_own_clock():
    data = structure(); validate_structure(data, 4)
    nav = build_navigation(data['sections'], lambda q: float(__import__('fractions').Fraction(str(q))) * 2, 8000, 1000)
    # The form transition follows this recording's clock, not q/total duration.
    svg = ET.fromstring('<svg>' + render_navigation(navigation_states(nav, 4500, window=600)) + '</svg>')
    headers = {n.attrib['data-nav-role']: n for n in svg.iter('text') if 'data-nav-role' in n.attrib}
    assert headers['function'].text == '再现部准备'
    assert headers['content'].text == '木管与圆号的舒缓乐句'
    assert headers['function'].attrib['font-size'] == '42'
    assert headers['content'].attrib['font-size'] == '38'
    assert nav['parents'][1]['range'] == [3000, 6000]
    assert 'Poco meno presto' not in ET.tostring(svg, encoding='unicode')
