import math
import time
import json
import gzip
import random
import argparse
import urllib.request

# Taroko Taoyuan Karting track reference centerline (lat, lon)
TAROKO_CENTERLINE = [
    # Start / Finish Straight
    (25.021545, 121.189450, 75.0), # S/F line, ~75 km/h
    (25.021850, 121.189580, 82.0), # Main straight max speed ~82 km/h
    # Turn 1 (Heavy braking right hander)
    (25.022180, 121.189720, 52.0), # Braking zone
    (25.022380, 121.189900, 42.0), # Apex T1 (Sector 1 Gate)
    # Turn 2 - 3 (S-curve)
    (25.022250, 121.190150, 56.0),
    (25.022050, 121.190320, 62.0),
    # Hairpin Turn 4
    (25.021850, 121.190480, 36.0), # Heavy braking hairpin (Sector 2 Gate)
    (25.021650, 121.190390, 48.0), # Acceleration out of hairpin
    # Technical infield
    (25.021500, 121.190150, 60.0),
    (25.021380, 121.189850, 64.0),
    # Final corner onto main straight
    (25.021350, 121.189550, 55.0),
    (25.021420, 121.189400, 68.0),
    (25.021545, 121.189450, 75.0)  # Back to S/F line
]

def generate_mock_stint(num_hot_laps: int = 8, sample_rate_hz: int = 25):
    """
    Generates a realistic 10-lap stint (1 out-lap + num_hot_laps + 1 in-lap).
    Simulates high-speed kart dynamics, GPS (1Hz update), IMU (25Hz update), and Heart Rate.
    """
    start_time = time.time() - (num_hot_laps + 2) * 45.0
    current_time = start_time

    telemetry = []
    base_hr = 125.0

    total_laps = num_hot_laps + 2
    dt = 1.0 / sample_rate_hz

    # Track length approx 700m
    num_wp = len(TAROKO_CENTERLINE)

    for lap_idx in range(total_laps):
        is_out = (lap_idx == 0)
        is_in = (lap_idx == total_laps - 1)

        # Lap characteristic variations
        if is_out:
            lap_pace_factor = 0.75  # Warmup
            target_lap_time = 54.0
        elif is_in:
            lap_pace_factor = 0.70  # Cooldown
            target_lap_time = 58.0
        elif lap_idx == 4:
            lap_pace_factor = 1.03  # Best Lap!
            target_lap_time = 41.2
        elif lap_idx >= 6:
            lap_pace_factor = 0.98 - (lap_idx - 6) * 0.015 # Driver fatigue!
            target_lap_time = 42.8 + (lap_idx - 6) * 0.4
        else:
            lap_pace_factor = 0.99 + random.uniform(-0.01, 0.02)
            target_lap_time = 42.1 + random.uniform(-0.3, 0.4)

        # Heart rate rises progressively through stint
        if is_out:
            base_hr = 128.0
        else:
            base_hr = min(178.0, 138.0 + lap_idx * 4.2 + random.uniform(-2, 2))

        # Discretize lap time into dt steps
        total_steps = int(target_lap_time / dt)

        for step in range(total_steps):
            fraction = step / total_steps
            # Determine segment in waypoint list
            seg_float = fraction * (num_wp - 1)
            seg_idx = int(seg_float)
            seg_alpha = seg_float - seg_idx

            wp1 = TAROKO_CENTERLINE[seg_idx]
            wp2 = TAROKO_CENTERLINE[min(num_wp - 1, seg_idx + 1)]

            # Interpolate position
            lat = wp1[0] + seg_alpha * (wp2[0] - wp1[0]) + random.gauss(0, 0.000008)
            lon = wp1[1] + seg_alpha * (wp2[1] - wp1[1]) + random.gauss(0, 0.000008)

            # Speed with engine brake / throttle response
            speed_target = (wp1[2] + seg_alpha * (wp2[2] - wp1[2])) * lap_pace_factor
            speed_kmh = max(20.0, speed_target + random.gauss(0, 0.5))
            speed_mps = speed_kmh / 3.6

            # Compute lateral G & steering rate
            # In corners (lower speed), lateral G is higher
            is_corner = (speed_kmh < 60.0)
            if is_corner:
                lat_g = random.uniform(1.1, 1.55) * (1.0 if (seg_idx % 2 == 0) else -1.0)
                gyro_z = (lat_g * 40.0) + random.gauss(0, 5.0)
            else:
                lat_g = random.gauss(0, 0.15)
                gyro_z = random.gauss(0, 2.0)

            # Add kart high-frequency engine vibration (15-40Hz harmonics)
            engine_noise_lat = math.sin(current_time * 80.0) * 0.35 + random.gauss(0, 0.1)
            engine_noise_long = math.cos(current_time * 80.0) * 0.25 + random.gauss(0, 0.1)

            final_lat_g = lat_g + engine_noise_lat
            long_g = (0.3 if speed_kmh > 70 else -0.8 if is_corner else 0.1) + engine_noise_long

            # Heart rate (with small natural flutter)
            hr_val = int(round(base_hr + math.sin(current_time * 0.5) * 2.5 + random.uniform(-1, 1)))

            # Simulate GPS update: true GPS only updates at 1Hz, but IMU at 25Hz
            # If step % 25 != 0, lat/lon stays at last 1Hz fix with minor dead-reckoning drift
            telemetry.append({
                "ts": int(current_time * 1000),
                "lat": round(lat, 7),
                "lon": round(lon, 7),
                "speed_mps": round(speed_mps, 2),
                "speed_kmh": round(speed_kmh, 1),
                "hr": hr_val,
                "accel_x": round(final_lat_g, 3), # Lateral G
                "accel_y": round(long_g, 3),     # Longitudinal G
                "accel_z": round(1.0 + random.gauss(0, 0.2), 3),
                "gyro_x": round(random.gauss(0, 0.1), 3),
                "gyro_y": round(random.gauss(0, 0.1), 3),
                "gyro_z": round(gyro_z, 2)       # Steering yaw rate
            })

            current_time += dt

    return {
        "session_id": f"taroko_stint_{int(start_time)}",
        "device": "Pixel Watch 4",
        "track_id": "taroko_taoyuan",
        "track_name": "桃園大魯閣卡丁車場 (Taroko Karting)",
        "start_time": int(start_time * 1000),
        "telemetry": telemetry
    }

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=str, default="data/sample_stint.json.gz", help="Output file path")
    parser.add_argument("--laps", type=int, default=8, help="Number of hot laps")
    parser.add_argument("--upload", type=str, default=None, help="Upload URL e.g. http://localhost:8090/api/v1/sessions/upload")
    args = parser.parse_args()

    print(f"Generating realistic karting stint with {args.laps} hot laps at Taroko Track...")
    data = generate_mock_stint(num_hot_laps=args.laps, sample_rate_hz=25)
    print(f"Generated {len(data['telemetry'])} telemetry points.")

    raw_json = json.dumps(data).encode("utf-8")
    with gzip.open(args.out, "wb") as f:
        f.write(raw_json)
    print(f"Saved compressed stint to {args.out} ({len(raw_json) / 1024:.1f} KB uncompressed)")

    if args.upload:
        print(f"Uploading to {args.upload}...")
        # Upload via multipart
        boundary = "----WebKitFormBoundary7MA4YWxkTrZu0gW"
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{args.out}"\r\n'
            f"Content-Type: application/gzip\r\n\r\n"
        ).encode("utf-8") + gzip.compress(raw_json) + f"\r\n--{boundary}--\r\n".encode("utf-8")

        req = urllib.request.Request(
            f"{args.upload}?track_id=taroko_taoyuan",
            data=body,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"}
        )
        try:
            with urllib.request.urlopen(req) as resp:
                result = json.loads(resp.read().decode("utf-8"))
                print(f"Upload Success! Best Lap: {result.get('best_lap_time_str')} (Lap {result.get('best_lap_num')})")
        except Exception as e:
            print(f"Upload failed: {e}")
