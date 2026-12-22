import React, { useEffect, useMemo, useRef, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import type { LapDetail, SessionBriefing, SegmentStat } from '../types/telemetry';
import { TrackMap } from './TrackMap';
import { Flag, Target, Activity, History, Info, Crosshair } from 'lucide-react';

// Validated against the #0d121f card surface (dataviz validate_palette.js --mode dark: all checks pass)
const LAP_COLOR = '#0891b2';
const BEST_COLOR = '#8b5cf6';
const GRID_COLOR = '#1e293b';
const AXIS_TEXT = '#94a3b8';

interface BriefingPanelProps {
  briefing: SessionBriefing | null;
  bestLap: LapDetail | null;
  isLoading: boolean;
  onOpenCorner: (lapNum: number, distance: number) => void;
  onDataChanged?: () => void;
}

const fmtLap = (t?: number | null) => {
  if (t === null || t === undefined) return '-';
  const m = Math.floor(t / 60);
  const s = t - m * 60;
  return m > 0 ? `${m}:${s.toFixed(3).padStart(6, '0')}` : s.toFixed(3);
};

const signed = (v: number | null | undefined, digits = 2, unit = 's') =>
  v === null || v === undefined ? '-' : `${v > 0 ? '+' : ''}${v.toFixed(digits)}${unit}`;

const dirZh = (direction: string) => {
  const parts = direction.split('-').map((d) => (d === 'Left' ? '左' : '右'));
  return parts.length === 1 ? `${parts[0]}彎` : `${parts.join('')} S彎`;
};

const Tile: React.FC<{ label: string; value: string; sub?: React.ReactNode; icon: React.ReactNode; accent?: string }> = ({
  label, value, sub, icon, accent = 'text-white'
}) => (
  <div className="bg-slate-900/80 border border-slate-800 rounded-lg px-3 py-2.5 flex flex-col gap-1 min-w-0">
    <span className="text-[11px] text-slate-400 flex items-center gap-1.5">{icon}{label}</span>
    <span className={`text-xl sm:text-2xl font-semibold font-mono tracking-tight ${accent}`}>{value}</span>
    {sub && <span className="text-[11px] text-slate-400 font-mono truncate">{sub}</span>}
  </div>
);

const LapTrendChart: React.FC<{ briefing: SessionBriefing }> = ({ briefing }) => {
  const chartRef = useRef<any>(null);
  useEffect(() => {
    const onResize = () => chartRef.current?.getEchartsInstance?.().resize();
    window.addEventListener('resize', onResize);
    window.addEventListener('orientationchange', onResize);
    return () => {
      window.removeEventListener('resize', onResize);
      window.removeEventListener('orientationchange', onResize);
    };
  }, []);

  const option = useMemo(() => {
    const used = briefing.lap_trend.filter((p) => p.used);
    const best = briefing.best_lap_time ?? Math.min(...used.map((p) => p.lap_time));
    const theo = briefing.theoretical_best_s ?? best;
    const times = used.map((p) => p.lap_time);
    const yMin = Math.floor((Math.min(theo, ...times) - 0.2) * 2) / 2;
    const yMax = Math.ceil((Math.max(...times) + 0.2) * 2) / 2;
    return {
      animation: false,
      grid: { left: 44, right: 16, top: 22, bottom: 28 },
      tooltip: {
        trigger: 'axis',
        backgroundColor: '#0f172a',
        borderColor: '#334155',
        textStyle: { color: '#e2e8f0', fontSize: 12 },
        axisPointer: { type: 'line', lineStyle: { color: '#475569', width: 1 } },
        formatter: (params: any[]) => {
          const p = used[params[0].dataIndex];
          const hr = p.avg_hr ? `<br/>平均心率 ${Math.round(p.avg_hr)} bpm` : '';
          return `L${p.lap_num}　${fmtLap(p.lap_time)}<br/>比最佳 ${signed(p.lap_time - best, 3)}${hr}`;
        }
      },
      xAxis: {
        type: 'category',
        data: used.map((p) => `L${p.lap_num}`),
        axisLine: { lineStyle: { color: GRID_COLOR } },
        axisTick: { show: false },
        axisLabel: { color: AXIS_TEXT, fontSize: 11 }
      },
      yAxis: {
        type: 'value',
        min: yMin,
        max: yMax,
        splitLine: { lineStyle: { color: GRID_COLOR, width: 1 } },
        axisLabel: { color: AXIS_TEXT, fontSize: 11, formatter: (v: number) => v.toFixed(1) }
      },
      series: [
        {
          type: 'line',
          data: used.map((p) => ({
            value: p.lap_time,
            symbolSize: p.lap_num === briefing.best_lap_num ? 11 : 8,
            itemStyle: {
              color: p.lap_num === briefing.best_lap_num ? BEST_COLOR : LAP_COLOR,
              borderColor: '#0d121f',
              borderWidth: 2
            },
            label: p.lap_num === briefing.best_lap_num
              ? { show: true, position: 'bottom', color: '#e2e8f0', fontSize: 11, formatter: `最佳 ${fmtLap(p.lap_time)}` }
              : { show: false }
          })),
          lineStyle: { color: LAP_COLOR, width: 2, cap: 'round', join: 'round' },
          symbol: 'circle',
          markLine: briefing.theoretical_best_s
            ? {
                symbol: 'none',
                silent: true,
                lineStyle: { color: '#64748b', width: 1, type: 'solid' },
                label: { color: AXIS_TEXT, fontSize: 11, position: 'insideStartTop', formatter: `理論最佳 ${fmtLap(theo)}` },
                data: [{ yAxis: theo }]
              }
            : undefined
        }
      ]
    };
  }, [briefing]);

  return <ReactECharts ref={chartRef} option={option} style={{ height: 210, width: '100%' }} notMerge />;
};

const SegmentRow: React.FC<{ seg: SegmentStat; active: boolean; onClick: () => void; hasPrev: boolean }> = ({
  seg, active, onClick, hasPrev
}) => {
  const lossTone = seg.median_loss_s >= 0.3 ? 'text-rose-300' : seg.median_loss_s >= 0.15 ? 'text-amber-300' : 'text-emerald-300';
  return (
    <tr
      onClick={onClick}
      className={`cursor-pointer transition-colors ${active ? 'bg-cyan-950/60' : 'hover:bg-slate-800/50'}`}
    >
      <td className="py-2.5 pl-2 whitespace-nowrap">
        <span className="inline-flex items-center gap-1.5">
          <b className="text-white text-sm">{seg.corner_id}</b>
          <span className="text-[11px] text-slate-400">{dirZh(seg.direction)}</span>
        </span>
      </td>
      <td className="py-2.5 text-right whitespace-nowrap text-slate-200">
        {seg.best_time_s.toFixed(2)}<span className="text-[10px] text-slate-500 ml-1">L{seg.best_lap_num}</span>
      </td>
      <td className="py-2.5 text-right whitespace-nowrap text-slate-300">{seg.median_time_s.toFixed(2)}</td>
      <td className={`py-2.5 text-right whitespace-nowrap font-semibold ${lossTone}`}>{seg.median_loss_s.toFixed(2)}</td>
      <td className="py-2.5 text-right whitespace-nowrap text-slate-400">{seg.std_time_s.toFixed(2)}</td>
      <td className="py-2.5 text-right whitespace-nowrap text-slate-300">
        {seg.best.min_speed_kmh.toFixed(0)}<span className="text-slate-500"> / {seg.median.min_speed_kmh.toFixed(0)}</span>
      </td>
      <td className="py-2.5 text-right whitespace-nowrap text-slate-300">
        {seg.best.exit_speed_kmh.toFixed(0)}<span className="text-slate-500"> / {seg.median.exit_speed_kmh.toFixed(0)}</span>
      </td>
      {hasPrev && (
        <td className={`py-2.5 pr-2 text-right whitespace-nowrap ${
          (seg.prev_best_delta_s ?? 0) < 0 ? 'text-emerald-300' : 'text-slate-400'
        }`}>
          {signed(seg.prev_best_delta_s)}
        </td>
      )}
    </tr>
  );
};

export const BriefingPanel: React.FC<BriefingPanelProps> = ({ briefing, bestLap, isLoading, onOpenCorner, onDataChanged }) => {
  const [activeCorner, setActiveCorner] = useState<string | null>(null);
  const [scrub, setScrub] = useState<number | null>(null);

  // Map labels show the typical per-lap loss of each corner instead of the best lap's own loss
  const mapLap = useMemo(() => {
    if (!bestLap || !briefing) return bestLap;
    const loss = new Map(briefing.segments.map((s) => [s.corner_id, s.median_loss_s * 1000]));
    return {
      ...bestLap,
      corners: (bestLap.corners || []).map((c) => ({ ...c, time_loss_ms: loss.get(c.corner_id) ?? c.time_loss_ms }))
    };
  }, [bestLap, briefing]);

  if (!briefing) {
    return (
      <div className="bg-[#0d121f] rounded-xl border border-slate-800/80 p-6 text-sm text-slate-400 flex items-center gap-2">
        <Info className="w-4 h-4 text-slate-500" />
        {isLoading ? '載入中…' : '這個紀錄沒有分段分析：需要在有起終點線的賽道上，至少跑完一圈有效圈。'}
      </div>
    );
  }

  const focusCorner = (cornerId: string) => {
    const seg = briefing.segments.find((s) => s.corner_id === cornerId);
    if (!seg) return;
    setActiveCorner(cornerId);
    setScrub(seg.s_apex_m);
  };

  const prev = briefing.previous_session;
  const excluded = Object.entries(briefing.laps_excluded);

  return (
    <div className="flex flex-col gap-3">
      {/* KPI tiles */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-2">
        <Tile
          label="本節最佳圈"
          value={fmtLap(briefing.best_lap_time)}
          sub={`L${briefing.best_lap_num ?? '-'} · 使用 ${briefing.laps_used.length} 圈分析`}
          icon={<Flag className="w-3.5 h-3.5 text-violet-400" />}
        />
        <Tile
          label="理論最佳（各段最佳加總）"
          value={fmtLap(briefing.theoretical_best_s)}
          sub={briefing.gap_to_theoretical_s !== null && briefing.gap_to_theoretical_s !== undefined
            ? `還有 ${briefing.gap_to_theoretical_s.toFixed(2)}s 是你跑出來過的` : undefined}
          icon={<Target className="w-3.5 h-3.5 text-emerald-400" />}
        />
        <Tile
          label="穩定度"
          value={briefing.consistency_score !== null && briefing.consistency_score !== undefined ? `${briefing.consistency_score.toFixed(0)}` : '-'}
          sub={briefing.lap_time_std_s ? `圈速標準差 ${briefing.lap_time_std_s.toFixed(2)}s` : undefined}
          icon={<Activity className="w-3.5 h-3.5 text-cyan-400" />}
        />
        <Tile
          label={prev ? `vs 上一節 (${prev.date.slice(5, 16)})` : 'vs 上一節'}
          value={prev ? signed(prev.best_delta_s, 3) : '—'}
          sub={prev ? `理論最佳 ${signed(prev.theoretical_delta_s, 3)}` : '同賽道沒有更早的紀錄'}
          icon={<History className="w-3.5 h-3.5 text-slate-400" />}
          accent={prev && (prev.best_delta_s ?? 0) < 0 ? 'text-emerald-300' : 'text-white'}
        />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
        {/* Focus list */}
        <div className="lg:col-span-5 bg-[#0d121f] rounded-xl border border-slate-800/80 p-3 flex flex-col gap-2">
          <h2 className="text-sm font-semibold text-slate-100">下一節先改這幾個彎</h2>
          <p className="text-[11px] text-slate-400 -mt-1">依「平常每圈比你自己的最佳段慢多少」排序，點卡片在地圖上定位</p>
          {briefing.focus.length === 0 && (
            <p className="text-sm text-slate-300">各段都很接近你自己的最佳，重點放在維持節奏。</p>
          )}
          {briefing.focus.map((f, i) => (
            <button
              key={f.corner_id}
              onClick={() => focusCorner(f.corner_id)}
              className={`text-left rounded-lg border px-3 py-2.5 transition-colors min-h-11 ${
                activeCorner === f.corner_id ? 'border-cyan-600/80 bg-cyan-950/40' : 'border-slate-800 bg-slate-900/70 hover:border-slate-600'
              }`}
            >
              <div className="flex items-start justify-between gap-2">
                <span className="text-sm text-white font-semibold">
                  <span className="text-slate-400 font-mono mr-1.5">{i + 1}</span>{f.headline}
                </span>
              </div>
              <ul className="mt-1.5 space-y-0.5 text-[12px] text-slate-300 list-disc pl-4">
                {f.details.map((d, j) => <li key={j}>{d}</li>)}
              </ul>
              <div className="mt-1.5 text-[12px] text-emerald-300/90">{f.target}</div>
            </button>
          ))}
          {briefing.trend_notes.length > 0 && (
            <div className="mt-1 pt-2 border-t border-slate-800/80 text-[12px] text-slate-300 space-y-1">
              {briefing.trend_notes.map((n, i) => <p key={i}>{n}</p>)}
            </div>
          )}
        </div>

        {/* Map */}
        <div className="lg:col-span-7 h-[380px] sm:h-[440px] lg:h-auto lg:min-h-[440px]">
          <TrackMap lap={mapLap} currentDistance={scrub} onScrubDistance={setScrub} trackId={briefing.track_id} onDataChanged={onDataChanged} />
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-3">
        {/* Segment table */}
        <div className="lg:col-span-7 bg-[#0d121f] rounded-xl border border-slate-800/80 p-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2 mb-1.5">
            <h2 className="text-sm font-semibold text-slate-100">逐彎分段（煞車點 → 下一個煞車點）</h2>
            <span className="text-[11px] text-slate-500">時間單位 秒 · 速度 km/h（最佳那次 / 平常）</span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-xs font-mono border-collapse min-w-[560px]">
              <thead>
                <tr className="text-slate-400 border-b border-slate-800 text-[11px]">
                  <th className="py-2 pl-2 text-left font-normal">彎</th>
                  <th className="py-2 text-right font-normal">最佳段</th>
                  <th className="py-2 text-right font-normal">平常</th>
                  <th className="py-2 text-right font-normal">每圈損失</th>
                  <th className="py-2 text-right font-normal">標準差</th>
                  <th className="py-2 text-right font-normal">最低速</th>
                  <th className="py-2 text-right font-normal">出彎</th>
                  {prev && <th className="py-2 pr-2 text-right font-normal">vs 上節最佳</th>}
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/50">
                {briefing.segments.map((seg) => (
                  <SegmentRow
                    key={seg.corner_id}
                    seg={seg}
                    active={activeCorner === seg.corner_id}
                    onClick={() => focusCorner(seg.corner_id)}
                    hasPrev={!!prev}
                  />
                ))}
              </tbody>
            </table>
          </div>
          {activeCorner && (() => {
            const seg = briefing.segments.find((s) => s.corner_id === activeCorner);
            if (!seg) return null;
            return (
              <div className="mt-2 flex flex-wrap items-center justify-between gap-2 rounded-lg bg-slate-900/80 border border-slate-800 px-3 py-2">
                <span className="text-[12px] text-slate-300">{seg.corner_id}：{seg.tip}</span>
                <button
                  onClick={() => onOpenCorner(seg.best_lap_num, seg.s_apex_m)}
                  className="inline-flex items-center gap-1.5 text-[12px] px-2.5 py-1.5 min-h-11 rounded-md bg-cyan-700 hover:bg-cyan-600 text-white"
                >
                  <Crosshair className="w-3.5 h-3.5" />看 L{seg.best_lap_num} 遙測
                </button>
              </div>
            );
          })()}
        </div>

        {/* Lap trend */}
        <div className="lg:col-span-5 bg-[#0d121f] rounded-xl border border-slate-800/80 p-3 flex flex-col">
          <h2 className="text-sm font-semibold text-slate-100">本節圈速走勢</h2>
          <p className="text-[11px] text-slate-400">只畫分析用的圈；紫色為最佳圈，橫線為理論最佳</p>
          <LapTrendChart briefing={briefing} />
          {excluded.length > 0 && (
            <p className="text-[11px] text-slate-500 mt-1">
              未納入：{excluded.map(([lap, why]) => `L${lap} ${why}`).join('、')}
            </p>
          )}
        </div>
      </div>

      <p className="text-[11px] text-slate-500 flex items-start gap-1.5 px-1">
        <Info className="w-3.5 h-3.5 mt-0.5 shrink-0" />{briefing.precision_note}
      </p>
    </div>
  );
};
