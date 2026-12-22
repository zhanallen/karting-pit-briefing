import React, { useRef, useEffect, useState, useCallback, useMemo } from 'react';
import type { LapDetail } from '../types/telemetry';
import { ZoomIn, ZoomOut, RotateCcw, Satellite, Map as MapIcon, Flag, Maximize2, Minimize2, Move, ArrowUp, ArrowDown, ArrowLeft, ArrowRight, Loader2 } from 'lucide-react';
import L from 'leaflet';

interface TrackMapProps {
  lap: LapDetail | null;
  currentDistance: number | null;
  onScrubDistance?: (distance: number) => void;
  trackId?: string | null;
  /** Second lap: switches the map to line comparison (A and B as plain coloured lines). */
  compareLap?: LapDetail | null;
  /** Reference-station window to frame (e.g. a corner picked in the table); shows brake / min-speed points. */
  focusRange?: [number, number] | null;
  /** Called after an alignment change re-processed the track's sessions, so callers can reload. */
  onDataChanged?: () => void;
}

interface Alignment {
  east_m: number;
  north_m: number;
}

interface TrackGeometry {
  source: string;
  license: string;
  alignment?: Alignment;
  ways: { osm_way_id: number; name?: string | null; coords: [number, number][] }[];
}

interface ValidTrackPoint {
  index: number;
  lat: number;
  lon: number;
  distance: number;
  speed: number;
  curvature: number;
  hr: number | null;
}

type LayerMode = 'satellite' | 'street' | 'pure';

const EARTH_R = 6378137;
// Same A/B role colours as the analysis charts (validated on the dark surface)
const LINE_A = '#0891b2';
const LINE_B = '#8b5cf6';

const toTrackPoints = (lap: LapDetail | null | undefined): ValidTrackPoint[] => {
  if (!lap || !lap.latitudes) return [];
  const pts: ValidTrackPoint[] = [];
  for (let i = 0; i < lap.latitudes.length; i++) {
    const lat = lap.latitudes[i];
    const lon = lap.longitudes[i];
    if (lat && lon && Math.abs(lat) > 1.0 && Math.abs(lon) > 1.0) {
      pts.push({
        index: i, lat, lon,
        distance: lap.distances[i] ?? 0,
        speed: lap.speeds_kmh[i] ?? 0,
        curvature: lap.curvature?.[i] ?? 0,
        hr: lap.heart_rates?.[i] ?? null
      });
    }
  }
  return pts;
};

const nearestByDistance = (pts: ValidTrackPoint[], d: number): ValidTrackPoint => {
  let best = pts[0];
  let diff = Math.abs(best.distance - d);
  for (let i = 1; i < pts.length; i++) {
    const x = Math.abs(pts[i].distance - d);
    if (x < diff) { diff = x; best = pts[i]; }
  }
  return best;
};

const readBoolPref = (key: string, fallback: boolean): boolean => {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : v === '1';
  } catch {
    return fallback;
  }
};
const ALIGN_STEPS = [0.1, 0.5, 2];

/** Shift [lat, lon] by metres east/north (small-offset approximation, < 1 mm error at these sizes). */
const shiftLatLon = (lat: number, lon: number, east: number, north: number): [number, number] => [
  lat + ((north / EARTH_R) * 180) / Math.PI,
  lon + ((east / (EARTH_R * Math.cos((lat * Math.PI) / 180))) * 180) / Math.PI
];

export const TrackMap: React.FC<TrackMapProps> = ({ lap, currentDistance, onScrubDistance, trackId, compareLap, focusRange, onDataChanged }) => {
  const mapContainerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const activeTileLayerRef = useRef<L.TileLayer | null>(null);
  const pathGroupRef = useRef<L.LayerGroup | null>(null);
  const scrubGroupRef = useRef<L.LayerGroup | null>(null);
  const geomGroupRef = useRef<L.LayerGroup | null>(null);
  const fitBoundsRef = useRef<L.LatLngBounds | null>(null);
  const [geometry, setGeometry] = useState<TrackGeometry | null>(null);
  // Surveyed centerline overlay is off by default; the choice is remembered per device
  const [showCenterline, setShowCenterline] = useState<boolean>(() => readBoolPref('kt.centerline', false));
  const focusGroupRef = useRef<L.LayerGroup | null>(null);
  const [geometryVersion, setGeometryVersion] = useState<number>(0);

  // Manual imagery alignment (空拍對位)
  const alignGroupRef = useRef<L.LayerGroup | null>(null);
  const [alignMode, setAlignMode] = useState<boolean>(false);
  const [draft, setDraft] = useState<Alignment>({ east_m: 0, north_m: 0 });
  const [alignStep, setAlignStep] = useState<number>(0.1);
  const [alignSaving, setAlignSaving] = useState<boolean>(false);
  const [alignError, setAlignError] = useState<string | null>(null);
  const savedAlignment: Alignment = geometry?.alignment ?? { east_m: 0, north_m: 0 };
  const baseZoomRef = useRef<number>(16);

  // Layer mode state with localStorage persistence
  const [layerMode, setLayerMode] = useState<LayerMode>(() => {
    const saved = localStorage.getItem('trackmap_layer_mode') as LayerMode;
    return saved === 'satellite' || saved === 'street' || saved === 'pure' ? saved : 'satellite';
  });

  const [zoomPercent, setZoomPercent] = useState<number>(100);
  const [isFullscreen, setIsFullscreen] = useState<boolean>(false);

  // Invalidate map size on fullscreen toggle
  useEffect(() => {
    const timer = setTimeout(() => {
      mapRef.current?.invalidateSize();
    }, 120);
    const timer2 = setTimeout(() => {
      mapRef.current?.invalidateSize();
    }, 300);
    return () => {
      clearTimeout(timer);
      clearTimeout(timer2);
    };
  }, [isFullscreen]);

  // Handle ESC key to exit fullscreen
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && isFullscreen) {
        setIsFullscreen(false);
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isFullscreen]);

  // Body scroll lock on fullscreen
  useEffect(() => {
    if (!isFullscreen) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [isFullscreen]);

  // Dynamic scrollWheelZoom toggle on touch devices
  useEffect(() => {
    if (!mapRef.current) return;
    const isTouchDevice = 'ontouchstart' in window || navigator.maxTouchPoints > 0;
    if (isTouchDevice && !isFullscreen) {
      mapRef.current.scrollWheelZoom.disable();
    } else {
      mapRef.current.scrollWheelZoom.enable();
    }
  }, [isFullscreen]);

  // Window resize and orientation change handlers
  useEffect(() => {
    const handleOrientationOrResize = () => {
      mapRef.current?.invalidateSize();
      setTimeout(() => mapRef.current?.invalidateSize(), 150);
      setTimeout(() => mapRef.current?.invalidateSize(), 350);
    };
    window.addEventListener('resize', handleOrientationOrResize);
    window.addEventListener('orientationchange', handleOrientationOrResize);
    return () => {
      window.removeEventListener('resize', handleOrientationOrResize);
      window.removeEventListener('orientationchange', handleOrientationOrResize);
    };
  }, []);

  // Filter valid coordinates with real GPS
  const validPts = useMemo(() => toTrackPoints(lap), [lap]);
  const validPtsB = useMemo(() => toTrackPoints(compareLap), [compareLap]);
  const isCompare = validPtsB.length >= 2;

  // Handle Layer Switch
  const handleLayerSwitch = useCallback((mode: LayerMode) => {
    setLayerMode(mode);
    localStorage.setItem('trackmap_layer_mode', mode);

    const map = mapRef.current;
    if (!map) return;

    // Remove existing tile layer if any
    if (activeTileLayerRef.current) {
      map.removeLayer(activeTileLayerRef.current);
      activeTileLayerRef.current = null;
    }

    if (mode === 'satellite') {
      // Esri World Imagery (ArcGIS Satellite) - High resolution, free, zero watermark, no API key required
      const satLayer = L.tileLayer(
        'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
        {
          maxNativeZoom: 19,
          maxZoom: 22,
          attribution: '&copy; Esri &mdash; Source: Esri, Maxar, Earthstar'
        }
      );
      satLayer.addTo(map);
      activeTileLayerRef.current = satLayer;
    } else if (mode === 'street') {
      // OpenStreetMap Dark Inverted - Detailed racing track & street grid, 100% free, zero watermark, no API key
      const osmDarkLayer = L.tileLayer(
        'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
        {
          className: 'osm-dark-tiles',
          maxNativeZoom: 19,
          maxZoom: 22,
          attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'
        }
      );
      osmDarkLayer.addTo(map);
      activeTileLayerRef.current = osmDarkLayer;
    }
    // 'pure' mode adds no tile layer, leaving the pure dark background
  }, []);

  // Initialize Leaflet Map once
  useEffect(() => {
    if (!mapContainerRef.current || mapRef.current) return;

    const isTouchDevice = 'ontouchstart' in window || navigator.maxTouchPoints > 0;

    const map = L.map(mapContainerRef.current, {
      zoomControl: false,
      attributionControl: true,
      fadeAnimation: true,
      zoomAnimation: true,
      wheelPxPerZoomLevel: 100,
      // Fractional zoom so fitBounds fills small cards instead of snapping a whole level out
      zoomSnap: 0.25,
      zoomDelta: 0.5,
      scrollWheelZoom: !isTouchDevice || isFullscreen
    });
    // Once the user drags the map, stop re-fitting it on container resizes
    map.on('dragstart', () => { fitBoundsRef.current = null; });

    mapRef.current = map;

    // Initialize layer groups (surveyed centerlines sit under the driven line)
    geomGroupRef.current = L.layerGroup().addTo(map);
    const pathGroup = L.layerGroup().addTo(map);
    focusGroupRef.current = L.layerGroup().addTo(map);
    const scrubGroup = L.layerGroup().addTo(map);
    alignGroupRef.current = L.layerGroup().addTo(map);
    pathGroupRef.current = pathGroup;
    scrubGroupRef.current = scrubGroup;

    // Update zoom percent on zoom
    const onZoomEnd = () => {
      const curZoom = map.getZoom();
      const bZoom = baseZoomRef.current || 16;
      const pct = Math.round(Math.pow(2, curZoom - bZoom) * 100);
      setZoomPercent(Math.max(10, pct));
    };
    map.on('zoomend', onZoomEnd);

    // Initial tile layer setup
    handleLayerSwitch(layerMode);

    // Resize observer to keep map container sharp on container layout changes
    const ro = new ResizeObserver(() => {
      map.invalidateSize();
      if (fitBoundsRef.current) map.fitBounds(fitBoundsRef.current, { padding: [35, 35], maxZoom: 19, animate: false });
    });
    ro.observe(mapContainerRef.current);

    return () => {
      ro.disconnect();
      map.off('zoomend', onZoomEnd);
      map.remove();
      mapRef.current = null;
    };
  }, [handleLayerSwitch, layerMode]);

  // Center / Reset View
  const handleResetView = useCallback(() => {
    const map = mapRef.current;
    if (!map || validPts.length < 2) return;

    const bounds = L.latLngBounds(validPts.map(p => [p.lat, p.lon]));
    fitBoundsRef.current = bounds;
    map.fitBounds(bounds, { padding: [35, 35], maxZoom: 19 });
    baseZoomRef.current = map.getZoom();
    setZoomPercent(100);
  }, [validPts]);

  // Render Telemetry Track Path, Apexes and Gates
  // Surveyed track centerlines (OpenStreetMap highway=raceway) as an alignment reference
  useEffect(() => {
    if (!trackId) {
      setGeometry(null);
      return;
    }
    let cancelled = false;
    fetch(`/api/v1/tracks/${trackId}/geometry`)
      .then((res) => (res.ok ? res.json() : null))
      .then((g) => { if (!cancelled) setGeometry(g); })
      .catch(() => { if (!cancelled) setGeometry(null); });
    return () => { cancelled = true; };
  }, [trackId, geometryVersion]);

  // Alignment preview: thin driven line + centerlines shifted by (draft - saved); the heat line,
  // markers and the unshifted centerlines are hidden so asphalt edges and kerbs stay visible.
  useEffect(() => {
    const map = mapRef.current;
    const alignGroup = alignGroupRef.current;
    const others = [pathGroupRef.current, scrubGroupRef.current, geomGroupRef.current, focusGroupRef.current];
    if (!map || !alignGroup) return;
    alignGroup.clearLayers();
    if (!alignMode) {
      others.forEach((g) => g && !map.hasLayer(g) && g.addTo(map));
      return;
    }
    others.forEach((g) => g && map.hasLayer(g) && map.removeLayer(g));
    const de = draft.east_m - savedAlignment.east_m;
    const dn = draft.north_m - savedAlignment.north_m;
    geometry?.ways.forEach((w) => {
      L.polyline(w.coords.map(([a, b]) => shiftLatLon(a, b, de, dn)), {
        color: '#f8fafc', weight: 1.5, opacity: 0.9, interactive: false
      }).addTo(alignGroup);
    });
    if (validPts.length >= 2) {
      L.polyline(validPts.map((pt) => shiftLatLon(pt.lat, pt.lon, de, dn)), {
        color: '#22d3ee', weight: 2, opacity: 1, interactive: false
      }).addTo(alignGroup);
    }
  }, [alignMode, draft, savedAlignment.east_m, savedAlignment.north_m, geometry, validPts]);

  const nudge = useCallback((de: number, dn: number) => {
    setDraft((d) => ({
      east_m: Math.round((d.east_m + de) * 100) / 100,
      north_m: Math.round((d.north_m + dn) * 100) / 100
    }));
  }, []);

  // Arrow keys nudge while aligning (captured before Leaflet's own keyboard panning)
  useEffect(() => {
    if (!alignMode) return;
    const onKey = (e: KeyboardEvent) => {
      const map: Record<string, [number, number]> = {
        ArrowUp: [0, 1], ArrowDown: [0, -1], ArrowLeft: [-1, 0], ArrowRight: [1, 0]
      };
      const dir = map[e.key];
      if (!dir) return;
      e.preventDefault();
      e.stopPropagation();
      nudge(dir[0] * alignStep, dir[1] * alignStep);
    };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [alignMode, alignStep, nudge]);

  const startAlign = () => {
    setDraft(savedAlignment);
    setAlignError(null);
    setAlignMode(true);
    setIsFullscreen(true);
    // Frame the whole track once the fullscreen resize has settled
    setTimeout(() => handleResetView(), 400);
  };

  const saveAlignment = async () => {
    if (!trackId) return;
    setAlignSaving(true);
    setAlignError(null);
    try {
      const res = await fetch(`/api/v1/tracks/${trackId}/alignment`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(draft)
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setAlignMode(false);
      setGeometryVersion((v) => v + 1);
      onDataChanged?.();
    } catch (err) {
      setAlignError(`儲存失敗：${err}`);
    } finally {
      setAlignSaving(false);
    }
  };

  useEffect(() => {
    const group = geomGroupRef.current;
    if (!group) return;
    group.clearLayers();
    if (!geometry || !showCenterline) return;
    geometry.ways.forEach((w) => {
      L.polyline(w.coords, {
        color: '#f8fafc',
        weight: 1.5,
        opacity: w.name === 'pitline' ? 0.45 : 0.85,
        interactive: false
      }).addTo(group);
    });
  }, [geometry, showCenterline]);

  useEffect(() => {
    const map = mapRef.current;
    const pathGroup = pathGroupRef.current;
    if (!map || !pathGroup) return;

    pathGroup.clearLayers();

    if (validPts.length < 2) return;

    map.invalidateSize();

    const bounds = L.latLngBounds(validPts.map(p => [p.lat, p.lon]));
    fitBoundsRef.current = bounds;
    map.fitBounds(bounds, { padding: [35, 35], maxZoom: 19 });
    baseZoomRef.current = map.getZoom();
    setZoomPercent(100);

    const canvasRenderer = L.canvas({ padding: 0.5 });

    if (isCompare) {
      // Line comparison: dark casing under both, then B, then A on top
      const casing = layerMode === 'satellite' ? 'rgba(0, 0, 0, 0.75)' : 'rgba(30, 41, 59, 0.9)';
      [validPtsB, validPts].forEach((pts) => {
        L.polyline(pts.map((p) => [p.lat, p.lon] as [number, number]), {
          color: casing, weight: 6, opacity: 0.9, renderer: canvasRenderer, interactive: false
        }).addTo(pathGroup);
      });
      L.polyline(validPtsB.map((p) => [p.lat, p.lon] as [number, number]), {
        color: LINE_B, weight: 3, opacity: 1, renderer: canvasRenderer, interactive: false
      }).addTo(pathGroup);
      L.polyline(validPts.map((p) => [p.lat, p.lon] as [number, number]), {
        color: LINE_A, weight: 3, opacity: 1, renderer: canvasRenderer, interactive: false
      }).addTo(pathGroup);
    }

    // 1. Outer Glow Outline Polyline (Gives high-contrast glow over dark/satellite)
    const allCoords: [number, number][] = validPts.map(p => [p.lat, p.lon]);
    const glowOutline = L.polyline(allCoords, {
      color: layerMode === 'satellite' ? 'rgba(0, 0, 0, 0.85)' : 'rgba(30, 41, 59, 0.9)',
      weight: 8,
      opacity: 0.9,
      renderer: canvasRenderer,
      interactive: false
    });
    if (!isCompare) glowOutline.addTo(pathGroup);

    // 2. Multi-segment Gradient Colored Polyline based on Speed / Braking
    const speeds = validPts.map(p => p.speed);
    const minSpeed = Math.min(...speeds);
    const maxSpeed = Math.max(...speeds);
    const speedRange = maxSpeed - minSpeed || 1;

    for (let i = 0; i < (isCompare ? 0 : validPts.length - 1); i++) {
      const speedRatio = (validPts[i].speed - minSpeed) / speedRange;

      let strokeColor: string;
      if (speedRatio < 0.4) {
        // Heavy braking / Slow corner entry: Red to Amber
        const r1 = speedRatio / 0.4;
        strokeColor = `rgb(${Math.round(239 + (245 - 239) * r1)}, ${Math.round(68 + (158 - 68) * r1)}, 68)`;
      } else {
        // High speed / Acceleration / Full throttle: Amber to Cyan
        const r2 = (speedRatio - 0.4) / 0.6;
        strokeColor = `rgb(${Math.round(245 * (1 - r2))}, ${Math.round(158 + (242 - 158) * r2)}, ${Math.round(68 + (254 - 68) * r2)})`;
      }

      L.polyline(
        [
          [validPts[i].lat, validPts[i].lon],
          [validPts[i + 1].lat, validPts[i + 1].lon]
        ],
        {
          color: strokeColor,
          weight: 4.5,
          opacity: 0.95,
          renderer: canvasRenderer,
          interactive: false
        }
      ).addTo(pathGroup);
    }

    // 3. Corner Numbered Opportunity Badges (T1, T2, ... with -XXms time loss) or fallback Apex Markers
    if (lap?.corners && lap.corners.length > 0) {
      // Sort corners by track distance s_apex_m to ensure proper spatial traversal
      const sortedCorners = [...lap.corners].sort((a, b) => a.s_apex_m - b.s_apex_m);
      let lastStaggerBelow = false;

      sortedCorners.forEach((corner, idx) => {
        let closestPt = validPts[0];
        let minDiff = Math.abs(closestPt.distance - corner.s_apex_m);
        for (let i = 1; i < validPts.length; i++) {
          const diff = Math.abs(validPts[i].distance - corner.s_apex_m);
          if (diff < minDiff) {
            minDiff = diff;
            closestPt = validPts[i];
          }
        }
        const lossMs = Math.round(corner.time_loss_ms);
        const badgeColor =
          lossMs >= 80
            ? 'bg-rose-950/95 border-rose-500 text-rose-200'
            : lossMs >= 35
            ? 'bg-amber-950/95 border-amber-400 text-amber-200'
            : 'bg-emerald-950/95 border-emerald-400 text-emerald-200';

        // Collision avoidance / vertical staggering for close consecutive apexes (e.g. chicane T4/T5)
        const isCloseToPrev =
          idx > 0 && Math.abs(corner.s_apex_m - sortedCorners[idx - 1].s_apex_m) < 28.0;
        const isCloseToNext =
          idx < sortedCorners.length - 1 &&
          Math.abs(sortedCorners[idx + 1].s_apex_m - corner.s_apex_m) < 28.0;

        let yTranslateClass = '-translate-y-3';
        if (isCloseToPrev) {
          // Invert position relative to previous badge to avoid horizontal overlap
          lastStaggerBelow = !lastStaggerBelow;
          yTranslateClass = lastStaggerBelow ? 'translate-y-2.5' : '-translate-y-4.5';
        } else if (isCloseToNext) {
          // First in a close cluster: place above the track line
          lastStaggerBelow = false;
          yTranslateClass = '-translate-y-4.5';
        } else {
          lastStaggerBelow = false;
          yTranslateClass = '-translate-y-3';
        }

        const cornerIcon = L.divIcon({
          className: 'custom-apex-icon',
          html: isCompare
            ? `<div class="flex items-center select-none -translate-x-2 ${yTranslateClass} cursor-pointer"><span class="px-1.5 py-0.5 rounded border border-slate-500 bg-slate-950/90 text-slate-100 text-[10px] font-mono font-bold shadow-xl whitespace-nowrap">${corner.corner_id}</span></div>`
            : `<div class="flex items-center gap-1 select-none -translate-x-2 ${yTranslateClass} cursor-pointer hover:scale-105 transition-transform duration-150"><span class="w-2.5 h-2.5 rotate-45 bg-amber-400 border border-white inline-block shadow-lg flex-shrink-0"></span><span class="px-1.5 py-0.5 rounded border text-[9px] font-mono font-bold shadow-xl whitespace-nowrap ${badgeColor}">${corner.corner_id} -${lossMs}ms</span></div>`,
          iconSize: [72, 18],
          iconAnchor: [6, 9]
        });
        const marker = L.marker([closestPt.lat, closestPt.lon], {
          icon: cornerIcon,
          interactive: true,
          riseOnHover: true
        });
        if (onScrubDistance) {
          marker.on('click', () => onScrubDistance(corner.s_apex_m));
        }
        marker.addTo(pathGroup);
      });
    } else {
      let lastApexIdx = -999;
      for (let i = 5; i < validPts.length - 5; i++) {
        const c = validPts[i].curvature;
        if (
          c > 0.045 &&
          c >= validPts[i - 1].curvature &&
          c >= validPts[i + 1].curvature &&
          i - lastApexIdx > 25
        ) {
          lastApexIdx = i;
          const apexIcon = L.divIcon({
            className: 'custom-apex-icon',
            html: '<div class="flex items-center gap-1 pointer-events-none select-none -translate-x-1 -translate-y-2.5"><span class="w-2.5 h-2.5 rotate-45 bg-amber-400 border border-white inline-block shadow-lg"></span><span class="text-[9px] font-mono font-bold text-amber-300 drop-shadow-[0_1px_3px_rgba(0,0,0,0.95)]">APEX</span></div>',
            iconSize: [45, 16],
            iconAnchor: [5, 8]
          });
          L.marker([validPts[i].lat, validPts[i].lon], {
            icon: apexIcon,
            interactive: false
          }).addTo(pathGroup);
        }
      }
    }

    // 4. Start / Finish Gate Markers
    const firstPt = validPts[0];
    const lastPt = validPts[validPts.length - 1];
    const distBetweenEnds = L.latLng(firstPt.lat, firstPt.lon).distanceTo([lastPt.lat, lastPt.lon]);

    if (distBetweenEnds < 40) {
      // Closed loop circuit gate
      const sfIcon = L.divIcon({
        className: 'custom-sf-icon',
        html: '<div class="flex items-center gap-1.5 pointer-events-none select-none -translate-x-2 -translate-y-2.5"><span class="w-3.5 h-3.5 rounded-full bg-cyan-400 border-2 border-white shadow-lg flex items-center justify-center"></span><span class="text-[10px] font-mono font-bold text-cyan-300 drop-shadow-[0_1px_3px_rgba(0,0,0,0.95)]">S/F</span></div>',
        iconSize: [45, 18],
        iconAnchor: [7, 9]
      });
      L.marker([firstPt.lat, firstPt.lon], { icon: sfIcon, interactive: false }).addTo(pathGroup);
    } else {
      // Point to point road section
      const startIcon = L.divIcon({
        className: 'custom-sf-icon',
        html: '<div class="flex items-center gap-1 pointer-events-none select-none -translate-x-2 -translate-y-2.5"><span class="w-3 h-3 rounded-full bg-cyan-400 border-2 border-white shadow-lg"></span><span class="text-[9px] font-mono font-bold text-cyan-300 drop-shadow-[0_1px_3px_rgba(0,0,0,0.95)]">START</span></div>',
        iconSize: [45, 16],
        iconAnchor: [6, 8]
      });
      L.marker([firstPt.lat, firstPt.lon], { icon: startIcon, interactive: false }).addTo(pathGroup);

      const finishIcon = L.divIcon({
        className: 'custom-sf-icon',
        html: '<div class="flex items-center gap-1 pointer-events-none select-none -translate-x-2 -translate-y-2.5"><span class="w-3 h-3 rounded-full bg-rose-500 border-2 border-white shadow-lg"></span><span class="text-[9px] font-mono font-bold text-rose-300 drop-shadow-[0_1px_3px_rgba(0,0,0,0.95)]">FINISH</span></div>',
        iconSize: [45, 16],
        iconAnchor: [6, 8]
      });
      L.marker([lastPt.lat, lastPt.lon], { icon: finishIcon, interactive: false }).addTo(pathGroup);
    }

    // 5. Click listener for distance scrubbing
    const onMapClick = (e: L.LeafletMouseEvent) => {
      if (!onScrubDistance) return;
      const clickLatLng = e.latlng;
      let closest = validPts[0];
      let minMeters = Infinity;

      for (let i = 0; i < validPts.length; i++) {
        const d = clickLatLng.distanceTo([validPts[i].lat, validPts[i].lon]);
        if (d < minMeters) {
          minMeters = d;
          closest = validPts[i];
        }
      }

      // Allow click within 100m of the track line
      if (minMeters < 100) {
        onScrubDistance(closest.distance);
      }
    };

    map.on('click', onMapClick);
    return () => {
      map.off('click', onMapClick);
    };
  }, [validPts, validPtsB, isCompare, layerMode, onScrubDistance, lap?.corners]);

  // Corner focus: frame the window and mark where each lap braked and how slow it got
  useEffect(() => {
    const map = mapRef.current;
    const group = focusGroupRef.current;
    if (!map || !group) return;
    group.clearLayers();
    if (validPts.length < 2) return;
    if (!focusRange) {
      const all = L.latLngBounds(validPts.map((p) => [p.lat, p.lon]));
      fitBoundsRef.current = all;
      map.fitBounds(all, { padding: [35, 35], maxZoom: 19 });
      return;
    }
    const [a, b] = focusRange;
    const markStations: number[] = [];
    const corners = (lap?.corners || []).filter((c) => c.s_apex_m >= a && c.s_apex_m <= b);
    const markersFor = (pts: ValidTrackPoint[], cornerList: typeof corners, tag: string, color: string, side: 'left' | 'right') => {
      cornerList.forEach((c) => {
        const segStart = c.seg_start_m ?? c.s_start_m;
        const segEnd = c.seg_end_m ?? c.s_exit_m;
        const seg = pts.filter((p) => p.distance >= segStart && p.distance <= segEnd);
        if (!seg.length) return;
        const slowest = seg.reduce((m, p) => (p.speed < m.speed ? p : m), seg[0]);
        const marks: [ValidTrackPoint, string][] = [[slowest, `${tag} 最低 ${Math.round(slowest.speed)}`]];
        if (c.brake_point_m !== null && c.brake_point_m !== undefined) {
          marks.unshift([nearestByDistance(pts, c.brake_point_m), `${tag} 煞車`]);
        }
        marks.forEach(([p]) => markStations.push(p.distance));
        marks.forEach(([p, text]) => {
          L.circleMarker([p.lat, p.lon], {
            radius: 5, color: '#0b0f19', weight: 2, fillColor: color, fillOpacity: 1, interactive: false
          }).addTo(group);
          const shift = side === 'left' ? '-translate-x-full -ml-2' : 'ml-2';
          L.marker([p.lat, p.lon], {
            interactive: false,
            icon: L.divIcon({
              className: 'custom-focus-label',
              html: `<div class="${shift} -translate-y-1/2 inline-block px-1.5 py-0.5 rounded bg-slate-950/90 border text-[10px] font-mono text-slate-100 whitespace-nowrap" style="border-color:${color}">${text}</div>`,
              iconSize: [0, 0], iconAnchor: [0, 0]
            })
          }).addTo(group);
        });
      });
    };
    markersFor(validPts, corners, 'A', LINE_A, 'left');
    if (isCompare && compareLap?.corners) {
      const ids = new Set(corners.map((c) => c.corner_id));
      markersFor(validPtsB, compareLap.corners.filter((c) => ids.has(c.corner_id)), 'B', LINE_B, 'right');
    }
    // Frame the corner itself (braking point .. a little past the slowest point) rather than the
    // whole timing segment, with side room for the A (left) / B (right) labels
    const lo = markStations.length ? Math.min(...markStations) - 8 : a - 10;
    const hi = markStations.length ? Math.max(...markStations) + 25 : b + 10;
    const inWin = (p: ValidTrackPoint) => p.distance >= lo && p.distance <= hi;
    const framePts = [...validPts.filter(inWin), ...validPtsB.filter(inWin)];
    if (framePts.length >= 2) {
      const bounds = L.latLngBounds(framePts.map((p) => [p.lat, p.lon]));
      fitBoundsRef.current = bounds;
      map.fitBounds(bounds, { paddingTopLeft: [90, 30], paddingBottomRight: [90, 30], maxZoom: 21 });
    }
  }, [focusRange, validPts, validPtsB, isCompare, lap?.corners, compareLap?.corners]);

  // Update Dynamic Scrubber Marker
  useEffect(() => {
    const scrubGroup = scrubGroupRef.current;
    if (!scrubGroup) return;

    scrubGroup.clearLayers();

    if (currentDistance === null || validPts.length === 0) return;

    if (isCompare) {
      const pa = nearestByDistance(validPts, currentDistance);
      const pb = nearestByDistance(validPtsB, currentDistance);
      [[pb, LINE_B], [pa, LINE_A]].forEach(([p, color]) => {
        const pt = p as ValidTrackPoint;
        L.circleMarker([pt.lat, pt.lon], {
          radius: 6, color: '#ffffff', weight: 2, fillColor: color as string, fillOpacity: 1, interactive: false
        }).addTo(scrubGroup);
      });
      L.marker([pa.lat, pa.lon], {
        interactive: false,
        icon: L.divIcon({
          className: 'custom-scrub-tooltip',
          html: `<div class="bg-slate-900/95 text-slate-100 font-mono text-[10px] px-2 py-0.5 rounded border border-slate-600 shadow-2xl pointer-events-none whitespace-nowrap translate-x-3 -translate-y-7"><span style="color:${LINE_A}">●</span> A ${Math.round(pa.speed)} · <span style="color:${LINE_B}">●</span> B ${Math.round(pb.speed)} km/h</div>`,
          iconSize: [0, 0], iconAnchor: [0, 0]
        })
      }).addTo(scrubGroup);
      return;
    }

    let closest = validPts[0];
    let minDiff = Math.abs(closest.distance - currentDistance);
    for (let i = 1; i < validPts.length; i++) {
      const diff = Math.abs(validPts[i].distance - currentDistance);
      if (diff < minDiff) {
        minDiff = diff;
        closest = validPts[i];
      }
    }

    // Outer ripple
    L.circleMarker([closest.lat, closest.lon], {
      radius: 12,
      color: '#ef4444',
      weight: 1.5,
      fillColor: 'rgba(239, 68, 68, 0.35)',
      fillOpacity: 0.4,
      interactive: false
    }).addTo(scrubGroup);

    // Inner core dot
    L.circleMarker([closest.lat, closest.lon], {
      radius: 6,
      color: '#ffffff',
      weight: 2,
      fillColor: '#ef4444',
      fillOpacity: 1.0,
      interactive: false
    }).addTo(scrubGroup);

    // Real-time speed & HR popup badge
    const speed = Math.round(closest.speed * 10) / 10;
    const hr = closest.hr;
    const tagIcon = L.divIcon({
      className: 'custom-scrub-tooltip',
      html: `<div class="bg-slate-900/95 text-cyan-300 font-mono text-[10px] px-2 py-0.5 rounded border border-cyan-500/50 shadow-2xl pointer-events-none whitespace-nowrap translate-x-3 -translate-y-7"><b>${speed} km/h</b>${hr ? ` · ${hr} bpm` : ''}</div>`,
      iconSize: [80, 20],
      iconAnchor: [0, 0]
    });
    L.marker([closest.lat, closest.lon], { icon: tagIcon, interactive: false }).addTo(scrubGroup);
  }, [currentDistance, validPts, validPtsB, isCompare]);

  return (
    <div
      className={
        isFullscreen
          ? 'fixed inset-0 z-fullscreen isolate safe-area-fullscreen p-2 sm:p-4 bg-[#080c14]/95 backdrop-blur-md flex flex-col overflow-hidden animate-in fade-in duration-200'
          : 'relative isolate w-full h-full min-h-[380px] bg-[#0d121f] rounded-xl border border-slate-800/80 p-2 flex flex-col overflow-hidden shadow-lg transition-all'
      }
    >
      {/* Top Header & Layer Switcher Toolbar */}
      <div className="flex flex-wrap items-center justify-between px-2 pt-0.5 pb-1.5 gap-2 text-xs text-slate-400 border-b border-slate-800/60 bg-[#0d121f] z-raised">
        <div className="flex items-center gap-2">
          <span className="font-semibold text-slate-200 flex items-center gap-1.5 shrink-0 text-xs">
            <span className="w-2 h-2 rounded-full bg-cyan-400 animate-pulse"></span>
            <span className="hidden xl:inline">賽道走線與煞車熱區</span>
          </span>

          {lap?.summary?.track_width_utilization ? (
            <span className="px-1.5 py-0.2 rounded bg-emerald-950/80 text-emerald-300 border border-emerald-800/60 font-mono text-[10px] hidden sm:inline-block">
              走線利用率: {lap.summary.track_width_utilization}%
            </span>
          ) : null}
        </div>

        {/* Right Toolbar: Layer Switcher & Legends */}
        <div className="flex items-center gap-2">
          {/* Layer Mode Pill Buttons: Satellite, Dark OSM Street, Pure */}
          <div className="flex items-center bg-slate-900/90 border border-slate-700/80 rounded-lg p-0.5 shadow-inner">
            <button
              onClick={() => handleLayerSwitch('satellite')}
              title="切換至真實衛星空照影像 (Esri Satellite - 零浮水印、免 API Key)"
              aria-label="衛星空照圖層"
              className={`flex items-center gap-1 px-2 py-0.5 touch:min-h-11 touch:px-3 rounded text-[11px] transition ${
                layerMode === 'satellite'
                  ? 'bg-cyan-600 text-white font-semibold shadow-sm'
                  : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800'
              }`}
            >
              <Satellite className="w-3 h-3" />
              <span className="hidden xl:inline">衛星</span>
            </button>

            <button
              onClick={() => handleLayerSwitch('street')}
              title="切換至暗黑賽道路網 (OpenStreetMap - 零浮水印、免 API Key)"
              aria-label="路網地圖圖層"
              className={`flex items-center gap-1 px-2 py-0.5 touch:min-h-11 touch:px-3 rounded text-[11px] transition ${
                layerMode === 'street'
                  ? 'bg-cyan-600 text-white font-semibold shadow-sm'
                  : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800'
              }`}
            >
              <MapIcon className="w-3 h-3" />
              <span className="hidden xl:inline">路網</span>
            </button>

            <button
              onClick={() => handleLayerSwitch('pure')}
              title="切換至純黑遙測畫布 (高對比度純向量模式)"
              aria-label="純黑遙測畫布"
              className={`flex items-center gap-1 px-2 py-0.5 touch:min-h-11 touch:px-3 rounded text-[11px] transition ${
                layerMode === 'pure'
                  ? 'bg-cyan-600 text-white font-semibold shadow-sm'
                  : 'text-slate-400 hover:text-slate-200 hover:bg-slate-800'
              }`}
            >
              <Flag className="w-3 h-3" />
              <span className="hidden xl:inline">純黑</span>
            </button>
          </div>

          {geometry && (
            <button
              onClick={() => setShowCenterline((v) => {
                try { localStorage.setItem('kt.centerline', v ? '0' : '1'); } catch { /* not remembered */ }
                return !v;
              })}
              aria-pressed={showCenterline}
              title={`賽道中心線參考：${geometry.source}（${geometry.license}）`}
              className={`px-2 py-0.5 touch:min-h-11 touch:px-3 rounded-lg border text-[11px] transition ${
                showCenterline
                  ? 'bg-slate-100/10 border-slate-400/60 text-slate-100'
                  : 'border-slate-700/80 text-slate-400 hover:text-slate-200'
              }`}
            >
              中心線
            </button>
          )}

          {geometry && trackId && validPts.length >= 2 && !alignMode && (
            <button
              onClick={startAlign}
              title="手動微調走線與空拍圖的對位（每步最小 0.1m）"
              className="flex items-center gap-1 px-2 py-0.5 touch:min-h-11 touch:px-3 rounded-lg border border-slate-700/80 text-[11px] text-slate-300 hover:text-white hover:border-slate-500 transition"
            >
              <Move className="w-3 h-3" />
              對位
            </button>
          )}

          {/* Color Legend Badges */}
          <div className="hidden 2xl:flex items-center gap-2 text-[10px] pl-1">
            <span className="flex items-center gap-1 text-amber-400">
              <span className="w-2 h-2 rotate-45 bg-amber-400"></span> Apex
            </span>
            <span className="flex items-center gap-1 text-red-400">
              <span className="w-2 h-2 rounded-full bg-red-500"></span> 煞車區
            </span>
            <span className="flex items-center gap-1 text-cyan-400">
              <span className="w-2 h-2 rounded-full bg-cyan-400"></span> 全油門
            </span>
          </div>

          {/* Zoom controls live in the toolbar so nothing floats over the track (pinch zoom also works) */}
          {validPts.length >= 2 && (
            <div className="flex items-center bg-slate-900/90 border border-slate-700/80 rounded-lg p-0.5">
              <button onClick={() => mapRef.current?.zoomIn()} title="放大" aria-label="放大地圖"
                className="w-7 h-7 touch:w-10 touch:h-10 flex items-center justify-center rounded text-slate-300 hover:text-white hover:bg-slate-800 active:scale-95">
                <ZoomIn className="w-3.5 h-3.5" />
              </button>
              <button onClick={() => mapRef.current?.zoomOut()} title="縮小" aria-label="縮小地圖"
                className="w-7 h-7 touch:w-10 touch:h-10 flex items-center justify-center rounded text-slate-300 hover:text-white hover:bg-slate-800 active:scale-95">
                <ZoomOut className="w-3.5 h-3.5" />
              </button>
              <button onClick={handleResetView} title={`重設全景置中（目前 ${zoomPercent}%）`} aria-label="重設全景置中"
                className="w-7 h-7 touch:w-10 touch:h-10 flex items-center justify-center rounded text-slate-300 hover:text-cyan-300 hover:bg-slate-800 active:scale-95">
                <RotateCcw className="w-3.5 h-3.5" />
              </button>
            </div>
          )}

          {/* Fullscreen Expand / Exit Toggle Button */}
          <button
            onClick={() => setIsFullscreen(prev => !prev)}
            title={isFullscreen ? '縮小回儀表板 (ESC)' : '全螢幕放大地圖'}
            aria-label={isFullscreen ? '縮小回儀表板' : '全螢幕放大地圖'}
            className={`p-1.5 touch:min-h-11 touch:min-w-11 rounded-lg border transition shadow-inner flex items-center justify-center ${
              isFullscreen
                ? 'bg-cyan-600 text-white border-cyan-400 shadow-cyan-900/40'
                : 'bg-slate-900/90 border-slate-700/80 text-slate-400 hover:text-cyan-300 hover:border-cyan-500/50 hover:bg-slate-800'
            }`}
          >
            {isFullscreen ? <Minimize2 className="w-3.5 h-3.5" /> : <Maximize2 className="w-3.5 h-3.5" />}
          </button>
        </div>
      </div>

      {/* Map Display Container — Isolated stacking context traps Leaflet internal panes (z 400-800) */}
      <div className="flex-1 relative mt-1 overflow-hidden rounded-lg bg-[#0b0f19] isolate">
        <div ref={mapContainerRef} className="w-full h-full isolate" />

        {validPts.length < 2 && (
          <div className="absolute inset-0 flex flex-col items-center justify-center text-slate-500 text-xs p-4 bg-[#0b0f19] z-raised pointer-events-none">
            <Satellite className="w-8 h-8 text-slate-600 mb-2 animate-pulse" />
            <span>無真實 GPS 定位紀錄（室內靜態測試或無衛星訊號）</span>
          </div>
        )}

        {alignMode && (
          <div className="absolute left-2.5 bottom-2.5 z-raised w-[260px] bg-slate-950/90 backdrop-blur-md border border-slate-700 rounded-xl p-3 shadow-2xl text-slate-200">
            <div className="flex items-baseline justify-between">
              <span className="text-sm font-semibold">空拍對位</span>
              <span className="text-[11px] text-slate-400">方向鍵也可移動</span>
            </div>
            <p className="text-[11px] text-slate-400 mt-0.5 leading-snug">
              放大到看得清路緣石，移動青色走線與白色中心線，讓它們對準柏油路。
            </p>

            <div className="mt-2 grid grid-cols-2 gap-1.5 font-mono text-sm">
              <div className="bg-slate-900 rounded-lg px-2 py-1.5">
                <div className="text-[10px] text-slate-400 font-sans">往東</div>
                {draft.east_m >= 0 ? '+' : ''}{draft.east_m.toFixed(2)} m
              </div>
              <div className="bg-slate-900 rounded-lg px-2 py-1.5">
                <div className="text-[10px] text-slate-400 font-sans">往北</div>
                {draft.north_m >= 0 ? '+' : ''}{draft.north_m.toFixed(2)} m
              </div>
            </div>

            <div className="mt-2 flex items-center justify-between gap-2">
              <div className="grid grid-cols-3 gap-1">
                <span />
                <button aria-label="往北" onClick={() => nudge(0, alignStep)} className="w-11 h-11 rounded-lg bg-slate-800 hover:bg-slate-700 active:scale-95 flex items-center justify-center"><ArrowUp className="w-4 h-4" /></button>
                <span />
                <button aria-label="往西" onClick={() => nudge(-alignStep, 0)} className="w-11 h-11 rounded-lg bg-slate-800 hover:bg-slate-700 active:scale-95 flex items-center justify-center"><ArrowLeft className="w-4 h-4" /></button>
                <span className="w-11 h-11 flex items-center justify-center text-[10px] text-slate-500 font-mono">{alignStep}m</span>
                <button aria-label="往東" onClick={() => nudge(alignStep, 0)} className="w-11 h-11 rounded-lg bg-slate-800 hover:bg-slate-700 active:scale-95 flex items-center justify-center"><ArrowRight className="w-4 h-4" /></button>
                <span />
                <button aria-label="往南" onClick={() => nudge(0, -alignStep)} className="w-11 h-11 rounded-lg bg-slate-800 hover:bg-slate-700 active:scale-95 flex items-center justify-center"><ArrowDown className="w-4 h-4" /></button>
                <span />
              </div>
              <div className="flex flex-col gap-1">
                <span className="text-[10px] text-slate-400">每步</span>
                {ALIGN_STEPS.map((st) => (
                  <button
                    key={st}
                    onClick={() => setAlignStep(st)}
                    aria-pressed={alignStep === st}
                    className={`px-2.5 h-9 rounded-md text-xs font-mono ${alignStep === st ? 'bg-cyan-600 text-white' : 'bg-slate-800 text-slate-300 hover:bg-slate-700'}`}
                  >
                    {st} m
                  </button>
                ))}
              </div>
            </div>

            <div className="mt-2 flex gap-1.5 text-xs">
              <button onClick={() => setDraft(savedAlignment)} className="flex-1 h-10 rounded-lg bg-slate-800 hover:bg-slate-700">還原</button>
              <button onClick={() => setDraft({ east_m: 0, north_m: 0 })} className="flex-1 h-10 rounded-lg bg-slate-800 hover:bg-slate-700" title="只保留自動校正">歸零</button>
              <button onClick={() => setAlignMode(false)} className="flex-1 h-10 rounded-lg bg-slate-800 hover:bg-slate-700">取消</button>
            </div>
            <button
              onClick={saveAlignment}
              disabled={alignSaving}
              className="mt-1.5 w-full h-11 rounded-lg bg-cyan-600 hover:bg-cyan-500 disabled:opacity-60 text-white text-sm font-medium flex items-center justify-center gap-2"
            >
              {alignSaving ? <><Loader2 className="w-4 h-4 animate-spin" />重新計算這個賽道的所有紀錄…</> : '儲存並重新計算'}
            </button>
            {alignError && <p className="mt-1.5 text-[11px] text-rose-300">{alignError}</p>}
          </div>
        )}

      </div>
    </div>
  );
};
