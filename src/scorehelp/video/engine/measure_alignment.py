"""Bounded chroma DTW: whole-recording localization, selected-passage refinement.

Produces a candidate measure clock only; no isolated-note onsets or fake review.
"""
from pathlib import Path
import subprocess
import numpy as np
from scorehelp.core.lifecycle import read, write, digest
from .alignment import qvalue, occupancy, pitch_bounds, coarse_dtw


def features(directory, audio):
    import librosa
    d = Path(directory); cache = d / 'measure-features.npz'
    identity = digest(d / 'audio.wav')
    if cache.exists():
        with np.load(cache, allow_pickle=False) as saved:
            if str(saved['identity']) == identity:
                return saved['chroma'], saved['times']
    rate = 12000; hop = 1200; raw = d / 'measure-analysis.f32'
    subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-y', '-i', str(d / 'audio.wav'),
                    '-ar', str(rate), '-c:a', 'pcm_f32le', '-f', 'f32le', str(raw)], check=True)
    try:
        samples = np.memmap(raw, dtype='<f4', mode='r').reshape(-1, audio['channels'])
        power = None
        for channel in range(audio['channels']):
            spectrum = np.abs(librosa.stft(np.asarray(samples[:, channel]), n_fft=4096, hop_length=hop)) ** 2
            power = spectrum if power is None else power + spectrum
        chroma = librosa.feature.chroma_stft(S=power / audio['channels'], sr=rate, n_fft=4096).T
        times = np.arange(len(chroma)) * hop / rate
        np.savez_compressed(cache, identity=identity, chroma=chroma, times=times)
        del samples
    finally: raw.unlink(missing_ok=True)
    return chroma, times


def local_clock(template, chroma, score_q, audio_t):
    """Compare at equal relative resolution with bounded, nonzero tempo steps.

    Unrestricted vertical DTW steps can consume an entire passage in one audio
    frame. A local window already comes from the full-recording guide, so its
    endpoints and a factor-two tempo allowance are appropriate constraints.
    """
    import librosa
    grid = np.linspace(audio_t[0], audio_t[-1], len(score_q))
    af = np.array([np.interp(grid, audio_t, chroma[:, k]) for k in range(12)]).T
    sf = np.sqrt(np.maximum(template, 0)); af = np.sqrt(np.maximum(af, 0))
    sf /= np.maximum(np.linalg.norm(sf, axis=1, keepdims=True), 1e-8)
    af /= np.maximum(np.linalg.norm(af, axis=1, keepdims=True), 1e-8)
    cost = np.clip(1 - sf @ af.T, 0, 1)
    _, path = librosa.sequence.dtw(C=cost, step_sizes_sigma=np.array([[1,1],[1,2],[2,1]]),
                                 weights_add=np.array([0.,.05,.05]))
    path = path[::-1]
    rows = np.unique(path[:,0])
    times = np.array([np.median(grid[path[path[:,0] == i,1]]) for i in rows])
    return score_q[rows], times, {'cost_shape': list(cost.shape), 'bounded_tempo': True}


def align_measures(directory, selected_ranges=None):
    d = Path(directory); score = read(d / 'score.json'); audio = read(d / 'audio.json')
    total = qvalue(score['total_q']); lo, hi = pitch_bounds(score['events'])
    step = max(.25, total / 1400)
    occupied = occupancy(score['events'], total, lo, hi, step)
    template = np.roll(occupied.reshape(-1, (hi - lo + 1) // 12, 12).sum(1), lo % 12, axis=1)
    qq = np.minimum(np.arange(len(template)) * step, total)
    chroma, times = features(d, audio)
    coarse_q, coarse_t, stats = coarse_dtw(template, chroma, qq, times, max_axis=1400)
    # Refine only the selected passage and two neighboring measures. A whole
    # movement request naturally refines the whole movement at measure precision.
    ranges = selected_ranges or [[0, total]]; windows = []
    knots = dict(zip(coarse_q.tolist(), coarse_t.tolist()))
    measures = score['measures']
    for start, end in ranges:
        indices = [i for i, m in enumerate(measures) if qvalue(m['end']) > start and qvalue(m['q']) < end]
        if not indices: raise ValueError('Selected measure clock range is empty')
        a = qvalue(measures[max(0, indices[0] - 2)]['q']); b = qvalue(measures[min(len(measures)-1, indices[-1] + 2)]['end'])
        left = max(0., float(np.interp(a, coarse_q, coarse_t)) - 3)
        right = min(audio['samples']/audio['sample_rate'], float(np.interp(b, coarse_q, coarse_t)) + 3)
        dense = occupancy(score['events'], total, lo, hi, .25)
        dq = np.minimum(np.arange(len(dense)) * .25, total)
        mask = (dq >= a) & (dq <= b); amask = (times >= left) & (times <= right)
        local_template = np.roll(dense.reshape(-1, (hi-lo+1)//12, 12).sum(1), lo % 12, axis=1)
        if mask.sum() < 2 or amask.sum() < 2: raise ValueError('Insufficient audio for selected passage')
        qs, ts, local_stats = local_clock(local_template[mask], chroma[amask], dq[mask], times[amask])
        for q in list(knots):
            if a <= q <= b: del knots[q]
        knots.update(zip(qs.tolist(), ts.tolist()))
        windows.append({'q': [a,b], 'seconds': [left,right], 'dtw': local_stats})
    # Preserve complete sample domain; equal-time candidates are coalesced.
    by_sample = {0: 0., audio['samples']: total}
    last_q = 0.; last_sample = 0
    for q, t in sorted(knots.items()):
        sample = round(t * audio['sample_rate'])
        if 0 < sample < audio['samples'] and sample > last_sample and q >= last_q:
            by_sample[sample] = q; last_sample = sample; last_q = q
    result = {'mode': 'measure-window', 'sample_rate': audio['sample_rate'], 'samples': audio['samples'],
              'points': [[s,q] for s,q in sorted(by_sample.items())], 'notes': [],
              'candidate_only': True, 'selected_ranges_q': ranges, 'local_windows': windows,
              'coarse': stats, 'precision': 'measure reading position; not note attacks or releases'}
    write(d / 'alignment.json', result)
    return result
