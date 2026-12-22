import math
from typing import List, Tuple, Optional, Dict
from ..models.schemas import TelemetryPoint, Gate, LapSummary, Track
from .gnss_trajectory import build_gnss_trajectory
from .kinematic_gate import KinematicGateCrossing

MIN_CROSSING_SPEED_MPS = 15.0 / 3.6     # Slower crossings are walking/pushing the kart
STATIONARY_MOVING_DIST_M = 30.0         # A lap slice with less driven distance than this is standing still

def ccw(A: Tuple[float, float], B: Tuple[float, float], C: Tuple[float, float]) -> float:
    return (C[1] - A[1]) * (B[0] - A[0]) - (B[1] - A[1]) * (C[0] - A[0])

def intersect_segments(p1: Tuple[float, float], p2: Tuple[float, float],
                       g1: Tuple[float, float], g2: Tuple[float, float]) -> Tuple[bool, float]:
    """
    Checks if segment p1->p2 intersects gate g1->g2.
    Returns (True, alpha) where alpha in [0, 1] is the interpolation fraction along p1->p2.
    Coordinates are (lon, lat) or (x, y).
    """
    # Quick bounding box check
    if max(p1[0], p2[0]) < min(g1[0], g2[0]) or min(p1[0], p2[0]) > max(g1[0], g2[0]):
        return False, 0.0
    if max(p1[1], p2[1]) < min(g1[1], g2[1]) or min(p1[1], p2[1]) > max(g1[1], g2[1]):
        return False, 0.0

    d1 = ccw(g1, g2, p1)
    d2 = ccw(g1, g2, p2)
    d3 = ccw(p1, p2, g1)
    d4 = ccw(p1, p2, g2)

    # Cross signs check
    if ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and \
       ((d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)):
        # Calculate intersection factor alpha along p1->p2
        denominator = d1 - d2
        if abs(denominator) < 1e-12:
            return False, 0.0
        alpha = d1 / denominator
        return True, max(0.0, min(1.0, alpha))
    return False, 0.0

def format_lap_time(seconds: float) -> str:
    if seconds <= 0:
        return "00:00.000"
    minutes = int(seconds // 60)
    rem_sec = seconds % 60
    return f"{minutes:02d}:{rem_sec:06.3f}"

def haversine_distance_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    R = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    a = math.sin(delta_phi / 2.0)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0)**2
    a = max(0.0, min(1.0, a))
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return R * c

def apply_track_gnss_calibration(points: List[TelemetryPoint], track: Optional[Track]) -> None:
    """
    Applies GNSS calibration offset (cal_dlat, cal_dlon) idempotently to telemetry points.
    All exported coordinates align with high-resolution satellite imagery asphalt.
    """
    if not track or (track.cal_dlat == 0.0 and track.cal_dlon == 0.0):
        return
    for p in points:
        if getattr(p, "_gnss_calibrated", False):
            continue
        if p.lat is not None:
            p.lat = round(p.lat + track.cal_dlat, 7)
        if p.lon is not None:
            p.lon = round(p.lon + track.cal_dlon, 7)
        p._gnss_calibrated = True

class LapSlicer:
    def __init__(self, track: Optional[Track] = None, min_lap_time_sec: float = 20.0, max_lap_time_sec: float = 180.0):
        self.track = track
        self.min_lap_time_sec = min_lap_time_sec
        self.max_lap_time_sec = max_lap_time_sec
        self.sf_gate = track.start_finish_gate if track else None
        self.sector_gates = track.sector_gates if track else []

    def slice_laps(self, points: List[TelemetryPoint]) -> Tuple[List[LapSummary], List[List[TelemetryPoint]]]:
        """
        Slices raw continuous points into individual laps based on Gate Crossing.
        Uses ES-EKF + RTS Smoother and KinematicGateCrossing for sub-millisecond precision.
        """
        if len(points) < 10:
            return [], []

        # Apply track GNSS calibration offset if track has calibration parameters
        if self.track and (self.track.cal_dlat != 0.0 or self.track.cal_dlon != 0.0):
            apply_track_gnss_calibration(points, self.track)

        # Check indoor stationary / GPS drift condition
        gps_pts = [p for p in points if p.lat is not None and p.lon is not None]
        is_stationary = False
        if gps_pts:
            lat0, lon0 = gps_pts[0].lat, gps_pts[0].lon
            net_disp = max(haversine_distance_meters(lat0, lon0, p.lat, p.lon) for p in gps_pts)
            raw_speeds = [p.speed_kmh if p.speed_kmh is not None else ((p.speed_mps or 0.0) * 3.6) for p in gps_pts]
            sorted_speeds = sorted(raw_speeds)
            p95_speed = sorted_speeds[int(len(sorted_speeds) * 0.95)] if sorted_speeds else 0.0
            if net_disp < 60.0 or (p95_speed < 10.0 and net_disp < 250.0):
                is_stationary = True
        else:
            is_stationary = True

        self.is_stationary = is_stationary
        self.fused_slices = []
        if is_stationary or not self.sf_gate:
            t_start = points[0].ts / 1000.0 if points[0].ts > 1e11 else points[0].ts
            t_end = points[-1].ts / 1000.0 if points[-1].ts > 1e11 else points[-1].ts
            duration = max(0.1, t_end - t_start)
            summary = self._build_lap_summary(1, duration, points, is_out=False, is_in=False, is_valid=True)
            return [summary], [points]

        # 1. GNSS Doppler-Hermite trajectory, one state per raw point (shared origin with gate solver)
        lat0, lon0 = gps_pts[0].lat, gps_pts[0].lon
        fused_states = build_gnss_trajectory(points, origin=(lat0, lon0))

        crossings: List[Dict] = []
        last_crossing_time = -9999.0
        # Crossing deadband: at least 20.0s (or min_lap_time_sec * 0.5) to reject intra-sector false triggers
        deadband_sec = max(20.0, self.min_lap_time_sec * 0.5)

        if fused_states:
            solver = KinematicGateCrossing(self.sf_gate, lat0, lon0)
            for i in range(len(fused_states) - 1):
                s1 = fused_states[i]
                s2 = fused_states[i+1]
                t_cross = solver.solve_crossing_time(s1, s2)
                # Walking the kart / pushing it back through the pit lane is not a lap
                if t_cross is not None and max(s1.speed_mps, s2.speed_mps) < MIN_CROSSING_SPEED_MPS:
                    t_cross = None
                if t_cross is not None:
                    if (t_cross - last_crossing_time) > deadband_sec:
                        crossings.append({
                            "index": i,
                            "timestamp": t_cross
                        })
                        last_crossing_time = t_cross
        else:
            # Fallback to 2D segment intersection
            g1 = (self.sf_gate.lon1, self.sf_gate.lat1)
            g2 = (self.sf_gate.lon2, self.sf_gate.lat2)
            for i in range(len(points) - 1):
                pt1 = points[i]
                pt2 = points[i+1]
                if pt1.lat is None or pt1.lon is None or pt2.lat is None or pt2.lon is None:
                    continue
                hit, alpha = intersect_segments((pt1.lon, pt1.lat), (pt2.lon, pt2.lat), g1, g2)
                if hit:
                    t1 = pt1.ts / 1000.0 if pt1.ts > 1e11 else pt1.ts
                    t2 = pt2.ts / 1000.0 if pt2.ts > 1e11 else pt2.ts
                    t_cross = t1 + alpha * (t2 - t1)
                    if (t_cross - last_crossing_time) > deadband_sec:
                        crossings.append({
                            "index": i,
                            "timestamp": t_cross
                        })
                        last_crossing_time = t_cross

        if not crossings:
            t_start = points[0].ts / 1000.0 if points[0].ts > 1e11 else points[0].ts
            t_end = points[-1].ts / 1000.0 if points[-1].ts > 1e11 else points[-1].ts
            duration = max(0.1, t_end - t_start)
            summary = self._build_lap_summary(1, duration, points, is_out=False, is_in=False, is_valid=True,
                                              fused=fused_states or None)
            self.fused_slices = [fused_states] if fused_states else []
            return [summary], [points]

        lap_summaries: List[LapSummary] = []
        lap_slices: List[List[TelemetryPoint]] = []

        def add_lap(summary: LapSummary, a: int, b: int) -> None:
            lap_summaries.append(summary)
            lap_slices.append(points[a:b])
            if fused_states:
                self.fused_slices.append(fused_states[a:b])

        def fused_range(a: int, b: int):
            return fused_states[a:b] if fused_states else None

        # Out-lap (before 1st crossing)
        first_cross = crossings[0]
        out_end = first_cross["index"] + 1
        if out_end > 1:
            t_start = points[0].ts / 1000.0 if points[0].ts > 1e11 else points[0].ts
            out_duration = first_cross["timestamp"] - t_start
            if out_duration > 5.0:
                add_lap(self._build_lap_summary(0, out_duration, points[:out_end], is_out=True, is_in=False,
                                                is_valid=False, fused=fused_range(0, out_end)), 0, out_end)

        # Timed Laps between consecutive crossings
        lap_counter = 1
        for k in range(len(crossings) - 1):
            c_start = crossings[k]
            c_end = crossings[k+1]
            lap_duration = c_end["timestamp"] - c_start["timestamp"]
            a, b = c_start["index"], c_end["index"] + 1

            pts = points[a:b]
            is_valid = (self.min_lap_time_sec <= lap_duration <= self.max_lap_time_sec)

            summary = self._build_lap_summary(lap_counter, lap_duration, pts, is_out=False, is_in=False,
                                              is_valid=is_valid, fused=fused_range(a, b))
            if self.sector_gates and is_valid:
                summary.sectors = self._calculate_sectors(pts, c_start["timestamp"], c_end["timestamp"], lat0, lon0,
                                                          fused=fused_range(a, b))
            add_lap(summary, a, b)
            lap_counter += 1

        # In-lap (after last crossing)
        last_cross = crossings[-1]
        a = last_cross["index"]
        if len(points) - a > 2:
            t_end = points[-1].ts / 1000.0 if points[-1].ts > 1e11 else points[-1].ts
            in_duration = t_end - last_cross["timestamp"]
            if in_duration > 5.0:
                add_lap(self._build_lap_summary(lap_counter, in_duration, points[a:], is_out=False, is_in=True,
                                                is_valid=False, fused=fused_range(a, len(points))), a, len(points))

        return lap_summaries, lap_slices

    slice_session = slice_laps

    def _calculate_sectors(self, pts: List[TelemetryPoint], lap_start_t: float, lap_end_t: float,
                           lat0: float = 0.0, lon0: float = 0.0, fused=None) -> List[float]:
        """Calculates split sector times using sector gates."""
        split_times = [lap_start_t]
        for gate in self.sector_gates:
            hit_t = None
            if fused:
                solver = KinematicGateCrossing(gate, lat0, lon0)
                for s1, s2 in zip(fused, fused[1:]):
                    t_hit = solver.solve_crossing_time(s1, s2)
                    if t_hit is not None and split_times[-1] < t_hit < lap_end_t:
                        hit_t = t_hit
                        break
            for i in range(len(pts) - 1 if hit_t is None else 0):
                p1 = (pts[i].lon, pts[i].lat)
                p2 = (pts[i+1].lon, pts[i+1].lat)
                if None in p1 or None in p2:
                    continue
                hit, alpha = intersect_segments(p1, p2, (gate.lon1, gate.lat1), (gate.lon2, gate.lat2))
                if hit:
                    t1 = pts[i].ts / 1000.0 if pts[i].ts > 1e11 else pts[i].ts
                    t2 = pts[i+1].ts / 1000.0 if pts[i+1].ts > 1e11 else pts[i+1].ts
                    hit_t = t1 + alpha * (t2 - t1)
                    break
            if hit_t is not None:
                split_times.append(hit_t)
            else:
                # Estimate evenly if gate was missed
                split_times.append(lap_start_t + (lap_end_t - lap_start_t) * (len(split_times) / (len(self.sector_gates) + 1)))

        split_times.append(lap_end_t)
        sectors = []
        for s in range(len(split_times) - 1):
            sec_time = max(0.1, round(split_times[s+1] - split_times[s], 3))
            sectors.append(sec_time)
        return sectors

    def _build_lap_summary(self, lap_num: int, duration: float, pts: List[TelemetryPoint],
                           is_out: bool, is_in: bool, is_valid: bool, fused=None) -> LapSummary:
        speeds = [p.speed_kmh if p.speed_kmh is not None else ((p.speed_mps or 0.0) * 3.6) for p in pts]
        if fused:
            # Path length of the GNSS trajectory; stationary GPS drift is already pinned out
            dist = 0.0
            for a, b in zip(fused, fused[1:]):
                dist += math.hypot(b.x - a.x, b.y - a.y)
        else:
            dist = 0.0
            for i in range(len(pts) - 1):
                if pts[i].lat and pts[i+1].lat and (pts[i].speed_mps or 0.0) > 1.0:
                    d = haversine_distance_meters(pts[i].lat, pts[i].lon, pts[i+1].lat, pts[i+1].lon)
                    if d < 50.0:
                        dist += d

        # Indoor / pit-standing slices: almost no driven distance
        if dist < STATIONARY_MOVING_DIST_M:
            top_speed = 0.0
            avg_speed = 0.0
            dist = 0.0
        else:
            top_speed = max(speeds) if speeds else 0.0
            avg_speed = sum(speeds) / len(speeds) if speeds else 0.0

        hrs = [p.hr for p in pts if p.hr is not None and p.hr > 40]
        avg_hr = round(sum(hrs) / len(hrs), 1) if hrs else None
        max_hr = max(hrs) if hrs else None

        # Max lateral G from the GNSS-kinematic chassis estimate (wrist accel is vibration-dominated)
        max_lat_g = round(max(abs(f.ay) for f in fused), 2) if fused else None

        t_start = pts[0].ts / 1000.0 if pts[0].ts > 1e11 else pts[0].ts
        t_end = pts[-1].ts / 1000.0 if pts[-1].ts > 1e11 else pts[-1].ts

        return LapSummary(
            lap_num=lap_num,
            lap_time=round(duration, 3),
            lap_time_str=format_lap_time(duration),
            is_valid=is_valid,
            is_out_lap=is_out,
            is_in_lap=is_in,
            sectors=[],
            top_speed_kmh=round(top_speed, 1),
            avg_speed_kmh=round(avg_speed, 1),
            avg_hr=avg_hr,
            max_hr=max_hr,
            max_lat_g=max_lat_g,
            distance_meters=round(dist, 1),
            start_ts=t_start,
            end_ts=t_end
        )
