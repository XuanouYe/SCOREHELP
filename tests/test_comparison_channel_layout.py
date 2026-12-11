"""A missing WAV tag must not turn verified stereo sources into different layouts."""
import json
from pathlib import Path
import pytest
import scorehelp.video.comparison_render as render


def preserved(tmp_path, channels=2, layout='stereo', monkeypatch=None):
    source = tmp_path / 'source.m4a'
    source.write_bytes(b'preserved input fixture')
    sha = render.digest(source)
    (tmp_path / 'inputs.json').write_text(json.dumps([
        {'source': str(source), 'copy': 'source.m4a', 'sha256': sha}]))
    (tmp_path / 'audio.json').write_text(json.dumps({'source_sha256': sha}))
    monkeypatch.setattr(render, 'probe', lambda path: {
        'streams': [{'channels': channels, 'channel_layout': layout}]})
    return source


def test_missing_wav_tag_matches_verified_stereo(tmp_path, monkeypatch):
    preserved(tmp_path, monkeypatch=monkeypatch)
    assert render.recording_layout({'channels': 2}, tmp_path, tmp_path) == (2, 'stereo')
    assert render.recording_layout({'channels': 2, 'channel_layout': 'stereo'}, tmp_path, tmp_path) == (2, 'stereo')


def test_changed_preserved_source_rejected(tmp_path, monkeypatch):
    source = preserved(tmp_path, monkeypatch=monkeypatch)
    source.write_bytes(b'changed')
    with pytest.raises(ValueError, match='Source audio changed'):
        render.recording_layout({'channels': 2}, tmp_path, tmp_path)


def test_changed_channel_count_rejected(tmp_path, monkeypatch):
    preserved(tmp_path, channels=6, layout='5.1', monkeypatch=monkeypatch)
    with pytest.raises(ValueError, match='channel count differs'):
        render.recording_layout({'channels': 2}, tmp_path, tmp_path)


def test_unknown_source_layout_rejected(tmp_path, monkeypatch):
    preserved(tmp_path, layout=None, monkeypatch=monkeypatch)
    with pytest.raises(ValueError, match='no verified channel layout'):
        render.recording_layout({'channels': 2}, tmp_path, tmp_path)


@pytest.mark.parametrize('branch', ['compare', 'video'])
def test_launch_checks_actual_source_layouts(tmp_path, monkeypatch, branch):
    from scorehelp.video.background import check_source_layouts
    from scorehelp.video.engine import audio
    monkeypatch.setattr(audio, 'probe', lambda path: {'streams': [
        {'channels': 2, 'channel_layout': 'stereo' if Path(path).name == 'a' else '2 channels (FR+FL)'}]})
    cfg = {'versions': [{'audio': 'a'}, {'audio': 'b'}],
           'movements': [{'audio': str(tmp_path/'a')}, {'audio': str(tmp_path/'b')}]}
    with pytest.raises(ValueError, match='Different source channel layouts'):
        check_source_layouts(cfg, tmp_path, branch)
    cfg['versions'][1]['audio'] = 'a'
    cfg['movements'][1]['audio'] = str(tmp_path/'a')
    check_source_layouts(cfg, tmp_path, branch)
