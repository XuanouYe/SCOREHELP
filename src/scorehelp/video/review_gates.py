"""Two source-bound human decisions: audio crop, then musical navigation text.

Reports propose decisions; only an explicit, recorded user statement confirms them.
No report generator marks a listening review or a musical analysis as approved.
"""
from pathlib import Path
import hashlib
import html
import json
import os
import subprocess
import uuid

from scorehelp.core.lifecycle import digest, read, write, local
from .engine.structure import validate_structure, position

SCHEMA = 'scorehelp-two-reviews-1'
KINDS = ('crops', 'structure')


def identity(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def branch_for(cfg):
    return 'compare' if cfg.get('schema') == 'scorehelp-comparison-1' else 'video'


def recordings(cfg, root):
    """Current prepared source clocks; no invented boundaries or new alignment."""
    root = Path(root)
    if branch_for(cfg) == 'compare':
        from .comparison import plan, version_cfg
        rows = plan(cfg, root); result = []
        selected = read(root/'review-gates/crop-selection.json') if (root/'review-gates/crop-selection.json').exists() else {}
        for row in rows:
            if row['status'] != 'candidate': raise ValueError(f'{row["id"]}: crop review needs a valid alignment proposal')
            v = next(v for v in cfg['versions'] if v['id'] == row['id'])
            _, directory = version_cfg(cfg, root, v)
            review_path = root/'reviews'/v['id']/(row['proposal_key']+'.json')
            accepted = read(review_path)['review'] if review_path.exists() else {}
            choice = selected.get(v['id'])
            if choice and choice['proposal_key'] != row['proposal_key']:
                raise ValueError('Crop selection is stale; regenerate crop-review for the current clock')
            crop = choice['crop_samples'] if choice else accepted.get('crop_samples', row['music_samples'])
            result.append({'id':v['id'], 'name':v.get('name',v['id']), 'directory':directory,
                'score':root/cfg['score'], 'pdf':root/cfg['pdf'], 'audio':root/v['audio'],
                'range_q':[row['start_q'],row['end_q']], 'crop_samples':crop,
                'proposal_key':row['proposal_key'], 'audio_range':v.get('audio_range'),
                'accepted_crop':accepted.get('crop_samples') if accepted.get('status') == 'accepted' else None})
        return result
    from .ordinary import movement_dir
    result = []
    for m in cfg['movements']:
        directory = movement_dir(cfg,m)
        from .engine.bindings import validate_alignment_binding
        validate_alignment_binding(cfg,m)
        score=read(directory/'score.json'); audio=read(directory/'audio.json')
        result.append({'id':m['id'], 'name':m.get('title',m['id']), 'directory':directory,
            'score':Path(m['score']), 'pdf':Path(m['pdf']), 'audio':Path(m['audio']),
            'range_q':[0,position(score['total_q'])], 'crop_samples':[0,audio['samples']],
            'audio_range':m.get('audio_range'), 'proposal_key':None, 'accepted_crop':None})
    return result


def crop_state(cfg, root):
    rows=[]
    for r in recordings(cfg,root):
        d=r['directory']; audio=read(d/'audio.json'); a,b=r['crop_samples']
        if (type(a) is not int or type(b) is not int or not 0 <= a < b <= audio['samples']):
            raise ValueError('Crop samples must be a valid integer interval in prepared audio')
        rows.append({'id':r['id'], 'score_sha256':digest(r['score']), 'pdf_sha256':digest(r['pdf']),
            'audio_sha256':digest(r['audio']), 'prepared_audio_sha256':digest(d/'audio.wav'),
            'prepared_score_sha256':digest(d/'score.json'), 'audio_metadata_sha256':digest(d/'audio.json'), 'clock_sha256':digest(d/'alignment.json'),
            'binding_sha256':digest(d/'alignment-inputs.json'), 'proposal_key':r['proposal_key'],
            'crop_samples':[a,b], 'sample_rate':audio['sample_rate'], 'audio_range':r['audio_range']})
    return {'schema':SCHEMA, 'branch':branch_for(cfg), 'items':sorted(rows,key=lambda r:r['id'])}


def structure_state(cfg, root):
    if branch_for(cfg) == 'compare':
        from .comparison import source_score, segment, number
        selected=segment(cfg,root); measures=source_score(cfg,root)['measures']
        extent=number(measures[selected['end']['measure']-1]['end'])-number(measures[selected['start']['measure']-1]['q'])
        data=cfg.get('structure'); validate_structure(data,extent)
        items=[{'id':'shared', 'structure':data}]
    else:
        from .ordinary import movement_dir
        items=[]
        for m in cfg['movements']:
            d=movement_dir(cfg,m); data=read(d/'structure.json')
            validate_structure(data,read(d/'score.json')['total_q'])
            items.append({'id':m['id'],'structure':data})
    return {'schema':SCHEMA,'branch':branch_for(cfg),'crop_state_sha256':identity(crop_state(cfg,root)), 'items':items}


def state(cfg,root,kind):
    if kind not in KINDS: raise ValueError('Unknown review gate')
    return crop_state(cfg,root) if kind == 'crops' else structure_state(cfg,root)


def require_gate(cfg,root,kind):
    root=Path(root); pointer=root/'review-gates'/kind/'confirmed.json'
    if not pointer.exists(): raise ValueError(f'{kind}: user confirmation required; generate and confirm the review report first')
    ref=read(pointer); confirmation=local(root,ref['path'])
    if digest(confirmation)!=ref['sha256']: raise ValueError(f'{kind}: confirmation record changed')
    record=read(confirmation)
    if record['state_sha256']!=identity(state(cfg,root,kind)):
        raise ValueError(f'{kind}: confirmation is stale; show the changed proposal and record actual user feedback')
    proposal=local(root,record['proposal']['path'])
    if digest(proposal)!=record['proposal']['sha256']: raise ValueError(f'{kind}: reviewed proposal changed')
    for item in read(proposal)['artifacts']:
        if digest(local(root,item['path']))!=item['sha256']: raise ValueError(f'{kind}: reviewed report/evidence changed')
    if not record.get('statement','').strip(): raise ValueError('Actual user confirmation statement is missing')
    return confirmation


def require_confirmations(cfg,root):
    refs=[require_gate(cfg,root,'crops'), require_gate(cfg,root,'structure')]
    for row in recordings(cfg,root):
        if row['accepted_crop'] is not None and row['accepted_crop']!=row['crop_samples']:
            raise ValueError('Accepted audio crop differs from the user-confirmed crop proposal')
    return refs


def chroma_plot(row, target):
    """Candidate score/audio comparison only, never a listening approval."""
    import numpy as np
    from PIL import Image, ImageDraw
    from .engine.measure_alignment import features
    from .engine.alignment import occupancy, pitch_bounds
    d=row['directory']; score=read(d/'score.json'); audio=read(d/'audio.json'); clock=read(d/'alignment.json')
    chroma,times=features(d,audio); lo,hi=pitch_bounds(score['events']); step=.125
    occupied=occupancy(score['events'],position(score['total_q']),lo,hi,step)
    template=np.roll(occupied.reshape(len(occupied),-1,12).sum(1),lo%12,axis=1)
    rate=audio['sample_rate']; a,b=[sample/rate for sample in row['crop_samples']]
    left=max(0,a-3);right=min(audio['samples']/rate,b+3)
    xx=np.linspace(left,right,1600);points=np.asarray(clock['points'])
    qq=np.interp(xx*rate,points[:,0],points[:,1])
    sf=np.array([np.interp(qq,np.arange(len(template))*step,template[:,i]) for i in range(12)]).T
    af=np.array([np.interp(xx,times,chroma[:,i]) for i in range(12)]).T
    def panel(values):
        values=values/np.maximum(values.max(1,keepdims=True),1e-8)
        ink=np.array([35,110,140]); paper=np.array([250,248,241])
        arr=paper[None,None,:]*(1-values.T[:,:,None])+ink[None,None,:]*values.T[:,:,None]
        return Image.fromarray(arr.astype('uint8')).resize((1600,216))
    im=Image.new('RGB',(1700,570),'#faf8f1'); draw=ImageDraw.Draw(im)
    draw.text((65,10),f'{row["id"]}: SCORE / RECORDING — candidate only',fill='black')
    im.paste(panel(sf),(65,55)); im.paste(panel(af),(65,300))
    for j,name in enumerate(['C','C#','D','D#','E','F','F#','G','G#','A','A#','B']):
        draw.text((12,56+j*18),name,fill='black'); draw.text((12,301+j*18),name,fill='black')
    for i in range(9):
        x=65+i*200; second=left+(right-left)*i/8
        draw.line((x,40,x,520),fill='#aaa');draw.text((x,535),f'{second:.2f}s',fill='black')
    for second,label in [(a,'CUT START'),(b,'CUT END')]:
        x=65+round(1600*(second-left)/(right-left))
        draw.line((x,40,x,520),fill='#cc4937',width=3)
        draw.text((min(x,1560),25),label,fill='#cc4937')
    im.save(target)


def _relative(path, folder):
    return html.escape(os.path.relpath(path,folder),quote=True)


def audition_clip(directory, target, start, end):
    """Sample-exact, browser-playable lossless excerpt; never alter the master."""
    subprocess.run(['ffmpeg','-v','error','-nostdin','-y','-i',str(directory/'audio.wav'),
                    '-map','0:a:0','-af',f'atrim=start_sample={start}:end_sample={end},asetpts=PTS-STARTPTS',
                    '-c:a','flac',str(target)],check=True)


def prepare_report(cfg,root,kind,evidence=None):
    root=Path(root)
    if kind == 'structure': require_gate(cfg,root,'crops')
    if evidence is not None:
        if kind!='crops' or branch_for(cfg)!='compare': raise ValueError('--evidence crop overrides apply only to comparison crops')
        from .comparison import plan
        proposals={r['id']:r for r in plan(cfg,root)}; choices=read(evidence); selected={}
        if set(choices)!=set(proposals): raise ValueError('Crop proposal must include every version')
        for ident,choice in choices.items():
            r=proposals[ident]
            if r['status']!='candidate' or choice.get('proposal_key')!=r['proposal_key']:
                raise ValueError('Crop override must bind the current per-version proposal_key')
            selected[ident]={'proposal_key':r['proposal_key'],'crop_samples':choice['crop_samples']}
        write(root/'review-gates/crop-selection.json',selected)
    current=state(cfg,root,kind); ident=identity(current)
    # Preserve earlier immutable reports when presentation changes.
    folder=root/'review-gates'/kind/(ident+'-audio2' if kind=='crops' else ident)
    proposal=folder/'proposal.json'
    if proposal.exists():
        for ref in read(proposal)['artifacts']:
            if digest(local(root,ref['path']))!=ref['sha256']: raise ValueError('Existing review report changed; preserve evidence and create a new proposal')
        write(root/'review-gates'/kind/'proposal.json',{'path':str(proposal.relative_to(root)),'sha256':digest(proposal)})
        return {'kind':kind,'html':str(folder/'review.html'),'text':str(folder/'review.txt'),'proposal':str(proposal)}
    folder.mkdir(parents=True,exist_ok=True); artifacts=[]; paragraphs=[]; lines=[]
    title='裁切边界确认' if kind=='crops' else '曲式功能＋音乐内容确认'
    if kind=='crops':
        lines.append('色度图为自动候选对照，不能代替听检。请确认每版完整范围、开头起音、结尾与跨界延音切口。')
        paragraphs.append('<p>'+html.escape(lines[-1])+'</p>')
        for row in recordings(cfg,root):
            d=row['directory']; audio=read(d/'audio.json'); rate=audio['sample_rate']; a,b=[s/rate for s in row['crop_samples']]
            png=folder/(row['id']+'-chroma.png');chroma_plot(row,png);artifacts.append(png)
            lines.append(f'{row["name"]}: 色度图 {png.name}；裁切样本 {row["crop_samples"]}；准备后录音 {a:.6f}–{b:.6f} 秒；源范围偏移 {row["audio_range"] or "无"}；谱位q {row["range_q"]}')
            paragraphs.append(f'<section><h2>{html.escape(row["name"])}</h2><p>{html.escape(lines[-1])}</p><img src="{png.name}" alt="曲谱与录音色度对照">')
            first,last=row['crop_samples']; total=audio['samples']
            for suffix,label,x,y,marks in [
                ('excerpt','完整候选',first,last,[(first,'开始'),(last,'结束')]),
                ('start','开始上下文',max(0,first-3*rate),min(total,first+5*rate),[(first,'开始')]),
                ('end','结束上下文',max(0,last-5*rate),min(total,last+3*rate),[(last,'结束')])]:
                clip=folder/(row['id']+'-'+suffix+'.flac')
                audition_clip(d,clip,x,y);artifacts.append(clip)
                duration=(y-x)/rate
                markers=''.join(f'<span class="cut" style="left:{100*(sample-x)/(y-x):.6f}%" title="裁切{word}：本段{(sample-x)/rate:.3f}秒"></span>' for sample,word in marks)
                notes='；'.join(f'裁切{word}在本段 {(sample-x)/rate:.3f} 秒' for sample,word in marks)
                paragraphs.append(f'<div class="audition"><p>{label}：原录音 {x/rate:.3f}–{y/rate:.3f} 秒；试听长度 {duration:.3f} 秒。<strong>{notes}</strong></p>'
                    f'<audio controls preload="metadata" src="{clip.name}"></audio><div class="cut-track">{markers}</div>'
                    f'<output>本段 0.000 / {duration:.3f} 秒</output><p class="audio-error" hidden>音频加载失败，请刷新页面或下载试听文件。</p>'
                    f'<a href="{clip.name}" download>下载此段无损试听</a></div>')
            paragraphs.append('</section>')
    else:
        lines.append('请确认以下曲式功能、音乐内容措辞及谱位边界。两层分行显示，不能用速度标记直接代替段名。')
        paragraphs.append('<p>'+html.escape(lines[-1])+'</p>')
        for item in current['items']:
            data=item['structure'];lines.append(item['id']+'：'+data['basis'])
            paragraphs.append('<h2>'+html.escape(item['id'])+'</h2><p>'+html.escape(data['basis'])+'</p><table><tr><th>谱位q</th><th>曲式功能（上层）</th><th>音乐内容（下层）</th></tr>')
            for section in data['sections']:
                for child in section['children']:
                    text=f'{child["start_q"]}–{child["end_q"]} | {section["label"]} | {child["label"]}';lines.append(text)
                    paragraphs.append('<tr>'+''.join('<td>'+html.escape(str(t))+'</td>' for t in [f'{child["start_q"]}–{child["end_q"]}',section['label'],child['label']])+'</tr>')
            paragraphs.append('</table>')
    txt=folder/'review.txt';txt.write_text(title+'\n\n'+'\n'.join(lines)+'\n',encoding='utf-8')
    page=folder/'review.html';page.write_text('<!doctype html><meta charset="utf-8"><title>'+title+'</title><style>body{background:#faf8f1;color:#263c41;font:18px serif;max-width:1200px;margin:32px auto}img,audio{width:100%}td,th{padding:12px;border-bottom:1px solid #d3d0c7;text-align:left}section{margin:32px 0}.audition{margin:28px 0;padding:16px;border:1px solid #d3d0c7}.cut-track{position:relative;height:12px;background:#d3d0c7;margin:8px 0}.cut{position:absolute;top:-4px;height:20px;border-left:3px solid #cc4937}output{font-variant-numeric:tabular-nums}.audio-error{color:#a22}</style><h1>'+title+'</h1>'+''.join(paragraphs)+'''<script>
document.querySelectorAll('.audition').forEach(box=>{const audio=box.querySelector('audio'),out=box.querySelector('output');const update=()=>{if(Number.isFinite(audio.duration))out.textContent=`本段 ${audio.currentTime.toFixed(3)} / ${audio.duration.toFixed(3)} 秒`;};['loadedmetadata','durationchange','timeupdate','seeked'].forEach(name=>audio.addEventListener(name,update));audio.addEventListener('error',()=>box.querySelector('.audio-error').hidden=false);});
</script>''',encoding='utf-8')
    artifacts.extend([txt,page]);write(proposal,{'schema':SCHEMA,'kind':kind,'state':current,'state_sha256':ident,'artifacts':[{'path':str(f.relative_to(root)),'sha256':digest(f)} for f in artifacts]})
    write(root/'review-gates'/kind/'proposal.json',{'path':str(proposal.relative_to(root)),'sha256':digest(proposal)})
    return {'kind':kind,'html':str(page),'text':str(txt),'proposal':str(proposal)}


def confirm(cfg,root,kind,statement):
    root=Path(root)
    if not isinstance(statement,str) or not statement.strip(): raise ValueError('Record the actual user confirmation statement')
    if kind=='structure': require_gate(cfg,root,'crops')
    pointer=root/'review-gates'/kind/'proposal.json'
    if not pointer.exists(): raise ValueError('Generate and show the text/HTML review before confirmation')
    ref=read(pointer); proposal=local(root,ref['path'])
    if digest(proposal)!=ref['sha256']: raise ValueError('Review proposal changed')
    data=read(proposal)
    if data['state_sha256']!=identity(state(cfg,root,kind)): raise ValueError('Review proposal is stale')
    for item in data['artifacts']:
        if digest(local(root,item['path']))!=item['sha256']: raise ValueError('Review artifact changed')
    record=root/'review-gates'/kind/'confirmations'/(uuid.uuid4().hex+'.json')
    write(record,{'schema':SCHEMA,'kind':kind,'state_sha256':data['state_sha256'],'proposal':ref,'statement':statement})
    write(root/'review-gates'/kind/'confirmed.json',{'path':str(record.relative_to(root)),'sha256':digest(record)})
    return {'kind':kind,'confirmed':True,'record':str(record)}


def command(cfg,root,name,evidence=None,statement=None):
    kind='crops' if 'crop' in name else 'structure'
    return confirm(cfg,root,kind,statement) if name.startswith('confirm-') else prepare_report(cfg,root,kind,evidence)


def confirmation_refs(root):
    """Bind recorded decisions into production fingerprints, even before validation."""
    root=Path(root)
    return {kind:digest(root/'review-gates'/kind/'confirmed.json')
            for kind in KINDS if (root/'review-gates'/kind/'confirmed.json').exists()}


def evidence_refs(cfg,root):
    paths=[]
    for confirmation in require_confirmations(cfg,root):
        paths.append(confirmation)
        proposal=local(root,read(confirmation)['proposal']['path']);paths.append(proposal)
        paths.extend(local(root,a['path']) for a in read(proposal)['artifacts'])
    return [{'path':str(p),'sha256':digest(p)} for p in paths]
