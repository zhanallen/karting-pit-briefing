import os
import sys
import gzip
import json
import time
import math
import pytest
import numpy as np
from fastapi.testclient import TestClient

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SERVER_DIR = os.path.join(BASE_DIR, "server")
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

from app.core.frenet_frame import FrenetFrameConverter
from app.main import app


def test_frenet_spatial_tree_accuracy():
    """Verify cKDTree spatial search produces accurate Frenet coordinates."""
    # S-curve reference trajectory
    t = np.linspace(0, 2 * np.pi, 200)
    ref_x = 100.0 * np.cos(t)
    ref_y = 50.0 * np.sin(2 * t)

    converter = FrenetFrameConverter(ref_x, ref_y, track_width_m=10.0)

    # Offset trajectory by 1.5m outward/inward
    traj_x = ref_x + 1.5
    traj_y = ref_y

    s_vals, d_vals = converter.to_frenet(traj_x, traj_y)

    assert len(s_vals) == len(traj_x)
    assert len(d_vals) == len(traj_y)
    assert np.all(np.isfinite(s_vals))
    assert np.all(np.isfinite(d_vals))

    # Metrics
    metrics = converter.compute_metrics(d_vals)
    assert "track_width_utilization" in metrics
    assert "max_lateral_deviation_m" in metrics
    assert metrics["track_width_utilization"] >= 0.0
    assert metrics["max_lateral_deviation_m"] >= 0.0


def test_frenet_edge_cases():
    """Verify FrenetFrameConverter handles edge cases cleanly without exceptions."""
    # 1. len(ref_x) < 2
    conv_empty = FrenetFrameConverter(np.array([]), np.array([]))
    s, d = conv_empty.to_frenet(np.array([1.0, 2.0]), np.array([1.0, 2.0]))
    assert len(s) == 2 and np.all(s == 0.0)
    assert len(d) == 2 and np.all(d == 0.0)

    conv_single = FrenetFrameConverter(np.array([10.0]), np.array([20.0]))
    s, d = conv_single.to_frenet(np.array([1.0, 2.0]), np.array([1.0, 2.0]))
    assert len(s) == 2 and np.all(s == 0.0)
    assert len(d) == 2 and np.all(d == 0.0)

    # 2. Empty trajectory
    conv_valid = FrenetFrameConverter(np.array([0.0, 10.0]), np.array([0.0, 0.0]))
    s, d = conv_valid.to_frenet(np.array([]), np.array([]))
    assert len(s) == 0 and len(d) == 0

    # 3. Identical reference points (zero segment length)
    conv_identical = FrenetFrameConverter(np.array([5.0, 5.0, 5.0]), np.array([5.0, 5.0, 5.0]))
    s, d = conv_identical.to_frenet(np.array([6.0, 5.0]), np.array([5.0, 7.0]))
    assert len(s) == 2
    assert abs(d[0] - 1.0) < 1e-6
    assert abs(d[1] - 2.0) < 1e-6

    # 4. Metrics with empty d_vals
    empty_metrics = conv_valid.compute_metrics(np.array([]))
    assert empty_metrics["track_width_utilization"] == 0.0
    assert empty_metrics["max_lateral_deviation_m"] == 0.0


def test_frenet_performance_large_dataset():
    """Verify O(N log M) spatial search efficiency for large trajectories."""
    M = 1000
    N = 5000
    t_ref = np.linspace(0, 100, M)
    ref_x = t_ref
    ref_y = np.sin(t_ref)

    converter = FrenetFrameConverter(ref_x, ref_y)

    traj_x = np.linspace(0, 100, N)
    traj_y = np.sin(traj_x) + 0.5

    t0 = time.perf_counter()
    s_vals, d_vals = converter.to_frenet(traj_x, traj_y)
    t1 = time.perf_counter()

    elapsed_ms = (t1 - t0) * 1000.0
    # Must complete well under 200ms
    assert elapsed_ms < 200.0, f"Spatial query took {elapsed_ms:.2f}ms, expected < 200ms"
    assert len(s_vals) == N
    assert np.allclose(np.abs(d_vals), 0.5, atol=0.15)


def test_health_endpoint_get_and_head():
    """Verify /health endpoint supports both GET and HEAD methods."""
    client = TestClient(app)

    # GET
    res_get = client.get("/api/v1/health")
    assert res_get.status_code == 200
    body = res_get.json()
    assert body["status"] == "ok"
    assert body["service"] == "karting-telemetry-api"
    assert "timestamp" in body

    # HEAD
    res_head = client.head("/api/v1/health")
    assert res_head.status_code == 200
    assert res_head.text == ""


def test_upload_corrupted_gzip(tmp_path, monkeypatch):
    """Verify corrupted gzip stream returns HTTP 400 with descriptive error."""
    monkeypatch.setattr("app.api.routes.get_sessions_dir", lambda: str(tmp_path))
    client = TestClient(app)

    # Corrupted gzip header and payload
    corrupt_bytes = b"\x1f\x8b\x08corrupted_stream_data_here"
    res = client.post(
        "/api/v1/sessions/upload",
        files={"file": ("session.json.gz", corrupt_bytes, "application/gzip")}
    )
    assert res.status_code == 400
    assert "上傳數據流不完整或壓縮格式損壞" in res.json()["detail"]


def test_upload_corrupted_json(tmp_path, monkeypatch):
    """Verify corrupted or partial JSON payload returns HTTP 400."""
    monkeypatch.setattr("app.api.routes.get_sessions_dir", lambda: str(tmp_path))
    client = TestClient(app)

    corrupt_json = b'{"session_id": "bad", "telemetry": ['
    res = client.post(
        "/api/v1/sessions/upload",
        files={"file": ("session.json", corrupt_json, "application/json")}
    )
    assert res.status_code == 400
    assert "上傳數據流不完整或壓縮格式損壞" in res.json()["detail"]


def test_upload_and_reprocess_threadpool(tmp_path, monkeypatch):
    """Verify async upload and reprocess session offload to threadpool successfully."""
    monkeypatch.setattr("app.api.routes.get_sessions_dir", lambda: str(tmp_path))
    client = TestClient(app)

    session_id = "test_threadpool_session_42"
    payload = {
        "session_id": session_id,
        "telemetry": [
            {
                "ts": 1700000000000.0 + i * 40.0,
                "lat": 25.0215 + i * 0.00005,
                "lon": 121.1895 + i * 0.00005,
                "speed_mps": 12.0
            }
            for i in range(20)
        ]
    }
    raw_gz = gzip.compress(json.dumps(payload).encode("utf-8"))

    # Upload
    res_upload = client.post(
        "/api/v1/sessions/upload",
        files={"file": ("session.json.gz", raw_gz, "application/gzip")}
    )
    assert res_upload.status_code == 200
    summary = res_upload.json()
    assert summary["session_id"] == session_id

    # Reprocess
    res_re = client.post(f"/api/v1/sessions/{session_id}/reprocess")
    assert res_re.status_code == 200
    re_summary = res_re.json()
    assert re_summary["session_id"] == session_id
