export interface CornerMetrics {
  corner_id: string;
  direction: string;
  s_start_m: number;
  s_apex_m: number;
  s_exit_m: number;
  radius_m: number;
  time_loss_ms: number;
  brake_point_m?: number | null;
  brake_point_delta_m?: number | null;
  peak_brake_g: number;
  trail_braking_score: number;
  apex_speed_kmh: number;
  apex_speed_delta_kmh: number;
  apex_shift_m: number;
  apex_type: string;
  line_offset_apex_m: number;
  throttle_pickup_m?: number | null;
  throttle_delay_m?: number | null;
  exit_speed_kmh: number;
  exit_speed_delta_kmh: number;
  straight_compound_loss_ms: number;
  coasting_time_ms: number;
  scrub_loss_ms: number;
  coaching_tip: string;
  seg_start_m?: number | null;
  seg_end_m?: number | null;
  segment_time_s?: number | null;
  entry_speed_kmh?: number | null;
}

export interface LapSummary {
  lap_num: number;
  lap_time: number;
  lap_time_str: string;
  is_valid: boolean;
  is_out_lap: boolean;
  is_in_lap: boolean;
  sectors: number[];
  top_speed_kmh: number;
  avg_speed_kmh: number;
  avg_hr?: number | null;
  max_hr?: number | null;
  max_lat_g?: number | null;
  distance_meters: number;
  track_width_utilization?: number | null;
  apex_miss_avg_meters?: number | null;
  trail_braking_score?: number | null;
  max_slip_angle_deg?: number | null;
  coasting_time_ms?: number | null;
  scrub_loss_ms?: number | null;
  potential_gain_s?: number | null;
  top_coaching_tip?: string | null;
  trimp_load?: number | null;
  avg_skin_temp_c?: number | null;
  peak_psi?: number | null;
  kerb_strikes_count?: number | null;
  start_ts: number;
  end_ts: number;
}

export interface SessionSummary {
  session_id: string;
  name: string;
  date: string;
  device: string;
  track_id?: string | null;
  track_name?: string | null;
  total_laps: number;
  valid_laps: number;
  best_lap_num?: number | null;
  best_lap_time?: number | null;
  best_lap_time_str?: string | null;
  optimal_lap_time?: number | null;
  optimal_lap_time_str?: string | null;
  potential_time_gain_s?: number | null;
  consistency_score?: number | null;
  top_session_insights?: string[];
  avg_hr?: number | null;
  max_hr?: number | null;
  cardiac_drift_pct?: number | null;
  total_trimp?: number | null;
  avg_pressure_hpa?: number | null;
  avg_skin_temp_c?: number | null;
  peak_psi?: number | null;
  trail_braking_avg?: number | null;
  captured_channels?: string[];
  sensor_manifest?: Record<string, any> | null;
  laps: LapSummary[];
}

export interface LapDetail {
  session_id: string;
  lap_num: number;
  summary: LapSummary;
  distances: number[];
  axis_type?: 'distance' | 'time';
  axis_unit?: 'm' | 's';
  axis_label?: string;
  latitudes: number[];
  longitudes: number[];
  speeds_kmh: number[];
  heart_rates: (number | null)[];
  lat_g: number[];
  long_g: number[];
  gyro_z: number[];
  steering_angles_deg?: number[];
  curvature?: number[];
  grip_limit_speeds_kmh?: number[];
  grip_utilization?: number[];
  slip_angles_deg?: number[];
  corner_phases?: number[];
  elevation_m?: number[];
  slope_pct?: number[];
  vibration_rms_g?: number[];
  skin_temps_c?: (number | null)[];
  psi_scores?: number[];
  gnss_cn0?: (number | null)[];
  time_loss_rate_ms_per_m?: number[];
  corners?: CornerMetrics[];
  coaching_insights?: string[];
  timestamps: number[];
  line_offset_m?: number[];
  reference_version?: string | null;
}

export interface LapComparison {
  session_id: string;
  lap_a_num: number;
  lap_b_num: number;
  distances: number[];
  axis_type?: 'distance' | 'time';
  axis_unit?: 'm' | 's';
  axis_label?: string;
  delta_t: number[];
  time_loss_rate_ms_per_m?: number[];
  speed_a_kmh: number[];
  speed_b_kmh: number[];
  hr_a: (number | null)[];
  hr_b: (number | null)[];
  lat_g_a: number[];
  lat_g_b: number[];
  gyro_z_a: number[];
  gyro_z_b: number[];
  steering_a_deg?: number[];
  steering_b_deg?: number[];
  grip_limit_a_kmh?: number[];
  grip_limit_b_kmh?: number[];
  slip_a_deg?: number[];
  slip_b_deg?: number[];
  elevation_a_m?: number[];
  elevation_b_m?: number[];
  corner_deltas?: CornerMetrics[];
  curvature_a?: number[];
  curvature_b?: number[];
}

export interface SegmentLapMetric {
  lap_num: number;
  segment_time_s: number;
  loss_s: number;
  entry_speed_kmh: number;
  brake_point_m: number;
  min_speed_kmh: number;
  min_speed_s_m: number;
  exit_speed_kmh: number;
  apex_offset_m: number;
}

export interface SegmentStat {
  corner_id: string;
  direction: string;
  seg_start_m: number;
  seg_end_m: number;
  s_apex_m: number;
  radius_m: number;
  best_time_s: number;
  best_lap_num: number;
  median_time_s: number;
  std_time_s: number;
  median_loss_s: number;
  best: SegmentLapMetric;
  median: SegmentLapMetric;
  laps: SegmentLapMetric[];
  tip: string;
  prev_best_delta_s?: number | null;
  prev_median_delta_s?: number | null;
}

export interface FocusItem {
  corner_id: string;
  gain_s: number;
  headline: string;
  details: string[];
  target: string;
}

export interface LapTrendPoint {
  lap_num: number;
  lap_time: number;
  is_valid: boolean;
  used: boolean;
  avg_hr?: number | null;
}

export interface PreviousSessionRef {
  session_id: string;
  date: string;
  best_lap_time?: number | null;
  theoretical_best_s?: number | null;
  best_delta_s?: number | null;
  theoretical_delta_s?: number | null;
}

export interface SessionBriefing {
  session_id: string;
  track_id: string;
  track_name?: string | null;
  reference_version: string;
  reference_length_m: number;
  best_lap_num?: number | null;
  best_lap_time?: number | null;
  theoretical_best_s?: number | null;
  gap_to_theoretical_s?: number | null;
  consistency_score?: number | null;
  lap_time_std_s?: number | null;
  laps_used: number[];
  laps_excluded: Record<string, string>;
  segments: SegmentStat[];
  focus: FocusItem[];
  trend_notes: string[];
  lap_trend: LapTrendPoint[];
  previous_session?: PreviousSessionRef | null;
  precision_note: string;
}
