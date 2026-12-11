"""Connect accepted SCOREHELP scores to the pinned local score-sync-video skill."""
import argparse
import datetime
import json
from pathlib import Path
import shutil
import sys

from scorehelp.paths import ROOT
SKILL = ROOT / 'skills/score-sync-video'
from scorehelp.core.settings import video_python
PYTHON = video_python()


from scorehelp.core.lifecycle import digest, read, write, receipt, input_record, register_inputs, state, validate_inputs, verify_delivery
from scorehelp.core.settings import video_environment, TASKS, video_tools, check_workspace
from scorehelp.core.process import run


def environment():
    return video_environment()


def dispatch(script, args, label):
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    log_root = (Path(args[args.index('--project') + 1]).resolve().parent / 'logs'
                if '--project' in args and args[0] != 'init' else ROOT / '.runtime/logs')
    run([str(PYTHON), '-u', '-m', str(script), *map(str, args)],
        log=log_root / f'{label}-{stamp}.log', env=video_environment(require_node=bool(args and args[0] in {'preview', 'render', 'resume', 'covers', 'doctor'})))


def upstream(args):
    if not PYTHON.is_file(): raise ValueError('视频环境尚未安装；见 ENVIRONMENT.md')
    if args[0] == 'doctor': print('工具解析：' + json.dumps(video_tools(), ensure_ascii=False))
    dispatch('scorehelp.video.engine.cli', args, 'video')


def comparison(args):
    # Help, status and cleanup use the standard library only.
    if not args or any(x in args for x in ('--help', '-h')) or args[0] in {'status', 'clean'}:
        from scorehelp.video.comparison import main as compare_main
        print(json.dumps(compare_main(args), ensure_ascii=False, indent=2))
    else:
        dispatch('scorehelp.video.comparison', args, 'compare')


def accepted_inputs(song):
    from scorehelp.adapters.audiveris import song_path
    song = song_path(song)
    job = json.loads((song / 'job.json').read_text())
    if not job['id'].isdigit() or Path(job['output_name']).name != job['output_name']:
        raise ValueError('OMR job 编号或文件名无效。')
    modern = (song / 'task.json').exists() and 'receipt' in read(song / 'task.json')
    delivered = Path(verify_delivery(song)['delivery']) if modern else ROOT / 'output' / job['id']
    records = song if modern else delivered
    score = delivered / job['output_name']
    validation = json.loads((records / 'validation.json').read_text())
    if validation.get('status') != 'programmatic_checks_passed':
        raise ValueError('曲谱尚未通过验收；请先完成 OMR 或已有 MusicXML 核查及 deliver。')
    if digest(score) != validation.get('musicxml_sha256'):
        raise ValueError('交付的 MusicXML 在验收后改变；请重新验证和交付。')
    for name in ('quality.txt', 'omr_report.md'):
        if not (records / (job['id'] + '_quality.txt' if name == 'quality.txt' and records == song else name)).is_file() or not (records / (job['id'] + '_quality.txt' if name == 'quality.txt' and records == song else name)).read_text().strip():
            raise ValueError(f'OMR 交付缺少 {name}。')
    pdf = song / 'input/score.pdf'
    if not pdf.is_file():
        raise ValueError('OMR 工作目录缺少保存的原始 PDF。')
    from scorehelp.score.rhythm import score_audit
    score_audit(song, dict(job, merged=str(score)))
    return song, job, score, pdf


def initialize(argv):
    parser = argparse.ArgumentParser(description='从已交付的曲目建立视频项目，不自动批准或渲染。')
    parser.add_argument('--song', required=True, help='scoreflow prepare 返回的曲目目录（OMR 或已有 MusicXML）')
    parser.add_argument('--audio', type=Path, required=True, help='与曲谱对应的实际演奏录音')
    parser.add_argument('--title', required=True, help='经核实的作品名')
    parser.add_argument('--composer', default='')
    parser.add_argument('--sync-mode', choices=['note-precise','measure-window'], default='measure-window')
    parser.add_argument('--project', type=Path, help='可选：新的 project.json 路径；默认 work/tasks/video/<编号>/project.json')
    args = parser.parse_args(argv)
    song, job, score, pdf = accepted_inputs(args.song)
    audio = args.audio.expanduser().resolve()
    if not audio.is_file():
        raise ValueError(f'录音不存在：{audio}')
    if not PYTHON.is_file():
        raise ValueError('请先安装视频依赖。')
    run_id = datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    project = (args.project or TASKS / 'video' / run_id / 'project.json').resolve()
    if project.exists() or (project.parent / 'inputs').exists():
        raise ValueError('项目配置或 inputs 已存在；使用新的项目目录，不覆盖旧工作。')
    if project.is_relative_to(SKILL):
        raise ValueError('视频项目必须放在技能仓库之外。')
    check_workspace(project.parent)
    inputs = project.parent / 'inputs'
    inputs.mkdir(parents=True)
    shutil.copy2(score, inputs / 'score.musicxml')
    (project.parent / 'scores').mkdir()
    shutil.copy2(score, project.parent / 'scores/score.musicxml')
    shutil.copy2(pdf, inputs / 'original.pdf')
    upstream(['init', '--project', project, '--score', project.parent / 'scores/score.musicxml',
              '--pdf', inputs / 'original.pdf', '--audio', audio,
              '--title', args.title, '--composer', args.composer, '--sync-mode', args.sync_mode])
    cfg = json.loads(project.read_text())
    # Previews and full renders remain in the video workspace until agent delivery.
    cfg['movements'][0]['title'] = args.title
    project.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + '\n')
    register_inputs(project.parent, [input_record(score, inputs / 'score.musicxml', project.parent),
                                    input_record(pdf, inputs / 'original.pdf', project.parent), input_record(audio)])
    write(project.parent / 'source-provenance.json', {'score_task': str(song), 'score_receipt': str(score.parent / 'receipt.json'),
                                                     'upstream': read(ROOT / 'maintenance/sources.json')['video']})
    state(project.parent, 'working')
    print(f'视频项目已建立：{project}\n下一步：按 VIDEO_WORKFLOW.md 核对谱源和演奏路线，执行 prepare、align。')


def register_project(project):
    """Append provenance snapshots for added movements; never replace original ledger entries."""
    project = Path(project).resolve(); workspace = project.parent
    cfg = read(project); records = validate_inputs(workspace)
    known = {r['source'] for r in records} | {str((workspace / r['copy']).resolve()) for r in records if r['copy']}
    known.add(str((workspace / 'scores/score.musicxml').resolve()))
    for m in cfg['movements']:
        for kind in ('score', 'pdf', 'audio'):
            source = (workspace / m[kind]).resolve()
            if str(source) in known: continue
            if kind == 'audio': item = input_record(source)
            else:
                import uuid
                dest = workspace / 'inputs' / (uuid.uuid4().hex + source.suffix)
                shutil.copy2(source, dest); item = input_record(source, dest, workspace)
            records.append(item); known.add(str(source))
    state(workspace, 'working')
    write(workspace / 'inputs.json', records)
    return records


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ('-h', '--help'):
        print('''用法：./scoreflow video <命令> [参数]
  init --song <已验收曲目目录> --audio <录音> --title <作品名> [--composer <作曲家>]
       [--project <新的project.json>]
  doctor | components | profiles
  prepare | rhythm-audit | align | preflight | preview | status | covers | render | resume
       --project <project.json>
  crop-review | structure-review --project <project.json>
  confirm-crops | confirm-structure --project <project.json> --statement <用户实际原话>
  render | resume --project <project.json> --detach [--deliver]
  approve --project <project.json> --statement <用户实际确认原话> [--inherit]
  register --project <project.json>  # 添加乐章后登记来源
  deliver --project <project.json>
  clean --project <project.json> [--apply]  # --apply 仅已确认结束后可用
  任务结束：./scoreflow finish --project <project.json> --confirmed --statement <用户结束确认原话>
init 关联已验收曲谱；deliver/clean 使用项目公共生命周期，其余制作命令适配上游。
完整流程与审核要求：VIDEO_WORKFLOW.md。多乐章项目在 init 后按上游格式配置。''')
        return
    if argv[0] == 'register':
        parser = argparse.ArgumentParser(); parser.add_argument('--project', required=True)
        register_project(parser.parse_args(argv[1:]).project)
    elif argv[0] == 'status':
        parser = argparse.ArgumentParser(); parser.add_argument('--project', required=True)
        workspace = Path(parser.parse_args(argv[1:]).project).resolve().parent
        p = workspace / '.score-sync/status.json'
        from .background import status
        print(json.dumps({'background':status(workspace), 'task': read(workspace / 'task.json') if (workspace / 'task.json').exists() else None, 'render': read(p) if p.exists() else {'stage': 'not-rendering'}}, ensure_ascii=False, indent=2))
    elif argv[0] in {'deliver', 'clean'}:
        from scorehelp.video.delivery import main as delivery_main
        delivery_main(argv)
    elif argv[0] == 'rhythm-audit':
        from scorehelp.score.rhythm import project_check
        parser = argparse.ArgumentParser(); parser.add_argument('--project', required=True)
        project_check(parser.parse_args(argv[1:]).project, 'rhythm-audit')
    elif argv[0] == 'init':
        initialize(argv[1:])
    else:
        if argv[0] not in {'doctor', 'components', 'profiles', 'prepare', 'review', 'align', 'preflight',
                           'preview', 'status', 'covers', 'render', 'resume', 'approve', 'clean', 'crop-review', 'confirm-crops', 'structure-review', 'confirm-structure'}:
            raise ValueError('未知视频命令；运行 ./scoreflow video --help 查看。')
        if argv[0] in {'prepare', 'review', 'align', 'preview', 'render', 'resume', 'covers', 'approve'} and '--project' in argv:
            from scorehelp.core.lifecycle import read, write
            record_path = Path(argv[argv.index('--project') + 1]).resolve().parent / 'task.json'
            if record_path.exists():
                record = read(record_path); record['status'] = 'working'; write(record_path, record)
        if argv[0] in {'align', 'preflight', 'preview', 'approve', 'render', 'resume'} and '--project' in argv:
            from scorehelp.score.rhythm import project_check
            project_check(argv[argv.index('--project') + 1], argv[0])
        upstream(argv)
