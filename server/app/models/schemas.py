from pydantic import BaseModel, Field
from typing import List, Optional, Dict, Any, Tuple

class TelemetryPoint(BaseModel):
    ts: float  # Epoch timestamp in milliseconds or seconds
    lat: Optional[float] = None
    lon: Optional[float] = None
    alt: Optional[float] = None
    speed_mps: Optional[float] = None  # Speed in meters/second
    speed_kmh: Optional[float] = None  # Speed in km/h
    hr: Optional[int] = None           # Heart Rate in BPM
    accel_x: Optional[float] = None    # Linear acceleration (gravity-compensated) in m/s^2
    accel_y: Optional[float] = None
    accel_z: Optional[float] = None
    gyro_x: Optional[float] = None     # Angular velocity in rad/s or deg/s
    gyro_y: Optional[float] = None
    gyro_z: Optional[float] = None
    # --- Full-Spectrum Pixel Watch 4 Multi-Sensor Channels ---
    raw_ax: Optional[float] = None     # Raw Accelerometer (including gravity) m/s^2
    raw_ay: Optional[float] = None
    raw_az: Optional[float] = None
    grav_x: Optional[float] = None     # Gravity vector m/s^2
    grav_y: Optional[float] = None
    grav_z: Optional[float] = None
    rot_qx: Optional[float] = None     # Game Rotation Vector quaternion (no magnetometer)
    rot_qy: Optional[float] = None
    rot_qz: Optional[float] = None
    rot_qw: Optional[float] = None
    mag_qx: Optional[float] = None     # Geomagnetic Rotation Vector quaternion
    mag_qy: Optional[float] = None
    mag_qz: Optional[float] = None
    mag_qw: Optional[float] = None
    heading_acc_rad: Optional[float] = None
    mag_x: Optional[float] = None      # Calibrated Magnetic Field uT
    mag_y: Optional[float] = None
    mag_z: Optional[float] = None
    pressure_hpa: Optional[float] = None  # Barometric pressure in hPa
    baro_alt_m: Optional[float] = None    # Relative barometric altitude in meters
    hr_acc: Optional[int] = None          # Heart rate sensor accuracy (0..3)
    skin_temp_c: Optional[float] = None   # Wrist skin temperature in Celsius
    off_body: Optional[bool] = None       # Off-body detection state
    msl_alt: Optional[float] = None       # Mean Sea Level altitude in meters
    gps_acc_m: Optional[float] = None     # Horizontal GPS accuracy radius in meters
    vert_acc_m: Optional[float] = None    # Vertical GPS accuracy in meters
    speed_acc_mps: Optional[float] = None # Speed accuracy in m/s
    bearing_deg: Optional[float] = None   # GPS bearing in degrees
    bearing_acc_deg: Optional[float] = None
    satellites: Optional[int] = None      # GNSS satellites used in fix
    cn0_mean: Optional[float] = None      # Mean GNSS signal strength (dB-Hz)
    cn0_max: Optional[float] = None       # Max GNSS signal strength (dB-Hz)

class Gate(BaseModel):
    name: str = "Start/Finish"
    lat1: float
    lon1: float
    lat2: float
    lon2: float

class Track(BaseModel):
    id: str
    name: str
    location: str
    length_meters: Optional[float] = None
    start_finish_gate: Gate
    sector_gates: List[Gate] = []
    cal_dlat: float = 0.0
    cal_dlon: float = 0.0
    driveable_polygon: Optional[List[Tuple[float, float]]] = None
    track_width_m: float = 8.0
    layout: Optional[str] = None             # e.g. "E" for TKS layout E
    expected_corners: Optional[int] = None   # official corner count of this layout; guides corner detection

class CornerMetrics(BaseModel):
    corner_id: str
    direction: str = "Left"
    s_start_m: float = 0.0
    s_apex_m: float = 0.0
    s_exit_m: float = 0.0
    radius_m: float = 0.0
    time_loss_ms: float = 0.0
    brake_point_m: Optional[float] = None
    brake_point_delta_m: Optional[float] = None
    peak_brake_g: float = 0.0
    trail_braking_score: float = 0.0
    apex_speed_kmh: float = 0.0
    apex_speed_delta_kmh: float = 0.0
    apex_shift_m: float = 0.0
    apex_type: str = "Optimal Apex"
    line_offset_apex_m: float = 0.0
    throttle_pickup_m: Optional[float] = None
    throttle_delay_m: Optional[float] = None
    exit_speed_kmh: float = 0.0
    exit_speed_delta_kmh: float = 0.0
    straight_compound_loss_ms: float = 0.0
    coasting_time_ms: float = 0.0
    scrub_loss_ms: float = 0.0
    coaching_tip: str = ""
    # Segment-based analysis on the track reference line (s = reference station)
    seg_start_m: Optional[float] = None
    seg_end_m: Optional[float] = None
    segment_time_s: Optional[float] = None
    entry_speed_kmh: Optional[float] = None

class LapSummary(BaseModel):
    lap_num: int
    lap_time: float                     # Lap duration in seconds
    lap_time_str: str                   # Formatted "00:43.218"
    is_valid: bool = True
    is_out_lap: bool = False
    is_in_lap: bool = False
    sectors: List[float] = []           # Sector times in seconds
    top_speed_kmh: float = 0.0
    avg_speed_kmh: float = 0.0
    avg_hr: Optional[float] = None
    max_hr: Optional[int] = None
    max_lat_g: Optional[float] = None
    distance_meters: float = 0.0
    track_width_utilization: Optional[float] = None
    apex_miss_avg_meters: Optional[float] = None
    trail_braking_score: Optional[float] = None
    max_slip_angle_deg: Optional[float] = None
    coasting_time_ms: Optional[float] = None
    scrub_loss_ms: Optional[float] = None
    potential_gain_s: Optional[float] = None
    top_coaching_tip: Optional[str] = None
    trimp_load: Optional[float] = None
    avg_skin_temp_c: Optional[float] = None
    peak_psi: Optional[float] = None
    kerb_strikes_count: Optional[int] = None
    start_ts: float
    end_ts: float

class SessionSummary(BaseModel):
    session_id: str
    name: str
    date: str
    device: str = "Pixel Watch 4"
    track_id: Optional[str] = None
    track_name: Optional[str] = None
    total_laps: int
    valid_laps: int
    best_lap_num: Optional[int] = None
    best_lap_time: Optional[float] = None
    best_lap_time_str: Optional[str] = None
    optimal_lap_time: Optional[float] = None
    optimal_lap_time_str: Optional[str] = None
    potential_time_gain_s: Optional[float] = None
    consistency_score: Optional[float] = None
    top_session_insights: List[str] = []
    avg_hr: Optional[float] = None
    max_hr: Optional[int] = None
    cardiac_drift_pct: Optional[float] = None
    total_trimp: Optional[float] = None
    avg_pressure_hpa: Optional[float] = None
    avg_skin_temp_c: Optional[float] = None
    peak_psi: Optional[float] = None
    trail_braking_avg: Optional[float] = None
    captured_channels: List[str] = []
    sensor_manifest: Optional[Dict[str, Any]] = None
    gnss_calibration: Optional[Dict[str, Any]] = None   # bias removed against surveyed track geometry
    laps: List[LapSummary]

class LapDetail(BaseModel):
    session_id: str
    lap_num: int
    summary: LapSummary
    # Resampled uniform telemetry stream (meters or elapsed seconds)
    distances: List[float]
    axis_type: str = "distance"      # "distance" or "time"
    axis_unit: str = "m"             # "m" or "s"
    axis_label: str = "距離 (公尺)"   # "距離 (公尺)" or "時間 (秒)"
    latitudes: List[float]
    longitudes: List[float]
    speeds_kmh: List[float]
    heart_rates: List[Optional[int]]
    lat_g: List[float]
    long_g: List[float]
    gyro_z: List[float]
    steering_angles_deg: List[float] = []
    curvature: List[float] = []
    grip_limit_speeds_kmh: List[float] = []
    grip_utilization: List[float] = []
    slip_angles_deg: List[float] = []
    corner_phases: List[int] = []
    elevation_m: List[float] = []
    slope_pct: List[float] = []
    vibration_rms_g: List[float] = []
    skin_temps_c: List[Optional[float]] = []
    psi_scores: List[float] = []
    gnss_cn0: List[Optional[float]] = []
    time_loss_rate_ms_per_m: List[float] = []
    corners: List[CornerMetrics] = []
    coaching_insights: List[str] = []
    timestamps: List[float]
    # Signed lateral offset from the track reference line (m, left positive); empty if not aligned
    line_offset_m: List[float] = []
    reference_version: Optional[str] = None


class CornerDef(BaseModel):
    corner_id: str
    direction: str                  # "Left" / "Right"
    s_start_m: float
    s_apex_m: float                 # point of maximum curvature on the reference line
    s_end_m: float
    radius_m: float
    seg_start_m: float              # analysis segment: braking point before -> braking point after
    seg_end_m: float
    segment_id: str = ""            # corners linked by a short straight share one segment, e.g. "T5-T6"


class TrackReference(BaseModel):
    track_id: str
    version: str
    source_session_id: str
    source_laps: List[int]
    created_at: str
    length_m: float
    origin_lat: float
    origin_lon: float
    step_m: float = 1.0
    latitudes: List[float]
    longitudes: List[float]
    corners: List[CornerDef]
    # Locked corner maps keep their numbering when the reference line is rebuilt
    corners_locked: bool = False


class SegmentLapMetric(BaseModel):
    lap_num: int
    segment_time_s: float
    loss_s: float                   # vs the best time anyone (any lap) did in this segment
    entry_speed_kmh: float          # highest speed before the corner (end of the straight)
    brake_point_m: float            # reference station where that peak speed occurs
    min_speed_kmh: float
    min_speed_s_m: float
    exit_speed_kmh: float
    apex_offset_m: float            # lateral offset at the reference apex, inside of corner positive


class SegmentStat(BaseModel):
    corner_id: str
    direction: str
    seg_start_m: float
    seg_end_m: float
    s_apex_m: float
    radius_m: float
    best_time_s: float
    best_lap_num: int
    median_time_s: float
    std_time_s: float
    median_loss_s: float            # typical lap vs your own best in this segment
    best: SegmentLapMetric
    median: SegmentLapMetric        # per-field medians over the laps used (lap_num = -1)
    laps: List[SegmentLapMetric]
    tip: str = ""
    prev_best_delta_s: Optional[float] = None    # this session best - previous session best (negative = faster)
    prev_median_delta_s: Optional[float] = None


class FocusItem(BaseModel):
    corner_id: str
    gain_s: float
    headline: str
    details: List[str]
    target: str


class LapTrendPoint(BaseModel):
    lap_num: int
    lap_time: float
    is_valid: bool
    used: bool
    avg_hr: Optional[float] = None


class PreviousSessionRef(BaseModel):
    session_id: str
    date: str
    best_lap_time: Optional[float] = None
    theoretical_best_s: Optional[float] = None
    best_delta_s: Optional[float] = None
    theoretical_delta_s: Optional[float] = None


class SessionBriefing(BaseModel):
    session_id: str
    track_id: str
    track_name: Optional[str] = None
    reference_version: str
    reference_length_m: float
    best_lap_num: Optional[int] = None
    best_lap_time: Optional[float] = None
    theoretical_best_s: Optional[float] = None
    gap_to_theoretical_s: Optional[float] = None
    consistency_score: Optional[float] = None
    lap_time_std_s: Optional[float] = None
    laps_used: List[int] = []
    laps_excluded: Dict[str, str] = {}
    segments: List[SegmentStat] = []
    focus: List[FocusItem] = []
    trend_notes: List[str] = []
    lap_trend: List[LapTrendPoint] = []
    previous_session: Optional[PreviousSessionRef] = None
    precision_note: str = ""

class LapComparison(BaseModel):
    session_id: str
    lap_a_num: int
    lap_b_num: int
    distances: List[float]
    axis_type: str = "distance"      # "distance" or "time"
    axis_unit: str = "m"             # "m" or "s"
    axis_label: str = "距離 (公尺)"   # "距離 (公尺)" or "時間 (秒)"
    delta_t: List[float]        # Delta time (Lap A - Lap B) in seconds at distance d
    time_loss_rate_ms_per_m: List[float] = []
    speed_a_kmh: List[float]
    speed_b_kmh: List[float]
    hr_a: List[Optional[int]]
    hr_b: List[Optional[int]]
    lat_g_a: List[float]
    lat_g_b: List[float]
    gyro_z_a: List[float]
    gyro_z_b: List[float]
    steering_a_deg: List[float] = []
    steering_b_deg: List[float] = []
    grip_limit_a_kmh: List[float] = []
    grip_limit_b_kmh: List[float] = []
    slip_a_deg: List[float] = []
    slip_b_deg: List[float] = []
    elevation_a_m: List[float] = []
    elevation_b_m: List[float] = []
    corner_deltas: List[CornerMetrics] = []
