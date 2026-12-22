"""
Deterministic Verification Test Suite: Trajectory Accuracy & Apex Retention.
Validates:
1. Native WGS-84 datum calibration & gate placement on TKS Kaohsiung.
2. Curvature-preserving contour translation corridor clamping (anti-edge flattening).
3. 180° hairpin apex retention under ES-EKF + widened RTS smoother (±15m) + 5-point Savitzky-Golay.
4. Full re-processing integrity on authentic stint recording (stint_1792826729431):
   - Exactly 10 flying laps detected
   - Lap distance 450m - 700m
   - Physical friction circle compliance: lat_g <= 2.2G, long_g <= 2.2G
   - 100% trajectory compliance with TKS facility WGS-84 boundary [22.7410, 120.3208] to [22.7432, 120.3225]
"""

import sys
import os
import math
import json
import gzip
import numpy as np
import pytest

SERVER_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ROOT_DIR = os.path.abspath(os.path.join(SERVER_DIR, ".."))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from app.core.track_db import find_track_by_id
from app.core.spline_filter import (
    clamp_trajectory_to_corridor,
    process_lap_telemetry,
    point_in_polygon_enu,
)
from app.core.kalman_fusion import (
    run_esekf_rts_fusion,
    latlon_to_enu,
    enu_to_latlon,
)
from app.core.lap_engine import LapSlicer
from app.models.schemas import TelemetryPoint, Track, Gate


def test_tks_native_wgs84_datum_and_gates():
    track = find_track_by_id("tks_kaohsiung")
    assert track is not None, "TKS Kaohsiung track must exist in track_db"
    assert track.cal_dlat == 0.0, f"Expected native WGS-84 cal_dlat == 0.0, got {track.cal_dlat}"
    assert track.cal_dlon == 0.0, f"Expected native WGS-84 cal_dlon == 0.0, got {track.cal_dlon}"

    min_lat, max_lat = 22.7410, 22.7432
    min_lon, max_lon = 120.3208, 120.3225

    sf = track.start_finish_gate
    assert sf is not None
    assert min_lat <= sf.lat1 <= max_lat and min_lon <= sf.lon1 <= max_lon
    assert min_lat <= sf.lat2 <= max_lat and min_lon <= sf.lon2 <= max_lon

    assert len(track.sector_gates) >= 2
    for gate in track.sector_gates:
        assert min_lat <= gate.lat1 <= max_lat and min_lon <= gate.lon1 <= max_lon
        assert min_lat <= gate.lat2 <= max_lat and min_lon <= gate.lon2 <= max_lon

    assert track.driveable_polygon is not None and len(track.driveable_polygon) >= 10
    for lat, lon in track.driveable_polygon:
        assert min_lat <= lat <= max_lat
        assert min_lon <= lon <= max_lon


def test_curvature_preserving_corridor_clamping():
    track = find_track_by_id("tks_kaohsiung")
    assert track is not None
    polygon = track.driveable_polygon
    assert polygon is not None and len(polygon) > 3

    lat0, lon0 = 22.742750, 120.321750
    R_synthetic = 28.0
    angles = np.linspace(0.2 * np.pi, 0.8 * np.pi, 25)

    raw_enu_x = R_synthetic * np.cos(angles)
    raw_enu_y = R_synthetic * np.sin(angles)

    raw_lats = np.zeros(len(angles))
    raw_lons = np.zeros(len(angles))
    for i in range(len(angles)):
        raw_lats[i], raw_lons[i] = enu_to_latlon(raw_enu_x[i], raw_enu_y[i], lat0, lon0)

    poly_enu = [latlon_to_enu(p[0], p[1], polygon[0][0], polygon[0][1]) for p in polygon]
    raw_penetrations = [
        not point_in_polygon_enu(*latlon_to_enu(lat, lon, polygon[0][0], polygon[0][1]), poly_enu)
        for lat, lon in zip(raw_lats, raw_lons)
    ]
    assert any(raw_penetrations)

    clamped_lats, clamped_lons = clamp_trajectory_to_corridor(
        raw_lats, raw_lons, polygon, margin_m=0.3
    )

    clamped_x = np.zeros(len(clamped_lats))
    clamped_y = np.zeros(len(clamped_lats))
    for i in range(len(clamped_lats)):
        clamped_x[i], clamped_y[i] = latlon_to_enu(clamped_lats[i], clamped_lons[i], lat0, lon0)

    dx = (clamped_x[2:] - clamped_x[:-2]) / 2.0
    dy = (clamped_y[2:] - clamped_y[:-2]) / 2.0
    ddx = clamped_x[2:] - 2.0 * clamped_x[1:-1] + clamped_x[:-2]
    ddy = clamped_y[2:] - 2.0 * clamped_y[1:-1] + clamped_y[:-2]

    num = np.abs(dx * ddy - dy * ddx)
    den = np.power(dx**2 + dy**2, 1.5) + 1e-12
    curvatures = num / den

    mean_curvature = float(np.mean(curvatures))
    assert mean_curvature > 0.01

    radii = 1.0 / np.maximum(curvatures, 1e-6)
    median_radius = float(np.median(radii))
    assert 5.0 <= median_radius <= 50.0

    clamped_enu = [latlon_to_enu(lat, lon, polygon[0][0], polygon[0][1]) for lat, lon in zip(clamped_lats, clamped_lons)]
    for px, py in clamped_enu:
        inside = point_in_polygon_enu(px, py, poly_enu)
        if not inside:
            min_dist_to_poly = min(math.hypot(px - bx, py - by) for bx, by in poly_enu)
            assert min_dist_to_poly < 1.0


def test_hairpin_apex_retention_and_rts_smoothing():
    lat0, lon0 = 22.742000, 120.321500
    R_apex = 6.0
    v_kart = 10.0
    dt = 0.06
    pts = []
    base_ts = 1792826729000.0

    n_approach = 15
    for i in range(n_approach):
        t = i * dt
        x = -20.0 + v_kart * t
        y = 0.0
        lat, lon = enu_to_latlon(x, y, lat0, lon0)
        pts.append(TelemetryPoint(
            ts=base_ts + t * 1000.0,
            lat=lat,
            lon=lon,
            speed_mps=v_kart,
            accel_x=0.0,
            accel_y=0.0,
            gyro_z=0.0,
            bearing_deg=90.0,
            gps_acc_m=2.0,
            cn0_mean=35.0
        ))

    x_turn_start = -20.0 + v_kart * (n_approach * dt)
    arc_length = math.pi * R_apex
    turn_time = arc_length / v_kart
    n_turn = int(turn_time / dt)
    ay_ideal = (v_kart ** 2) / R_apex / 9.80665
    w_ideal = math.degrees(v_kart / R_apex)

    true_apex_x = x_turn_start + R_apex

    for i in range(n_turn):
        t = (n_approach + i) * dt
        fraction = i / (n_turn - 1)
        phi = -0.5 * math.pi + fraction * math.pi
        x = x_turn_start + R_apex * math.cos(phi)
        y = R_apex + R_apex * math.sin(phi)
        lat, lon = enu_to_latlon(x, y, lat0, lon0)

        heading_rad = phi + 0.5 * math.pi
        bearing_deg = (90.0 - math.degrees(heading_rad)) % 360.0

        pts.append(TelemetryPoint(
            ts=base_ts + t * 1000.0,
            lat=lat,
            lon=lon,
            speed_mps=v_kart,
            accel_x=0.0,
            accel_y=ay_ideal * 9.80665,
            gyro_z=w_ideal,
            bearing_deg=bearing_deg,
            gps_acc_m=2.0,
            cn0_mean=35.0
        ))

    n_exit = 15
    for i in range(n_exit):
        t = (n_approach + n_turn + i) * dt
        x = x_turn_start - v_kart * (i * dt)
        y = 2.0 * R_apex
        lat, lon = enu_to_latlon(x, y, lat0, lon0)
        pts.append(TelemetryPoint(
            ts=base_ts + t * 1000.0,
            lat=lat,
            lon=lon,
            speed_mps=v_kart,
            accel_x=0.0,
            accel_y=0.0,
            gyro_z=0.0,
            bearing_deg=270.0,
            gps_acc_m=2.0,
            cn0_mean=35.0
        ))

    fused_states = run_esekf_rts_fusion(pts)
    assert len(fused_states) == len(pts)

    fused_enu_x = [latlon_to_enu(s.lat, s.lon, lat0, lon0)[0] for s in fused_states]
    fused_max_x = max(fused_enu_x)
    apex_clip_distance = abs(fused_max_x - true_apex_x)
    assert apex_clip_distance < 0.75

    max_fused_ay = max(abs(s.ay) for s in fused_states)
    assert max_fused_ay >= 0.8


def test_reprocess_real_stint_trajectory_integrity():
    candidates = [
        os.path.abspath(os.path.join(os.path.dirname(__file__), "../../data/sessions/stint_1792826729431/raw.json.gz")),
        os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../data/sessions/stint_1792826729431/raw.json.gz")),
        os.path.abspath("data/sessions/stint_1792826729431/raw.json.gz"),
    ]
    stint_path = next((p for p in candidates if os.path.isfile(p)), None)
    assert stint_path is not None, f"Could not find stint raw.json.gz in candidates: {candidates}"

    with gzip.open(stint_path, "rt", encoding="utf-8") as gz:
        data = json.load(gz)

    raw_points_data = data.get("telemetry", []) if isinstance(data, dict) else data
    assert len(raw_points_data) > 1000

    raw_points = [TelemetryPoint(**p) for p in raw_points_data]
    track = find_track_by_id("tks_kaohsiung")
    assert track is not None

    slicer = LapSlicer(track)
    lap_summaries, lap_slices = slicer.slice_laps(raw_points)

    flying_pairs = [
        (s, pts) for s, pts in zip(lap_summaries, lap_slices)
        if not s.is_out_lap and not s.is_in_lap
    ]

    assert len(flying_pairs) == 10

    min_lat, max_lat = 22.7410, 22.7432
    min_lon, max_lon = 120.3208, 120.3225

    for lap_sum, lap_pts in flying_pairs:
        assert 450.0 <= lap_sum.distance_meters <= 700.0

        lap_detail = process_lap_telemetry(
            "stint_1792826729431", lap_sum, lap_pts, step_meters=2.0, track=track
        )

        assert len(lap_detail.latitudes) > 0
        assert len(lap_detail.longitudes) > 0

        for g in lap_detail.lat_g:
            assert abs(g) <= 2.201
        for g in lap_detail.long_g:
            assert abs(g) <= 2.201

        for lat in lap_detail.latitudes:
            assert min_lat <= lat <= max_lat
        for lon in lap_detail.longitudes:
            assert min_lon <= lon <= max_lon


def test_straightaway_acceleration_and_teleport_rejection():
    """
    Verifies that high-speed straightaway acceleration (up to 65 km/h) accepts
    genuine 1Hz GNSS fixes with Huber M-estimator variance inflation,
    while cleanly rejecting impossible multipath teleports (> 35m).
    """
    lat0, lon0 = 22.7420, 120.3215
    dt = 0.04
    steps = int(5.0 / dt)
    pts = []
    v0 = 5.0
    a_const = 2.6
    t_start = 1000.0

    for i in range(steps):
        t = i * dt
        dist = v0 * t + 0.5 * a_const * t * t
        cur_v = v0 + a_const * t
        lat, lon = enu_to_latlon(0.0, dist, lat0, lon0)
        is_gps = (i % 25 == 0)
        pts.append(TelemetryPoint(
            ts=(t_start + t) * 1000.0,
            lat=lat if is_gps else None,
            lon=lon if is_gps else None,
            speed_mps=cur_v if is_gps else None,
            bearing_deg=0.0 if is_gps else None,  # Heading North (+y in ENU)
            accel_x=0.0,
            accel_y=a_const,
            gyro_z=0.0
        ))

    # Inject a 40m impossible teleport at the final step
    lat_teleport, lon_teleport = enu_to_latlon(40.0, dist + 40.0, lat0, lon0)
    pts.append(TelemetryPoint(
        ts=(t_start + steps * dt) * 1000.0,
        lat=lat_teleport,
        lon=lon_teleport,
        speed_mps=cur_v,
        bearing_deg=0.0,
        accel_x=0.0,
        accel_y=a_const,
        gyro_z=0.0
    ))

    fused = run_esekf_rts_fusion(pts)
    assert len(fused) == len(pts)

    # Verify teleport did not corrupt lateral position
    last_enu = latlon_to_enu(fused[-1].lat, fused[-1].lon, lat0, lon0)
    assert abs(last_enu[0]) < 2.0, f"Teleport corrupted lateral state to x={last_enu[0]:.2f}m"


def test_corridor_clamping_boundary_taper_continuity():
    """
    Verifies that smooth C^1 Hermite taper across excursion boundaries
    eliminates 90-degree stair-step kinks and step discontinuities.
    """
    track = find_track_by_id("tks_kaohsiung")
    assert track is not None
    polygon = track.driveable_polygon
    assert polygon is not None

    lat0, lon0 = polygon[0]
    poly_enu = [latlon_to_enu(p[0], p[1], lat0, lon0) for p in polygon]

    # Create a smooth line with a local excursion outside the polygon
    N = 40
    xs = np.linspace(-40.0, -20.0, N)
    # Polygon north edge around y = 148m; push y from 145 up to 153 and back down
    ys = 145.0 + 8.0 * np.sin(np.pi * np.linspace(0.0, 1.0, N))
    lats = np.zeros(N)
    lons = np.zeros(N)
    for i in range(N):
        lats[i], lons[i] = enu_to_latlon(xs[i], ys[i], lat0, lon0)

    clamped_lats, clamped_lons = clamp_trajectory_to_corridor(lats, lons, polygon, margin_m=0.3)
    clamped_x = [latlon_to_enu(lat, lon, lat0, lon0)[0] for lat, lon in zip(clamped_lats, clamped_lons)]
    clamped_y = [latlon_to_enu(lat, lon, lat0, lon0)[1] for lat, lon in zip(clamped_lats, clamped_lons)]

    # 1. 100% containment inside polygon
    for px, py in zip(clamped_x, clamped_y):
        assert point_in_polygon_enu(px, py, poly_enu)

    # 2. Maximum step length between consecutive points must remain continuous (< 2.5m for ~0.5m grid)
    steps = [math.hypot(clamped_x[i+1] - clamped_x[i], clamped_y[i+1] - clamped_y[i]) for i in range(N - 1)]
    max_step = max(steps)
    assert max_step < 2.5, f"Stair-step discontinuity detected: max_step={max_step:.2f}m"


def test_tks_segment_analysis_is_self_consistent(tmp_path, monkeypatch):
    """
    Real TKS stint through the full pipeline: corners come from the speed trace, segment times
    tile every flying lap exactly, and every segment best (theoretical best) was actually driven.
    """
    from app.api import routes
    from app.core import segment_analysis

    candidates = [
        os.path.abspath(os.path.join(os.path.dirname(__file__), "../../data/sessions/stint_1792826729431/raw.json.gz")),
        os.path.abspath("data/sessions/stint_1792826729431/raw.json.gz"),
    ]
    stint_path = next((p for p in candidates if os.path.isfile(p)), None)
    assert stint_path is not None
    with gzip.open(stint_path, "rt", encoding="utf-8") as gz:
        raw_data = json.load(gz)
    points = [TelemetryPoint(**p) for p in raw_data.get("telemetry", [])]

    monkeypatch.setattr(routes, "get_sessions_dir", lambda: str(tmp_path))
    ref_dir = tmp_path / "refs"
    ref_dir.mkdir()
    monkeypatch.setattr(segment_analysis, "reference_dir", lambda: str(ref_dir))

    summary = routes.process_and_save_session(points, "tks", track_id="tks_kaohsiung")
    briefing = routes._load_briefing("tks")
    assert briefing is not None
    ref = segment_analysis.load_reference("tks_kaohsiung")
    assert len(ref.corners) == 10              # TKS layout E has 10 corners
    assert abs(ref.length_m - 590.0) < 30.0

    # Theoretical best = sum of segment bests, each one driven on some used lap
    assert briefing.theoretical_best_s == pytest.approx(sum(s.best_time_s for s in briefing.segments), abs=1e-3)
    assert briefing.theoretical_best_s <= summary.best_lap_time
    for seg in briefing.segments:
        assert seg.best_lap_num in briefing.laps_used
        assert seg.median_loss_s >= 0.0

    # Segment times add up to the gate-timed lap time on every used lap
    for lap_num in briefing.laps_used:
        detail = json.loads((tmp_path / "tks" / f"lap_{lap_num}.json").read_text(encoding="utf-8"))
        seg_sum = sum(c["segment_time_s"] for c in detail["corners"])
        assert seg_sum == pytest.approx(detail["summary"]["lap_time"], abs=0.002)
        assert detail["reference_version"] == ref.version

    assert 1 <= len(briefing.focus) <= 3
    assert "1" in briefing.laps_excluded       # warm-up lap 57s

    # A locked corner map keeps its numbering and positions when the reference is rebuilt
    assert ref.corners_locked
    routes.process_and_save_session(points, "tks", track_id="tks_kaohsiung", force_rebuild_reference=True)
    rebuilt = segment_analysis.load_reference("tks_kaohsiung")
    assert [c.corner_id for c in rebuilt.corners] == [c.corner_id for c in ref.corners]
    for a, b in zip(ref.corners, rebuilt.corners):
        assert a.direction == b.direction
        assert abs(a.s_apex_m - b.s_apex_m) <= 3.0

    # An explicitly defined corner map (here: T1+T2 merged) replaces the detection and survives rebuilds
    c = rebuilt.corners
    spec = [dict(direction=c[0].direction, s_start_m=c[0].s_start_m, s_end_m=c[1].s_end_m)] +            [dict(direction=x.direction, s_start_m=x.s_start_m, s_end_m=x.s_end_m) for x in c[2:]]
    edited = segment_analysis.define_corners(rebuilt, spec)
    assert [x.corner_id for x in edited.corners] == [f"T{i + 1}" for i in range(len(c) - 1)]
    assert edited.corners_locked
    segment_analysis.save_reference(edited)
    routes.process_and_save_session(points, "tks", track_id="tks_kaohsiung", force_rebuild_reference=True)
    after = segment_analysis.load_reference("tks_kaohsiung")
    assert len(after.corners) == len(c) - 1
    assert c[0].s_start_m - 3 <= after.corners[0].s_apex_m <= c[1].s_end_m + 3
    detail = json.loads((tmp_path / "tks" / f"lap_{briefing.laps_used[0]}.json").read_text(encoding="utf-8"))
    assert [x["corner_id"] for x in detail["corners"]] == [x.corner_id for x in after.corners]
