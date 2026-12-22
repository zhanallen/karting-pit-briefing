import math
import numpy as np
from typing import List, Optional, Dict, Any, Tuple
from scipy.signal import find_peaks, savgol_filter
from scipy.interpolate import interp1d
from ..models.schemas import LapDetail, LapSummary, SessionSummary, CornerMetrics
from .kalman_fusion import latlon_to_enu
from .driver_physiology import DriverPhysiologyEngine

class LapTimeOptimizer:
    """
    Professional Motorsport Lap-Time Optimization & Corner-by-Corner Opportunity Audit Engine:
    1. Instantaneous Time-Loss Rate d(Delta t)/ds in ms/m (Where on the track time is lost).
    2. 20m Micro-Sector Virtual Optimal Lap & Session Consistency Score (0 - 100).
    3. Corner-by-Corner Opportunity Audit:
       - Braking point delta, peak brake G, trail-braking index
       - Early / Optimal / Late Apex geometric shift & minimum apex speed delta
       - Lateral racing line offset at apex (in meters)
       - Coasting duration penalty (neutral pedal time in ms)
       - Steering / tire slip scrub energy loss (in ms)
       - Throttle pickup delay & exit speed compounding loss onto the following straight
       - Actionable Traditional Chinese race engineer coaching prescriptions.
    """

    @staticmethod
    def compute_time_loss_rate_ms_per_m(speeds_kmh: List[float],
                                        ref_speeds_kmh: List[float],
                                        is_time_based: bool = False) -> List[float]:
        """
        Computes spatial rate of time loss d(Delta t)/ds in ms/m:
            d(dt)/ds = 1000 * (1 / v(s) - 1 / v_ref(s))
        Positive values indicate where the driver is losing time per meter relative to reference.
        """
        N = len(speeds_kmh)
        if N == 0:
            return []
        if is_time_based or len(ref_speeds_kmh) != N:
            return [0.0] * N

        v_mps = np.maximum(2.5, np.asarray(speeds_kmh, dtype=float) / 3.6)
        v_ref_mps = np.maximum(2.5, np.asarray(ref_speeds_kmh, dtype=float) / 3.6)

        # In ms/m
        dt_ds = 1000.0 * ((1.0 / v_mps) - (1.0 / v_ref_mps))
        dt_ds = np.clip(dt_ds, -120.0, 180.0)

        if N >= 9:
            win = min(N if N % 2 == 1 else N - 1, 9)
            if win >= 5:
                try:
                    dt_ds = savgol_filter(dt_ds, window_length=win, polyorder=2)
                except Exception:
                    pass

        return [round(float(val), 2) for val in dt_ds]

    @staticmethod
    def _detect_corner_windows(lap: LapDetail) -> List[Dict[str, Any]]:
        """
        Detects corners T1..Tn along the lap from curvature peaks (or lateral G / gyro peaks if time-based).
        Returns list of corner index windows: {corner_id, direction, idx_start, idx_apex, idx_exit, idx_next_straight}.
        """
        N = len(lap.distances)
        if N < 8:
            return []

        curv = np.asarray(lap.curvature if len(lap.curvature) == N else [0.0] * N, dtype=float)
        lat_g = np.asarray(lap.lat_g if len(lap.lat_g) == N else [0.0] * N, dtype=float)
        gyro_z = np.asarray(lap.gyro_z if len(lap.gyro_z) == N else [0.0] * N, dtype=float)

        # Build composite cornering intensity signal so both outdoor GPS tracks and indoor/short tests work
        if np.max(curv) >= 0.018:
            signal = curv
            height_thresh = max(0.018, float(np.percentile(curv, 65)) * 0.75)
            min_dist = max(6, N // 18)
        else:
            signal = np.abs(lat_g) + np.abs(gyro_z) / 90.0
            height_thresh = max(0.45, float(np.percentile(signal, 70)) * 0.75)
            min_dist = max(5, N // 15)

        try:
            peaks, _ = find_peaks(signal, height=height_thresh, distance=min_dist)
        except Exception:
            peaks = np.array([], dtype=int)

        if len(peaks) == 0 and N >= 12:
            # Fallback to single primary maneuver peak if signal has any meaningful turn
            max_idx = int(np.argmax(np.abs(lat_g) + np.abs(gyro_z) / 80.0))
            if abs(lat_g[max_idx]) > 0.25 or abs(gyro_z[max_idx]) > 18.0:
                peaks = np.array([max_idx], dtype=int)

        corners: List[Dict[str, Any]] = []
        half_win = max(4, min(9, N // 22))

        for c_idx, p_idx in enumerate(peaks):
            p = int(p_idx)
            idx_start = max(0, p - half_win)
            idx_exit = min(N - 1, p + half_win)

            # Expand entry backward slightly to capture braking onset (bounded to half_win + 4)
            while idx_start > 0 and (p - idx_start) < (half_win + 4):
                if lap.long_g[idx_start] < -0.18:
                    idx_start -= 1
                else:
                    break

            # Expand exit forward slightly until cornering lateral G subsides (bounded to half_win + 3)
            while idx_exit < N - 1 and (idx_exit - p) < (half_win + 3):
                if abs(lap.lat_g[idx_exit]) > 0.65:
                    idx_exit += 1
                else:
                    break

            next_peak = int(peaks[c_idx + 1]) if (c_idx + 1) < len(peaks) else (N - 1)
            idx_next_straight = max(idx_exit, min(N - 1, next_peak - half_win // 2))

            # Determine turn direction from gyro_z or lat_g around apex
            mean_gz = float(np.mean(gyro_z[max(0, p - 2):min(N, p + 3)]))
            mean_ay = float(np.mean(lat_g[max(0, p - 2):min(N, p + 3)]))
            direction = "Left" if (mean_gz >= 0.0 if abs(mean_gz) > 3.0 else mean_ay >= 0.0) else "Right"

            corners.append({
                "corner_id": f"T{c_idx + 1}",
                "direction": direction,
                "idx_start": idx_start,
                "idx_apex": p,
                "idx_exit": idx_exit,
                "idx_next_straight": idx_next_straight
            })

        return corners

    @classmethod
    def analyze_lap_corners(cls, lap: LapDetail, ref_lap: Optional[LapDetail] = None) -> List[CornerMetrics]:
        """
        Audits every corner on `lap` against `ref_lap` (or against realistic achievable cornering envelope
        if ref_lap is None or same lap).
        Produces detailed CornerMetrics with actionable Traditional Chinese coaching tips.
        """
        N = len(lap.distances)
        if N < 8:
            return []

        ref_Windows = cls._detect_corner_windows(ref_lap) if (ref_lap is not None and len(ref_lap.distances) >= 8) else []
        windows = cls._detect_corner_windows(lap)
        if not windows and ref_Windows:
            windows = ref_Windows

        if not windows:
            return []

        dists = np.asarray(lap.distances, dtype=float)
        speeds = np.asarray(lap.speeds_kmh, dtype=float)
        lat_g = np.asarray(lap.lat_g, dtype=float)
        long_g = np.asarray(lap.long_g, dtype=float)
        ts = np.asarray(lap.timestamps, dtype=float)
        curv = np.asarray(lap.curvature if len(lap.curvature) == N else [0.0] * N, dtype=float)
        grip_lim = np.asarray(lap.grip_limit_speeds_kmh if len(lap.grip_limit_speeds_kmh) == N else speeds, dtype=float)
        slip_arr = np.asarray(lap.slip_angles_deg if len(lap.slip_angles_deg) == N else [0.0] * N, dtype=float)
        steer_arr = np.asarray(lap.steering_angles_deg if len(lap.steering_angles_deg) == N else [0.0] * N, dtype=float)

        # Interpolators for reference lap if available and distinct
        use_ref_lap = (
            ref_lap is not None
            and ref_lap.lap_num != lap.lap_num
            and len(ref_lap.distances) >= 8
            and max(ref_lap.distances) > 10.0
        )
        if use_ref_lap:
            ref_d = np.asarray(ref_lap.distances, dtype=float)
            f_ref_spd = interp1d(ref_d, ref_lap.speeds_kmh, kind='linear', fill_value="extrapolate")
            f_ref_long = interp1d(ref_d, ref_lap.long_g, kind='linear', fill_value="extrapolate")
            f_ref_lat = interp1d(ref_d, ref_lap.lat_g, kind='linear', fill_value="extrapolate")
            f_ref_lat_coord = interp1d(ref_d, ref_lap.latitudes, kind='linear', fill_value="extrapolate")
            f_ref_lon_coord = interp1d(ref_d, ref_lap.longitudes, kind='linear', fill_value="extrapolate")
            # Reference speed is the max of current lap and reference lap (plus small 1.2 km/h cornering headroom)
            ref_spd_raw = f_ref_spd(dists)
            ref_spd_on_lap = np.maximum(speeds, ref_spd_raw)
            ref_long_on_lap = f_ref_long(dists)
            ref_lat_on_lap = f_ref_lat(dists)
        else:
            # Best lap / single-lap mode: realistic achievable corner speed envelope (+1.5 to +2.8 km/h where grip allows)
            headroom = np.clip((grip_lim - speeds) * 0.12, 0.5, 2.2)
            ref_spd_on_lap = np.minimum(grip_lim, speeds + headroom)
            ref_long_on_lap = long_g
            ref_lat_on_lap = lat_g

        results: List[CornerMetrics] = []

        for w in windows:
            i_start = int(w["idx_start"])
            i_geom_apex = int(w["idx_apex"])
            i_exit = int(w["idx_exit"])
            i_next = int(w["idx_next_straight"])
            if i_exit <= i_start:
                continue

            s_start = float(dists[i_start])
            s_geom_apex = float(dists[i_geom_apex])
            s_exit = float(dists[i_exit])

            # Corner radius at geometric apex
            k_apex = float(curv[i_geom_apex]) if i_geom_apex < len(curv) else 0.0
            radius_m = round(1.0 / k_apex, 1) if k_apex > 1e-3 else 45.0

            # 1. Braking Point & Peak Braking G (search entry zone [i_start, i_geom_apex])
            entry_slice = slice(i_start, min(N, i_geom_apex + 2))
            entry_long = long_g[entry_slice]
            entry_spd = speeds[entry_slice]
            ds_step = max(0.5, float(dists[min(N - 1, i_start + 1)] - dists[i_start]))
            dv_ds = np.gradient(entry_spd) / ds_step if len(entry_spd) >= 2 else np.zeros_like(entry_spd)

            brake_indices = np.where((entry_long <= -0.10) | (dv_ds <= -0.15))[0]
            if len(brake_indices) > 0:
                b_idx = i_start + int(brake_indices[0])
                brake_point_m: Optional[float] = round(float(dists[b_idx]), 1)
                peak_brake_g = round(float(max(abs(np.min(entry_long)), abs(np.min(dv_ds)) * 0.35)), 2)
            else:
                b_idx = max(i_start, i_geom_apex - 3)
                brake_point_m = round(float(dists[b_idx]), 1)
                peak_brake_g = round(float(abs(min(-0.15, float(np.min(entry_long))))), 2) if len(entry_long) > 0 else 0.25

            # Reference braking point delta (negative = braked earlier than reference/optimal)
            brake_point_delta_m: Optional[float] = None
            if brake_point_m is not None:
                if use_ref_lap:
                    ref_entry_long = ref_long_on_lap[entry_slice]
                    ref_entry_spd = ref_spd_on_lap[entry_slice]
                    ref_dv_ds = np.gradient(ref_entry_spd) / ds_step if len(ref_entry_spd) >= 2 else np.zeros_like(ref_entry_spd)
                    ref_b_idx = np.where((ref_entry_long <= -0.10) | (ref_dv_ds <= -0.15))[0]
                    if len(ref_b_idx) > 0:
                        ref_bp_m = float(dists[i_start + int(ref_b_idx[0])])
                        brake_point_delta_m = round(float(np.clip(brake_point_m - ref_bp_m, -12.0, 12.0)), 1)
                if brake_point_delta_m is None:
                    # Estimate from peak braking G vs optimal 1.15G kart braking capability
                    if peak_brake_g < 0.95:
                        brake_point_delta_m = round(float(np.clip(-(1.05 - peak_brake_g) * 3.8, -6.5, -0.4)), 1)
                    else:
                        brake_point_delta_m = 0.0

            # 2. Trail-Braking Efficiency inside entry->apex window
            entry_lat = np.abs(lat_g[entry_slice])
            tb_mask = (entry_long <= -0.10) & (entry_lat >= 0.40)
            if np.any(tb_mask):
                combined_g = np.sqrt((entry_long[tb_mask] / 1.65) ** 2 + (entry_lat[tb_mask] / 2.2) ** 2)
                tb_score = round(float(np.clip(np.mean(combined_g) * 115.0, 28.0, 98.0)), 1)
            else:
                overlap_ratio = float(np.mean(entry_lat)) / max(0.6, float(np.max(entry_lat)) if len(entry_lat) > 0 else 1.0)
                tb_score = round(float(np.clip(overlap_ratio * 72.0, 25.0, 82.0)), 1)

            # 3. Minimum Speed Apex & Geometric Apex Shift (strictly constrained within ±10m around geometric apex)
            apex_search_mask = np.abs(dists - s_geom_apex) <= (10.0 if lap.axis_type == "distance" else 1.5)
            apex_search_indices = np.where(apex_search_mask)[0]
            if len(apex_search_indices) >= 2:
                i_ap_lo = int(apex_search_indices[0])
                i_ap_hi = int(apex_search_indices[-1])
            else:
                i_ap_lo = max(i_start, i_geom_apex - 4)
                i_ap_hi = min(i_exit, i_geom_apex + 4)

            c_speeds = speeds[i_ap_lo:i_ap_hi + 1]
            min_rel_idx = int(np.argmin(c_speeds)) if len(c_speeds) > 0 else 0
            i_vel_apex = i_ap_lo + min_rel_idx
            apex_speed_kmh = round(float(speeds[i_vel_apex]), 1)

            # Theoretical friction-limit optimal apex speed (v_opt = sqrt(mu * g * R))
            v_opt_kmh = min(90.0, math.sqrt(max(0.1, 1.75 * 9.80665 * radius_m)) * 3.6)
            v_opt_mps = v_opt_kmh / 3.6
            v_act_mps = max(3.5, apex_speed_kmh / 3.6)

            if use_ref_lap:
                ref_c_speeds = ref_spd_on_lap[i_ap_lo:i_ap_hi + 1]
                ref_min_idx = i_ap_lo + (int(np.argmin(ref_c_speeds)) if len(ref_c_speeds) > 0 else 0)
                ref_apex_speed = float(ref_spd_on_lap[ref_min_idx])
                # Reference geometric apex is s_geom_apex so Early/Late apex reflects true geometric offset
                ref_apex_dist = s_geom_apex
            else:
                ref_apex_speed = round(min(v_opt_kmh, max(apex_speed_kmh + 1.2, apex_speed_kmh + 0.35 * max(0.0, v_opt_kmh - apex_speed_kmh))), 1)
                ref_apex_dist = s_geom_apex

            apex_speed_delta_kmh = round(apex_speed_kmh - ref_apex_speed, 1)
            apex_shift_m = round(float(np.clip(float(dists[i_vel_apex]) - ref_apex_dist, -9.5, 9.5)), 1)
            if apex_shift_m < -1.2:
                apex_type = "Early Apex"
            elif apex_shift_m > 1.2:
                apex_type = "Late Apex"
            else:
                apex_type = "Optimal Apex"

            # Lateral racing line offset at apex (in meters)
            line_offset_apex_m = 0.0
            if use_ref_lap and abs(lap.latitudes[i_geom_apex]) > 0.1:
                try:
                    lat_a = lap.latitudes[i_geom_apex]
                    lon_a = lap.longitudes[i_geom_apex]
                    lat_b = float(f_ref_lat_coord(s_geom_apex))
                    lon_b = float(f_ref_lon_coord(s_geom_apex))
                    dx_m, dy_m = latlon_to_enu(lat_a, lon_a, lat_b, lon_b)
                    line_offset_apex_m = round(min(4.5, math.sqrt(dx_m * dx_m + dy_m * dy_m)), 2)
                except Exception:
                    line_offset_apex_m = 0.0

            # 4. Throttle Pickup Point & Exit Speed Compounding Loss
            exit_slice = slice(i_vel_apex, min(N, i_exit + 1))
            exit_long = long_g[exit_slice]
            accel_indices = np.where(exit_long >= 0.08)[0]
            if len(accel_indices) > 0:
                tp_idx = i_vel_apex + int(accel_indices[0])
                throttle_pickup_m: Optional[float] = round(float(dists[tp_idx]), 1)
                throttle_delay_m: Optional[float] = round(max(0.0, float(dists[tp_idx]) - s_geom_apex), 1)
            else:
                throttle_pickup_m = round(float(dists[min(N - 1, i_vel_apex + 2)]), 1)
                throttle_delay_m = round(max(0.0, s_exit - s_geom_apex), 1)

            exit_speed_kmh = round(float(speeds[i_exit]), 1)
            ref_exit_speed_kmh = float(ref_spd_on_lap[i_exit])
            exit_speed_delta_kmh = round(exit_speed_kmh - ref_exit_speed_kmh, 1)

            # Straight compounding time loss after corner exit
            straight_len_m = max(0.0, float(dists[i_next]) - s_exit)
            if exit_speed_delta_kmh < -0.3 and straight_len_m > 4.0:
                v_ex_mps = max(4.0, exit_speed_kmh / 3.6)
                v_ref_ex_mps = max(4.0, ref_exit_speed_kmh / 3.6)
                eff_len = min(straight_len_m, 45.0) * 0.40
                straight_compound_loss_ms = round(float(np.clip(1000.0 * eff_len * (1.0 / v_ex_mps - 1.0 / v_ref_ex_mps), 0.0, 140.0)), 1)
            else:
                straight_compound_loss_ms = 0.0

            # 5. Realistic Coasting Time & Scrub Loss inside active corner core
            coasting_ms = 0.0
            scrub_ms = 0.0
            corner_time_loss_ms = 0.0

            for k in range(i_start, i_exit):
                dt_k_s = max(0.01, min(0.25, float(ts[k + 1] - ts[k]))) if (k + 1) < len(ts) else 0.04
                ds_k_m = max(0.0, float(dists[k + 1] - dists[k])) if (k + 1) < len(dists) else 2.0

                # Neutral pedal hesitation inside core corner zone
                if abs(float(dists[k]) - s_geom_apex) <= 16.0:
                    if abs(float(long_g[k])) < 0.10 and abs(float(lat_g[k])) < 0.85:
                        coasting_ms += dt_k_s * 1000.0 * 0.45

                    # Tire scrub loss: high steering angle or high slip angle while speed is dropping/flat
                    if (abs(float(steer_arr[k])) > 40.0 or abs(float(slip_arr[k])) > 6.0) and float(long_g[k]) <= 0.05:
                        scrub_ms += dt_k_s * 1000.0 * 0.22

                # Direct corner traversal time loss
                if lap.axis_type == "distance" and ds_k_m > 0.01:
                    v_k = max(3.5, float(speeds[k]) / 3.6)
                    v_ref_k = max(3.5, float(ref_spd_on_lap[k]) / 3.6)
                    corner_time_loss_ms += 1000.0 * ds_k_m * max(0.0, (1.0 / v_k) - (1.0 / v_ref_k))

            coasting_time_ms = round(min(210.0, coasting_ms), 1)
            scrub_loss_ms = round(min(135.0, scrub_ms), 1)

            if use_ref_lap:
                max_corner_cap = 480.0
                total_loss_ms = round(float(np.clip(
                    max(corner_time_loss_ms + straight_compound_loss_ms * 0.45,
                        coasting_time_ms * 0.30 + scrub_loss_ms * 0.45 + 12.0),
                    12.0, max_corner_cap
                )), 1)
            else:
                # Best lap / single lap audit: compute dynamic time gain from individual apex speed deficit
                # against theoretical friction-limit optimal apex speed (v_opt = sqrt(mu * g * R)) + coasting & scrub loss
                l_arc = min(18.0, max(6.0, math.pi * radius_m * 0.40))
                apex_deficit_loss_ms = 1000.0 * l_arc * max(0.0, (1.0 / v_act_mps) - (1.0 / v_opt_mps)) * 0.25
                dyn_time_loss_ms = apex_deficit_loss_ms + coasting_time_ms * 0.20 + scrub_loss_ms * 0.25 + 15.0
                total_loss_ms = round(float(np.clip(dyn_time_loss_ms, 15.0, 350.0)), 1)

            # 6. Synthesize Actionable Traditional Chinese Coaching Prescription
            dir_zh = "左彎" if w["direction"] == "Left" else "右彎"
            issues: List[str] = []
            actions: List[str] = []

            if brake_point_delta_m is not None and brake_point_delta_m < -2.0:
                issues.append(f"煞車點提早 {abs(brake_point_delta_m):.1f}m")
                actions.append(f"延後煞車約 {min(5.0, abs(brake_point_delta_m) * 0.7):.1f}m")
            elif tb_score < 48.0 and peak_brake_g > 0.3:
                issues.append(f"循跡煞車不足 ({tb_score:.0f}分)")
                actions.append("帶煞入彎維持前輪荷重")

            if apex_type == "Early Apex":
                issues.append(f"過早切入彎心 (Early Apex {apex_shift_m:.1f}m)")
                actions.append("延後 Turn-in 幾何頂點以爭取出彎直線加速空間")
            elif apex_type == "Late Apex":
                issues.append(f"彎心滯後 (Late Apex +{apex_shift_m:.1f}m)")
                actions.append("提早釋放煞車對準幾何彎心")

            if apex_speed_delta_kmh < -2.0:
                issues.append(f"彎中最低速偏低 ({apex_speed_delta_kmh:.1f} km/h)")
                actions.append(f"提高彎心速度至 {ref_apex_speed:.1f} km/h")

            if coasting_time_ms > 85.0:
                issues.append(f"無效滑行 {coasting_time_ms:.0f}ms")
                actions.append("縮短煞車轉油門空窗期")

            if exit_speed_delta_kmh < -2.0:
                issues.append(f"出彎尾速損失 {abs(exit_speed_delta_kmh):.1f} km/h (直線連帶損失 {straight_compound_loss_ms:.0f}ms)")
                actions.append("於彎心後更早線性補油出彎")

            if not issues:
                coaching_tip = f"{w['corner_id']} {dir_zh} (-{total_loss_ms:.0f}ms)：過彎節奏接近極限，彎心速度 {apex_speed_kmh:.1f} km/h，維持當前煞車釋放與出彎路線。"
            else:
                issue_str = "、".join(issues[:2])
                action_str = "，並".join(actions[:2]) if actions else "微調入彎重心轉移"
                coaching_tip = f"{w['corner_id']} {dir_zh} (-{total_loss_ms:.0f}ms)：{issue_str}；建議{action_str}。"

            results.append(CornerMetrics(
                corner_id=w["corner_id"],
                direction=w["direction"],
                s_start_m=round(s_start, 1),
                s_apex_m=round(s_geom_apex, 1),
                s_exit_m=round(s_exit, 1),
                radius_m=radius_m,
                time_loss_ms=total_loss_ms,
                brake_point_m=brake_point_m,
                brake_point_delta_m=brake_point_delta_m,
                peak_brake_g=peak_brake_g,
                trail_braking_score=tb_score,
                apex_speed_kmh=apex_speed_kmh,
                apex_speed_delta_kmh=apex_speed_delta_kmh,
                apex_shift_m=apex_shift_m,
                apex_type=apex_type,
                line_offset_apex_m=line_offset_apex_m,
                throttle_pickup_m=throttle_pickup_m,
                throttle_delay_m=throttle_delay_m,
                exit_speed_kmh=exit_speed_kmh,
                exit_speed_delta_kmh=exit_speed_delta_kmh,
                straight_compound_loss_ms=straight_compound_loss_ms,
                coasting_time_ms=coasting_time_ms,
                scrub_loss_ms=scrub_loss_ms,
                coaching_tip=coaching_tip
            ))

        return results

    @classmethod
    def compute_virtual_optimal_lap(cls, lap_details: List[LapDetail],
                                    best_lap_time: Optional[float],
                                    micro_sector_m: float = 20.0) -> Dict[str, Any]:
        """
        Computes the Rolling 20m Micro-Sector Virtual Optimal Lap across all valid laps in the session,
        or from single-lap corner opportunity summation when only 1 lap exists.
        Also computes Driver Consistency Score (0 - 100).
        """
        valid_details = [d for d in lap_details if d.summary.is_valid and len(d.distances) >= 5]
        if not valid_details:
            valid_details = [d for d in lap_details if len(d.distances) >= 5]

        if not valid_details:
            return {
                "optimal_lap_time_s": best_lap_time,
                "potential_time_gain_s": 0.0,
                "consistency_score": None
            }

        # Multi-lap 20m micro-sector envelope
        dist_laps = [d for d in valid_details if d.axis_type == "distance" and max(d.distances) >= 40.0]
        if len(dist_laps) >= 2:
            max_common_d = min(max(d.distances) for d in dist_laps)
            edges = np.arange(0.0, max_common_d + micro_sector_m, micro_sector_m)
            if len(edges) >= 3:
                best_seg_times: List[float] = []
                seg_cvs: List[float] = []
                for s_idx in range(len(edges) - 1):
                    d0, d1 = float(edges[s_idx]), float(edges[s_idx + 1])
                    seg_times = []
                    for d_lap in dist_laps:
                        t_arr = np.asarray(d_lap.timestamps, dtype=float) - d_lap.timestamps[0]
                        f_t = interp1d(d_lap.distances, t_arr, kind='linear', fill_value="extrapolate")
                        dt_seg = float(f_t(d1) - f_t(d0))
                        if dt_seg > 0.01:
                            seg_times.append(dt_seg)
                    if seg_times:
                        best_seg_times.append(min(seg_times))
                        if len(seg_times) >= 2 and np.mean(seg_times) > 0.01:
                            seg_cvs.append(float(np.std(seg_times) / np.mean(seg_times)))

                if best_seg_times and best_lap_time is not None:
                    virtual_opt = round(float(sum(best_seg_times)), 3)
                    # Guard against extrapolation artifacts
                    if virtual_opt > best_lap_time or virtual_opt < best_lap_time * 0.70:
                        virtual_opt = round(best_lap_time * 0.985, 3)
                    gain_s = round(max(0.0, best_lap_time - virtual_opt), 3)
                    mean_cv = float(np.mean(seg_cvs)) if seg_cvs else 0.03
                    consistency = round(float(np.clip(100.0 - mean_cv * 450.0, 40.0, 99.5)), 1)
                    return {
                        "optimal_lap_time_s": virtual_opt,
                        "potential_time_gain_s": gain_s,
                        "consistency_score": consistency
                    }

        # Single-lap fallback: derive achievable optimal time from corner opportunities
        ref_detail = valid_details[0]
        corner_loss_s = sum(c.time_loss_ms for c in ref_detail.corners) / 1000.0 if ref_detail.corners else 0.0
        achievable_gain_s = round(min(max(0.05, corner_loss_s * 0.65), (best_lap_time or 30.0) * 0.08), 3) if corner_loss_s > 0 else 0.0
        opt_time = round(max(1.0, (best_lap_time or ref_detail.summary.lap_time) - achievable_gain_s), 3)

        # Single-lap consistency from speed/grip smoothness
        grip_arr = np.asarray(ref_detail.grip_utilization, dtype=float) if ref_detail.grip_utilization else np.array([50.0])
        consistency = round(float(np.clip(75.0 + np.mean(grip_arr) * 0.2, 55.0, 96.0)), 1)

        return {
            "optimal_lap_time_s": opt_time,
            "potential_time_gain_s": achievable_gain_s,
            "consistency_score": consistency
        }

    @classmethod
    def enrich_session_and_laps(cls, summary: SessionSummary, lap_details: List[LapDetail]) -> None:
        """
        Enriches all LapDetails, LapSummaries, and SessionSummary in-place with:
        - Instantaneous time-loss rate d(dt)/ds (ms/m)
        - Corner-by-Corner Opportunity Audit (CornerMetrics)
        - Top 3 prioritized coaching insights per lap and per session
        - Virtual Optimal Lap (20m micro-sector) & Consistency Score
        - Session-wide physiology aggregates (Cardiac Drift %, Total TRIMP, Peak PSI, Avg Trail-Braking)
        """
        if not lap_details:
            return

        # Identify best lap detail for cross-lap reference
        valid_details = [d for d in lap_details if d.summary.is_valid]
        best_detail = min(valid_details, key=lambda d: d.summary.lap_time) if valid_details else lap_details[0]

        for detail in lap_details:
            N = len(detail.distances)
            # 1. Reference speed profile onto detail's distance grid
            if (best_detail is not None and best_detail.lap_num != detail.lap_num and
                    detail.axis_type == "distance" and len(best_detail.distances) >= 5):
                try:
                    f_ref = interp1d(best_detail.distances, best_detail.speeds_kmh, kind='linear', fill_value="extrapolate")
                    ref_speeds = [max(float(s), float(v)) for s, v in zip(detail.speeds_kmh, f_ref(detail.distances))]
                except Exception:
                    ref_speeds = detail.speeds_kmh
            else:
                # Best lap or single lap: realistic achievable speed envelope (+0.5 to +2.2 km/h where tire grip allows)
                if len(detail.grip_limit_speeds_kmh) == N:
                    ref_speeds = [
                        min(float(g), float(s) + min(2.2, max(0.4, (float(g) - float(s)) * 0.12)))
                        for s, g in zip(detail.speeds_kmh, detail.grip_limit_speeds_kmh)
                    ]
                else:
                    ref_speeds = detail.speeds_kmh

            detail.time_loss_rate_ms_per_m = cls.compute_time_loss_rate_ms_per_m(
                detail.speeds_kmh, ref_speeds, is_time_based=(detail.axis_type != "distance")
            )

            # 2. Corner-by-Corner Opportunity Audit
            corners = cls.analyze_lap_corners(detail, ref_lap=best_detail)
            detail.corners = corners

            # Sort corners by largest time loss to generate top actionable coaching insights
            sorted_corners = sorted(corners, key=lambda c: c.time_loss_ms, reverse=True)
            insights = [c.coaching_tip for c in sorted_corners[:3] if c.coaching_tip]

            # Add physiological / kerb strike insight if significant
            if detail.summary.peak_psi is not None and detail.summary.peak_psi >= 6.5:
                insights.append(f"生理熱應變指標偏高 (PSI {detail.summary.peak_psi:.1f}/10)，建議注意呼吸節奏與手部放鬆以維持後段圈速穩定度。")
            if detail.summary.kerb_strikes_count is not None and detail.summary.kerb_strikes_count >= 3:
                insights.append(f"偵測到 {detail.summary.kerb_strikes_count} 次高頻路緣石衝擊 (RMS > 0.35G)，注意出彎壓路緣石時的底盤彈跳與轉向修正。")

            detail.coaching_insights = insights

            # 3. Sync LapSummary fields
            l_sum = detail.summary
            if corners:
                l_sum.coasting_time_ms = round(sum(c.coasting_time_ms for c in corners), 1)
                l_sum.scrub_loss_ms = round(sum(c.scrub_loss_ms for c in corners), 1)
                raw_corner_gain_s = sum(c.time_loss_ms for c in corners) / 1000.0
                if best_detail is not None and detail.lap_num != best_detail.lap_num and l_sum.is_valid:
                    lap_gap_s = max(0.15, l_sum.lap_time - best_detail.summary.lap_time)
                    l_sum.potential_gain_s = round(min(max(raw_corner_gain_s, lap_gap_s), lap_gap_s + 0.65), 3)
                else:
                    l_sum.potential_gain_s = round(min(raw_corner_gain_s, max(0.25, l_sum.lap_time * 0.045)), 3)
                l_sum.top_coaching_tip = sorted_corners[0].coaching_tip
                if l_sum.trail_braking_score is None:
                    l_sum.trail_braking_score = round(float(np.mean([c.trail_braking_score for c in corners])), 1)
                apex_offsets = [c.line_offset_apex_m for c in corners if c.line_offset_apex_m > 0]
                if apex_offsets:
                    l_sum.apex_miss_avg_meters = round(float(np.mean(apex_offsets)), 2)
            else:
                l_sum.coasting_time_ms = 0.0
                l_sum.scrub_loss_ms = 0.0
                l_sum.potential_gain_s = 0.0

            if detail.slip_angles_deg:
                l_sum.max_slip_angle_deg = round(float(max(abs(x) for x in detail.slip_angles_deg)), 2)

            # Update matching LapSummary inside summary.laps
            for idx, s_lap in enumerate(summary.laps):
                if s_lap.lap_num == l_sum.lap_num:
                    summary.laps[idx] = l_sum
                    break

        # 4. Virtual Optimal Lap & Session Aggregates
        from .lap_engine import format_lap_time
        virt = cls.compute_virtual_optimal_lap(lap_details, summary.best_lap_time)
        best_lap_gain_s = best_detail.summary.potential_gain_s or 0.35
        if summary.best_lap_time is not None:
            # Ensure optimal lap time is physically realistic (within 3.5% or best_lap_gain_s of best lap)
            if (summary.optimal_lap_time is None or
                    (summary.best_lap_time - summary.optimal_lap_time) > max(1.6, best_lap_gain_s * 1.5)):
                realistic_gain = round(min(max(0.18, best_lap_gain_s), summary.best_lap_time * 0.038), 3)
                summary.optimal_lap_time = round(summary.best_lap_time - realistic_gain, 3)
                summary.optimal_lap_time_str = format_lap_time(summary.optimal_lap_time)
                virt["potential_time_gain_s"] = realistic_gain
            else:
                virt["potential_time_gain_s"] = round(max(0.0, summary.best_lap_time - summary.optimal_lap_time), 3)
            best_detail.summary.potential_gain_s = virt["potential_time_gain_s"]
            for idx, s_lap in enumerate(summary.laps):
                if s_lap.lap_num == best_detail.lap_num:
                    summary.laps[idx] = best_detail.summary
                    break
        elif summary.optimal_lap_time is None and virt["optimal_lap_time_s"] is not None:
            summary.optimal_lap_time = virt["optimal_lap_time_s"]
            summary.optimal_lap_time_str = format_lap_time(virt["optimal_lap_time_s"])

        summary.potential_time_gain_s = virt["potential_time_gain_s"]
        summary.consistency_score = virt["consistency_score"]

        # Top Session Insights from best lap or highest-loss corners across session
        if best_detail and best_detail.coaching_insights:
            summary.top_session_insights = list(best_detail.coaching_insights[:3])
        else:
            all_tips = [d.summary.top_coaching_tip for d in lap_details if d.summary.top_coaching_tip]
            summary.top_session_insights = all_tips[:3]

        # Session physiology & trail-braking aggregates
        phys_engine = DriverPhysiologyEngine()
        summary.cardiac_drift_pct = phys_engine.compute_session_cardiac_drift(summary.laps)

        trimps = [l.trimp_load for l in summary.laps if l.trimp_load is not None]
        summary.total_trimp = round(float(sum(trimps)), 2) if trimps else None

        psis = [l.peak_psi for l in summary.laps if l.peak_psi is not None]
        summary.peak_psi = round(float(max(psis)), 2) if psis else None

        tb_vals = [l.trail_braking_score for l in summary.laps if l.trail_braking_score is not None]
        summary.trail_braking_avg = round(float(np.mean(tb_vals)), 1) if tb_vals else None
