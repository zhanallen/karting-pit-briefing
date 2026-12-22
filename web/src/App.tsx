import React, { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import type {
  SessionSummary,
  LapDetail,
  SessionBriefing
} from './types/telemetry';
import { SessionManagerModal } from './components/SessionManagerModal';
import { BriefingPanel } from './components/BriefingPanel';
import { LapAnalysisView, type CompareMode } from './components/LapAnalysisView';
import {
  Upload,
  RefreshCw,
  Trophy,
  Heart,
  Navigation,
  Activity,
  Layers,
  Loader2,
  FolderOpen,
  ChevronLeft,
  ChevronRight
} from 'lucide-react';

const API_BASE = '/api/v1';

export const App: React.FC = () => {
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [currentSessionId, setCurrentSessionId] = useState<string | null>(null);
  const [currentSession, setCurrentSession] = useState<SessionSummary | null>(null);
  const [isSessionModalOpen, setIsSessionModalOpen] = useState<boolean>(false);

  const [selectedLapNum, setSelectedLapNum] = useState<number>(1);
  const [compareLapNum, setCompareLapNum] = useState<number | null>(null);

  const [lapA, setLapA] = useState<LapDetail | null>(null);
  const [lapB, setLapB] = useState<LapDetail | null>(null);
  // Compare lap follows the session best by default; a lap picked by hand stays until changed
  const [compareMode, setCompareMode] = useState<CompareMode>('best');

  const [scrubDistance, setScrubDistance] = useState<number | null>(null);
  const [isLoading, setIsLoading] = useState<boolean>(false);
  const [isUploading, setIsUploading] = useState<boolean>(false);

  // Mid-session briefing (default view) vs full telemetry workspace
  const [viewMode, setViewMode] = useState<'briefing' | 'telemetry'>('briefing');
  const [briefing, setBriefing] = useState<SessionBriefing | null>(null);
  const [briefingBestLap, setBriefingBestLap] = useState<LapDetail | null>(null);
  // Bumped after server-side re-processing (e.g. a track alignment change) to reload everything
  const [reloadToken, setReloadToken] = useState<number>(0);
  const handleDataChanged = useCallback(() => setReloadToken((t) => t + 1), []);

  const currentSessionIndex = useMemo(() => {
    return sessions.findIndex(s => s.session_id === currentSessionId);
  }, [sessions, currentSessionId]);

  const handlePrevSession = () => {
    if (currentSessionIndex > 0) {
      setCurrentSessionId(sessions[currentSessionIndex - 1].session_id);
    }
  };

  const handleNextSession = () => {
    if (currentSessionIndex < sessions.length - 1) {
      setCurrentSessionId(sessions[currentSessionIndex + 1].session_id);
    }
  };

  // 1. Fetch Session List
  const fetchSessions = useCallback(async () => {
    try {
      const res = await fetch(`${API_BASE}/sessions`);
      if (!res.ok) throw new Error('Failed to load sessions');
      const data: SessionSummary[] = await res.json();
      setSessions(data);
      if (data.length > 0 && !currentSessionId) {
        setCurrentSessionId(data[0].session_id);
      }
    } catch (err) {
      console.error('Error fetching sessions:', err);
    }
  }, [currentSessionId]);

  useEffect(() => {
    fetchSessions();
  }, [fetchSessions]);

  // 2. Load Selected Session Detail
  useEffect(() => {
    if (!currentSessionId) return;
    const loadSession = async () => {
      setIsLoading(true);
      try {
        const res = await fetch(`${API_BASE}/sessions/${currentSessionId}`);
        if (!res.ok) throw new Error('Session not found');
        const sess: SessionSummary = await res.json();
        setCurrentSession(sess);

        // Default to Best Lap, or first valid lap
        const initLap = sess.best_lap_num || (sess.laps.find(l => l.is_valid)?.lap_num ?? 1);
        setSelectedLapNum(initLap);
        setCompareLapNum(null);

        // Briefing & its best lap (independent of the lap selected in the telemetry view)
        setBriefing(null);
        setBriefingBestLap(null);
        const [resBrief, resBest] = await Promise.all([
          fetch(`${API_BASE}/sessions/${currentSessionId}/briefing`),
          fetch(`${API_BASE}/sessions/${currentSessionId}/laps/${initLap}`)
        ]);
        if (resBrief.ok) setBriefing(await resBrief.json());
        if (resBest.ok) setBriefingBestLap(await resBest.json());
      } catch (err) {
        console.error('Error loading session detail:', err);
      } finally {
        setIsLoading(false);
      }
    };
    loadSession();
  }, [currentSessionId, reloadToken]);

  // 3. Load Primary Lap (Lap A)
  useEffect(() => {
    if (!currentSessionId || selectedLapNum === null) return;
    const loadLapA = async () => {
      try {
        const res = await fetch(`${API_BASE}/sessions/${currentSessionId}/laps/${selectedLapNum}`);
        if (!res.ok) return;
        const data: LapDetail = await res.json();
        setLapA(data);
      } catch (err) {
        console.error('Error loading lap A:', err);
      }
    };
    loadLapA();
  }, [currentSessionId, selectedLapNum, reloadToken]);

  // 4. Load Compare Lap (Lap B); both laps share the track reference axis, deltas are computed client-side
  useEffect(() => {
    if (!currentSessionId || compareLapNum === null || selectedLapNum === compareLapNum) {
      setLapB(null);
      return;
    }
    let cancelled = false;
    fetch(`${API_BASE}/sessions/${currentSessionId}/laps/${compareLapNum}`)
      .then((res) => (res.ok ? res.json() : null))
      .then((data: LapDetail | null) => { if (!cancelled) setLapB(data); })
      .catch((err) => console.error('Error loading compare lap:', err));
    return () => { cancelled = true; };
  }, [currentSessionId, selectedLapNum, compareLapNum, reloadToken]);

  const bestLapNum = currentSession?.best_lap_num ?? null;
  const handleSelectLap = useCallback((num: number) => {
    setSelectedLapNum(num);
    if (compareMode === 'best') setCompareLapNum(bestLapNum !== null && num !== bestLapNum ? bestLapNum : null);
  }, [compareMode, bestLapNum]);
  const handleSetCompare = useCallback((mode: CompareMode, lapNum?: number | null) => {
    setCompareMode(mode);
    if (mode === 'best') setCompareLapNum(bestLapNum !== null && selectedLapNum !== bestLapNum ? bestLapNum : null);
    else if (mode === 'none') setCompareLapNum(null);
    else setCompareLapNum(lapNum ?? null);
  }, [bestLapNum, selectedLapNum]);

  // Header height drives the sticky offset of the lap rail / strip
  const headerRef = useRef<HTMLElement | null>(null);
  useEffect(() => {
    const el = headerRef.current;
    if (!el) return;
    const apply = () => document.documentElement.style.setProperty('--header-h', `${el.offsetHeight}px`);
    apply();
    const ro = new ResizeObserver(apply);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // File Upload handler
  const handleFileUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;

    setIsUploading(true);
    const formData = new FormData();
    formData.append('file', file);

    try {
      const res = await fetch(`${API_BASE}/sessions/upload`, {
        method: 'POST',
        body: formData
      });
      if (!res.ok) throw new Error('Upload failed');
      const newSession: SessionSummary = await res.json();
      await fetchSessions();
      setCurrentSessionId(newSession.session_id);
    } catch (err) {
      alert(`上傳失敗: ${err}`);
    } finally {
      setIsUploading(false);
      event.target.value = '';
    }
  };

  return (
    <div className="min-h-screen flex flex-col bg-[#0b0f19] text-slate-100 select-none">
      {/* Top Navigation & Stint Summary Header - Fully Responsive with iPad Safe Area Protection */}
      <header ref={headerRef} className="bg-[#0f1422] border-b border-slate-800/80 safe-area-header px-3 sm:px-4 py-2 sm:py-2.5 flex flex-wrap items-center justify-between gap-y-2 gap-x-2.5 sm:gap-x-3 shrink-0 sticky top-0 z-header shadow-md">
        {/* Left: Branding & Session Selector */}
        <div className="flex items-center gap-2 sm:gap-3 order-1 shrink-0">
          <div className="flex items-center gap-2">
            <span className="p-1.5 rounded-lg bg-gradient-to-tr from-cyan-600 to-blue-500 text-white shadow-lg shadow-cyan-500/20 shrink-0">
              <Activity className="w-4.5 h-4.5 sm:w-5 sm:h-5" />
            </span>
            <div className="shrink-0">
              <h1 className="text-sm sm:text-base font-bold tracking-tight text-white flex items-center gap-1.5">
                KART TELEMETRY <span className="text-[10px] sm:text-xs px-1.5 py-0.2 rounded bg-cyan-500/20 text-cyan-300 font-mono">PRO</span>
              </h1>
              <p className="text-[10px] sm:text-xs text-slate-400">Pixel Watch 4 遙測分析系統</p>
            </div>
          </div>

          {/* Session Switcher Pill */}
          <div className="flex items-center gap-1 bg-slate-900/90 border border-slate-700/80 rounded-xl p-1 shadow-inner">
            <button
              onClick={handlePrevSession}
              disabled={currentSessionIndex <= 0}
              title="上一個 Stint (較新)"
              aria-label="上一個 Stint"
              className="p-1.5 touch:min-h-11 touch:min-w-11 flex items-center justify-center rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 disabled:opacity-30 disabled:hover:bg-transparent transition"
            >
              <ChevronLeft className="w-4 h-4" />
            </button>

            <button
              onClick={() => setIsSessionModalOpen(true)}
              className="flex items-center gap-2 px-2 sm:px-2.5 py-1 sm:py-1.5 touch:min-h-11 rounded-lg bg-[#131b2e] hover:bg-[#18233c] text-xs sm:text-sm transition border border-cyan-800/40 hover:border-cyan-600/70 group shadow-sm min-h-[36px]"
              title="點擊開啟紀錄管理庫 (支援搜尋、場地篩選、刪除與重新解算)"
            >
              <FolderOpen className="w-4 h-4 text-cyan-400 group-hover:scale-110 transition-transform shrink-0" />
              <div className="flex flex-col text-left">
                <div className="flex items-center gap-1.5">
                  <span className="text-xs sm:text-sm font-bold text-white tracking-tight truncate max-w-[100px] sm:max-w-[140px] xl:max-w-[170px]">
                    {currentSession?.track_name || '選擇紀錄'}
                  </span>
                  <span className="text-[10px] sm:text-xs px-1.5 py-0.2 rounded-full bg-slate-800 text-slate-300 font-mono border border-slate-700">
                    {sessions.length}
                  </span>
                </div>
                <span className="text-[10px] sm:text-xs text-slate-400 font-mono truncate max-w-[120px] sm:max-w-[160px]">
                  {currentSession ? `${currentSession.date.slice(5, 16)} · ${currentSession.total_laps}圈` : '點此開啟紀錄庫'}
                </span>
              </div>
              <span className="ml-1 text-[10px] sm:text-xs px-1.5 sm:px-2 py-0.5 rounded-md bg-cyan-950 text-cyan-300 font-semibold border border-cyan-800/60 group-hover:bg-cyan-900/60 transition hidden xs:inline-block">
                紀錄庫
              </span>
            </button>

            <button
              onClick={handleNextSession}
              disabled={currentSessionIndex >= sessions.length - 1}
              title="下一個 Stint (較舊)"
              aria-label="下一個 Stint"
              className="p-1.5 touch:min-h-11 touch:min-w-11 flex items-center justify-center rounded-lg text-slate-400 hover:text-white hover:bg-slate-800 disabled:opacity-30 disabled:hover:bg-transparent transition"
            >
              <ChevronRight className="w-4 h-4" />
            </button>
            {isLoading && <Loader2 className="w-3.5 h-3.5 text-cyan-400 animate-spin ml-0.5 mr-1" />}
          </div>
        </div>

        {/* Right Actions (Import / Refresh) - Pinned to order-2 on tablet/mobile so it stays top-right */}
        <div className="flex items-center gap-2 order-2 xl:order-3 ml-auto xl:ml-0 shrink-0">
          <div role="tablist" aria-label="檢視模式" className="flex items-center bg-slate-900/90 border border-slate-700/80 rounded-lg p-0.5">
            {([['briefing', '中場簡報'], ['telemetry', '詳細遙測']] as const).map(([mode, label]) => (
              <button
                key={mode}
                role="tab"
                aria-selected={viewMode === mode}
                onClick={() => setViewMode(mode)}
                className={`px-2.5 sm:px-3 py-1.5 min-h-[34px] touch:min-h-11 rounded-md text-xs sm:text-sm font-medium transition ${
                  viewMode === mode ? 'bg-cyan-600 text-white shadow' : 'text-slate-300 hover:text-white hover:bg-slate-800'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
          <label className="cursor-pointer flex items-center gap-1.5 px-2.5 sm:px-3.5 py-1.5 touch:min-h-11 touch:px-4 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-xs sm:text-sm font-medium transition shadow-md shadow-cyan-600/20 active:scale-95 min-h-[34px]">
            <Upload className="w-3.5 h-3.5" />
            <span className="hidden sm:inline">{isUploading ? '上傳中...' : '匯入 Stint (.kart)'}</span>
            <span className="sm:hidden">{isUploading ? '上傳中' : '匯入'}</span>
            <input type="file" accept=".kart,.json,.gz" onChange={handleFileUpload} className="hidden" disabled={isUploading} />
          </label>

          <button
            onClick={fetchSessions}
            title="重新整理資料"
            aria-label="重新整理"
            className="p-1.5 sm:p-2 touch:min-h-11 touch:min-w-11 flex items-center justify-center rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 hover:text-white transition active:scale-95 min-h-[34px]"
          >
            <RefreshCw className="w-3.5 h-3.5 sm:w-4 sm:h-4" />
          </button>
        </div>

        {/* Center / Stats Metrics - Line 2 on tablet/mobile, centered on desktop */}
        {currentSession && (
          <div className="w-full xl:w-auto order-3 xl:order-2 hidden xl:flex flex-wrap items-center gap-1.5 sm:gap-2 text-xs sm:text-sm font-mono">
            <div className="flex items-center gap-1.5 bg-slate-900/90 px-2 sm:px-2.5 py-1 rounded-lg border border-slate-800 text-[11px] sm:text-xs">
              <Navigation className="w-3 h-3 sm:w-3.5 sm:h-3.5 text-slate-400" />
              <span className="text-slate-300 font-sans truncate max-w-[130px] sm:max-w-none">
                {currentSession.track_name || '自訂賽道'}
              </span>
            </div>

            <div className="flex items-center gap-1.5 bg-purple-950/60 px-2 sm:px-2.5 py-1 rounded-lg border border-purple-800/60 text-purple-300 text-[11px] sm:text-xs">
              <Trophy className="w-3 h-3 sm:w-3.5 sm:h-3.5 text-purple-400" />
              <span>最佳: <b>{currentSession.best_lap_time_str || '-'}</b> {currentSession.best_lap_num ? `(L${currentSession.best_lap_num})` : ''}</span>
            </div>

            {currentSession.potential_time_gain_s && currentSession.potential_time_gain_s > 0 ? (
              <div className="flex items-center gap-1 bg-emerald-950/60 px-2 sm:px-2.5 py-1 rounded-lg border border-emerald-800/60 text-emerald-300 text-[11px] sm:text-xs">
                <span>⚡ 可推進: <b>-{currentSession.potential_time_gain_s.toFixed(3)}s</b></span>
              </div>
            ) : null}

            {currentSession.avg_hr && (
              <div className="flex items-center gap-1.5 bg-pink-950/50 px-2 sm:px-2.5 py-1 rounded-lg border border-pink-800/50 text-pink-300 text-[11px] sm:text-xs">
                <Heart className="w-3 h-3 sm:w-3.5 sm:h-3.5 text-pink-400" />
                <span>平均心率: <b>{currentSession.avg_hr}</b> bpm</span>
              </div>
            )}

            {currentSession.avg_skin_temp_c ? (
              <div className="flex items-center gap-1 bg-orange-950/50 px-2 py-1 rounded-lg border border-orange-800/50 text-orange-300 text-[11px] sm:text-xs">
                <span>🌡️ 表皮: <b>{currentSession.avg_skin_temp_c}°C</b></span>
              </div>
            ) : null}

            {currentSession.avg_pressure_hpa ? (
              <div className="hidden md:flex items-center gap-1 bg-sky-950/50 px-2 py-1 rounded-lg border border-sky-800/50 text-sky-300 text-[11px] sm:text-xs">
                <span>⛰️ 氣壓: <b>{currentSession.avg_pressure_hpa}</b> hPa</span>
              </div>
            ) : null}

            <div className="flex items-center gap-1 bg-cyan-950/50 px-2 py-1 rounded-lg border border-cyan-800/50 text-cyan-300 text-[11px] sm:text-xs">
              <span>📡 <b>{currentSession.captured_channels?.length || 12}</b> 感測通道</span>
            </div>

            <div className="flex items-center gap-1.5 bg-slate-900/90 px-2 sm:px-2.5 py-1 rounded-lg border border-slate-800 text-slate-300 text-[11px] sm:text-xs">
              <Layers className="w-3 h-3 sm:w-3.5 sm:h-3.5 text-slate-400" />
              <span>總圈數: <b>{currentSession.total_laps}</b></span>
            </div>
          </div>
        )}
      </header>

      {viewMode === 'briefing' && (
        <main className="flex-1 min-h-0 p-2 sm:p-3 overflow-y-auto safe-area-bottom pb-8">
          <BriefingPanel
            key={briefing?.session_id ?? 'none'}
            briefing={briefing}
            bestLap={briefingBestLap}
            isLoading={isLoading}
            onDataChanged={handleDataChanged}
            onOpenCorner={(lapNum, distance) => {
              handleSelectLap(lapNum);
              setScrubDistance(distance);
              setViewMode('telemetry');
            }}
          />
        </main>
      )}

      {viewMode === 'telemetry' && currentSession && (
        <main className="flex-1 p-2 sm:p-3 safe-area-bottom pb-8">
          <LapAnalysisView
            session={currentSession}
            lapA={lapA}
            lapB={lapB}
            selectedLapNum={selectedLapNum}
            compareLapNum={compareLapNum}
            compareMode={compareMode}
            onSelectLap={handleSelectLap}
            onSetCompare={handleSetCompare}
            scrubDistance={scrubDistance}
            onScrubDistance={setScrubDistance}
            onDataChanged={handleDataChanged}
          />
        </main>
      )}

      {/* Session Records Library Management Modal */}
      <SessionManagerModal
        isOpen={isSessionModalOpen}
        onClose={() => setIsSessionModalOpen(false)}
        sessions={sessions}
        currentSessionId={currentSessionId}
        onSelectSession={setCurrentSessionId}
        onRefreshSessions={fetchSessions}
        onUploadSession={handleFileUpload}
        isUploading={isUploading}
      />
    </div>
  );
};

export default App;
