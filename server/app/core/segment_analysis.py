"""
Track-reference segment analysis.

Everything here is measured from the driver's own laps, nothing is synthesized:
  1. A track reference line (median racing line of the session's clean laps) is built once
     per track and persisted, so corner numbering and the distance axis stay identical
     across sessions and days.
  2. Every lap is projected onto that line, so all channels share one station axis s.
  3. Corners come from reference-line curvature. Each analysis segment runs from the
     braking point before a corner to the braking point before the next one, so segment
     times add up exactly to the lap time and "theoretical best" = sum of segment bests,
     each of which was actually driven.
  4. The briefing compares the lap where a segment was fastest with the typical lap
     (median) to say what was different: braking point, minimum speed, exit speed, line.
"""
import json
import math
import os
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Optional, Tuple

import numpy as np
from scipy.signal import savgol_filter

from ..models.schemas import (
    CornerDef, CornerMetrics, FocusItem, LapDetail, LapTrendPoint, PreviousSessionRef,
    SegmentLapMetric, SegmentStat, SessionBriefing, SessionSummary, Track, TrackReference,
)
from .kalman_fusion import latlon_to_enu, enu_to_latlon
from .driver_physiology import DriverPhysiologyEngine

REF_STEP_M = 1.0
GRID_STEP_M = 2.0
TURN_KAPPA_MIN = 1.0 / 60.0     # turning tighter than a 60m radius is part of a corner
TURN_MERGE_GAP_M = 6.0          # same-direction turning interrupted for less than this is one corner
TURN_MIN_DEG = 25.0             # a corner turns the kart by at least this much in total
TURN_FRAGMENT_DEG = 25.0        # a same-direction piece turning less than this belongs to its neighbour
CARRY_OVER_WINDOW_M = 15           # locked corners are re-snapped within this many metres of their station
SEAM_GUARD_M = 8.0              # ignore curvature right at the start/finish seam of the reference
MAX_ALIGN_OFFSET_M = 5.0        # laps whose median |offset| exceeds this are off-line (pit lane, cut)
USED_LAP_FACTOR = 1.10          # laps slower than best * factor (warm-up, traffic, spin) are not used for stats
MIN_REF_LAPS_FOR_UPGRADE = 3
# Differences below these are within what 1Hz GNSS can resolve and are not reported
BRAKE_DIFF_M = 5.0
SPEED_DIFF_KMH = 1.5
LINE_DIFF_M = 2.5               # GNSS bias wanders 2-3m between laps
MAX_DIFF_ITEMS = 3

PRECISION_NOTE = ("位置來自 1Hz GNSS 插值：煞車點與彎心位置約 ±5m，走線偏移只適合比較同一節內的相對差異；"
                  "分段時間誤差約數十毫秒。G 值為頻寬受限的下限估計。")


# ---------------------------------------------------------------------------
# Geometry helpers
# ---------------------------------------------------------------------------

def track_origin(track: Track) -> Tuple[float, float]:
    g = track.start_finish_gate
    return 0.5 * (g.lat1 + g.lat2), 0.5 * (g.lon1 + g.lon2)


def _to_enu(lats: List[float], lons: List[float], lat0: float, lon0: float) -> np.ndarray:
    return np.array([latlon_to_enu(a, b, lat0, lon0) for a, b in zip(lats, lons)], dtype=float).reshape(-1, 2)


def _resample_path(xy: np.ndarray, step: float) -> np.ndarray:
    seg = np.hypot(*np.diff(xy, axis=0).T)
    keep = np.r_[True, seg > 1e-6]
    xy = xy[keep]
    s = np.r_[0.0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]
    grid = np.arange(0.0, s[-1], step)
    return np.c_[np.interp(grid, s, xy[:, 0]), np.interp(grid, s, xy[:, 1])]


def _smooth(arr: np.ndarray, window: int, mode: str = "interp") -> np.ndarray:
    window = min(window, len(arr) - (1 - len(arr) % 2))
    if window < 5:
        return arr
    if window % 2 == 0:
        window -= 1
    return savgol_filter(arr, window, 2, mode=mode)


def _tangents(xy: np.ndarray) -> np.ndarray:
    d = np.gradient(xy, axis=0)
    return d / np.maximum(np.hypot(d[:, 0], d[:, 1]), 1e-9)[:, None]


def project_onto_reference(pts: np.ndarray, ref: np.ndarray, closed: bool = True) -> Tuple[np.ndarray, np.ndarray]:
    """
    Projects an ordered lap path onto the reference polyline (1m spacing, s = index * step).
    Returns (station s in metres, unwrapped and monotonic; signed lateral offset, left positive).
    The search window follows the lap forward so nearby parallel track sections are not confused.
    """
    n = len(ref)
    L = n * REF_STEP_M
    tan = _tangents(ref)
    s_out = np.zeros(len(pts))
    d_out = np.zeros(len(pts))

    # Lap starts at the start/finish line: look only near s = 0
    head = np.r_[np.arange(0, min(40, n)), np.arange(max(0, n - 40), n)]
    k0 = head[np.argmin(np.hypot(*(ref[head] - pts[0]).T))]
    idx_unwrapped = float(k0 - n if k0 > n / 2 else k0)

    for i, p in enumerate(pts):
        base = int(round(idx_unwrapped))
        cand = np.arange(base - 10, base + 60)
        dist = np.hypot(*(ref[cand % n] - p).T)
        if dist.min() > 15.0:
            cand = np.arange(base - 100, base + 150)
            dist = np.hypot(*(ref[cand % n] - p).T)
        k = int(cand[np.argmin(dist)])
        r, t = ref[k % n], tan[k % n]
        along = float(np.dot(p - r, t))
        idx = k + along / REF_STEP_M
        idx_unwrapped = max(idx_unwrapped, idx) if i > 0 else idx
        s_out[i] = idx_unwrapped * REF_STEP_M
        d_out[i] = float(np.dot(p - r, np.array([-t[1], t[0]])))

    s_out = np.clip(np.maximum.accumulate(s_out), 0.0, L if closed else s_out.max())
    return s_out, d_out


# ---------------------------------------------------------------------------
# Reference line & corners
# ---------------------------------------------------------------------------

def _candidate_laps(lap_details: List[LapDetail]) -> List[LapDetail]:
    flying = [d for d in lap_details if d.summary.is_valid and not d.summary.is_out_lap
              and not d.summary.is_in_lap and d.axis_type == "distance" and len(d.latitudes) >= 20]
    if not flying:
        return []
    best = min(d.summary.lap_time for d in flying)
    return [d for d in flying if d.summary.lap_time <= best * USED_LAP_FACTOR]


def _curvature(ref: np.ndarray) -> np.ndarray:
    tan = _tangents(ref)
    heading = np.unwrap(np.arctan2(tan[:, 1], tan[:, 0]))
    return _smooth(np.gradient(heading) / REF_STEP_M, 9)


def _turn_regions(kappa: np.ndarray, k_min: float, merge_gap_m: float, min_turn_deg: float) -> List[List[int]]:
    """Contiguous same-direction turning (|kappa| > k_min), merged across short gaps, big enough in total angle."""
    n = len(kappa)
    lo, hi = int(SEAM_GUARD_M / REF_STEP_M), n - int(SEAM_GUARD_M / REF_STEP_M)
    regions: List[List[int]] = []
    i = lo
    while i < hi:
        if abs(kappa[i]) > k_min:
            j = i
            while j + 1 < hi and abs(kappa[j + 1]) > k_min and np.sign(kappa[j + 1]) == np.sign(kappa[i]):
                j += 1
            sign = int(np.sign(kappa[i]))
            turn = lambda a, b: abs(np.degrees(np.sum(kappa[a:b + 1]) * REF_STEP_M))
            # Merge across a short straight only when one piece is just a fragment of the other;
            # two substantial same-direction pieces are a double-apex pair, i.e. two corners.
            if (regions and regions[-1][2] == sign and (i - regions[-1][1]) * REF_STEP_M <= merge_gap_m
                    and min(turn(regions[-1][0], regions[-1][1]), turn(i, j)) < TURN_FRAGMENT_DEG):
                regions[-1][1] = j
            else:
                regions.append([i, j, sign])
            i = j + 1
        else:
            i += 1
    return [r for r in regions
            if abs(np.degrees(np.sum(kappa[r[0]:r[1] + 1]) * REF_STEP_M)) >= min_turn_deg]


def detect_corners(ref: np.ndarray, s_grid: np.ndarray, speed: np.ndarray,
                   expected: Optional[int] = None) -> List[Dict]:
    """
    Corners = sustained turning of the reference line (total heading change), the way a track map
    numbers them, so flat-out bends count too. If the layout's official corner count is known, the
    detection thresholds are searched (closest to the defaults first) until the count matches.
    Each corner gets its own timing segment, cut at the typical top speed between corners.
    """
    kappa = _curvature(ref)
    length = len(ref) * REF_STEP_M
    regions = _turn_regions(kappa, TURN_KAPPA_MIN, TURN_MERGE_GAP_M, TURN_MIN_DEG)
    if expected and len(regions) != expected:
        grid = sorted(
            ((k, g, d) for k in (1 / 50, 1 / 60, 1 / 70, 1 / 80, 1 / 45, 1 / 40)
             for g in (6.0, 4.0, 10.0, 15.0, 2.0) for d in (25.0, 20.0, 30.0, 15.0, 40.0, 50.0)),
            key=lambda p: (abs(1 / p[0] - 1 / TURN_KAPPA_MIN) / 10 + abs(p[1] - TURN_MERGE_GAP_M) / 4
                           + abs(p[2] - TURN_MIN_DEG) / 10))
        for k, g, d in grid:
            cand = _turn_regions(kappa, k, g, d)
            if len(cand) == expected:
                regions = cand
                break

    cuts = [0.0]
    for r1, r2 in zip(regions, regions[1:]):
        a, b = r1[1] * REF_STEP_M, r2[0] * REF_STEP_M
        m = (s_grid >= a) & (s_grid <= b)
        cuts.append(float(s_grid[m][np.argmax(speed[m])]) if m.sum() >= 3 else 0.5 * (a + b))
    cuts.append(length)

    corners = []
    for i, (a, b, sign) in enumerate(regions):
        apex = a + int(np.argmax(np.abs(kappa[a:b + 1])))
        corners.append(dict(
            start=a * REF_STEP_M, apex=apex * REF_STEP_M, end=b * REF_STEP_M,
            direction="Left" if sign > 0 else "Right", radius=1.0 / max(abs(kappa[apex]), 1e-3),
            turn_deg=abs(np.degrees(np.sum(kappa[a:b + 1]) * REF_STEP_M)),
            seg_start=cuts[i], seg_end=cuts[i + 1]))
    return corners


def _carry_over_corners(old: TrackReference, base: np.ndarray, s_grid: np.ndarray,
                        speed: np.ndarray) -> List[Dict]:
    """
    Re-locates a locked corner map on a rebuilt reference line: each corner's start/apex/end is
    taken as a geographic point on the old line and snapped to the nearest point of the new one.
    Segment cuts are recomputed from the new typical speed trace.
    """
    old_xy = _to_enu(old.latitudes, old.longitudes, old.origin_lat, old.origin_lon)
    lat0, lon0 = old.origin_lat, old.origin_lon
    kappa = _curvature(base)
    n_old, n_new = len(old_xy), len(base)

    def snap(s_old: float, lo: int) -> int:
        # Search only around the same relative station: an alignment change shifts the whole line
        # by metres, and near hairpins a purely geographic nearest point can land on the next leg.
        i_old = int(np.clip(round(s_old / old.step_m), 0, n_old - 1))
        p = old_xy[i_old]
        expected = int(round(i_old * n_new / max(n_old, 1)))
        cand = np.arange(max(lo, expected - CARRY_OVER_WINDOW_M), min(n_new, expected + CARRY_OVER_WINDOW_M + 1))
        if not len(cand):
            cand = np.arange(lo, n_new)
        return int(cand[np.argmin(np.hypot(*(base[cand] - p).T))]) if len(cand) else n_new - 1

    regions = []
    lo = 0
    for c in old.corners:
        a = snap(c.s_start_m, lo)
        apex = max(a, snap(c.s_apex_m, a))
        b = max(apex, snap(c.s_end_m, apex))
        regions.append((a, apex, b, c))
        lo = b
    length = n_new * REF_STEP_M
    cuts = [0.0]
    for (a1, _, b1, _), (a2, _, _, _) in zip(regions, regions[1:]):
        m = (s_grid >= b1 * REF_STEP_M) & (s_grid <= a2 * REF_STEP_M)
        cuts.append(float(s_grid[m][np.argmax(speed[m])]) if m.sum() >= 3 else 0.5 * (b1 + a2) * REF_STEP_M)
    cuts.append(length)
    return [dict(start=a * REF_STEP_M, apex=apex * REF_STEP_M, end=b * REF_STEP_M, direction=c.direction,
                 radius=1.0 / max(abs(kappa[apex]), 1e-3), seg_start=cuts[i], seg_end=cuts[i + 1],
                 corner_id=c.corner_id)
            for i, (a, apex, b, c) in enumerate(regions)]


def build_reference(track: Track, lap_details: List[LapDetail], session_id: str,
                    keep_corners: Optional[TrackReference] = None) -> Optional[TrackReference]:
    laps = _candidate_laps(lap_details)
    if not laps:
        return None
    lat0, lon0 = track_origin(track)
    best = min(laps, key=lambda d: d.summary.lap_time)
    base = _resample_path(_to_enu(best.latitudes, best.longitudes, lat0, lon0), REF_STEP_M)
    base = np.c_[_smooth(base[:, 0], 9), _smooth(base[:, 1], 9)]

    # Median racing line: shift the best lap's path by the median lateral offset of all clean laps
    if len(laps) >= 2:
        offsets = []
        s_base = np.arange(len(base)) * REF_STEP_M
        for d in laps:
            s, off = project_onto_reference(_to_enu(d.latitudes, d.longitudes, lat0, lon0), base)
            s_u, idx = np.unique(s, return_index=True)
            if len(s_u) >= 10:
                offsets.append(np.interp(s_base, s_u, off[idx]))
        if offsets:
            med = _smooth(np.median(np.array(offsets), axis=0), 15, mode="wrap")
            tan = _tangents(base)
            normal = np.c_[-tan[:, 1], tan[:, 0]]
            base = _resample_path(base + normal * med[:, None], REF_STEP_M)
            base = np.c_[_smooth(base[:, 0], 9), _smooth(base[:, 1], 9)]

    length = len(base) * REF_STEP_M

    # Typical speed trace along the new reference (median of the clean laps)
    s_grid = np.arange(0.0, length, GRID_STEP_M)
    profiles = []
    for d in laps:
        s_d, _ = project_onto_reference(_to_enu(d.latitudes, d.longitudes, lat0, lon0), base)
        s_u, idx = np.unique(s_d, return_index=True)
        if len(s_u) >= 10:
            profiles.append(np.interp(s_grid, s_u, np.asarray(d.speeds_kmh, dtype=float)[idx]))
    speed = np.median(np.array(profiles), axis=0)
    if keep_corners is not None and keep_corners.corners:
        raw_corners = _carry_over_corners(keep_corners, base, s_grid, speed)
        locked = True
    else:
        raw_corners = detect_corners(base, s_grid, speed, expected=track.expected_corners)
        # Auto-detected maps that match the layout's official corner count are frozen
        locked = bool(track.expected_corners) and len(raw_corners) == track.expected_corners

    corners = [CornerDef(corner_id=c.get("corner_id", f"T{i + 1}"), direction=c["direction"],
                         s_start_m=round(c["start"], 1), s_apex_m=round(c["apex"], 1), s_end_m=round(c["end"], 1),
                         radius_m=round(c["radius"], 1), seg_start_m=round(c["seg_start"], 1),
                         seg_end_m=round(c["seg_end"], 1), segment_id=c.get("corner_id", f"T{i + 1}"))
               for i, c in enumerate(raw_corners)]
    lat_lon = [enu_to_latlon(float(x), float(y), lat0, lon0) for x, y in base]
    created = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")
    return TrackReference(
        track_id=track.id, version=f"{track.id}@{session_id}", source_session_id=session_id,
        source_laps=[d.lap_num for d in laps], created_at=created, length_m=round(length, 1),
        origin_lat=lat0, origin_lon=lon0, step_m=REF_STEP_M,
        latitudes=[round(a, 7) for a, _ in lat_lon], longitudes=[round(b, 7) for _, b in lat_lon],
        corners=corners, corners_locked=locked)


def reference_dir() -> str:
    from .track_db import get_track_storage_dir
    path = os.path.join(get_track_storage_dir(), "references")
    os.makedirs(path, exist_ok=True)
    return path


def load_reference(track_id: str) -> Optional[TrackReference]:
    path = os.path.join(reference_dir(), f"{track_id}.json")
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return TrackReference(**json.load(f))


def save_reference(ref: TrackReference) -> None:
    with open(os.path.join(reference_dir(), f"{ref.track_id}.json"), "w", encoding="utf-8") as f:
        json.dump(ref.model_dump(), f, ensure_ascii=False)


def get_or_build_reference(track: Track, lap_details: List[LapDetail], session_id: str,
                           force_rebuild: bool = False, redetect_corners: bool = False) -> Optional[TrackReference]:
    existing = load_reference(track.id)
    ref = None if force_rebuild else existing
    candidates = _candidate_laps(lap_details)
    needs_upgrade = (ref is not None and len(ref.source_laps) < MIN_REF_LAPS_FOR_UPGRADE
                     and len(candidates) >= MIN_REF_LAPS_FOR_UPGRADE)
    if ref is None or needs_upgrade:
        keep = existing if (existing is not None and existing.corners_locked and not redetect_corners) else None
        new_ref = build_reference(track, lap_details, session_id, keep_corners=keep)
        if new_ref is not None:
            save_reference(new_ref)
            return new_ref
    return ref


def define_corners(ref: TrackReference, corners: List[Dict]) -> TrackReference:
    """
    Replaces the corner map with an explicit, ordered list of corners given on the reference
    station axis ({direction, s_start_m, s_end_m, optional s_apex_m}) and locks it.
    Corners are renumbered T1..Tn in driving order; the apex defaults to the tightest point.
    Segment cuts are provisional midpoints here; the next reference rebuild recomputes them
    from the typical speed trace (the locked map is carried over by position).
    """
    if not corners:
        raise ValueError("corner list is empty")
    xy = _to_enu(ref.latitudes, ref.longitudes, ref.origin_lat, ref.origin_lon)
    kappa = _curvature(xy)
    n = len(kappa)
    ordered = sorted(corners, key=lambda c: c["s_start_m"])
    prev_end = -1.0
    for c in ordered:
        if not (0.0 <= c["s_start_m"] < c["s_end_m"] <= ref.length_m):
            raise ValueError(f"corner range {c['s_start_m']}-{c['s_end_m']} outside 0-{ref.length_m}m")
        if c["s_start_m"] < prev_end:
            raise ValueError("corners overlap")
        if c.get("direction") not in ("Left", "Right"):
            raise ValueError("direction must be Left or Right")
        prev_end = c["s_end_m"]
    cuts = [0.0] + [0.5 * (a["s_end_m"] + b["s_start_m"]) for a, b in zip(ordered, ordered[1:])] + [ref.length_m]
    defs = []
    for i, c in enumerate(ordered):
        a = int(np.clip(round(c["s_start_m"] / ref.step_m), 0, n - 1))
        b = int(np.clip(round(c["s_end_m"] / ref.step_m), a, n - 1))
        apex = (int(round(c["s_apex_m"] / ref.step_m)) if c.get("s_apex_m") is not None
                else a + int(np.argmax(np.abs(kappa[a:b + 1]))))
        cid = f"T{i + 1}"
        defs.append(CornerDef(corner_id=cid, direction=c["direction"], s_start_m=round(a * ref.step_m, 1),
                              s_apex_m=round(apex * ref.step_m, 1), s_end_m=round(b * ref.step_m, 1),
                              radius_m=round(1.0 / max(abs(kappa[apex]), 1e-3), 1),
                              seg_start_m=round(cuts[i], 1), seg_end_m=round(cuts[i + 1], 1), segment_id=cid))
    return ref.model_copy(update=dict(corners=defs, corners_locked=True))


# ---------------------------------------------------------------------------
# Lap alignment
# ---------------------------------------------------------------------------

_FLOAT_CHANNELS = ["speeds_kmh", "lat_g", "long_g", "gyro_z", "steering_angles_deg", "curvature",
                   "grip_limit_speeds_kmh", "grip_utilization", "slip_angles_deg", "elevation_m",
                   "slope_pct", "vibration_rms_g", "psi_scores", "timestamps"]
_OPTIONAL_CHANNELS = ["heart_rates", "skin_temps_c", "gnss_cn0"]


def align_lap_to_reference(detail: LapDetail, ref: TrackReference) -> Optional[float]:
    """
    Re-grids a distance-based lap onto the reference station axis (2m), in place.
    Returns the median absolute lateral offset (m), or None if the lap cannot be aligned.
    """
    if detail.axis_type != "distance" or len(detail.latitudes) < 10:
        return None
    ref_xy = _to_enu(ref.latitudes, ref.longitudes, ref.origin_lat, ref.origin_lon)
    pts = _to_enu(detail.latitudes, detail.longitudes, ref.origin_lat, ref.origin_lon)
    s, off = project_onto_reference(pts, ref_xy)
    # Make the station strictly increasing for interpolation
    s = s + np.arange(len(s)) * 1e-6
    n_src = len(s)
    lap_len = s[-1]
    grid = np.arange(0.0, max(GRID_STEP_M * 2, lap_len), GRID_STEP_M)

    def interp(vals):
        return np.interp(grid, s, np.asarray(vals, dtype=float))

    for name in _FLOAT_CHANNELS:
        vals = getattr(detail, name)
        if vals and len(vals) == n_src:
            out = interp(vals)
            setattr(detail, name, [round(float(v), 3) for v in out])
    for name in _OPTIONAL_CHANNELS:
        vals = getattr(detail, name)
        if vals and len(vals) == n_src:
            ok = np.array([v is not None for v in vals])
            if ok.sum() >= 2:
                out = np.interp(grid, s[ok], np.asarray([v for v in vals if v is not None], dtype=float))
                setattr(detail, name, [int(round(v)) if name == "heart_rates" else round(float(v), 2) for v in out])
            else:
                setattr(detail, name, [None] * len(grid))
    if detail.corner_phases and len(detail.corner_phases) == n_src:
        idx = np.clip(np.searchsorted(s, grid), 0, n_src - 1)
        detail.corner_phases = [int(detail.corner_phases[i]) for i in idx]
    if len(detail.time_loss_rate_ms_per_m) == n_src:
        detail.time_loss_rate_ms_per_m = [round(float(v), 3) for v in interp(detail.time_loss_rate_ms_per_m)]
    detail.latitudes = [round(float(v), 7) for v in interp(detail.latitudes)]
    detail.longitudes = [round(float(v), 7) for v in interp(detail.longitudes)]
    detail.line_offset_m = [round(float(v), 2) for v in interp(off)]
    detail.distances = [round(float(g), 2) for g in grid]
    detail.reference_version = ref.version
    return float(np.median(np.abs(off)))


# ---------------------------------------------------------------------------
# Segment metrics
# ---------------------------------------------------------------------------

class _Segment:
    """One timing segment: one corner, or an S-bend group of corners sharing a segment."""
    def __init__(self, corners: List[CornerDef], is_first: bool, is_last: bool):
        self.corners = corners
        self.id = corners[0].segment_id or corners[0].corner_id
        self.seg_start = corners[0].seg_start_m
        self.seg_end = corners[0].seg_end_m
        self.core_start = corners[0].s_start_m
        self.core_end = corners[-1].s_end_m
        key = min(corners, key=lambda c: c.radius_m)     # tightest corner decides apex & inside
        self.apex = key.s_apex_m
        self.radius = key.radius_m
        self.inside_sign = 1.0 if key.direction == "Left" else -1.0
        self.direction = "-".join(c.direction for c in corners)
        self.is_first, self.is_last = is_first, is_last


def _segments_from_reference(ref: TrackReference) -> List[_Segment]:
    groups: List[List[CornerDef]] = []
    for c in ref.corners:
        sid = c.segment_id or c.corner_id
        if groups and (groups[-1][0].segment_id or groups[-1][0].corner_id) == sid:
            groups[-1].append(c)
        else:
            groups.append([c])
    return [_Segment(g, i == 0, i == len(groups) - 1) for i, g in enumerate(groups)]


def _lap_segment_metric(detail: LapDetail, seg: _Segment) -> Optional[SegmentLapMetric]:
    s = np.asarray(detail.distances, dtype=float)
    if len(s) < 5 or s[-1] < seg.seg_end - 4 * GRID_STEP_M:
        return None
    t = np.asarray(detail.timestamps, dtype=float)
    v = np.asarray(detail.speeds_kmh, dtype=float)
    off = np.asarray(detail.line_offset_m, dtype=float) if detail.line_offset_m else np.zeros(len(s))
    seg_end = min(seg.seg_end, s[-1])
    # Flying laps: the first segment starts and the last one ends exactly at the start/finish
    # crossing, so segment times add up to the gate-timed lap time.
    timed = detail.summary.is_valid and not detail.summary.is_out_lap and not detail.summary.is_in_lap
    t0 = t[0]
    t_a = t0 if seg.is_first else float(np.interp(seg.seg_start, s, t))
    t_b = t0 + detail.summary.lap_time if (seg.is_last and timed) else float(np.interp(seg_end, s, t))
    seg_time = t_b - t_a
    if seg_time <= 0:
        return None

    core = (s >= max(seg.seg_start, seg.core_start - 6)) & (s <= min(seg_end, seg.core_end + 6))
    if core.sum() < 2:
        return None
    i_min = int(np.flatnonzero(core)[np.argmin(v[core])])
    # Braking point: last point before the slowest one that is still within 1 km/h of the
    # pre-corner top speed (robust to small speed ripples along the straight)
    approach = np.flatnonzero((s >= seg.seg_start) & (np.arange(len(s)) <= i_min))
    v_peak = float(v[approach].max())
    i_brk = int(approach[np.flatnonzero(v[approach] >= v_peak - 1.0)[-1]])
    s_exit = min(seg.core_end + 15.0, seg_end)
    return SegmentLapMetric(
        lap_num=detail.lap_num, segment_time_s=round(seg_time, 3), loss_s=0.0,
        entry_speed_kmh=round(float(v[i_brk]), 1), brake_point_m=round(float(s[i_brk]), 1),
        min_speed_kmh=round(float(v[i_min]), 1), min_speed_s_m=round(float(s[i_min]), 1),
        exit_speed_kmh=round(float(np.interp(s_exit, s, v)), 1),
        apex_offset_m=round(float(np.interp(seg.apex, s, off)) * seg.inside_sign, 2))


def _median_metric(ms: List[SegmentLapMetric]) -> SegmentLapMetric:
    f = lambda k: round(float(np.median([getattr(m, k) for m in ms])), 3 if k in ("segment_time_s", "loss_s") else 1)
    return SegmentLapMetric(lap_num=-1, segment_time_s=f("segment_time_s"), loss_s=f("loss_s"),
                            entry_speed_kmh=f("entry_speed_kmh"), brake_point_m=f("brake_point_m"),
                            min_speed_kmh=f("min_speed_kmh"), min_speed_s_m=f("min_speed_s_m"),
                            exit_speed_kmh=f("exit_speed_kmh"),
                            apex_offset_m=round(float(np.median([m.apex_offset_m for m in ms])), 2))


def _differences(best: SegmentLapMetric, other: SegmentLapMetric) -> List[str]:
    """What the faster run did differently, limited to differences GNSS can resolve, most important first."""
    found = []  # (priority, text)
    dm = best.min_speed_kmh - other.min_speed_kmh
    if abs(dm) >= SPEED_DIFF_KMH:
        found.append((0, f"彎中最低速 {dm:+.1f} km/h"))
    dx = best.exit_speed_kmh - other.exit_speed_kmh
    if abs(dx) >= SPEED_DIFF_KMH:
        found.append((1, f"出彎速度 {dx:+.1f} km/h"))
    db = best.brake_point_m - other.brake_point_m
    if abs(db) >= BRAKE_DIFF_M:
        found.append((2, f"煞車點{'晚' if db > 0 else '早'}約 {abs(db):.0f}m"))
    de = best.entry_speed_kmh - other.entry_speed_kmh
    if abs(de) >= SPEED_DIFF_KMH:
        found.append((3, f"煞車前最高速 {de:+.1f} km/h"))
    dl = best.apex_offset_m - other.apex_offset_m
    if abs(dl) >= LINE_DIFF_M:
        found.append((4, f"彎心走線{'更貼內側' if dl > 0 else '更靠外側'}約 {abs(dl):.1f}m"))
    ds = best.min_speed_s_m - other.min_speed_s_m
    if abs(ds) >= BRAKE_DIFF_M:
        found.append((5, f"最低速點{'較晚' if ds > 0 else '較早'}約 {abs(ds):.0f}m"))
    return [t for _, t in sorted(found)[:MAX_DIFF_ITEMS]]


def _dir_zh(direction: str) -> str:
    parts = ["左" if d == "Left" else "右" for d in direction.split("-")]
    return (parts[0] + "彎") if len(parts) == 1 else ("".join(parts) + " S 彎")


def _corner_metrics_for_lap(lap_num: int, segments: List[SegmentStat]) -> List[CornerMetrics]:
    out = []
    for seg in segments:
        m = next((x for x in seg.laps if x.lap_num == lap_num), None)
        if m is None:
            continue
        b = seg.best
        diffs = _differences(b, m) if m.lap_num != b.lap_num else []
        if m.lap_num == b.lap_num:
            tip = f"{seg.corner_id} {_dir_zh(seg.direction)}：本圈即為此段最佳 ({m.segment_time_s:.2f}s)。"
        elif diffs:
            tip = (f"{seg.corner_id} {_dir_zh(seg.direction)} 慢 {m.loss_s:.2f}s：最佳那次 (L{b.lap_num}) "
                   + "、".join(diffs) + "。")
        else:
            tip = f"{seg.corner_id} {_dir_zh(seg.direction)} 慢 {m.loss_s:.2f}s，與最佳那次無可量測的明顯差異。"
        out.append(CornerMetrics(
            corner_id=seg.corner_id, direction=seg.direction,
            s_start_m=seg.seg_start_m, s_apex_m=seg.s_apex_m, s_exit_m=seg.seg_end_m,
            radius_m=seg.radius_m, time_loss_ms=round(m.loss_s * 1000.0, 1),
            brake_point_m=m.brake_point_m, brake_point_delta_m=round(m.brake_point_m - b.brake_point_m, 1),
            apex_speed_kmh=m.min_speed_kmh, apex_speed_delta_kmh=round(m.min_speed_kmh - b.min_speed_kmh, 1),
            apex_shift_m=round(m.min_speed_s_m - b.min_speed_s_m, 1),
            apex_type="—", line_offset_apex_m=m.apex_offset_m,
            exit_speed_kmh=m.exit_speed_kmh, exit_speed_delta_kmh=round(m.exit_speed_kmh - b.exit_speed_kmh, 1),
            coaching_tip=tip, seg_start_m=seg.seg_start_m, seg_end_m=seg.seg_end_m,
            segment_time_s=m.segment_time_s, entry_speed_kmh=m.entry_speed_kmh))
    return out


def corner_deltas_between(lap_a: LapDetail, lap_b: LapDetail) -> List[CornerMetrics]:
    """Per-corner A minus B from the stored segment metrics (both laps aligned to one reference)."""
    by_id = {c.corner_id: c for c in lap_b.corners}
    out = []
    for a in lap_a.corners:
        b = by_id.get(a.corner_id)
        if b is None or a.segment_time_s is None or b.segment_time_s is None:
            continue
        out.append(a.model_copy(update=dict(
            time_loss_ms=round((a.segment_time_s - b.segment_time_s) * 1000.0, 1),
            brake_point_delta_m=round((a.brake_point_m or 0) - (b.brake_point_m or 0), 1),
            apex_speed_delta_kmh=round(a.apex_speed_kmh - b.apex_speed_kmh, 1),
            exit_speed_delta_kmh=round(a.exit_speed_kmh - b.exit_speed_kmh, 1),
            apex_shift_m=round(a.s_apex_m - b.s_apex_m, 1))))
    return out


# ---------------------------------------------------------------------------
# Session enrichment & briefing
# ---------------------------------------------------------------------------

def _time_loss_rate(detail: LapDetail, best: LapDetail) -> List[float]:
    s = np.asarray(detail.distances, dtype=float)
    t = np.asarray(detail.timestamps, dtype=float) - detail.timestamps[0]
    sb = np.asarray(best.distances, dtype=float)
    tb = np.asarray(best.timestamps, dtype=float) - best.timestamps[0]
    delta = t - np.interp(s, sb, tb)
    rate = np.gradient(delta, s) * 1000.0 if len(s) >= 3 else np.zeros(len(s))
    if len(rate) >= 7:
        rate = savgol_filter(rate, 7, 1)
    return [round(float(r), 3) for r in rate]


def _session_physiology(summary: SessionSummary) -> None:
    summary.cardiac_drift_pct = DriverPhysiologyEngine().compute_session_cardiac_drift(summary.laps)
    trimps = [l.trimp_load for l in summary.laps if l.trimp_load is not None]
    summary.total_trimp = round(float(sum(trimps)), 2) if trimps else None
    psis = [l.peak_psi for l in summary.laps if l.peak_psi is not None]
    summary.peak_psi = round(float(max(psis)), 2) if psis else None
    summary.trail_braking_avg = None


def _clear_unmeasured(detail: LapDetail) -> None:
    s = detail.summary
    s.trail_braking_score = None
    s.coasting_time_ms = None
    s.scrub_loss_ms = None
    s.apex_miss_avg_meters = None


def enrich_session(summary: SessionSummary, lap_details: List[LapDetail], track: Optional[Track],
                   session_id: str, force_rebuild_reference: bool = False) -> Optional[SessionBriefing]:
    """
    Aligns laps to the track reference, fills per-lap corner metrics and session-level numbers,
    and returns the session briefing. Without a track (no start/finish gate) nothing is invented:
    corner analysis is cleared and None is returned.
    """
    from .lap_engine import format_lap_time

    _session_physiology(summary)
    for d in lap_details:
        _clear_unmeasured(d)

    ref = get_or_build_reference(track, lap_details, session_id, force_rebuild_reference) if track else None
    if ref is None:
        for d in lap_details:
            d.corners, d.coaching_insights = [], []
            d.summary.potential_gain_s, d.summary.top_coaching_tip = None, None
        summary.potential_time_gain_s = None
        summary.consistency_score = None
        summary.top_session_insights = []
        return None

    offsets: Dict[int, Optional[float]] = {d.lap_num: align_lap_to_reference(d, ref) for d in lap_details}

    flying = [d for d in lap_details if d.summary.is_valid and not d.summary.is_out_lap and not d.summary.is_in_lap]
    excluded: Dict[str, str] = {}
    best_time = min((d.summary.lap_time for d in flying), default=None)
    used: List[LapDetail] = []
    for d in lap_details:
        key = str(d.lap_num)
        if d.summary.is_out_lap:
            excluded[key] = "出場圈"
        elif d.summary.is_in_lap:
            excluded[key] = "進站圈"
        elif not d.summary.is_valid:
            excluded[key] = "無效圈"
        elif offsets.get(d.lap_num) is None:
            excluded[key] = "無法對齊參考線"
        elif offsets[d.lap_num] > MAX_ALIGN_OFFSET_M:
            excluded[key] = f"偏離參考線 (中位 {offsets[d.lap_num]:.1f}m)"
        elif best_time is not None and d.summary.lap_time > best_time * USED_LAP_FACTOR:
            excluded[key] = f"比最佳圈慢超過 {int((USED_LAP_FACTOR - 1) * 100)}% (暖胎/塞車)"
        else:
            used.append(d)

    best_detail = min(used, key=lambda d: d.summary.lap_time) if used else None

    segments: List[SegmentStat] = []
    seg_defs = _segments_from_reference(ref)
    measured: List[_Segment] = []
    for sd in seg_defs:
        metrics = [m for m in (_lap_segment_metric(d, sd) for d in used) if m is not None]
        if not metrics:
            continue
        measured.append(sd)
        best_m = min(metrics, key=lambda m: m.segment_time_s)
        for m in metrics:
            m.loss_s = round(m.segment_time_s - best_m.segment_time_s, 3)
        times = np.array([m.segment_time_s for m in metrics])
        segments.append(SegmentStat(
            corner_id=sd.id, direction=sd.direction, seg_start_m=sd.seg_start, seg_end_m=sd.seg_end,
            s_apex_m=sd.apex, radius_m=sd.radius, best_time_s=best_m.segment_time_s,
            best_lap_num=best_m.lap_num, median_time_s=round(float(np.median(times)), 3),
            std_time_s=round(float(np.std(times)), 3),
            median_loss_s=round(float(np.median(times) - best_m.segment_time_s), 3),
            best=best_m, median=_median_metric(metrics), laps=metrics))

    # Also measure excluded-but-aligned laps against the session segment bests (shown, not used for stats)
    used_nums = {d.lap_num for d in used}
    for d in lap_details:
        if d.lap_num in used_nums or offsets.get(d.lap_num) is None:
            continue
        for seg, sd in zip(segments, measured):
            m = _lap_segment_metric(d, sd)
            if m is not None:
                m.loss_s = round(m.segment_time_s - seg.best_time_s, 3)
                seg.laps.append(m)

    theoretical = round(sum(s.best_time_s for s in segments), 3) if segments else None
    if best_detail and segments:
        for seg in segments:
            seg.tip = _segment_tip(seg)
        for d in lap_details:
            d.corners = _corner_metrics_for_lap(d.lap_num, segments)
            d.time_loss_rate_ms_per_m = _time_loss_rate(d, best_detail) if d.reference_version else []
            ranked = sorted(d.corners, key=lambda c: c.time_loss_ms, reverse=True)
            d.coaching_insights = [c.coaching_tip for c in ranked[:3] if c.time_loss_ms > 0]
            if d.corners:
                d.summary.potential_gain_s = round(sum(c.time_loss_ms for c in d.corners) / 1000.0, 3)
                d.summary.top_coaching_tip = d.coaching_insights[0] if d.coaching_insights else None
            for i, sl in enumerate(summary.laps):
                if sl.lap_num == d.lap_num:
                    summary.laps[i] = d.summary

    used_times = np.array([d.summary.lap_time for d in used]) if used else np.array([])
    std = float(np.std(used_times)) if len(used_times) >= 2 else None
    summary.optimal_lap_time = theoretical
    summary.optimal_lap_time_str = format_lap_time(theoretical) if theoretical else None
    summary.potential_time_gain_s = (round(summary.best_lap_time - theoretical, 3)
                                     if theoretical and summary.best_lap_time else None)
    summary.consistency_score = round(float(np.clip(100.0 - std * 40.0, 0.0, 100.0)), 1) if std is not None else None

    focus = _focus_items(segments)
    summary.top_session_insights = [f"{f.headline} {f.target}" for f in focus]

    lap_trend = [LapTrendPoint(lap_num=l.lap_num, lap_time=l.lap_time, is_valid=l.is_valid,
                               used=l.lap_num in used_nums, avg_hr=l.avg_hr)
                 for l in summary.laps if not l.is_out_lap]

    return SessionBriefing(
        session_id=session_id, track_id=ref.track_id, track_name=summary.track_name,
        reference_version=ref.version, reference_length_m=ref.length_m,
        best_lap_num=summary.best_lap_num, best_lap_time=summary.best_lap_time,
        theoretical_best_s=theoretical, gap_to_theoretical_s=summary.potential_time_gain_s,
        consistency_score=summary.consistency_score, lap_time_std_s=round(std, 3) if std is not None else None,
        laps_used=[d.lap_num for d in used], laps_excluded=excluded, segments=segments, focus=focus,
        trend_notes=_trend_notes(used, summary), lap_trend=lap_trend, precision_note=PRECISION_NOTE)


def _segment_tip(seg: SegmentStat) -> str:
    diffs = _differences(seg.best, seg.median)
    if seg.median_loss_s < 0.03:
        return f"{seg.corner_id} 很穩定，平常與最佳只差 {seg.median_loss_s:.2f}s。"
    if diffs:
        return f"最佳那次 (L{seg.best.lap_num}) 比平常：" + "、".join(diffs) + "。"
    return "最佳那次與平常沒有可量測的單一差異，屬於整體節奏/一致性問題。"


def _focus_items(segments: List[SegmentStat]) -> List[FocusItem]:
    out = []
    for seg in sorted(segments, key=lambda s: s.median_loss_s, reverse=True)[:3]:
        if seg.median_loss_s < 0.03:
            continue
        b, m = seg.best, seg.median
        diffs = _differences(b, m)
        headline = f"{seg.corner_id} {_dir_zh(seg.direction)}：平常每圈比你自己的最佳段慢 {seg.median_loss_s:.2f}s"
        details = ([f"最佳那次 (L{b.lap_num}) 比平常 " + d for d in diffs] if diffs
                   else ["最佳那次與平常沒有可量測的單一差異，先求每圈做法一致"])
        details.append(f"此段時間：最佳 {b.segment_time_s:.2f}s／平常 {m.segment_time_s:.2f}s／標準差 {seg.std_time_s:.2f}s")
        target = (f"目標：煞車點約 {b.brake_point_m:.0f}m、彎中最低速 {b.min_speed_kmh:.0f} km/h、"
                  f"出彎 {b.exit_speed_kmh:.0f} km/h")
        out.append(FocusItem(corner_id=seg.corner_id, gain_s=seg.median_loss_s, headline=headline,
                             details=details, target=target))
    return out


def _trend_notes(used: List[LapDetail], summary: SessionSummary) -> List[str]:
    notes = []
    if len(used) >= 6:
        ordered = sorted(used, key=lambda d: d.lap_num)
        k = len(ordered) // 3
        early, late = ordered[:k], ordered[-k:]
        dt = float(np.median([d.summary.lap_time for d in late]) - np.median([d.summary.lap_time for d in early]))
        hr_e = [d.summary.avg_hr for d in early if d.summary.avg_hr]
        hr_l = [d.summary.avg_hr for d in late if d.summary.avg_hr]
        hr_txt = f"，平均心率 {np.mean(hr_e):.0f} → {np.mean(hr_l):.0f} bpm" if hr_e and hr_l else ""
        if abs(dt) >= 0.15:
            word = "變慢" if dt > 0 else "變快"
            notes.append(f"後段 {k} 圈比前段 {k} 圈{word} {abs(dt):.2f}s（中位數）{hr_txt}。")
        else:
            notes.append(f"前後段圈速持平（差 {dt:+.2f}s）{hr_txt}。")
    if summary.max_hr and summary.max_hr >= 190:
        notes.append(f"最高心率 {summary.max_hr} bpm，接近極限；中場記得放鬆握把與呼吸。")
    return notes


def compare_with_previous(cur: SessionBriefing, prev: SessionBriefing, prev_date: str) -> SessionBriefing:
    """Adds previous-session deltas when both briefings share the same track reference."""
    out = cur.model_copy(deep=True)
    out.previous_session = PreviousSessionRef(
        session_id=prev.session_id, date=prev_date, best_lap_time=prev.best_lap_time,
        theoretical_best_s=prev.theoretical_best_s,
        best_delta_s=round(cur.best_lap_time - prev.best_lap_time, 3) if cur.best_lap_time and prev.best_lap_time else None,
        theoretical_delta_s=(round(cur.theoretical_best_s - prev.theoretical_best_s, 3)
                             if cur.theoretical_best_s and prev.theoretical_best_s else None))
    prev_by_id = {s.corner_id: s for s in prev.segments}
    for seg in out.segments:
        p = prev_by_id.get(seg.corner_id)
        if p is not None:
            seg.prev_best_delta_s = round(seg.best_time_s - p.best_time_s, 3)
            seg.prev_median_delta_s = round(seg.median_time_s - p.median_time_s, 3)
    return out
