import React, { useState, useMemo, useEffect } from 'react';
import type { SessionSummary } from '../types/telemetry';
import {
  X,
  Search,
  Trophy,
  Heart,
  Navigation,
  Layers,
  Zap,
  Trash2,
  RefreshCw,
  Download,
  CheckCircle2,
  FolderOpen,
  Upload,
  Calendar,
  Smartphone
} from 'lucide-react';

interface SessionManagerModalProps {
  isOpen: boolean;
  onClose: () => void;
  sessions: SessionSummary[];
  currentSessionId: string | null;
  onSelectSession: (sessionId: string) => void;
  onRefreshSessions: () => Promise<void>;
  onUploadSession: (e: React.ChangeEvent<HTMLInputElement>) => Promise<void>;
  isUploading: boolean;
}

export const SessionManagerModal: React.FC<SessionManagerModalProps> = ({
  isOpen,
  onClose,
  sessions,
  currentSessionId,
  onSelectSession,
  onRefreshSessions,
  onUploadSession,
  isUploading
}) => {
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedTrackFilter, setSelectedTrackFilter] = useState<string>('ALL');
  const [sortBy, setSortBy] = useState<'date-desc' | 'date-asc' | 'best-lap' | 'laps-desc'>('date-desc');
  const [reprocessingId, setReprocessingId] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deleteConfirmId, setDeleteConfirmId] = useState<string | null>(null);

  // Extract all unique track names for filtering chips
  const trackOptions = useMemo(() => {
    const tracks = new Set<string>();
    sessions.forEach(s => {
      if (s.track_name) tracks.add(s.track_name);
    });
    return Array.from(tracks);
  }, [sessions]);

  // Filter & sort sessions
  const filteredSessions = useMemo(() => {
    let result = [...sessions];

    // 1. Track filter
    if (selectedTrackFilter !== 'ALL') {
      result = result.filter(s => s.track_name === selectedTrackFilter);
    }

    // 2. Search query filter
    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase();
      result = result.filter(s =>
        s.name.toLowerCase().includes(q) ||
        (s.track_name && s.track_name.toLowerCase().includes(q)) ||
        s.date.toLowerCase().includes(q) ||
        s.device.toLowerCase().includes(q) ||
        s.session_id.toLowerCase().includes(q)
      );
    }

    // 3. Sorting
    result.sort((a, b) => {
      if (sortBy === 'date-desc') {
        return b.date.localeCompare(a.date);
      }
      if (sortBy === 'date-asc') {
        return a.date.localeCompare(b.date);
      }
      if (sortBy === 'best-lap') {
        const lapA = a.best_lap_time ?? 999999;
        const lapB = b.best_lap_time ?? 999999;
        return lapA - lapB;
      }
      if (sortBy === 'laps-desc') {
        return b.total_laps - a.total_laps;
      }
      return 0;
    });

    return result;
  }, [sessions, selectedTrackFilter, searchQuery, sortBy]);

  // Reprocess session action
  const handleReprocess = async (sessionId: string, e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      setReprocessingId(sessionId);
      const res = await fetch(`/api/v1/sessions/${sessionId}/reprocess`, { method: 'POST' });
      if (!res.ok) throw new Error('Reprocess failed');
      await onRefreshSessions();
    } catch (err) {
      alert(`重新解算失敗: ${err}`);
    } finally {
      setReprocessingId(null);
    }
  };

  // Delete session action
  const handleDelete = async (sessionId: string, e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      setDeletingId(sessionId);
      const res = await fetch(`/api/v1/sessions/${sessionId}`, { method: 'DELETE' });
      if (!res.ok) throw new Error('Delete failed');
      await onRefreshSessions();
      if (currentSessionId === sessionId) {
        const remaining = sessions.filter(s => s.session_id !== sessionId);
        if (remaining.length > 0) {
          onSelectSession(remaining[0].session_id);
        }
      }
      setDeleteConfirmId(null);
    } catch (err) {
      alert(`刪除失敗: ${err}`);
    } finally {
      setDeletingId(null);
    }
  };

  // Lock body scroll when modal is open
  useEffect(() => {
    if (!isOpen) return;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    return () => {
      document.body.style.overflow = prevOverflow;
    };
  }, [isOpen]);

  // Close on Escape key
  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        onClose();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-modal flex items-center justify-center safe-area-modal bg-black/80 backdrop-blur-sm animate-in fade-in duration-200">
      <div className="bg-[#0f1422] border border-slate-800 rounded-2xl w-full max-w-5xl max-h-[88vh] flex flex-col shadow-2xl overflow-hidden">
        {/* Header */}
        <div className="px-6 py-4 border-b border-slate-800 flex items-center justify-between bg-[#13192b]">
          <div className="flex items-center gap-3">
            <span className="p-2 rounded-xl bg-cyan-950 text-cyan-400 border border-cyan-800/60 shadow-lg shadow-cyan-950/50">
              <FolderOpen className="w-5 h-5" />
            </span>
            <div>
              <div className="flex items-center gap-2">
                <h2 className="text-lg font-bold text-white tracking-tight">賽事遙測紀錄庫</h2>
                <span className="text-xs px-2 py-0.5 rounded-full bg-slate-800 text-slate-300 font-mono border border-slate-700">
                  共 {sessions.length} 筆紀錄
                </span>
              </div>
              <p className="text-xs text-slate-400 mt-0.5">檢視、搜尋、比較與管理歷史 Stint 遙測數據</p>
            </div>
          </div>

          <div className="flex items-center gap-3">
            {/* Import Button inside Modal */}
            <label className="cursor-pointer flex items-center gap-1.5 px-3 py-1.5 touch:min-h-11 touch:px-4 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-xs font-medium transition shadow-md shadow-cyan-600/20">
              <Upload className="w-3.5 h-3.5" />
              <span>{isUploading ? '匯入中...' : '匯入 Stint (.kart)'}</span>
              <input type="file" accept=".kart,.json,.gz" onChange={onUploadSession} className="hidden" disabled={isUploading} />
            </label>

            <button
              onClick={onClose}
              className="p-1.5 touch:min-h-11 touch:min-w-11 rounded-lg bg-slate-800/80 hover:bg-slate-700 text-slate-400 hover:text-white transition flex items-center justify-center"
              title="關閉"
              aria-label="關閉"
            >
              <X className="w-5 h-5" />
            </button>
          </div>
        </div>

        {/* Search & Filter Toolbar */}
        <div className="px-6 py-3 border-b border-slate-800/80 bg-[#0d121f] flex flex-wrap items-center justify-between gap-3">
          {/* Search Input */}
          <div className="relative flex-1 min-w-[240px] max-w-md">
            <Search className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-slate-500" />
            <input
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="搜尋紀錄日期、賽道名稱、設備或 Stint ID..."
              className="w-full pl-9 pr-8 py-1.5 touch:py-2.5 bg-slate-900 border border-slate-700/80 rounded-lg text-xs text-slate-200 placeholder-slate-500 focus:outline-none focus:ring-1 focus:ring-cyan-500"
            />
            {searchQuery && (
              <button
                onClick={() => setSearchQuery('')}
                className="absolute right-1 top-1/2 -translate-y-1/2 touch:w-11 touch:h-11 flex items-center justify-center text-slate-500 hover:text-slate-300"
                aria-label="清除搜尋"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            )}
          </div>

          {/* Sort By Select */}
          <div className="flex items-center gap-2 text-xs text-slate-400">
            <span>排序方式:</span>
            <select
              value={sortBy}
              onChange={(e) => setSortBy(e.target.value as any)}
              className="bg-slate-900 border border-slate-700/80 rounded-lg px-2.5 py-1 touch:py-2 text-slate-200 text-xs focus:outline-none focus:ring-1 focus:ring-cyan-500"
            >
              <option value="date-desc">日期 (最新優先)</option>
              <option value="date-asc">日期 (最舊優先)</option>
              <option value="best-lap">最佳單圈 (最快優先)</option>
              <option value="laps-desc">圈數 (最多優先)</option>
            </select>
          </div>
        </div>

        {/* Track Filter Chips */}
        <div className="px-6 py-2 border-b border-slate-800/60 bg-[#0b0f19] flex items-center gap-1.5 overflow-x-auto text-xs scrollbar-none">
          <span className="text-slate-500 text-[11px] mr-1 shrink-0">場地篩選:</span>
          <button
            onClick={() => setSelectedTrackFilter('ALL')}
            className={`px-2.5 py-1 touch:min-h-11 touch:px-3.5 rounded-full text-xs transition shrink-0 flex items-center justify-center ${
              selectedTrackFilter === 'ALL'
                ? 'bg-cyan-900/60 text-cyan-300 border border-cyan-700 font-semibold shadow-sm'
                : 'bg-slate-900 text-slate-400 border border-slate-800 hover:border-slate-700 hover:text-slate-300'
            }`}
          >
            全部場地 ({sessions.length})
          </button>
          {trackOptions.map((trk) => {
            const count = sessions.filter(s => s.track_name === trk).length;
            const isSelected = selectedTrackFilter === trk;
            return (
              <button
                key={trk}
                onClick={() => setSelectedTrackFilter(trk)}
                className={`px-2.5 py-1 touch:min-h-11 touch:px-3.5 rounded-full text-xs transition shrink-0 flex items-center gap-1 justify-center ${
                  isSelected
                    ? 'bg-cyan-900/60 text-cyan-300 border border-cyan-700 font-semibold shadow-sm'
                    : 'bg-slate-900 text-slate-400 border border-slate-800 hover:border-slate-700 hover:text-slate-300'
                }`}
              >
                <span>{trk}</span>
                <span className="text-[10px] px-1 rounded-full bg-slate-800/80 text-slate-400">{count}</span>
              </button>
            );
          })}
        </div>

        {/* Sessions List */}
        <div className="flex-1 overflow-y-auto p-4 md:p-6 bg-[#0b0f19] space-y-3">
          {filteredSessions.length === 0 ? (
            <div className="py-16 text-center text-slate-500 flex flex-col items-center justify-center">
              <FolderOpen className="w-12 h-12 text-slate-700 mb-3" />
              <p className="text-sm text-slate-400 font-medium">找不到符合條件的賽事紀錄</p>
              <p className="text-xs text-slate-600 mt-1">請嘗試變更搜尋關鍵字或清除篩選條件</p>
            </div>
          ) : (
            filteredSessions.map((s) => {
              const isCurrent = s.session_id === currentSessionId;
              const isStationary = s.track_name?.includes('靜態') || (s.best_lap_time === null && s.total_laps <= 1);
              const isConfirmingDelete = deleteConfirmId === s.session_id;

              return (
                <div
                  key={s.session_id}
                  onClick={() => {
                    onSelectSession(s.session_id);
                    onClose();
                  }}
                  className={`group relative p-4 rounded-xl border transition-all cursor-pointer ${
                    isCurrent
                      ? 'bg-[#131b2e] border-cyan-500/70 shadow-lg shadow-cyan-950/40 ring-1 ring-cyan-500/50'
                      : 'bg-[#0f1422] border-slate-800 hover:border-slate-700 hover:bg-[#121829]'
                  }`}
                >
                  <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
                    {/* Left: Track, Date, Title */}
                    <div className="flex-1 min-w-0">
                      <div className="flex flex-wrap items-center gap-2 mb-1.5">
                        {/* Track Badge */}
                        <span className={`inline-flex items-center gap-1 px-2.5 py-0.5 rounded-full text-xs font-medium border ${
                          isStationary
                            ? 'bg-amber-950/70 text-amber-300 border-amber-800/50'
                            : 'bg-cyan-950/70 text-cyan-300 border-cyan-800/50'
                        }`}>
                          <Navigation className="w-3 h-3" />
                          {s.track_name || '自訂賽道'}
                        </span>

                        {/* Date Tag */}
                        <span className="inline-flex items-center gap-1 text-xs text-slate-400 font-mono">
                          <Calendar className="w-3 h-3 text-slate-500" />
                          {s.date}
                        </span>

                        {/* Device Badge */}
                        <span className="inline-flex items-center gap-1 text-[11px] text-slate-500 font-sans">
                          <Smartphone className="w-3 h-3" />
                          {s.device}
                        </span>

                        {/* Current Loaded Pill */}
                        {isCurrent && (
                          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full text-[11px] bg-emerald-950 text-emerald-400 border border-emerald-800/60 font-medium">
                            <CheckCircle2 className="w-3 h-3" />
                            目前載入中
                          </span>
                        )}
                      </div>

                      {/* Stint ID & Name */}
                      <h3 className="text-sm font-semibold text-white tracking-tight flex items-center gap-2">
                        <span>{s.name}</span>
                        <span className="text-[10px] font-mono text-slate-500 bg-slate-900 px-1.5 py-0.2 rounded border border-slate-800">
                          {s.session_id}
                        </span>
                      </h3>
                    </div>

                    {/* Middle: Metrics Highlights */}
                    <div className="flex flex-wrap items-center gap-4 text-xs font-mono shrink-0">
                      {/* Best Lap */}
                      {s.best_lap_time_str ? (
                        <div className="flex flex-col items-start md:items-end">
                          <span className="text-[10px] text-slate-500 font-sans flex items-center gap-1">
                            <Trophy className="w-3 h-3 text-purple-400" /> 最佳單圈
                          </span>
                          <span className="text-sm font-bold text-purple-300">
                            {s.best_lap_time_str}
                            {s.best_lap_num ? <span className="text-[10px] text-purple-400 font-normal ml-1">(L{s.best_lap_num})</span> : null}
                          </span>
                        </div>
                      ) : null}

                      {/* Theoretical Best */}
                      {s.optimal_lap_time_str ? (
                        <div className="flex flex-col items-start md:items-end hidden sm:flex">
                          <span className="text-[10px] text-slate-500 font-sans flex items-center gap-1">
                            <Zap className="w-3 h-3 text-indigo-400" /> 理論最佳
                          </span>
                          <span className="text-xs text-indigo-300 font-semibold">
                            {s.optimal_lap_time_str}
                          </span>
                        </div>
                      ) : null}

                      {/* Laps count */}
                      <div className="flex flex-col items-start md:items-end">
                        <span className="text-[10px] text-slate-500 font-sans flex items-center gap-1">
                          <Layers className="w-3 h-3 text-blue-400" /> 總圈數
                        </span>
                        <span className="text-xs text-slate-200 font-semibold">
                          {s.total_laps} 圈
                          {s.valid_laps > 0 ? <span className="text-[10px] text-slate-500 ml-1">({s.valid_laps} 有效)</span> : null}
                        </span>
                      </div>

                      {/* Avg HR */}
                      {s.avg_hr ? (
                        <div className="flex flex-col items-start md:items-end hidden sm:flex">
                          <span className="text-[10px] text-slate-500 font-sans flex items-center gap-1">
                            <Heart className="w-3 h-3 text-pink-400" /> 平均心率
                          </span>
                          <span className="text-xs text-pink-300 font-semibold">
                            {s.avg_hr} <span className="text-[10px] text-slate-500">bpm</span>
                          </span>
                        </div>
                      ) : null}
                    </div>

                    {/* Right: Actions */}
                    <div className="flex items-center gap-1.5 pt-2 md:pt-0 border-t md:border-t-0 border-slate-800/80 shrink-0" onClick={(e) => e.stopPropagation()}>
                      {/* Reprocess Button */}
                      <button
                        title="以最新頂級融合演算法重新解算此 Stint"
                        aria-label="重新解算此 Stint"
                        disabled={reprocessingId === s.session_id}
                        onClick={(e) => handleReprocess(s.session_id, e)}
                        className="p-1.5 touch:min-h-11 touch:min-w-11 rounded-lg bg-slate-800/80 hover:bg-slate-700 text-slate-300 hover:text-white transition disabled:opacity-50 flex items-center justify-center"
                      >
                        <RefreshCw className={`w-3.5 h-3.5 ${reprocessingId === s.session_id ? 'animate-spin text-cyan-400' : ''}`} />
                      </button>

                      {/* Export Button */}
                      <a
                        href={`/api/v1/sessions/${s.session_id}/export`}
                        download
                        title="下載原始備份檔 (.kart)"
                        aria-label="下載原始備份檔"
                        className="p-1.5 touch:min-h-11 touch:min-w-11 rounded-lg bg-slate-800/80 hover:bg-slate-700 text-slate-300 hover:text-white transition flex items-center justify-center"
                      >
                        <Download className="w-3.5 h-3.5" />
                      </a>

                      {/* Delete with Confirmation */}
                      {isConfirmingDelete ? (
                        <div className="flex items-center gap-1 bg-red-950/90 border border-red-800/80 rounded-lg p-1 text-xs animate-in fade-in">
                          <span className="text-[10px] text-red-200 px-1">確定刪除?</span>
                          <button
                            onClick={(e) => handleDelete(s.session_id, e)}
                            disabled={deletingId === s.session_id}
                            className="px-2 py-1 touch:min-h-11 touch:px-3 rounded bg-red-600 hover:bg-red-500 text-white font-bold text-[10px] transition flex items-center justify-center"
                          >
                            是
                          </button>
                          <button
                            onClick={() => setDeleteConfirmId(null)}
                            className="px-2 py-1 touch:min-h-11 touch:px-3 rounded bg-slate-800 hover:bg-slate-700 text-slate-300 text-[10px] transition flex items-center justify-center"
                          >
                            否
                          </button>
                        </div>
                      ) : (
                        <button
                          title="刪除紀錄"
                          aria-label="刪除紀錄"
                          onClick={() => setDeleteConfirmId(s.session_id)}
                          className="p-1.5 touch:min-h-11 touch:min-w-11 rounded-lg bg-slate-800/80 hover:bg-red-900/60 text-slate-400 hover:text-red-300 transition flex items-center justify-center"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      )}

                      {/* Select / Load Button */}
                      <button
                        onClick={() => {
                          onSelectSession(s.session_id);
                          onClose();
                        }}
                        className={`ml-1 px-3 py-1.5 touch:min-h-11 touch:px-4 rounded-lg text-xs font-semibold transition flex items-center justify-center ${
                          isCurrent
                            ? 'bg-cyan-500/20 text-cyan-300 border border-cyan-500/40'
                            : 'bg-cyan-600 hover:bg-cyan-500 text-white shadow-sm'
                        }`}
                      >
                        {isCurrent ? '分析中' : '載入分析'}
                      </button>
                    </div>
                  </div>
                </div>
              );
            })
          )}
        </div>

        {/* Footer info */}
        <div className="px-6 py-2.5 border-t border-slate-800 bg-[#0f1422] flex items-center justify-between text-xs text-slate-500">
          <span>點選任一紀錄即可即時切換分析。重新解算將套用最新 ES-EKF 與抓地極限演算法。</span>
          <button
            onClick={onClose}
            className="px-3 py-1 touch:min-h-11 touch:px-4 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs transition flex items-center justify-center"
          >
            關閉
          </button>
        </div>
      </div>
    </div>
  );
};
