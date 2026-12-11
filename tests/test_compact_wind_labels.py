import copy
import pytest
from scorehelp.video.engine.labels import chinese_label, translate_staves


@pytest.mark.parametrize('source,wanted', [
    ('Horn 1, 2','圆号 1-2'), ('Horn 3, 4','圆号 3-4'),
    ('Flute 1, 2','长笛 1-2'), ('Oboe 1, 2','双簧管 1-2'),
    ('Clarinet 1, 2','单簧管 1-2'), ('Bassoon 1, 2','大管 1-2'),
    ('Trumpet 1, 2','小号 1-2'), ('Trombone 1, 2','长号 1-2'),
    ('Horn 1','圆号 1'), ('Horn 2','圆号 2'),
    ('Horn 1–4','圆号 1–4'), ('Horn 1-4','圆号 1-4'),
    ('Horn 1, 3','圆号 1、3'), ('Horn I, II','圆号 1-2'),
    ('Clarinet 1, 2 in B♭','降B调单簧管 1-2'),
    ('第一、第二E调圆号','E调圆号 1-2'),
    ('第三、第四C调圆号','C调圆号 3-4'),
    ('第一小提琴','第一小提琴'), ('Violins II','第二小提琴'),
    ('圆号 1–4','圆号 1–4'), ('Solo Cello','独奏大提琴'),
])
def test_compact_staff_identity(source, wanted):
    assert chinese_label(source) == wanted
    assert chinese_label(wanted) == wanted


def test_overrides_are_normalized_without_changing_source_identity():
    staves=[{'id':'P1:1','label':'Horn 1, 2'},{'id':'P2:1','label':'Violins I'}]
    translate_staves(staves, {'P1:1':'第一、第二E调圆号'}, strict=True)
    assert staves == [{'id':'P1:1','label':'E调圆号 1-2'},{'id':'P2:1','label':'第一小提琴'}]


def test_text_revision_rejects_clock_or_order_changes(tmp_path):
    from scorehelp.video.relabel import check_source
    cfg={'labels':{'a':'圆号 1'},'order':['a','b'],'structure':{'end_q':188}}
    source={'config':copy.deepcopy(cfg),'scene_sources':{}}
    cfg['labels']['a']='圆号 1-2'
    check_source(cfg,source)
    cfg['order'].reverse()
    with pytest.raises(ValueError,match='only accepts'):check_source(cfg,source)
