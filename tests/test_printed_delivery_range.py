import pytest
from scorehelp.video.output import printed_measure_range, has_initial_pickup, delivery_title


def test_excerpt_only_xml_uses_printed_bars():
    measures = [{'label':str(n)} for n in range(54,93)]
    assert printed_measure_range(measures,1,39) == (54,92)
    assert printed_measure_range(measures,2,5) == (55,58)


@pytest.mark.parametrize('labels', [['54','56'], ['54','54'], ['54a','55'], ['0','1']])
def test_ambiguous_printed_bars_are_not_misnamed(labels):
    with pytest.raises(ValueError):
        printed_measure_range([{'label':n} for n in labels],1,2)


def test_explicit_pickup_kept_in_media_but_not_numbered_in_filename(tmp_path):
    score=tmp_path/'score.musicxml'
    score.write_text('<score-partwise><part id="P1"><measure number="0" implicit="yes"/><measure number="1"/></part></score-partwise>')
    measures=[{'label':str(n)} for n in range(43)]
    assert has_initial_pickup(score)
    assert printed_measure_range(measures,1,43,initial_pickup=has_initial_pickup(score))==(1,42)
    assert printed_measure_range(measures,2,43,initial_pickup=True)==(1,42)
    with pytest.raises(ValueError):printed_measure_range(measures,1,1,initial_pickup=True)
    score.write_text('<score-partwise><part id="P1"><measure number="0"/></part></score-partwise>')
    assert not has_initial_pickup(score)


def test_existing_chinese_fields_and_roman_movement_are_reused():
    assert delivery_title({'composer':'德沃夏克','title':'第七交响曲','movement':'III'},
                          {'title':'III'},1,42)=='德沃夏克《第七交响曲》III, mm.1-42'
