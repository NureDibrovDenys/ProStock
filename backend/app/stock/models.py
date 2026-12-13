
from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
    func,
    Index,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.core.enums import LpnStatus, StockMovementType

class StockItem(Base):
    

    __tablename__ = "stock_item"

    id: Mapped[int] = mapped_column(
        "stock_item_id",
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )
    product_id: Mapped[int] = mapped_column(
        "product_id",
        BigInteger,
        ForeignKey("product.product_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    shelf_id: Mapped[int] = mapped_column(
        "shelf_id",
        BigInteger,
        ForeignKey("shelf.shelf_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    warehouse_id: Mapped[int] = mapped_column(
        "warehouse_id",
        BigInteger,
        ForeignKey("warehouse.warehouse_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    
    #звязок StockItem із LPN
    lpn_container_id: Mapped[int | None] = mapped_column(
        "lpn_container_id",
        BigInteger,
        ForeignKey("lpn_container.lpn_container_id", ondelete="RESTRICT"),
        nullable=True
    )
    
    
    quantity: Mapped[Decimal] = mapped_column(
        "quantity",
        Numeric(12, 3),
        nullable=False,
    )
    package_type: Mapped[str] = mapped_column(
        "package_type",
        String(30),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        "updated_at",
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )

    product = relationship("Product", lazy="selectin")
    shelf = relationship("Shelf", lazy="selectin")
    
    
    lpn_container: Mapped[LpnContainer | None] = relationship("LpnContainer", lazy="selectin")

    __table_args__ = (
    CheckConstraint(
        "quantity > 0",
        name="check_stock_item_quantity_positive",
    ),
    UniqueConstraint(
        "lpn_container_id",
        name="uq_stock_item_lpn_container",
    ),
    # частковий унікальний індекс
    Index(
        "uq_stock_item_legacy_shelf_product_package",
        "shelf_id",
        "product_id",
        "package_type",
        unique=True,
        postgresql_where=text("lpn_container_id IS NULL"),
    ),
)
    def __repr__(self) -> str:
        return (
            f"StockItem(id={self.id!r}, product_id={self.product_id!r}, "
            f"shelf_id={self.shelf_id!r}, quantity={self.quantity!r}),"
            f"lpn_container_id={self.lpn_container_id!r},"
            f"quantity={self.quantity!r}"
            
        )

class StockMovement(Base):
    

    __tablename__ = "stock_movement"

    id: Mapped[int] = mapped_column(
        "stock_movement_id",
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )
    product_id: Mapped[int] = mapped_column(
        "product_id",
        BigInteger,
        ForeignKey("product.product_id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    source_shelf_id: Mapped[int | None] = mapped_column(
        "source_shelf_id",
        BigInteger,
        ForeignKey("shelf.shelf_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    destination_shelf_id: Mapped[int | None] = mapped_column(
        "destination_shelf_id",
        BigInteger,
        ForeignKey("shelf.shelf_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    warehouse_id: Mapped[int] = mapped_column(
        "warehouse_id",
        BigInteger,
        ForeignKey("warehouse.warehouse_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    lpn_container_id: Mapped[int | None] = mapped_column(
        "lpn_container_id",
        BigInteger,
        ForeignKey("lpn_container.lpn_container_id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )
    quantity: Mapped[Decimal] = mapped_column(
        "quantity",
        Numeric(12, 3),
        nullable=False,
    )
    movement_type: Mapped[StockMovementType] = mapped_column(
        "movement_type",
        Enum(StockMovementType, name="stock_movement_type", native_enum=False),
        nullable=False,
    )
    order_id: Mapped[int | None] = mapped_column(
        "order_id",
        BigInteger,
        nullable=True,
    )
    created_by_user_id: Mapped[int | None] = mapped_column(
        "created_by_user_id",
        BigInteger,
        ForeignKey("user.user_id", ondelete="RESTRICT"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    
    product = relationship("Product", lazy="selectin")
    source_shelf = relationship(
        "Shelf",
        foreign_keys=[source_shelf_id],
        lazy="selectin",
    )
    destination_shelf = relationship(
        "Shelf",
        foreign_keys=[destination_shelf_id],
        lazy="selectin",
    )
    lpn_container: Mapped[LpnContainer | None] = relationship(
        "LpnContainer",
        lazy="selectin",
    )
    
    __table_args__ = (
        CheckConstraint("quantity <> 0", name="check_stock_movement_quantity_not_zero"),
        CheckConstraint(
            "source_shelf_id IS NOT NULL OR destination_shelf_id IS NOT NULL",
            name="check_stock_movement_has_shelf",
        ),
        Index(
            "idx_stock_movement_created_at",
            created_at.desc(),
        ),
        Index(
            "idx_stock_movement_product_created",
            "product_id",
            created_at.desc(),
        ),
        Index(
            "idx_stock_movement_source_shelf_created",
            "source_shelf_id",
            created_at.desc(),
        ),
        Index(
            "idx_stock_movement_dest_shelf_created",
            "destination_shelf_id",
            created_at.desc(),
        ),
    )

    def __repr__(self) -> str:
        return (
            f"StockMovement(id={self.id!r}, "
            f"product_id={self.product_id!r}, "
            f"source_shelf_id={self.source_shelf_id!r}, "
            f"destination_shelf_id={self.destination_shelf_id!r}, "
            f"lpn_container_id={self.lpn_container_id!r}, "
            f"quantity={self.quantity!r}, "
            f"type={self.movement_type!r})"
        )


class LpnContainer(Base):
    __tablename__ = "lpn_container"
    
    id: Mapped[int] = mapped_column(
        "lpn_container_id",
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )
    
    inbound_order_item_id: Mapped[int | None] = mapped_column(
        BigInteger,
        ForeignKey(
            "inbound_order_item.inbound_order_item_id",
            ondelete="SET NULL",
        ),
        nullable=True,
        index=True,
    )
    
    quantity: Mapped[Decimal | None] = mapped_column(
        Numeric(10, 2),
        nullable=True,
    )
    
    qr: Mapped[str] = mapped_column(String(255), nullable=False)
    
    warehouse_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("warehouse.warehouse_id", ondelete="CASCADE"),
        nullable=False,
        index = True,
    )
    
    shelf_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("shelf.shelf_id", ondelete = "SET NULL"),
        nullable=True,
        index = True
    )

    status: Mapped[LpnStatus] = mapped_column(
        Enum(LpnStatus, name="lpn_status", native_enum=False),
        nullable=False,
        default=LpnStatus.PLANNED,
        server_default=LpnStatus.PLANNED.name,
        index=True,
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now()
    )
    
    __table_args__ = (UniqueConstraint("qr", name = "unique_lpn_container_qr"),)
    
    
class StockReservation(Base):
    __tablename__ = "stock_reservation"
    
    id: Mapped[int] = mapped_column(
        "stock_reservation_id",
        BigInteger,
        primary_key=True,
        autoincrement=True,
    )
    stock_item_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("stock_item.stock_item_id", ondelete="RESTRICT"),
        nullable=False,
        index=True
    )
    
    outbound_order_item_id: Mapped[int] = mapped_column(
        BigInteger,
        ForeignKey("outbound_order_item.outbound_order_item_id", ondelete="RESTRICT"),
        nullable=False,
        index = True
    )
    
    quantity: Mapped[Decimal] = mapped_column(
        "quantity",
        Numeric(12,3),
        nullable=False
    )
    
    created_at: Mapped[datetime] = mapped_column(
        "created_at",
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False
    )
    
    __table_args__ = (
        CheckConstraint(
            "quantity > 0",
            name="check_stock_reservation_quantity_positive",
        ),
        UniqueConstraint(
            "stock_item_id",
            "outbound_order_item_id",
            name="uq_stock_reservation_stock_order_item",
        ),
    )

    def __repr__(self) -> str:
        return (
            f"StockReservation(id={self.id!r}, "
            f"stock_item_id={self.stock_item_id!r}, "
            f"outbound_order_item_id={self.outbound_order_item_id!r}, "
            f"quantity={self.quantity!r})"
        )
    
    