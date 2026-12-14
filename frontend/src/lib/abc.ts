export type AbcClass = 'A' | 'B' | 'C';

export type FillLevel = 'normal' | 'high' | 'critical';

/** Поріг високої (70%) та критичної (90%) заповненості стелажа / складу. */
export const HIGH_FILL = 70;
export const CRITICAL_FILL = 90;

export function getFillLevel(percent: number): FillLevel {
  if (percent >= CRITICAL_FILL) return 'critical';
  if (percent >= HIGH_FILL) return 'high';
  return 'normal';
}

export const FILL_STATUS_LABELS: Record<FillLevel, string> = {
  normal: 'У нормі',
  high: 'Високе навантаження',
  critical: 'Переповнений',
};

export const ABC_CLASS_META: Record<
  AbcClass,
  {
    title: string;
    subtitle: string;
    hint: string;
  }
> = {
  A: {
    title: 'Клас A',
    subtitle: 'Високий оборот',
    hint: '~80% обороту',
  },
  B: {
    title: 'Клас B',
    subtitle: 'Середній оборот',
    hint: '~15% обороту',
  },
  C: {
    title: 'Клас C',
    subtitle: 'Низький оборот',
    hint: '~5% обороту',
  },
};

/** Частка у відсотках із знаком: 0.8 → «80,0 %». */
export function formatSharePercent(share: string | number, decimals = 1): string {
  return `${formatShareNumber(share, decimals)} %`;
}

/** Числове значення частки у відсотках без знака (для колонок із «%» у заголовку). */
export function formatShareNumber(share: string | number, decimals = 1): string {
  const num = Number(share) * 100;
  if (!Number.isFinite(num)) return decimals > 0 ? '0,0' : '0';
  return num.toFixed(decimals).replace('.', ',');
}

export function formatShortDate(isoOrDate: string): string {
  return new Intl.DateTimeFormat('uk-UA', {
    day: '2-digit',
    month: '2-digit',
    year: 'numeric',
  }).format(new Date(isoOrDate));
}
