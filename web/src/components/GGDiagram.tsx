import React, { useMemo, useRef, useEffect } from 'react';
import ReactECharts from 'echarts-for-react';
import type { LapDetail } from '../types/telemetry';
import { Compass, ArrowLeft, ArrowRight } from 'lucide-react';

interface GGDiagramProps {
  lap: LapDetail | null;
  currentDistance: number | null;
}

export const GGDiagram: React.FC<GGDiagramProps> = ({ lap, currentDistance }) => {
  const chartInstanceRef = useRef<any>(null);

  // Resize chart on window resize and orientation change
  useEffect(() => {
    const handleResize = () => {
      try {
        chartInstanceRef.current?.resize();
      } catch (e) {
        // ignore
      }
    };
    window.addEventListener('resize', handleResize);
    window.addEventListener('orientationchange', handleResize);
    return () => {
      window.removeEventListener('resize', handleResize);
      window.removeEventListener('orientationchange', handleResize);
    };
  }, []);
  const currentPoint = useMemo(() => {
    if (!lap || currentDistance === null || !lap.distances?.length) return null;
    let closestIdx = 0;
    let minDiff = 999999;
    for (let i = 0; i < lap.distances.length; i++) {
      const diff = Math.abs(lap.distances[i] - currentDistance);
      if (diff < minDiff) {
        minDiff = diff;
        closestIdx = i;
      }
    }
    return {
      lat: lap.lat_g[closestIdx] ?? 0,
      long: lap.long_g[closestIdx] ?? 0
    };
  }, [lap, currentDistance]);

  const chartOption = useMemo(() => {
    if (!lap || !lap.lat_g.length) return {};

    const phases = lap.corner_phases || [];
    const points = lap.lat_g.map((lat, idx) => [
      lat,
      lap.long_g[idx] || 0,
      phases[idx] ?? 0
    ]);

    // Generate 1.0g reference circle and Asymmetric Kart Friction Ellipse (max_lat=2.2g, +0.95g accel, -1.65g brake)
    const circle10: [number, number][] = [];
    const asymEllipse: [number, number][] = [];
    for (let deg = 0; deg <= 360; deg += 6) {
      const rad = (deg * Math.PI) / 180;
      const cosV = Math.cos(rad);
      const sinV = Math.sin(rad);
      circle10.push([
        parseFloat((cosV * 1.0).toFixed(3)),
        parseFloat((sinV * 1.0).toFixed(3))
      ]);
      const longMax = sinV >= 0 ? 0.95 : 1.65;
      asymEllipse.push([
        parseFloat((cosV * 2.2).toFixed(3)),
        parseFloat((sinV * longMax).toFixed(3))
      ]);
    }

    const phaseColors: Record<number, string> = {
      0: 'rgba(100, 116, 139, 0.50)', // Straight (Slate)
      1: 'rgba(239, 68, 68, 0.78)',    // Heavy Braking (Red)
      2: 'rgba(245, 158, 11, 0.88)',   // Trail-Braking (Amber)
      3: 'rgba(168, 85, 247, 0.82)',   // Mid-Corner Apex (Purple)
      4: 'rgba(16, 185, 129, 0.80)'    // Throttle Exit (Emerald)
    };

    const series: any[] = [
      {
        name: '1.0G 基準圓',
        type: 'line',
        showSymbol: false,
        silent: true,
        lineStyle: { color: 'rgba(148, 163, 184, 0.25)', width: 1, type: 'dotted' },
        data: circle10
      },
      {
        name: '卡丁車非對稱抓地極限包絡線',
        type: 'line',
        showSymbol: false,
        silent: true,
        lineStyle: { color: 'rgba(16, 185, 129, 0.45)', width: 1.5, type: 'dashed' },
        data: asymEllipse
      },
      {
        name: 'G-Force 點雲',
        type: 'scatter',
        symbolSize: 4.5,
        itemStyle: {
          color: (params: any) => {
            const ph = params.data?.[2];
            if (ph !== undefined && phaseColors[ph]) return phaseColors[ph];
            return 'rgba(0, 242, 254, 0.55)';
          }
        },
        data: points
      }
    ];

    if (currentPoint) {
      series.push({
        name: '即時動態點',
        type: 'scatter',
        symbolSize: 12,
        itemStyle: {
          color: '#ef4444',
          borderColor: '#ffffff',
          borderWidth: 2
        },
        data: [[currentPoint.lat, currentPoint.long]],
        z: 10
      });
    }

    const phaseNames: Record<number, string> = {
      0: '直線巡航',
      1: '重煞減速',
      2: '循跡帶煞入彎 (Trail-Brake)',
      3: '彎心極限支撐 (Apex)',
      4: '出彎補油加速 (Exit)'
    };

    return {
      title: {
        text: '縱向 G (▲ 加速 +0.95g / ▼ 煞車 -1.65g)',
        left: 45,
        top: 2,
        textStyle: {
          color: '#94a3b8',
          fontSize: 10,
          fontWeight: 'normal'
        }
      },
      tooltip: {
        trigger: 'item',
        triggerOn: 'mousemove|click',
        confine: true,
        extraCssText: 'z-index: var(--z-tooltip);',
        backgroundColor: 'rgba(15, 23, 42, 0.95)',
        borderColor: '#334155',
        textStyle: { color: '#f8fafc', fontSize: 11 },
        formatter: (params: any) => {
          if (params.seriesType !== 'scatter') return '';
          const [lat, long, ph] = params.data;
          const latDir = lat > 0 ? '右彎' : lat < 0 ? '左彎' : '直線';
          const longDir = long > 0 ? '加速' : long < 0 ? '煞車' : '等速';
          const phLabel = ph !== undefined ? phaseNames[ph] || '' : '';
          return `<div class="font-mono text-xs">` +
            (phLabel ? `<span class="text-amber-300 font-bold">[${phLabel}]</span><br/>` : '') +
            `橫向 G: <b>${lat.toFixed(2)}g</b> (${latDir})<br/>` +
            `縱向 G: <b>${long.toFixed(2)}g</b> (${longDir})<br/>` +
            `總合 G: <b>${Math.sqrt(lat * lat + long * long).toFixed(2)}g</b>` +
            `</div>`;
        }
      },
      grid: { left: 45, right: 28, top: 22, bottom: 20 },
      xAxis: {
        type: 'value',
        min: -2.4,
        max: 2.4,
        splitLine: { lineStyle: { color: '#1e293b' } },
        axisLine: { lineStyle: { color: '#334155' } },
        axisLabel: { color: '#64748b', fontSize: 9, formatter: '{value}g' }
      },
      yAxis: {
        type: 'value',
        min: -2.0,
        max: 1.4,
        splitLine: { lineStyle: { color: '#1e293b' } },
        axisLine: { lineStyle: { color: '#334155' } },
        axisLabel: { color: '#64748b', fontSize: 9, formatter: '{value}g' }
      },
      series
    };
  }, [lap, currentPoint]);

  return (
    <div className="bg-[#0d121f] rounded-xl border border-slate-800/80 overflow-hidden w-full h-[220px] flex flex-col shadow-sm touch-pan-y" style={{ touchAction: 'pan-y' }}>
      {/* Chart Top Header & HUD */}
      <div className="flex flex-wrap items-center justify-between px-3 py-1.5 text-xs border-b border-slate-800/60 bg-slate-900/60 shrink-0 gap-1">
        <span className="font-medium text-slate-300 flex items-center gap-1.5 text-[11px]">
          <Compass className="w-3.5 h-3.5 text-cyan-400" />
          <span>非對稱 G-G 摩擦橢圓 & 過彎五階段</span>
        </span>
        <div className="flex items-center gap-1.5 text-[10px] font-mono">
          {lap?.summary?.trail_braking_score !== undefined && lap?.summary?.trail_braking_score !== null && (
            <span className="px-1.5 py-0.5 rounded bg-amber-950/80 text-amber-300 border border-amber-800/60">
              帶煞: <b>{lap.summary.trail_braking_score.toFixed(0)}</b>
            </span>
          )}
          {lap?.summary?.max_slip_angle_deg !== undefined && lap?.summary?.max_slip_angle_deg !== null && (
            <span className="px-1.5 py-0.5 rounded bg-purple-950/80 text-purple-300 border border-purple-800/60">
              最大滑移角 β: <b>{lap.summary.max_slip_angle_deg.toFixed(1)}°</b>
            </span>
          )}
          {currentPoint ? (
            <span className="text-cyan-300 bg-cyan-950/80 px-2 py-0.5 rounded border border-cyan-800/60 shadow-sm">
              <b>{currentPoint.lat > 0 ? `+${currentPoint.lat.toFixed(2)}` : currentPoint.lat.toFixed(2)}g</b> │ <b>{currentPoint.long > 0 ? `+${currentPoint.long.toFixed(2)}` : currentPoint.long.toFixed(2)}g</b>
            </span>
          ) : null}
        </div>
      </div>

      {/* Chart Canvas */}
      <div className="flex-1 w-full min-h-0">
        <ReactECharts
          option={chartOption}
          onChartReady={(instance) => { chartInstanceRef.current = instance; }}
          style={{ height: '100%', width: '100%' }}
          notMerge={true}
        />
      </div>

      {/* Dedicated Bottom Lateral G Indicator Bar */}
      <div className="px-3 py-1 bg-slate-900/50 border-t border-slate-800/50 flex items-center justify-between text-[10px] text-slate-400 font-mono shrink-0">
        <span className="flex items-center gap-1 text-slate-400">
          <ArrowLeft className="w-3 h-3 text-cyan-400" />
          左彎 (側向 -G)
        </span>
        <span className="text-slate-300 font-sans font-medium text-[11px]">
          橫向過彎 G 值
        </span>
        <span className="flex items-center gap-1 text-slate-400">
          右彎 (側向 +G)
          <ArrowRight className="w-3 h-3 text-cyan-400" />
        </span>
      </div>
    </div>
  );
};

