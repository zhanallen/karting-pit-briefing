import math
import os
import json
from typing import List, Optional, Tuple
from ..models.schemas import Track, Gate

DEFAULT_TRACKS: List[Track] = [
    Track(
        id="taroko_taoyuan",
        name="桃園大魯閣卡丁車場 (Taroko Karting)",
        location="桃園市中壢區中正路四段216號",
        length_meters=700.0,
        start_finish_gate=Gate(
            name="Start/Finish",
            lat1=25.021510,
            lon1=121.189380,
            lat2=25.021590,
            lon2=121.189520
        ),
        sector_gates=[
            Gate(name="Sector 1", lat1=25.022350, lon1=121.189850, lat2=25.022420, lon2=121.189950),
            Gate(name="Sector 2", lat1=25.021820, lon1=121.190450, lat2=25.021910, lon2=121.190520)
        ]
    ),
    Track(
        id="lihpao_taichung",
        name="台中麗寶國際卡丁車場 (Lihpao Circuit)",
        location="台中市后里區月眉東路一段185號",
        length_meters=1450.0,
        start_finish_gate=Gate(
            name="Start/Finish",
            lat1=24.324850,
            lon1=120.706120,
            lat2=24.324920,
            lon2=120.706250
        ),
        sector_gates=[
            Gate(name="Sector 1", lat1=24.326200, lon1=120.707800, lat2=24.326280, lon2=120.707920),
            Gate(name="Sector 2", lat1=24.327500, lon1=120.705100, lat2=24.327590, lon2=120.705250)
        ]
    ),
    Track(
        id="k1_changhua",
        name="彰化溪湖 K1 賽車場",
        location="彰化縣溪湖鎮大溪路一段815巷115號",
        length_meters=1000.0,
        start_finish_gate=Gate(
            name="Start/Finish",
            lat1=23.957120,
            lon1=120.485210,
            lat2=23.957200,
            lon2=120.485340
        ),
        sector_gates=[
            Gate(name="Sector 1", lat1=23.958050, lon1=120.486100, lat2=23.958150, lon2=120.486220),
            Gate(name="Sector 2", lat1=23.956800, lon1=120.486900, lat2=23.956900, lon2=120.487050)
        ]
    ),
    Track(
        id="suzuka_kaohsiung",
        name="高雄鈴鹿賽道樂園 (Suzuka Circuit Park)",
        location="高雄市前鎮區中安路1-1號",
        length_meters=580.0,
        start_finish_gate=Gate(
            name="Start/Finish",
            lat1=22.580100,
            lon1=120.329400,
            lat2=22.580180,
            lon2=120.329550
        ),
        sector_gates=[
            Gate(name="Sector 1", lat1=22.580800, lon1=120.330100, lat2=22.580880, lon2=120.330220),
            Gate(name="Sector 2", lat1=22.579500, lon1=120.330800, lat2=22.579580, lon2=120.330920)
        ]
    ),
    Track(
        id="tks_kaohsiung",
        name="高雄台糖 TKS 小型賽車場 (TKS Karting Circuit)",
        location="高雄市橋頭區橋南路688-3號 (台糖高雄花卉農園中心)",
        length_meters=550.0,
        track_width_m=8.0,
        layout="E",
        expected_corners=10,
        cal_dlat=0.0,
        cal_dlon=0.0,
        start_finish_gate=Gate(
            name="Start/Finish",
            lat1=22.742180,
            lon1=120.322000,
            lat2=22.742180,
            lon2=120.322350
        ),
        sector_gates=[
            Gate(name="Sector 1", lat1=22.742800, lon1=120.321850, lat2=22.742800, lon2=120.322200),
            Gate(name="Sector 2", lat1=22.742400, lon1=120.321100, lat2=22.742400, lon2=120.321350)
        ],
        driveable_polygon=[
            (22.741600, 120.322180),  # Pit / Main straight SE entry
            (22.742180, 120.322220),  # Start/Finish eastern edge
            (22.742700, 120.322200),  # Main straight NE approach
            (22.742920, 120.322100),  # T1 outer kerb (North boundary)
            (22.742940, 120.321800),  # T1/T2 top northern curve outer kerb
            (22.742920, 120.321500),  # T2 top northern curve outer kerb
            (22.742800, 120.321350),  # T3 approach
            (22.742580, 120.321180),  # T4 outer kerb (West boundary strictly inside kerbs)
            (22.742350, 120.321180),  # T5/T6 outer kerb
            (22.742100, 120.321280),  # T6 exit outer kerb
            (22.741850, 120.321500),  # T7 transition
            (22.741680, 120.321650),  # T8/T9 approach
            (22.741580, 120.321750),  # T9/T10 southern hairpin outer kerb (North of pit building)
            (22.741580, 120.321950),  # T10 exit outer kerb (North of pit building)
            (22.741600, 120.322100),  # T10 exit onto pit straight
        ]
    ),
    Track(
        id="dapengbay_pingtung",
        name="屏東大鵬灣國際賽車場",
        location="屏東縣東港鎮大鵬灣環灣道路",
        length_meters=3527.0,
        start_finish_gate=Gate(
            name="Start/Finish",
            lat1=22.460700,
            lon1=120.488200,
            lat2=22.460800,
            lon2=120.488350
        ),
        sector_gates=[
            Gate(name="Sector 1", lat1=22.463000, lon1=120.490000, lat2=22.463100, lon2=120.490150),
            Gate(name="Sector 2", lat1=22.461500, lon1=120.493000, lat2=22.461600, lon2=120.493150)
        ]
    ),
    Track(
        id="anding_tainan",
        name="台南安定賽車場",
        location="台南市安定區",
        length_meters=950.0,
        start_finish_gate=Gate(
            name="Start/Finish",
            lat1=23.116400,
            lon1=120.244900,
            lat2=23.116500,
            lon2=120.245050
        ),
        sector_gates=[]
    )
]

def haversine_distance_meters(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    import math
    R = 6371000.0
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    delta_phi = math.radians(lat2 - lat1)
    delta_lambda = math.radians(lon2 - lon1)
    a = math.sin(delta_phi / 2.0)**2 + math.cos(phi1) * math.cos(phi2) * math.sin(delta_lambda / 2.0)**2
    c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))
    return R * c

def get_location_name(lat: Optional[float], lon: Optional[float]) -> str:
    """Accurately identifies Taiwan administrative region or coordinates."""
    if lat is None or lon is None:
        return "未定位 (無GPS)"
    # Taiwan bounds: 21.8 ~ 25.4 N, 119.8 ~ 122.2 E
    if 21.8 <= lat <= 25.4 and 119.8 <= lon <= 122.2:
        if 22.70 <= lat <= 22.78 and 120.28 <= lon <= 120.36:
            return "高雄市橋頭區"
        elif 22.45 <= lat <= 22.95 and 120.15 <= lon <= 120.75:
            return "高雄市"
        elif 21.85 <= lat <= 22.45 and 120.40 <= lon <= 120.90:
            return "屏東縣"
        elif 22.85 <= lat <= 23.40 and 120.00 <= lon <= 120.60:
            return "台南市"
        elif 23.35 <= lat <= 23.60 and 120.10 <= lon <= 120.70:
            return "嘉義縣市"
        elif 23.60 <= lat <= 23.90 and 120.10 <= lon <= 120.75:
            return "雲林縣"
        elif 23.85 <= lat <= 24.20 and 120.30 <= lon <= 120.70:
            return "彰化縣"
        elif 23.60 <= lat <= 24.25 and 120.70 <= lon <= 121.35:
            return "南投縣"
        elif 24.10 <= lat <= 24.45 and 120.45 <= lon <= 121.00:
            return "台中市"
        elif 24.35 <= lat <= 24.70 and 120.60 <= lon <= 121.25:
            return "苗栗縣"
        elif 24.65 <= lat <= 25.00 and 120.85 <= lon <= 121.30:
            return "新竹縣市"
        elif 24.80 <= lat <= 25.10 and 121.10 <= lon <= 121.50:
            return "桃園市"
        elif 24.95 <= lat <= 25.20 and 121.40 <= lon <= 121.70:
            return "台北/新北市"
        elif 25.05 <= lat <= 25.20 and 121.65 <= lon <= 121.80:
            return "基隆市"
        elif 24.40 <= lat <= 24.95 and 121.50 <= lon <= 121.95:
            return "宜蘭縣"
        elif 23.30 <= lat <= 24.45 and 121.25 <= lon <= 121.75:
            return "花蓮縣"
        elif 22.20 <= lat <= 23.30 and 120.85 <= lon <= 121.55:
            return "台東縣"
        return "台灣地區"
    return f"GPS ({lat:.3f}, {lon:.3f})"

def get_track_storage_dir() -> str:
    # Storage relative to data/tracks
    if os.path.exists("/app/data"):
        base = "/app/data/tracks"
    else:
        base = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../../data/tracks"))
    os.makedirs(base, exist_ok=True)
    return base

def load_all_tracks() -> List[Track]:
    tracks = {t.id: t for t in DEFAULT_TRACKS}
    storage_dir = get_track_storage_dir()
    for filename in os.listdir(storage_dir):
        if filename.endswith(".json"):
            filepath = os.path.join(storage_dir, filename)
            try:
                with open(filepath, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    track = Track(**data)
                    tracks[track.id] = track
            except Exception as e:
                print(f"Error loading custom track {filename}: {e}")
    return list(tracks.values())

def find_track_by_id(track_id: str) -> Optional[Track]:
    for t in load_all_tracks():
        if t.id == track_id:
            return t
    return None

def save_custom_track(track: Track) -> None:
    storage_dir = get_track_storage_dir()
    filepath = os.path.join(storage_dir, f"{track.id}.json")
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(track.model_dump(), f, ensure_ascii=False, indent=2)

def auto_detect_track(first_lat: Optional[float], first_lon: Optional[float], max_radius_m: float = 1200.0) -> Optional[Track]:
    """Find the closest track within realistic max_radius_m (default 1.2km) of initial GPS coordinates."""
    if first_lat is None or first_lon is None:
        return None
    tracks = load_all_tracks()
    closest_track = None
    min_dist_m = max_radius_m
    for t in tracks:
        d = haversine_distance_meters(first_lat, first_lon, t.start_finish_gate.lat1, t.start_finish_gate.lon1)
        if d < min_dist_m:
            min_dist_m = d
            closest_track = t
    return closest_track


def load_track_geometry(track_id: str) -> Optional[dict]:
    """Surveyed track centerlines (e.g. OpenStreetMap highway=raceway) stored in data/tracks/geometry."""
    path = os.path.join(get_track_storage_dir(), "geometry", f"{track_id}.json")
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


EARTH_R_M = 6378137.0


def _gate_lat(track: Track) -> float:
    return 0.5 * (track.start_finish_gate.lat1 + track.start_finish_gate.lat2)


def get_track_alignment_m(track: Track) -> Tuple[float, float]:
    """Static imagery alignment of a track as (east_m, north_m)."""
    north = math.radians(track.cal_dlat) * EARTH_R_M
    east = math.radians(track.cal_dlon) * EARTH_R_M * math.cos(math.radians(_gate_lat(track)))
    return round(east, 3), round(north, 3)


def set_track_alignment_m(track: Track, east_m: float, north_m: float) -> Track:
    """Stores a static (east, north) metre shift applied after GNSS bias calibration."""
    updated = track.model_copy(update=dict(
        cal_dlat=round(math.degrees(north_m / EARTH_R_M), 10),
        cal_dlon=round(math.degrees(east_m / (EARTH_R_M * math.cos(math.radians(_gate_lat(track))))), 10)))
    save_custom_track(updated)
    return updated


def shift_geometry(geometry: dict, track: Track) -> dict:
    """Centerlines expressed in the aligned (imagery) frame, for display."""
    if track.cal_dlat == 0.0 and track.cal_dlon == 0.0:
        return geometry
    out = dict(geometry)
    out["ways"] = [dict(w, coords=[[lat + track.cal_dlat, lon + track.cal_dlon] for lat, lon in w["coords"]])
                   for w in geometry.get("ways", [])]
    return out
