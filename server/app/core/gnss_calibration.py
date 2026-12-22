"""
GNSS bias calibration against surveyed track geometry.

Phone/watch-grade GNSS carries a position bias of several metres that wanders slowly
(TKS 2026-10-24: 6.4m on average, varying by +-2m over minutes). Corners still look right
but the whole line sits beside the asphalt, and laps driven minutes apart disagree by
the bias drift rather than by the driver's line.

The track's surveyed centerlines (OpenStreetMap highway=raceway, all layouts) define a
corridor of half-width W. In sliding time windows the driven trajectory is translated so
that it lies inside that corridor (a racing line uses the full width, so points are only
penalised beyond W, with a weak pull toward the centerline to make the solution unique).
The per-window offsets form a smooth bias b(t) that is removed from the raw fixes, before
lap timing and every downstream analysis.
"""
import math
from typing import Dict, List, Optional, Tuple

import numpy as np

from ..models.schemas import TelemetryPoint, Track
from .gnss_trajectory import build_gnss_trajectory
from .kalman_fusion import latlon_to_enu

WINDOW_S = 40.0               # ~one lap: enough corners in different directions to fix both axes
STEP_S = 10.0
MIN_WINDOW_SAMPLES = 80       # at 5Hz subsampling = 16s of driving
MOVING_SPEED_MPS = 5.0
CORRIDOR_HALF_WIDTH_M = 4.0
CENTERLINE_WEIGHT = 0.15      # weak pull inside the corridor; full weight beyond it
MAX_OFFSET_M = 12.0           # larger corrections mean a wrong track/geometry, not GNSS bias
MAX_FIT_RESIDUAL_M = 3.0      # windows whose aligned median distance stays above this are discarded
EARTH_R = 6378137.0


def _segments(geometry: dict, lat0: float, lon0: float) -> Tuple[np.ndarray, np.ndarray]:
    a_list, b_list = [], []
    for way in geometry.get("ways", []):
        xy = [latlon_to_enu(lat, lon, lat0, lon0) for lat, lon in way["coords"]]
        for p, q in zip(xy, xy[1:]):
            a_list.append(p)
            b_list.append(q)
    return np.array(a_list, dtype=float), np.array(b_list, dtype=float)


def _nearest(points: np.ndarray, A: np.ndarray, B: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """Closest point on the centerline network and its distance, for each point."""
    AB = B - A
    L2 = np.maximum((AB * AB).sum(axis=1), 1e-9)
    t = np.clip(((points[:, None, :] - A[None]) * AB[None]).sum(axis=2) / L2[None], 0.0, 1.0)
    Q = A[None] + t[..., None] * AB[None]
    d = np.hypot(points[:, None, 0] - Q[..., 0], points[:, None, 1] - Q[..., 1])
    k = d.argmin(axis=1)
    idx = np.arange(len(points))
    return Q[idx, k], d[idx, k]


def fit_offset(points: np.ndarray, A: np.ndarray, B: np.ndarray, init: np.ndarray,
               iters: int = 20) -> Tuple[np.ndarray, float]:
    """
    Translation minimising corridor violations (+ weak centerline pull), by iteratively
    reweighted least squares. Returns (offset, median distance to centerline after alignment).
    """
    off = init.astype(float).copy()
    for _ in range(iters):
        Q, d = _nearest(points + off, A, B)
        w = np.where(d > CORRIDOR_HALF_WIDTH_M, 1.0, CENTERLINE_WEIGHT)
        # Trim the worst 10% (pit lane, connector pieces of other layouts nearby)
        w[d > np.percentile(d, 90)] = 0.0
        if w.sum() < 1e-6:
            break
        step = ((Q - (points + off)) * w[:, None]).sum(axis=0) / w.sum()
        off += step
        if np.hypot(*step) < 0.01:
            break
    _, d = _nearest(points + off, A, B)
    return off, float(np.median(d))


def estimate_bias(points: List[TelemetryPoint], track: Track,
                  geometry: dict) -> Optional[Dict]:
    """Time-varying GNSS bias b(t) (east/north metres to ADD to the raw fixes) or None."""
    lat0 = 0.5 * (track.start_finish_gate.lat1 + track.start_finish_gate.lat2)
    lon0 = 0.5 * (track.start_finish_gate.lon1 + track.start_finish_gate.lon2)
    A, B = _segments(geometry, lat0, lon0)
    if len(A) < 3:
        return None
    states = build_gnss_trajectory(points, origin=(lat0, lon0))
    if not states:
        return None
    ts = np.array([s.ts for s in states])
    xy = np.array([[s.x, s.y] for s in states])
    moving = np.array([s.speed_mps > MOVING_SPEED_MPS for s in states])
    keep = np.flatnonzero(moving)[::5]          # ~5Hz
    if len(keep) < MIN_WINDOW_SAMPLES:
        return None
    t_m, xy_m = ts[keep], xy[keep]

    _, d_before = _nearest(xy_m, A, B)
    global_off, global_res = fit_offset(xy_m, A, B, np.zeros(2))
    if np.hypot(*global_off) > MAX_OFFSET_M or global_res > MAX_FIT_RESIDUAL_M:
        return None

    knots_t, knots = [], []
    start = t_m[0]
    while start + WINDOW_S * 0.5 <= t_m[-1]:
        m = (t_m >= start) & (t_m < start + WINDOW_S)
        if m.sum() >= MIN_WINDOW_SAMPLES:
            off, res = fit_offset(xy_m[m], A, B, global_off)
            if res <= MAX_FIT_RESIDUAL_M and np.hypot(*(off - global_off)) <= MAX_OFFSET_M / 2:
                knots_t.append(float(np.median(t_m[m])))
                knots.append(off)
        start += STEP_S
    if not knots:
        knots_t, knots = [float(np.median(t_m))], [global_off]
    knots = np.array(knots)
    if len(knots) >= 3:   # 3-window running median against single-window outliers
        knots = np.array([np.median(knots[max(0, i - 1):i + 2], axis=0) for i in range(len(knots))])

    def bias_at(t):
        return np.c_[np.interp(t, knots_t, knots[:, 0]), np.interp(t, knots_t, knots[:, 1])]

    _, d_after = _nearest(xy_m + bias_at(t_m), A, B)
    mag = np.hypot(knots[:, 0], knots[:, 1])
    return dict(
        knots_t=knots_t, east_m=[round(float(v), 3) for v in knots[:, 0]],
        north_m=[round(float(v), 3) for v in knots[:, 1]],
        origin_lat=lat0,
        windows=len(knots_t),
        mean_offset_m=round(float(np.hypot(*knots.mean(axis=0))), 2),
        drift_range_m=round(float(mag.max() - mag.min()), 2),
        inside_corridor_before=round(float((d_before <= CORRIDOR_HALF_WIDTH_M).mean()), 3),
        inside_corridor_after=round(float((d_after <= CORRIDOR_HALF_WIDTH_M).mean()), 3),
        median_centerline_dist_before_m=round(float(np.median(d_before)), 2),
        median_centerline_dist_after_m=round(float(np.median(d_after)), 2),
        geometry_source=geometry.get("source", ""),
    )


def apply_bias(points: List[TelemetryPoint], bias: Dict) -> None:
    """
    Shifts every fix by b(t), in place (idempotent per point). The watch repeats the last fix
    on every IMU sample and new fixes are detected by a coordinate change, so all copies of one
    fix get the bias evaluated at the fix's first appearance.
    """
    kt = bias["knots_t"]
    east, north = bias["east_m"], bias["north_m"]
    cos_lat = math.cos(math.radians(bias["origin_lat"]))
    is_ms = points[0].ts > 1e11
    last_raw, shift = None, (0.0, 0.0)
    for p in points:
        if p.lat is None or p.lon is None or getattr(p, "_bias_calibrated", False):
            continue
        if (p.lat, p.lon) != last_raw:
            last_raw = (p.lat, p.lon)
            t = p.ts / 1000.0 if is_ms else p.ts
            e = float(np.interp(t, kt, east))
            n = float(np.interp(t, kt, north))
            shift = (math.degrees(n / EARTH_R), math.degrees(e / (EARTH_R * cos_lat)))
        p.lat = p.lat + shift[0]
        p.lon = p.lon + shift[1]
        p._bias_calibrated = True
