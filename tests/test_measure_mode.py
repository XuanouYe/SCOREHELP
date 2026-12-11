"""Synthetic end-to-end mechanics, no real recording/visual acceptance."""
import copy
from pathlib import Path
import pytest
from PIL import Image
from scorehelp.video import comparison as c, comparison_render as r
from scorehelp.video.modes import check_measure_review, component_hash
from scorehelp.core import lifecycle as life
from test_comparison import task, evidence, clocks, configured_environment


def measure_review(row):
    return {'mode':'measure-window','reviewed':True,'status':'accepted','proposal_key':row['proposal_key'],
            'findings':'CONSTRUCTED fixture clock/route only, no physical onset claim', 'evidence':['facts.txt'],
            'unresolved':[],'max_error_measures':0,'route_checked':True,'natural_boundaries_checked':True,
            'sync_checked':True,'checked_ranges_q':[[row['start_q'],row['end_q']]],
            'checked_ranges_samples':[row['music_samples']],'crop_samples':row['music_samples'],
            'next_music_sample':row['music_samples'][1]}


def test_measure_review_rejects_unchecked_gaps_excess_error_and_wrong_mode():
    row={'proposal_key':'synthetic','start_q':2,'end_q':8,'music_samples':[100,800]}
    review=measure_review(row);check_measure_review(review,2,8)
    for change in [{'checked_ranges_q':[[2,4],[5,8]]},{'max_error_measures':1.01},
                   {'mode':'note-precise'},{'route_checked':False},{'reviewed':False}]:
        with pytest.raises(ValueError):check_measure_review({**review,**change},2,8)


def test_shared_engraving_fast_pipeline_and_no_note_gate(task,monkeypatch):
    cfg,root=task;cfg['sync_mode']='measure-window'
    monkeypatch.setattr(c,'validate_fast_source',lambda *_:None) # Accepted-input gate tested separately.
    c.locate(cfg,root,evidence(cfg,root))
    from scorehelp.video.engine import score as score_module
    original=score_module.prepare_score;calls=[]
    def spy(m,d):calls.append(d);return original(m,d)
    monkeypatch.setattr(score_module,'prepare_score',spy)
    c.run_versions(cfg,root,'prepare');assert len(calls)==1 # same source+route for two recordings
    c.run_versions(cfg,root,'align') # actual chroma DTW, no rhythm/attack review artifacts
    rows=c.plan(cfg,root);assert all(row['status']=='candidate' for row in rows)
    (root/'facts.txt').write_text('Synthetic candidate check only')
    for version in cfg['versions']:
        _,d=c.version_cfg(cfg,root,version);a=c.read(d/'alignment.json')
        assert a['mode']=='measure-window' and a['notes']==[]
        assert a['local_windows'] and not (d/'rhythm-video-review.json').exists()
        assert all(x[0]<y[0] and x[1]<=y[1] for x,y in zip(a['points'],a['points'][1:]))
    path=root/'actual-review.json';c.write(path,{row['id']:measure_review(row) for row in rows})
    c.review_versions(cfg,root,path);assert len(c.ready(cfg,root))==2
    cfg['structure']['sections'][0]['children'][0]['label']='Tempo I'
    with pytest.raises(ValueError,match='tempo-only'): c.approve(cfg,root,'Cannot approve a tempo label')
    cfg['structure']['sections'][0]['children'][0]['label']='Generated pitch sequence'
    accepted=c.approve(cfg,root,'Synthetic explicit full-render authorization, no preview requested')
    assert c.approval(cfg,root)==accepted and not (root/'team-review.json').exists()
    monkeypatch.setattr(r,'font_css',lambda _: '')
    from scorehelp.video.engine import visual
    monkeypatch.setattr(visual,'font_css',lambda _: '')
    clips=r.make_excerpts(cfg,root);b=r.comparison_bundle(cfg,clips[0]);state=r.frame_state(b,b['duration']/2)
    assert state['window_width']>0 and state['highlights']=={}
    import json
    from fractions import Fraction
    json.dumps(r.chunk_spec(b,Fraction(0),2,360))  # renderer boundary must contain no callables
    assert all('钢琴' in s['label'] for s in b['geometry']['staves'])
    audio,manifest=r.build_master(clips,root)
    # Text-only edits reuse PCM and engraving; the audio chapter titles still update.
    before=[p.stat().st_mtime_ns for p in (Path(clips[0]['dir'])/'audio.wav',Path(clips[0]['dir'])/'score.svg')]
    cfg['versions'][0]['name']='1988｜指挥 - 乐团'
    changed=r.make_excerpts(cfg,root);audio2,manifest2=r.build_master(changed,root)
    assert audio==audio2 and changed[0]['key']==clips[0]['key']
    assert manifest2['chapters']!=manifest['chapters']
    assert before==[p.stat().st_mtime_ns for p in (Path(changed[0]['dir'])/'audio.wav',Path(changed[0]['dir'])/'score.svg')]
    # Audio changes invalidate the run and prevent reuse of the accepted review.
    cfg['versions'][0]['revision']='changed'
    with pytest.raises((ValueError,FileNotFoundError)):c.ready(cfg,root)


def test_chinese_labels_keep_transposition_and_sections():
    from scorehelp.video.engine.labels import chinese_label
    cases={'Violins 1':'第一小提琴','Violins II':'第二小提琴','A Cl.':'A调单簧管','A Clarinet 1 2':'A调单簧管 1-2','Clarinet in B♭':'降B调单簧管','Contrabasses':'低音提琴',
           'Clarinet 1 2 in A':'A调单簧管 1-2','Horn 3 4 in C':'C调圆号 3-4',
           'Trumpet 1 2 in E':'E调小号 1-2','Contrabassi':'低音提琴','Solo Cello':'独奏大提琴'}
    for name,wanted in cases.items():assert chinese_label(name)==wanted


def test_media_publication_has_movie_chapters_and_internal_receipt(tmp_path):
    work=tmp_path/'work';work.mkdir();source=work/'input';source.write_bytes(b'preserved')
    life.register_inputs(work,[life.input_record(source,source,work)])
    movie=work/'film.mov';movie.write_bytes(b'publication fixture, not encoded video')
    from scorehelp.video.output import media_files
    manifest={'sample_rate':48000,'chapters':[{'id':'first','start_sample':0},{'id':'second','start_sample':48000*3661+123}]}
    files=media_files('作品-第一乐章',movie,manifest,{'first':'Herbert von Karajan','second':'Claudio Abbado'},work)
    assert next(p for n,p in files.items() if n.endswith('.txt')).read_text()=='00:00 Herbert von Karajan\n61:01 Claudio Abbado\n'
    target=life.publish(tmp_path,work,'作品-第一乐章','synthetic',files,policy='video')
    assert len(list(target.iterdir()))==2 and target==tmp_path/'output'
    record=life.read(work/'task.json')['receipt'];assert Path(record['path']).is_relative_to(work/'records/delivery')
    cache=work/'disposable';cache.write_bytes(b'cache')
    life.cleanup(work,[cache,Path(record['path'])]);assert not cache.exists() and Path(record['path']).exists()
    target2=life.publish(tmp_path,work,'作品-第一乐章','synthetic',files,policy='video')
    assert target2==target and (target2/'作品-第一乐章（版本02）.mov').exists()
    (target2/'作品-第一乐章（版本02）.txt').write_bytes(b'corrupt')
    with pytest.raises(ValueError,match='交付文件改变'):life.verify_delivery(work)


def test_fast_source_requires_an_actual_accepted_source(tmp_path,monkeypatch):
    from scorehelp.video.modes import validate_fast_source
    from scorehelp.video import bridge
    score=tmp_path/'score';pdf=tmp_path/'pdf';score.write_bytes(b'approved xml');pdf.write_bytes(b'approved pdf')
    c.write(tmp_path/'source-provenance.json',{'score_task':'known accepted task'})
    monkeypatch.setattr(bridge,'accepted_inputs',lambda _: (tmp_path,{},score,pdf))
    copy_score=tmp_path/'copy';copy_score.write_bytes(score.read_bytes())
    validate_fast_source(tmp_path,[{'score':copy_score,'pdf':pdf}])
    copy_score.write_bytes(b'edited, not approved')
    with pytest.raises(ValueError,match='exact accepted'):validate_fast_source(tmp_path,[{'score':copy_score,'pdf':pdf}])


def test_measure_ordinary_review_and_approval_needs_no_preview(task,monkeypatch):
    from scorehelp.video import ordinary as w
    from scorehelp.video.engine.bindings import write_alignment_binding
    from scorehelp.video.modes import measure_bindings
    cfg,root=task;cfg['sync_mode']='measure-window'
    monkeypatch.setattr(c,'validate_fast_source',lambda *_:None)
    monkeypatch.setattr(w,'validate_fast_source',lambda *_:None)
    c.locate(cfg,root,evidence(cfg,root));c.run_versions(cfg,root,'prepare')
    adapter,d=c.version_cfg(cfg,root,cfg['versions'][0]);adapter['_config']=str(root/'ordinary.json');adapter['_output']=str(root/'output')
    c.write(root/'ordinary.json',{'fixture':'ordinary configuration'})
    a=c.read(d/'audio.json');score=c.read(d/'score.json')
    c.write(d/'alignment.json',{'sample_rate':a['sample_rate'],'samples':a['samples'],'notes':[],
                              'points':[[0,0],[a['samples'],c.number(score['total_q'])]]})
    write_alignment_binding(adapter,adapter['movements'][0])
    c.write(d/'structure.json',{'reviewed':True,'basis':'构造样例主题乐句','sections':[{'label':'乐句','start_q':0,'end_q':4,'children':[{'label':'主题','start_q':0,'end_q':4}]}]})
    review=measure_review({'proposal_key':'ordinary','start_q':0,'end_q':4,'music_samples':[0,a['samples']]})
    c.write(root/'single-review.json',{'score':review})
    w.review(adapter,root/'single-review.json');w.validate_ready(adapter)
    result=w.approve(adapter,'This explicitly authorizes the synthetic measure programme')
    assert w.require_approval(adapter)==result
    assert not (root/'output/preview-manifest.json').exists()
    # Removing native coverage still fails without a per-note listening form.
    geometry=c.read(d/'geometry.json');geometry['notes']=[];c.write(d/'geometry.json',geometry)
    with pytest.raises(ValueError,match='engraving'):w.validate_ready(adapter)


def test_label_change_reuses_browser_chunks(task,monkeypatch):
    """Actual FFmpeg text replacement on synthetic frames; no score preview."""
    from test_comparison import reviewed_fixture
    cfg,root=task;reviewed_fixture(cfg,root);calls=[]
    def stub(spec,path):
        import subprocess
        calls.append(str(path))
        subprocess.run(['ffmpeg','-v','error','-y','-f','lavfi','-i',f'color=white:s={spec["width"]}x{spec["height"]}:r=60',
                        '-frames:v',str(len(spec['frames'])),'-c:v','libx264','-pix_fmt','yuv420p',str(path)],check=True)
    monkeypatch.setattr(r,'run_browser',stub)
    first=r.render(cfg,root,preview=True);count=len(calls)
    cfg['versions'][0]['name']='1988｜指挥 - 乐团'
    second=r.render(cfg,root,preview=True)
    assert len(calls)==count and first['video']!=second['video']
    assert any((root/'chunks').rglob('label-*.mov'))


def test_missing_mode_uses_latest_iteration():
    from scorehelp.video.modes import mode
    assert mode({}) == "measure-window"


def test_chapter_conductor_names_require_verified_identity():
    from scorehelp.video.output import conductor_name
    assert conductor_name({'name':'1988｜Herbert Karajan - Berliner Philharmoniker'})=='Herbert Karajan'
    assert conductor_name({'conductor':'Claudio Abbado','name':'1988｜Other - Orchestra'})=='Claudio Abbado'
    with pytest.raises(ValueError,match='指挥姓名'):conductor_name({'name':'version-01'})
    with pytest.raises(ValueError,match='指挥姓名'):conductor_name({'conductor':'Name\nExtra'})


def test_local_measure_clock_does_not_collapse_repeated_harmony():
    import numpy as np
    from scorehelp.video.engine.measure_alignment import local_clock
    q = np.arange(253) * .25
    chord = np.array([1.,0,0,0,.7,0,0,.8,0,0,0,0])
    score = np.tile(chord, (253,1))
    times = np.linspace(400,526,1261)
    recording = np.tile(chord, (1261,1))
    qs, ts, stats = local_clock(score, recording, q, times)
    assert qs[0] == 0 and qs[-1] == 63
    assert ts[-1] - ts[0] > 100
    assert np.all(np.diff(ts) > 0)
    assert stats['bounded_tempo']


def test_later_version_motion_failure_precedes_any_browser_encoding(tmp_path, monkeypatch):
    from scorehelp.video import review_gates
    monkeypatch.setattr(review_gates, 'require_confirmations', lambda *a: [])
    monkeypatch.setattr(r, 'fingerprint', lambda *a: 'fixture')
    monkeypatch.setattr(r, 'approval', lambda *a: None)
    monkeypatch.setattr(r, 'make_excerpts', lambda *a: [
        {'id': 'first', 'name': 'First'}, {'id': 'later', 'name': 'Later'},
    ])
    manifest = {'sample_rate':60, 'chapters':[
        {'start_sample':0,'end_sample':60}, {'start_sample':60,'end_sample':120}]}
    monkeypatch.setattr(r, 'build_master', lambda *a: (tmp_path/'audio.wav', manifest))
    monkeypatch.setattr(r, 'runtime', lambda: {})
    encoded = []
    monkeypatch.setattr(r, 'run_browser', lambda *a: encoded.append(a))
    def build(cfg, row):
        if row['id'] == 'later': raise ValueError('fixture: later motion cannot converge')
        return {}
    monkeypatch.setattr(r, 'comparison_bundle', build)
    with pytest.raises(ValueError, match='later motion'):
        r.render({'sync_mode':'note-precise'}, tmp_path)
    assert not encoded


def test_browser_chunk_retries_only_failed_uncommitted_chunk(tmp_path, monkeypatch):
    import subprocess
    calls = []
    def browser(spec, target):
        calls.append(target)
        if len(calls) == 1:
            raise subprocess.CalledProcessError(1, ['owned-browser'])
        target.write_bytes(b'second attempt')
    monkeypatch.setattr(r, 'run_browser', browser)
    target = tmp_path/'chunk.partial.mov'
    r.render_browser_chunk({}, target)
    assert len(calls) == 2 and calls[0] == calls[1] == target
    assert target.read_bytes() == b'second attempt'


def test_browser_chunk_retry_budget_is_finite(tmp_path, monkeypatch):
    import subprocess
    calls = []
    def browser(spec, target):
        calls.append(target)
        raise subprocess.CalledProcessError(1, ['owned-browser'])
    monkeypatch.setattr(r, 'run_browser', browser)
    with pytest.raises(subprocess.CalledProcessError):
        r.render_browser_chunk({}, tmp_path/'chunk.partial.mov')
    assert len(calls) == 3
