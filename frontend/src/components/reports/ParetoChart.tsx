import { useState } from 'react';
import type { AbcTurnoverItem } from '../../api/types';
import { formatNumber } from '../../lib/format';
import styles from './ParetoChart.module.css';

const WIDTH = 960;
const HEIGHT = 260;
const PAD = { top: 20, right: 48, bottom: 38, left: 48 };
const PLOT_W = WIDTH - PAD.left - PAD.right;
const PLOT_H = HEIGHT - PAD.top - PAD.bottom;

/** Скільки товарів показуємо окремими стовпцями, решту групуємо «Інші X ×n». */
const MAX_BARS = 20;

const ZONE_FILL: Record<'A' | 'B' | 'C', string> = {
  A: 'rgba(41, 115, 51, 0.08)',
  B: 'rgba(252, 163, 17, 0.10)',
  C: 'rgba(115, 115, 115, 0.06)',
};

const BAR_FILL: Record<'A' | 'B' | 'C', string> = {
  A: '#5f6f46',
  B: '#c5b87c',
  C: '#b4b8bf',
};

type ChartBar = {
  key: string;
  label: string;
  title: string;
  qty: number;
  cumPct: number;
  cls: 'A' | 'B' | 'C';
  isGroup: boolean;
};

function buildBars(items: AbcTurnoverItem[]): ChartBar[] {
  const toBar = (item: AbcTurnoverItem): ChartBar => ({
    key: String(item.product_id),
    label: item.sku_code.length > 9 ? `${item.sku_code.slice(0, 8)}…` : item.sku_code,
    title: `${item.sku_code} · ${item.product_name}`,
    qty: Number(item.shipped_quantity),
    cumPct: Number(item.cumulative_share) * 100,
    cls: item.abc_class,
    isGroup: false,
  });

  if (items.length <= MAX_BARS) {
    return items.map(toBar);
  }

  const bars: ChartBar[] = items.slice(0, MAX_BARS).map(toBar);
  const rest = items.slice(MAX_BARS);
  for (const cls of ['A', 'B', 'C'] as const) {
    const groupItems = rest.filter((item) => item.abc_class === cls);
    if (groupItems.length === 0) continue;
    const quantity = groupItems.reduce((sum, item) => sum + Number(item.shipped_quantity), 0);
    const last = groupItems[groupItems.length - 1];
    bars.push({
      key: `group-${cls}`,
      label: `Інші ${cls} ×${groupItems.length}`,
      title: `Інші товари класу ${cls} (${groupItems.length})`,
      qty: quantity,
      cumPct: Number(last.cumulative_share) * 100,
      cls,
      isGroup: true,
    });
  }
  return bars;
}

export function ParetoLegend() {
  return (
    <div className={styles.legend}>
      <span className={styles.legendItem}>
        <span className={styles.legendBar} />
        Відвантажено, од.
      </span>
      <span className={styles.legendItem}>
        <span className={styles.legendLine} />
        Накопичувальна частка, %
      </span>
      <span className={styles.legendItem}>
        <span className={styles.legendDash} />
        Межі 80 % / 95 %
      </span>
    </div>
  );
}

/** Діаграма Парето: стовпці обороту + кумулятивна крива та зони класів A / B / C (екрани 2, 3). */
export function ParetoChart({ items }: { items: AbcTurnoverItem[] }) {
  const [hoveredIndex, setHoveredIndex] = useState<number | null>(null);

  if (items.length === 0) {
    return null;
  }

  const bars = buildBars(items);
  const maxQty = Math.max(...bars.map((bar) => bar.qty), 1);
  const stepW = PLOT_W / bars.length;
  const barW = Math.min(44, Math.max(12, stepW * 0.62));
  // Коли стовпців багато, підписуємо кожен n-й SKU, щоб підписи не накладалися
  const labelStride = Math.max(1, Math.ceil(bars.length / 12));

  // Суцільні зони класів A, B, C для підсвічування фону
  const zones: Array<{ cls: 'A' | 'B' | 'C'; start: number; end: number }> = [];
  bars.forEach((bar, index) => {
    const prev = zones[zones.length - 1];
    if (prev && prev.cls === bar.cls) {
      prev.end = index;
    } else {
      zones.push({ cls: bar.cls, start: index, end: index });
    }
  });

  const points = bars.map((bar, index) => {
    const cx = PAD.left + index * stepW + stepW / 2;
    const cumPct = Math.min(100, Math.max(0, bar.cumPct));
    const cy = PAD.top + PLOT_H * (1 - cumPct / 100);
    return { cx, cy, cumPct };
  });

  const polylinePoints = points.map((p) => `${p.cx},${p.cy}`).join(' ');
  const y80 = PAD.top + PLOT_H * 0.2;
  const y95 = PAD.top + PLOT_H * 0.05;
  const hovered = hoveredIndex !== null ? bars[hoveredIndex] : null;
  const hoveredPoint = hoveredIndex !== null ? points[hoveredIndex] : null;

  return (
    <div className={styles.wrapper}>
      <svg
        viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
        className={styles.svg}
        role="img"
        aria-label="Парето-діаграма оборотності товарів за класами A, B, C"
      >
        {/* Зони класів на фоні */}
        {zones.map((zone) => {
          const x = PAD.left + zone.start * stepW;
          const w = (zone.end - zone.start + 1) * stepW;
          return (
            <rect
              key={`${zone.cls}-${zone.start}`}
              x={x}
              y={PAD.top}
              width={w}
              height={PLOT_H}
              fill={ZONE_FILL[zone.cls]}
            />
          );
        })}

        {/* Сітка та підписи осей Y */}
        {[0, 25, 50, 75, 100].map((pct) => {
          const y = PAD.top + PLOT_H * (1 - pct / 100);
          const qtyTick = Math.round((maxQty * pct) / 100);
          return (
            <g key={pct}>
              <line
                x1={PAD.left}
                y1={y}
                x2={WIDTH - PAD.right}
                y2={y}
                className={pct === 0 ? styles.axisLine : styles.gridLine}
              />
              <text x={PAD.left - 8} y={y + 4} textAnchor="end" className={styles.axisLabel}>
                {formatNumber(qtyTick)}
              </text>
              <text x={WIDTH - PAD.right + 8} y={y + 4} textAnchor="start" className={styles.axisLabel}>
                {pct}%
              </text>
            </g>
          );
        })}

        {/* Опорні лінії Парето 80% і 95% */}
        <line x1={PAD.left} y1={y80} x2={WIDTH - PAD.right} y2={y80} className={styles.paretoLine} />
        <line x1={PAD.left} y1={y95} x2={WIDTH - PAD.right} y2={y95} className={styles.paretoLine} />

        {/* Стовпці товарів */}
        {bars.map((bar, index) => {
          const barH = Math.max(bar.qty > 0 ? 3 : 0, (bar.qty / maxQty) * PLOT_H);
          const x = PAD.left + index * stepW + (stepW - barW) / 2;
          const y = PAD.top + PLOT_H - barH;
          const labelX = PAD.left + index * stepW + stepW / 2;
          const isHovered = hoveredIndex === index;

          return (
            <g
              key={bar.key}
              onMouseEnter={() => setHoveredIndex(index)}
              onMouseLeave={() => setHoveredIndex(null)}
              className={styles.barGroup}
            >
              <rect x={PAD.left + index * stepW} y={PAD.top} width={stepW} height={PLOT_H} fill="transparent" />
              <rect
                x={x}
                y={y}
                width={barW}
                height={barH}
                rx={4}
                fill={BAR_FILL[bar.cls]}
                opacity={hoveredIndex === null || isHovered ? 1 : 0.65}
              />
              {index % labelStride === 0 && (
                <text x={labelX} y={HEIGHT - 14} textAnchor="middle" className={styles.xLabel}>
                  {bar.label}
                </text>
              )}
            </g>
          );
        })}

        {/* Кумулятивна крива */}
        {points.length > 1 && <polyline points={polylinePoints} className={styles.curve} />}
        {points.map((pt, index) => (
          <circle
            key={bars[index].key}
            cx={pt.cx}
            cy={pt.cy}
            r={hoveredIndex === index ? 5 : 3.5}
            className={styles.dot}
            onMouseEnter={() => setHoveredIndex(index)}
            onMouseLeave={() => setHoveredIndex(null)}
          />
        ))}
      </svg>

      {hovered && hoveredPoint && (
        <div
          className={styles.tooltip}
          style={{
            left: `${(hoveredPoint.cx / WIDTH) * 100}%`,
          }}
        >
          <div className={styles.tooltipTitle}>{hovered.title}</div>
          <div className={styles.tooltipRow}>
            <span>Клас {hovered.cls}</span>
            <span>{formatNumber(hovered.qty)} од.</span>
          </div>
          <div className={styles.tooltipRow}>
            <span>{hovered.isGroup ? 'У групі' : 'Накоп.'}</span>
            <span>{hovered.cumPct.toFixed(1).replace('.', ',')} %</span>
          </div>
        </div>
      )}
    </div>
  );
}