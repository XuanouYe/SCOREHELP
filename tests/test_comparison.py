"""Constructed fixtures test mechanics only; never a human performance acceptance."""
import copy
import json
from pathlib import Path
import sys
import subprocess
from fractions import Fraction

import pytest

import scorehelp.video.comparison as c
from scorehelp.video.engine.score import parse_musicxml
import scorehelp.video.comparison_render as r
from rhythm_fixtures import approve_movement, approve_comparison


def test_native_version_credit_outlines_accented_letters():
    from scorehelp.video.engine.visual import static_text_path
    from scorehelp.video.engine.version_labels import FALLBACK, font_runs

    text = '2005｜Libor Pešek - Czech National Symphony Orchestra'
    assert (FALLBACK, 'š') in font_runs(text)
    accented = static_text_path(text)
    assert accented['advance'] > 0
    assert accented['path'] != static_text_path(text.replace('š', 's'))['path']


@pytest.fixture(autouse=True)
def configured_environment(monkeypatch):
    # These existing tests isolate encoding/alignment mechanics; gate behavior
    # and real confirmation bindings are exercised in test_video_review_gates.
    import scorehelp.video.review_gates as gates
    monkeypatch.setattr(gates,'require_confirmations',lambda *args:[])
    monkeypatch.setattr(gates,'evidence_refs',lambda *args:[])
    from scorehelp.video.bridge import environment
    env = environment()
    for name in ('PATH', 'SCORE_SYNC_CHROME'):
        monkeypatch.setenv(name, env[name])

XML = '''<score-partwise version="3.1"><part-list><score-part id="P1"><part-name>Piano</part-name><score-instrument id="I1"><instrument-name>Piano</instrument-name></score-instrument><midi-instrument id="I1"><midi-channel>1</midi-channel><midi-program>1</midi-program></midi-instrument></score-part></part-list><part id="P1">%s</part></score-partwise>'''

def xml_text():
    measures = []
    for i, pitch in enumerate(['C', 'E', 'G', 'D']):
        attrs = '<attributes><divisions>1</divisions><key><fifths>0</fifths></key><time><beats>1</beats><beat-type>4</beat-type></time><clef><sign>G</sign><line>2</line></clef></attributes>' if i == 0 else ''
        measures.append(f'<measure number="{i+1}">{attrs}<note><pitch><step>{pitch}</step><octave>4</octave></pitch><duration>1</duration><type>quarter</type></note></measure>')
    return XML % ''.join(measures)

@pytest.fixture
def task(tmp_path):
    import numpy as np
    import soundfile as sf
    from pypdf import PdfWriter
    root = tmp_path / 'task'; (root / 'inputs').mkdir(parents=True)
    (root / 'inputs/score.musicxml').write_text(xml_text())
    pdf = PdfWriter()
    for _ in range(3): pdf.add_blank_page(width=400, height=600)
    pdf.write(root / 'inputs/score.pdf')
    versions = []
    for name, step in [('fast', .24), ('slow', .47)]:
        rate=24000; samples=round((step*4+.1)*rate); t=np.arange(samples)/rate; y=np.zeros(samples)
        for i,pitch in enumerate([60,64,67,62]):
            mask=(t>=.03+i*step)&(t<.03+(i+1)*step-.01)
            y[mask]=.1*np.sin(2*np.pi*440*2**((pitch-69)/12)*t[mask])
        sf.write(root / f'inputs/{name}.wav', y, rate, subtype='PCM_24')
        versions.append({'id': name, 'name': name, 'audio': f'inputs/{name}.wav', 'source_route': [1,2,3,4], 'route_evidence': 'Constructed fixture known note schedule'})
    cfg={'schema':'scorehelp-comparison-1','sync_mode':'note-precise','id':'12345','work':{'title':'Synthetic verification','movement':'Test passage','composer_zh':'构造作曲家','title_zh':'构造曲目','movement_number':1},'selection':{'kind':'pages','pages':[2,2]},'versions':versions,'order':['slow','fast'],'score':'inputs/score.musicxml','pdf':'inputs/score.pdf','settings':{'chunk_seconds':.5,'min_free_gib':.001}}
    cfg['structure']={'reviewed':True,'basis':'Constructed fixture: two selected measures of generated material','sections':[{'label':'Test phrase','start_q':0,'end_q':2,'children':[{'label':'Generated pitch sequence','start_q':0,'end_q':2}]}]}
    c.write(root/'comparison.json',cfg)
    c.write(root/'inputs.json',[{'source':str(p),'copy':str(p.relative_to(root)),'sha256':c.digest(p)} for p in (root/'inputs').iterdir()])
    c.write(root/'task.json',{'status':'working','workspace':str(root)})
    return cfg,root


def evidence(cfg,root,**extra):
    value={'pdf_sha256':c.digest(root/cfg['pdf']),'score_sha256':c.digest(root/cfg['score']),'reviewed':True,'basis':'CONSTRUCTED TEST ONLY: page map supplied by fixture, no actual PDF musical review',
           'measure_pages':[{'measure':1,'first_page':1,'last_page':1},{'measure':2,'first_page':1,'last_page':2},{'measure':3,'first_page':2,'last_page':2},{'measure':4,'first_page':3,'last_page':3}],**extra}
    path=root/'evidence.json'; c.write(path,value); return path


def clocks(cfg,root):
    """Exact generated schedule, not a claimed automatic real-recording alignment."""
    from scorehelp.video.engine.bindings import write_alignment_binding
    from scorehelp.video.engine.alignment import project_notes
    c.run_versions(cfg,root,'prepare')
    for v,step in zip(cfg['versions'],[.24,.47]):
        adapter,d=c.version_cfg(cfg,root,v); score=c.read(d/'score.json'); a=c.read(d/'audio.json')
        points=[[0,0]]+[[round((.03+i*step)*24000),i] for i in range(5)]+[[a['samples'],4]]
        aligned={'sample_rate':24000,'samples':a['samples'],'points':points,'notes':project_notes(score['events'],points,24000,a['samples'])}
        c.write(d/'alignment.json',aligned);write_alignment_binding(adapter,adapter['movements'][0])
        approve_movement(adapter['movements'][0], d)


def reviewed_fixture(cfg,root):
    c.locate(cfg,root,evidence(cfg,root)); clocks(cfg,root)
    rows=c.plan(cfg,root); reviews={}
    note=root/'synthetic-schedule.txt';note.write_text('CONSTRUCTED SCHEDULE. Not a human/acoustic review.')
    for row in rows:
        assert row['status']=='candidate'
        version = next(v for v in cfg['versions'] if v['id'] == row['id'])
        adapter, d = c.version_cfg(cfg, root, version)
        approve_comparison(adapter['movements'][0], d, root / 'segment.json', row)
        reviews[row['id']]={'proposal_key':row['proposal_key'],'status':'accepted','findings':'Generated fixture schedule only','evidence':['synthetic-schedule.txt'],'sync_checked':True,'natural_boundaries_checked':True,'unresolved':[], 'crop_samples':row['music_samples'],'next_music_sample':row['music_samples'][1],'checked_ranges_samples':[row['music_samples']]}
    c.write(root/'reviews-fixture.json',reviews);c.review_versions(cfg,root,root/'reviews-fixture.json')
    return reviews


def test_pages_cross_page_and_different_clocks(task):
    cfg,root=task; reviewed_fixture(cfg,root)
    s=c.segment(cfg,root)
    assert s['start']['measure']==2 and s['end']['measure']==3
    rows=c.plan(cfg,root); assert rows[1]['music_samples'][1]-rows[1]['music_samples'][0] > 1.9*(rows[0]['music_samples'][1]-rows[0]['music_samples'][0])
    assert (root/c.read(root/'localization.json')['report']).exists()
    # Exact q positions match across versions despite very different times.
    excerpts=r.make_excerpts(cfg,root)
    assert [x['id'] for x in excerpts]==['slow','fast']
    assert len({c.digest(Path(x['dir'])/'geometry.json') for x in excerpts})==1
    assert len({c.digest(Path(x['dir'])/'score.svg') for x in excerpts})==1
    for x in excerpts:
        b=r.comparison_bundle(cfg,x); assert b['movement_label']==x['name']
        assert r.frame_state(b,b['duration']/2)['q']==pytest.approx(1,abs=.001)


def test_recording_range_is_sample_trimmed_and_invalidates_run(task):
    cfg, root = task
    version = cfg['versions'][0]
    _, original_run = c.version_cfg(cfg, root, version)
    version['audio_range'] = [.1, .6]
    c.write(root / 'comparison.json', cfg)
    c.load(root / 'comparison.json')
    adapter, run = c.version_cfg(cfg, root, version)
    assert run != original_run
    assert adapter['movements'][0]['audio_range'] == [.1, .6]
    c.run_versions(cfg, root, 'prepare', version['id'])
    audio = c.read(run / 'audio.json')
    assert audio['samples'] == 12000
    assert audio['audio_range'] == [.1, .6]
    version['audio_range'] = [.1, .7]
    assert c.version_cfg(cfg, root, version)[1] != run
    version['audio_range'] = [.7, .1]
    c.write(root / 'comparison.json', cfg)
    with pytest.raises(ValueError, match='audio_range'):
        c.load(root / 'comparison.json')


def test_text_evidence_ambiguity_confirmation_and_staleness(task):
    cfg,root=task;cfg['selection']={'kind':'text','description':'development chords'}
    candidates=[{'id':'a','start':{'measure':2},'end':{'measure':2},'pages':[1,2],'explanation':'Candidate A: specified source measures'}, {'id':'b','start':{'measure':3},'end':{'measure':3},'pages':[2],'explanation':'Candidate B: second matching chord passage'}]
    result=c.locate(cfg,root,evidence(cfg,root,candidates=candidates,ambiguous=True))
    assert result['requires_confirmation'] and not (root/'segment.json').exists()
    with pytest.raises(ValueError,match='user confirmation'): c.select_segment(cfg,root,'a','fake automatic',True)
    c.select_segment(cfg,root,'b','Fixture user selects candidate b')
    assert c.segment(cfg,root)['start']['measure']==3
    cfg['selection']['description']='other phrase'
    with pytest.raises(ValueError,match='Stale'): c.segment(cfg,root)


def test_repeats_missing_and_internally_cut_routes(task):
    cfg,root=task;c.locate(cfg,root,evidence(cfg,root));s=c.segment(cfg,root)
    score=parse_musicxml(root/cfg['score'],[1,2,3,2,3,4])[0]
    assert len(c.occurrences(score,s))==2
    assert [r['route_start'] for r in c.occurrences(score,s)]==[1,3]
    for route in [[1,4],[1,2,4],[1,3,2,4]]:
        assert c.occurrences(parse_musicxml(root/cfg['score'],route)[0],s)==[]


def test_repeated_occurrence_requires_selection(task):
    cfg,root=task;c.locate(cfg,root,evidence(cfg,root));clocks(cfg,root)
    v=cfg['versions'][0];v['source_route']=[1,2,3,2,3,4]
    adapter,d=c.version_cfg(cfg,root,v);d.mkdir(parents=True)
    score=parse_musicxml(root/cfg['score'],v['source_route'])[0];c.write(d/'score.json',score)
    c.write(d/'alignment.json',{'points':[[i*100,i] for i in range(7)],'sample_rate':100})
    c.write(d/'alignment-inputs.json',{})
    from unittest.mock import patch
    with patch('scorehelp.video.engine.bindings.validate_alignment_binding'), patch.object(c,'validate_prepared'):
        assert c.plan(cfg,root)[0]['status']=='needs-occurrence'
        v['occurrence']=2;c.write(d/'audio.json',{'samples':700})
        assert c.plan(cfg,root)[0]['music_samples']==[300,500]


def test_failed_version_is_visible_and_never_dropped(task):
    cfg,root=task;c.locate(cfg,root,evidence(cfg,root));clocks(cfg,root)
    _,d=c.version_cfg(cfg,root,cfg['versions'][0]);(d/'alignment.json').write_text('{}')
    rows=c.plan(cfg,root);assert rows[0]['status']=='failed' and len(rows)==2
    with pytest.raises(ValueError,match='silently omitted'):c.ready(cfg,root)


def test_review_blocks_low_confidence_bad_tail_and_stale_clock(task):
    cfg,root=task;reviews=reviewed_fixture(cfg,root)
    rows=c.plan(cfg,root);reviews['fast']['status']='low-confidence';c.write(root/'review2.json',reviews);c.review_versions(cfg,root,root/'review2.json')
    with pytest.raises(ValueError,match='rejected'):c.ready(cfg,root)
    reviews['fast']['status']='accepted';reviews['fast']['crop_samples'][1]+=5
    c.write(root/'review2.json',reviews)
    with pytest.raises(ValueError,match='Tail'):c.review_versions(cfg,root,root/'review2.json')
    reviews['fast']['proposal_key']='foreign-recording';c.write(root/'review2.json',reviews)
    with pytest.raises(ValueError,match='current per-version'):c.review_versions(cfg,root,root/'review2.json')


def test_cache_invalidation_order_name_route_boundary(task):
    cfg,root=task;reviewed_fixture(cfg,root)
    v=cfg['versions'][0];_,before=c.version_cfg(cfg,root,v);excerpt=r.make_excerpts(cfg,root)
    cfg['order'].reverse();v['name']='Verified new label'
    assert c.version_cfg(cfg,root,v)[1]==before
    after=r.make_excerpts(cfg,root);assert {x['key'] for x in after}=={x['key'] for x in excerpt}
    v['revision']='rerun-1';assert c.version_cfg(cfg,root,v)[1]!=before
    assert c.plan(cfg,root)[0]['status']=='failed'
    assert c.version_cfg(cfg,root,cfg['versions'][1])[1].is_dir()


def test_sample_global_grid_has_no_accumulated_padding():
    count=0;chapters=[]
    for i in range(50):
        start=count;count+=1009+i;chapters.append({'start_sample':start,'end_sample':count})
    ranges=r.frame_ranges({'sample_rate':44100,'chapters':chapters})
    assert all(a[1]==b[0] for a,b in zip(ranges,ranges[1:]))
    assert sum(b-a for a,b in ranges)==ranges[-1][1]
    assert 0<=Fraction(ranges[-1][1],60)-Fraction(count,44100)<Fraction(1,60)


def test_source_change_and_unsupported_options_blocked(task):
    cfg,root=task;cfg['settings']['transition']='fade';c.write(root/'comparison.json',cfg)
    with pytest.raises(ValueError,match='Unsupported'):c.load(root/'comparison.json')
    del cfg['settings']['transition'];c.write(root/'comparison.json',cfg)
    (root/cfg['versions'][0]['audio']).write_bytes(b'changed')
    with pytest.raises(ValueError,match='Input copy changed'):c.load(root/'comparison.json')


def test_dwell_and_pause_boundary_semantics():
    a={'points':[[0,0],[100,0],[200,1],[300,1],[400,2]]}
    assert c.at_sample(a,0)==100
    assert c.at_sample(a,1)==300
    assert c.at_sample(a,1,end=True)==200


def test_internal_repeats_and_reordered_measures_share_source_geometry(task):
    cfg,root=task
    s={'start':{'measure':1},'end':{'measure':4}}
    for route in [[1,2,3,2,3,4],[1,3,2,4],[1,2,1,2,3,4]]:
        score=parse_musicxml(root/cfg['score'],route)[0]
        choices=c.occurrences(score,s)
        assert choices[0]['performed_route']==route
    assert c.occurrences(parse_musicxml(root/cfg['score'],[1,2,4])[0],s)==[]


def test_real_refined_aligner_is_run_independently_for_both_speeds(task):
    cfg,root=task
    score=c.source_score(cfg,root)
    for v,step in zip(cfg['versions'],[.24,.47]):
        rows=[]
        for e in score['events']:
            q=c.number(e['q'])
            rows.append({'q':q,'seconds':.03+q*step,'events':[{'source_id':e['source_id'],'source_measure':e['source_measure'],'pitch':e['pitch']}], 'evidence':'known generated tone schedule, no real-recording accuracy claim'})
        v['alignment']={'constraints':{'source_sha256':c.digest(root/cfg['score']),'rows':rows},
                        'config':{'step_q':1,'audio_step_seconds':.1}}
    c.run_versions(cfg,root,'prepare')
    for v in cfg['versions']:
        adapter, d = c.version_cfg(cfg,root,v)
        approve_movement(adapter['movements'][0], d, video=False)
    c.run_versions(cfg,root,'align')
    times=[]
    for v in cfg['versions']:
        _,d=c.version_cfg(cfg,root,v);a=c.read(d/'alignment.json')
        times.append(c.at_sample(a,2)/24000)
        assert a['review_required'] is True
    assert times==pytest.approx([.51,.97],abs=.016)


def test_actual_pcm_order_cuts_and_loudness(task):
    import numpy as np
    cfg,root=task;reviewed_fixture(cfg,root);rows=r.make_excerpts(cfg,root)
    audio,manifest=r.build_master(rows,root)
    assert [x['id'] for x in manifest['chapters']]==cfg['order']
    expected=b''
    for row in rows:
        expected+=subprocess.check_output(['ffmpeg','-v','error','-i',str(Path(row['dir'])/'audio.wav'),'-f','s32le','-c:a','pcm_s32le','pipe:1'])
    actual=subprocess.check_output(['ffmpeg','-v','error','-i',str(audio),'-f','s32le','-c:a','pcm_s32le','pipe:1'])
    assert actual==expected
    assert r.check_pcm(audio,manifest)['no_added_gap']


def test_resume_completed_chunks_and_final_video(tmp_path,task,monkeypatch):
    """Actual ffmpeg assembly of stub raster frames: no claim of score visual review."""
    cfg,root=task;reviewed_fixture(cfg,root)
    calls=[]
    def render_fixture(spec,path):
        calls.append(path)
        # Failure after first completed block simulates interruption.
        if len(calls)==2:raise KeyboardInterrupt()
        subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i',f'color=c=white:s={spec["width"]}x{spec["height"]}:r=60','-frames:v',str(len(spec['frames'])),'-c:v','libx264','-pix_fmt','yuv420p',str(path)],check=True)
    monkeypatch.setattr(r,'run_browser',render_fixture)
    with pytest.raises(KeyboardInterrupt):r.render(cfg,root,preview=True)
    completed=list((root/'chunks').rglob('*.json'));assert len(completed)==1
    first=completed[0];mtime=first.stat().st_mtime_ns
    result=r.render(cfg,root,preview=True)
    assert first.stat().st_mtime_ns==mtime
    assert Path(result['video']).exists()
    assert c.read(root/'preview.json')['artifacts']
    rendered = len(calls)
    cfg['order'].reverse()
    reordered = r.render(cfg,root,preview=True)
    assert len(calls) == rendered  # reorder only assembles/trims cached video
    assert Path(reordered['video']).exists()
    with pytest.raises(FileNotFoundError):c.approval(cfg,root)


def test_init_copies_inputs_and_never_overwrites(task,tmp_path,monkeypatch):
    cfg,source=task
    monkeypatch.setattr(c,'accepted_inputs',lambda song:(source,{'id':'1'},source/cfg['score'],source/cfg['pdf']))
    manifest=tmp_path/'manifest.json'
    c.write(manifest,{'work':cfg['work'],'selection':cfg['selection'],'versions':[{'id':v['id'],'audio':str(source/v['audio'])} for v in cfg['versions']],'order':cfg['order']})
    project=tmp_path/'new-task/comparison.json'
    before={p:c.digest(p) for p in (source/'inputs').iterdir()}
    result=c.initialize(manifest,source,project)
    new,newroot=c.load(result['project'])
    assert [v['name'] for v in new['versions']]==['fast','slow']
    assert all(c.digest(p)==sha for p,sha in before.items())
    assert len(c.read(newroot/'inputs.json'))==4
    with pytest.raises(ValueError,match='never overwritten'):c.initialize(manifest,source,project)


def test_delivery_transaction_and_cleanup_gate(task,tmp_path,monkeypatch):
    """Boundary test: codec/PCM validation is covered separately, mocked here."""
    cfg,root=task;reviewed_fixture(cfg,root)
    c.write(root/'source-provenance.json',{'fixture':True})
    c.write(root/'approval.json',{'fixture':True});c.write(root/'team-review.json',{'fixture':True})
    rows=r.make_excerpts(cfg,root);_,manifest=r.build_master(rows,root)
    movie=root/'fixture.mov';movie.write_bytes(b'not a real movie: transaction fixture only')
    h=c.fingerprint(cfg,root)
    result={'fingerprint':h,'video':'fixture.mov','sha256':c.digest(movie),'manifest':manifest,'checks':{'frames':r.frame_ranges(manifest)[-1][1]},'versions':rows}
    c.write(root/'render.json',result)
    review={'video_sha256':result['sha256'],'fingerprint':h,'reviewed':True,'sync_checked':True,'cuts_checked':True,'findings':'transaction fixture only','unresolved':[],'version_order':cfg['order'],'versions_checked':cfg['order'],'limitations':['not real media']}
    c.write(root/'final-fixture.json',review)
    monkeypatch.setattr(r,'ROOT',tmp_path/'publication');r.ROOT.mkdir()
    monkeypatch.setattr(r,'approval',lambda *_:None)
    monkeypatch.setattr(r,'validate_final',lambda *_:{'fixture':True})
    for v in cfg['versions']: v['conductor']='Verified ' + v['id']
    h=c.fingerprint(cfg,root);result['fingerprint']=h;c.write(root/'render.json',result)
    review['fingerprint']=h;c.write(root/'final-fixture.json',review)
    target=Path(r.deliver(cfg,root,root/'final-fixture.json')['delivery'])
    assert len(list(target.iterdir()))==2
    assert sorted(p.suffix for p in target.iterdir())==['.mov','.txt']
    assert target==r.ROOT/'output'
    assert c.read(root/'task.json')['status']=='accepted'
    assert Path(c.read(root/'task.json')['receipt']['path']).is_relative_to(root/'records/delivery')
    next(target.glob('*.mov')).write_bytes(b'tampered')
    with pytest.raises(ValueError,match='交付文件改变'):r.clean(root,True)


def test_internal_repeat_reuses_identical_geometry_at_each_visit(task):
    import numpy as np
    import soundfile as sf
    from scorehelp.video.engine.bindings import write_alignment_binding
    from scorehelp.video.engine.alignment import project_notes
    cfg,root=task
    cfg['selection']={'kind':'pages','pages':[1,3]}
    cfg['structure']['sections'][0]['end_q']=4
    cfg['structure']['sections'][0]['children'][0]['end_q']=4
    cfg['versions'][0]['source_route']=[1,2,3,2,3,4]
    sf.write(root/'inputs/fast.wav',np.zeros(2*24000),24000,subtype='PCM_24')
    c.locate(cfg,root,evidence(cfg,root));c.run_versions(cfg,root,'prepare')
    for v in cfg['versions']:
        adapter,d=c.version_cfg(cfg,root,v);score=c.read(d/'score.json');audio=c.read(d/'audio.json')
        count=len(score['measures']);step=(audio['samples']-2400)//count
        points=[[0,0]]+[[1200+i*step,i] for i in range(count+1)]+[[audio['samples'],count]]
        c.write(d/'alignment.json',{'sample_rate':24000,'samples':audio['samples'],'points':points,'notes':project_notes(score['events'],points,24000,audio['samples'])})
        write_alignment_binding(adapter,adapter['movements'][0])
        approve_movement(adapter['movements'][0], d)
    (root/'repeat-fixture.txt').write_text('Known generated route/clock only')
    for row in c.plan(cfg, root):
        version = next(v for v in cfg['versions'] if v['id'] == row['id'])
        adapter, d = c.version_cfg(cfg, root, version)
        approve_comparison(adapter['movements'][0], d, root / 'segment.json', row)
    reviews={row['id']:{'proposal_key':row['proposal_key'],'status':'accepted','evidence':['repeat-fixture.txt'],'findings':'synthetic repeated-route projection','sync_checked':True,'natural_boundaries_checked':True,'unresolved':[],'crop_samples':row['music_samples'],'next_music_sample':row['music_samples'][1],'checked_ranges_samples':[row['music_samples']]} for row in c.plan(cfg,root)}
    c.write(root/'repeat-review.json',reviews);c.review_versions(cfg,root,root/'repeat-review.json')
    rows=r.make_excerpts(cfg,root);fast=next(row for row in rows if row['id']=='fast')
    b=r.comparison_bundle(cfg,fast);a=c.read(Path(fast['dir'])/'alignment.json')
    t1=c.at_sample(a,1.5)/24000;t2=c.at_sample(a,3.5)/24000
    assert b['curve'](t1)==pytest.approx(b['curve'](t2))
    assert len(a['notes'])==6
    assert len({c.digest(Path(row['dir'])/'geometry.json') for row in rows})==1


def test_musical_navigation_uses_independent_clocks_and_repeated_route():
    canonical = {'total_q': 3, 'measures': [
        {'source_index': i + 1, 'q': i, 'end': i + 1} for i in range(3)]}
    cfg = {'structure': {'reviewed': True, 'basis': 'Constructed phrase and theme boundaries', 'sections': [{'label': '呈示部', 'start_q': 0, 'end_q': 3,
        'children': [{'label': '连接部', 'start_q': 0, 'end_q': '3/2'},
                     {'label': '副部第一主题', 'start_q': '3/2', 'end_q': 3}]}]}}
    sections = r.excerpt_structure(cfg, canonical)['sections']
    timeline = [dict(canonical['measures'][src - 1], q=i, end=i + 1)
                for i, src in enumerate([1, 2, 3, 2, 3])]
    unfolded = r.performed_structure(sections, canonical, timeline, [[0, 0], [5000, 5]])
    assert [(p['start_q'], p['end_q']) for p in unfolded] == [(0, 5)]
    assert [(x['label'], x['start_q'], x['end_q']) for p in unfolded for x in p['children']] == [
        ('连接部', 0, 1.5), ('副部第一主题', 1.5, 3), ('连接部', 3, 3.5), ('副部第一主题', 3.5, 5)]
    assert [x.get('repeat_pass') for x in unfolded[0]['children']] == [None, None, 'repeat', 'repeat']
    from scorehelp.video.engine.navigation import build_navigation, navigation_states, render_navigation
    for speed in [0.3, 0.7]:
        nav = build_navigation(unfolded, lambda q: c.number(q) * speed, round(5 * speed * 1000), 1000)
        assert nav['parents'][0]['children'][1]['range'][0] == round(1.5 * speed * 1000)
        assert nav['parents'][0]['children'][3]['range'][0] == round(3.5 * speed * 1000)
        before = navigation_states(nav, round(2.8 * speed * 1000), window=20)
        after = navigation_states(nav, round(3.2 * speed * 1000), window=20)
        assert before[0]['layers'][0]['active'] == after[0]['layers'][0]['active']
        assert before[0]['ticks'][0]['progress'] < after[0]['ticks'][0]['progress']
        assert 'data-nav-repeat' not in render_navigation(before)
        assert '第1遍' not in render_navigation(before)
        assert 'data-nav-repeat="反复"' in render_navigation(after)
        assert '第2遍' not in render_navigation(after)
    # A selection starting inside a measure keeps only the performed intersection.
    clipped = r.performed_structure(sections, canonical, timeline[:3], [[0, .5], [2000, 2.5]])
    assert clipped[0]['start_q'] == .5 and clipped[0]['end_q'] == 2.5
    assert all('repeat_pass' not in child for child in clipped[0]['children'])
    for bad in ['审查草稿', '预览版', '待审核']:
        altered = copy.deepcopy(cfg); altered['structure']['sections'][0]['label'] = bad
        with pytest.raises(ValueError, match='musical labels'): r.excerpt_structure(altered, canonical)
    altered = copy.deepcopy(cfg); altered['structure']['sections'][0]['children'][1]['start_q'] = 2
    with pytest.raises(ValueError, match='contiguous'): r.excerpt_structure(altered, canonical)
    altered = copy.deepcopy(cfg); altered['structure']['reviewed'] = False
    with pytest.raises(ValueError, match='musically reviewed'): r.excerpt_structure(altered, canonical)
