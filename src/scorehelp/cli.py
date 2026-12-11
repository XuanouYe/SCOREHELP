#!/usr/bin/env python3
import argparse
import json
import shutil
import subprocess
import sys
import urllib.request
from urllib.parse import urlsplit
from pathlib import Path
from scorehelp.adapters.audiveris import ROOT, REPO, configure_process, run, song_path, tool


def main():
    if len(sys.argv) > 1 and sys.argv[1] == 'ebook':
        if len(sys.argv) > 2 and sys.argv[2] == 'setup':
            setup_parser = argparse.ArgumentParser(description='安装本地 Marker OCR、EPUB 排版依赖和格式验证器。')
            setup_parser.parse_args(sys.argv[3:])
            from scorehelp.ebook.setup import main as setup_ebook
            setup_ebook(); return
        from scorehelp.core.settings import settings, path
        python = Path(path(settings().get('ebook', {}).get('python', '.runtime/ebook/bin/python')))
        if not python.is_file():
            raise ValueError('缺少电子书环境；先按 skills/scan-to-kindle/SKILL.md 安装 requirements/ebook.txt')
        subprocess.run([str(python), '-m', 'scorehelp.ebook', *sys.argv[2:]], check=True)
        return
    if len(sys.argv)>1 and sys.argv[1]=='output':
        from scorehelp.core.relocation import main as output
        output(sys.argv[2:]);return
    if len(sys.argv) > 1 and sys.argv[1] == 'finish':
        from scorehelp.core.completion import main as finish
        finish(sys.argv[2:]); return
    if len(sys.argv) > 1 and sys.argv[1] == 'maintenance':
        from scorehelp.maintenance import main as maintenance
        maintenance(sys.argv[2:]); return
    if len(sys.argv) > 1 and sys.argv[1] == 'setup-video':
        from scorehelp.setup_video import main as setup
        setup(); return
    if len(sys.argv) > 2 and sys.argv[1] == 'tool':
        name = Path(sys.argv[2]).stem
        cfg = configure_process(('OCR_PYTHON',) if name in {'page_regions', 'page_ocr'} else ())
        tool(sys.argv[2] + ('' if sys.argv[2].endswith('.py') else '.py'), *sys.argv[3:], python=cfg.get('OCR_PYTHON') if name in {'page_regions', 'page_ocr'} else None); return
    if len(sys.argv) > 1 and sys.argv[1] == 'compare':
        from scorehelp.video.bridge import comparison
        comparison(sys.argv[2:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == 'video':
        from scorehelp.video.bridge import main as video_main
        video_main(sys.argv[2:])
        return
    parser = argparse.ArgumentParser(epilog='其他入口：output migrate --help；finish --help；video --help；compare --help；maintenance {check,build}；setup-video；tool <名称> <参数>。', description='PDF → MusicXML，或导入 PDF + MusicXML 后核查；视频工作流使用 ./scoreflow video --help。')
    parser.add_argument('step', choices=['doctor', 'ocr', 'prepare', 'regions', 'recognize', 'postprocess', 'labels', 'rhythm-audit', 'verify', 'deliver', 'clean'])
    parser.add_argument('input', nargs='?', help='prepare 使用 PDF 路径；其他曲目步骤使用 prepare 返回的目录')
    parser.add_argument('--apply', action='store_true', help='clean：仅已确认结束后执行清理；默认列出候选')
    parser.add_argument('--musicxml', help='仅 prepare：同时提供已有 MusicXML，跳过 OMR，仅核查')
    parser.add_argument('--same-source-export', action='store_true', help='仅 prepare + --musicxml：申请 MuseScore 同源导出快速核查，仍需来源和逐页完整性证据')
    parser.add_argument('--user-output', action='store_true', help='仅 deliver：用户需要最终MusicXML时，验收后平铺输出到output')
    args = parser.parse_args()
    if args.same_source_export and (args.step != 'prepare' or not args.musicxml):
        parser.error('--same-source-export 仅适用于 prepare 且必须提供 --musicxml')
    if args.musicxml and args.step != 'prepare':
        parser.error('--musicxml 仅适用于 prepare')
    if args.user_output and args.step != 'deliver':
        parser.error('--user-output 仅适用于 deliver')
    dependencies = {
        'doctor': ('JAVA_HOME', 'AUDIVERIS_BIN', 'OCR_PYTHON', 'PADDLE_OCR_SERVER', 'PADDLE_OCR_URL', 'MUSESCORE_BIN'),
        'ocr': ('OCR_PYTHON', 'PADDLE_OCR_SERVER', 'PADDLE_OCR_URL'),
        'regions': ('OCR_PYTHON',), 'labels': ('OCR_PYTHON',),
        'recognize': ('JAVA_HOME', 'AUDIVERIS_BIN', 'WORK_DIR', 'PADDLE_OCR_URL'),
        'verify': ('JAVA_HOME', 'MUSESCORE_BIN'),
    }
    cfg = configure_process(dependencies.get(args.step, ())) if args.step not in {'deliver', 'clean'} else {}
    if args.step == 'doctor':
        for key in ['AUDIVERIS_BIN', 'OCR_PYTHON', 'PADDLE_OCR_SERVER', 'MUSESCORE_BIN']:
            if not Path(cfg[key]).is_file():
                raise ValueError(f'{key} 不存在：{cfg[key]}')
        run(['java', '-version'])
        run(['pdfimages', '-v'])
        run([cfg['OCR_PYTHON'], '-c', 'import paddle, paddleocr, PIL, numpy; print("OCR imports OK")'])
        run([cfg['MUSESCORE_BIN'], '--version'], timeout=60)
        print('依赖检查通过。OCR 服务状态请在 ocr 启动后检查 /health。')
        return
    if args.step == 'ocr':
        url = urlsplit(cfg['PADDLE_OCR_URL'])
        if url.scheme != 'http' or url.hostname not in ('localhost', '127.0.0.1'):
            raise ValueError('远程 OCR 请在配置的服务器上显式启动。')
        run([cfg['OCR_PYTHON'], cfg['PADDLE_OCR_SERVER'], '--host', url.hostname, '--port', str(url.port or 80)])
        return
    if not args.input:
        parser.error('此步骤需要输入路径')
    if args.step == 'prepare':
        from scorehelp.score.prepare import prepare
        prepare(args.input, args.musicxml, same_source_export=args.same_source_export)
        return
    song = song_path(args.input)
    job = json.loads((song / 'job.json').read_text())
    if args.step not in {'deliver', 'clean'} and (song / 'task.json').exists():
        from scorehelp.core.lifecycle import read, write
        record = read(song / 'task.json'); record['status'] = 'working'
        write(song / 'task.json', record)
    if job.get('input_mode') == 'pdf_musicxml' and args.step in {'regions', 'recognize', 'postprocess', 'labels'}:
        raise ValueError('此曲目使用已有 MusicXML；请对照 PDF 核查后执行 verify、deliver，无需 OMR。')
    if args.step == 'regions':
        tool('page_regions.py', song, *range(1, min(job['pages'], 2) + 1), python=cfg['OCR_PYTHON'], log=song / 'logs/01-regions.log')
    elif args.step == 'recognize':
        cfg = configure_process(dependencies['recognize'], task_id=job['id'])
        hints = (song / 'context/audiveris_hints.txt').read_text()
        if not any(line.startswith('org.audiveris.omr.score.PartCollation.partsHint=') for line in hints.splitlines()):
            raise ValueError('先完成 Step 1：audiveris_hints.txt 尚无 partsHint。')
        if not (song / 'context/review.md').is_file():
            raise ValueError('先按 WORKFLOW.md 写 context/review.md，记录页面和谱面结构核对依据。')
        with urllib.request.urlopen(cfg['PADDLE_OCR_URL'].rstrip('/') + '/health', timeout=10) as response:
            print(response.read().decode())
        images = sorted((song / 'input/omr_in').glob('*.png'))
        if not images:
            raise ValueError('没有待识别页面。')
        tool('run_audiveris.py', song, *images, log=song / 'logs/02-omr.log')
    elif args.step == 'postprocess':
        images = {p.stem for p in (song / 'input/omr_in').glob('*.png')}
        if not images or any({p.stem for p in (song / 'raw').glob('*.' + ext)} != images for ext in ['mxl', 'omr']):
            raise ValueError('raw 页数或名称不匹配，不能合并缺页结果。')
        quality = song / (job['id'] + '_quality.txt')
        previous = quality.with_suffix('.prev.txt')
        if quality.exists():
            shutil.copy2(quality, previous)
        tool('bandscore_postprocess.py', song, log=song / 'logs/03-postprocess.log')
        if previous.exists():
            tool('compare_quality.py', previous, quality, log=song / 'logs/03-compare.log')
    elif args.step == 'labels':
        tool('page_ocr.py', song, python=cfg['OCR_PYTHON'], log=song / 'logs/04-page-ocr.log')
        tool('locate_labels.py', song, log=song / 'context/labels.tsv')
    elif args.step == 'rhythm-audit':
        from scorehelp.score.rhythm import score_audit
        score_audit(song, job, check=False)
        from scorehelp.score.same_source import is_fast
        print('已生成节奏清单；' + ('同源分支填写 same-source-review.json，仍需来源及逐页完整性审核。' if is_fast(job) else '逐项对照 PDF 填写 rhythm-review.json，不自动批准。'))
    elif args.step == 'verify':
        from scorehelp.score.verify import verify
        verify(song, job, cfg)
    elif args.step == 'clean':
        from scorehelp.core.completion import confirmed_cleanup
        print(json.dumps(confirmed_cleanup(song, [p for p in (song / 'scratch').rglob('*') if p.is_file()], apply=args.apply), ensure_ascii=False))
    elif args.step == 'deliver':
        from scorehelp.score.deliver import deliver
        deliver(song, job, user_output=args.user_output)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit(f'停止：{exc}')
