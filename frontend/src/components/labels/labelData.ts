import type { LpnContainer, Shelf } from '../../api/types';
import { formatNumber } from '../../lib/format';

/**
 * Дані однієї етикетки. `qr` кодується в QR-код і дублюється текстом під ним,
 * щоб код можна було ввести вручну, якщо сканер не прочитає мітку.
 */
export interface LabelData {
  qr: string;
  /** Тип мітки дрібним шрифтом над заголовком: «Полиця», «LPN». */
  kind: string;
  title: string;
  lines: string[];
}

export function shelfLabel(shelf: Pick<Shelf, 'qr' | 'shelf_code'>, rackCode: string): LabelData {
  return {
    qr: shelf.qr,
    kind: 'Полиця',
    title: shelf.shelf_code,
    lines: [`Стелаж ${rackCode}`],
  };
}

/**
 * Розташування полиці для підпису. Коди полиць бувають і короткими («1»), і з кодом
 * стелажа всередині («R-2-1»): у другому випадку стелаж окремо не дублюємо.
 * Межа після коду стелажа обов'язкова, щоб «R-21-1» не вважалась полицею стелажа «R-2».
 */
export function shelfLocation(rackCode: string | null, shelfCode: string): string {
  if (!rackCode) return shelfCode;
  const rack = rackCode.toLowerCase();
  const shelf = shelfCode.toLowerCase();
  const includesRack = shelf === rack || (shelf.startsWith(rack) && /[-_./ ]/.test(shelf.charAt(rack.length)));
  return includesRack ? shelfCode : `${rackCode} · ${shelfCode}`;
}

/**
 * Етикетка коробки. Заголовок - назва товару: код LPN і так надруковано під QR,
 * а комірнику на полиці важливіше одразу бачити, що в коробці.
 */
export function lpnLabel(lpn: LpnContainer, orderNumber: string): LabelData {
  const lines = [lpn.sku_code];
  if (lpn.quantity !== null) lines.push(`К-сть: ${formatNumber(Number(lpn.quantity))}`);
  if (lpn.shelf_code) lines.push(`Полиця ${shelfLocation(lpn.rack_code, lpn.shelf_code)}`);
  lines.push(orderNumber);

  return { qr: lpn.qr, kind: 'LPN', title: lpn.product_name, lines };
}
