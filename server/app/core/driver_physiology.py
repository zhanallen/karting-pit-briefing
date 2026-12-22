import math
import numpy as np
from typing import List, Optional, Dict, Any
from ..models.schemas import LapSummary

class DriverPhysiologyEngine:
    """
    Driver Biometric, Cardiovascular Load & Thermal Strain Engine:
    1. Off-body & PPG optical confidence gating (off_body != True and hr_acc != 0).
    2. Karvonen Heart Rate Reserve (%HRR) & Banister Exponential TRIMP (Banister, 1991; Jacobs et al., MSSE 2002).
    3. Wrist Physiological & Thermal Strain Index (PSI_wrist, 0.0 - 10.0) (Moran et al., 1998; Buller et al., 2013).
    4. Cross-lap Cardiovascular Drift (cardiac_drift_pct) across a racing session.
    """
    def __init__(self, hr_rest: float = 65.0, hr_max: float = 195.0, skin_temp_base_c: float = 32.8):
        self.hr_rest = hr_rest
        self.hr_max = max(hr_rest + 30.0, hr_max)
        self.skin_temp_base_c = skin_temp_base_c

    def filter_valid_biometrics(self, hrs: List[Optional[int]],
                                skin_temps: List[Optional[float]],
                                off_body_flags: Optional[List[Optional[bool]]] = None,
                                hr_accs: Optional[List[Optional[int]]] = None) -> Dict[str, List[Any]]:
        """
        Rejects optical PPG artifacts when watch is off-wrist (off_body == True)
        or sensor contact confidence is zero (hr_acc == 0).
        """
        N = len(hrs)
        clean_hrs: List[Optional[int]] = []
        clean_temps: List[Optional[float]] = []

        for i in range(N):
            is_off = (off_body_flags[i] is True) if (off_body_flags and i < len(off_body_flags)) else False
            acc = hr_accs[i] if (hr_accs and i < len(hr_accs)) else None
            low_conf = (acc is not None and acc == 0)

            hr_val = hrs[i] if i < len(hrs) else None
            temp_val = skin_temps[i] if (skin_temps and i < len(skin_temps)) else None

            if is_off or low_conf or hr_val is None or hr_val <= 35 or hr_val > 230:
                clean_hrs.append(None)
            else:
                clean_hrs.append(int(hr_val))

            if is_off or temp_val is None or temp_val < 20.0 or temp_val > 43.0:
                clean_temps.append(None)
            else:
                clean_temps.append(round(float(temp_val), 2))

        return {
            "heart_rates": clean_hrs,
            "skin_temps_c": clean_temps
        }

    def analyze_lap_physiology(self, heart_rates: List[Optional[int]],
                               skin_temps_c: List[Optional[float]],
                               timestamps_s: List[float]) -> Dict[str, Any]:
        """
        Computes per-point PSI scores (0-10), Banister TRIMP load, peak PSI, and average skin temp.
        """
        N = len(heart_rates)
        if N == 0:
            return {
                "psi_scores": [],
                "trimp_load": None,
                "peak_psi": None,
                "avg_skin_temp_c": None,
                "avg_hrr_pct": None
            }

        psi_scores: List[float] = []
        trimp_total = 0.0
        hrr_vals: List[float] = []
        valid_temps = [t for t in skin_temps_c if t is not None and t > 20.0]
        avg_temp = round(float(np.mean(valid_temps)), 2) if valid_temps else None
        last_valid_temp = valid_temps[0] if valid_temps else self.skin_temp_base_c
        last_valid_hr: Optional[float] = None

        for i in range(N):
            dt_min = 0.0
            if i > 0 and i < len(timestamps_s):
                dt_s = max(0.0, min(2.0, timestamps_s[i] - timestamps_s[i - 1]))
                dt_min = dt_s / 60.0

            hr = heart_rates[i]
            if hr is not None and hr > 35:
                last_valid_hr = float(hr)

            temp = skin_temps_c[i] if (skin_temps_c and i < len(skin_temps_c)) else None
            if temp is not None and temp > 20.0:
                last_valid_temp = float(temp)

            if last_valid_hr is not None:
                # Karvonen Heart Rate Reserve fraction (0.0 to 1.0)
                hrr_frac = float(np.clip((last_valid_hr - self.hr_rest) / (self.hr_max - self.hr_rest), 0.0, 1.0))
                hrr_vals.append(hrr_frac * 100.0)

                # Banister Exponential TRIMP increment: dt_min * HRR * 0.64 * exp(1.92 * HRR)
                if dt_min > 0.0:
                    trimp_total += dt_min * hrr_frac * 0.64 * math.exp(1.92 * hrr_frac)

                # Thermal strain component (0.0 to 1.0 over 32.8C -> 38.5C wrist temperature rise)
                temp_frac = float(np.clip((last_valid_temp - self.skin_temp_base_c) / (38.5 - self.skin_temp_base_c), 0.0, 1.0))

                # Wearable Physiological Strain Index (0.0 - 10.0)
                psi = 5.0 * hrr_frac + 5.0 * temp_frac
                psi_scores.append(round(float(np.clip(psi, 0.0, 10.0)), 2))
            else:
                psi_scores.append(0.0)

        has_hr = len(hrr_vals) > 0
        peak_psi = round(float(max(psi_scores)), 2) if (has_hr and psi_scores) else None
        trimp_val = round(float(trimp_total), 2) if has_hr else None
        avg_hrr = round(float(np.mean(hrr_vals)), 1) if has_hr else None

        return {
            "psi_scores": psi_scores,
            "trimp_load": trimp_val,
            "peak_psi": peak_psi,
            "avg_skin_temp_c": avg_temp,
            "avg_hrr_pct": avg_hrr
        }

    def compute_session_cardiac_drift(self, laps: List[LapSummary]) -> Optional[float]:
        """
        Computes Cardiovascular Drift (%) across valid laps in a stint:
        Compares average HR / pace ratio between the second half and first half of the session.
        """
        valid = [l for l in laps if l.is_valid and l.avg_hr is not None and l.avg_hr > 50]
        if len(valid) < 2:
            return None

        mid = max(1, len(valid) // 2)
        first_half = valid[:mid]
        second_half = valid[mid:]

        hr_first = float(np.mean([l.avg_hr for l in first_half if l.avg_hr is not None]))
        hr_second = float(np.mean([l.avg_hr for l in second_half if l.avg_hr is not None]))
        if hr_first <= 40.0:
            return None

        drift_pct = ((hr_second - hr_first) / hr_first) * 100.0
        return round(float(drift_pct), 2)
