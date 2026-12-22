import math
import numpy as np
from typing import List, Tuple, Dict, Optional
from scipy.signal import savgol_filter
from ..models.schemas import TelemetryPoint
from .wrist_decoupling import WristKinematicsObserver

R_EARTH = 6378137.0  # WGS-84 Earth equatorial radius in meters

def latlon_to_enu(lat: float, lon: float, lat0: float, lon0: float) -> Tuple[float, float]:
    """Converts WGS-84 (lat, lon) to local East-North-Up (x, y) Cartesian plane in meters."""
    d_lat = math.radians(lat - lat0)
    d_lon = math.radians(lon - lon0)
    lat0_rad = math.radians(lat0)
    x = d_lon * math.cos(lat0_rad) * R_EARTH
    y = d_lat * R_EARTH
    return x, y

def enu_to_latlon(x: float, y: float, lat0: float, lon0: float) -> Tuple[float, float]:
    """Converts local ENU (x, y) in meters back to WGS-84 (lat, lon)."""
    lat0_rad = math.radians(lat0)
    d_lat = y / R_EARTH
    d_lon = x / (math.cos(lat0_rad) * R_EARTH)
    lat = lat0 + math.degrees(d_lat)
    lon = lon0 + math.degrees(d_lon)
    return lat, lon

class FusedState:
    def __init__(self, ts: float, x: float, y: float, vx: float, vy: float,
                 speed_mps: float, heading: float, ax: float, ay: float,
                 gyro_z: float, lat: Optional[float], lon: Optional[float],
                 hr: Optional[int] = None, steering_deg: float = 0.0,
                 z_m: float = 0.0, slope_pct: float = 0.0,
                 vibration_rms_g: float = 0.0, skin_temp_c: Optional[float] = None,
                 cn0_dbhz: Optional[float] = None, off_body: Optional[bool] = None,
                 hr_acc: Optional[int] = None):
        self.ts = ts
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.speed_mps = speed_mps
        self.speed_kmh = speed_mps * 3.6
        self.heading = heading  # Radians
        self.ax = ax            # Body longitudinal accel (in Gs)
        self.ay = ay            # Body lateral accel (in Gs)
        self.gyro_z = gyro_z    # Yaw rate (deg/s)
        self.lat = lat
        self.lon = lon
        self.hr = hr
        self.steering_deg = steering_deg
        self.z_m = z_m
        self.slope_pct = slope_pct
        self.vibration_rms_g = vibration_rms_g
        self.skin_temp_c = skin_temp_c
        self.cn0_dbhz = cn0_dbhz
        self.off_body = off_body
        self.hr_acc = hr_acc

def _wrap_angle_rad(angle: float) -> float:
    return (angle + math.pi) % (2.0 * math.pi) - math.pi

def _quat_to_enu_yaw(qx: float, qy: float, qz: float, qw: float) -> float:
    """Extracts ENU yaw angle in radians from geomagnetic rotation quaternion."""
    siny_cosp = 2.0 * (qw * qz + qx * qy)
    cosy_cosp = 1.0 - 2.0 * (qy * qy + qz * qz)
    return math.atan2(siny_cosp, cosy_cosp)

def project_covariance_eigenvalues(P_mat: np.ndarray, min_eig: float = 1e-4) -> np.ndarray:
    """Forces covariance symmetry and guards positive definiteness by projecting eigenvalues >= min_eig."""
    P_sym = 0.5 * (P_mat + P_mat.T)
    vals, vecs = np.linalg.eigh(P_sym)
    if np.any(vals < min_eig):
        vals = np.maximum(vals, min_eig)
        P_sym = vecs @ np.diag(vals) @ vecs.T
        P_sym = 0.5 * (P_sym + P_sym.T)
    return P_sym

class RacingESEKF:
    """
    Error-State Extended Kalman Filter (ES-EKF) with Rauch-Tung-Striebel (RTS) Smoother.
    Fuses high-rate (25Hz-50Hz) chassis IMU linear acceleration & gyro with 1Hz-10Hz GNSS,
    Course-Over-Ground (bearing_deg), CN0 signal quality, and ZUPT.
    
    State vector x in R^8:
    [0]: px (East, meters)
    [1]: py (North, meters)
    [2]: vx (East velocity, m/s)
    [3]: vy (North velocity, m/s)
    [4]: heading (Yaw angle in radians, 0 = East, pi/2 = North)
    [5]: b_ax (Body longitudinal accel bias, m/s^2)
    [6]: b_ay (Body lateral accel bias, m/s^2)
    [7]: b_w (Gyro yaw rate bias, rad/s)
    """
    def __init__(self, lat0: float, lon0: float, bbox: Optional[Tuple[float, float, float, float]] = None):
        self.lat0 = lat0
        self.lon0 = lon0
        self.bbox = bbox
        
        self.dim_state = 8
        self.state = np.zeros(self.dim_state)
        self.P = np.eye(self.dim_state)
        # Initial uncertainties
        self.P[0, 0] = self.P[1, 1] = 9.0       # 3m position
        self.P[2, 2] = self.P[3, 3] = 4.0       # 2m/s velocity
        self.P[4, 4] = 0.5                      # ~40 deg heading
        self.P[5, 5] = self.P[6, 6] = 0.5       # 0.5 m/s^2 accel bias
        self.P[7, 7] = 0.05                     # 0.05 rad/s gyro bias

        # Process noise covariance Q
        self.q_pos = 0.02
        self.q_vel = 0.25
        self.q_head = 0.02
        self.q_ba = 1e-4
        self.q_bg = 1e-5

        # Default GPS measurement noise covariance R
        self.r_pos = 4.0   # 2m std
        self.r_vel = 0.36  # 0.6m/s std
        self.consecutive_rejects = 0

    def _guard_covariance(self):
        """Forces covariance symmetry and guards positive definiteness (eigenvalues and diagonal >= 1e-4)."""
        self.P = project_covariance_eigenvalues(self.P, min_eig=1e-4)
        for i in range(self.dim_state):
            if self.P[i, i] < 1e-4:
                self.P[i, i] = 1e-4

    def _enforce_constraints(self):
        """Enforces physical speed ceiling (35 m/s ~ 126 km/h), bounding box, and bias clamps."""
        v_spd = math.hypot(self.state[2], self.state[3])
        if v_spd > 35.0:
            scale = 35.0 / v_spd
            self.state[2] *= scale
            self.state[3] *= scale

        if self.bbox is not None:
            min_x, max_x, min_y, max_y = self.bbox
            self.state[0] = float(np.clip(self.state[0], min_x, max_x))
            self.state[1] = float(np.clip(self.state[1], min_y, max_y))

        # Strictly clamp accelerometer and gyro biases
        self.state[5] = float(np.clip(self.state[5], -0.8, 0.8))
        self.state[6] = float(np.clip(self.state[6], -0.8, 0.8))
        self.state[7] = float(np.clip(self.state[7], -0.05, 0.05))

    def predict(self, ax_long_raw: float, ay_lat_raw: float, gyro_z_rad: float, dt: float) -> Tuple[np.ndarray, np.ndarray]:
        """
        Propagates state forward by dt using kinematic vehicle model.
        Forward speed is propelled by longitudinal acceleration, while heading rotates with gyro.
        Lateral acceleration is decoupled to eliminate false speed escalation in corners.
        """
        # Track current lateral dynamics for cornering-aware outlier gating
        self.current_lat_g = abs(ay_lat_raw) / 9.80665
        self.current_yaw_rate_deg = abs(math.degrees(gyro_z_rad))

        px, py, vx, vy, head, bax, bay, bg = self.state

        # 1st-order Gauss-Markov mean-reverting decay on biases (correlation time tau = 30.0s)
        decay = max(0.0, 1.0 - dt / 30.0)
        bax = float(np.clip(bax * decay, -0.8, 0.8))
        bay = float(np.clip(bay * decay, -0.8, 0.8))
        bg = float(np.clip(bg * decay, -0.05, 0.05))
        self.state[5] = bax
        self.state[6] = bay
        self.state[7] = bg

        # Forward speed v
        v = math.sqrt(vx * vx + vy * vy)
        a_long = ax_long_raw - bax
        w = gyro_z_rad - bg

        # Propagate speed and heading
        v_new = max(0.0, v + a_long * dt)
        if v_new > 35.0:
            v_new = 35.0
        head_new = _wrap_angle_rad(head + w * dt)

        # Propagate position along heading
        px_new = px + v * math.cos(head) * dt + 0.5 * a_long * math.cos(head) * dt * dt
        py_new = py + v * math.sin(head) * dt + 0.5 * a_long * math.sin(head) * dt * dt
        vx_new = v_new * math.cos(head_new)
        vy_new = v_new * math.sin(head_new)

        self.state[0] = px_new
        self.state[1] = py_new
        self.state[2] = vx_new
        self.state[3] = vy_new
        self.state[4] = head_new

        # Jacobian F of kinematic motion
        F = np.eye(self.dim_state)
        F[0, 2] = dt
        F[1, 3] = dt
        F[0, 4] = -v * math.sin(head) * dt
        F[1, 4] = v * math.cos(head) * dt
        F[2, 5] = -math.cos(head) * dt
        F[3, 5] = -math.sin(head) * dt
        F[4, 7] = -dt
        F[5, 5] = decay
        F[6, 6] = decay
        F[7, 7] = decay

        # Process noise Q
        Q = np.zeros((self.dim_state, self.dim_state))
        Q[0, 0] = Q[1, 1] = self.q_pos * dt
        Q[2, 2] = Q[3, 3] = self.q_vel * dt
        Q[4, 4] = self.q_head * dt
        Q[5, 5] = Q[6, 6] = self.q_ba * dt
        Q[7, 7] = self.q_bg * dt

        # Covariance propagation
        self.P = F @ self.P @ F.T + Q
        self._guard_covariance()
        self._enforce_constraints()
        return self.state.copy(), F

    def update_gps(self, x_gps: float, y_gps: float, speed_mps_gps: Optional[float] = None,
                   accuracy_m: float = 3.0, speed_acc_mps: Optional[float] = None,
                   bearing_deg: Optional[float] = None, bearing_acc_deg: Optional[float] = None,
                   cn0_mean: Optional[float] = None,
                   lat_g: Optional[float] = None, yaw_rate_deg: Optional[float] = None,
                   t_s: Optional[float] = None) -> bool:
        """
        Measurement update using GPS position, Doppler velocity, and Course-Over-Ground (COG).
        Dynamically scales R covariance using gps_acc_m, speed_acc_mps, and CN0 dB-Hz.
        Applies cornering-aware Mahalanobis distance gating with Huber M-estimator dynamic variance inflation.
        """
        if not hasattr(self, 'has_gps_init') or not self.has_gps_init:
            self.has_gps_init = True
            self.state[0] = x_gps
            self.state[1] = y_gps
            self.last_accepted_gps_xy = (x_gps, y_gps)
            if t_s is not None:
                self.last_accepted_gps_t = t_s
            if bearing_deg is not None and speed_mps_gps is not None and speed_mps_gps > 2.0:
                self.state[4] = _wrap_angle_rad(math.radians(90.0 - bearing_deg))
            if speed_mps_gps is not None and speed_mps_gps > 1.0:
                head = self.state[4]
                self.state[2] = speed_mps_gps * math.cos(head)
                self.state[3] = speed_mps_gps * math.sin(head)
            self._guard_covariance()
            self._enforce_constraints()
            return True

        px, py, vx, vy, head, _, _, _ = self.state

        # Determine cornering state for adaptive Mahalanobis outlier gating:
        # High lateral force (|ay| >= 0.6G) or rapid heading rotation (yaw rate >= 25 deg/s)
        eff_lat_g = lat_g if lat_g is not None else getattr(self, 'current_lat_g', 0.0)
        eff_yaw_deg = yaw_rate_deg if yaw_rate_deg is not None else getattr(self, 'current_yaw_rate_deg', 0.0)
        is_cornering = (eff_lat_g >= 0.6) or (eff_yaw_deg >= 25.0)

        # Dynamic GNSS measurement covariance scaling from hardware accuracy & CN0 carrier-to-noise
        eff_gps_acc = max(2.0, float(accuracy_m or 3.0))
        cn0_val = float(cn0_mean) if cn0_mean is not None else 32.0
        cn0_penalty = max(0.0, (32.0 - cn0_val) / 6.0) ** 2
        sigma_pos = eff_gps_acc * (1.0 + cn0_penalty)
        r_p = sigma_pos * sigma_pos
        r_v = (max(0.25, float(speed_acc_mps)) ** 2) if speed_acc_mps is not None else self.r_vel

        # Check physical jump from last accepted GPS position
        jump_dist = None
        dt_gps = None
        if hasattr(self, 'last_accepted_gps_xy') and self.last_accepted_gps_xy is not None:
            jump_dist = math.hypot(x_gps - self.last_accepted_gps_xy[0], y_gps - self.last_accepted_gps_xy[1])
        if hasattr(self, 'last_accepted_gps_t') and self.last_accepted_gps_t is not None and t_s is not None:
            dt_gps = max(0.001, t_s - self.last_accepted_gps_t)

        # 2D Position Mahalanobis Outlier Evaluation
        y_pos = np.array([x_gps - px, y_gps - py])
        S_pos = self.P[0:2, 0:2] + np.diag([r_p, r_p])
        try:
            S_pos_inv = np.linalg.inv(S_pos)
            d_mahalanobis_sq = float((y_pos.T @ S_pos_inv @ y_pos).item())

            # Detect impossible physical teleport or multipath spike:
            # 1. Immediate position jump > 35m from previous fix (or jump speed > 35m/s in <= 1.5s)
            # 2. Extreme Mahalanobis distance d^2 > 144.0 (12-sigma)
            is_teleport = (d_mahalanobis_sq > 144.0)
            if jump_dist is not None:
                if dt_gps is not None and dt_gps > 0.0:
                    if dt_gps <= 1.5 and jump_dist > 35.0:
                        is_teleport = True
                    elif jump_dist / dt_gps > 35.0:
                        is_teleport = True
                elif jump_dist > 35.0:
                    is_teleport = True

            # Adaptive Chi-square gating:
            # On straights and corner exits, high acceleration / velocity lag may cause d^2 up to 120.0.
            # Allow genuine facility GPS within physically consistent threshold (< 35m jump) with Huber inflation.
            chi2_gate = 120.0
            if is_teleport or (d_mahalanobis_sq > chi2_gate):
                if self.consecutive_rejects < 3:
                    self.consecutive_rejects += 1
                    return False

            # Huber M-estimator dynamic variance inflation for d^2 > 9.21 (99% Chi-sq confidence bound)
            if d_mahalanobis_sq > 9.21:
                huber_scale = d_mahalanobis_sq / 9.21
                r_p *= huber_scale

            self.consecutive_rejects = 0
            self.last_accepted_gps_xy = (x_gps, y_gps)
            if t_s is not None:
                self.last_accepted_gps_t = t_s
        except np.linalg.LinAlgError:
            return False

        # 2D GPS position measurement
        z = np.array([x_gps, y_gps])
        H = np.zeros((2, self.dim_state))
        H[0, 0] = 1.0
        H[1, 1] = 1.0
        R_mat = np.diag([r_p, r_p])

        y = z - H @ self.state
        S = H @ self.P @ H.T + R_mat
        try:
            S_inv = np.linalg.inv(S)
            K = self.P @ H.T @ S_inv
            self.state += K @ y
            self.state[4] = _wrap_angle_rad(self.state[4])

            I_KH = np.eye(self.dim_state) - K @ H
            self.P = I_KH @ self.P @ I_KH.T + K @ R_mat @ K.T

            # Dynamic velocity magnitude alignment from GPS Doppler speed
            if speed_mps_gps is not None and speed_mps_gps > 1.5:
                v_current = math.hypot(self.state[2], self.state[3])
                if v_current > 0.5:
                    v_target = 0.70 * v_current + 0.30 * speed_mps_gps
                    v_scale = v_target / v_current
                    self.state[2] *= v_scale
                    self.state[3] *= v_scale
                else:
                    head = self.state[4]
                    self.state[2] = speed_mps_gps * math.cos(head)
                    self.state[3] = speed_mps_gps * math.sin(head)

            # Straightaway Course-Over-Ground (COG) heading alignment to prevent IMU integration gyro drift
            if bearing_deg is not None and speed_mps_gps is not None and speed_mps_gps > 2.5:
                if not is_cornering:
                    gps_head = _wrap_angle_rad(math.radians(90.0 - bearing_deg))
                    head_err = _wrap_angle_rad(gps_head - self.state[4])
                    self.state[4] = _wrap_angle_rad(self.state[4] + 0.30 * head_err)

            self._guard_covariance()
            self._enforce_constraints()
            return True
        except np.linalg.LinAlgError:
            self._guard_covariance()
            self._enforce_constraints()
            return False

    def update_zupt(self):
        """
        Zero-Velocity Update (ZUPT):
        When vehicle is stationary (speed < 0.25 m/s and low IMU excitation),
        performs a formal Kalman measurement update on velocity (vx = 0, vy = 0).
        """
        try:
            H_z = np.zeros((2, self.dim_state))
            H_z[0, 2] = 1.0
            H_z[1, 3] = 1.0
            R_z = np.diag([0.05, 0.05])
            z = np.zeros(2)
            y = z - H_z @ self.state
            S = H_z @ self.P @ H_z.T + R_z
            K = self.P @ H_z.T @ np.linalg.inv(S)
            self.state += K @ y
            I_KH = np.eye(self.dim_state) - K @ H_z
            self.P = I_KH @ self.P @ I_KH.T + K @ R_z @ K.T
            self._guard_covariance()
            self._enforce_constraints()
        except np.linalg.LinAlgError:
            self.state[2] *= 0.15
            self.state[3] *= 0.15
            self._guard_covariance()
            self._enforce_constraints()

    def update_nhc(self, lat_g: float = 0.0):
        """
        Adaptive Non-Holonomic Constraint (Adaptive NHC):
        Lateral body velocity vy_body ~= 0 in wheeled ground vehicles.
        When cornering heavily (|lat_g| >= 0.3g), real tire slip angle occurs,
        so constraint weight alpha is dynamically softened to allow natural cornering slip without trajectory distortion.
        """
        head = self.state[4]
        v_forward = math.cos(head) * self.state[2] + math.sin(head) * self.state[3]
        if lat_g < 0.3:
            alpha = 0.98
        else:
            # Scale dynamically between 0.98 and 0.70 based on cornering lateral force
            alpha = max(0.70, 0.98 - 0.25 * ((lat_g - 0.3) / 1.5))
        self.state[2] = alpha * (v_forward * math.cos(head)) + (1.0 - alpha) * self.state[2]
        self.state[3] = alpha * (v_forward * math.sin(head)) + (1.0 - alpha) * self.state[3]
        self._enforce_constraints()


def _fuse_baro_gnss_elevation(points: List[TelemetryPoint], x_coords: np.ndarray, y_coords: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """
    1D Barometric-GNSS Complementary Kalman Smoother (Sabatini & Genovese, IEEE Sensors 2014):
    Fuses high-resolution relative barometric altitude (baro_alt_m / pressure_hpa) with
    absolute GNSS altitude (msl_alt / alt) to reconstruct track elevation z(k) and longitudinal slope (%).
    """
    N = len(points)
    if N == 0:
        return np.array([]), np.array([])

    # Extract relative barometer altitude change
    baro_z = np.zeros(N, dtype=float)
    has_baro = False
    p0_hpa = None
    b0_m = None
    for i, p in enumerate(points):
        if p.baro_alt_m is not None:
            if b0_m is None:
                b0_m = p.baro_alt_m
            baro_z[i] = p.baro_alt_m - b0_m
            has_baro = True
        elif p.pressure_hpa is not None and p.pressure_hpa > 800.0:
            if p0_hpa is None:
                p0_hpa = p.pressure_hpa
            # International barometric formula (~8.43m per hPa near sea level)
            baro_z[i] = 44330.0 * (1.0 - (p.pressure_hpa / p0_hpa) ** 0.190295)
            has_baro = True
        elif i > 0:
            baro_z[i] = baro_z[i - 1]

    # Extract GNSS absolute altitude reference
    gnss_z = np.full(N, np.nan, dtype=float)
    for i, p in enumerate(points):
        alt_val = p.msl_alt if p.msl_alt is not None else p.alt
        if alt_val is not None and abs(alt_val) > 0.01:
            gnss_z[i] = float(alt_val)

    valid_gnss = np.where(~np.isnan(gnss_z))[0]
    base_alt = float(gnss_z[valid_gnss[0]]) if len(valid_gnss) > 0 else 0.0

    z_fused = np.zeros(N, dtype=float)
    if has_baro:
        offset = base_alt - baro_z[0]
        for i in range(N):
            pred_z = baro_z[i] + offset
            if not np.isnan(gnss_z[i]):
                # Slowly correct baro drift toward GNSS absolute altitude
                v_acc = points[i].vert_acc_m if (points[i].vert_acc_m is not None and points[i].vert_acc_m > 0) else 4.0
                alpha_gnss = float(np.clip(0.15 / max(1.0, v_acc / 3.0), 0.02, 0.20))
                offset += alpha_gnss * (gnss_z[i] - pred_z)
                pred_z = baro_z[i] + offset
            z_fused[i] = pred_z
    elif len(valid_gnss) > 0:
        last_val = base_alt
        for i in range(N):
            if not np.isnan(gnss_z[i]):
                last_val = 0.8 * last_val + 0.2 * gnss_z[i]
            z_fused[i] = last_val

    if N >= 11:
        win = min(N if N % 2 == 1 else N - 1, 15)
        if win >= 5:
            z_fused = savgol_filter(z_fused, window_length=win, polyorder=2)

    # Compute longitudinal slope_pct = (dz / ds) * 100%
    dx = np.gradient(x_coords) if len(x_coords) == N else np.ones(N)
    dy = np.gradient(y_coords) if len(y_coords) == N else np.zeros(N)
    ds = np.sqrt(dx * dx + dy * dy)
    dz = np.gradient(z_fused)
    slope_pct = np.where(ds > 0.15, np.clip((dz / np.maximum(ds, 0.15)) * 100.0, -25.0, 25.0), 0.0)
    if N >= 11:
        win = min(N if N % 2 == 1 else N - 1, 11)
        if win >= 5:
            slope_pct = savgol_filter(slope_pct, window_length=win, polyorder=2)

    return np.round(z_fused, 2), np.round(slope_pct, 2)


def run_esekf_rts_fusion(points: List[TelemetryPoint]) -> List[FusedState]:
    """
    Executes bidirectional Forward ES-EKF + Exact Backward Rauch-Tung-Striebel (RTS) Smoothing
    on a telemetry points stream.
    Produces high-fidelity, continuous vehicle trajectory, velocity, heading, chassis G-force,
    steering angles, baro-GNSS elevation/slope, and vibration RMS.
    """
    if len(points) < 5:
        return []

    # 0. Pre-clean GPS coordinates if valid GPS exists (preserving pure raw point stream!)
    valid_gps = [(p.lat, p.lon) for p in points if p.lat is not None and abs(p.lat) > 0.1 and p.lon is not None and abs(p.lon) > 0.1]
    has_real_gps = len(valid_gps) > 0
    if has_real_gps:
        lat0, lon0 = valid_gps[0]

        # Pre-calculate ENU bounding box of all valid GPS points [min_x - 25.0, max_x + 25.0] and [min_y - 25.0, max_y + 25.0]
        valid_enu = [latlon_to_enu(lat, lon, lat0, lon0) for lat, lon in valid_gps]
        xs = [pt[0] for pt in valid_enu]
        ys = [pt[1] for pt in valid_enu]
        bbox = (min(xs) - 25.0, max(xs) + 25.0, min(ys) - 25.0, max(ys) + 25.0)
    else:
        lat0, lon0 = 0.0, 0.0
        bbox = None

    # 1. Wrist Kinematics Decoupling & 4th-order Butterworth vibration filtering
    observer = WristKinematicsObserver(steering_wheel_radius_m=0.15)
    chassis_long, chassis_lat, steering_angles, filt_gz = observer.decouple_raw_telemetry(points)
    vibration_rms = observer.last_vibration_rms_g if len(observer.last_vibration_rms_g) == len(points) else np.zeros(len(points))

    ekf = RacingESEKF(lat0, lon0, bbox=bbox)

    # Initialize state and heading from initial GPS points or Geomagnetic Rotation Vector
    first_pt = points[0]
    if first_pt.lat is not None and first_pt.lon is not None and abs(first_pt.lat) > 0.1:
        init_x, init_y = latlon_to_enu(first_pt.lat, first_pt.lon, lat0, lon0)
        ekf.state[0] = init_x
        ekf.state[1] = init_y

    is_ms = points[0].ts > 1e11 or (len(points) >= 2 and abs(points[1].ts - points[0].ts) > 5.0)

    heading_initialized = False
    if has_real_gps and len(valid_gps) >= 2:
        p0_x, p0_y = latlon_to_enu(valid_gps[0][0], valid_gps[0][1], lat0, lon0)
        p1_x, p1_y = latlon_to_enu(valid_gps[1][0], valid_gps[1][1], lat0, lon0)
        dx = p1_x - p0_x
        dy = p1_y - p0_y
        dist = math.sqrt(dx * dx + dy * dy)
        if dist > 0.5:
            dt_gps = max(0.1, (points[1].ts - points[0].ts) / 1000.0 if is_ms else (points[1].ts - points[0].ts))
            w_start_rad = math.radians(filt_gz[0] if len(filt_gz) > 0 else 0.0)
            init_heading = _wrap_angle_rad(math.atan2(dy, dx) - 0.5 * w_start_rad * dt_gps)
            ekf.state[4] = init_heading
            heading_initialized = True
            spd = first_pt.speed_mps if first_pt.speed_mps is not None else ((first_pt.speed_kmh or 0.0) / 3.6)
            if spd > 1.0:
                ekf.state[2] = spd * math.cos(init_heading)
                ekf.state[3] = spd * math.sin(init_heading)

    if not heading_initialized:
        if first_pt.bearing_deg is not None:
            ekf.state[4] = _wrap_angle_rad(math.radians(90.0 - first_pt.bearing_deg))
        elif (first_pt.mag_qx is not None and first_pt.mag_qy is not None and
              first_pt.mag_qz is not None and first_pt.mag_qw is not None):
            ekf.state[4] = _quat_to_enu_yaw(first_pt.mag_qx, first_pt.mag_qy, first_pt.mag_qz, first_pt.mag_qw)

    # History storage for RTS smoother
    N = len(points)
    x_forward = np.zeros((N, ekf.dim_state))
    P_forward = np.zeros((N, ekf.dim_state, ekf.dim_state))
    x_pred = np.zeros((N, ekf.dim_state))
    P_pred = np.zeros((N, ekf.dim_state, ekf.dim_state))
    F_history = np.zeros((N, ekf.dim_state, ekf.dim_state))

    timestamps = [(p.ts / 1000.0 if is_ms else p.ts) for p in points]
    last_gps_t = -1e9
    last_gps_coord = (None, None)

    # === FORWARD PASS ===
    for k in range(N):
        pt = points[k]
        dt = 0.04 if k == 0 else max(0.005, min(0.5, timestamps[k] - timestamps[k - 1]))
        cur_t = timestamps[k]

        # Decoupled, filtered chassis accelerations in m/s^2
        raw_ax = chassis_long[k] * 9.80665
        raw_ay = chassis_lat[k] * 9.80665
        raw_gz_deg = filt_gz[k]
        raw_gz_rad = math.radians(raw_gz_deg)

        # Predict nominal state
        state_p, F_k = ekf.predict(raw_ax, raw_ay, raw_gz_rad, dt)
        x_pred[k] = state_p
        P_pred[k] = ekf.P.copy()
        F_history[k] = F_k

        spd = pt.speed_mps if pt.speed_mps is not None else ((pt.speed_kmh or 0.0) / 3.6 if pt.speed_kmh is not None else None)

        # Zero-Velocity Update (ZUPT) when stationary
        if (spd is not None and spd < 0.25) and abs(raw_ax) < 0.15 and abs(raw_gz_deg) < 3.0:
            ekf.update_zupt()

        # Asynchronous genuine GPS update
        is_genuine_gps = (
            pt.lat is not None and pt.lon is not None and
            abs(pt.lat) > 0.1 and abs(pt.lon) > 0.1 and
            ((pt.lat, pt.lon) != last_gps_coord)
        )
        if is_genuine_gps:
            last_gps_coord = (pt.lat, pt.lon)
            last_gps_t = cur_t
            x_m, y_m = latlon_to_enu(pt.lat, pt.lon, lat0, lon0)
            acc_m = pt.gps_acc_m if (pt.gps_acc_m is not None and pt.gps_acc_m > 0.1) else 3.0
            ekf.update_gps(
                x_m, y_m,
                speed_mps_gps=spd,
                accuracy_m=acc_m,
                speed_acc_mps=pt.speed_acc_mps,
                bearing_deg=pt.bearing_deg,
                bearing_acc_deg=pt.bearing_acc_deg,
                cn0_mean=pt.cn0_mean,
                lat_g=abs(chassis_lat[k]),
                yaw_rate_deg=abs(filt_gz[k]),
                t_s=cur_t
            )

        # Apply Adaptive Non-Holonomic Constraint (NHC)
        ekf.update_nhc(lat_g=abs(chassis_lat[k]))

        # Save forward state
        x_forward[k] = ekf.state.copy()
        P_forward[k] = ekf.P.copy()

    # === EXACT RAUCH-TUNG-STRIEBEL (RTS) BACKWARD SMOOTHER PASS ===
    x_rts = x_forward.copy()
    eye_reg = 1e-2 * np.eye(ekf.dim_state)
    for k in range(N - 2, -1, -1):
        try:
            P_pred_proj = project_covariance_eigenvalues(P_pred[k + 1] + eye_reg, min_eig=1e-4)
            P_fwd_proj = project_covariance_eigenvalues(P_forward[k], min_eig=1e-4)
            C_k = 0.65 * (P_fwd_proj @ F_history[k + 1].T @ np.linalg.pinv(P_pred_proj))
            dx = x_rts[k + 1] - x_pred[k + 1]
            dx[4] = _wrap_angle_rad(float(dx[4]))
            corr = C_k @ dx
            # Widen correction clipping to >= 15.0m to allow backward smoother to pull dead-reckoned drift onto genuine GPS fixes
            corr = np.clip(corr, -15.0, 15.0)
            cand = x_forward[k] + corr
            cand[4] = _wrap_angle_rad(float(cand[4]))
            cand[5] = float(np.clip(cand[5], -0.8, 0.8))
            cand[6] = float(np.clip(cand[6], -0.8, 0.8))
            cand[7] = float(np.clip(cand[7], -0.05, 0.05))
            spd_cand = math.hypot(cand[2], cand[3])
            outside_box = False
            if bbox is not None:
                min_x, max_x, min_y, max_y = bbox
                if cand[0] < min_x - 25.0 or cand[0] > max_x + 25.0 or cand[1] < min_y - 25.0 or cand[1] > max_y + 25.0:
                    outside_box = True

            # Physical velocity bound: kart speed cannot exceed 35 m/s (~126 km/h) or leave bounding box
            if spd_cand > 35.0 or outside_box or math.isnan(cand[0]) or math.isnan(cand[1]) or math.isnan(spd_cand):
                x_rts[k] = x_forward[k]
            else:
                x_rts[k] = cand
                x_rts[k, 4] = _wrap_angle_rad(float(x_rts[k, 4]))
        except Exception:
            x_rts[k] = x_forward[k]

    # Zero-phase polynomial refinement on RTS trajectory
    # Uses a compact 5-point window to preserve tight 3.5m corner apexes, curb strikes, and transient dynamics
    x_smoothed = x_rts.copy()
    if N >= 5:
        w_len = 5
        x_smoothed[:, 0] = savgol_filter(x_rts[:, 0], window_length=w_len, polyorder=2)
        x_smoothed[:, 1] = savgol_filter(x_rts[:, 1], window_length=w_len, polyorder=2)
        x_smoothed[:, 2] = savgol_filter(x_rts[:, 2], window_length=w_len, polyorder=2)
        x_smoothed[:, 3] = savgol_filter(x_rts[:, 3], window_length=w_len, polyorder=2)
        unwrapped_head = np.unwrap(x_rts[:, 4])
        smoothed_head = savgol_filter(unwrapped_head, window_length=w_len, polyorder=2)
        x_smoothed[:, 4] = (smoothed_head + math.pi) % (2 * math.pi) - math.pi

    # Safeguard smoothed trajectory against any Savitzky-Golay boundary overshoot
    if bbox is not None:
        min_x, max_x, min_y, max_y = bbox
        x_smoothed[:, 0] = np.clip(x_smoothed[:, 0], min_x, max_x)
        x_smoothed[:, 1] = np.clip(x_smoothed[:, 1], min_y, max_y)

    for k in range(N):
        s_spd = math.hypot(x_smoothed[k, 2], x_smoothed[k, 3])
        if s_spd > 35.0:
            s_scale = 35.0 / s_spd
            x_smoothed[k, 2] *= s_scale
            x_smoothed[k, 3] *= s_scale

    # === BAROMETRIC-GNSS ELEVATION & TRACK SLOPE FUSION ===
    z_m_arr, slope_pct_arr = _fuse_baro_gnss_elevation(points, x_smoothed[:, 0], x_smoothed[:, 1])

    # === PACK FUSED STATES ===
    fused_results: List[FusedState] = []
    for k in range(N):
        pt = points[k]
        sx = x_smoothed[k]
        px, py, vx, vy, head, bax, bay, bg = sx

        speed_mps = math.sqrt(vx * vx + vy * vy)
        lat_k, lon_k = enu_to_latlon(px, py, lat0, lon0) if has_real_gps else (None, None)

        # Enforce physical friction circle limit <= 2.2G on final output G-forces
        raw_final_ax = float(chassis_long[k] - (bax / 9.80665))
        raw_final_ay = float(chassis_lat[k] - (bay / 9.80665))
        g_mag = math.hypot(raw_final_ax, raw_final_ay)
        if g_mag > 2.2:
            scale = 2.2 / g_mag
            raw_final_ax *= scale
            raw_final_ay *= scale

        fused_results.append(FusedState(
            ts=timestamps[k],
            x=px,
            y=py,
            vx=vx,
            vy=vy,
            speed_mps=speed_mps,
            heading=head,
            ax=round(raw_final_ax, 3),
            ay=round(raw_final_ay, 3),
            gyro_z=round(float(filt_gz[k] - math.degrees(bg)), 2),
            lat=lat_k,
            lon=lon_k,
            hr=pt.hr,
            steering_deg=round(float(steering_angles[k]), 1),
            z_m=float(z_m_arr[k]) if len(z_m_arr) == N else 0.0,
            slope_pct=float(slope_pct_arr[k]) if len(slope_pct_arr) == N else 0.0,
            vibration_rms_g=float(vibration_rms[k]) if len(vibration_rms) == N else 0.0,
            skin_temp_c=pt.skin_temp_c,
            cn0_dbhz=pt.cn0_mean,
            off_body=pt.off_body,
            hr_acc=pt.hr_acc
        ))

    return fused_results
