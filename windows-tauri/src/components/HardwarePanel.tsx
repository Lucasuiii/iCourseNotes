import { useMemo, useState } from 'react';
import type { HardwareSample } from '../lib/types';

function Sparkline({ values, color, max }: { values: number[]; color: string; max?: number }) {
  const width = 140;
  const height = 28;
  if (values.length < 2) return <div style={{ height }} />;
  const top = max ?? Math.max(...values, 1);
  const points = values.map((v, i) => {
    const x = (i / (values.length - 1)) * width;
    const y = height - Math.max(0, Math.min(1, v / top)) * (height - 4) - 2;
    return [x, y] as const;
  });
  const line = points.map(([x, y], i) => `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  const area = `${line} L${width},${height} L0,${height} Z`;
  const gradId = `sp-${color.replace(/[^a-z0-9]/gi, '')}`;

  return (
    <svg viewBox={`0 0 ${width} ${height}`} width="100%" height={height} preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.26" />
          <stop offset="100%" stopColor={color} stopOpacity="0.02" />
        </linearGradient>
      </defs>
      <path d={area} fill={`url(#${gradId})`} />
      <path d={line} fill="none" stroke={color} strokeWidth="1.75" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function AreaTrend({
  id,
  values,
  color,
  max,
  label,
  unit,
}: {
  id: string;
  values: number[];
  color: string;
  max: number;
  label: string;
  unit: string;
}) {
  const width = 760;
  const height = 92;
  if (values.length < 2) return null;
  const pts = values.map((v, i) => {
    const x = (i / (values.length - 1)) * width;
    const y = height - Math.max(0, Math.min(1, v / max)) * (height - 16) - 8;
    return [x, y] as const;
  });
  const line = pts.map(([x, y], i) => `${i === 0 ? 'M' : 'L'}${x.toFixed(1)},${y.toFixed(1)}`).join(' ');
  const area = `${line} L${width},${height} L0,${height} Z`;
  const last = values[values.length - 1];
  const gradId = `trend-grad-${id}`;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
      <div className="row-between" style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
        <span>{label}</span>
        <span className="tabular" style={{ fontWeight: 600, color: 'var(--text)' }}>
          {last}
          {unit}
        </span>
      </div>
      <svg viewBox={`0 0 ${width} ${height}`} width="100%" height={height} preserveAspectRatio="none" role="img" aria-label={label}>
        <defs>
          <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={color} stopOpacity="0.28" />
            <stop offset="100%" stopColor={color} stopOpacity="0.02" />
          </linearGradient>
        </defs>
        <line x1="0" y1={height * 0.25} x2={width} y2={height * 0.25} stroke="var(--border)" strokeDasharray="3 4" />
        <line x1="0" y1={height * 0.5} x2={width} y2={height * 0.5} stroke="var(--border)" strokeDasharray="3 4" />
        <line x1="0" y1={height * 0.75} x2={width} y2={height * 0.75} stroke="var(--border)" strokeDasharray="3 4" />
        <path d={area} fill={`url(#${gradId})`} />
        <path d={line} fill="none" stroke={color} strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </div>
  );
}

export function HardwarePanel({ history }: { history: HardwareSample[] }) {
  const [range, setRange] = useState<'5m' | '15m' | '1h'>('15m');
  const latest = history[history.length - 1];

  const sliced = useMemo(() => {
    const take = range === '5m' ? 18 : range === '15m' ? 36 : 120;
    return history.slice(-take);
  }, [history, range]);

  if (!latest) return null;

  return (
    <section className="card" aria-label="本机硬件监控">
      <div className="row-between" style={{ marginBottom: 14 }}>
        <div>
          <h3 className="section-heading">本机硬件监控</h3>
          <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
            {latest.gpu_name || 'NVIDIA CUDA / nvidia-smi 遥测'} · 仅在识别队列活跃时采样
          </div>
        </div>
        <div className="segmented-control">
          {(['5m', '15m', '1h'] as const).map((r) => (
            <button
              key={r}
              type="button"
              className={`segmented-item ${range === r ? 'active' : ''}`}
              style={{ padding: '3px 10px', fontSize: 11.5 }}
              onClick={() => setRange(r)}
            >
              {r === '5m' ? '5 分钟' : r === '15m' ? '15 分钟' : '1 小时'}
            </button>
          ))}
        </div>
      </div>

      <div className="metrics-grid" style={{ marginBottom: 16 }}>
        <div className="metric-tile">
          <span className="metric-label">GPU 占用</span>
          <span className="metric-value" style={{ color: 'var(--accent)' }}>{latest.gpu_util}%</span>
          <span className="metric-sub">CUDA B2 推理</span>
          <Sparkline values={sliced.map((s) => s.gpu_util)} color="var(--accent)" max={100} />
        </div>

        <div className="metric-tile">
          <span className="metric-label">GPU 功耗</span>
          <span className="metric-value" style={{ color: 'var(--metric-power)' }}>{latest.gpu_power_w} W</span>
          <span className="metric-sub">实时板卡功率</span>
          <Sparkline values={sliced.map((s) => s.gpu_power_w)} color="var(--metric-power)" max={280} />
        </div>

        <div className="metric-tile">
          <span className="metric-label">显存占用</span>
          <span className="metric-value" style={{ color: 'var(--metric-vram)' }}>{latest.vram_used_gb} G</span>
          <span className="metric-sub">总计 {latest.vram_total_gb} G</span>
          <Sparkline values={sliced.map((s) => s.vram_used_gb)} color="var(--metric-vram)" max={latest.vram_total_gb || 12} />
        </div>

        <div className="metric-tile">
          <span className="metric-label">内存 / CPU</span>
          <span className="metric-value" style={{ color: 'var(--metric-ram)' }}>{latest.ram_used_gb} G</span>
          <span className="metric-sub">CPU {latest.cpu_util}% · {latest.ram_total_gb} G</span>
          <Sparkline values={sliced.map((s) => s.cpu_util)} color="var(--metric-ram)" max={100} />
        </div>

        <div className="metric-tile">
          <span className="metric-label">GPU 温度</span>
          <span className="metric-value" style={{ color: 'var(--metric-temp)' }}>{latest.temp_c} °C</span>
          <span className="metric-sub">核心热传感器</span>
          <Sparkline values={sliced.map((s) => s.temp_c)} color="var(--metric-temp)" max={95} />
        </div>
      </div>

      <AreaTrend
        id="gpu-util"
        values={sliced.map((s) => s.gpu_util)}
        color="var(--accent)"
        max={100}
        label="GPU 利用率趋势"
        unit="%"
      />
    </section>
  );
}
