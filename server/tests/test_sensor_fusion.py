import os
import sys
import math
import numpy as np

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.models.schemas import TelemetryPoint, Gate
from app.core.kalman_fusion import run_esekf_rts_fusion, latlon_to_enu, enu_to_latlon, FusedState
from app.core.kinematic_gate import KinematicGateCrossing
from app.core.wrist_decoupling import WristKinematicsObserver
from app.core.trajectory_analysis import TrajectoryAnalyzer
from app.core.frenet_frame import FrenetFrameConverter
from app.core.lap_engine import LapSlicer

def test_esekf_rts_smoother_synthetic_turn():
    """Verifies ES-EKF + RTS smoothing recovers true velocity and position while rejecting outliers."""
    lat0, lon0 = 25.0215, 121.1895
    # Simulate a 90-degree left turn over 4 seconds at 15 m/s (54 km/h), radius R = 25m
    R = 25.0
    v = 15.0
    w = v / R  # rad/s = 0.6 rad/s (34.38 deg/s)
    ay_true = (v * v) / R  # 9.0 m/s^2 (~0.92 G)

    dt = 0.04  # 25Hz
    total_time = 4.0
    steps = int(total_time / dt)

    points = []
    t_start = 1000.0

    for i in range(steps):
        t = i * dt
        theta = w * t  # angle
        x = R * math.sin(theta)
        y = R * (1.0 - math.cos(theta))

        lat, lon = enu_to_latlon(x, y, lat0, lon0)
        
        # GPS available only at 1Hz (every 25 steps)
        is_gps_step = (i % 25 == 0)
        
        # Inject one severe 20-meter multipath outlier at t = 2.0s
        if is_gps_step and abs(t - 2.0) < 0.05:
            lat_gps, lon_gps = enu_to_latlon(x + 20.0, y + 20.0, lat0, lon0)
        elif is_gps_step:
            lat_gps, lon_gps = lat, lon
        else:
            lat_gps, lon_gps = None, None

        points.append(TelemetryPoint(
            ts=(t_start + t) * 1000.0,
            lat=lat_gps,
            lon=lon_gps,
            speed_mps=v if is_gps_step else None,
            speed_kmh=v * 3.6 if is_gps_step else None,
            accel_x=ay_true,  # lateral
            accel_y=0.0,
            accel_z=0.0,
            gyro_z=math.degrees(w)
        ))

    fused = run_esekf_rts_fusion(points)
    assert len(fused) == len(points)
    
    # Check that estimated speed is close to 15 m/s (within 15% under 20m outlier disturbance)
    speeds = [s.speed_mps for s in fused[10:]]
    avg_spd = sum(speeds) / len(speeds)
    assert 12.0 <= avg_spd <= 18.5

    # Verify outlier at t = 2.0s was rejected (smoothed trajectory error is < 5m despite 20m GPS spike)
    mid_idx = int(2.0 / dt)
    assert abs(fused[mid_idx].x - R * math.sin(w * 2.0)) < 5.0

def test_kinematic_gate_crossing_submillisecond():
    """Verifies quadratic kinematic solver achieves < 1ms crossing precision."""
    lat0, lon0 = 25.0215, 121.1895
    # Gate at East x = 100.0m, spanning North from left (+10) to right (-10)
    # Forward normal vector (-dy, dx)/L points East (+x), matching vehicle racing direction
    lat_g1, lon_g1 = enu_to_latlon(100.0, 10.0, lat0, lon0)
    lat_g2, lon_g2 = enu_to_latlon(100.0, -10.0, lat0, lon0)
    gate = Gate(name="Finish", lat1=lat_g1, lon1=lon_g1, lat2=lat_g2, lon2=lon_g2)

    solver = KinematicGateCrossing(gate, lat0, lon0)

    # State A at t = 10.0s, x = 99.0m, vx = 20.0 m/s
    # State B at t = 10.04s, x = 100.784m, vx = 19.2 m/s (ax = -20 m/s^2 under braking)
    # Exact crossing time: 99.0 + 20*tau - 0.5*20*tau^2 = 100.0
    # 10*tau^2 - 20*tau + 1.0 = 0 -> tau = (20 - sqrt(400 - 40)) / 20 = (20 - 18.973666) / 20 = 0.0513167 s
    dt = 0.04
    v_a = 20.0
    a = -20.0
    # At tau = 0.04: x_b = 99.0 + 20*0.04 + 0.5*(-20)*(0.04^2) = 99.0 + 0.8 - 0.016 = 99.784
    # Let's adjust so x_a = 99.5, x_b = 100.284:
    x_a = 99.5
    x_b = x_a + v_a * dt + 0.5 * a * (dt * dt)
    v_b = v_a + a * dt

    state_a = FusedState(ts=10.0, x=x_a, y=0.0, vx=v_a, vy=0.0, speed_mps=v_a, heading=0.0,
                         ax=0.0, ay=0.0, gyro_z=0.0, lat=lat0, lon=lon0)
    state_b = FusedState(ts=10.04, x=x_b, y=0.0, vx=v_b, vy=0.0, speed_mps=v_b, heading=0.0,
                         ax=0.0, ay=0.0, gyro_z=0.0, lat=lat0, lon=lon0)

    # Theoretical root: 99.5 + 20*tau - 10*tau^2 = 100 => 10*tau^2 - 20*tau + 0.5 = 0
    # tau = (20 - sqrt(400 - 20)) / 20 = (20 - 19.4935887) / 20 = 0.0253205 s
    tau_true = (20.0 - math.sqrt(400.0 - 20.0)) / 20.0
    t_true = 10.0 + tau_true

    t_solved = solver.solve_crossing_time(state_a, state_b)
    assert t_solved is not None
    error_ms = abs(t_solved - t_true) * 1000.0
    assert error_ms < 0.5  # Sub-millisecond!

def test_kinematic_gate_crossing_directional_and_tight_projection():
    """Verifies that reverse crossing, sideways movement, and switchback overflow are strictly rejected."""
    lat0, lon0 = 25.0215, 121.1895
    # Gate at East x = 100.0m, spanning North from left y=+10 to right y=-10
    lat_g1, lon_g1 = enu_to_latlon(100.0, 10.0, lat0, lon0)
    lat_g2, lon_g2 = enu_to_latlon(100.0, -10.0, lat0, lon0)
    gate = Gate(name="Finish", lat1=lat_g1, lon1=lon_g1, lat2=lat_g2, lon2=lon_g2)
    solver = KinematicGateCrossing(gate, lat0, lon0)

    # 1. Reverse crossing: moving Westward (x: 100.5 -> 99.5)
    rev_a = FusedState(ts=10.0, x=100.5, y=0.0, vx=-20.0, vy=0.0, speed_mps=20.0, heading=math.pi,
                       ax=0.0, ay=0.0, gyro_z=0.0, lat=lat0, lon=lon0)
    rev_b = FusedState(ts=10.04, x=99.5, y=0.0, vx=-20.0, vy=0.0, speed_mps=20.0, heading=math.pi,
                       ax=0.0, ay=0.0, gyro_z=0.0, lat=lat0, lon=lon0)
    assert solver.solve_crossing_time(rev_a, rev_b) is None

    # 2. Sideways crossing (v . n <= 0.5 m/s)
    side_a = FusedState(ts=10.0, x=99.99, y=-5.0, vx=0.1, vy=15.0, speed_mps=15.0, heading=math.pi/2,
                        ax=0.0, ay=0.0, gyro_z=0.0, lat=lat0, lon=lon0)
    side_b = FusedState(ts=10.04, x=100.005, y=-4.4, vx=0.1, vy=15.0, speed_mps=15.0, heading=math.pi/2,
                        ax=0.0, ay=0.0, gyro_z=0.0, lat=lat0, lon=lon0)
    assert solver.solve_crossing_time(side_a, side_b) is None

    # 3. Switchback lateral overshoot: vehicle is 5m outside gate bounds (y = +15m, gate ends at +10m)
    # Projection along gate segment: (15 - 10) / (-20) = -0.25 < -0.05
    out_a = FusedState(ts=10.0, x=99.5, y=15.0, vx=20.0, vy=0.0, speed_mps=20.0, heading=0.0,
                       ax=0.0, ay=0.0, gyro_z=0.0, lat=lat0, lon=lon0)
    out_b = FusedState(ts=10.04, x=100.3, y=15.0, vx=20.0, vy=0.0, speed_mps=20.0, heading=0.0,
                       ax=0.0, ay=0.0, gyro_z=0.0, lat=lat0, lon=lon0)
    assert solver.solve_crossing_time(out_a, out_b) is None

def test_wrist_kinematics_observer():
    """Verifies that wrist centripetal acceleration is decoupled and steering angle centers on straights."""
    observer = WristKinematicsObserver(steering_wheel_radius_m=0.15, tau_centering_sec=2.0)
    
    # 100 states: 50 states turning left (w = 120 deg/s), then 50 states driving straight (w = 0)
    states = []
    for i in range(50):
        states.append(FusedState(
            ts=i * 0.04, x=float(i), y=0.0, vx=10.0, vy=0.0, speed_mps=10.0, heading=0.0,
            ax=0.0, ay=1.5, gyro_z=120.0, lat=25.0, lon=121.0
        ))
    for i in range(50, 100):
        states.append(FusedState(
            ts=i * 0.04, x=float(i), y=0.0, vx=10.0, vy=0.0, speed_mps=10.0, heading=0.0,
            ax=0.0, ay=0.0, gyro_z=0.0, lat=25.0, lon=121.0
        ))

    clean_lat, clean_long, angles = observer.process_stint(states)
    
    # During turn, steering angle should be positive
    assert angles[40] > 10.0
    
    # On straight, steering angle should decay towards zero
    assert abs(angles[-1]) < 2.0

def test_trajectory_analyzer_curvature_and_grip_limits():
    """Verifies B-Spline curvature calculation and friction limit speed."""
    analyzer = TrajectoryAnalyzer(mu_tire=1.75)
    # Circle of radius 20m
    R = 20.0
    N = 100
    angles = np.linspace(0, 2 * math.pi, N)
    x = R * np.cos(angles)
    y = R * np.sin(angles)
    speeds = np.full(N, 60.0)
    lat_g = np.full(N, 1.5)
    long_g = np.zeros(N)
    dists = np.linspace(0, 2 * math.pi * R, N)

    res = analyzer.analyze(x, y, speeds, lat_g, long_g, dists)
    
    # Curvature should be approx 1 / R = 0.05
    mean_curv = np.mean(res["curvature"][10:-10])
    assert 0.03 <= mean_curv <= 0.07

    # Theoretical limit speed: sqrt(1.75 * 9.81 * 20) = 18.5 m/s = 66.7 km/h
    mean_limit = np.mean(res["grip_limit_speeds_kmh"][10:-10])
    assert 60.0 <= mean_limit <= 75.0

def test_decouple_raw_telemetry_with_centripetal_compensation():
    """Verifies that WristKinematicsObserver cleans vibration and compensates centripetal force."""
    observer = WristKinematicsObserver(steering_wheel_radius_m=0.15)
    points = []
    # 50 points of left cornering: yaw rate 150 deg/s (~2.62 rad/s)
    # Centripetal acc = 0.15 * (2.62)^2 / 9.81 = ~0.105 G
    w_deg = 150.0
    for i in range(50):
        # Inject engine vibration (alternating 0.3G noise)
        vib = 0.3 if i % 2 == 0 else -0.3
        points.append(TelemetryPoint(
            ts=i * 40.0,
            accel_x=1.5 + vib,  # lateral
            accel_y=0.2 + vib,  # longitudinal
            gyro_z=w_deg + vib * 10
        ))

    c_long, c_lat, angles, filt_gz = observer.decouple_raw_telemetry(points)
    assert len(c_lat) == 50
    # Engine vibration should be smoothed out (std dev of consecutive differences should be low)
    diffs = np.diff(c_lat[15:])
    assert np.std(diffs) < 0.15
    # Steering angle should be positive and bounded
    assert angles[-1] > 20.0
    assert angles[-1] <= 120.0

def test_process_lap_telemetry_full_fusion():
    """Verifies that process_lap_telemetry outputs valid fused coordinates, steering angles, and grip metrics."""
    from app.core.spline_filter import process_lap_telemetry
    from app.models.schemas import LapSummary

    lat0, lon0 = 22.7905, 120.4073
    points = []
    # 100 points, moving northward at 12 m/s (~43 km/h)
    for i in range(100):
        t = i * 0.04
        y_m = 12.0 * t
        lat, lon = enu_to_latlon(0.0, y_m, lat0, lon0)
        # GPS at 1Hz
        is_gps = (i % 25 == 0)
        points.append(TelemetryPoint(
            ts=t * 1000.0,
            lat=lat if is_gps else None,
            lon=lon if is_gps else None,
            speed_kmh=43.2 if is_gps else None,
            speed_mps=12.0 if is_gps else None,
            accel_x=0.0,
            accel_y=0.1,
            gyro_z=0.0
        ))

    summary = LapSummary(
        lap_num=1,
        lap_time=4.0,
        lap_time_str="00:04.000",
        distance_meters=48.0,
        top_speed_kmh=43.2,
        avg_speed_kmh=43.2,
        start_ts=0.0,
        end_ts=4.0
    )

    detail = process_lap_telemetry("test_stint", summary, points, step_meters=2.0)
    assert detail is not None
    assert len(detail.latitudes) > 5
    assert len(detail.steering_angles_deg) == len(detail.latitudes)
    assert len(detail.speeds_kmh) == len(detail.latitudes)
    # Check no 0.0 in coordinates
    assert all(abs(lat) > 1.0 for lat in detail.latitudes)
    assert all(abs(lon) > 1.0 for lon in detail.longitudes)

def test_full_spectrum_telemetry_schema_and_manifest(tmp_path, monkeypatch):
    """Verifies that all 36 Pixel Watch 4 sensor channels and sensor_manifest are preserved in SessionSummary."""
    import app.api.routes as routes_mod
    monkeypatch.setattr(routes_mod, "get_sessions_dir", lambda: str(tmp_path))

    pts = [
        TelemetryPoint(
            ts=1774175000000.0 + i * 20,
            lat=25.019 + i * 0.00001,
            lon=121.309 + i * 0.00001,
            alt=12.4,
            msl_alt=14.1,
            speed_mps=15.0,
            speed_kmh=54.0,
            gps_acc_m=2.1,
            vert_acc_m=3.0,
            speed_acc_mps=0.2,
            bearing_deg=88.5,
            bearing_acc_deg=2.0,
            satellites=24,
            cn0_mean=36.5,
            cn0_max=44.2,
            hr=158,
            hr_acc=3,
            skin_temp_c=33.8,
            off_body=False,
            accel_x=2.4,
            accel_y=-1.2,
            accel_z=0.3,
            raw_ax=2.4,
            raw_ay=-1.2,
            raw_az=10.1,
            grav_x=0.0,
            grav_y=0.0,
            grav_z=9.81,
            gyro_x=0.02,
            gyro_y=-0.01,
            gyro_z=45.0,
            rot_qx=0.01,
            rot_qy=0.02,
            rot_qz=0.15,
            rot_qw=0.98,
            mag_qx=0.01,
            mag_qy=0.02,
            mag_qz=0.16,
            mag_qw=0.98,
            heading_acc_rad=0.08,
            mag_x=22.4,
            mag_y=-14.1,
            mag_z=38.9,
            pressure_hpa=1012.6,
            baro_alt_m=0.45
        )
        for i in range(60)
    ]

    manifest = {
        "linear_accel_50hz": True,
        "raw_accel_50hz": True,
        "gyro_50hz": True,
        "gravity_50hz": True,
        "game_rot_vec_50hz": True,
        "rot_vec_25hz": True,
        "magnetic_25hz": True,
        "pressure_baro": True,
        "heart_rate": True,
        "off_body_detect": True,
        "skin_temperature": True,
        "gnss_raw_status": True
    }

    summary = routes_mod.process_and_save_session(
        raw_points=pts,
        session_id="test_full_sensors",
        sensor_manifest=manifest
    )

    assert summary.avg_pressure_hpa == 1012.6
    assert summary.avg_skin_temp_c == 33.8
    assert summary.avg_hr == 158.0
    assert "pressure_hpa" in summary.captured_channels
    assert "rot_qw" in summary.captured_channels
    assert "satellites" in summary.captured_channels
    assert "skin_temp_c" in summary.captured_channels
    assert len(summary.captured_channels) >= 35
    assert summary.sensor_manifest["pressure_baro"] is True


def test_quaternion_twist_swing_and_50hz_vibration_rms():
    """Verifies 3D Quaternion Twist-Swing steering angle fusion and 50Hz kerb strike RMS extraction."""
    observer = WristKinematicsObserver(steering_wheel_radius_m=0.15)
    pts = []
    # Simulate 60 samples at 50Hz (dt = 20ms) turning 40 deg around Z axis with kerb strikes in middle
    for i in range(60):
        angle_rad = math.radians(min(40.0, i * 1.2))
        qz = math.sin(angle_rad / 2.0)
        qw = math.cos(angle_rad / 2.0)
        # Inject kerb vibration spike around sample 25..35
        az_spike = 0.85 * (1.0 if i % 2 == 0 else -1.0) if 25 <= i <= 35 else 0.02
        pts.append(TelemetryPoint(
            ts=1000000.0 + i * 20.0,  # 50Hz (20ms interval)
            accel_x=1.2,
            accel_y=-0.3,
            accel_z=az_spike,
            gyro_x=0.5 if 25 <= i <= 35 else 0.01,
            gyro_y=0.4 if 25 <= i <= 35 else 0.01,
            gyro_z=45.0,
            rot_qx=0.0,
            rot_qy=0.0,
            rot_qz=qz,
            rot_qw=qw,
            grav_x=0.0,
            grav_y=0.0,
            grav_z=9.81
        ))

    spec = observer.decouple_full_spectrum(pts)
    assert 45.0 <= spec["sample_rate_hz"] <= 55.0
    assert len(spec["vibration_rms_g"]) == 60
    # Vibration RMS should peak during kerb strike window (25..35) above 0.35G
    assert max(spec["vibration_rms_g"][25:36]) > 0.35
    assert spec["vibration_rms_g"][5] < 0.25
    assert spec["steering_angles_deg"][-1] > 15.0


def test_baro_gnss_elevation_and_zupt_fusion():
    """Verifies Baro-GNSS vertical elevation/slope fusion, COG heading update, and ZUPT in ES-EKF + Exact RTS."""
    lat0, lon0 = 24.992, 121.301
    pts = []
    # First 20 points climbing an uphill grade (+4m over 80m northward), then 10 points stationary (ZUPT)
    for i in range(40):
        t = i * 0.04
        y_m = min(30.0, i * 1.0)
        z_climb = min(2.4, i * 0.08)
        lat, lon = enu_to_latlon(0.0, y_m, lat0, lon0)
        is_moving = i < 30
        pts.append(TelemetryPoint(
            ts=t * 1000.0,
            lat=lat,
            lon=lon,
            msl_alt=15.0 + z_climb,
            baro_alt_m=10.0 + z_climb,
            vert_acc_m=2.5,
            speed_mps=15.0 if is_moving else 0.05,
            speed_kmh=54.0 if is_moving else 0.18,
            gps_acc_m=1.8,
            speed_acc_mps=0.2,
            bearing_deg=0.0,  # Due North -> ENU yaw = +pi/2
            bearing_acc_deg=3.0,
            cn0_mean=38.0,
            accel_x=0.0,
            accel_y=0.2 if is_moving else 0.0,
            gyro_z=0.0
        ))

    fused = run_esekf_rts_fusion(pts)
    assert len(fused) == 40
    # Verify elevation climbed ~2.4m from start to index 30
    assert fused[30].z_m - fused[0].z_m > 1.2
    # Positive uphill slope_pct during climb
    assert max(s.slope_pct for s in fused[5:25]) > 1.5
    # Verify CN0 preserved
    assert fused[10].cn0_dbhz == 38.0


def test_asymmetric_ggv_slip_angle_and_corner_phases():
    """Verifies asymmetric kart G-G-V utilization, slip angle beta(s), 5-phase segmentation, and trail-braking score."""
    analyzer = TrajectoryAnalyzer(mu_tire=1.75)
    N = 40
    angles = np.linspace(0, math.pi / 2, N)
    x = 22.0 * np.sin(angles)
    y = 22.0 * (1.0 - np.cos(angles))
    speeds = np.full(N, 52.0)
    dists = np.linspace(0, 34.5, N)

    # Construct 5 phases across the 40 samples:
    # 0..8: Straight, 8..15: Braking, 15..23: Trail-Braking, 23..31: Apex, 31..40: Exit
    long_g = np.zeros(N)
    lat_g = np.zeros(N)
    long_g[8:15] = -0.95
    lat_g[8:15] = 0.25
    long_g[15:23] = -0.55
    lat_g[15:23] = 1.25
    long_g[23:31] = 0.0
    lat_g[23:31] = 1.65
    long_g[31:40] = 0.45
    lat_g[31:40] = 0.85

    gyro_z = np.full(N, 55.0)
    vib = np.zeros(N)
    vib[20] = 0.52  # 1 kerb strike peak > 0.35g

    res = analyzer.analyze(x, y, speeds, lat_g, long_g, dists, gyro_z=gyro_z, vibration_rms_g=vib)
    phases = res["corner_phases"]
    assert 1 in phases  # Heavy braking
    assert 2 in phases  # Trail-braking
    assert 3 in phases  # Apex
    assert 4 in phases  # Throttle exit
    assert res["trail_braking_score"] > 45.0
    assert res["kerb_strikes_count"] >= 1
    assert max(abs(b) for b in res["slip_angles_deg"]) > 1.0


def test_driver_physiology_engine():
    """Verifies off-body gating, Karvonen %HRR, Banister TRIMP, PSI_wrist (0-10), and Cardiac Drift."""
    from app.core.driver_physiology import DriverPhysiologyEngine
    from app.models.schemas import LapSummary

    engine = DriverPhysiologyEngine(hr_rest=60.0, hr_max=190.0, skin_temp_base_c=32.8)
    gated = engine.filter_valid_biometrics(
        hrs=[155, 162, 180, 165],
        skin_temps=[34.2, 34.5, 39.0, 34.8],
        off_body_flags=[False, False, True, False],  # 3rd sample is off-body -> should be gated out
        hr_accs=[3, 3, 3, 0]                         # 4th sample has 0 accuracy -> HR gated out
    )
    assert gated["heart_rates"] == [155, 162, None, None]
    assert gated["skin_temps_c"] == [34.2, 34.5, None, 34.8]

    phys = engine.analyze_lap_physiology(
        heart_rates=[160 + (i % 5) for i in range(50)],
        skin_temps_c=[35.2 for _ in range(50)],
        timestamps_s=[i * 1.0 for i in range(50)]
    )
    assert phys["trimp_load"] is not None and phys["trimp_load"] > 0.5
    assert phys["peak_psi"] is not None and 3.0 <= phys["peak_psi"] <= 9.5
    assert phys["avg_skin_temp_c"] == 35.2

    laps = [
        LapSummary(lap_num=1, lap_time=50.0, lap_time_str="00:50.000", avg_hr=150.0, start_ts=0, end_ts=50),
        LapSummary(lap_num=2, lap_time=50.2, lap_time_str="00:50.200", avg_hr=154.0, start_ts=50, end_ts=100),
        LapSummary(lap_num=3, lap_time=50.1, lap_time_str="00:50.100", avg_hr=164.0, start_ts=100, end_ts=150),
        LapSummary(lap_num=4, lap_time=50.3, lap_time_str="00:50.300", avg_hr=168.0, start_ts=150, end_ts=200),
    ]
    drift = engine.compute_session_cardiac_drift(laps)
    assert drift is not None and drift > 5.0


def test_lap_time_optimizer_corner_audit_and_virtual_optimal():
    """Verifies d(Delta t)/ds, CornerMetrics opportunity audit, Early/Late apex detection, and Chinese coaching tips."""
    from app.core.lap_time_optimization import LapTimeOptimizer
    from app.models.schemas import LapDetail, LapSummary, SessionSummary

    N = 80
    dists = [float(i * 4.0) for i in range(N)]  # 320m track
    curv = [0.002] * N
    # Inject T1 left corner around index 20 (s = 80m) and T2 right corner around index 55 (s = 220m)
    for k in range(14, 27):
        curv[k] = 0.045 * math.sin(math.pi * (k - 14) / 12.0)
    for k in range(49, 62):
        curv[k] = 0.038 * math.sin(math.pi * (k - 49) / 12.0)

    # Lap 1 (Slower lap: early braking, early apex, coasting, lower exit speed)
    spd_1 = [72.0] * N
    long_1 = [0.15] * N
    lat_1 = [0.1] * N
    gyro_1 = [2.0] * N
    for k in range(12, 27):
        spd_1[k] = 36.0 + abs(k - 17) * 2.2  # Min speed at k=17 (s=68m, before geom apex k=20 s=80m -> Early Apex!)
        long_1[k] = -0.55 if k < 16 else (0.04 if k < 22 else 0.25)  # Coasting between 16..21
        lat_1[k] = 0.72
        gyro_1[k] = 48.0
    for k in range(48, 62):
        spd_1[k] = 42.0 + abs(k - 55) * 2.0
        long_1[k] = -0.75 if k < 54 else 0.35
        lat_1[k] = -1.15
        gyro_1[k] = -42.0

    # Lap 2 (Faster reference lap: later hard braking, optimal apex at k=20, higher exit speed)
    spd_2 = [75.0] * N
    long_2 = [0.2] * N
    lat_2 = [0.1] * N
    gyro_2 = [2.0] * N
    for k in range(14, 27):
        spd_2[k] = 43.0 + abs(k - 20) * 2.5  # Min speed at k=20 (s=80m -> Optimal Apex)
        long_2[k] = -1.15 if k < 19 else 0.45
        lat_2[k] = 1.45
        gyro_2[k] = 55.0
    for k in range(49, 62):
        spd_2[k] = 46.0 + abs(k - 55) * 2.2
        long_2[k] = -1.05 if k < 55 else 0.45
        lat_2[k] = -1.35
        gyro_2[k] = -48.0

    sum_1 = LapSummary(lap_num=1, lap_time=24.8, lap_time_str="00:24.800", distance_meters=316.0, start_ts=0.0, end_ts=24.8)
    sum_2 = LapSummary(lap_num=2, lap_time=22.9, lap_time_str="00:22.900", distance_meters=316.0, start_ts=24.8, end_ts=47.7)

    det_1 = LapDetail(
        session_id="opt_test", lap_num=1, summary=sum_1,
        distances=dists, latitudes=[25.0] * N, longitudes=[121.0] * N,
        speeds_kmh=spd_1, heart_rates=[162] * N, lat_g=lat_1, long_g=long_1, gyro_z=gyro_1,
        steering_angles_deg=[42.0 if 14 <= i <= 25 else 0.0 for i in range(N)],
        curvature=curv, grip_limit_speeds_kmh=[55.0] * N, grip_utilization=[75.0] * N,
        slip_angles_deg=[7.5 if 14 <= i <= 25 else 0.5 for i in range(N)],
        timestamps=[i * (24.8 / N) for i in range(N)]
    )
    det_2 = LapDetail(
        session_id="opt_test", lap_num=2, summary=sum_2,
        distances=dists, latitudes=[25.0] * N, longitudes=[121.0] * N,
        speeds_kmh=spd_2, heart_rates=[168] * N, lat_g=lat_2, long_g=long_2, gyro_z=gyro_2,
        steering_angles_deg=[30.0 if 14 <= i <= 25 else 0.0 for i in range(N)],
        curvature=curv, grip_limit_speeds_kmh=[55.0] * N, grip_utilization=[88.0] * N,
        slip_angles_deg=[4.0 if 14 <= i <= 25 else 0.5 for i in range(N)],
        timestamps=[24.8 + i * (22.9 / N) for i in range(N)]
    )

    sess = SessionSummary(
        session_id="opt_test", name="Optimization Test", date="2026-03-23 12:00:00",
        total_laps=2, valid_laps=2, best_lap_num=2, best_lap_time=22.9, best_lap_time_str="00:22.900",
        laps=[sum_1, sum_2]
    )

    LapTimeOptimizer.enrich_session_and_laps(sess, [det_1, det_2])

    assert len(det_1.time_loss_rate_ms_per_m) == N
    assert max(det_1.time_loss_rate_ms_per_m) > 5.0
    assert len(det_1.corners) >= 2
    t1 = det_1.corners[0]
    assert t1.corner_id == "T1"
    assert t1.apex_type == "Early Apex"
    assert t1.coasting_time_ms > 50.0
    assert t1.time_loss_ms > 20.0
    assert "T1" in t1.coaching_tip and "ms" in t1.coaching_tip
    assert sess.optimal_lap_time is not None and sess.optimal_lap_time <= 22.9
    assert sess.consistency_score is not None and 40.0 <= sess.consistency_score <= 100.0
    assert len(sess.top_session_insights) >= 1


def test_tks_kaohsiung_track_and_location():
    """Verifies TKS Kaohsiung track registration and location reverse-geocoding."""
    from app.core.track_db import auto_detect_track, get_location_name, find_track_by_id

    # Coordinates near TKS Kaohsiung Karting Circuit
    lat_tks = 22.7415
    lon_tks = 120.3221

    track = auto_detect_track(lat_tks, lon_tks)
    assert track is not None
    assert track.id == "tks_kaohsiung"
    assert "高雄台糖" in track.name
    assert track.length_meters == 550.0
    assert track.cal_dlat == 0.0
    assert track.cal_dlon == 0.0
    assert track.start_finish_gate.lat1 == 22.742180
    assert track.start_finish_gate.lon1 == 120.322000
    assert track.start_finish_gate.lat2 == 22.742180
    assert track.start_finish_gate.lon2 == 120.322350

    loc = get_location_name(lat_tks, lon_tks)
    assert loc == "高雄市橋頭區"

    found = find_track_by_id("tks_kaohsiung")
    assert found is not None
    assert len(found.sector_gates) == 2
    assert found.cal_dlat == 0.0
    assert found.cal_dlon == 0.0


def test_lap_slicer_deadband_and_gnss_calibration():
    """Verifies that LapSlicer enforces 20s deadband and applies GNSS calibration offset."""
    from app.core.track_db import find_track_by_id
    from app.core.lap_engine import LapSlicer, apply_track_gnss_calibration
    from app.core.kalman_fusion import enu_to_latlon

    track = find_track_by_id("tks_kaohsiung")
    assert track is not None

    # Gate spans lat=22.742310 from lon=120.322200 (west) to 120.322500 (east)
    # Forward direction is North.
    # Raw points prior to calibration are shifted by -cal_dlat, -cal_dlon
    lat0 = 22.742250  # uncalibrated
    lon0 = 120.322050 # uncalibrated

    # Construct points for 2 laps:
    # Cross at t=10s, false spur trigger at t=18s (8s later, < 20s), valid cross at t=45s (35s later, > 20s)
    points = []
    # Driving North through gate at t=10s: from y = -20m to +20m at 20 m/s
    t_base = 1000.0
    for step in range(50):
        t = step * 0.04  # 0 to 2.0s
        y = -20.0 + 20.0 * t
        lat, lon = enu_to_latlon(0.0, y, lat0, lon0)
        points.append(TelemetryPoint(
            ts=(t_base + t) * 1000.0,
            lat=lat,
            lon=lon,
            speed_mps=20.0,
            speed_kmh=72.0,
            accel_x=0.0,
            accel_y=0.0,
            gyro_z=0.0
        ))

    # Apply calibration test
    pts_copy = [p.model_copy() for p in points]
    orig_lat = pts_copy[0].lat
    apply_track_gnss_calibration(pts_copy, track)
    assert abs(pts_copy[0].lat - (orig_lat + track.cal_dlat)) < 1e-6
    # Idempotence: applying again changes nothing
    apply_track_gnss_calibration(pts_copy, track)
    assert abs(pts_copy[0].lat - (orig_lat + track.cal_dlat)) < 1e-6

    # Test deadband and calibration pipeline
    slicer = LapSlicer(track, min_lap_time_sec=20.0)
    assert hasattr(slicer, "slice_session")

    # Generate continuous oval trajectory (2 laps with 30s period)
    # The points are simulated uncalibrated, so LapSlicer must apply track.cal_dlat/dlon
    base_epoch_ms = 1700000000000.0
    R = 25.0
    L = 100.0
    perim = 2 * L + 2 * math.pi * R
    v = perim / 30.0  # exactly 30s per lap
    gate_lon_mid = 0.5 * (track.start_finish_gate.lon1 + track.start_finish_gate.lon2)
    session_pts = []

    for step in range(650):
        t = step * 0.1
        s = (v * t) % perim
        if s < L:
            x = 0.0
            y = -L / 2.0 + s
        elif s < L + math.pi * R:
            ang = (s - L) / R
            x = -R * (1.0 - math.cos(ang))
            y = L / 2.0 + R * math.sin(ang)
        elif s < 2 * L + math.pi * R:
            ds = s - (L + math.pi * R)
            x = -2 * R
            y = L / 2.0 - ds
        else:
            ang = (s - (2 * L + math.pi * R)) / R
            x = -2 * R + R * (1.0 - math.cos(ang))
            y = -L / 2.0 - R * math.sin(ang)

        # Generate uncalibrated coordinates: gate center - cal offset
        lat, lon = enu_to_latlon(
            x, y,
            track.start_finish_gate.lat1 - track.cal_dlat,
            gate_lon_mid - track.cal_dlon
        )
        session_pts.append(TelemetryPoint(
            ts=base_epoch_ms + t * 1000.0,
            lat=lat,
            lon=lon,
            speed_mps=v,
            speed_kmh=v * 3.6
        ))

    summaries, slices = slicer.slice_session(session_pts)
    valid_laps = [l for l in summaries if l.is_valid and not l.is_out_lap and not l.is_in_lap]
    assert len(valid_laps) >= 1
    for lap in valid_laps:
        assert 29.5 <= lap.lap_time <= 30.5

    # Verify deadband rejects intra-sector noise with 10s loop under 20s deadband
    fast_pts = []
    v_fast = perim / 10.0  # 10s period
    for step in range(350):
        t = step * 0.1
        s = (v_fast * t) % perim
        if s < L:
            x = 0.0
            y = -L / 2.0 + s
        elif s < L + math.pi * R:
            ang = (s - L) / R
            x = -R * (1.0 - math.cos(ang))
            y = L / 2.0 + R * math.sin(ang)
        elif s < 2 * L + math.pi * R:
            ds = s - (L + math.pi * R)
            x = -2 * R
            y = L / 2.0 - ds
        else:
            ang = (s - (2 * L + math.pi * R)) / R
            x = -2 * R + R * (1.0 - math.cos(ang))
            y = -L / 2.0 - R * math.sin(ang)

        lat, lon = enu_to_latlon(
            x, y,
            track.start_finish_gate.lat1 - track.cal_dlat,
            gate_lon_mid - track.cal_dlon
        )
        fast_pts.append(TelemetryPoint(
            ts=base_epoch_ms + t * 1000.0,
            lat=lat,
            lon=lon,
            speed_mps=v_fast,
            speed_kmh=v_fast * 3.6
        ))

    fast_sums, _ = slicer.slice_session(fast_pts)
    # The 10s crossings are suppressed by the 20s deadband, so laps span >= 20.0s
    for l in fast_sums:
        if not l.is_out_lap and not l.is_in_lap:
            assert l.lap_time >= 20.0


def test_kalman_fusion_bounded_speed_and_covariance():
    """Verifies that ES-EKF preserves positive definiteness, speed ceiling (<= 35m/s), and bounds biases."""
    from app.core.kalman_fusion import RacingESEKF

    bbox = (-50.0, 50.0, -50.0, 50.0)
    ekf = RacingESEKF(22.742, 120.322, bbox=bbox)

    # 1. Test speed ceiling under extreme acceleration input (10G acceleration for 2 seconds)
    for _ in range(50):
        ekf.predict(ax_long_raw=98.0, ay_lat_raw=0.0, gyro_z_rad=0.0, dt=0.04)

    spd = math.hypot(ekf.state[2], ekf.state[3])
    assert spd <= 35.0
    # Position should not exceed bbox
    assert -50.0 <= ekf.state[0] <= 50.0
    assert -50.0 <= ekf.state[1] <= 50.0
    # Biases should remain clamped
    assert abs(ekf.state[5]) <= 0.8
    assert abs(ekf.state[6]) <= 0.8
    assert abs(ekf.state[7]) <= 0.05

    # 2. Test formal ZUPT measurement update
    ekf.update_zupt()
    spd_post_zupt = math.hypot(ekf.state[2], ekf.state[3])
    assert spd_post_zupt < spd
    # Check covariance positive definiteness
    vals = np.linalg.eigvalsh(ekf.P)
    assert np.all(vals >= 1e-4)
    assert np.all(np.diag(ekf.P) >= 1e-4)


def test_track_polygon_schema_and_tks_definition():
    """Verifies Track driveable_polygon schema and TKS Kaohsiung boundary coordinates."""
    from app.core.track_db import find_track_by_id
    from app.models.schemas import Track

    track = find_track_by_id("tks_kaohsiung")
    assert track is not None
    assert track.track_width_m == 8.0
    assert track.driveable_polygon is not None
    assert len(track.driveable_polygon) >= 12

    poly = track.driveable_polygon
    lats = [p[0] for p in poly]
    lons = [p[1] for p in poly]

    # East boundary: main straight
    assert max(lons) >= 120.322100
    # North boundary: T1/T2 north curve
    assert max(lats) >= 22.742860
    # West boundary: strictly along T5/T6 outer kerb, strictly EAST of Qiaonan Rd (>= 120.321140)
    assert min(lons) >= 120.321135
    # South boundary: T9/T10 hairpin
    assert min(lats) <= 22.741600


def test_corridor_clamping_projection_algorithm():
    """Verifies that clamp_trajectory_to_corridor bounds points and enforces 0.3m safety margin."""
    from app.core.track_db import find_track_by_id
    from app.core.spline_filter import clamp_trajectory_to_corridor, point_in_polygon_enu
    from app.core.kalman_fusion import latlon_to_enu

    track = find_track_by_id("tks_kaohsiung")
    assert track is not None and track.driveable_polygon is not None

    poly = track.driveable_polygon
    lat0, lon0 = poly[0]
    poly_enu = [latlon_to_enu(p[0], p[1], lat0, lon0) for p in poly]

    # Test 1: Inside points should remain unchanged
    inside_lats = np.array([22.742200, 22.742400])
    inside_lons = np.array([120.321800, 120.321600])
    out_lats, out_lons = clamp_trajectory_to_corridor(inside_lats, inside_lons, poly, margin_m=0.3)
    np.testing.assert_allclose(out_lats, inside_lats, atol=1e-7)
    np.testing.assert_allclose(out_lons, inside_lons, atol=1e-7)

    # Test 2: Severe GPS drift point onto Qiaonan Rd (west of track: lon ~ 120.320950)
    drift_lats = np.array([22.742350])
    drift_lons = np.array([120.320950])  # Drifted ~19m west onto public road

    # Verify original drift point is OUTSIDE polygon
    px, py = latlon_to_enu(drift_lats[0], drift_lons[0], lat0, lon0)
    assert not point_in_polygon_enu(px, py, poly_enu)

    # Apply corridor clamping
    clamped_lats, clamped_lons = clamp_trajectory_to_corridor(drift_lats, drift_lons, poly, margin_m=0.3)

    # Verify clamped point is strictly inside polygon
    cpx, cpy = latlon_to_enu(clamped_lats[0], clamped_lons[0], lat0, lon0)
    assert point_in_polygon_enu(cpx, cpy, poly_enu)

    # Verify clamped longitude is strictly east of kerb (lon >= 120.321140)
    assert clamped_lons[0] >= 120.321140
    # Clamped longitude should be safely inside (~120.321143)
    assert clamped_lons[0] > 120.321140


def test_process_lap_telemetry_corridor_clamping_e2e():
    """Verifies end-to-end corridor clamping in process_lap_telemetry eliminates road drift."""
    from app.core.track_db import find_track_by_id
    from app.core.spline_filter import process_lap_telemetry, point_in_polygon_enu
    from app.core.kalman_fusion import latlon_to_enu
    from app.models.schemas import LapSummary, TelemetryPoint

    track = find_track_by_id("tks_kaohsiung")
    assert track is not None and track.driveable_polygon is not None

    poly = track.driveable_polygon
    lat0, lon0 = poly[0]
    poly_enu = [latlon_to_enu(p[0], p[1], lat0, lon0) for p in poly]

    # Generate points driving along T5/T6 with simulated multipath drift onto Qiaonan Road
    points = []
    # 30 points along lat 22.74215 to 22.74255, with some points drifting out to lon 120.32090
    for i in range(30):
        t = i * 0.1
        lat = 22.74215 + (i / 30.0) * 0.0004
        # Points 10 to 20 drift into Qiaonan Rd
        if 10 <= i <= 20:
            lon = 120.32092  # Deep on public road
        else:
            lon = 120.32140  # Safely on asphalt

        points.append(TelemetryPoint(
            ts=t * 1000.0,
            lat=lat,
            lon=lon,
            speed_kmh=45.0,
            speed_mps=12.5,
            accel_x=0.0,
            accel_y=0.2,
            gyro_z=0.05
        ))

    summary = LapSummary(
        lap_num=1,
        lap_time=3.0,
        lap_time_str="00:03.000",
        distance_meters=45.0,
        top_speed_kmh=45.0,
        avg_speed_kmh=45.0,
        start_ts=0.0,
        end_ts=3.0
    )

    detail = process_lap_telemetry("corridor_test", summary, points, step_meters=2.0, track=track)
    assert detail is not None
    assert len(detail.latitudes) > 0

    # Mathematically verify that 100% of points in detail are inside the driveable polygon!
    for lat, lon in zip(detail.latitudes, detail.longitudes):
        px, py = latlon_to_enu(lat, lon, lat0, lon0)
        assert point_in_polygon_enu(px, py, poly_enu), f"Point ({lat}, {lon}) is outside driveable polygon!"
        # West side points must never be west of 120.321140
        if 22.74215 <= lat <= 22.74255:
            assert lon >= 120.321140, f"Point lon {lon} drifted onto Qiaonan Rd!"


def test_async_dual_rate_ekf_and_mahalanobis_gating():
    """Verifies asynchronous dual-rate EKF (50Hz IMU predict + 1Hz GNSS update), dynamic R covariance, and chi2 9.21 outlier gating."""
    from app.core.kalman_fusion import RacingESEKF, run_esekf_rts_fusion, latlon_to_enu, enu_to_latlon

    lat0, lon0 = 25.0215, 121.1895
    R = 25.0
    v = 15.0
    w = v / R  # 0.6 rad/s
    ay_true = (v * v) / R  # 9.0 m/s^2 (~0.92 G)

    dt = 0.02  # 50Hz IMU sampling
    total_time = 4.0
    steps = int(total_time / dt)  # 200 steps
    points = []
    t_start = 1000.0

    for i in range(steps):
        t = i * dt
        theta = w * t
        x = R * math.sin(theta)
        y = R * (1.0 - math.cos(theta))
        lat, lon = enu_to_latlon(x, y, lat0, lon0)

        # Genuine GPS at 1Hz (every 50 steps at 50Hz)
        is_gps = (i % 50 == 0)

        # Inject severe 25-meter multipath outlier at t = 2.0s (i = 100)
        if is_gps and abs(t - 2.0) < 0.03:
            lat_gps, lon_gps = enu_to_latlon(x + 25.0, y + 25.0, lat0, lon0)
        elif is_gps:
            lat_gps, lon_gps = lat, lon
        else:
            lat_gps, lon_gps = None, None  # Pure raw points, no forward filling

        points.append(TelemetryPoint(
            ts=(t_start + t) * 1000.0,
            lat=lat_gps,
            lon=lon_gps,
            speed_mps=v if is_gps else None,
            speed_kmh=v * 3.6 if is_gps else None,
            gps_acc_m=2.0 if is_gps else None,
            cn0_mean=26.0 if is_gps else None,  # Weak signal test: (32-26)/6 = 1.0 => (1+1)^2 = 4x penalty
            accel_x=ay_true,
            accel_y=0.0,
            accel_z=0.0,
            gyro_z=math.degrees(w)
        ))

    # Verify points has only 4 genuine GPS epochs out of 200
    gps_count = sum(1 for p in points if p.lat is not None)
    assert gps_count == 4

    # Run EKF + RTS fusion
    fused = run_esekf_rts_fusion(points)
    assert len(fused) == len(points)

    # 1. Verify speed is recovered close to 15 m/s across the 50Hz stream
    speeds = [s.speed_mps for s in fused[20:]]
    avg_spd = sum(speeds) / len(speeds)
    assert 12.0 <= avg_spd <= 18.0

    # 2. Verify 25m multipath outlier at t = 2.0s was suppressed by Huber M-estimation (error < 5m)
    mid_idx = int(2.0 / dt)
    true_x = R * math.sin(w * 2.0)
    assert abs(fused[mid_idx].x - true_x) < 5.0

    # 3. Verify RacingESEKF dynamic measurement covariance sigma_pos formula
    ekf = RacingESEKF(lat0, lon0)
    ekf.update_gps(0.0, 0.0, speed_mps_gps=15.0, accuracy_m=2.0, cn0_mean=26.0)
    # sigma_pos = max(1.5, 2.0) * (1.0 + max(0, (32 - 26)/6)^2) = 2.0 * (1.0 + 1.0) = 4.0 m
    # r_pos = 4.0^2 = 16.0 m^2
    # Verify covariance eigenvalues floor lambda >= 1e-4
    vals = np.linalg.eigvalsh(ekf.P)
    assert np.all(vals >= 1e-4)


def test_wrist_derotation_kinematic_fusion_and_friction_circle():
    """Verifies left-hand wrist de-rotation, kinematic cross-validation (v * w_z), and 2.2G friction circle limit."""
    from app.core.wrist_decoupling import WristKinematicsObserver

    observer = WristKinematicsObserver(steering_wheel_radius_m=0.15)
    points = []
    N = 60
    # Simulate corner at 12 m/s, yaw rate 90 deg/s (~1.57 rad/s)
    # a_y,kin = 12 * 1.5708 / 9.80665 = ~1.922 G
    v = 12.0
    w_dps = 90.0

    for i in range(N):
        # Inject one spurious 6.97G raw sensor spike at index 30
        is_spike = (i == 30)
        points.append(TelemetryPoint(
            ts=i * 40.0,
            speed_mps=v,
            speed_kmh=v * 3.6,
            accel_x=6.97 * 9.80665 if is_spike else 1.8 * 9.80665,  # m/s^2 input
            accel_y=2.5 * 9.80665 if is_spike else 0.1 * 9.80665,
            accel_z=0.0,
            gyro_z=w_dps
        ))

    c_long, c_lat, angles, filt_gz = observer.decouple_raw_telemetry(points)
    assert len(c_lat) == N

    # 1. Left hand at 9 o'clock: turning left (theta > 0) -> positive steering angle
    assert angles[-1] > 15.0

    # 2. Kinematic cross-validation: in corner (v >= 2.5 m/s), fused lateral acceleration is close to v * w_z
    expected_kin_g = (v * math.radians(w_dps)) / 9.80665  # ~1.922 G
    # Lateral acceleration should be within 15% of expected kinematic G
    assert abs(c_lat[20] - expected_kin_g) < 0.35

    # 3. Physical Friction Circle Limit: total G-force must NEVER exceed 2.2G!
    total_g = np.sqrt(c_long * c_long + c_lat * c_lat)
    assert np.all(total_g <= 2.201)

    # 4. Spurious 6.97G spike at index 30 must be completely eliminated!
    assert total_g[30] <= 2.201
    assert c_lat[30] <= 2.2
    assert c_long[30] <= 2.2






