import { downloadFile, request } from './client';
import type { StockBatch, StockItemDetails, StockList, StockQuery } from './types';

const STOCK_ITEMS = '/stock/items';

const filterParams = (query: StockQuery) => ({
  warehouse_id: query.warehouse_id,
  search: query.search,
  inbound_order_id: query.inbound_order_id,
  category_id: query.category_id,
  availability: query.availability,
});

/** GET /api/v1/stock/items - залишки складу з пошуком, фільтрами та підсумками. */
export const getStockItems = (query: StockQuery) =>
  request<StockList>(STOCK_ITEMS, {
    query: { ...filterParams(query), page: query.page, page_size: query.page_size },
  });

/** GET /api/v1/stock/items/{product_id} - розміщення товару на полицях і резерви. */
export const getStockItem = (productId: number, warehouseId: number) =>
  request<StockItemDetails>(`${STOCK_ITEMS}/${productId}`, { query: { warehouse_id: warehouseId } });

/** GET /api/v1/stock/batches - партії (прихідні накладні), товар з яких зараз на складі. */
export const getStockBatches = (warehouseId: number) =>
  request<StockBatch[]>('/stock/batches', { query: { warehouse_id: warehouseId } });

/** GET /api/v1/stock/items/export - CSV або Excel з тими самими фільтрами, що й у таблиці. */
export const exportStock = (format: 'csv' | 'xlsx', query: StockQuery) =>
  downloadFile(`${STOCK_ITEMS}/export`, {
    query: { ...filterParams(query), format },
    fallbackFilename: `stock.${format}`,
  });
