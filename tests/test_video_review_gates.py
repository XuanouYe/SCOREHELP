"""Constructed decisions test gates; none are real listening approvals."""
import copy
from pathlib import Path
import pytest
from scorehelp.core.lifecycle import read,write
from scorehelp.video import review_gates as g
from scorehelp.video import background as b

@pytest.fixture
def reviewed(tmp_path,monkeypatch):
    root=tmp_path;d=root/'prepared';d.mkdir()
    for name in ['score.xml','score.pdf','audio.wav']:(root/name).write_bytes(name.encode())
    for name in ['alignment.json','alignment-inputs.json']:write(d/name,{'constructed':1})
    (d/'audio.wav').write_bytes(b'CONSTRUCTED PREPARED AUDIO')
    write(d/'audio.json',{'sample_rate':100,'samples':1000})
    row={'id':'fixture','name':'构造测试','directory':d,'score':root/'score.xml','pdf':root/'score.pdf','audio':root/'audio.wav','range_q':[0,4],'crop_samples':[100,800],'proposal_key':'test-clock','audio_range':None,'accepted_crop':[100,800]}
    monkeypatch.setattr(g,'recordings',lambda cfg,root:[row])
    cfg={'schema':1,'movements':[{'id':'fixture'}]}
    from scorehelp.video import ordinary
    monkeypatch.setattr(ordinary,'movement_dir',lambda cfg,m:d)
    write(d/'score.json',{'total_q':[4,1]})
    write(d/'structure.json',{'reviewed':True,'basis':'Constructed theme evidence','sections':[{'label':'呈示部','start_q':0,'end_q':4,'children':[{'label':'主部主题呈示','start_q':0,'end_q':4}]}]})
    monkeypatch.setattr(g,'chroma_plot',lambda row,p:p.write_bytes(b'CONSTRUCTED IMAGE'))
    monkeypatch.setattr(g,'audition_clip',lambda d,p,a,b:p.write_bytes(f'CONSTRUCTED {a}:{b}'.encode()))
    return cfg,root,row,d

def accept(cfg,root,kind):
    g.prepare_report(cfg,root,kind);return g.confirm(cfg,root,kind,'CONSTRUCTED TEST USER DECISION')

def test_order_and_explicit_feedback(reviewed):
    cfg,root,_,_=reviewed
    with pytest.raises(ValueError,match='confirmation required'):g.prepare_report(cfg,root,'structure')
    g.prepare_report(cfg,root,'crops')
    with pytest.raises(ValueError,match='confirmation required'):g.require_confirmations(cfg,root)
    with pytest.raises(ValueError,match='actual user'):g.confirm(cfg,root,'crops','')
    g.confirm(cfg,root,'crops','CONSTRUCTED decision')
    accept(cfg,root,'structure');assert len(g.require_confirmations(cfg,root))==2

def test_boundary_clock_and_text_changes_invalidate(reviewed):
    cfg,root,row,d=reviewed
    accept(cfg,root,'crops');accept(cfg,root,'structure')
    row['name']='改显示名';g.require_confirmations(cfg,root)
    value=read(d/'structure.json');value['sections'][0]['children'][0]['label']='主题变奏';write(d/'structure.json',value)
    g.require_gate(cfg,root,'crops')
    with pytest.raises(ValueError,match='stale'):g.require_gate(cfg,root,'structure')
    accept(cfg,root,'structure');row['crop_samples']=[90,800]
    for kind in g.KINDS:
        with pytest.raises(ValueError,match='stale'):g.require_gate(cfg,root,kind)
    row['crop_samples']=[100,800];write(d/'alignment.json',{'constructed':2})
    with pytest.raises(ValueError,match='stale'):g.require_gate(cfg,root,'crops')

def test_tamper_reuse_and_accepted_crop(reviewed):
    cfg,root,row,_=reviewed
    a=g.prepare_report(cfg,root,'crops');g.prepare_report(cfg,root,'crops')
    assert read(root/'review-gates/crops/proposal.json')['path'].endswith('proposal.json')
    accept(cfg,root,'crops');accept(cfg,root,'structure')
    row['accepted_crop']=[101,800]
    with pytest.raises(ValueError,match='differs'):g.require_confirmations(cfg,root)
    row['accepted_crop']=[100,800]
    Path(a['html']).write_text('tampered')
    with pytest.raises(ValueError,match='changed'):g.require_confirmations(cfg,root)

def test_worker_preserves_failure_without_cleanup(tmp_path,monkeypatch):
    job=tmp_path/'job.json';write(job,{'project':'fixture','branch':'compare','fingerprint':'a','resume':True,'deliver':True})
    monkeypatch.setattr(b,'authorized',lambda *a:({},tmp_path,'a'))
    calls=[]
    def run(cmd,**kw):
        calls.append(cmd)
        if 'deliver' in cmd:raise RuntimeError('delivery validation failed')
    monkeypatch.setattr(b.subprocess,'run',run)
    with pytest.raises(RuntimeError):b.worker(job)
    state=read(tmp_path/'status.json')
    assert state['stage']=='failed' and state['checkpoints_retained']
    assert len(calls)==2 and 'resume' in calls[0] and not any('finish' in c for c in calls)

def test_detach_and_nonblocking_status(tmp_path,monkeypatch):
    monkeypatch.setattr(b,'authorized',lambda *a:({'sync_mode':'measure-window'},tmp_path,'fingerprint'))
    seen={}
    monkeypatch.setattr(b,'check_source_layouts',lambda *a:seen.update(layouts_checked=True))
    monkeypatch.setattr(b,'alive',lambda pid:True)
    def popen(cmd,**kw):
        assert seen.get('layouts_checked') is True
        seen.update(kw)
        return type('Process',(),{'pid':123456789})()
    monkeypatch.setattr(b.subprocess,'Popen',popen)
    result=b.start(tmp_path/'comparison.json','compare',deliver=True)
    assert result['stage']=='launched' and seen['start_new_session'] is True
    assert seen['stdin']==b.subprocess.DEVNULL and seen['stderr']==b.subprocess.STDOUT
    from scorehelp.core.lifecycle import render_lock
    with render_lock(tmp_path): assert b.status(tmp_path)['stage']=='queued'
    assert not (tmp_path/'task.json').exists()

def test_production_entrypoints_refuse_missing_confirmations(reviewed):
    cfg,root,_,_=reviewed
    from scorehelp.video.comparison import approve,approval
    from scorehelp.video.comparison_render import render
    for operation in [lambda:approve(cfg,root,'CONSTRUCTED'),lambda:approval(cfg,root),lambda:render(cfg,root,preview=True)]:
        with pytest.raises(ValueError,match='confirmation required'):operation()
    from scorehelp.video.ordinary import preview,require_approval
    cfg['_root']=str(root)
    for operation in [lambda:preview(cfg),lambda:require_approval(cfg)]:
        with pytest.raises(ValueError,match='confirmation required'):operation()


def test_worker_checks_launch_fingerprint(tmp_path,monkeypatch):
    job=tmp_path/'job.json';write(job,{'project':'fixture','branch':'compare','fingerprint':'old','resume':False,'deliver':False})
    monkeypatch.setattr(b,'authorized',lambda *a:({},tmp_path,'new'))
    monkeypatch.setattr(b.subprocess,'run',lambda *a,**kw:pytest.fail('Must not render changed production'))
    with pytest.raises(ValueError,match='changed'):b.worker(job)
    assert read(tmp_path/'status.json')['stage']=='failed'


def test_worker_can_finish_without_delivery_or_cleanup(tmp_path,monkeypatch):
    job=tmp_path/'job.json';write(job,{'project':'fixture','branch':'video','fingerprint':'a','resume':False,'deliver':False})
    monkeypatch.setattr(b,'authorized',lambda *a:({},tmp_path,'a'))
    calls=[];monkeypatch.setattr(b.subprocess,'run',lambda cmd,**kw:calls.append(cmd))
    b.worker(job)
    assert read(tmp_path/'status.json')['stage']=='rendered'
    assert len(calls)==1 and 'render' in calls[0]


@pytest.mark.parametrize('source',['score.xml','score.pdf','audio.wav'])
def test_source_change_invalidates_both_decisions(reviewed,source):
    cfg,root,_,_=reviewed;accept(cfg,root,'crops');accept(cfg,root,'structure')
    (root/source).write_bytes(b'changed input')
    for kind in g.KINDS:
        with pytest.raises(ValueError,match='stale'):g.require_gate(cfg,root,kind)


def test_comparison_status_does_not_wait_for_render_lock(tmp_path,monkeypatch):
    from scorehelp.video import comparison
    from scorehelp.core.lifecycle import render_lock
    write(tmp_path/'task.json',{'status':'working'})
    monkeypatch.setattr(comparison,'load',lambda p:({},tmp_path))
    with render_lock(tmp_path):
        result=comparison.main(['status','--project',str(tmp_path/'comparison.json')])
    assert result['background']['stage']=='none'


def test_status_does_not_mistake_signal_permission_for_worker_exit(monkeypatch):
    def denied(pid,signal):raise PermissionError('sandbox denies signalling')
    monkeypatch.setattr(b.os,'kill',denied)
    assert b.alive(123)
