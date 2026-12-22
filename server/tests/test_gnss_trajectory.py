import pytest
import os
import sys
import math
import json
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.models.schemas import TelemetryPoint, Gate, Track
from app.core.kalman_fusion import enu_to_latlon, latlon_to_enu
from app.core.gnss_trajectory import build_gnss_trajectory
from app.core.lap_engine import LapSlicer

LAT0, LON0 = 22.7420, 120.3215
R = 50.0          # circle radius (m)
V = 14.0          # driving speed (m/s)
LAP_TIME = 2 * math.pi * R / V
LAT_G = V * V / R / 9.80665


def _circle_track() -> Track:
    g1 = enu_to_latlon(R - 6.0, 0.0, LAT0, LON0)
    g2 = enu_to_latlon(R + 6.0, 0.0, LAT0, LON0)
    return Track(id="test_circle", name="Test Circle", location="test",
                 start_finish_gate=Gate(lat1=g1[0], lon1=g1[1], lat2=g2[0], lon2=g2[1]))


def _simulate_stint(seed: int = 7):
    """
    Watch-like stream: 25Hz IMU samples carrying the last 1Hz GNSS fix (sample-and-hold).
    30s standing in the pits with GNSS drift -> 3 CCW laps plus approach -> 20s stop ->
    walking the kart through the start/finish line at 1.5 m/s.
    """
    rng = np.random.default_rng(seed)
    phases = []  # (duration_s, theta(t) function, speed)
    theta_pit = -1.0   # 50m of driving before the first start/finish crossing
    drive_end = 8 * math.pi - 0.2
    drive_dur = (drive_end - theta_pit) * R / V
    walk_dur = 10.0
    phases.append((30.0, lambda t: theta_pit, 0.0))
    phases.append((drive_dur, lambda t: theta_pit + V * t / R, V))
    phases.append((20.0, lambda t: drive_end, 0.0))
    phases.append((walk_dur, lambda t: drive_end + 1.5 * t / R, 1.5))

    pts = []
    t_abs = 0.0
    fix = None
    next_fix_t = 0.0
    for dur, theta_fn, spd in phases:
        t = 0.0
        while t < dur:
            if t_abs >= next_fix_t:
                th = theta_fn(t)
                noise = rng.normal(0.0, 1.5, 2) if spd == 0.0 else rng.normal(0.0, 0.3, 2)
                x, y = R * math.cos(th) + noise[0], R * math.sin(th) + noise[1]
                lat, lon = enu_to_latlon(x, y, LAT0, LON0)
                vx, vy = -spd * math.sin(th), spd * math.cos(th)
                fix = dict(lat=lat, lon=lon, speed_mps=spd, speed_kmh=spd * 3.6,
                           bearing_deg=math.degrees(math.atan2(vx, vy)) % 360.0, gps_acc_m=3.0)
                next_fix_t += 1.0
            pts.append(TelemetryPoint(ts=1_790_000_000_000 + t_abs * 1000.0, accel_x=0.0, accel_y=0.0,
                                      accel_z=0.0, gyro_z=0.0, hr=150, **fix))
            t += 0.04
            t_abs += 0.04
    return pts


def test_hermite_trajectory_matches_fixes_and_physical_g():
    pts = _simulate_stint()
    states = build_gnss_trajectory(pts)
    assert len(states) == len(pts)

    moving = [s for s in states if s.speed_mps > 10.0]
    radii = [math.hypot(*latlon_to_enu(s.lat, s.lon, LAT0, LON0)) for s in moving]
    assert abs(np.median(radii) - R) < 1.0
    assert abs(np.median([s.speed_mps for s in moving]) - V) < 0.3
    lat_g = np.array([s.ay for s in moving[100:-100]])
    assert abs(np.median(lat_g) - LAT_G) < 0.06       # CCW turn -> positive (left) lateral G
    assert np.max(np.abs(lat_g)) < 1.5                # no wrist-vibration spikes


def test_stationary_drift_is_pinned():
    pts = _simulate_stint()
    states = build_gnss_trajectory(pts)
    pit = states[50:700]  # inside the 30s pit stop, after the first fix
    path = sum(math.hypot(b.x - a.x, b.y - a.y) for a, b in zip(pit, pit[1:]))
    assert path < 0.5
    assert max(s.speed_mps for s in pit) < 0.1


def test_slicer_laps_out_lap_and_walk_rejection():
    pts = _simulate_stint()
    slicer = LapSlicer(_circle_track(), min_lap_time_sec=20.0)
    laps, slices = slicer.slice_laps(pts)

    assert slicer.is_stationary is False
    assert len(slicer.fused_slices) == len(slices)
    timed = [l for l in laps if not l.is_out_lap and not l.is_in_lap]
    # Crossings at theta = 0, 2pi, 4pi, 6pi while driving; the walked 8pi crossing must be ignored
    assert len(timed) == 3
    for lap in timed:
        assert lap.is_valid
        assert abs(lap.lap_time - LAP_TIME) < 0.05
        assert abs(lap.distance_meters - 2 * math.pi * R) / (2 * math.pi * R) < 0.02
        assert abs(lap.max_lat_g - LAT_G) < 0.15

    out_lap = laps[0]
    assert out_lap.is_out_lap and out_lap.distance_meters > 0.0
    assert laps[-1].is_in_lap


def test_pit_out_lap_does_not_mark_session_indoor(tmp_path, monkeypatch):
    """Regression: a stint whose out-lap starts standing in the pits was labelled 室內靜態測試."""
    from app.api import routes
    from app.core import segment_analysis

    track = _circle_track()
    monkeypatch.setattr(routes, "get_sessions_dir", lambda: str(tmp_path))
    ref_dir = tmp_path / "refs"
    ref_dir.mkdir()
    monkeypatch.setattr(segment_analysis, "reference_dir", lambda: str(ref_dir))
    monkeypatch.setattr(routes, "find_track_by_id", lambda tid: track)
    stale = tmp_path / "stint_test" / "lap_99.json"
    stale.parent.mkdir()
    stale.write_text("{}")

    summary = routes.process_and_save_session(_simulate_stint(), "stint_test", track_id="test_circle")

    assert summary.track_id == "test_circle"
    assert summary.track_name == "Test Circle"
    assert summary.valid_laps == 3
    assert not stale.exists()
    lap_files = sorted(p.name for p in (tmp_path / "stint_test").glob("lap_*.json"))
    assert len(lap_files) == summary.total_laps
    detail = json.loads((tmp_path / "stint_test" / "lap_1.json").read_text(encoding="utf-8"))
    assert detail["axis_type"] == "distance"


def test_gnss_bias_calibration_recovers_injected_offset():
    """A known, slowly drifting bias added to the fixes is estimated back from the track geometry."""
    from app.core.gnss_calibration import estimate_bias, apply_bias

    track = _circle_track()
    lat0 = 0.5 * (track.start_finish_gate.lat1 + track.start_finish_gate.lat2)
    lon0 = 0.5 * (track.start_finish_gate.lon1 + track.start_finish_gate.lon2)
    # Surveyed centerline of the circle, expressed as lat/lon
    circle = [list(enu_to_latlon(R * math.cos(a), R * math.sin(a), LAT0, LON0))
              for a in np.linspace(0, 2 * math.pi, 73)]
    geometry = {"source": "test", "ways": [{"osm_way_id": 1, "coords": circle}]}

    pts = _simulate_stint()
    t_start = pts[0].ts / 1000.0
    for p in pts:
        t = p.ts / 1000.0 - t_start
        east, north = 4.0 + 0.01 * t, -3.0          # 4-5m east drift, 3m south
        x, y = latlon_to_enu(p.lat, p.lon, LAT0, LON0)
        p.lat, p.lon = enu_to_latlon(x + east, y + north, LAT0, LON0)

    bias = estimate_bias(pts, track, geometry)
    assert bias is not None
    mid = len(bias["knots_t"]) // 2
    t_mid = bias["knots_t"][mid] - t_start
    assert abs(bias["east_m"][mid] + (4.0 + 0.01 * t_mid)) < 0.6
    assert abs(bias["north_m"][mid] - 3.0) < 0.6
    assert bias["inside_corridor_after"] > bias["inside_corridor_before"]

    apply_bias(pts, bias)
    moving = [p for p in pts if (p.speed_mps or 0) > 10]
    radii = [math.hypot(*latlon_to_enu(p.lat, p.lon, LAT0, LON0)) for p in moving]
    assert abs(np.median(radii) - R) < 0.5


def test_manual_imagery_alignment_shifts_processed_line(tmp_path, monkeypatch):
    """Saving a track alignment re-runs its sessions with the line shifted by exactly that amount."""
    from app.api import routes
    from app.core import track_db

    tracks_dir = tmp_path / "tracks"
    tracks_dir.mkdir()
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    monkeypatch.setattr(track_db, "get_track_storage_dir", lambda: str(tracks_dir))
    monkeypatch.setattr(routes, "get_sessions_dir", lambda: str(sessions_dir))
    track_db.save_custom_track(_circle_track())

    pts = _simulate_stint()
    (sessions_dir / "stint_align").mkdir()
    import gzip as _gzip
    with _gzip.open(sessions_dir / "stint_align" / "raw.json.gz", "wt", encoding="utf-8") as gz:
        json.dump({"telemetry": [p.model_dump() for p in pts]}, gz)
    routes._reprocess_from_backup("stint_align", track_id="test_circle")

    def lap_centroid():
        d = json.loads((sessions_dir / "stint_align" / "lap_2.json").read_text(encoding="utf-8"))
        xy = np.array([latlon_to_enu(a, b, LAT0, LON0) for a, b in zip(d["latitudes"], d["longitudes"])])
        return xy.mean(axis=0)

    before = lap_centroid()
    result = routes.apply_track_alignment("test_circle", east_m=1.3, north_m=-0.7)
    assert result["reprocessed"] == ["stint_align"]
    assert result["east_m"] == pytest.approx(1.3, abs=0.01)
    assert result["north_m"] == pytest.approx(-0.7, abs=0.01)
    shift = lap_centroid() - before
    assert shift[0] == pytest.approx(1.3, abs=0.1)
    assert shift[1] == pytest.approx(-0.7, abs=0.1)
    assert routes.get_track_alignment("test_circle")["east_m"] == pytest.approx(1.3, abs=0.01)
