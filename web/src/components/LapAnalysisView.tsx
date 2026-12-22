import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import ReactECharts from 'echarts-for-react';
import * as echarts from 'echarts';
import type { CornerMetrics, LapDetail, LapSummary, SessionSummary } from '../types/telemetry';
import { TrackMap } from './TrackMap';
import { GGDiagram } from './GGDiagram';
import { ChevronLeft, ChevronRight, ZoomOut } from 'lucide-react';

// A/B roles, validated on the #0d121f surface (dataviz validate_palette.js --mode dark: all checks pass)
export const COLOR_A = '#0891b2';
export const COLOR_B = '#8b5cf6';
const GRID = '#1e293b';
const AXIS_TEXT = '#94a3b8';
const CHART_GROUP = 'lap-analysis';
const LINE_NOISE_M = 1.5;

export type CompareMode = 'best' | 'manual' | 'none';

const readPref = <T,>(key: string, fallback: T): T => {
  try {
    const v = localStorage.getItem(key);
    return v === null ? fallback : (JSON.parse(v) as T);
  } catch {
    return fallback;
  }
};
const writePref = (key: string, value: unknown) => {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* private mode / storage blocked: preference just isn't remembered */
  }
};

const lapLabel = (l: LapSummary) => (l.is_out_lap ? 'Out' : l.is_in_lap ? 'In' : `L${l.lap_num}`);
const signed = (v: number | null | undefined, digits = 2, unit = 's') =>
  v === null || v === undefined || Number.isNaN(v) ? '-' : `${v > 0 ? '+' : ''}${v.toFixed(digits)}${unit}`;

const interp = (x: number, xs: number[], ys: number[]) => {
  if (!xs.length) return NaN;
  if (x <= xs[0]) return ys[0];
  if (x >= xs[xs.length - 1]) return ys[ys.length - 1];
  let lo = 0;
  let hi = xs.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (xs[mid] <= x) lo = mid; else hi = mid;
  }
  const t = (x - xs[lo]) / (xs[hi] - xs[lo] || 1);
  return ys[lo] + t * (ys[hi] - ys[lo]);
};

/* ------------------------------------------------------------------ */
/* Lap rail                                                            */
/* ------------------------------------------------------------------ */

interface LapRailProps {
  session: SessionSummary;
  selectedLapNum: number;
  compareLapNum: number | null;
  onSelectLap: (n: number) => void;
  onToggleCompare: (n: number) => void;
}

const LapRail: React.FC<LapRailProps> = ({ session, selectedLapNum, compareLapNum, onSelectLap, onToggleCompare }) => {
  const [validOnly, setValidOnly] = useState<boolean>(() => readPref('kt.validOnly', true));
  const listRef = useRef<HTMLDivElement | null>(null);
  // Keep the A lap visible in the rail / strip (e.g. after stepping with the arrows)
  useEffect(() => {
    const list = listRef.current;
    const el = list?.querySelector<HTMLElement>(`[data-lap="${selectedLapNum}"]`);
    if (!list || !el) return;
    if (list.scrollWidth > list.clientWidth) {
      list.scrollTo({ left: el.offsetLeft - (list.clientWidth - el.offsetWidth) / 2 });
    } else if (list.scrollHeight > list.clientHeight) {
      list.scrollTo({ top: el.offsetTop - (list.clientHeight - el.offsetHeight) / 2 });
    }
  }, [selectedLapNum]);
  const laps = session.laps.filter((l) => !validOnly || (l.is_valid && !l.is_out_lap && !l.is_in_lap));
  const best = session.best_lap_time ?? null;
  const maxGap = Math.max(0.5, ...laps.filter((l) => l.is_valid && best).map((l) => l.lap_time - (best ?? 0)));

  return (
    <div className="bg-[#0d121f] rounded-xl border border-slate-800/80 p-2 flex flex-col gap-2 min-h-0 lg:h-full">
      <div className="flex items-center justify-between gap-2 px-1">
        <span className="text-xs font-semibold text-slate-200">選擇圈</span>
        <button
          onClick={() => { setValidOnly((v) => { writePref('kt.validOnly', !v); return !v; }); }}
          aria-pressed={validOnly}
          className={`text-[11px] px-2 h-8 rounded-md border ${validOnly ? 'border-cyan-700 bg-cyan-950/60 text-cyan-200' : 'border-slate-700 text-slate-400'}`}
        >
          只看有效圈
        </button>
      </div>
      <div ref={listRef} className="relative flex lg:flex-col gap-1.5 overflow-x-auto lg:overflow-x-visible lg:overflow-y-auto min-h-0 pb-1 lg:pb-0 lg:pr-0.5">
        {laps.map((l) => {
          const isA = l.lap_num === selectedLapNum;
          const isB = l.lap_num === compareLapNum;
          const isBest = l.lap_num === session.best_lap_num;
          const gap = best !== null && l.is_valid ? l.lap_time - best : null;
          return (
            <div
              key={l.lap_num}
              data-lap={l.lap_num}
              className={`shrink-0 min-w-[150px] lg:min-w-0 flex items-stretch rounded-lg border transition-colors ${
                isA ? 'border-cyan-600 bg-cyan-950/50' : isB ? 'border-violet-600/80 bg-violet-950/40' : 'border-slate-800 bg-slate-900/60'
              }`}
            >
              <button onClick={() => onSelectLap(l.lap_num)} className="flex-1 text-left px-2.5 py-2 min-h-11">
                <div className="flex items-center gap-1.5">
                  {isA && <span className="text-[10px] font-bold px-1 rounded bg-cyan-600 text-white">A</span>}
                  {isB && <span className="text-[10px] font-bold px-1 rounded bg-violet-600 text-white">B</span>}
                  <span className="text-xs text-slate-300 font-mono">{lapLabel(l)}</span>
                  {isBest && <span className="text-[10px] text-violet-300">最佳</span>}
                </div>
                <div className={`font-mono text-sm ${l.is_valid ? 'text-white' : 'text-slate-500 line-through'}`}>{l.lap_time_str}</div>
                {gap !== null && (
                  <div className="flex items-center gap-1.5 mt-0.5">
                    <div className="h-1 flex-1 rounded-full bg-slate-800 overflow-hidden">
                      <div className="h-full rounded-full bg-slate-500" style={{ width: `${Math.min(100, (gap / maxGap) * 100)}%` }} />
                    </div>
                    <span className="text-[10px] font-mono text-slate-400 w-12 text-right">{gap === 0 ? '—' : signed(gap)}</span>
                  </div>
                )}
              </button>
              {!isA && (
                <button
                  onClick={() => onToggleCompare(l.lap_num)}
                  aria-label={isB ? `取消以 ${lapLabel(l)} 對比` : `以 ${lapLabel(l)} 作為對比 B`}
                  className={`w-11 shrink-0 rounded-r-lg border-l text-xs font-bold ${
                    isB ? 'border-violet-700 bg-violet-600 text-white' : 'border-slate-800 text-slate-400 hover:text-white hover:bg-slate-800'
                  }`}
                >
                  B
                </button>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Corner A/B table                                                    */
/* ------------------------------------------------------------------ */

const CornerCompareTable: React.FC<{
  lapA: LapDetail;
  lapB: LapDetail | null;
  activeCorner: string | null;
  onPickCorner: (c: CornerMetrics) => void;
}> = ({ lapA, lapB, activeCorner, onPickCorner }) => {
  const byId = new Map((lapB?.corners || []).map((c) => [c.corner_id, c]));
  const rows = lapA.corners || [];
  if (!rows.length) {
    return <p className="text-xs text-slate-500 p-3">這一圈沒有逐彎資料（需要有起終點線的賽道並能對齊參考線）。</p>;
  }
  const totalDelta = lapB ? lapA.summary.lap_time - lapB.summary.lap_time : null;
  return (
    <div className="overflow-auto">
      <table className="w-full text-xs font-mono border-collapse min-w-[400px]">
        <thead className="sticky top-0 bg-[#0d121f] z-raised">
          <tr className="text-slate-400 text-[11px] border-b border-slate-800">
            <th className="py-2 pl-2 text-left font-normal">彎</th>
            <th className="py-2 text-right font-normal">A 段時</th>
            {lapB && <th className="py-2 text-right font-normal">B 段時</th>}
            <th className="py-2 text-right font-normal">{lapB ? 'A−B' : '比最佳段'}</th>
            <th className="py-2 text-right font-normal">最低速{lapB ? ' A/B' : ''}</th>
            <th className="py-2 text-right font-normal">出彎{lapB ? ' A/B' : ''}</th>
            {lapB && <th className="py-2 pr-2 text-right font-normal" title="彎心處相對參考線的橫向位置差（A − B），內側為正">彎心走線</th>}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-800/50">
          {rows.map((a) => {
            const b = byId.get(a.corner_id);
            const delta = lapB ? (b && a.segment_time_s != null && b.segment_time_s != null ? a.segment_time_s - b.segment_time_s : null)
              : a.time_loss_ms / 1000;
            const tone = delta === null ? 'text-slate-500' : delta > 0.1 ? 'text-rose-300' : delta < -0.1 ? 'text-emerald-300' : 'text-slate-300';
            return (
              <tr
                key={a.corner_id}
                onClick={() => onPickCorner(a)}
                className={`cursor-pointer ${activeCorner === a.corner_id ? 'bg-cyan-950/60' : 'hover:bg-slate-800/50'}`}
              >
                <td className="py-2.5 pl-2 text-white font-semibold whitespace-nowrap">
                  {a.corner_id}<span className="ml-1 text-[10px] text-slate-500 font-normal">{a.direction === 'Left' ? '左' : '右'}</span>
                </td>
                <td className="py-2.5 text-right text-slate-200">{a.segment_time_s?.toFixed(2) ?? '-'}</td>
                {lapB && <td className="py-2.5 text-right text-slate-400">{b?.segment_time_s?.toFixed(2) ?? '-'}</td>}
                <td className={`py-2.5 text-right font-semibold ${tone}`}>{lapB ? signed(delta) : delta && delta > 0 ? `+${delta.toFixed(2)}s` : '最佳'}</td>
                <td className="py-2.5 text-right text-slate-300 whitespace-nowrap">
                  {a.apex_speed_kmh.toFixed(0)}{b && <span className="text-slate-500"> / {b.apex_speed_kmh.toFixed(0)}</span>}
                </td>
                <td className="py-2.5 text-right text-slate-300 whitespace-nowrap">
                  {a.exit_speed_kmh.toFixed(0)}{b && <span className="text-slate-500"> / {b.exit_speed_kmh.toFixed(0)}</span>}
                </td>
                {lapB && (() => {
                  const d = b ? a.line_offset_apex_m - b.line_offset_apex_m : null;
                  if (d === null) return <td className="py-2.5 pr-2 text-right text-slate-500">-</td>;
                  // Below ~1.5m the difference is within what 1Hz GNSS can resolve
                  if (Math.abs(d) < LINE_NOISE_M) return <td className="py-2.5 pr-2 text-right text-slate-500">≈</td>;
                  return <td className="py-2.5 pr-2 text-right text-slate-200 whitespace-nowrap">A {d > 0 ? '內' : '外'} {Math.abs(d).toFixed(1)}m</td>;
                })()}
              </tr>
            );
          })}
        </tbody>
        {totalDelta !== null && (
          <tfoot>
            <tr className="border-t border-slate-700 text-slate-300">
              <td className="py-2 pl-2">整圈</td>
              <td className="py-2 text-right">{lapA.summary.lap_time.toFixed(3)}</td>
              <td className="py-2 text-right text-slate-400">{lapB?.summary.lap_time.toFixed(3)}</td>
              <td className={`py-2 text-right font-semibold ${totalDelta > 0 ? 'text-rose-300' : 'text-emerald-300'}`}>{signed(totalDelta, 3)}</td>
              <td colSpan={3} />
            </tr>
          </tfoot>
        )}
      </table>
      <p className="text-[10px] text-slate-500 px-2 pt-1.5">
        點選彎道：地圖放大到該彎並標出兩圈的煞車點與最低速點，波形同步縮放。速度 km/h。
        {lapB && ` 彎心走線差小於 ${LINE_NOISE_M}m（≈）屬於 GPS 誤差範圍。`}
      </p>
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* Synchronised channel charts                                         */
/* ------------------------------------------------------------------ */

type ChannelKey = 'speed' | 'delta' | 'latG' | 'longG' | 'line' | 'hr' | 'gg';

const CHANNELS: { key: ChannelKey; label: string; unit: string; height: number; needsB?: boolean }[] = [
  { key: 'speed', label: '車速', unit: 'km/h', height: 180 },
  { key: 'delta', label: '時間差 A−B（+ 代表 A 較慢）', unit: 's', height: 130, needsB: true },
  { key: 'latG', label: '側向 G（左 +）', unit: 'g', height: 120 },
  { key: 'longG', label: '縱向 G（煞車 −／加速 +）', unit: 'g', height: 120 },
  { key: 'line', label: '走線偏移（相對參考線，左 +）', unit: 'm', height: 120 },
  { key: 'hr', label: '心率', unit: 'bpm', height: 110 },
  { key: 'gg', label: 'G-G 圖', unit: '', height: 0 }
];
const DEFAULT_CHANNELS: ChannelKey[] = ['speed', 'delta', 'latG', 'longG', 'line', 'hr'];

interface ChartsProps {
  lapA: LapDetail;
  lapB: LapDetail | null;
  zoomRange: [number, number] | null;
  onResetZoom: () => void;
  onHoverDistance: (d: number) => void;
  currentDistance: number | null;
}

const LapCharts: React.FC<ChartsProps> = ({ lapA, lapB, zoomRange, onResetZoom, onHoverDistance, currentDistance }) => {
  const [channels, setChannels] = useState<ChannelKey[]>(() => readPref('kt.channels', DEFAULT_CHANNELS));
  const instances = useRef<echarts.ECharts[]>([]);
  const hoverFrame = useRef<number | null>(null);

  const toggle = (k: ChannelKey) => setChannels((cur) => {
    const next = cur.includes(k) ? cur.filter((c) => c !== k) : [...cur, k];
    writePref('kt.channels', next);
    return next;
  });

  const length = lapA.distances[lapA.distances.length - 1] ?? 0;
  const corners = useMemo(() => lapA.corners || [], [lapA]);

  const deltaSeries = useMemo(() => {
    if (!lapB || !lapB.distances.length) return null;
    const tA0 = lapA.timestamps[0];
    const tB0 = lapB.timestamps[0];
    const tB = lapB.timestamps.map((t) => t - tB0);
    return lapA.distances.map((d, i) => [d, +(lapA.timestamps[i] - tA0 - interp(d, lapB.distances, tB)).toFixed(3)]);
  }, [lapA, lapB]);

  // Corner pick -> every chart starts in that window (kept in the option so re-renders don't reset it)
  const zoomWindow = useMemo(
    () => (zoomRange ? { startValue: zoomRange[0], endValue: zoomRange[1] } : { start: 0, end: 100 }),
    [zoomRange]
  );

  const buildOption = useCallback((key: ChannelKey, isFirst: boolean, isLast: boolean) => {
    const pick = (lap: LapDetail): (number | null)[] => {
      switch (key) {
        case 'speed': return lap.speeds_kmh;
        case 'latG': return lap.lat_g;
        case 'longG': return lap.long_g;
        case 'line': return lap.line_offset_m || [];
        case 'hr': return lap.heart_rates;
        default: return [];
      }
    };
    const line = (lap: LapDetail, name: string, color: string, data?: (number | null)[][]) => ({
      type: 'line',
      name,
      data: data ?? lap.distances.map((d, i) => [d, pick(lap)[i] ?? null]),
      showSymbol: false,
      connectNulls: true,
      sampling: 'lttb',
      lineStyle: { width: 2, color, cap: 'round', join: 'round' },
      itemStyle: { color },
      emphasis: { disabled: true }
    });
    const series: any[] = [];
    if (key === 'delta' && deltaSeries) {
      series.push({
        ...line(lapA, `A−B`, COLOR_A, deltaSeries),
        areaStyle: { color: COLOR_A, opacity: 0.1 },
        markLine: { symbol: 'none', silent: true, lineStyle: { color: '#64748b', width: 1, type: 'solid' }, label: { show: false }, data: [{ yAxis: 0 }] }
      });
    } else {
      series.push(line(lapA, `A · L${lapA.lap_num}`, COLOR_A));
      if (lapB) series.push(line(lapB, `B · L${lapB.lap_num}`, COLOR_B));
    }
    // Corner segments as alternating light bands; names on the first chart only
    if (corners.length) {
      series[0].markArea = {
        silent: true,
        label: { show: isFirst, position: 'insideTop', color: AXIS_TEXT, fontSize: 10, distance: 2 },
        data: corners.map((c, i) => [
          { xAxis: c.seg_start_m ?? c.s_start_m, name: c.corner_id, itemStyle: { color: i % 2 ? 'rgba(148,163,184,0.06)' : 'rgba(148,163,184,0.0)' } },
          { xAxis: c.seg_end_m ?? c.s_exit_m }
        ])
      };
    }
    const unit = CHANNELS.find((c) => c.key === key)?.unit ?? '';
    return {
      animation: false,
      grid: { left: 46, right: 12, top: isFirst ? 18 : 8, bottom: isLast ? 62 : 22 },
      tooltip: {
        trigger: 'axis',
        triggerOn: 'mousemove|click',
        confine: true,
        // Pinned to the top of each chart, beside the cursor, so it never covers the traces near it
        position: (point: number[], _p: unknown, _d: unknown, _r: unknown, size: { contentSize: number[]; viewSize: number[] }) => [
          point[0] > size.viewSize[0] / 2 ? point[0] - size.contentSize[0] - 14 : point[0] + 14, 2
        ],
        backgroundColor: '#0f172a',
        borderColor: '#334155',
        textStyle: { color: '#e2e8f0', fontSize: 12 },
        axisPointer: { type: 'line', lineStyle: { color: '#94a3b8', width: 1 } },
        formatter: (params: any[]) => {
          const s = params[0]?.value?.[0];
          const rows = params.map((p) => {
            const v = p.value?.[1];
            const val = v === null || v === undefined ? '-' : (key === 'hr' ? Math.round(v) : (+v).toFixed(key === 'speed' ? 1 : 2));
            return `<span style="display:inline-block;width:8px;height:8px;border-radius:4px;background:${p.color};margin-right:6px"></span>${p.seriesName}　${val} ${unit}`;
          });
          return `s = ${Math.round(s)} m<br/>${rows.join('<br/>')}`;
        }
      },
      xAxis: {
        type: 'value', min: 0, max: Math.ceil(length),
        axisLine: { lineStyle: { color: GRID } }, axisTick: { show: false },
        splitLine: { show: false },
        axisLabel: { color: AXIS_TEXT, fontSize: 10, formatter: (v: number) => `${v}${lapA.axis_unit || 'm'}` }
      },
      yAxis: {
        type: 'value', scale: key !== 'delta', splitNumber: 3,
        splitLine: { lineStyle: { color: GRID, width: 1 } },
        axisLabel: { color: AXIS_TEXT, fontSize: 10 }
      },
      // Charts never capture drags or wheel, so a finger on a chart still scrolls the page on iPad.
      // Zooming: tap a corner in the table, or drag the range slider under the last chart.
      dataZoom: [
        { type: 'inside', xAxisIndex: 0, filterMode: 'none', zoomOnMouseWheel: false, moveOnMouseWheel: false,
          moveOnMouseMove: false, preventDefaultMouseMove: false, ...zoomWindow },
        ...(isLast ? [{
          type: 'slider', xAxisIndex: 0, filterMode: 'none', height: 26, bottom: 6, ...zoomWindow,
          borderColor: GRID, backgroundColor: 'rgba(15,23,42,0.6)', fillerColor: 'rgba(8,145,178,0.18)',
          dataBackground: { lineStyle: { color: '#475569' }, areaStyle: { color: 'rgba(71,85,105,0.25)' } },
          handleSize: '120%', handleStyle: { color: '#e2e8f0', borderColor: '#64748b' },
          moveHandleSize: 8, textStyle: { color: AXIS_TEXT, fontSize: 10 },
          labelFormatter: (v: number) => `${Math.round(v)}${lapA.axis_unit || 'm'}`
        }] : [])
      ],
      series
    };
  }, [lapA, lapB, deltaSeries, corners, length, zoomWindow]);

  // Map scrub -> show the crosshair at that distance
  useEffect(() => {
    const chart = instances.current[0];
    if (!chart || currentDistance === null) return;
    const idx = lapA.distances.findIndex((d) => d >= currentDistance);
    if (idx >= 0) chart.dispatchAction({ type: 'showTip', seriesIndex: 0, dataIndex: idx });
  }, [currentDistance, lapA]);

  const visible = CHANNELS.filter((c) => channels.includes(c.key) && c.key !== 'gg' && (!c.needsB || lapB));
  const visibleKey = visible.map((c) => c.key).join(',');
  // Stable option objects: map scrubbing re-renders this component but must not reset the charts
  const options = useMemo(
    () => visibleKey.split(',').filter(Boolean).map((k, i, arr) => buildOption(k as ChannelKey, i === 0, i === arr.length - 1)),
    [visibleKey, buildOption]
  );
  useEffect(() => {
    instances.current = instances.current.slice(0, visible.length);
  }, [visible.length]);

  return (
    <div className="bg-[#0d121f] rounded-xl border border-slate-800/80 p-2.5 sm:p-3 flex flex-col gap-2">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap gap-1.5" role="group" aria-label="顯示通道">
          {CHANNELS.map((c) => (
            <button
              key={c.key}
              onClick={() => toggle(c.key)}
              aria-pressed={channels.includes(c.key)}
              disabled={c.needsB && !lapB}
              className={`h-9 px-2.5 rounded-md text-xs border transition disabled:opacity-40 ${
                channels.includes(c.key) ? 'border-slate-500 bg-slate-800 text-slate-100' : 'border-slate-800 text-slate-500'
              }`}
            >
              {c.label.split('（')[0]}
            </button>
          ))}
        </div>
        <div className="flex items-center gap-3 text-xs text-slate-300">
          <span className="flex items-center gap-1.5"><span className="w-3 h-0.5 rounded" style={{ background: COLOR_A }} />A · L{lapA.lap_num}</span>
          {lapB && <span className="flex items-center gap-1.5"><span className="w-3 h-0.5 rounded" style={{ background: COLOR_B }} />B · L{lapB.lap_num}</span>}
          {zoomRange && (
            <button onClick={onResetZoom} className="h-9 px-2.5 rounded-md bg-slate-800 hover:bg-slate-700 flex items-center gap-1">
              <ZoomOut className="w-3.5 h-3.5" />全圈
            </button>
          )}
        </div>
      </div>
      <p className="text-[10px] text-slate-500 -mt-1">點圖表看數值（所有圖表與地圖同步）；縮放：點逐彎表的彎，或拖曳最下方的範圍滑桿。橫軸為賽道參考線距離。</p>

      {visible.map((c, i) => (
        <div key={c.key}>
          <div className="flex items-baseline justify-between px-1">
            <span className="text-xs text-slate-300">{c.label}</span>
            <span className="text-[10px] text-slate-500">{c.unit}</span>
          </div>
          <ReactECharts
            option={options[i]}
            style={{ height: c.height + (i === visible.length - 1 ? 40 : 0), width: '100%' }}
            notMerge
            onChartReady={(inst: echarts.ECharts) => {
              instances.current[i] = inst;
              (inst as any).group = CHART_GROUP;
              echarts.connect(CHART_GROUP);
              inst.off('updateAxisPointer');
              inst.on('updateAxisPointer', (e: any) => {
                const v = e?.axesInfo?.[0]?.value;
                if (v === undefined || v === null) return;
                if (hoverFrame.current) cancelAnimationFrame(hoverFrame.current);
                hoverFrame.current = requestAnimationFrame(() => onHoverDistance(Math.round(v)));
              });
            }}
          />
        </div>
      ))}

      {channels.includes('gg') && (
        <div className="pt-1">
          <GGDiagram lap={lapA} currentDistance={currentDistance} />
        </div>
      )}
    </div>
  );
};

/* ------------------------------------------------------------------ */
/* View                                                                */
/* ------------------------------------------------------------------ */

interface LapAnalysisViewProps {
  session: SessionSummary;
  lapA: LapDetail | null;
  lapB: LapDetail | null;
  selectedLapNum: number;
  compareLapNum: number | null;
  compareMode: CompareMode;
  onSelectLap: (n: number) => void;
  onSetCompare: (mode: CompareMode, lapNum?: number | null) => void;
  scrubDistance: number | null;
  onScrubDistance: (d: number) => void;
  onDataChanged?: () => void;
}

export const LapAnalysisView: React.FC<LapAnalysisViewProps> = ({
  session, lapA, lapB, selectedLapNum, compareLapNum, compareMode, onSelectLap, onSetCompare,
  scrubDistance, onScrubDistance, onDataChanged
}) => {
  const [zoomRange, setZoomRange] = useState<[number, number] | null>(null);
  const [activeCorner, setActiveCorner] = useState<string | null>(null);

  const stepLaps = session.laps.filter((l) => l.is_valid && !l.is_out_lap && !l.is_in_lap);
  const pos = stepLaps.findIndex((l) => l.lap_num === selectedLapNum);
  const step = (dir: -1 | 1) => {
    const next = stepLaps[pos + dir];
    if (next) onSelectLap(next.lap_num);
  };
  const lapASummary = session.laps.find((l) => l.lap_num === selectedLapNum);
  const lapBSummary = session.laps.find((l) => l.lap_num === compareLapNum);
  const delta = lapASummary && lapBSummary ? lapASummary.lap_time - lapBSummary.lap_time : null;

  const pickCorner = (c: CornerMetrics) => {
    setActiveCorner(c.corner_id);
    setZoomRange([c.seg_start_m ?? c.s_start_m, c.seg_end_m ?? c.s_exit_m]);
    onScrubDistance(c.s_apex_m);
  };

  return (
    <div className="flex flex-col lg:flex-row gap-3 min-h-0">
      {/* Lap rail: vertical column on landscape, horizontal strip on portrait */}
      <aside className="lg:w-[200px] shrink-0 lg:sticky lg:top-[calc(var(--header-h,96px)+8px)] lg:self-start lg:h-[calc(100dvh-var(--header-h,96px)-24px)] sticky top-[var(--header-h,96px)] z-sticky lg:z-auto bg-[#0b0f19] lg:bg-transparent -mx-2 px-2 sm:-mx-3 sm:px-3 lg:mx-0 lg:px-0 pt-1 lg:pt-0">
        <LapRail
          session={session}
          selectedLapNum={selectedLapNum}
          compareLapNum={compareLapNum}
          onSelectLap={(n) => { setZoomRange(null); setActiveCorner(null); onSelectLap(n); }}
          onToggleCompare={(n) => onSetCompare(compareLapNum === n ? 'none' : 'manual', compareLapNum === n ? null : n)}
        />
      </aside>

      <div className="flex-1 min-w-0 flex flex-col gap-3">
        {/* A / B context bar */}
        <div className="bg-[#0d121f] rounded-xl border border-slate-800/80 px-3 py-2 flex flex-wrap items-center gap-x-4 gap-y-2">
          <div className="flex items-center gap-1.5">
            <button aria-label="上一圈" onClick={() => step(-1)} disabled={pos <= 0} className="w-11 h-11 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-30 flex items-center justify-center"><ChevronLeft className="w-5 h-5" /></button>
            <div className="px-2">
              <div className="text-[11px] text-slate-400 flex items-center gap-1.5"><span className="w-2.5 h-0.5" style={{ background: COLOR_A }} />A 主看圈</div>
              <div className="font-mono text-lg text-white leading-tight">
                {lapASummary ? `${lapLabel(lapASummary)} ${lapASummary.lap_time_str}` : '-'}
              </div>
            </div>
            <button aria-label="下一圈" onClick={() => step(1)} disabled={pos < 0 || pos >= stepLaps.length - 1} className="w-11 h-11 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-30 flex items-center justify-center"><ChevronRight className="w-5 h-5" /></button>
          </div>

          <div className="flex items-center gap-2">
            <div>
              <div className="text-[11px] text-slate-400 flex items-center gap-1.5"><span className="w-2.5 h-0.5" style={{ background: COLOR_B }} />B 對比圈</div>
              <div className="font-mono text-lg text-slate-200 leading-tight">
                {lapBSummary ? `${lapLabel(lapBSummary)} ${lapBSummary.lap_time_str}` : '—'}
              </div>
            </div>
            <div className="flex bg-slate-900 border border-slate-700 rounded-lg p-0.5" role="group" aria-label="對比對象">
              {([['best', '最佳圈'], ['none', '不對比']] as const).map(([m, label]) => (
                <button
                  key={m}
                  onClick={() => onSetCompare(m)}
                  aria-pressed={compareMode === m}
                  className={`px-2.5 h-9 rounded-md text-xs ${compareMode === m ? 'bg-slate-700 text-white' : 'text-slate-400 hover:text-white'}`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {delta !== null && (
            <div className="ml-auto text-right">
              <div className="text-[11px] text-slate-400">A 比 B</div>
              <div className={`font-mono text-lg font-semibold ${delta > 0 ? 'text-rose-300' : 'text-emerald-300'}`}>{signed(delta, 3)}</div>
            </div>
          )}
        </div>

        {lapA ? (
          <>
            <div className="grid grid-cols-1 lg:grid-cols-2 gap-3">
              <div className="h-[340px] sm:h-[380px]">
                <TrackMap lap={lapA} compareLap={lapB} focusRange={zoomRange} currentDistance={scrubDistance} onScrubDistance={onScrubDistance} trackId={session.track_id} onDataChanged={onDataChanged} />
              </div>
              <div className="bg-[#0d121f] rounded-xl border border-slate-800/80 p-2 max-h-[380px] flex flex-col min-h-0">
                <h2 className="text-xs font-semibold text-slate-200 px-1 pb-1.5">逐彎對照{lapB ? `（A · L${lapA.lap_num} vs B · L${lapB.lap_num}）` : '（vs 本節各段最佳）'}</h2>
                <CornerCompareTable lapA={lapA} lapB={lapB} activeCorner={activeCorner} onPickCorner={pickCorner} />
              </div>
            </div>
            <LapCharts
              lapA={lapA}
              lapB={lapB}
              zoomRange={zoomRange}
              onResetZoom={() => { setZoomRange(null); setActiveCorner(null); }}
              onHoverDistance={onScrubDistance}
              currentDistance={scrubDistance}
            />
          </>
        ) : (
          <div className="text-sm text-slate-500 p-6">載入圈資料中…</div>
        )}
      </div>
    </div>
  );
};
