import math
import numpy as np
from typing import List, Tuple, Dict, Optional
from scipy.signal import find_peaks, medfilt

class TrajectoryAnalyzer:
    """
    Analyzes racing trajectory geometry and kart vehicle dynamics:
    1. Curvature kappa(s), signed curvature, and corner radius R(s).
    2. Apex detection (corner apex locations and minimum cornering speeds).
    3. Theoretical tire grip limit speed profile v_limit(s) from asymmetric friction ellipse + slope load.
    4. Tire grip utilization score eta(s) in % (Asymmetric braking vs traction G-G-V envelope).
    5. Dynamic Chassis Slip Angle beta(s) in degrees.
    6. 5-State Corner Phase Segmentation & Trail-Braking Efficiency Score (0-100).
    7. Kerb Strike Detection from vertical vibration RMS peaks (> 0.35g).
    """
    def __init__(self, mu_tire: float = 1.75, max_lat_g: float = 2.2, max_long_g: float = 1.2,
                 max_brake_g: float = 1.65, max_accel_g: float = 0.95):
        self.mu = mu_tire
        self.max_lat_g = max_lat_g
        self.max_long_g = max_long_g
        self.max_brake_g = max_brake_g
        self.max_accel_g = max_accel_g
        self.g = 9.80665

    def analyze(self, x_coords: np.ndarray, y_coords: np.ndarray,
                speeds_kmh: np.ndarray, lat_g: np.ndarray, long_g: np.ndarray,
                distances_m: np.ndarray, gyro_z: Optional[np.ndarray] = None,
                slope_pct: Optional[np.ndarray] = None,
                vibration_rms_g: Optional[np.ndarray] = None) -> Dict:
        """
        Computes curvature, radius, theoretical limit speed, grip utilization,
        slip angles, corner phases, trail-braking score, and kerb strikes.
        """
        N = len(x_coords)
        if N < 5:
            return {
                "curvature": [0.0] * N,
                "signed_curvature": [0.0] * N,
                "radius_m": [999.0] * N,
                "grip_limit_speeds_kmh": [100.0] * N,
                "grip_utilization": [0.0] * N,
                "slip_angles_deg": [0.0] * N,
                "corner_phases": [0] * N,
                "trail_braking_score": 50.0,
                "kerb_strikes_count": 0,
                "apexes": []
            }

        x_arr = np.asarray(x_coords, dtype=float)
        y_arr = np.asarray(y_coords, dtype=float)
        spd_arr = np.asarray(speeds_kmh, dtype=float)
        lat_arr = np.asarray(lat_g, dtype=float)
        long_arr = np.asarray(long_g, dtype=float)
        dist_arr = np.asarray(distances_m, dtype=float)
        gz_arr = np.asarray(gyro_z, dtype=float) if (gyro_z is not None and len(gyro_z) == N) else np.zeros(N, dtype=float)
        slope_arr = np.asarray(slope_pct, dtype=float) if (slope_pct is not None and len(slope_pct) == N) else np.zeros(N, dtype=float)
        vib_arr = np.asarray(vibration_rms_g, dtype=float) if (vibration_rms_g is not None and len(vibration_rms_g) == N) else np.zeros(N, dtype=float)

        # 1. 1st and 2nd spatial derivatives along trajectory
        dx = np.gradient(x_arr)
        dy = np.gradient(y_arr)
        ddx = np.gradient(dx)
        ddy = np.gradient(dy)

        # 2. Signed & Unsigned Curvature kappa = (dx*ddy - dy*ddx) / (dx^2 + dy^2)^1.5
        denom = (dx * dx + dy * dy) ** 1.5
        has_spatial_motion = np.max(denom) > 1e-4
        denom_safe = np.where(denom < 1e-6, 1e-6, denom)
        if has_spatial_motion:
            signed_curv = (dx * ddy - dy * ddx) / denom_safe
        else:
            # Fallback kinematic curvature from yaw rate and speed when stationary/indoor
            v_mps_est = np.maximum(3.0, spd_arr / 3.6)
            signed_curv = np.radians(gz_arr) / v_mps_est

        if len(signed_curv) > 7:
            signed_curv = medfilt(signed_curv, kernel_size=5)
        curvature = np.abs(signed_curv)

        # 3. Corner Radius R = 1 / kappa
        radius_m = np.where(curvature > 1e-4, 1.0 / np.maximum(curvature, 1e-4), 999.0)

        # 4. Theoretical tire grip limit speed with longitudinal slope normal-load modulation
        slope_rad = np.arctan(slope_arr / 100.0)
        mu_eff = self.mu * np.cos(slope_rad)
        v_limit_mps = np.sqrt(np.maximum(0.1, mu_eff * self.g * radius_m))
        v_limit_kmh = np.minimum(105.0, v_limit_mps * 3.6)  # Cap at max straight speed

        # 5. Asymmetric Kart Friction Ellipse Utilization:
        # Braking envelope uses max_brake_g (1.65G), acceleration uses max_accel_g (0.95G)
        long_lim = np.where(long_arr < 0.0, self.max_brake_g, self.max_accel_g)
        long_ratio = long_arr / np.maximum(0.2, long_lim)
        lat_ratio = lat_arr / max(0.2, self.max_lat_g)
        grip_util = np.minimum(100.0, np.sqrt(long_ratio * long_ratio + lat_ratio * lat_ratio) * 100.0)

        # 6. Dynamic Chassis Slip Angle beta(s) in degrees
        v_mps = spd_arr / 3.6
        w_kin_dps = np.degrees(v_mps * signed_curv)
        yaw_rate_excess = gz_arr - w_kin_dps
        slip_angles = np.clip(0.18 * yaw_rate_excess + 1.8 * lat_arr, -18.0, 18.0)

        # 7. 5-State Corner Phase Segmentation & Trail-Braking Efficiency Score
        # 0: Straight, 1: Heavy Braking, 2: Trail-Braking, 3: Mid-Corner Apex, 4: Throttle Exit
        corner_phases: List[int] = []
        tb_scores: List[float] = []
        for i in range(N):
            lg = float(long_arr[i])
            ay_abs = abs(float(lat_arr[i]))
            if lg <= -0.12 and ay_abs >= 0.55:
                phase = 2  # Trail-Braking (simultaneous braking + turn-in)
                # Efficiency rewards operating near the combined friction ellipse boundary (65%-95%)
                tb_eff = min(100.0, max(20.0, float(grip_util[i]) * 1.15))
                tb_scores.append(tb_eff)
            elif lg <= -0.20 and ay_abs < 0.55:
                phase = 1  # Straight/Entry Braking
            elif abs(lg) < 0.18 and ay_abs >= 0.65:
                phase = 3  # Mid-Corner Apex
            elif lg >= 0.12 and ay_abs >= 0.35:
                phase = 4  # Corner Exit Acceleration
            elif ay_abs >= 0.45:
                phase = 3
            else:
                phase = 0  # Straight
            corner_phases.append(phase)

        if tb_scores:
            trail_braking_score = round(float(np.mean(tb_scores)), 1)
        else:
            # Estimate from overlap between braking points and rising lateral G
            braking_idx = np.where(long_arr < -0.15)[0]
            if len(braking_idx) > 0:
                overlap = np.mean(np.abs(lat_arr[braking_idx])) / max(0.5, float(np.max(np.abs(lat_arr))))
                trail_braking_score = round(float(np.clip(overlap * 85.0, 15.0, 88.0)), 1)
            else:
                trail_braking_score = 45.0

        # 8. Kerb Strikes Count from vertical vibration RMS peaks (> 0.35g)
        kerb_strikes_count = 0
        if len(vib_arr) >= 5:
            try:
                k_peaks, _ = find_peaks(vib_arr, height=0.35, distance=5)
                kerb_strikes_count = int(len(k_peaks))
            except Exception:
                kerb_strikes_count = 0

        # 9. Apex detection (local peaks of curvature where R < 35m)
        apexes = []
        try:
            peaks, _ = find_peaks(curvature, height=0.025, distance=12)
            for p in peaks:
                apexes.append({
                    "index": int(p),
                    "distance_m": round(float(dist_arr[p]), 1) if p < len(dist_arr) else 0.0,
                    "direction": "Left" if signed_curv[p] >= 0.0 else "Right",
                    "radius_m": round(float(radius_m[p]), 1),
                    "actual_speed_kmh": round(float(spd_arr[p]), 1) if p < len(spd_arr) else 0.0,
                    "limit_speed_kmh": round(float(v_limit_kmh[p]), 1),
                    "speed_delta_kmh": round(float(spd_arr[p] - v_limit_kmh[p]), 1) if p < len(spd_arr) else 0.0
                })
        except Exception:
            pass

        return {
            "curvature": [round(float(k), 5) for k in curvature],
            "signed_curvature": [round(float(k), 5) for k in signed_curv],
            "radius_m": [round(float(r), 1) for r in radius_m],
            "grip_limit_speeds_kmh": [round(float(v), 1) for v in v_limit_kmh],
            "grip_utilization": [round(float(u), 1) for u in grip_util],
            "slip_angles_deg": [round(float(b), 2) for b in slip_angles],
            "corner_phases": corner_phases,
            "trail_braking_score": trail_braking_score,
            "kerb_strikes_count": kerb_strikes_count,
            "apexes": apexes
        }
