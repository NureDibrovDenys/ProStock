import { request } from './client';
import type { AbcTurnoverReport } from './types';

/** GET /reports/turnover-abc - оборотність складу за період із ABC-класами. */
export const getTurnoverAbc = (
  warehouseId: number,
  periodDays: number,
  options: { abcClass?: 'A' | 'B' | 'C'; limit?: number } = {},
) =>
  request<AbcTurnoverReport>('/reports/turnover-abc', {
    query: {
      warehouse_id: warehouseId,
      period_days: periodDays,
      abc_class: options.abcClass,
      limit: options.limit,
    },
  });
