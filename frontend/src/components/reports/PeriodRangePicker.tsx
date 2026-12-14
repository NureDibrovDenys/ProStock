import { Calendar, ChevronDown, ChevronLeft, ChevronRight } from 'lucide-react';
import { useEffect, useMemo, useRef, useState } from 'react';
import { cx } from '../../lib/cx';
import styles from './PeriodRangePicker.module.css';

export type PeriodSelection =
  | { mode: 'preset'; days: 7 | 30 | 90 }
  | { mode: 'month' }
  | { mode: 'custom'; dateFrom: string; dateTo: string };

const PRESETS: Array<{ days: 7 | 30 | 90; label: string }> = [
  { days: 7, label: '7 днів' },
  { days: 30, label: '30 днів' },
  { days: 90, label: '90 днів' },
];

const WEEKDAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Нд'] as const;

function toIsoDate(d: Date): string {
  const year = d.getFullYear();
  const month = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${year}-${month}-${day}`;
}

function parseIsoDate(iso: string): Date {
  const [y, m, d] = iso.split('-').map(Number);
  return new Date(y, m - 1, d);
}

function formatDisplayDate(iso: string): string {
  const d = parseIsoDate(iso);
  return new Intl.DateTimeFormat('uk-UA', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
  }).format(d);
}

export function formatPeriodLabel(selection: PeriodSelection): string {
  if (selection.mode === 'preset') {
    return `Період: ${selection.days} днів`;
  }
  if (selection.mode === 'month') {
    return 'Цей місяць';
  }
  return `${formatDisplayDate(selection.dateFrom)} – ${formatDisplayDate(selection.dateTo)}`;
}

function buildCalendarDays(monthCursor: Date): Array<{ date: Date; iso: string; inMonth: boolean }> {
  const year = monthCursor.getFullYear();
  const month = monthCursor.getMonth();
  const firstOfMonth = new Date(year, month, 1);
  // Monday = 0 ... Sunday = 6
  const startOffset = (firstOfMonth.getDay() + 6) % 7;
  const gridStart = new Date(year, month, 1 - startOffset);

  const cells: Array<{ date: Date; iso: string; inMonth: boolean }> = [];
  for (let i = 0; i < 42; i += 1) {
    const d = new Date(gridStart.getFullYear(), gridStart.getMonth(), gridStart.getDate() + i);
    cells.push({
      date: d,
      iso: toIsoDate(d),
      inMonth: d.getMonth() === month,
    });
  }
  return cells;
}

export function PeriodRangePicker({
  value,
  onChange,
}: {
  value: PeriodSelection;
  onChange: (next: PeriodSelection) => void;
}) {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  const todayIso = useMemo(() => toIsoDate(new Date()), []);
  const initialRange = useMemo(() => {
    const end = new Date();
    if (value.mode === 'custom') {
      return { from: value.dateFrom, to: value.dateTo };
    }
    if (value.mode === 'month') {
      const start = new Date(end.getFullYear(), end.getMonth(), 1);
      return { from: toIsoDate(start), to: toIsoDate(end) };
    }
    const start = new Date();
    start.setDate(end.getDate() - (value.days - 1));
    return { from: toIsoDate(start), to: toIsoDate(end) };
  }, [value]);

  const [draftFrom, setDraftFrom] = useState<string>(initialRange.from);
  const [draftTo, setDraftTo] = useState<string | null>(initialRange.to);
  const [monthCursor, setMonthCursor] = useState<Date>(() => parseIsoDate(initialRange.to));

  useEffect(() => {
    if (!open) return;
    setDraftFrom(initialRange.from);
    setDraftTo(initialRange.to);
    setMonthCursor(parseIsoDate(initialRange.to));
  }, [open, initialRange.from, initialRange.to]);

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [open]);

  const calendarDays = useMemo(() => buildCalendarDays(monthCursor), [monthCursor]);
  const monthLabel = useMemo(() => {
    const raw = new Intl.DateTimeFormat('uk-UA', { month: 'long', year: 'numeric' }).format(monthCursor);
    return raw.charAt(0).toUpperCase() + raw.slice(1);
  }, [monthCursor]);

  const draftEnd = draftTo ?? draftFrom;
  const draftDays = Math.max(
    1,
    Math.round((parseIsoDate(draftEnd).getTime() - parseIsoDate(draftFrom).getTime()) / 86_400_000) + 1,
  );

  const handleDayClick = (iso: string) => {
    if (iso > todayIso) return;
    if (!draftFrom || draftTo !== null) {
      setDraftFrom(iso);
      setDraftTo(null);
      return;
    }
    if (iso < draftFrom) {
      setDraftTo(draftFrom);
      setDraftFrom(iso);
    } else {
      setDraftTo(iso);
    }
  };

  const applyCustomRange = () => {
    const end = draftTo ?? draftFrom;
    onChange({
      mode: 'custom',
      dateFrom: draftFrom <= end ? draftFrom : end,
      dateTo: draftFrom <= end ? end : draftFrom,
    });
    setOpen(false);
  };

  const selectMonth = () => {
    onChange({ mode: 'month' });
    setOpen(false);
  };

  return (
    <div ref={rootRef} className={styles.wrap}>
      <button
        type="button"
        className={cx(styles.trigger, open && styles.triggerOpen)}
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen((prev) => !prev)}
      >
        <Calendar size={15} className={styles.triggerIcon} aria-hidden />
        <span>{formatPeriodLabel(value)}</span>
        <ChevronDown size={15} className={styles.triggerChevron} aria-hidden />
      </button>

      {open && (
        <div className={styles.popover} role="dialog" aria-label="Вибір періоду звіту">
          <div className={styles.presets}>
            {PRESETS.map((preset) => {
              const active = value.mode === 'preset' && value.days === preset.days;
              return (
                <button
                  key={preset.days}
                  type="button"
                  className={cx(styles.presetBtn, active && styles.presetActive)}
                  onClick={() => {
                    onChange({ mode: 'preset', days: preset.days });
                    setOpen(false);
                  }}
                >
                  {preset.label}
                </button>
              );
            })}
            <button
              type="button"
              className={cx(styles.presetBtn, value.mode === 'month' && styles.presetActive)}
              onClick={selectMonth}
            >
              Цей місяць
            </button>
            <span className={cx(styles.presetLabel, value.mode === 'custom' && styles.presetActive)}>
              Власний період…
            </span>
          </div>

          <div className={styles.calendar}>
            <div className={styles.calHeader}>
              <button
                type="button"
                className={styles.navBtn}
                aria-label="Попередній місяць"
                onClick={() => setMonthCursor((prev) => new Date(prev.getFullYear(), prev.getMonth() - 1, 1))}
              >
                <ChevronLeft size={15} />
              </button>
              <span className={styles.monthTitle}>{monthLabel}</span>
              <button
                type="button"
                className={styles.navBtn}
                aria-label="Наступний місяць"
                onClick={() => setMonthCursor((prev) => new Date(prev.getFullYear(), prev.getMonth() + 1, 1))}
              >
                <ChevronRight size={15} />
              </button>
            </div>

            <div className={styles.weekdays} aria-hidden>
              {WEEKDAYS.map((day) => (
                <span key={day}>{day}</span>
              ))}
            </div>

            <div className={styles.daysGrid}>
              {calendarDays.map((cell) => {
                const disabled = cell.iso > todayIso;
                const end = draftTo ?? draftFrom;
                const isStart = cell.iso === draftFrom;
                const isEnd = cell.iso === end;
                const inRange = cell.iso > draftFrom && cell.iso < end;

                return (
                  <button
                    key={cell.iso}
                    type="button"
                    disabled={disabled}
                    className={cx(
                      styles.dayBtn,
                      !cell.inMonth && styles.dayOutside,
                      inRange && styles.dayInRange,
                      (isStart || isEnd) && styles.daySelected,
                    )}
                    onClick={() => handleDayClick(cell.iso)}
                  >
                    {cell.date.getDate()}
                  </button>
                );
              })}
            </div>

            <div className={styles.calFooter}>
              <span className={styles.rangeHint}>
                {formatDisplayDate(draftFrom)} — {formatDisplayDate(draftEnd)} · {draftDays} днів
              </span>
              <button type="button" className={styles.applyBtn} onClick={applyCustomRange}>
                Застосувати
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
