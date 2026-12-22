"""
GNSS Doppler-Hermite trajectory reconstruction.

The Pixel Watch delivers ~1Hz GNSS fixes, each carrying a position and a Doppler
velocity (speed + bearing). A piecewise cubic Hermite spline through those fixes
matches both position and velocity at every fix, which reconstructs the path between
fixes far better than linear interpolation or dead reckoning on the wrist IMU
(validated on real TKS data: leave-one-out error over a 2s gap median 0.75m vs
2.4m linear; the wrist-IMU ES-EKF was 9m off even at the fixes themselves).

Chassis G comes from a GNSS-only constant-acceleration RTS smoother instead of
the wrist accelerometer, which is dominated by vibration and steering-hand motion.
"""
import math
from typing import List, Optional, Tuple

import numpy as np
from ..models.schemas import TelemetryPoint
from .kalman_fusion import FusedState, latlon_to_enu, enu_to_latlon, _fuse_baro_gnss_elevation
from .wrist_decoupling import WristKinematicsObserver

G = 9.80665
MAX_HERMITE_GAP_S = 3.0     # Longer GNSS gaps fall back to linear interpolation (no overshoot)
MAX_KART_SPEED_MPS = 40.0   # Fix-to-fix jumps implying more than this are rejected as outliers
STATIONARY_SPEED_MPS = 0.5  # Watch zeroes Doppler speed below 1.2 m/s
G_SANITY_LIMIT = 4.0        # Only guards against numerical glitches; not a physics clamp
# GNSS-only smoother tuning, chosen on the TKS 2026-10-24 stint (hold-out every other fix):
# jerk PSD 20-50 gives lateral p99 ~1.2-1.3G, braking p1 ~-0.5 to -0.6G for a rental kart.
GNSS_JERK_PSD = 30.0
GNSS_POS_SIGMA_M = 3.0
GNSS_VEL_SIGMA_MPS = 1.0
# Light reconciliation of the Hermite knots (TKS: knots median 1.0m / p95 2.3m from the raw fixes,
# max speed 69.7 km/h = Doppler max, corner speed minima preserved)
KNOT_JERK_PSD = 300.0
KNOT_POS_SIGMA_M = 2.0


def _to_seconds(points: List[TelemetryPoint]) -> np.ndarray:
    is_ms = points[0].ts > 1e11 or (len(points) >= 2 and abs(points[1].ts - points[0].ts) > 5.0)
    return np.array([(p.ts / 1000.0 if is_ms else p.ts) for p in points], dtype=float)


def extract_gnss_fixes(points: List[TelemetryPoint], ts: np.ndarray,
                       lat0: float, lon0: float) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Returns (t, xy, v_enu) for each genuine fix. The watch repeats the last fix on every
    IMU sample, so a new fix is detected by a change in (lat, lon).
    """
    t_list, xy_list, spd_list, brg_list = [], [], [], []
    last = (None, None)
    for p, t in zip(points, ts):
        if p.lat is None or p.lon is None or abs(p.lat) <= 0.1 or abs(p.lon) <= 0.1:
            continue
        if (p.lat, p.lon) == last:
            continue
        last = (p.lat, p.lon)
        x, y = latlon_to_enu(p.lat, p.lon, lat0, lon0)
        if t_list:
            dt = t - t_list[-1]
            if dt <= 1e-3:
                continue
            if math.hypot(x - xy_list[-1][0], y - xy_list[-1][1]) / dt > MAX_KART_SPEED_MPS:
                continue
        spd = p.speed_mps if p.speed_mps is not None else (p.speed_kmh / 3.6 if p.speed_kmh is not None else None)
        t_list.append(t)
        xy_list.append((x, y))
        spd_list.append(spd)
        brg_list.append(p.bearing_deg)

    n = len(t_list)
    t_arr = np.array(t_list, dtype=float)
    xy = np.array(xy_list, dtype=float).reshape(n, 2)

    # Stationary GNSS drift: hold each run of zero-speed fixes at the run's LAST fix, so the
    # trajectory leaves the pit spot from where GNSS actually is when the kart starts moving.
    k = 0
    while k < n:
        if spd_list[k] is not None and spd_list[k] < STATIONARY_SPEED_MPS:
            j = k
            while j + 1 < n and spd_list[j + 1] is not None and spd_list[j + 1] < STATIONARY_SPEED_MPS:
                j += 1
            xy[k:j + 1] = xy[j]
            k = j + 1
        else:
            k += 1
    v = np.zeros((n, 2), dtype=float)
    for k in range(n):
        # Central-difference velocity as fallback when Doppler speed or bearing is missing
        a, b = max(0, k - 1), min(n - 1, k + 1)
        fd = (xy[b] - xy[a]) / (t_arr[b] - t_arr[a]) if b > a and (t_arr[b] - t_arr[a]) <= MAX_HERMITE_GAP_S * 2 else np.zeros(2)
        spd, brg = spd_list[k], brg_list[k]
        if spd is not None and brg is not None:
            b_rad = math.radians(brg)
            v[k] = (spd * math.sin(b_rad), spd * math.cos(b_rad))
        elif spd is not None:
            norm = float(np.hypot(*fd))
            v[k] = fd / norm * spd if norm > 1e-6 else np.zeros(2)
        else:
            v[k] = fd
    return t_arr, xy, v


def _hermite_eval(t_fix: np.ndarray, xy: np.ndarray, v: np.ndarray,
                  tq: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Evaluates position and velocity of the piecewise cubic Hermite spline at times tq."""
    pos = np.zeros((len(tq), 2))
    vel = np.zeros((len(tq), 2))
    n = len(t_fix)
    if n == 0:
        return pos, vel
    if n == 1:
        pos[:] = xy[0]
        return pos, vel

    idx = np.clip(np.searchsorted(t_fix, tq, side="right") - 1, 0, n - 2)
    before = tq <= t_fix[0]
    after = tq >= t_fix[-1]

    t0 = t_fix[idx]
    h = t_fix[idx + 1] - t0
    s = np.clip((tq - t0) / h, 0.0, 1.0)[:, None]
    hh = h[:, None]
    p0, p1, v0, v1 = xy[idx], xy[idx + 1], v[idx], v[idx + 1]

    h00 = 2 * s**3 - 3 * s**2 + 1
    h10 = s**3 - 2 * s**2 + s
    h01 = -2 * s**3 + 3 * s**2
    h11 = s**3 - s**2
    pos_h = h00 * p0 + h10 * hh * v0 + h01 * p1 + h11 * hh * v1
    d00 = (6 * s**2 - 6 * s) / hh
    d10 = 3 * s**2 - 4 * s + 1
    d01 = (-6 * s**2 + 6 * s) / hh
    d11 = 3 * s**2 - 2 * s
    vel_h = d00 * p0 + d10 * v0 + d01 * p1 + d11 * v1

    # Long dropouts: straight-line interpolation avoids spline overshoot
    long_gap = (h > MAX_HERMITE_GAP_S)[:, None]
    pos_l = p0 + s * (p1 - p0)
    vel_l = (p1 - p0) / hh
    pos = np.where(long_gap, pos_l, pos_h)
    vel = np.where(long_gap, vel_l, vel_h)

    pos[before] = xy[0]
    vel[before] = 0.0
    pos[after] = xy[-1]
    vel[after] = 0.0
    return pos, vel


def gnss_rts_smoother(t_fix: np.ndarray, xy: np.ndarray, v: np.ndarray,
                      jerk_psd: float = GNSS_JERK_PSD, pos_sigma: float = GNSS_POS_SIGMA_M) -> np.ndarray:
    """
    2D constant-acceleration Kalman filter + RTS smoother over GNSS fixes only,
    measuring position and Doppler velocity. State per fix: [x, y, vx, vy, ax, ay].
    The watch's Doppler bearing jumps by up to ~80 deg/s in tight corners (which would
    imply >2.5G); the white-jerk model keeps acceleration physically plausible.
    """
    n = len(t_fix)
    H = np.zeros((4, 6))
    H[0, 0] = H[1, 1] = H[2, 2] = H[3, 3] = 1.0
    R = np.diag([pos_sigma**2] * 2 + [GNSS_VEL_SIGMA_MPS**2] * 2)
    x = np.r_[xy[0], v[0], 0.0, 0.0]
    P = np.diag([pos_sigma**2] * 2 + [GNSS_VEL_SIGMA_MPS**2] * 2 + [4.0] * 2)

    x_f = np.zeros((n, 6)); P_f = np.zeros((n, 6, 6))
    x_p = np.zeros((n, 6)); P_p = np.zeros((n, 6, 6)); F_all = np.zeros((n, 6, 6))
    for k in range(n):
        dt = 0.0 if k == 0 else float(t_fix[k] - t_fix[k - 1])
        F = np.eye(6)
        Q = np.zeros((6, 6))
        q1 = jerk_psd * np.array([[dt**5 / 20, dt**4 / 8, dt**3 / 6],
                                  [dt**4 / 8, dt**3 / 3, dt**2 / 2],
                                  [dt**3 / 6, dt**2 / 2, dt]])
        for i in range(2):
            F[i, 2 + i] = dt
            F[i, 4 + i] = 0.5 * dt * dt
            F[2 + i, 4 + i] = dt
            for a in range(3):
                for b in range(3):
                    Q[2 * a + i, 2 * b + i] = q1[a, b]
        if k > 0:
            x = F @ x
            P = F @ P @ F.T + Q
        x_p[k], P_p[k], F_all[k] = x, P, F
        S = H @ P @ H.T + R
        K = P @ H.T @ np.linalg.inv(S)
        x = x + K @ (np.r_[xy[k], v[k]] - H @ x)
        P = (np.eye(6) - K @ H) @ P
        x_f[k], P_f[k] = x, P

    x_s = x_f.copy()
    P_s = P_f.copy()
    for k in range(n - 2, -1, -1):
        C = P_f[k] @ F_all[k + 1].T @ np.linalg.inv(P_p[k + 1])
        x_s[k] = x_f[k] + C @ (x_s[k + 1] - x_p[k + 1])
        P_s[k] = P_f[k] + C @ (P_s[k + 1] - P_p[k + 1]) @ C.T
    return x_s


def kinematic_g(t_fix: np.ndarray, xy: np.ndarray, v: np.ndarray,
                tq: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """
    Chassis longitudinal G, lateral G (left positive) and yaw rate (deg/s, CCW positive)
    from the GNSS RTS-smoothed velocity/acceleration, resampled to tq.
    With 1Hz GNSS these are band-limited: short peaks are underestimated, not inflated.
    """
    if len(t_fix) < 3:
        z = np.zeros(len(tq))
        return z, z.copy(), z.copy()
    s = gnss_rts_smoother(t_fix, xy, v)
    vel, acc = s[:, 2:4], s[:, 4:6]
    speed = np.hypot(vel[:, 0], vel[:, 1])
    u = vel / np.maximum(speed, 0.1)[:, None]
    long_g = (u * acc).sum(axis=1) / G
    lat_g = (u[:, 0] * acc[:, 1] - u[:, 1] * acc[:, 0]) / G
    moving = speed > 2.0
    long_g[~moving] = 0.0
    lat_g[~moving] = 0.0
    yaw_rate = np.where(moving, lat_g * G / np.maximum(speed, 0.1), 0.0)

    long_g = np.clip(long_g, -G_SANITY_LIMIT, G_SANITY_LIMIT)
    lat_g = np.clip(lat_g, -G_SANITY_LIMIT, G_SANITY_LIMIT)
    return (np.interp(tq, t_fix, long_g, left=0.0, right=0.0),
            np.interp(tq, t_fix, lat_g, left=0.0, right=0.0),
            np.degrees(np.interp(tq, t_fix, yaw_rate, left=0.0, right=0.0)))


def build_gnss_trajectory(points: List[TelemetryPoint],
                          origin: Optional[Tuple[float, float]] = None) -> List[FusedState]:
    """
    Builds one FusedState per input point from the GNSS Doppler-Hermite trajectory.
    Drop-in replacement for run_esekf_rts_fusion. Returns [] when there are fewer
    than 2 usable GNSS fixes so callers can fall back to their non-GPS paths.
    """
    if len(points) < 5:
        return []
    ts = _to_seconds(points)
    first = next((p for p in points if p.lat is not None and p.lon is not None
                  and abs(p.lat) > 0.1 and abs(p.lon) > 0.1), None)
    if first is None:
        return []
    lat0, lon0 = origin if origin else (first.lat, first.lon)

    t_fix, xy_fix, v_fix = extract_gnss_fixes(points, ts, lat0, lon0)
    if len(t_fix) < 2:
        return []

    # Hermite knots: fixes reconciled by a light RTS pass. A raw ~2m position error that disagrees
    # with the Doppler velocity makes the spline overshoot (92 km/h spikes on TKS); Doppler-only speed
    # misses the corner minima. The light pass keeps knots ~1m from the fixes and keeps the minima.
    knots_xy, knots_v = xy_fix, v_fix
    if len(t_fix) >= 3:
        sm = gnss_rts_smoother(t_fix, xy_fix, v_fix, jerk_psd=KNOT_JERK_PSD, pos_sigma=KNOT_POS_SIGMA_M)
        moving = np.hypot(v_fix[:, 0], v_fix[:, 1]) >= STATIONARY_SPEED_MPS
        knots_xy = np.where(moving[:, None], sm[:, :2], xy_fix)
        knots_v = np.where(moving[:, None], sm[:, 2:4], v_fix)
    pos, vel = _hermite_eval(t_fix, knots_xy, knots_v, ts)
    long_g, lat_g, yaw_dps = kinematic_g(t_fix, xy_fix, v_fix, ts)

    # Wrist IMU is still the only source for steering motion and vibration
    observer = WristKinematicsObserver(steering_wheel_radius_m=0.15)
    _, _, steering, _ = observer.decouple_raw_telemetry(points)
    vib = observer.last_vibration_rms_g if len(observer.last_vibration_rms_g) == len(points) else np.zeros(len(points))
    if len(steering) != len(points):
        steering = np.zeros(len(points))

    z_m, slope = _fuse_baro_gnss_elevation(points, pos[:, 0], pos[:, 1])

    states: List[FusedState] = []
    for k, p in enumerate(points):
        vx, vy = float(vel[k, 0]), float(vel[k, 1])
        lat_k, lon_k = enu_to_latlon(float(pos[k, 0]), float(pos[k, 1]), lat0, lon0)
        states.append(FusedState(
            ts=float(ts[k]),
            x=float(pos[k, 0]),
            y=float(pos[k, 1]),
            vx=vx,
            vy=vy,
            speed_mps=math.hypot(vx, vy),
            heading=math.atan2(vy, vx),
            ax=round(float(long_g[k]), 3),
            ay=round(float(lat_g[k]), 3),
            gyro_z=round(float(yaw_dps[k]), 2),
            lat=lat_k,
            lon=lon_k,
            hr=p.hr,
            steering_deg=round(float(steering[k]), 1),
            z_m=float(z_m[k]) if len(z_m) == len(points) else 0.0,
            slope_pct=float(slope[k]) if len(slope) == len(points) else 0.0,
            vibration_rms_g=float(vib[k]),
            skin_temp_c=p.skin_temp_c,
            cn0_dbhz=p.cn0_mean,
            off_body=p.off_body,
            hr_acc=p.hr_acc,
        ))
    return states
