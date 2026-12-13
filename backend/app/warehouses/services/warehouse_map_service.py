from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import Request

from app.core.enums import AuditEventType, AuditEntityType
from app.logs import crud as audit_crud


from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.schemas import WarehouseMapUpdateSchema
from app.warehouses.services import fill_service
from app.warehouses.services.rack_shelves_service import (
    ShelfTemplate,
    ShelvesWithStockRemoved,
    sync_rack_shelves,
)
from app.warehouses.models import (
    Rack,
    Warehouse,
    WarehouseEntryPoint,
    WarehouseGrid,
    WarehouseObstacle,
    WarehousePartition,
    WarehouseWall,
    Zone,
)

_COLLECTIONS: dict[str, tuple[type, str, dict[str, str]]] = {
    "partitions": (WarehousePartition, "partition_id", {
        "start_x": "start_x",
        "start_y": "start_y",
        "end_x": "end_x",
        "end_y": "end_y",
        "thickness": "thickness",
        "height": "height",
    }),
    "obstacles": (WarehouseObstacle, "obstacle_id", {
        "obstacle_name": "name",
        "obstacle_type": "type",
        "coord_x": "x",
        "coord_y": "y",
        "width": "width",
        "length": "length",
        "rotation_angle": "rotation_angle",
        "max_height": "max_height",
    }),
    "entry_points": (WarehouseEntryPoint, "point_id", {
        "point_name": "point_name",
        "point_type": "point_type",
        "coord_x": "x",
        "coord_y": "y",
    }),
    "zones": (Zone, "zone_id", {
        "zone_name": "name",
        "zone_type": "type",
        "coord_x": "x",
        "coord_y": "y",
        "width": "width",
        "length": "length",
        "rotation_angle": "rotation_angle",
        "max_capacity_m3": "max_capacity_m3",
    }),
    "racks": (Rack, "rack_id", {
        "rack_code": "code",
        "coord_x": "x",
        "coord_y": "y",
        "width": "width",
        "length": "length",
        "rotation_angle": "rotation_angle",
        "shelves_count": "shelves_count",
        "height": "height",
        "shelf_max_weight": "shelf_max_weight",
    }),
}

_CENTS = Decimal("0.01")

def _to_angle(value: float) -> Decimal:
    
    return Decimal(str(value)).quantize(_CENTS) % 360

def _polygon_area(walls: list[WarehouseWall]) -> Decimal:
    
    pts = [(w.x, w.y) for w in sorted(walls, key=lambda w: w.vertex_order)]
    n = len(pts)
    doubled = sum(pts[i][0] * pts[(i + 1) % n][1] - pts[(i + 1) % n][0] * pts[i][1] for i in range(n))
    return (abs(doubled) / 2).quantize(_CENTS)

def _rack_fill_fields(
    rack: Rack,
    rack_fills: dict[int, "fill_service.RackFill"] | None,
) -> dict[str, Any]:
    
    if not rack_fills:
        return {
            "fill_percent": 0.0,
            "volume_fill_percent": 0.0,
            "weight_fill_percent": 0.0,
            "used_volume_m3": 0.0,
            "total_volume_m3": 0.0,
            "used_weight_kg": 0.0,
            "total_max_weight_kg": 0.0,
        }
    fill = rack_fills.get(rack.id)
    if fill is None:
        return {
            "fill_percent": 0.0,
            "volume_fill_percent": 0.0,
            "weight_fill_percent": 0.0,
            "used_volume_m3": 0.0,
            "total_volume_m3": 0.0,
            "used_weight_kg": 0.0,
            "total_max_weight_kg": 0.0,
        }
    return {
        "fill_percent": fill.volume_fill_percent,
        "volume_fill_percent": fill.volume_fill_percent,
        "weight_fill_percent": fill.weight_fill_percent,
        "used_volume_m3": round(float(fill.used_volume_m3), 4),
        "total_volume_m3": round(float(fill.total_volume_m3), 4),
        "used_weight_kg": round(float(fill.used_weight_kg), 3),
        "total_max_weight_kg": round(float(fill.total_max_weight_kg), 3),
    }

class WarehouseMapNotFound(Exception):
    pass

class RacksWithStockRemoved(Exception):
    """З мапи прибрали стелажі, на полицях яких лежить товар."""

    def __init__(self, rack_codes: list[str]):
        self.rack_codes = rack_codes
        super().__init__(
            "Не можна видалити стелажі з товаром: "
            f"{', '.join(rack_codes)}. Спершу відвантажте або перемістіть товар."
        )

async def _racks_with_stock(session: AsyncSession, racks: list[Rack]) -> list[str]:
    # Стелаж видаляється з полицями каскадом, а полиці - разом із залишками (stock_item)
    from app.stock.models import StockItem
    from app.warehouses.models import Shelf

    if not racks:
        return []
    codes = await session.scalars(
        select(Rack.code)
        .join(Shelf, Shelf.rack_id == Rack.id)
        .join(StockItem, StockItem.shelf_id == Shelf.id)
        .where(Rack.id.in_([rack.id for rack in racks]))
        .distinct()
    )
    return sorted(codes.all())

class WarehouseMapService:
    @staticmethod
    async def _load_warehouse(session: AsyncSession, warehouse_id: int, for_update: bool = False) -> Warehouse:
        query = (
            select(Warehouse)
            .where(Warehouse.id == warehouse_id)
            .options(
                selectinload(Warehouse.grids),
                selectinload(Warehouse.walls),
                *(selectinload(getattr(Warehouse, collection)) for collection in _COLLECTIONS),
                selectinload(Warehouse.racks).selectinload(Rack.shelves),
            )
        )
        if for_update:
            query = query.with_for_update(of=Warehouse)
        warehouse = await session.scalar(query)
        if warehouse is None:
            raise WarehouseMapNotFound(warehouse_id)
        return warehouse

    @classmethod
    async def get_map(cls, session: AsyncSession, warehouse_id: int) -> dict[str, Any]:
        
        warehouse = await cls._load_warehouse(session, warehouse_id)
        rack_fills = await fill_service.get_rack_fills(session, warehouse_id)
        return cls._serialize(warehouse, rack_fills)

    @classmethod
    async def save_map(
        cls,
        session: AsyncSession,
        warehouse_id: int,
        map_data: WarehouseMapUpdateSchema,
        *,
        user_id: int,
        request: Request | None = None,
    ) -> dict[str, Any]:
        
        warehouse = await cls._load_warehouse(session, warehouse_id, for_update=True)
        previous_templates = {rack.id: ShelfTemplate.of(rack) for rack in warehouse.racks}

        cls._sync_grid(warehouse, map_data)
        cls._sync_walls(warehouse, map_data)
        for collection, (model, id_field, fields) in _COLLECTIONS.items():
            existing = {obj.id: obj for obj in getattr(warehouse, collection)}
            synced = []
            for item in getattr(map_data, collection):
                obj = existing.pop(getattr(item, id_field), None) or model()
                for schema_field, attr in fields.items():
                    value = getattr(item, schema_field)
                    if schema_field == "rotation_angle":
                        value = _to_angle(value)
                    setattr(obj, attr, value)
                synced.append(obj)
            # Те, що лишилося в existing, буде видалено - стелажі з товаром не віддаємо
            if collection == "racks":
                loaded = await _racks_with_stock(session, list(existing.values()))
                if loaded:
                    raise RacksWithStockRemoved(loaded)
            setattr(warehouse, collection, synced)

        # Полиці - фактична місткість стелажа, без них розміщення товару бачить 0 м³
        await sync_rack_shelves(session, warehouse_id, warehouse.racks, previous_templates)

        if warehouse.walls:
            area = _polygon_area(warehouse.walls)
            if area > 0:
                warehouse.total_area = area

        await audit_crud.create_audit_log(
            session,
            action=AuditEventType.TOPOLOGY_UPDATED,
            user_id=user_id,
            entity_type=AuditEntityType.WAREHOUSE,
            entity_id=warehouse_id,
            details={
                "operation": "map_saved",
                "warehouse_id": warehouse_id,
                "walls_count": len(map_data.walls),
                "partitions_count": len(map_data.partitions),
                "obstacles_count": len(map_data.obstacles),
                "entry_points_count": len(map_data.entry_points),
                "zones_count": len(map_data.zones),
                "racks_count": len(map_data.racks),
            },
            request=request,
            commit=False,
        )

        await session.commit()
        rack_fills = await fill_service.get_rack_fills(session, warehouse_id)
        return cls._serialize(warehouse, rack_fills)

    @staticmethod
    def _sync_grid(warehouse: Warehouse, map_data: WarehouseMapUpdateSchema) -> None:
        
        if map_data.grid is None:
            warehouse.grids = []
            return
        grid = warehouse.grids[0] if warehouse.grids else WarehouseGrid()
        grid.cell_size = map_data.grid.cell_size
        grid.grid_width = map_data.grid.grid_width
        grid.grid_height = map_data.grid.grid_height
        warehouse.grids = [grid]

    @staticmethod
    def _sync_walls(warehouse: Warehouse, map_data: WarehouseMapUpdateSchema) -> None:
        
        existing = {wall.vertex_order: wall for wall in warehouse.walls}
        walls = []
        for vertex in map_data.walls:
            wall = existing.pop(vertex.vertex_order, None) or WarehouseWall(vertex_order=vertex.vertex_order)
            wall.x = vertex.coord_x
            wall.y = vertex.coord_y
            walls.append(wall)
        warehouse.walls = walls

    @staticmethod
    def _serialize(
        warehouse: Warehouse,
        rack_fills: dict[int, "fill_service.RackFill"] | None = None,
    ) -> dict[str, Any]:
        grid = warehouse.grids[0] if warehouse.grids else None
        result: dict[str, Any] = {
            "warehouse_id": warehouse.id,
            "grid": None if grid is None else {
                "cell_size": grid.cell_size,
                "grid_width": grid.grid_width,
                "grid_height": grid.grid_height,
            },
            "walls": [
                {"vertex_order": w.vertex_order, "coord_x": w.x, "coord_y": w.y}
                for w in sorted(warehouse.walls, key=lambda w: w.vertex_order)
            ],
        }
        for collection, (_, id_field, fields) in _COLLECTIONS.items():
            result[collection] = [
                {
                    id_field: obj.id,
                    **{schema_field: getattr(obj, attr) for schema_field, attr in fields.items()},
                    **(
                        _rack_fill_fields(obj, rack_fills)
                        if collection == "racks"
                        else {}
                    ),
                }
                for obj in sorted(getattr(warehouse, collection), key=lambda o: o.id)
            ]
        return result

    @staticmethod
    def find_path(
        warehouse_id: int,
        start: tuple[float, float],
        target: tuple[float, float],
    ) -> list[tuple[float, float]]:
        
        raise NotImplementedError("Пошук маршруту ще не реалізовано")
