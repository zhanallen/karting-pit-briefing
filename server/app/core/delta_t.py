import numpy as np
from scipy.interpolate import interp1d
from typing import List, Optional
from ..models.schemas import LapDetail, LapComparison, LapSummary
from .lap_time_optimization import LapTimeOptimizer
from .segment_analysis import corner_deltas_between

def compute_delta_t(lap_a: LapDetail, lap_b: LapDetail) -> LapComparison:
    """
    Computes time delta between Lap A and Lap B along their common distance axis.
    Delta-T = Time_A(d) - Time_B(d).
    Negative value means Lap A is faster (ahead). Positive means Lap A is slower.
    Also computes instantaneous time-loss rate d(Delta t)/ds (ms/m) and corner-by-corner deltas.
    """
    max_d_a = max(lap_a.distances) if lap_a.distances else 0.0
    max_d_b = max(lap_b.distances) if lap_b.distances else 0.0
    common_max_d = min(max_d_a, max_d_b)

    step = 2.0
    common_dists = np.arange(0.0, common_max_d, step)
    if len(common_dists) < 2:
        common_dists = np.array([0.0, common_max_d])

    # Elapsed times from start of each lap
    t_start_a = lap_a.timestamps[0] if lap_a.timestamps else 0.0
    elapsed_a = np.array([t - t_start_a for t in lap_a.timestamps])

    t_start_b = lap_b.timestamps[0] if lap_b.timestamps else 0.0
    elapsed_b = np.array([t - t_start_b for t in lap_b.timestamps])

    f_time_a = interp1d(lap_a.distances, elapsed_a, kind='linear', fill_value="extrapolate")
    f_time_b = interp1d(lap_b.distances, elapsed_b, kind='linear', fill_value="extrapolate")

    time_a_grid = f_time_a(common_dists)
    time_b_grid = f_time_b(common_dists)
    delta_t_grid = time_a_grid - time_b_grid

    # Interpolate other telemetry fields onto common distance grid
    f_speed_a = interp1d(lap_a.distances, lap_a.speeds_kmh, kind='linear', fill_value="extrapolate")
    f_speed_b = interp1d(lap_b.distances, lap_b.speeds_kmh, kind='linear', fill_value="extrapolate")

    f_lat_g_a = interp1d(lap_a.distances, lap_a.lat_g, kind='linear', fill_value="extrapolate")
    f_lat_g_b = interp1d(lap_b.distances, lap_b.lat_g, kind='linear', fill_value="extrapolate")

    f_gyro_a = interp1d(lap_a.distances, lap_a.gyro_z, kind='linear', fill_value="extrapolate")
    f_gyro_b = interp1d(lap_b.distances, lap_b.gyro_z, kind='linear', fill_value="extrapolate")

    # HR
    def get_interp_hr(lap: LapDetail):
        valid_indices = [i for i, h in enumerate(lap.heart_rates) if h is not None]
        if not valid_indices:
            return [None] * len(common_dists)
        dists = [lap.distances[i] for i in valid_indices]
        hrs = [lap.heart_rates[i] for i in valid_indices]
        f_hr = interp1d(dists, hrs, kind='linear', fill_value="extrapolate")
        return [int(round(h)) if h > 30 else None for h in f_hr(common_dists)]

    def interp_or_zero(dists, vals):
        if vals and len(vals) == len(dists) and len(dists) >= 2:
            try:
                f = interp1d(dists, vals, kind='linear', fill_value="extrapolate")
                return [round(float(v), 2) for v in f(common_dists)]
            except Exception:
                pass
        return [0.0] * len(common_dists)

    speed_a_list = [round(float(s), 2) for s in f_speed_a(common_dists)]
    speed_b_list = [round(float(s), 2) for s in f_speed_b(common_dists)]
    steering_a = interp_or_zero(lap_a.distances, lap_a.steering_angles_deg)
    steering_b = interp_or_zero(lap_b.distances, lap_b.steering_angles_deg)
    grip_limit_a = interp_or_zero(lap_a.distances, lap_a.grip_limit_speeds_kmh)
    grip_limit_b = interp_or_zero(lap_b.distances, lap_b.grip_limit_speeds_kmh)
    slip_a = interp_or_zero(lap_a.distances, lap_a.slip_angles_deg)
    slip_b = interp_or_zero(lap_b.distances, lap_b.slip_angles_deg)
    elev_a = interp_or_zero(lap_a.distances, lap_a.elevation_m)
    elev_b = interp_or_zero(lap_b.distances, lap_b.elevation_m)

    time_loss_rate = LapTimeOptimizer.compute_time_loss_rate_ms_per_m(
        speed_a_list, speed_b_list, is_time_based=(lap_a.axis_type != "distance")
    )
    if lap_a.reference_version and lap_a.reference_version == lap_b.reference_version:
        corner_deltas = corner_deltas_between(lap_a, lap_b)
    else:
        corner_deltas = []

    return LapComparison(
        session_id=lap_a.session_id,
        lap_a_num=lap_a.lap_num,
        lap_b_num=lap_b.lap_num,
        distances=[round(float(d), 2) for d in common_dists],
        axis_type=lap_a.axis_type,
        axis_unit=lap_a.axis_unit,
        axis_label=lap_a.axis_label,
        delta_t=[round(float(dt), 3) for dt in delta_t_grid],
        time_loss_rate_ms_per_m=time_loss_rate,
        speed_a_kmh=speed_a_list,
        speed_b_kmh=speed_b_list,
        hr_a=get_interp_hr(lap_a),
        hr_b=get_interp_hr(lap_b),
        lat_g_a=[round(float(g), 3) for g in f_lat_g_a(common_dists)],
        lat_g_b=[round(float(g), 3) for g in f_lat_g_b(common_dists)],
        gyro_z_a=[round(float(gz), 3) for gz in f_gyro_a(common_dists)],
        gyro_z_b=[round(float(gz), 3) for gz in f_gyro_b(common_dists)],
        steering_a_deg=steering_a,
        steering_b_deg=steering_b,
        grip_limit_a_kmh=grip_limit_a,
        grip_limit_b_kmh=grip_limit_b,
        slip_a_deg=slip_a,
        slip_b_deg=slip_b,
        elevation_a_m=elev_a,
        elevation_b_m=elev_b,
        corner_deltas=corner_deltas
    )

def calculate_optimal_lap(laps: List[LapSummary]) -> Optional[float]:
    """Computes theoretical optimal lap time by summing best individual sectors."""
    valid_laps = [l for l in laps if l.is_valid and len(l.sectors) > 0]
    if not valid_laps:
        return None

    num_sectors = len(valid_laps[0].sectors)
    best_sectors = [float('inf')] * num_sectors

    for lap in valid_laps:
        if len(lap.sectors) == num_sectors:
            for s_idx, sec_time in enumerate(lap.sectors):
                if sec_time < best_sectors[s_idx]:
                    best_sectors[s_idx] = sec_time

    if any(s == float('inf') for s in best_sectors):
        return None

    return round(sum(best_sectors), 3)
