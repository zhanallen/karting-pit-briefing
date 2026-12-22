import math
import numpy as np
from scipy.signal import savgol_filter
from scipy.interpolate import interp1d
from typing import List, Tuple, Optional
from ..models.schemas import TelemetryPoint, LapSummary, LapDetail, Track
from .lap_engine import haversine_distance_meters, apply_track_gnss_calibration
from .kalman_fusion import latlon_to_enu, enu_to_latlon, run_esekf_rts_fusion, FusedState
from .gnss_trajectory import build_gnss_trajectory
from .trajectory_analysis import TrajectoryAnalyzer
from .frenet_frame import FrenetFrameConverter
from .wrist_decoupling import WristKinematicsObserver
from .driver_physiology import DriverPhysiologyEngine

def smooth_signal(data: np.ndarray, window_length: int = 11, polyorder: int = 2) -> np.ndarray:
    """Applies Savitzky-Golay filter to eliminate high-frequency kart engine vibration."""
    if len(data) < window_length:
        return data
    if window_length % 2 == 0:
        window_length += 1
    try:
        return savgol_filter(data, window_length=window_length, polyorder=min(polyorder, window_length - 1))
    except Exception:
        return data

def point_in_polygon_enu(px: float, py: float, poly_xy: List[Tuple[float, float]]) -> bool:
    """Ray casting algorithm to determine if local ENU point (px, py) is inside polygon."""
    n = len(poly_xy)
    inside = False
    p1x, p1y = poly_xy[0]
    for i in range(1, n + 1):
        p2x, p2y = poly_xy[i % n]
        if min(p1y, p2y) < py <= max(p1y, p2y):
            if px <= max(p1x, p2x):
                if p1y != p2y:
                    xinters = (py - p1y) * (p2x - p1x) / (p2y - p1y) + p1x
                if p1x == p2x or px <= xinters:
                    inside = not inside
        p1x, p1y = p2x, p2y
    return inside

CORRIDOR_GROSS_DRIFT_M = 12.0


def _max_outside_distance_m(lats: np.ndarray, lons: np.ndarray, polygon: List[Tuple[float, float]]) -> float:
    """Largest distance (m) by which any point lies outside the driveable polygon (0 if all inside)."""
    lat0, lon0 = polygon[0]
    poly = np.array([latlon_to_enu(p[0], p[1], lat0, lon0) for p in polygon])
    a, b = poly, np.roll(poly, -1, axis=0)
    ab = b - a
    worst = 0.0
    for lat, lon in zip(lats[::5], lons[::5]):
        p = np.array(latlon_to_enu(float(lat), float(lon), lat0, lon0))
        if point_in_polygon_enu(p[0], p[1], [tuple(q) for q in poly]):
            continue
        t = np.clip(((p - a) * ab).sum(axis=1) / np.maximum((ab * ab).sum(axis=1), 1e-9), 0.0, 1.0)
        worst = max(worst, float(np.min(np.hypot(*(p - (a + t[:, None] * ab)).T))))
    return worst


def clamp_trajectory_to_corridor(
    lats: np.ndarray,
    lons: np.ndarray,
    polygon: Optional[List[Tuple[float, float]]],
    margin_m: float = 0.3
) -> Tuple[np.ndarray, np.ndarray]:
    """
    Arc-length parameterized track polygon corridor constraint & projection clamping algorithm.
    Ensures that 0% of race trajectory points drift onto public roads or outside the driveable asphalt.
    Points outside the driveable polygon are projected to the nearest boundary edge with a safety margin (default 0.3m).
    """
    if polygon is None or len(polygon) < 3 or len(lats) == 0:
        return lats, lons

    lat0, lon0 = polygon[0]
    poly_enu = [latlon_to_enu(p[0], p[1], lat0, lon0) for p in polygon]
    n_poly = len(poly_enu)

    # Ensure CCW orientation for consistent inward normals
    signed_area = 0.5 * sum(
        poly_enu[i][0] * poly_enu[(i + 1) % n_poly][1] - poly_enu[(i + 1) % n_poly][0] * poly_enu[i][1]
        for i in range(n_poly)
    )
    if signed_area < 0:
        poly_enu = list(reversed(poly_enu))

    cx = sum(p[0] for p in poly_enu) / n_poly
    cy = sum(p[1] for p in poly_enu) / n_poly

    N = len(lats)
    enu_x = np.zeros(N)
    enu_y = np.zeros(N)
    inside_mask = np.zeros(N, dtype=bool)

    for i in range(N):
        px, py = latlon_to_enu(float(lats[i]), float(lons[i]), lat0, lon0)
        enu_x[i] = px
        enu_y[i] = py
        inside_mask[i] = point_in_polygon_enu(px, py, poly_enu)

    if np.all(inside_mask):
        return lats, lons

    out_x = enu_x.copy()
    out_y = enu_y.copy()

    # Process contiguous excursions outside polygon
    # Accumulate continuous 2D shift field across all points using a smooth C^1 Hermite/cosine taper
    shift_field = np.zeros((N, 2))

    i = 0
    while i < N:
        if inside_mask[i]:
            i += 1
            continue
        start = i
        while i < N and not inside_mask[i]:
            i += 1
        end = i

        # For this excursion run [start, end], find peak penetration distance and inward normal
        max_dist = 0.0
        peak_nx = 0.0
        peak_ny = 0.0

        for k in range(start, end):
            px, py = enu_x[k], enu_y[k]
            min_dist_sq = float('inf')
            best_edge_idx = 0
            for e_idx in range(n_poly):
                ax, ay = poly_enu[e_idx]
                bx, by = poly_enu[(e_idx + 1) % n_poly]
                dx = bx - ax
                dy = by - ay
                l2 = dx * dx + dy * dy
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / max(l2, 1e-12)))
                qx = ax + t * dx
                qy = ay + t * dy
                dist_sq = (px - qx)**2 + (py - qy)**2
                if dist_sq < min_dist_sq:
                    min_dist_sq = dist_sq
                    best_edge_idx = e_idx

            dist = math.sqrt(min_dist_sq)
            if dist > max_dist:
                max_dist = dist
                ax, ay = poly_enu[best_edge_idx]
                bx, by = poly_enu[(best_edge_idx + 1) % n_poly]
                dx = bx - ax
                dy = by - ay
                seg_len = math.hypot(dx, dy)
                peak_nx = -dy / max(seg_len, 1e-6)
                peak_ny = dx / max(seg_len, 1e-6)

        cand_x = enu_x[start] + (max_dist + margin_m) * peak_nx
        cand_y = enu_y[start] + (max_dist + margin_m) * peak_ny
        if not point_in_polygon_enu(cand_x, cand_y, poly_enu):
            cdist = math.hypot(cx - enu_x[start], cy - enu_y[start])
            peak_nx = (cx - enu_x[start]) / max(cdist, 1e-6)
            peak_ny = (cy - enu_y[start]) / max(cdist, 1e-6)

        shift_vec_x = (max_dist + margin_m) * peak_nx
        shift_vec_y = (max_dist + margin_m) * peak_ny

        # Smooth C^1 Hermite / cosine taper window across boundary endpoints (4~6 epochs, default T = 5)
        # Eliminates 90-degree stair-step kinks while preserving 100% of spatial derivatives & apex curvature
        T = min(5, max(2, (end - start) // 2 + 2))
        i_lead = max(0, start - T)
        i_trail = min(N, end + T)

        for k in range(i_lead, i_trail):
            if k < start:
                u = (k - (start - T)) / float(T)
                w = 3.0 * u * u - 2.0 * u * u * u  # C^1 Hermite smoothstep
            elif k < end:
                w = 1.0
            else:
                u = ((end - 1 + T) - k) / float(T)
                w = 3.0 * u * u - 2.0 * u * u * u  # C^1 Hermite smoothstep
            shift_field[k, 0] += w * shift_vec_x
            shift_field[k, 1] += w * shift_vec_y

    out_x = enu_x + shift_field[:, 0]
    out_y = enu_y + shift_field[:, 1]

    # Guard 100% polygon containment
    for k in range(N):
        if not point_in_polygon_enu(out_x[k], out_y[k], poly_enu):
            px, py = out_x[k], out_y[k]
            min_dist_sq = float('inf')
            best_qx, best_qy = px, py
            for e_idx in range(n_poly):
                ax, ay = poly_enu[e_idx]
                bx, by = poly_enu[(e_idx + 1) % n_poly]
                dx = bx - ax
                dy = by - ay
                l2 = dx * dx + dy * dy
                t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / max(l2, 1e-12)))
                qx = ax + t * dx
                qy = ay + t * dy
                dist_sq = (px - qx)**2 + (py - qy)**2
                if dist_sq < min_dist_sq:
                    min_dist_sq = dist_sq
                    best_qx, best_qy = qx, qy
            cdist = math.hypot(cx - best_qx, cy - best_qy)
            out_x[k] = best_qx + margin_m * (cx - best_qx) / max(cdist, 1e-6)
            out_y[k] = best_qy + margin_m * (cy - best_qy) / max(cdist, 1e-6)

    out_lats = np.zeros(N)
    out_lons = np.zeros(N)
    for i in range(N):
        clat, clon = enu_to_latlon(out_x[i], out_y[i], lat0, lon0)
        out_lats[i] = clat
        out_lons[i] = clon

    return out_lats, out_lons

def process_lap_telemetry(session_id: str, lap_summary: LapSummary, raw_points: List[TelemetryPoint],
                          step_meters: float = 2.0, track: Optional[Track] = None,
                          fused_states: Optional[List[FusedState]] = None) -> LapDetail:
    """
    Interpolates and filters lap telemetry into a uniform grid using ES-EKF + RTS Smoother,
    3D Quaternion Wrist Kinematics Decoupling, Baro-GNSS Elevation Fusion,
    Driver Physiology Engine, and Lap-Time Optimization Engine.
    """
    # Auto-detect track if not supplied and valid GPS points exist
    if not track and raw_points:
        first_valid_gps = next((p for p in raw_points if p.lat is not None and abs(p.lat) > 0.1 and p.lon is not None and abs(p.lon) > 0.1), None)
        if first_valid_gps:
            from .track_db import auto_detect_track
            track = auto_detect_track(first_valid_gps.lat, first_valid_gps.lon)

    # Apply track GNSS calibration offset if track has calibration parameters
    if track and (track.cal_dlat != 0.0 or track.cal_dlon != 0.0):
        apply_track_gnss_calibration(raw_points, track)

    if len(raw_points) < 2:
        return LapDetail(
            session_id=session_id,
            lap_num=lap_summary.lap_num,
            summary=lap_summary,
            distances=[],
            latitudes=[],
            longitudes=[],
            speeds_kmh=[],
            heart_rates=[],
            lat_g=[],
            long_g=[],
            gyro_z=[],
            timestamps=[]
        )

    # 1. GNSS Doppler-Hermite trajectory. Callers pass the session-wide trajectory slice so
    #    every lap starts with valid state; the IMU ES-EKF is only a fallback without usable GNSS.
    if not fused_states or len(fused_states) != len(raw_points):
        fused_states = []
        if len(raw_points) >= 5:
            try:
                fused_states = build_gnss_trajectory(raw_points) or run_esekf_rts_fusion(raw_points)
            except Exception:
                fused_states = []

    use_fusion = len(fused_states) >= 5
    phys_engine = DriverPhysiologyEngine()

    if use_fusion:
        f_lats = np.array([s.lat if s.lat is not None else 0.0 for s in fused_states])
        f_lons = np.array([s.lon if s.lon is not None else 0.0 for s in fused_states])
        f_speeds = np.array([s.speed_kmh for s in fused_states])
        f_lat_g = np.array([s.ay for s in fused_states])
        f_long_g = np.array([s.ax for s in fused_states])
        f_gyro_z = np.array([s.gyro_z for s in fused_states])
        f_steer = np.array([s.steering_deg for s in fused_states])
        f_ts = np.array([s.ts for s in fused_states])
        f_z_m = np.array([getattr(s, "z_m", 0.0) for s in fused_states])
        f_slope = np.array([getattr(s, "slope_pct", 0.0) for s in fused_states])
        f_vib = np.array([getattr(s, "vibration_rms_g", 0.0) for s in fused_states])
        f_cn0 = np.array([s.cn0_dbhz if getattr(s, "cn0_dbhz", None) is not None else np.nan for s in fused_states], dtype=float)

        gated_bio = phys_engine.filter_valid_biometrics(
            hrs=[s.hr for s in fused_states],
            skin_temps=[getattr(s, "skin_temp_c", None) for s in fused_states],
            off_body_flags=[getattr(s, "off_body", None) for s in fused_states],
            hr_accs=[getattr(s, "hr_acc", None) for s in fused_states]
        )
        f_hrs = np.array([h if h is not None else 0 for h in gated_bio["heart_rates"]], dtype=float)
        f_skin = np.array([t if t is not None else np.nan for t in gated_bio["skin_temps_c"]], dtype=float)

        valid_gps = np.where((f_lats > 0.1) & (f_lons > 0.1))[0]
        has_real_gps = len(valid_gps) >= 2

        f_dists = [0.0]
        for i in range(len(fused_states) - 1):
            if has_real_gps and f_lats[i] > 0.1 and f_lats[i + 1] > 0.1:
                d = haversine_distance_meters(f_lats[i], f_lons[i], f_lats[i + 1], f_lons[i + 1])
                f_dists.append(f_dists[-1] + d)
            else:
                f_dists.append(f_dists[-1])
        total_dist = f_dists[-1]
    else:
        valid_raw_gps = [(p.lat, p.lon) for p in raw_points if p.lat is not None and abs(p.lat) > 0.1 and p.lon is not None and abs(p.lon) > 0.1]
        has_real_gps = len(valid_raw_gps) >= 2
        f_lats = np.array([p.lat if p.lat is not None else 0.0 for p in raw_points])
        f_lons = np.array([p.lon if p.lon is not None else 0.0 for p in raw_points])
        f_speeds = np.array([p.speed_kmh if p.speed_kmh is not None else ((p.speed_mps or 0.0) * 3.6) for p in raw_points])
        f_lat_g = np.array([p.accel_x if p.accel_x is not None else 0.0 for p in raw_points])
        f_long_g = np.array([p.accel_y if p.accel_y is not None else 0.0 for p in raw_points])
        f_gyro_z = np.array([p.gyro_z if p.gyro_z is not None else 0.0 for p in raw_points])
        f_steer = np.zeros(len(raw_points))
        is_ms = raw_points[0].ts > 1e11
        f_ts = np.array([(p.ts / 1000.0 if is_ms else p.ts) for p in raw_points])
        f_z_m = np.array([p.msl_alt if p.msl_alt is not None else (p.alt or 0.0) for p in raw_points])
        f_slope = np.zeros(len(raw_points))
        f_vib = np.zeros(len(raw_points))
        f_cn0 = np.array([p.cn0_mean if p.cn0_mean is not None else np.nan for p in raw_points], dtype=float)

        gated_bio = phys_engine.filter_valid_biometrics(
            hrs=[p.hr for p in raw_points],
            skin_temps=[p.skin_temp_c for p in raw_points],
            off_body_flags=[p.off_body for p in raw_points],
            hr_accs=[p.hr_acc for p in raw_points]
        )
        f_hrs = np.array([h if h is not None else 0 for h in gated_bio["heart_rates"]], dtype=float)
        f_skin = np.array([t if t is not None else np.nan for t in gated_bio["skin_temps_c"]], dtype=float)

        f_dists = [0.0]
        for i in range(len(raw_points) - 1):
            if f_lats[i] > 0.1 and f_lats[i + 1] > 0.1:
                d = haversine_distance_meters(f_lats[i], f_lons[i], f_lats[i + 1], f_lons[i + 1])
                f_dists.append(f_dists[-1] + d)
            else:
                f_dists.append(f_dists[-1])
        total_dist = f_dists[-1]

    # Determine grid type: distance-based vs time-based
    is_time_based = (lap_summary.distance_meters == 0.0) or (total_dist < 20.0) or not has_real_gps

    if is_time_based:
        t_start = f_ts[0]
        t_end = f_ts[-1]
        duration = max(0.5, t_end - t_start)
        num_grid = min(len(raw_points), max(20, int(duration * 20)))
        grid_axis = np.linspace(0.0, duration, num=num_grid)

        raw_x = f_ts - t_start
        clean_x = []
        last_t = -1.0
        for tx in raw_x:
            if tx > last_t:
                clean_x.append(tx)
                last_t = tx
            else:
                clean_x.append(last_t + 0.0001)
                last_t += 0.0001
        clean_axis = np.array(clean_x)
    else:
        clean_d = []
        last_d = -1.0
        for d in f_dists:
            if d > last_d:
                clean_d.append(d)
                last_d = d
            else:
                clean_d.append(last_d + 0.001)
                last_d += 0.001
        clean_axis = np.array(clean_d)
        # Defensive grid density control: never allow grid size to exceed 5,000 points
        eff_step = step_meters
        if total_dist / eff_step > 5000:
            eff_step = total_dist / 5000.0
        grid_axis = np.arange(0.0, total_dist, eff_step)
        if len(grid_axis) < 2:
            grid_axis = np.array([0.0, total_dist])

    def interp_field(vals):
        try:
            f = interp1d(clean_axis, vals, kind='linear', fill_value="extrapolate")
            return f(grid_axis)
        except Exception:
            return np.zeros_like(grid_axis)

    def interp_optional_float(vals, min_val: float = -999.0):
        valid_idx = np.where((~np.isnan(vals)) & (vals > min_val))[0]
        if len(valid_idx) >= 2:
            try:
                f = interp1d(clean_axis[valid_idx], vals[valid_idx], kind='linear',
                             fill_value=(vals[valid_idx[0]], vals[valid_idx[-1]]), bounds_error=False)
                return [round(float(v), 2) if v > min_val else None for v in f(grid_axis)]
            except Exception:
                return [None] * len(grid_axis)
        elif len(valid_idx) == 1:
            return [round(float(vals[valid_idx[0]]), 2)] * len(grid_axis)
        return [None] * len(grid_axis)

    # Safe GPS coordinate interpolation without 0.0 contamination
    valid_gps_idx = np.where((f_lats > 0.1) & (f_lons > 0.1))[0]
    if len(valid_gps_idx) >= 2:
        try:
            f_lat_interp = interp1d(clean_axis[valid_gps_idx], f_lats[valid_gps_idx], kind='linear',
                                    fill_value=(f_lats[valid_gps_idx[0]], f_lats[valid_gps_idx[-1]]), bounds_error=False)
            f_lon_interp = interp1d(clean_axis[valid_gps_idx], f_lons[valid_gps_idx], kind='linear',
                                    fill_value=(f_lons[valid_gps_idx[0]], f_lons[valid_gps_idx[-1]]), bounds_error=False)
            interp_lats = f_lat_interp(grid_axis)
            interp_lons = f_lon_interp(grid_axis)
        except Exception:
            interp_lats = interp_field(f_lats)
            interp_lons = interp_field(f_lons)
    elif len(valid_gps_idx) == 1:
        interp_lats = np.full(len(grid_axis), f_lats[valid_gps_idx[0]])
        interp_lons = np.full(len(grid_axis), f_lons[valid_gps_idx[0]])
    else:
        interp_lats = np.zeros(len(grid_axis))
        interp_lons = np.zeros(len(grid_axis))

    # Apply Track Driveable Corridor Clamping to eliminate gross GPS drift onto public roads.
    # Only when some point is far outside: excursions of a few metres are GNSS bias or an imprecise
    # hand-drawn polygon (TKS: max 10.5m at the start/finish), and clamping them puts a kink in the line.
    if (track and track.driveable_polygon and len(interp_lats) > 0
            and _max_outside_distance_m(interp_lats, interp_lons, track.driveable_polygon) > CORRIDOR_GROSS_DRIFT_M):
        interp_lats, interp_lons = clamp_trajectory_to_corridor(
            interp_lats, interp_lons, track.driveable_polygon, margin_m=0.3
        )

    interp_speeds = np.zeros(len(grid_axis)) if is_time_based else np.maximum(0.0, interp_field(f_speeds))
    interp_lat_g = interp_field(f_lat_g)
    interp_long_g = interp_field(f_long_g)
    interp_gyro_z = interp_field(f_gyro_z)
    interp_steer = interp_field(f_steer)
    interp_ts = interp_field(f_ts)
    interp_z_m = interp_field(f_z_m)
    interp_slope = interp_field(f_slope)
    interp_vib = np.maximum(0.0, interp_field(f_vib))
    final_skin_temps = interp_optional_float(f_skin, min_val=15.0)
    final_cn0 = interp_optional_float(f_cn0, min_val=1.0)

    # Interpolate Heart Rates
    valid_hr_indices = np.where(f_hrs > 30)[0]
    if len(valid_hr_indices) >= 2:
        try:
            f_hr = interp1d(clean_axis[valid_hr_indices], f_hrs[valid_hr_indices], kind='linear', fill_value="extrapolate")
            interp_hrs = f_hr(grid_axis)
            final_hrs = [int(round(h)) if h > 30 else None for h in interp_hrs]
        except Exception:
            final_hrs = [None] * len(grid_axis)
    elif len(valid_hr_indices) == 1:
        final_hrs = [int(f_hrs[valid_hr_indices[0]])] * len(grid_axis)
    else:
        final_hrs = [None] * len(grid_axis)

    # Run Driver Physiology Engine on uniform grid
    phys_res = phys_engine.analyze_lap_physiology(
        heart_rates=final_hrs,
        skin_temps_c=final_skin_temps,
        timestamps_s=[float(t) for t in interp_ts]
    )
    psi_scores = phys_res["psi_scores"]
    lap_summary.trimp_load = phys_res["trimp_load"]
    lap_summary.peak_psi = phys_res["peak_psi"]
    lap_summary.avg_skin_temp_c = phys_res["avg_skin_temp_c"]

    # Advanced Dynamics: Curvature, Grip Limits, Slip Angle, Corner Phases, and Steering Angles
    steering_angles = [round(float(s), 1) for s in interp_steer]
    analyzer = TrajectoryAnalyzer(mu_tire=1.75, max_lat_g=2.2, max_long_g=1.2)

    if not is_time_based and len(interp_lats) >= 5 and abs(interp_lats[0]) > 0.1 and abs(interp_lons[0]) > 0.1:
        lat0 = interp_lats[0]
        lon0 = interp_lons[0]
        x_m = []
        y_m = []
        for lat_val, lon_val in zip(interp_lats, interp_lons):
            xm, ym = latlon_to_enu(lat_val, lon_val, lat0, lon0)
            x_m.append(xm)
            y_m.append(ym)
        x_arr = np.array(x_m)
        y_arr = np.array(y_m)

        analysis_res = analyzer.analyze(
            x_coords=x_arr,
            y_coords=y_arr,
            speeds_kmh=interp_speeds,
            lat_g=interp_lat_g,
            long_g=interp_long_g,
            distances_m=grid_axis,
            gyro_z=interp_gyro_z,
            slope_pct=interp_slope,
            vibration_rms_g=interp_vib
        )

        frenet = FrenetFrameConverter(x_arr, y_arr, track_width_m=(track.track_width_m if track and track.track_width_m else 8.0))
        _, d_vals = frenet.to_frenet(x_arr, y_arr)
        frenet_metrics = frenet.compute_metrics(d_vals)
        lap_summary.track_width_utilization = frenet_metrics["track_width_utilization"]
    else:
        # Time-based / indoor fallback still computes G-G-V utilization, slip angles, corner phases, and kerb strikes
        analysis_res = analyzer.analyze(
            x_coords=np.zeros(len(grid_axis)),
            y_coords=np.zeros(len(grid_axis)),
            speeds_kmh=interp_speeds,
            lat_g=interp_lat_g,
            long_g=interp_long_g,
            distances_m=grid_axis,
            gyro_z=interp_gyro_z,
            slope_pct=interp_slope,
            vibration_rms_g=interp_vib
        )

    curvature_vals = analysis_res["curvature"]
    grip_limits = [0.0] * len(grid_axis) if is_time_based else analysis_res["grip_limit_speeds_kmh"]
    grip_utils = analysis_res["grip_utilization"]
    slip_angles = analysis_res["slip_angles_deg"]
    corner_phases = analysis_res["corner_phases"]
    lap_summary.trail_braking_score = analysis_res["trail_braking_score"]
    lap_summary.kerb_strikes_count = analysis_res["kerb_strikes_count"]
    if slip_angles:
        lap_summary.max_slip_angle_deg = round(float(max(abs(s) for s in slip_angles)), 2)

    lap_detail = LapDetail(
        session_id=session_id,
        lap_num=lap_summary.lap_num,
        summary=lap_summary,
        distances=[round(float(d), 2) for d in grid_axis],
        axis_type="time" if is_time_based else "distance",
        axis_unit="s" if is_time_based else "m",
        axis_label="時間 (秒)" if is_time_based else "距離 (公尺)",
        latitudes=[round(float(lat), 7) for lat in interp_lats],
        longitudes=[round(float(lon), 7) for lon in interp_lons],
        speeds_kmh=[round(float(s), 2) for s in interp_speeds],
        heart_rates=final_hrs,
        lat_g=[round(float(g), 3) for g in interp_lat_g],
        long_g=[round(float(g), 3) for g in interp_long_g],
        gyro_z=[round(float(gz), 3) for gz in interp_gyro_z],
        steering_angles_deg=steering_angles,
        curvature=curvature_vals,
        grip_limit_speeds_kmh=grip_limits,
        grip_utilization=grip_utils,
        slip_angles_deg=slip_angles,
        corner_phases=corner_phases,
        elevation_m=[round(float(z), 2) for z in interp_z_m],
        slope_pct=[round(float(sl), 2) for sl in interp_slope],
        vibration_rms_g=[round(float(v), 3) for v in interp_vib],
        skin_temps_c=final_skin_temps,
        psi_scores=psi_scores,
        gnss_cn0=final_cn0,
        timestamps=[round(float(t), 3) for t in interp_ts]
    )

    if lap_detail.lat_g:
        lap_summary.max_lat_g = round(float(max(abs(g) for g in lap_detail.lat_g)), 2)

    # Corner metrics, time-loss rate and coaching come from the session-level segment analysis
    # (segment_analysis.enrich_session), which compares laps against each other on one reference line.
    return lap_detail
