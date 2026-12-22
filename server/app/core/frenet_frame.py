import math
import numpy as np
from typing import List, Tuple, Dict, Optional
from scipy.spatial import cKDTree

class FrenetFrameConverter:
    """
    Transforms Cartesian trajectory (x, y) into Frenet coordinates (s, d):
    s: Longitudinal progress along reference path in meters.
    d: Perpendicular lateral deviation from reference path (meters).
    """
    def __init__(self, ref_x: np.ndarray, ref_y: np.ndarray, track_width_m: float = 8.0):
        self.ref_x = np.asarray(ref_x, dtype=float)
        self.ref_y = np.asarray(ref_y, dtype=float)
        self.track_width = float(track_width_m)

        if len(self.ref_x) >= 2:
            # Compute cumulative arc length of reference path
            dx = np.diff(self.ref_x)
            dy = np.diff(self.ref_y)
            seg_lens = np.sqrt(dx * dx + dy * dy)
            self.s_ref = np.concatenate([[0.0], np.cumsum(seg_lens)])
            self.total_length = float(self.s_ref[-1])
            ref_points = np.column_stack((self.ref_x, self.ref_y))
            self.tree = cKDTree(ref_points)
        elif len(self.ref_x) == 1:
            self.s_ref = np.array([0.0])
            self.total_length = 0.0
            ref_points = np.column_stack((self.ref_x, self.ref_y))
            self.tree = cKDTree(ref_points)
        else:
            self.s_ref = np.array([])
            self.total_length = 0.0
            self.tree = None

    def to_frenet(self, traj_x: np.ndarray, traj_y: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
        """
        Projects trajectory onto reference path to compute s and d arrays.
        Uses spatial cKDTree for O(N log M) projection.
        """
        traj_x = np.asarray(traj_x, dtype=float)
        traj_y = np.asarray(traj_y, dtype=float)
        N = len(traj_x)
        s_vals = np.zeros(N)
        d_vals = np.zeros(N)

        if N == 0 or len(self.ref_x) < 2:
            return s_vals, d_vals

        if self.tree is None:
            ref_points = np.column_stack((self.ref_x, self.ref_y))
            self.tree = cKDTree(ref_points)

        traj_points = np.column_stack((traj_x, traj_y))
        _, nearest_indices = self.tree.query(traj_points)

        for i in range(N):
            px = traj_x[i]
            py = traj_y[i]
            idx = int(nearest_indices[i])

            # Segment vector
            if idx < len(self.ref_x) - 1:
                idx_next = idx + 1
            else:
                idx_next = idx
                idx = max(0, idx - 1)

            rx1, ry1 = self.ref_x[idx], self.ref_y[idx]
            rx2, ry2 = self.ref_x[idx_next], self.ref_y[idx_next]
            seg_dx = rx2 - rx1
            seg_dy = ry2 - ry1
            seg_len_sq = seg_dx * seg_dx + seg_dy * seg_dy

            if seg_len_sq > 1e-6:
                # Projection factor t along segment
                t_proj = max(0.0, min(1.0, ((px - rx1) * seg_dx + (py - ry1) * seg_dy) / seg_len_sq))
                proj_x = rx1 + t_proj * seg_dx
                proj_y = ry1 + t_proj * seg_dy
                s_vals[i] = self.s_ref[idx] + t_proj * math.sqrt(seg_len_sq)

                # Cross product for signed lateral distance d (left positive)
                cross = (px - rx1) * seg_dy - (py - ry1) * seg_dx
                dist = math.sqrt((px - proj_x)**2 + (py - proj_y)**2)
                d_vals[i] = dist if cross > 0 else -dist
            else:
                s_vals[i] = self.s_ref[idx]
                d_vals[i] = math.sqrt((self.ref_x[idx] - px)**2 + (self.ref_y[idx] - py)**2)

        return s_vals, d_vals

    def compute_metrics(self, d_vals: np.ndarray) -> Dict:
        """Computes track width utilization and lateral deviation statistics."""
        if len(d_vals) == 0:
            return {"track_width_utilization": 0.0, "max_lateral_deviation_m": 0.0}

        d_span = float(np.max(d_vals) - np.min(d_vals))
        utilization = min(100.0, round((d_span / max(1.0, self.track_width)) * 100.0, 1))
        max_dev = round(float(np.max(np.abs(d_vals))), 2)

        return {
            "track_width_utilization": utilization,
            "max_lateral_deviation_m": max_dev
        }
