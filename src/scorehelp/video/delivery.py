"""Run final acceptance and cleanup with the isolated video runtime."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
from scorehelp.core.lifecycle import digest, read, write, publish, safe_file, state, render_lock, validate_inputs

from scorehelp.paths import ROOT


def main(argv):
    if argv and argv[0] == 'clean':
        return execute(argv)
    from scorehelp.video.bridge import PYTHON, environment
    subprocess.run([str(PYTHON), '-m', 'scorehelp.video.delivery', *argv], env=environment(), check=True)


def video_candidates(workspace):
    # Keep prepared audio: upstream approval fingerprints bind its bytes.
    root = Path(workspace) / '.score-sync'
    return [p for p in (root / 'render').rglob('*') if p.is_file() and p.suffix in ('.mov', '.m4a', '.png')]


def execute(argv):
    from scorehelp.core.completion import confirmed_cleanup
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['deliver', 'clean'])
    parser.add_argument('--project', type=Path, required=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--extra', action='append', type=Path, default=[], help='用户明确要求的额外交付文件')
    args = parser.parse_args(argv)
    workspace = args.project.absolute().parent
    protected = []
    if args.command == 'clean':
        with render_lock(workspace / '.score-sync/render'):
            print(json.dumps(confirmed_cleanup(workspace, video_candidates(workspace), apply=args.apply), ensure_ascii=False))
        return

    from scorehelp.video import ordinary as w
    cfg = w.load_project(args.project)
    out = Path(cfg['_output'])
    if not out.resolve().is_relative_to(workspace.resolve()):
        raise ValueError('视频过程输出必须位于当前任务目录')
    protected = [m[k] for m in cfg['movements'] for k in ('pdf', 'score', 'audio')]
    with render_lock(workspace / '.score-sync/render'):
        state(workspace, 'validating')
        inputs = validate_inputs(workspace)
        known = {i['source'] for i in inputs} | {str((workspace / i['copy']).resolve()) for i in inputs if i['copy']}
        # First working score is a mutable derivative of the preserved accepted score.
        known.add(str((workspace / 'scores/score.musicxml').resolve()))
        if not set(map(str, protected)) <= known:
            raise ValueError('新增乐章输入未登记；先运行 video register --project P')
        from scorehelp.score.rhythm import video_check
        rhythm_evidence = []
        from .modes import measure_mode, ordinary_review
        for m in cfg['movements']:
            if measure_mode(cfg): rhythm_evidence.append(ordinary_review(w.movement_dir(cfg,m)))
            else: rhythm_evidence.extend(video_check(m, w.movement_dir(cfg, m)))
        w.validate_ready(cfg)
        receipt = w.require_approval(cfg)
        delivery = read(out / 'delivery.json')
        if delivery.get('stage') != 'complete' or delivery.get('fingerprint') != receipt['fingerprint']:
            raise ValueError('成片未完成或审核指纹不符')
        movie = safe_file(Path(delivery['output']), workspace)
        if digest(movie) != delivery['sha256']:
            raise ValueError('最终视频哈希不符')
        probe = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams', '-show_chapters', '-show_format', '-of', 'json', str(movie)]))
        v = next(s for s in probe['streams'] if s['codec_type'] == 'video')
        a = next(s for s in probe['streams'] if s['codec_type'] == 'audio')
        if (v['width'], v['height'], v['codec_name'], v['pix_fmt'], v['r_frame_rate']) != (3840, 2160, 'hevc', 'yuv444p10le', '60/1') or int(v['nb_frames']) != delivery['frames']:
            raise ValueError('成片编码或帧数不符')
        chapters = read(out / 'chapters.json'); rate = chapters['sample_rate']; rows = chapters['chapters']
        if len(rows) != len(cfg['movements']) or len(rows) != len(probe['chapters']):
            raise ValueError('章节数量不符')
        pos = 0
        for row, actual, movement in zip(rows, probe['chapters'], cfg['movements']):
            if row['start_sample'] != pos or row['end_sample'] <= pos or row['title'] != movement['title'] or actual['tags']['title'] != row['title'] or abs(float(actual['start_time']) - pos / rate) > .002 or abs(float(actual['end_time']) - row['end_sample'] / rate) > (1/60 if row is rows[-1] else .002):
                raise ValueError('最终时间轴章节不一致')
            pos = row['end_sample']
        if int(a['sample_rate']) != rate or abs(float(a['duration']) - pos / rate) > 1 / rate:
            raise ValueError('音轨长度与章节样本数不一致')
        # Full audio decode verifies PCM against the render master, without retaining a duplicate.
        master = read(workspace / '.score-sync/render' / receipt['fingerprint'][:16] / 'audio-manifest.json')
        import hashlib
        h = hashlib.sha256(); size = 0
        process = subprocess.Popen(['ffmpeg', '-v', 'error', '-i', str(movie), '-map', '0:a:0', '-f', 's32le', '-acodec', 'pcm_s32le', '-'], stdout=subprocess.PIPE)
        for block in iter(lambda: process.stdout.read(1024 * 1024), b''):
            h.update(block); size += len(block)
        if process.wait() or h.hexdigest() != master['sha256_pcm_s32'] or size != pos * int(a['channels']) * 4:
            raise ValueError('最终音轨 PCM 校验失败')
        from .output import media_files, conductor_name
        from .output import delivery_title
        title=delivery_title(cfg['work'],cfg['movements'][0] if len(cfg['movements'])==1 else None)
        names = {m['id']: conductor_name({**cfg['work'], **m}) for m in cfg['movements']}
        files = media_files(title, movie, chapters, names, workspace)
        for extra in args.extra:
            if extra.name in {Path(n).name for n in files}:
                raise ValueError('额外交付文件重名')
            files['extras/' + extra.name] = extra.resolve()
        write(workspace / 'delivery-check.json', {'status': 'passed', 'video_sha256': delivery['sha256'], 'probe': probe, 'pcm_sha256': h.hexdigest(), 'samples': pos})
        from .review_gates import evidence_refs
        rhythm_evidence_refs=evidence_refs(cfg,workspace)
        target = publish(ROOT, workspace, title, workspace.name, files, policy='video',
                         checks=['current-source-reviews-and-approval','video-format-and-frames','embedded-chapters','decoded-PCM-hash-and-samples','chapter-text'],
                         evidence=[{'path':str(workspace/'delivery-check.json'),'sha256':digest(workspace/'delivery-check.json')}] +
                         [{'path':str(p),'sha256':digest(p)} for p in rhythm_evidence] + rhythm_evidence_refs)
        print(f'已归档，等待会话中的任务结束确认：{target}')


if __name__ == '__main__':
    execute(sys.argv[1:])
