import asyncio
import os
import sys
from pathlib import Path
from sqlalchemy import inspect, text

BACKEND_DIR = Path("/app") if Path("/app/app").is_dir() else Path(r"C:\ProStock\ProStock\backend")
sys.path.insert(0, str(BACKEND_DIR))
os.chdir(BACKEND_DIR)

from app.core.db import engine


async def cleanup_all_syscheck() -> None:
    async with engine.begin() as conn:
        schema_info = await conn.run_sync(
            lambda sc: {
                t: inspect(sc).get_columns(t)
                for t in inspect(sc).get_table_names()
            }
        )
        table_cols = {t: {c["name"] for c in cols} for t, cols in schema_info.items()}

        def col(table: str, *candidates: str) -> str | None:
            for c in candidates:
                if c in table_cols.get(table, set()):
                    return c
            return None

        async def find_ids_by_tag(table: str, pk_col: str) -> list[int]:
            if table not in schema_info or pk_col not in table_cols[table]:
                return []
            str_cols = [
                c["name"]
                for c in schema_info[table]
                if any(k in str(c["type"]).upper() for k in ("CHAR", "TEXT", "STRING"))
            ]
            if not str_cols:
                return []
            where_clause = " OR ".join(f'"{c}" ILIKE \'%SYSCHECK-%\'' for c in str_cols)
            res = await conn.execute(text(f'SELECT "{pk_col}" FROM "{table}" WHERE {where_clause}'))
            return [row[0] for row in res.fetchall()]

        wh_ids = await find_ids_by_tag("warehouse", "warehouse_id")
        user_ids = await find_ids_by_tag("user", "user_id")
        prod_ids = await find_ids_by_tag("product", "product_id")
        cat_ids = await find_ids_by_tag("category", "category_id")
        sup_ids = await find_ids_by_tag("supplier", "supplier_id")
        rec_ids = await find_ids_by_tag("recipient", "recipient_id")
        inb_ids = await find_ids_by_tag("inbound_order", "inbound_order_id")
        out_ids = await find_ids_by_tag("outbound_order", "outbound_order_id")

        print(
            f"Знайдено залишків: склади={len(wh_ids)}, користувачі={len(user_ids)}, "
            f"товари={len(prod_ids)}, категорії={len(cat_ids)}, постачальники={len(sup_ids)}, "
            f"отримувачі={len(rec_ids)}, прихідні={len(inb_ids)}, вихідні={len(out_ids)}"
        )

        if not any([wh_ids, user_ids, prod_ids, cat_ids, sup_ids, rec_ids, inb_ids, out_ids]):
            print("Тестових даних SYSCHECK-* у базі не залишилося.")
            return

        # 1. Логи та рухи товарів
        if "audit_log" in table_cols and user_ids:
            ucol = col("audit_log", "user_id", "created_by_user_id")
            if ucol:
                await conn.execute(text(f"DELETE FROM audit_log WHERE {ucol} = ANY(:ids)"), {"ids": user_ids})

        if "stock_movement" in table_cols:
            if wh_ids:
                await conn.execute(text("DELETE FROM stock_movement WHERE warehouse_id = ANY(:ids)"), {"ids": wh_ids})
            if prod_ids:
                await conn.execute(text("DELETE FROM stock_movement WHERE product_id = ANY(:ids)"), {"ids": prod_ids})

        # 2. Резерви залишків
        if "stock_reservation" in table_cols:
            if wh_ids:
                await conn.execute(
                    text(
                        "DELETE FROM stock_reservation WHERE stock_item_id IN "
                        "(SELECT stock_item_id FROM stock_item WHERE warehouse_id = ANY(:ids))"
                    ),
                    {"ids": wh_ids},
                )
            if out_ids:
                oi_pk = col("outbound_order_item", "outbound_order_item_id", "item_id")
                sr_oi = col("stock_reservation", "outbound_order_item_id")
                if oi_pk and sr_oi:
                    await conn.execute(
                        text(
                            f"DELETE FROM stock_reservation WHERE {sr_oi} IN "
                            f"(SELECT {oi_pk} FROM outbound_order_item WHERE outbound_order_id = ANY(:ids))"
                        ),
                        {"ids": out_ids},
                    )

        # 3. Складські завдання (Put-Away / Picking)
        wt_pk = col("warehouse_task", "warehouse_task_id", "task_id") or "warehouse_task_id"
        step_fk = col("warehouse_task_step", "warehouse_task_id", "task_id")
        asg_fk = col("warehouse_task_assignee", "warehouse_task_id", "task_id")

        if wh_ids:
            if step_fk:
                await conn.execute(
                    text(
                        f"DELETE FROM warehouse_task_step WHERE {step_fk} IN "
                        f"(SELECT {wt_pk} FROM warehouse_task WHERE warehouse_id = ANY(:ids))"
                    ),
                    {"ids": wh_ids},
                )
            if asg_fk:
                await conn.execute(
                    text(
                        f"DELETE FROM warehouse_task_assignee WHERE {asg_fk} IN "
                        f"(SELECT {wt_pk} FROM warehouse_task WHERE warehouse_id = ANY(:ids))"
                    ),
                    {"ids": wh_ids},
                )
            await conn.execute(text("DELETE FROM warehouse_task WHERE warehouse_id = ANY(:ids)"), {"ids": wh_ids})

        # 4. Залишки та LPN-контейнери
        if wh_ids:
            await conn.execute(text("DELETE FROM stock_item WHERE warehouse_id = ANY(:ids)"), {"ids": wh_ids})
            await conn.execute(text("DELETE FROM lpn_container WHERE warehouse_id = ANY(:ids)"), {"ids": wh_ids})
        if prod_ids:
            await conn.execute(text("DELETE FROM stock_item WHERE product_id = ANY(:ids)"), {"ids": prod_ids})

        # 5. Накладні (вихідні та прихідні)
        if out_ids:
            await conn.execute(text("DELETE FROM outbound_order_item WHERE outbound_order_id = ANY(:ids)"), {"ids": out_ids})
            await conn.execute(text("DELETE FROM outbound_order WHERE outbound_order_id = ANY(:ids)"), {"ids": out_ids})
        if inb_ids:
            await conn.execute(text("DELETE FROM inbound_order_item WHERE inbound_order_id = ANY(:ids)"), {"ids": inb_ids})
            await conn.execute(text("DELETE FROM inbound_order WHERE inbound_order_id = ANY(:ids)"), {"ids": inb_ids})

        # 6. Полиці, стелажі та карта складу
        if wh_ids:
            await conn.execute(
                text("DELETE FROM shelf WHERE rack_id IN (SELECT rack_id FROM rack WHERE warehouse_id = ANY(:ids))"),
                {"ids": wh_ids},
            )
            await conn.execute(text("DELETE FROM rack WHERE warehouse_id = ANY(:ids)"), {"ids": wh_ids})
            for topo_tbl in (
                "zone",
                "warehouse_grid",
                "warehouse_entry_point",
                "warehouse_obstacle",
                "warehouse_partition",
                "warehouse_wall",
            ):
                if topo_tbl in table_cols:
                    await conn.execute(text(f"DELETE FROM {topo_tbl} WHERE warehouse_id = ANY(:ids)"), {"ids": wh_ids})

        # 7. Каталог та довідники
        if prod_ids:
            await conn.execute(text("DELETE FROM product WHERE product_id = ANY(:ids)"), {"ids": prod_ids})
        if cat_ids:
            await conn.execute(text("DELETE FROM category WHERE category_id = ANY(:ids)"), {"ids": cat_ids})
        if sup_ids:
            await conn.execute(text("DELETE FROM supplier WHERE supplier_id = ANY(:ids)"), {"ids": sup_ids})
        if rec_ids:
            await conn.execute(text("DELETE FROM recipient WHERE recipient_id = ANY(:ids)"), {"ids": rec_ids})

        # 8. Користувачі, токени та склади
        if user_ids:
            if "refresh_token" in table_cols:
                await conn.execute(text("DELETE FROM refresh_token WHERE user_id = ANY(:ids)"), {"ids": user_ids})
            await conn.execute(text('DELETE FROM "user" WHERE user_id = ANY(:ids)'), {"ids": user_ids})
        if wh_ids:
            await conn.execute(text("DELETE FROM warehouse WHERE warehouse_id = ANY(:ids)"), {"ids": wh_ids})

        print("Усі залишкові тестові дані SYSCHECK-* успішно видалено.")


async def main() -> None:
    try:
        await cleanup_all_syscheck()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())