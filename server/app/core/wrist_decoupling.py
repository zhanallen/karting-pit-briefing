import math
import numpy as np
from typing import List, Tuple, Optional, Dict
from scipy.signal import butter, filtfilt, savgol_filter
from ..models.schemas import TelemetryPoint

def filter_vibrations(signal: np.ndarray, sample_rate_hz: float = 25.0, cutoff_hz: float = 7.0) -> np.ndarray:
    """
    Applies a 4th-order zero-phase Butterworth low-pass filter to strip chassis and engine vibration
    (30Hz - 100Hz+) from raw smartwatch IMU signals while preserving driver input dynamics.
    """
    if len(signal) < 18:
        return signal.copy()
    
    nyquist = 0.5 * sample_rate_hz
    norm_cutoff = min(0.95, max(0.05, cutoff_hz / nyquist))
    try:
        b, a = butter(4, norm_cutoff, btype='low')
        # filtfilt performs forward-backward zero-phase filtering
        return filtfilt(b, a, signal)
    except Exception:
        # Fallback to Savitzky-Golay polynomial smoothing
        window = min(len(signal) if len(signal) % 2 != 0 else len(signal) - 1, 11)
        if window >= 5:
            return savgol_filter(signal, window_length=window, polyorder=2)
        return signal.copy()

def _quat_conjugate(q: np.ndarray) -> np.ndarray:
    """Returns conjugate of quaternion [qx, qy, qz, qw]."""
    return np.array([-q[0], -q[1], -q[2], q[3]], dtype=float)

def _quat_multiply(q1: np.ndarray, q2: np.ndarray) -> np.ndarray:
    """Hamilton product of two quaternions [x, y, z, w]."""
    x1, y1, z1, w1 = q1
    x2, y2, z2, w2 = q2
    return np.array([
        w1 * x2 + x1 * w2 + y1 * z2 - z1 * y2,
        w1 * y2 - x1 * z2 + y1 * w2 + z1 * x2,
        w1 * z2 + x1 * y2 - y1 * x2 + z1 * w2,
        w1 * w2 - x1 * x2 - y1 * y2 - z1 * z2
    ], dtype=float)

def _extract_twist_angle_deg(q_rel: np.ndarray, axis: np.ndarray) -> float:
    """
    Twist-Swing Decomposition (Karataş et al., IEEE INFOCOM 2016):
    Projects the vector part of relative quaternion q_rel onto the steering column axis
    to isolate pure steering wheel rotation angle in degrees, immune to 3D wrist tilt (swing).
    """
    v = q_rel[:3]
    w = float(q_rel[3])
    proj = float(np.dot(v, axis))
    norm = math.sqrt(proj * proj + w * w)
    if norm < 1e-8:
        return 0.0
    proj /= norm
    w /= norm
    if w < 0.0:
        proj = -proj
        w = -w
    angle_rad = 2.0 * math.atan2(proj, max(1e-8, w))
    return math.degrees(angle_rad)

class WristKinematicsObserver:
    """
    Observer for decomposing wrist-worn smartwatch sensor dynamics into:
    1. Pure vehicle chassis lateral and longitudinal G-forces (decoupling r * w^2 centripetal
       and r * alpha tangential hand-on-wheel artifacts, plus gravity tilt leakage).
    2. Continuous physical steering wheel angle delta(t) in degrees via 3D Quaternion
       Twist-Swing decomposition fused with high-rate gyro integration.
    3. High-frequency vertical vibration & kerb strike RMS profile (ISO 8608 / ISO 2631-1).
    """
    def __init__(self, steering_wheel_radius_m: float = 0.15, tau_centering_sec: float = 3.5):
        self.r_wheel = steering_wheel_radius_m
        self.tau = tau_centering_sec
        self.max_steering_angle_deg = 120.0  # Physical kart steering stop
        self.last_vibration_rms_g: np.ndarray = np.array([])
        self.last_sample_rate_hz: float = 25.0
        self.last_steering_jerk_dps2: np.ndarray = np.array([])

    def decouple_raw_telemetry(self, points: List[TelemetryPoint], curvatures: Optional[np.ndarray] = None) -> Tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        """
        Decomposes raw TelemetryPoints (25Hz - 50Hz) before EKF fusion.
        Accounts for left-hand watch mounting (9 o'clock position on steering wheel):
        - When turning left (theta > 0), left hand rotates counter-clockwise.
        - When turning right (theta < 0), left hand rotates clockwise.
        - De-rotates wrist accelerometer into chassis frame using steering twist angle theta_steer.
        - Fuses kinematic lateral acceleration ay,kin = (v * w_z) / 9.80665 in corners (v >= 2.5 m/s):
          ay,fused = 0.70(v * w_z) + 0.15 ay,IMU + 0.15(v^2 * kappa) (or 0.80/0.20 if curvature not available).
        - Clamps total G-force to physical tire friction circle <= 2.2G.

        Returns:
            chassis_long_g: np.ndarray (in Gs)
            chassis_lat_g: np.ndarray (in Gs)
            steering_angles_deg: np.ndarray (in degrees)
            chassis_yaw_rate_dps: np.ndarray (in deg/s)
        Also populates self.last_vibration_rms_g, self.last_sample_rate_hz, self.last_steering_jerk_dps2.
        """
        if not points:
            self.last_vibration_rms_g = np.array([])
            self.last_steering_jerk_dps2 = np.array([])
            return np.array([]), np.array([]), np.array([]), np.array([])

        N = len(points)
        # 1. Timing & Dynamic Sample Rate Detection (25Hz vs 50Hz Pixel Watch 4)
        is_ms = points[0].ts > 1e11 or (N >= 2 and abs(points[1].ts - points[0].ts) > 5.0)
        ts = np.array([(p.ts / 1000.0 if is_ms else p.ts) for p in points], dtype=float)
        if N >= 2:
            dts = np.diff(ts)
            valid_dts = dts[dts > 0.001]
            median_dt = float(np.median(valid_dts)) if len(valid_dts) > 0 else 0.04
            sample_rate_hz = float(np.clip(1.0 / median_dt, 10.0, 100.0))
        else:
            sample_rate_hz = 25.0
        self.last_sample_rate_hz = round(sample_rate_hz, 2)

        # Ground speed extraction & interpolation across the stint
        speeds_mps = np.zeros(N, dtype=float)
        has_speed_arr = []
        for i, p in enumerate(points):
            spd = p.speed_mps if p.speed_mps is not None else ((p.speed_kmh / 3.6) if p.speed_kmh is not None else None)
            if spd is not None and spd >= 0.0:
                speeds_mps[i] = spd
                has_speed_arr.append(i)

        if len(has_speed_arr) >= 2 and len(has_speed_arr) < N:
            valid_idx = np.array(has_speed_arr)
            valid_ts = ts[valid_idx]
            valid_spds = speeds_mps[valid_idx]
            speeds_mps = np.interp(ts, valid_ts, valid_spds)
        elif len(has_speed_arr) == 1:
            speeds_mps[:] = speeds_mps[has_speed_arr[0]]

        # 2. Extract linear acceleration or gravity-compensated raw acceleration
        raw_ax = np.zeros(N, dtype=float)  # Forward/braking
        raw_ay = np.zeros(N, dtype=float)  # Lateral
        raw_az = np.zeros(N, dtype=float)  # Vertical
        for i, p in enumerate(points):
            if p.accel_y is not None:
                raw_ax[i] = p.accel_y
            elif p.raw_ay is not None and p.grav_y is not None:
                raw_ax[i] = p.raw_ay - p.grav_y

            if p.accel_x is not None:
                raw_ay[i] = p.accel_x
            elif p.raw_ax is not None and p.grav_x is not None:
                raw_ay[i] = p.raw_ax - p.grav_x

            if p.accel_z is not None:
                raw_az[i] = p.accel_z
            elif p.raw_az is not None and p.grav_z is not None:
                raw_az[i] = p.raw_az - p.grav_z
            elif p.raw_az is not None:
                raw_az[i] = p.raw_az - 9.80665

        raw_gx = np.array([p.gyro_x if p.gyro_x is not None else 0.0 for p in points], dtype=float)
        raw_gy = np.array([p.gyro_y if p.gyro_y is not None else 0.0 for p in points], dtype=float)
        raw_gz = np.array([p.gyro_z if p.gyro_z is not None else 0.0 for p in points], dtype=float)

        # Convert m/s^2 to G if values exceed 3.5
        if len(raw_ax) > 0 and np.max(np.abs(raw_ax)) > 3.5:
            raw_ax = raw_ax / 9.80665
        if len(raw_ay) > 0 and np.max(np.abs(raw_ay)) > 3.5:
            raw_ay = raw_ay / 9.80665
        if len(raw_az) > 0 and np.max(np.abs(raw_az)) > 3.5:
            raw_az = raw_az / 9.80665

        # 3. 4th-order Butterworth low-pass filter using true detected sample rate
        filt_ax = filter_vibrations(raw_ax, sample_rate_hz=sample_rate_hz, cutoff_hz=7.0)
        filt_ay = filter_vibrations(raw_ay, sample_rate_hz=sample_rate_hz, cutoff_hz=7.0)
        filt_gz = filter_vibrations(raw_gz, sample_rate_hz=sample_rate_hz, cutoff_hz=8.0)

        # 4. High-Frequency Vertical Vibration & Kerb Strike Extractor (ISO 8608 / ISO 2631-1)
        # Combine vertical acceleration high-frequency energy, planar high-pass residual, and roll/pitch rate energy
        hp_ax = raw_ax - filt_ax
        hp_ay = raw_ay - filt_ay
        filt_az = filter_vibrations(raw_az, sample_rate_hz=sample_rate_hz, cutoff_hz=4.0)
        hp_az = raw_az - filt_az
        roll_pitch_energy_g = np.sqrt(raw_gx * raw_gx + raw_gy * raw_gy) * 0.05
        inst_vib_sq = hp_az * hp_az + 0.5 * (hp_ax * hp_ax + hp_ay * hp_ay) + (raw_az * raw_az * 0.35) + roll_pitch_energy_g * roll_pitch_energy_g
        win_len = max(3, min(N, int(round(sample_rate_hz * 0.16))))  # ~160ms RMS window
        kernel = np.ones(win_len, dtype=float) / float(win_len)
        vib_rms = np.sqrt(np.maximum(0.0, np.convolve(inst_vib_sq, kernel, mode='same')))
        self.last_vibration_rms_g = np.round(vib_rms, 3)

        # 5. Check for 3D Game Rotation Vector Quaternion (rot_qx, rot_qy, rot_qz, rot_qw)
        has_quat = any(
            p.rot_qx is not None and p.rot_qy is not None and p.rot_qz is not None and p.rot_qw is not None
            for p in points
        )
        quat_twist_angles = np.zeros(N, dtype=float)
        if has_quat:
            q_ref = None
            steer_axis = np.array([0.0, 0.0, 1.0], dtype=float)
            for i, p in enumerate(points):
                if p.rot_qx is not None and p.rot_qy is not None and p.rot_qz is not None and p.rot_qw is not None:
                    q_cur = np.array([p.rot_qx, p.rot_qy, p.rot_qz, p.rot_qw], dtype=float)
                    q_norm = np.linalg.norm(q_cur)
                    if q_norm > 1e-6:
                        q_cur = q_cur / q_norm
                        if q_ref is None:
                            q_ref = q_cur.copy()
                            # Estimate steering column axis from gravity vector if present
                            if p.grav_x is not None and p.grav_y is not None and p.grav_z is not None:
                                g_vec = np.array([p.grav_x, p.grav_y, p.grav_z], dtype=float)
                                g_norm = np.linalg.norm(g_vec)
                                if g_norm > 1.0:
                                    steer_axis = g_vec / g_norm
                        q_rel = _quat_multiply(_quat_conjugate(q_ref), q_cur)
                        quat_twist_angles[i] = _extract_twist_angle_deg(q_rel, steer_axis)
                elif i > 0:
                    quat_twist_angles[i] = quat_twist_angles[i - 1]

        chassis_lat = np.zeros(N, dtype=float)
        chassis_long = np.zeros(N, dtype=float)
        steering_angles = np.zeros(N, dtype=float)
        steering_jerk = np.zeros(N, dtype=float)
        curr_steer_deg = 0.0
        prev_w_rad = math.radians(filt_gz[0]) if N > 0 else 0.0

        for k in range(N):
            dt = (1.0 / sample_rate_hz) if k == 0 else max(0.005, min(0.5, ts[k] - ts[k - 1]))
            gz_dps = filt_gz[k]
            w_rad = math.radians(gz_dps)
            alpha_rad = (w_rad - prev_w_rad) / dt if k > 0 else 0.0
            prev_w_rad = w_rad
            steering_jerk[k] = round(math.degrees(alpha_rad), 2)

            # 6. Wrist rotational centripetal (r * w^2) & tangential (r * alpha) compensation
            a_centripetal_g = (self.r_wheel * (w_rad * w_rad)) / 9.80665
            a_tangential_g = (self.r_wheel * alpha_rad) / 9.80665
            sign_w = 1.0 if gz_dps > 0.0 else (-1.0 if gz_dps < 0.0 else 0.0)

            # Deduce centripetal & tangential hand-on-wheel parasitic forces
            clean_lat = filt_ay[k] - sign_w * (0.5 * a_centripetal_g) - 0.15 * a_tangential_g
            clean_long = filt_ax[k] - 0.15 * a_centripetal_g

            # 7. Leaky integration for continuous Steering Angle delta(t) + Quaternion Twist fusion
            decay = math.exp(-dt / self.tau)
            gyro_steer_deg = (curr_steer_deg + gz_dps * dt) * decay

            if has_quat and abs(quat_twist_angles[k]) > 0.01:
                curr_steer_deg = 0.75 * gyro_steer_deg + 0.25 * quat_twist_angles[k]
            else:
                curr_steer_deg = gyro_steer_deg

            # Straight-line auto-centering: when driving straight (low lat G and low yaw rate)
            if abs(clean_lat) < 0.2 and abs(gz_dps) < 15.0:
                curr_steer_deg *= 0.88  # Accelerate centering decay to 0

            # Clamp to physical kart steering lock limits
            curr_steer_deg = max(-self.max_steering_angle_deg, min(self.max_steering_angle_deg, curr_steer_deg))
            steering_angles[k] = round(float(curr_steer_deg), 1)

            # 8. Left-Hand Wrist Kinematics (9 o'clock position):
            # Left-hand watch mounting: when turning steering wheel left (theta > 0), left hand rotates
            # counter-clockwise; turning right (theta < 0), left hand rotates clockwise.
            # De-rotate wrist accelerometer into chassis coordinate frame using steering twist angle theta_steer:
            theta_rad = math.radians(curr_steer_deg)
            cos_t = math.cos(theta_rad)
            cos_safe = max(0.20, abs(cos_t))
            ay_derot = clean_lat / cos_safe if cos_t > 0 else clean_lat
            ax_derot = clean_long

            # 9. Kinematic Cross-Validation & Fusion:
            # Calculate kinematic lateral acceleration ay,kin = (v * w_z) / 9.80665
            # In corners (v >= 2.5 m/s), fuse:
            # ay,fused = 0.70(v * w_z) + 0.15 ay,IMU + 0.15(v^2 * kappa)
            # (or if curvature not yet available: 0.80(v * w_z) + 0.20 ay,IMU)
            v_k = speeds_mps[k]
            if v_k >= 2.5 and abs(gz_dps) > 1.0:
                ay_kin = (v_k * w_rad) / 9.80665
                if curvatures is not None and len(curvatures) == N:
                    kappa_k = curvatures[k]
                    ay_curv = (v_k * v_k * kappa_k) / 9.80665
                    ay_fused = 0.70 * ay_kin + 0.15 * ay_derot + 0.15 * ay_curv
                else:
                    ay_fused = 0.80 * ay_kin + 0.20 * ay_derot
            else:
                ay_fused = ay_derot

            ax_fused = ax_derot

            # 10. Physical Friction Circle Limit (Kart Tire Physics):
            # Enforce sqrt(ax^2 + ay^2) <= 2.2G.
            # Any raw sensor spike exceeding 2.2G must be scaled down along the friction circle:
            # scale = 2.2 / sqrt(ax^2 + ay^2) => ax <- ax * scale, ay <- ay * scale
            g_mag = math.hypot(ax_fused, ay_fused)
            if g_mag > 2.2:
                scale = 2.2 / g_mag
                ax_fused *= scale
                ay_fused *= scale

            chassis_lat[k] = round(float(ay_fused), 3)
            chassis_long[k] = round(float(ax_fused), 3)

        self.last_steering_jerk_dps2 = steering_jerk
        return chassis_long, chassis_lat, steering_angles, filt_gz

    def decouple_full_spectrum(self, points: List[TelemetryPoint], curvatures: Optional[np.ndarray] = None) -> Dict[str, object]:
        """
        Full-spectrum wrapper returning both standard decoupled arrays and high-frequency
        vibration RMS, detected sample rate, and steering angular acceleration.
        """
        c_long, c_lat, angles, filt_gz = self.decouple_raw_telemetry(points, curvatures=curvatures)
        return {
            "chassis_long_g": c_long,
            "chassis_lat_g": c_lat,
            "steering_angles_deg": angles,
            "chassis_yaw_rate_dps": filt_gz,
            "vibration_rms_g": self.last_vibration_rms_g,
            "sample_rate_hz": self.last_sample_rate_hz,
            "steering_jerk_dps2": self.last_steering_jerk_dps2
        }

    def process_stint(self, fused_states, curvatures: Optional[List[float]] = None) -> Tuple[List[float], List[float], List[float]]:
        """Backward compatibility for existing FusedState calls."""
        if not fused_states:
            return [], [], []
        # If fused_states already has non-zero steering_deg, use them
        has_angles = any(getattr(s, 'steering_deg', 0.0) != 0.0 for s in fused_states)
        if has_angles:
            chassis_lat_g = [s.ay for s in fused_states]
            chassis_long_g = [s.ax for s in fused_states]
            steering_angles_deg = [getattr(s, 'steering_deg', 0.0) for s in fused_states]
            return chassis_lat_g, chassis_long_g, steering_angles_deg

        # Otherwise compute from fused_states directly
        chassis_lat_g = []
        chassis_long_g = []
        steering_angles_deg = []
        curr_steer = 0.0
        last_t = fused_states[0].ts
        for i, s in enumerate(fused_states):
            dt = max(0.005, min(0.5, s.ts - last_t)) if i > 0 else 0.04
            last_t = s.ts
            w_rad = math.radians(s.gyro_z)
            a_centripetal_g = (self.r_wheel * (w_rad * w_rad)) / 9.80665
            sign_w = 1.0 if s.gyro_z > 0 else (-1.0 if s.gyro_z < 0 else 0.0)
            clean_lat = s.ay - sign_w * (0.5 * a_centripetal_g)
            clean_long = s.ax
            decay = math.exp(-dt / self.tau)
            curr_steer = (curr_steer + s.gyro_z * dt) * decay
            if abs(clean_lat) < 0.2 and abs(s.gyro_z) < 15.0:
                curr_steer *= 0.88
            curr_steer = max(-self.max_steering_angle_deg, min(self.max_steering_angle_deg, curr_steer))

            # Left-hand watch de-rotation into chassis frame
            theta_rad = math.radians(curr_steer)
            cos_t = math.cos(theta_rad)
            cos_safe = max(0.20, abs(cos_t))
            ay_derot = clean_lat / cos_safe if cos_t > 0 else clean_lat
            ax_derot = clean_long

            # Kinematic Cross-Validation & Fusion in corners (v >= 2.5 m/s)
            v_k = s.speed_mps if getattr(s, 'speed_mps', None) is not None else 0.0
            if v_k >= 2.5 and abs(s.gyro_z) > 1.0:
                ay_kin = (v_k * w_rad) / 9.80665
                if curvatures is not None and len(curvatures) == len(fused_states):
                    ay_curv = (v_k * v_k * curvatures[i]) / 9.80665
                    ay_fused = 0.70 * ay_kin + 0.15 * ay_derot + 0.15 * ay_curv
                else:
                    ay_fused = 0.80 * ay_kin + 0.20 * ay_derot
            else:
                ay_fused = ay_derot

            ax_fused = ax_derot

            # Friction circle clamp <= 2.2G
            g_mag = math.hypot(ax_fused, ay_fused)
            if g_mag > 2.2:
                scale = 2.2 / g_mag
                ax_fused *= scale
                ay_fused *= scale

            chassis_lat_g.append(round(float(ay_fused), 3))
            chassis_long_g.append(round(float(ax_fused), 3))
            steering_angles_deg.append(round(float(curr_steer), 1))
        return chassis_lat_g, chassis_long_g, steering_angles_deg
