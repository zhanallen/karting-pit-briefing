import math
from typing import List, Tuple, Optional, Dict
from ..models.schemas import Gate
from .kalman_fusion import FusedState, latlon_to_enu

def cross_2d(v1: Tuple[float, float], v2: Tuple[float, float]) -> float:
    return v1[0] * v2[1] - v1[1] * v2[0]

class KinematicGateCrossing:
    """
    Sub-Sample Kinematic Gate Crossing Solver.
    Uses 2nd-order Taylor series kinematic trajectory [p(t), v(t), a(t)] to solve
    the exact gate crossing timestamp analytically, achieving sub-millisecond (< 1ms) precision.
    """
    def __init__(self, gate: Gate, lat0: float, lon0: float):
        self.gate = gate
        self.lat0 = lat0
        self.lon0 = lon0
        
        # Convert gate endpoints to ENU coordinates
        self.g1_x, self.g1_y = latlon_to_enu(gate.lat1, gate.lon1, lat0, lon0)
        self.g2_x, self.g2_y = latlon_to_enu(gate.lat2, gate.lon2, lat0, lon0)
        
        # Gate line vector and normal vector
        self.dx = self.g2_x - self.g1_x
        self.dy = self.g2_y - self.g1_y
        self.gate_length = math.sqrt(self.dx * self.dx + self.dy * self.dy)
        
        # Normal vector pointing across the gate: (-dy, dx)
        if self.gate_length > 1e-6:
            self.nx = -self.dy / self.gate_length
            self.ny = self.dx / self.gate_length
        else:
            self.nx = 0.0
            self.ny = 1.0

    def signed_distance_to_gate(self, x: float, y: float) -> float:
        """Returns signed perpendicular distance from point (x, y) to gate line."""
        return (x - self.g1_x) * self.nx + (y - self.g1_y) * self.ny

    def solve_crossing_time(self, state_a: FusedState, state_b: FusedState) -> Optional[float]:
        """
        Determines if state_a -> state_b crossed the gate in the forward direction,
        and solves exact timestamp tau in [0, dt].
        Returns exact timestamp in seconds, or None if no crossing.
        """
        # Safeguard against zero division / invalid geometry
        if self.gate_length < 1e-6:
            return None

        dt = state_b.ts - state_a.ts
        if dt < 1e-6:
            return None

        # Compute displacement velocity vector across interval
        v_disp_x = (state_b.x - state_a.x) / dt
        v_disp_y = (state_b.y - state_a.y) / dt

        # Directional check: require displacement velocity across gate normal > 0.5 m/s
        v_dot_n = v_disp_x * self.nx + v_disp_y * self.ny
        if v_dot_n <= 0.5:
            return None

        # Signed distance crossing check: must cross from before gate (<= 0) to after gate (> 0)
        d_a = self.signed_distance_to_gate(state_a.x, state_a.y)
        d_b = self.signed_distance_to_gate(state_b.x, state_b.y)

        if not (d_a <= 0.0 and d_b > 0.0):
            return None

        # Linear fraction along segment
        denom = abs(d_a) + abs(d_b)
        if denom < 1e-9:
            return None
        alpha_linear = abs(d_a) / denom
        alpha_linear = max(0.0, min(1.0, alpha_linear))

        # Check lateral position along gate line
        cross_x = state_a.x + alpha_linear * (state_b.x - state_a.x)
        cross_y = state_a.y + alpha_linear * (state_b.y - state_a.y)

        # Projection along gate segment
        gate_proj = ((cross_x - self.g1_x) * self.dx + (cross_y - self.g1_y) * self.dy) / (self.gate_length * self.gate_length)
        # Lateral projection tolerance [-0.20, 1.20] (covers full racing line width)
        if gate_proj < -0.20 or gate_proj > 1.20:
            return None

        # --- 2nd-Order Kinematic Quadratic Equation ---
        # p(tau) = p_a + v_a * tau + 0.5 * a * tau^2
        # where a = (v_b - v_a) / dt
        v_a_x = state_a.vx if (hasattr(state_a, "vx") and state_a.vx is not None) else v_disp_x
        v_a_y = state_a.vy if (hasattr(state_a, "vy") and state_a.vy is not None) else v_disp_y
        v_b_x = state_b.vx if (hasattr(state_b, "vx") and state_b.vx is not None) else v_disp_x
        v_b_y = state_b.vy if (hasattr(state_b, "vy") and state_b.vy is not None) else v_disp_y

        # If internal state velocity is opposite or stationary along normal, fallback to displacement velocity
        if (v_a_x * self.nx + v_a_y * self.ny) <= 0.1:
            v_a_x, v_a_y = v_disp_x, v_disp_y
        if (v_b_x * self.nx + v_b_y * self.ny) <= 0.1:
            v_b_x, v_b_y = v_disp_x, v_disp_y

        ax = (v_b_x - v_a_x) / dt
        ay = (v_b_y - v_a_y) / dt

        A = 0.5 * (self.nx * ax + self.ny * ay)
        B = self.nx * v_a_x + self.ny * v_a_y
        C = d_a  # Distance at tau = 0

        best_tau = alpha_linear * dt

        if abs(A) < 1e-7:
            # Linear case
            if abs(B) > 1e-6:
                tau_lin = -C / B
                if 0.0 <= tau_lin <= dt:
                    best_tau = tau_lin
        else:
            # Quadratic: A * tau^2 + B * tau + C = 0
            discriminant = B * B - 4.0 * A * C
            if discriminant >= 0.0:
                sqrt_d = math.sqrt(discriminant)
                tau_1 = (-B + sqrt_d) / (2.0 * A)
                tau_2 = (-B - sqrt_d) / (2.0 * A)

                valid_roots = [r for r in [tau_1, tau_2] if 0.0 <= r <= dt]
                if valid_roots:
                    # Choose root closest to linear approximation
                    best_tau = min(valid_roots, key=lambda r: abs(r - alpha_linear * dt))

        return state_a.ts + best_tau
