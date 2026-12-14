import { downloadFile, request } from './client';
import type { AbcTurnoverReport } from './types';

export interface TurnoverAbcOptions {
  periodDays?: number;
  dateFrom?: string;
  dateTo?: string;
  abcClass?: 'A' | 'B' | 'C';
  offset?: number;
  limit?: number;
  /** Додати до класу C товари із залишком, але без відвантажень за період. */
  includeUnshipped?: boolean;
}

function buildAbcQuery(warehouseId: number, options: TurnoverAbcOptions = {}) {
  return {
    warehouse_id: warehouseId,
    period_days: options.dateFrom && options.dateTo ? undefined : (options.periodDays ?? 30),
    date_from: options.dateFrom,
    date_to: options.dateTo,
    abc_class: options.abcClass,
    offset: options.offset,
    limit: options.limit,
    include_unshipped: options.includeUnshipped ? true : undefined,
  };
}

/** GET /reports/turnover-abc - оборотність складу за період із ABC-класами. */
export const getTurnoverAbc = (
  warehouseId: number,
  periodDaysOrOptions: number | TurnoverAbcOptions = 30,
  extra: TurnoverAbcOptions = {},
) => {
  const options: TurnoverAbcOptions =
    typeof periodDaysOrOptions === 'number' ? { ...extra, periodDays: periodDaysOrOptions } : periodDaysOrOptions;

  return request<AbcTurnoverReport>('/reports/turnover-abc', {
    query: buildAbcQuery(warehouseId, options),
  });
};

/** GET /reports/turnover-abc/export - завантаження CSV-звіту ABC. */
export const exportTurnoverAbcCsv = (warehouseId: number, options: TurnoverAbcOptions = {}) => {
  const suffix =
    options.dateFrom && options.dateTo ? `${options.dateFrom}_${options.dateTo}` : `${options.periodDays ?? 30}d`;
  return downloadFile('/reports/turnover-abc/export', {
    query: buildAbcQuery(warehouseId, options),
    fallbackFilename: `turnover-abc-w${warehouseId}-${suffix}.csv`,
  });
};
