import { useQuery } from '@tanstack/react-query';
import { ChevronDown } from 'lucide-react';
import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react';
import { useSearchParams } from 'react-router-dom';
import { getRacks, getWarehouseMap, listShelves } from '../api/warehouse';
import { useAuth } from '../auth/AuthContext';
import { Button } from '../components/Button';
import { MapLayers } from '../components/map/MapLayers';
import { RackPanel } from '../components/map/RackPanel';
import { ZoomControls } from '../components/map/ZoomControls';
import mapStyles from '../components/map/map.module.css';
import { fromApi, isShape, mapBounds, type ShapeObject } from '../components/map/model';
import { ErrorState, LoadingState, PageHeader } from '../components/ui';
import { useCurrentWarehouse } from '../hooks/useCurrentWarehouse';
import { useViewport } from '../hooks/useViewport';
import { useWarehouseName } from '../hooks/useWarehouse';
import { NoWarehouseState } from '../components/NoWarehouseState';
import { cx } from '../lib/cx';
import styles from './WarehousePage.module.css';

/** Номер секції стелажа (0…n-1) під точкою мапи: секції йдуть уздовж ширини, як їх малює MapLayers. */
function rackSegmentAt(rack: ShapeObject, [wx, wy]: [number, number]): number {
  const shelves = Math.max(1, rack.shelves ?? 1);
  const angle = (-rack.a * Math.PI) / 180;
  const dx = wx - rack.x;
  const dy = wy - rack.y;
  const localX = dx * Math.cos(angle) - dy * Math.sin(angle);
  const index = Math.floor(((localX + rack.w / 2) / rack.w) * shelves);
  return Math.min(shelves - 1, Math.max(0, index));
}

const LEGEND = [
  { label: 'Стіни та перегородки', className: styles.swatchRoom },
  { label: 'Стелаж', className: styles.swatchRack },
  { label: 'Перешкода', className: styles.swatchObstacle },
  { label: 'Зона приймання', className: styles.swatchInbound },
  { label: 'Зона зберігання', className: styles.swatchStorage },
  { label: 'Зона відвантаження', className: styles.swatchOutbound },
  { label: 'Точка входу', className: styles.swatchEntry },
];

export function WarehousePage() {
  const { can } = useAuth();
  // Вибір в адресі: «Назад» із журналу повертає на ту саму полицю
  const [searchParams, setSearchParams] = useSearchParams();
  const selectedRack = searchParams.get('rack');
  const selectedShelfId = Number(searchParams.get('shelf')) || null;
  const warehouseId = useCurrentWarehouse();
  const warehouseName = useWarehouseName();
  const mapQuery = useQuery({
    queryKey: ['map', warehouseId],
    enabled: warehouseId !== null,
    queryFn: () => {
      if (warehouseId === null) {
        throw new Error('Склад не призначено');
      }

      return getWarehouseMap(warehouseId);
    },
  });
  const racksQuery = useQuery({
    queryKey: ['racks', warehouseId],
    enabled: warehouseId !== null,
    queryFn: () => {
      if (warehouseId === null) {
        throw new Error('Склад не призначено');
      }

      return getRacks(warehouseId);
    },
  });

  const objs = useMemo(() => (mapQuery.data ? fromApi(mapQuery.data) : []), [mapQuery.data]);
  const fills = useMemo(
    () => Object.fromEntries((racksQuery.data ?? []).map((r) => [r.rack_code, r.fill_percent])),
    [racksQuery.data],
  );

  const shelvesQuery = useQuery({
    queryKey: ['shelves', warehouseId, selectedRack],
    enabled: warehouseId !== null && selectedRack !== null,
    queryFn: () => {
      if (warehouseId === null || selectedRack === null) {
        throw new Error('Склад не призначено');
      }

      return listShelves(warehouseId, selectedRack);
    },
  });

  const [legendOpen, setLegendOpen] = useState(selectedRack === null);

  const select = (rack: string | null, shelfId: number | null = null) => {
    const next = new URLSearchParams(searchParams);
    if (rack) next.set('rack', rack);
    else next.delete('rack');
    if (rack && shelfId) next.set('shelf', String(shelfId));
    else next.delete('shelf');
    setSearchParams(next, { replace: true });
    // Відкрили стелаж - легенда згортається, щоб дати місце вмісту полиці; закрили - розгортається
    if (Boolean(rack) !== Boolean(selectedRack)) setLegendOpen(!rack);
  };

  // Клік по секції ще не завантаженого стелажа: полицю обираємо, щойно прийде список
  const [pendingSegment, setPendingSegment] = useState<{ rack: string; index: number } | null>(null);
  useEffect(() => {
    if (!pendingSegment || pendingSegment.rack !== selectedRack || !shelvesQuery.data) return;
    const shelf = shelvesQuery.data[pendingSegment.index];
    setPendingSegment(null);
    if (shelf) select(selectedRack, shelf.shelf_id);
  }, [pendingSegment, selectedRack, shelvesQuery.data]);

  const vp = useViewport();
  const [hoveredId, setHoveredId] = useState<string | null>(null);
  const pressedId = useRef<string | null>(null);

  useEffect(() => {
    if (objs.length) vp.fitTo(mapBounds(objs));
  }, [objs]);

  const racks = objs.filter((o): o is ShapeObject => o.t === 'rack');
  const hovered = objs.find((o) => o.id === hoveredId);
  const legendRack = hovered?.t === 'rack' ? hovered : racks[0];
  const selectedRackObj = racks.find((r) => r.name === selectedRack) ?? null;
  const selectedShelfIndex = shelvesQuery.data?.findIndex((s) => s.shelf_id === selectedShelfId) ?? -1;

  const idFromEvent = (e: ReactPointerEvent) =>
    ((e.target as Element).closest('[data-id]') as SVGElement | null)?.dataset.id ?? null;

  const handlePointerDown = (e: ReactPointerEvent) => {
    pressedId.current = idFromEvent(e);
    vp.startPan(e);
  };

  const handlePointerMove = (e: ReactPointerEvent) => {
    if (vp.movePan(e)) return;
    const id = idFromEvent(e);
    const obj = objs.find((o) => o.id === id);
    setHoveredId(obj && isShape(obj) ? obj.id : null);
  };

  const handlePointerUp = (e: ReactPointerEvent) => {
    vp.endPan(e);
    const pressed = objs.find((o) => o.id === pressedId.current);
    pressedId.current = null;
    if (!pressed || pressed.t !== 'rack' || !isShape(pressed) || vp.wasDrag()) return;

    const index = rackSegmentAt(pressed, vp.toWorld(e.clientX, e.clientY));
    if (pressed.name === selectedRack && shelvesQuery.data) {
      select(pressed.name, shelvesQuery.data[index]?.shelf_id ?? null);
    } else {
      select(pressed.name);
      setPendingSegment({ rack: pressed.name, index });
    }
  };

  const isEmpty = mapQuery.isSuccess && objs.length === 0;
  if (warehouseId === null) {
    return <NoWarehouseState />;
  }
  return (
    <>
      <PageHeader
        title={`Склад ${warehouseName}`}
        subtitle="Наведіть на стелаж - побачите його заповненість. Клік по секції стелажа показує вміст полиці."
        actions={
          can('warehouse_map_write') && (
            <Button variant="secondary" to="/warehouse/edit">
              Редагувати склад
            </Button>
          )
        }
      />

      <div className={styles.layout}>
        <div className={styles.mapCard}>
          {mapQuery.isPending && <LoadingState label="Завантаження мапи…" />}
          {mapQuery.isError && <ErrorState error={mapQuery.error} onRetry={() => mapQuery.refetch()} />}

          {mapQuery.isSuccess && (
            <>
              <svg
                ref={vp.bindSvg}
                className={cx(mapStyles.svg, vp.isPanning() && mapStyles.panning)}
                style={{ cursor: hovered?.t === 'rack' ? 'pointer' : undefined }}
                onPointerDown={handlePointerDown}
                onPointerMove={handlePointerMove}
                onPointerUp={handlePointerUp}
                onPointerCancel={vp.endPan}
                onPointerLeave={() => setHoveredId(null)}
                role="img"
                aria-label={`Мапа складу ${warehouseName}`}
              >
                <MapLayers
                  objs={objs}
                  viewport={vp.viewport}
                  size={vp.size}
                  hoveredId={hoveredId}
                  selectedId={selectedRackObj?.id ?? null}
                  showGrid={false}
                  rackCaption={(r) => (fills[r.name] !== undefined ? `${fills[r.name]}%` : null)}
                  rackFill={fills}
                >
                  {selectedRackObj && selectedShelfIndex >= 0 && (
                    <ShelfHighlight rack={selectedRackObj} index={selectedShelfIndex} scale={vp.viewport.scale} />
                  )}
                </MapLayers>
              </svg>

              {isEmpty && (
                <div className={styles.empty}>
                  <p>Мапа складу порожня.</p>
                  <p>Натисніть «Редагувати склад», щоб додати контур, стелажі та зони.</p>
                </div>
              )}

              <ZoomControls
                scale={vp.viewport.scale / 22}
                onZoomIn={() => vp.zoomBy(1.25)}
                onZoomOut={() => vp.zoomBy(0.8)}
                onReset={vp.reset}
              />
            </>
          )}
        </div>

        <aside className={styles.side}>
          {selectedRack && (
            <RackPanel
              warehouseId={warehouseId}
              rackCode={selectedRack}
              fillPercent={fills[selectedRack]}
              shelvesQuery={shelvesQuery}
              selectedShelfId={selectedShelfId}
              onSelectShelf={(shelfId) => select(selectedRack, shelfId)}
              onClose={() => select(null)}
              canSeeHistory={can('audit_log_read')}
            />
          )}

          {/* Легенда завжди внизу колонки: з відкритим стелажем згорнута до заголовка, а панель гортається сама */}
          <details
            className={styles.legend}
            open={legendOpen}
            onToggle={(event) => setLegendOpen(event.currentTarget.open)}
          >
            <summary className={styles.legendTitle}>
              Легенда
              <ChevronDown size={18} className={styles.legendChevron} aria-hidden />
            </summary>
            <div className={styles.legendBody}>
              {LEGEND.map((entry) => (
                <div key={entry.label} className={styles.legendRow}>
                  <span className={cx(styles.swatch, entry.className)} />
                  {entry.label}
                </div>
              ))}
              {legendRack && (
                <p className={styles.legendNote}>
                  Стелаж {legendRack.name}{' '}
                  {fills[legendRack.name] !== undefined
                    ? `заповнений на ${fills[legendRack.name]}%`
                    : racksQuery.isError
                      ? '- дані про заповнення недоступні'
                      : '- немає даних про заповнення'}
                </p>
              )}
            </div>
          </details>
        </aside>
      </div>
    </>
  );
}

/** Обрана полиця - підсвічена секція стелажа (поверх MapLayers, у світових координатах). */
function ShelfHighlight({ rack, index, scale }: { rack: ShapeObject; index: number; scale: number }) {
  const shelves = Math.max(1, rack.shelves ?? 1);
  if (index >= shelves) return null;
  const width = rack.w / shelves;
  return (
    <g transform={`translate(${rack.x} ${rack.y}) rotate(${rack.a})`} pointerEvents="none">
      <rect
        x={-rack.w / 2 + index * width}
        y={-rack.h / 2}
        width={width}
        height={rack.h}
        fill="var(--map-acc)"
        fillOpacity=".35"
        stroke="var(--map-acc)"
        strokeWidth={2.5 / scale}
      />
    </g>
  );
}
