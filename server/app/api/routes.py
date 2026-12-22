import os
import json
import gzip
import zlib
import time
from typing import List, Optional
from pydantic import BaseModel, Field
from fastapi import APIRouter, UploadFile, File, HTTPException, Query
from starlette.concurrency import run_in_threadpool
from ..models.schemas import (
    TelemetryPoint, SessionSummary, LapSummary, LapDetail, LapComparison, Track, SessionBriefing, TrackReference
)
from ..core.lap_engine import LapSlicer, format_lap_time, apply_track_gnss_calibration
from ..core.spline_filter import process_lap_telemetry
from ..core.delta_t import compute_delta_t, calculate_optimal_lap
from ..core.gnss_calibration import estimate_bias, apply_bias
from ..core.segment_analysis import (enrich_session, compare_with_previous, load_reference, get_or_build_reference,
                                     define_corners, save_reference)
from ..core.track_db import (load_all_tracks, find_track_by_id, auto_detect_track, save_custom_track, get_location_name,
                             load_track_geometry, get_track_alignment_m, set_track_alignment_m, shift_geometry)

router = APIRouter(prefix="/api/v1")

@router.api_route("/health", methods=["GET", "HEAD"])
def api_health():
    return {"status": "ok", "service": "karting-telemetry-api", "timestamp": time.time()}

def get_sessions_dir() -> str:
    if os.path.exists("/app/data"):
        path = "/app/data/sessions"
    else:
        path = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../data/sessions"))
    os.makedirs(path, exist_ok=True)
    return path

def process_and_save_session(raw_points: List[TelemetryPoint], session_id: str,
                             track_id: Optional[str] = None, session_name: Optional[str] = None,
                             sensor_manifest: Optional[dict] = None,
                             force_rebuild_reference: bool = False) -> SessionSummary:
    sessions_dir = get_sessions_dir()
    session_folder = os.path.join(sessions_dir, session_id)
    os.makedirs(session_folder, exist_ok=True)

    # 1. Determine Track & Real Location
    first_gps_point = next((p for p in raw_points if p.lat is not None and p.lon is not None), None)
    has_real_gps = first_gps_point is not None

    track = None
    if track_id:
        track = find_track_by_id(track_id)
    if not track and has_real_gps:
        track = auto_detect_track(first_gps_point.lat, first_gps_point.lon, max_radius_m=1200.0)

    # Remove the slowly wandering GNSS bias against the track's surveyed centerlines
    gnss_calibration = None
    if track:
        geometry = load_track_geometry(track.id)
        if geometry:
            gnss_calibration = estimate_bias(raw_points, track, geometry)
            if gnss_calibration:
                apply_bias(raw_points, gnss_calibration)

    # Apply GNSS anchor offset directly if track defines calibration
    if track and (track.cal_dlat != 0.0 or track.cal_dlon != 0.0):
        apply_track_gnss_calibration(raw_points, track)

    # 2. Slice Laps
    slicer = LapSlicer(track)
    lap_summaries, lap_slices = slicer.slice_laps(raw_points)

    # Determine True Display Name (Eliminate all fake track assignments).
    # Session-level decision: a stationary out-lap in the pits must not mark the whole stint as indoor.
    is_stationary = getattr(slicer, "is_stationary", False) or all(l.distance_meters == 0.0 for l in lap_summaries)
    if session_id.startswith("taroko_stint_") or session_id == "taroko_benchmark":
        track_display_name = "[官方示範] 桃園大魯閣卡丁車場 (Benchmark Demo)"
    elif is_stationary:
        if has_real_gps:
            loc_str = get_location_name(first_gps_point.lat, first_gps_point.lon)
            track_display_name = f"室內靜態測試 ({loc_str})"
        else:
            track_display_name = "室內靜態測試 (無GPS)"
        track = None
    elif track:
        track_display_name = track.name
    else:
        if has_real_gps:
            loc_str = get_location_name(first_gps_point.lat, first_gps_point.lon)
            track_display_name = f"自訂路段 ({loc_str})"
        else:
            track_display_name = "自訂路段 (無GPS)"

    # 3. Find Best Lap & Optimal Lap
    valid_laps = [l for l in lap_summaries if l.is_valid]
    best_lap = min(valid_laps, key=lambda l: l.lap_time) if valid_laps else None
    optimal_time = calculate_optimal_lap(lap_summaries)

    hrs = [p.hr for p in raw_points if p.hr is not None and p.hr > 40]
    avg_hr = round(sum(hrs) / len(hrs), 1) if hrs else None
    max_hr = max(hrs) if hrs else None

    pressures = [p.pressure_hpa for p in raw_points if p.pressure_hpa is not None and p.pressure_hpa > 800]
    avg_pressure = round(sum(pressures) / len(pressures), 2) if pressures else None

    skin_temps = [p.skin_temp_c for p in raw_points if p.skin_temp_c is not None and p.skin_temp_c > 15]
    avg_skin_temp = round(sum(skin_temps) / len(skin_temps), 2) if skin_temps else None

    # Inspect which telemetry channels actually contain non-null measurements
    captured_channels = []
    if raw_points:
        all_fields = TelemetryPoint.model_fields.keys()
        for fname in all_fields:
            if fname == "ts":
                continue
            if any(getattr(p, fname, None) is not None for p in raw_points):
                captured_channels.append(fname)

    # Date string (Format in Taiwan UTC+8 timezone)
    first_ts = raw_points[0].ts / 1000.0 if raw_points[0].ts > 1e11 else raw_points[0].ts
    from datetime import datetime, timezone, timedelta
    tz_tw = timezone(timedelta(hours=8))
    date_str = datetime.fromtimestamp(first_ts, tz=tz_tw).strftime("%Y-%m-%d %H:%M:%S")

    summary = SessionSummary(
        session_id=session_id,
        name=session_name or f"Karting Stint - {date_str}",
        date=date_str,
        track_id=track.id if track else None,
        track_name=track_display_name,
        total_laps=len(lap_summaries),
        valid_laps=len(valid_laps),
        best_lap_num=best_lap.lap_num if best_lap else None,
        best_lap_time=best_lap.lap_time if best_lap else None,
        best_lap_time_str=format_lap_time(best_lap.lap_time) if best_lap else None,
        optimal_lap_time=optimal_time,
        optimal_lap_time_str=format_lap_time(optimal_time) if optimal_time else None,
        avg_hr=avg_hr,
        max_hr=max_hr,
        avg_pressure_hpa=avg_pressure,
        avg_skin_temp_c=avg_skin_temp,
        captured_channels=captured_channels,
        sensor_manifest=sensor_manifest,
        gnss_calibration=gnss_calibration,
        laps=lap_summaries
    )

    # 4. Process Lap Details (Uniform distance/time telemetry)
    lap_details: List[LapDetail] = []
    fused_slices = getattr(slicer, "fused_slices", [])
    if len(fused_slices) != len(lap_slices):
        fused_slices = [None] * len(lap_slices)
    for l_sum, l_pts, l_fused in zip(lap_summaries, lap_slices, fused_slices):
        lap_detail = process_lap_telemetry(session_id, l_sum, l_pts, step_meters=2.0, track=track,
                                           fused_states=l_fused)
        lap_details.append(lap_detail)

    # 5. Align laps to the track reference line, segment-by-segment analysis & mid-session briefing
    briefing = enrich_session(summary, lap_details, None if is_stationary else track, session_id,
                              force_rebuild_reference=force_rebuild_reference)

    # 6. Save Enriched Lap Details & Session Summary (drop lap files left over from an earlier slicing)
    for fname in os.listdir(session_folder):
        if fname.startswith("lap_") and fname.endswith(".json"):
            os.remove(os.path.join(session_folder, fname))
    for lap_detail in lap_details:
        lap_file = os.path.join(session_folder, f"lap_{lap_detail.lap_num}.json")
        with open(lap_file, "w", encoding="utf-8") as f:
            json.dump(lap_detail.model_dump(), f, ensure_ascii=False)

    with open(os.path.join(session_folder, "summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary.model_dump(), f, ensure_ascii=False, indent=2)

    briefing_path = os.path.join(session_folder, "briefing.json")
    if briefing is not None:
        with open(briefing_path, "w", encoding="utf-8") as f:
            json.dump(briefing.model_dump(), f, ensure_ascii=False)
    elif os.path.exists(briefing_path):
        os.remove(briefing_path)

    return summary

@router.post("/sessions/upload", response_model=SessionSummary)
async def upload_session(
    file: UploadFile = File(...),
    track_id: Optional[str] = Query(None),
    session_name: Optional[str] = Query(None)
):
    try:
        content = await file.read()
        # Handle gzip or raw text with resilient corrupted stream detection
        try:
            if (file.filename and file.filename.endswith(".gz")) or (len(content) >= 2 and content[:2] == b'\x1f\x8b'):
                content = gzip.decompress(content)
            data = json.loads(content.decode("utf-8"))
        except (gzip.BadGzipFile, EOFError, zlib.error, json.JSONDecodeError, UnicodeDecodeError):
            raise HTTPException(
                status_code=400,
                detail="上傳數據流不完整或壓縮格式損壞，請重新傳送 (Partial or corrupted upload stream)"
            )

        session_id = data.get("session_id", f"stint_{int(time.time())}")

        # Parse telemetry points
        raw_points_data = data.get("telemetry", [])
        if not raw_points_data and isinstance(data, list):
            raw_points_data = data

        raw_points = [TelemetryPoint(**p) for p in raw_points_data]
        if not raw_points:
            raise HTTPException(status_code=400, detail="No telemetry points found in uploaded file")

        # Save raw backup
        sessions_dir = get_sessions_dir()
        s_folder = os.path.join(sessions_dir, session_id)
        os.makedirs(s_folder, exist_ok=True)
        with gzip.open(os.path.join(s_folder, "raw.json.gz"), "wb") as gz:
            gz.write(json.dumps(data).encode("utf-8"))

        sensor_manifest = data.get("sensor_manifest") if isinstance(data, dict) else None
        summary = await run_in_threadpool(
            process_and_save_session,
            raw_points, session_id, track_id, session_name, sensor_manifest=sensor_manifest
        )
        return summary
    except HTTPException:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Failed to process session: {str(e)}")

@router.get("/sessions", response_model=List[SessionSummary])
def list_sessions():
    sessions_dir = get_sessions_dir()
    results = []
    if not os.path.exists(sessions_dir):
        return []

    for item in os.listdir(sessions_dir):
        summary_path = os.path.join(sessions_dir, item, "summary.json")
        if os.path.isfile(summary_path):
            try:
                with open(summary_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    results.append(SessionSummary(**data))
            except Exception as e:
                print(f"Error loading {summary_path}: {e}")

    # Sort newest first
    results.sort(key=lambda s: s.date, reverse=True)
    return results

@router.get("/sessions/{session_id}", response_model=SessionSummary)
def get_session(session_id: str):
    summary_path = os.path.join(get_sessions_dir(), session_id, "summary.json")
    if not os.path.isfile(summary_path):
        raise HTTPException(status_code=404, detail="Session not found")
    with open(summary_path, "r", encoding="utf-8") as f:
        return SessionSummary(**json.load(f))

@router.get("/sessions/{session_id}/laps/{lap_num}", response_model=LapDetail)
def get_lap_detail(session_id: str, lap_num: int):
    lap_path = os.path.join(get_sessions_dir(), session_id, f"lap_{lap_num}.json")
    if not os.path.isfile(lap_path):
        raise HTTPException(status_code=404, detail=f"Lap {lap_num} not found")
    with open(lap_path, "r", encoding="utf-8") as f:
        return LapDetail(**json.load(f))

@router.get("/sessions/{session_id}/compare", response_model=LapComparison)
def compare_laps(session_id: str, lap_a: int = Query(...), lap_b: int = Query(...)):
    lap_a_path = os.path.join(get_sessions_dir(), session_id, f"lap_{lap_a}.json")
    lap_b_path = os.path.join(get_sessions_dir(), session_id, f"lap_{lap_b}.json")

    if not os.path.isfile(lap_a_path) or not os.path.isfile(lap_b_path):
        raise HTTPException(status_code=404, detail="One or both laps not found")

    with open(lap_a_path, "r", encoding="utf-8") as f:
        detail_a = LapDetail(**json.load(f))
    with open(lap_b_path, "r", encoding="utf-8") as f:
        detail_b = LapDetail(**json.load(f))

    return compute_delta_t(detail_a, detail_b)

def _load_briefing(session_id: str) -> Optional[SessionBriefing]:
    path = os.path.join(get_sessions_dir(), session_id, "briefing.json")
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return SessionBriefing(**json.load(f))

@router.get("/sessions/{session_id}/briefing", response_model=SessionBriefing)
def get_session_briefing(session_id: str):
    briefing = _load_briefing(session_id)
    if briefing is None:
        raise HTTPException(status_code=404, detail="此紀錄沒有分段分析 (需要有起終點線的賽道與至少一圈有效圈)")
    current = get_session(session_id)
    # Most recent earlier session on the same track reference
    previous = None
    for s in list_sessions():
        if s.session_id == session_id or s.track_id != briefing.track_id or s.date >= current.date:
            continue
        b = _load_briefing(s.session_id)
        if b is not None and b.reference_version == briefing.reference_version:
            previous = (b, s.date)
            break
    return compare_with_previous(briefing, *previous) if previous else briefing

@router.get("/tracks/{track_id}/geometry")
def get_track_geometry(track_id: str):
    geom = load_track_geometry(track_id)
    track = find_track_by_id(track_id)
    if geom is None or track is None:
        raise HTTPException(status_code=404, detail="No surveyed geometry for this track")
    east, north = get_track_alignment_m(track)
    return dict(shift_geometry(geom, track), alignment={"east_m": east, "north_m": north})


class TrackAlignment(BaseModel):
    east_m: float = Field(..., ge=-30.0, le=30.0)
    north_m: float = Field(..., ge=-30.0, le=30.0)


@router.get("/tracks/{track_id}/alignment")
def get_track_alignment(track_id: str):
    track = find_track_by_id(track_id)
    if track is None:
        raise HTTPException(status_code=404, detail="Track not found")
    east, north = get_track_alignment_m(track)
    return {"track_id": track_id, "east_m": east, "north_m": north}


def apply_track_alignment(track_id: str, east_m: float, north_m: float) -> dict:
    """Saves the imagery alignment and re-runs every session recorded on this track."""
    track = find_track_by_id(track_id)
    if track is None:
        raise HTTPException(status_code=404, detail="Track not found")
    set_track_alignment_m(track, east_m, north_m)
    reprocessed = _reprocess_track_sessions(track_id)
    east, north = get_track_alignment_m(find_track_by_id(track_id))
    return {"track_id": track_id, "east_m": east, "north_m": north, "reprocessed": reprocessed}


def _reprocess_track_sessions(track_id: str) -> List[str]:
    """Re-runs every session on a track, oldest first; the first run rebuilds the reference line
    (a locked corner map is carried over by position, segment cuts are recomputed)."""
    reprocessed = []
    targets = sorted((s for s in list_sessions() if s.track_id == track_id), key=lambda x: x.date)
    for i, s in enumerate(targets):
        try:
            _reprocess_from_backup(s.session_id, track_id, force_rebuild_reference=(i == 0))
            reprocessed.append(s.session_id)
        except HTTPException:
            continue
    return reprocessed


class CornerSpec(BaseModel):
    direction: str
    s_start_m: float
    s_end_m: float
    s_apex_m: Optional[float] = None


class CornerMapUpdate(BaseModel):
    corners: List[CornerSpec]


def apply_corner_map(track_id: str, corners: List[CornerSpec]) -> dict:
    ref = load_reference(track_id)
    if ref is None:
        raise HTTPException(status_code=404, detail="Track reference not built yet")
    try:
        updated = define_corners(ref, [c.model_dump() for c in corners])
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    save_reference(updated)
    reprocessed = _reprocess_track_sessions(track_id)
    final = load_reference(track_id)
    return {"track_id": track_id, "corners": [c.model_dump() for c in final.corners], "reprocessed": reprocessed}


@router.put("/tracks/{track_id}/corners")
async def put_track_corners(track_id: str, body: CornerMapUpdate):
    """Explicit corner map (reference-station ranges, driving order); locked and applied to all sessions."""
    return await run_in_threadpool(apply_corner_map, track_id, body.corners)


@router.put("/tracks/{track_id}/alignment")
async def put_track_alignment(track_id: str, body: TrackAlignment):
    return await run_in_threadpool(apply_track_alignment, track_id, body.east_m, body.north_m)

@router.get("/tracks/{track_id}/reference", response_model=TrackReference)
def get_track_reference(track_id: str):
    ref = load_reference(track_id)
    if ref is None:
        raise HTTPException(status_code=404, detail="Track reference not built yet")
    return ref

@router.post("/sessions/{session_id}/reprocess", response_model=SessionSummary)
async def reprocess_session(session_id: str, track_id: Optional[str] = Query(None),
                            rebuild_reference: bool = Query(False)):
    return await run_in_threadpool(_reprocess_from_backup, session_id, track_id, rebuild_reference)


def _reprocess_from_backup(session_id: str, track_id: Optional[str] = None,
                           force_rebuild_reference: bool = False) -> SessionSummary:
    raw_path = os.path.join(get_sessions_dir(), session_id, "raw.json.gz")
    if not os.path.isfile(raw_path):
        raise HTTPException(status_code=404, detail="Raw session backup not found")

    try:
        with gzip.open(raw_path, "rb") as gz:
            data = json.loads(gz.read().decode("utf-8"))
    except (gzip.BadGzipFile, EOFError, zlib.error, json.JSONDecodeError, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="備份數據損壞無法重新處理 (Corrupted backup stream)")

    raw_points = [TelemetryPoint(**p) for p in data.get("telemetry", [])]
    if not raw_points:
        raise HTTPException(status_code=400, detail="No telemetry points found in raw backup")
    sensor_manifest = data.get("sensor_manifest") if isinstance(data, dict) else None
    previous_name = None
    summary_path = os.path.join(get_sessions_dir(), session_id, "summary.json")
    if os.path.isfile(summary_path):
        with open(summary_path, "r", encoding="utf-8") as f:
            previous_name = json.load(f).get("name")
    return process_and_save_session(raw_points, session_id, track_id=track_id, session_name=previous_name,
                                    sensor_manifest=sensor_manifest,
                                    force_rebuild_reference=force_rebuild_reference)

@router.delete("/sessions/{session_id}")
def delete_session(session_id: str):
    import shutil
    session_folder = os.path.join(get_sessions_dir(), session_id)
    if os.path.isdir(session_folder):
        shutil.rmtree(session_folder)
        return {"status": "deleted", "session_id": session_id}
    raise HTTPException(status_code=404, detail="Session not found")

@router.get("/sessions/{session_id}/export")
def export_session(session_id: str):
    raw_path = os.path.join(get_sessions_dir(), session_id, "raw.json.gz")
    if not os.path.isfile(raw_path):
        raise HTTPException(status_code=404, detail="Raw session backup not found")
    from fastapi.responses import FileResponse
    return FileResponse(raw_path, media_type="application/gzip", filename=f"{session_id}.kart")

@router.get("/tracks", response_model=List[Track])
def get_tracks():
    return load_all_tracks()

@router.post("/tracks", response_model=Track)
def create_track(track: Track):
    save_custom_track(track)
    return track
