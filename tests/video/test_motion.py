"""Display constraints, not claims about real-recording alignment accuracy."""
import numpy as np
from scorehelp.video.engine.motion import measure_anchor_clock, measure_motion


def geometry(widths):
    x = 0
    rows = []
    for i, width in enumerate(widths):
        rows.append({'q': i*4, 'end': (i+1)*4, 'x': x, 'width': width})
        x += width
    return {'measures': rows}


def clock(points, samples):
    return {'points': points, 'samples': samples, 'sample_rate': 100}


def test_constant_speed_and_absolute_seek():
    curve = measure_motion(clock([[0, 0], [1200, 12]], 1200), geometry([100]*3))
    times = np.arange(0, 12, 1/60)
    assert np.max(abs(np.array([curve(t) for t in times])-times*25)) < 1e-6
    expected = curve(7)
    curve(2)  # Backward seek does not affect a later absolute-time lookup.
    assert curve(7) == expected
    assert curve(0) == 0 and curve(12) == 300


def test_unequal_width_and_noisy_clock_reduce_acceleration_with_bounded_error():
    a = clock([[0, 0], [100, .2], [120, 1.8], [300, 4], [420, 5], [440, 7], [800, 8]], 800)
    g = geometry([100, 225])
    curve = measure_motion(a, g)
    t = np.arange(0, 8+1e-8, 1/60)
    q = np.interp(t*100, *np.asarray(a['points']).T)
    raw = np.interp(q, [0, 4, 8], [0, 100, 325])
    fitted = np.array([curve(s) for s in t])
    error = abs(np.interp(fitted, [0, 100, 325], [0, 1, 2])-q/4)
    assert error.max() <= .250001
    assert np.min(np.diff(fitted)) >= 0
    assert np.linalg.norm(np.diff(fitted, n=2)) < np.linalg.norm(np.diff(raw, n=2))*.5


def test_real_clock_plateau_and_audio_boundary_holds_are_exact():
    curve = measure_motion(clock([[100, 0], [400, 4], [600, 4], [900, 8]], 1000), geometry([100, 100]))
    assert curve(.5) == 0
    assert all(abs(curve(t)-100) < 1e-7 for t in np.arange(4, 6, 1/60))
    assert curve(9.5) == 200


def test_repeat_jumps_without_sliding_backwards():
    a = clock([[0, 0], [400, 4], [800, 8]], 800)
    curve = measure_motion(a, geometry([100]), lambda t: t if t < 4 else t-4,
                           [(4., 4., 0.)])
    assert curve(4-1/60) > 99
    assert curve(4) == 0
    assert curve(4+1/60) < 1
    assert len(curve.diagnostics['segments']) == 2


def test_sample_endpoint_nearly_coincident_with_last_frame():
    # Exact 60Hz endpoint represented a few ulps above arange's last frame.
    duration = 4548180 / 44100
    a = {'points': [[0, 0], [4548180, 12]],
         'samples': 4548180, 'sample_rate': 44100}
    curve = measure_motion(a, geometry([100, 200, 100]))
    times, positions = curve.parts[0]
    assert times[-1] == duration
    assert np.min(np.diff(times)) > .016
    assert positions[0] == 0 and abs(positions[-1]-400) < 1e-7
    assert curve.diagnostics['segments'][0]['converged']
    assert np.all(np.diff(positions) >= 0)


def test_near_frame_hold_boundaries_keep_exact_clock_times():
    from scorehelp.video.engine.motion import _time_grid
    grid = np.arange(0, 8, 1/60)
    a, b = np.nextafter(2., np.inf), np.nextafter(4., np.inf)
    times = _time_grid(0., 8., grid, [a, b])
    assert a in times and b in times
    assert 2. not in times and 4. not in times
    assert times[0] == 0 and times[-1] == 8
    assert np.min(np.diff(times)) > .016
    clock_data = {'points': [[0,0],[a*100,4],[b*100,4],[800,8]],
                  'samples':800,'sample_rate':100}
    curve = measure_motion(clock_data, geometry([100,100]))
    assert abs(curve(a)-100) < 1e-7 and abs(curve(b)-100) < 1e-7
    assert all(abs(curve(t)-100) < 1e-7 for t in np.linspace(a,b,20))


def test_measure_anchor_clock_removes_dtw_stair_steps_and_keeps_trim_holds():
    raw = clock([[0, 0], [20, 0], [70, 1], [110, 1], [220, 4],
                 [260, 5], [300, 5], [420, 8], [440, 8]], 440)
    g = geometry([100, 160])
    clean = measure_anchor_clock(raw, g['measures'])
    assert clean['points'] == [(0, 0), (20, 0), (220, 4), (420, 8), (440, 8)]
    assert raw['points'][2:4] == [[70, 1], [110, 1]]
    curve = measure_motion(clean, g)
    assert curve(.1) == 0 and curve(4.3) == 260
    assert np.min(np.diff([curve(t) for t in np.arange(.3, 4.1, 1/60)])) > .1


def test_measure_window_width_varies_continuously_across_a_barline():
    curve = measure_motion(clock([[0, 0], [800, 8]], 800), geometry([100, 160]))
    width = curve.width_at_x
    left = (width(100) - width(99.99)) / .01
    right = (width(100.01) - width(100)) / .01
    assert left > 0 and abs(left-right) < .001
    assert width(50) == 100 and width(180) == 160
