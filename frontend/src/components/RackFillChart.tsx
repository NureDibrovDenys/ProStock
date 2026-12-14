import { ArrowRight, Layers, TriangleAlert, X } from 'lucide-react';
import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import type { DashboardRackFill } from '../api/types';
import { FILL_STATUS_LABELS, getFillLevel } from '../lib/abc';
import { cx } from '../lib/cx';
import { formatNumber } from '../lib/format';
import { Button } from './Button';
import styles from './RackFillChart.module.css';

const Y_TICKS = [100, 75, 50, 25, 0] as const;

export function RackFillLegend() {
  return (
    <div className={styles.legend} aria-label="Пороги заповненості">
      <span className={styles.legendItem}>
        <span className={cx(styles.legendDot, styles.normal)} />
        до 70%
      </span>
      <span className={styles.legendItem}>
        <span className={cx(styles.legendDot, styles.high)} />
        70–90%
      </span>
      <span className={styles.legendItem}>
        <span className={cx(styles.legendDot, styles.critical)} />
        понад 90%
      </span>
    </div>
  );
}

/** Стовпчикова діаграма заповненості стелажів з поповером деталей (екрани 1, 4, 5). */
export function RackFillChart({ data }: { data: DashboardRackFill[] }) {
  const [selectedCode, setSelectedCode] = useState<string | null>(null);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!selectedCode) return;
    const onPointerDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setSelectedCode(null);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setSelectedCode(null);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [selectedCode]);

  if (data.length === 0) {
    return (
      <div className={styles.empty}>
        <span className={styles.emptyIcon} aria-hidden>
          <Layers size={22} />
        </span>
        <p className={styles.emptyTitle}>Стелажів ще немає — створіть мапу складу</p>
        <p className={styles.emptyHint}>Після створення мапи тут з&apos;являться індикатори заповненості.</p>
        <Button to="/warehouse" className={styles.emptyAction}>
          Відкрити мапу
        </Button>
      </div>
    );
  }

  return (
    <div ref={rootRef} className={styles.container}>
      <div className={styles.scroll}>
        <div className={styles.plotArea}>
          <div className={styles.gridLines} aria-hidden>
            {Y_TICKS.map((tick) => (
              <div key={tick} className={styles.gridRow}>
                <span className={styles.gridLabel}>{tick}%</span>
                <span className={styles.gridLine} />
              </div>
            ))}
          </div>

          <div className={styles.plot}>
            {data.map((rack, index) => {
              const percent = Math.min(100, Math.max(0, Math.round(rack.fill_percent)));
              const level = getFillLevel(rack.fill_percent);
              const isSelected = selectedCode === rack.rack_code;
              const alignRight = index >= Math.floor(data.length / 2) && data.length > 2;
              const statusLabel = rack.overloaded ? 'Перевантаження' : FILL_STATUS_LABELS[level];
              const freeVolumeM3 = Math.max(0, rack.total_volume_m3 - rack.used_volume_m3);
              const weightLevel = getFillLevel(rack.weight_fill_percent);

              return (
                <div key={rack.rack_code} className={styles.columnWrap}>
                  <button
                    type="button"
                    className={cx(styles.column, isSelected && styles.columnActive)}
                    aria-expanded={isSelected}
                    aria-label={`Стелаж ${rack.rack_code}: ${percent}%, ${statusLabel}`}
                    onClick={() => setSelectedCode((prev) => (prev === rack.rack_code ? null : rack.rack_code))}
                  >
                    <span className={styles.bars}>
                      <span className={styles.value}>{percent}%</span>
                      <span
                        className={cx(styles.bar, styles[level])}
                        style={{ height: `${Math.max(percent, percent > 0 ? 3 : 0)}%` }}
                      />
                    </span>
                    <span className={styles.label}>{rack.rack_code}</span>
                  </button>

                  {isSelected && (
                    <div
                      className={cx(styles.popover, alignRight ? styles.popoverLeft : styles.popoverRight)}
                      role="dialog"
                      aria-label={`Деталі стелажа ${rack.rack_code}`}
                    >
                      <div className={styles.popoverHeader}>
                        <span className={styles.popoverTitle}>
                          Стелаж {rack.rack_code} · {percent} % заповнено
                        </span>
                        <button
                          type="button"
                          className={styles.popoverClose}
                          aria-label="Закрити підказку"
                          onClick={() => setSelectedCode(null)}
                        >
                          <X size={15} />
                        </button>
                      </div>

                      <div className={cx(styles.statusBadge, styles[`badge_${rack.overloaded ? 'critical' : level}`])}>
                        {(level !== 'normal' || rack.overloaded) && <TriangleAlert size={13} aria-hidden />}
                        {statusLabel}
                      </div>

                      <dl className={styles.metrics}>
                        <div className={styles.metricRow}>
                          <dt>Зайнятий об&apos;єм</dt>
                          <dd>{formatNumber(Number(rack.used_volume_m3.toFixed(2)))} м³</dd>
                        </div>
                        <div className={styles.metricRow}>
                          <dt>Вільний об&apos;єм</dt>
                          <dd>{formatNumber(Number(freeVolumeM3.toFixed(2)))} м³</dd>
                        </div>
                        <div className={styles.metricRow}>
                          <dt>Вага</dt>
                          <dd>
                            {formatNumber(Number(rack.used_weight_kg.toFixed(0)))} з{' '}
                            {formatNumber(Number(rack.total_max_weight_kg.toFixed(0)))} кг
                          </dd>
                        </div>
                        <div className={styles.weightTrack} aria-hidden>
                          <span
                            className={cx(styles.weightFill, styles[weightLevel])}
                            style={{ width: `${Math.min(100, Math.max(0, rack.weight_fill_percent))}%` }}
                          />
                        </div>
                        <div className={styles.metricRow}>
                          <dt>Полиць зайнято</dt>
                          <dd>
                            {rack.shelves_used} з {rack.shelves_count}
                          </dd>
                        </div>
                      </dl>

                      <Link to={`/warehouse/racks/${encodeURIComponent(rack.rack_code)}`} className={styles.popoverCta}>
                        Відкрити стелаж
                        <ArrowRight size={14} aria-hidden />
                      </Link>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      </div>
    </div>
  );
}
