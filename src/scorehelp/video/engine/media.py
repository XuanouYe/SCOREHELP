"""Shared PCM assembly, chapter timing, mux commands and runtime identity."""
from pathlib import Path
import subprocess,sys,hashlib
from scorehelp.core.lifecycle import read, write

def runtime():
    import importlib.metadata
    result={k:subprocess.check_output(v,text=True).splitlines()[0] for k,v in {'python':[sys.executable,'--version'],'node':['node','--version'],'ffmpeg':['ffmpeg','-version']}.items()}
    from .visual import chrome_path
    result['chrome']=subprocess.check_output([chrome_path(),'--version'],text=True).strip()
    result['packages']={n:importlib.metadata.version(n) for n in ['numpy','scipy','verovio','Pillow']}
    return result

def master_audio(cfg,root):
    """One continuous PCM stream, one lossless encode, no movement-frame padding."""
    specs=[read((Path(cfg['_root'])/'.score-sync'/m['id'])/'audio.json') for m in cfg['movements']]
    channels={a['channels'] for a in specs}
    if len(channels)!=1:raise ValueError('Different channel layouts require an explicit user-selected conversion; no automatic downmix')
    rate=max(a['sample_rate'] for a in specs);bits=max(a['bits'] for a in specs);channels=channels.pop()
    # Resampling into s32 produces meaningful low bits even for 16/24-bit
    # sources. Preserve that stream rather than silently truncating it in ALAC.
    resampled=any(a['sample_rate']!=rate for a in specs)
    if resampled:bits=32
    codec='alac' if bits<=24 else 'pcm_s32le';target=root/('audio.m4a' if codec=='alac' else 'audio.mov')
    cmd=['ffmpeg','-v','error','-nostdin','-y','-f','s32le','-ar',str(rate),'-ac',str(channels),'-i','pipe:0','-c:a',codec]
    if codec=='alac':cmd+=['-sample_fmt','s32p','-bits_per_raw_sample',str(bits)]
    cmd+=[str(target)];encoder=subprocess.Popen(cmd,stdin=subprocess.PIPE);h=hashlib.sha256();count=0;chapters=[]
    try:
        for m in cfg['movements']:
            start_sample=count//(4*channels)
            decoder=subprocess.Popen(['ffmpeg','-v','error','-nostdin','-i',str((Path(cfg['_root'])/'.score-sync'/m['id'])/'audio.wav'),'-map','0:a:0','-ar',str(rate),'-c:a','pcm_s32le','-f','s32le','pipe:1'],stdout=subprocess.PIPE)
            try:
                for b in iter(lambda:decoder.stdout.read(1024*1024),b''):h.update(b);count+=len(b);encoder.stdin.write(b)
                if decoder.wait()!=0:raise RuntimeError('Audio decode failed')
                chapters.append({'id':m['id'],'title':m.get('title',m['id']),'start_sample':start_sample,'end_sample':count//(4*channels)})
            finally:
                decoder.stdout.close()
                if decoder.poll() is None:decoder.terminate();decoder.wait()
        encoder.stdin.close()
        if encoder.wait()!=0:raise RuntimeError('Audio encode failed')
    finally:
        if encoder.poll() is None:encoder.terminate();encoder.wait()
    decoder=subprocess.Popen(['ffmpeg','-v','error','-i',str(target),'-f','s32le','-c:a','pcm_s32le','pipe:1'],stdout=subprocess.PIPE)
    actual=hashlib.sha256();size=0
    for b in iter(lambda:decoder.stdout.read(1024*1024),b''):actual.update(b);size+=len(b)
    if decoder.wait()!=0 or size!=count or actual.hexdigest()!=h.hexdigest():raise RuntimeError('Lossless master PCM check failed')
    write(root/'audio-manifest.json',{'sample_rate':rate,'bits':bits,'channels':channels,'samples':count//(4*channels),'sha256_pcm_s32':h.hexdigest(),'codec':codec,'path':str(target),'no_added_gap':True,'resampled':resampled,'chapters':chapters})
    return target

def write_chapters(manifest,out):
    """Use actual assembled PCM sample boundaries, never rounded frame lengths."""
    out=Path(out);out.mkdir(parents=True,exist_ok=True)
    rate=manifest['sample_rate'];rows=manifest['chapters'];lines=[';FFMETADATA1'];text=[]
    def escape(value):
        value=str(value).replace('\r',' ').replace('\n',' ')
        for ch in ['\\','=',';','#']:value=value.replace(ch,'\\'+ch)
        return value
    for row in rows:
        lines.extend(['[CHAPTER]',f'TIMEBASE=1/{rate}',f"START={row['start_sample']}",f"END={row['end_sample']}",f"title={escape(row['title'])}"])
        seconds=row['start_sample']//rate
        stamp=f'{seconds//3600:02d}:{seconds//60%60:02d}:{seconds%60:02d}' if seconds>=3600 else f'{seconds//60:02d}:{seconds%60:02d}'
        text.append(f"{stamp} {str(row['title']).replace(chr(10),' ').replace(chr(13),' ')}")
    meta=out/'chapters.ffmetadata';meta.write_text('\n'.join(lines)+'\n')
    (out/'B站章节.txt').write_text('\n'.join(text)+'\n')
    write(out/'chapters.json',{'sample_rate':rate,'chapters':rows})
    return meta


def chapter_mux_args(manifest,input_index=2):
    """Preserve chapter titles even when global/source metadata is suppressed."""
    args=['-map_metadata','-1','-map_chapters',str(input_index)]
    for i,row in enumerate(manifest['chapters']):
        args.extend([f'-metadata:c:{i}',f'title={row["title"]}'])
    return args


def final_mux_command(listing,audio,chapter_file,target,manifest):
    """Build the production stream-copy mux, including explicit chapter titles."""
    cmd=['ffmpeg','-v','error','-nostdin','-y','-f','concat','-safe','1','-i',str(listing),
         '-i',str(audio),'-f','ffmetadata','-i',str(chapter_file),'-map','0:v:0','-map','1:a:0',
         '-c','copy','-tag:v','hvc1']
    # FFmpeg's automatic movie timescale can take the LCM of audio/video
    # clocks, overflowing QuickTime chapter durations in a short comparison.
    return cmd+chapter_mux_args(manifest)+['-movie_timescale','1000','-movflags','+faststart',str(target)]

