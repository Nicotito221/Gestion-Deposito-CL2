import os
from datetime import date, timedelta
from typing import Any, Dict, Iterator, Tuple

import pytest

from app.core import config
from app.core.config import get_db_connection
from app.core.time import get_fecha_operativa_stock
from app.repositories.rundown_repository import RundownRepository

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")


@pytest.fixture(autouse=True)
def solo_base_de_prueba():
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")


def _fetch(sql: str, params: Tuple[Any, ...] = ()) -> Any:
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(sql, params)
        return cursor.fetchone()
    finally:
        cursor.close()
        conn.close()


def _exec(sql: str, params: Tuple[Any, ...] = ()) -> None:
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(sql, params)
        conn.commit()
    finally:
        cursor.close()
        conn.close()


def _stock_deposito(id_material: str) -> Tuple[float, float]:
    row = _fetch(
        "SELECT ISNULL(stock_actual, 0.0), ISNULL(stock_planta, 0.0) FROM dbo.stock_deposito WHERE id_material = ?",
        (id_material,),
    )
    return (float(row[0]), float(row[1])) if row else (0.0, 0.0)


@pytest.fixture
def parametro() -> Iterator[Dict[str, Any]]:
    row = _fetch(
        """
        SELECT TOP 1 m.id_parametro, m.id_proveedor, m.id_material, m.fecha_stock_inicial,
               m.stock_inicial_planta, m.stock_inicial_total, m.stock_inicial_referencia
        FROM dbo.rundown_parametro_material m
        JOIN dbo.proveedor p ON p.id_proveedor = m.id_proveedor
        WHERE m.activo = 1 AND ISNULL(p.deposito_en_planta, 0) = 0
        """
    )
    if not row:
        pytest.skip("sin parámetros activos")
    original = {
        "id_parametro": int(row[0]),
        "id_proveedor": int(row[1]),
        "id_material": str(row[2]),
        "fecha": row[3],
        "planta": row[4],
        "total": row[5],
        "ref": row[6],
        "stock": _stock_deposito(str(row[2])),
    }
    yield original
    _exec(
        "DELETE FROM dbo.rundown_stock_ajuste WHERE id_parametro = ? AND fecha IN (?, ?)",
        (original["id_parametro"], get_fecha_operativa_stock() - timedelta(days=10), date(2026, 12, 2)),
    )
    _exec(
        """
        UPDATE dbo.rundown_parametro_material
        SET fecha_stock_inicial = ?, stock_inicial_planta = ?, stock_inicial_total = ?, stock_inicial_referencia = ?
        WHERE id_parametro = ?
        """,
        (original["fecha"], original["planta"], original["total"], original["ref"], original["id_parametro"]),
    )
    _exec(
        "UPDATE dbo.stock_deposito SET stock_actual = ?, stock_planta = ? WHERE id_material = ?",
        (original["stock"][0], original["stock"][1], original["id_material"]),
    )


def test_ajuste_de_hace_10_dias_no_cambia_stock_deposito(parametro: Dict[str, Any]):
    repo = RundownRepository()
    antes = _stock_deposito(parametro["id_material"])
    repo.upsert_stock_ajuste(
        id_parametro=parametro["id_parametro"],
        id_proveedor=parametro["id_proveedor"],
        id_material=parametro["id_material"],
        fecha=get_fecha_operativa_stock() - timedelta(days=10),
        tipo_stock="total",
        stock_ajustado=antes[0] + antes[1] + 123.0,
    )
    assert _stock_deposito(parametro["id_material"]) == antes


def test_borrar_planta_conserva_el_ajuste_total_del_mismo_dia(parametro: Dict[str, Any]):
    repo = RundownRepository()
    fecha = get_fecha_operativa_stock() - timedelta(days=10)
    for tipo in ("planta", "total"):
        repo.upsert_stock_ajuste(
            id_parametro=parametro["id_parametro"],
            id_proveedor=parametro["id_proveedor"],
            id_material=parametro["id_material"],
            fecha=fecha,
            tipo_stock=tipo,
            stock_ajustado=50.0,
            stock_planta=50.0 if tipo == "planta" else None,
            stock_cl2=None,
        )
    repo.delete_stock_ajuste(parametro["id_parametro"], fecha, "planta")
    quedan = _fetch(
        "SELECT COUNT(*) FROM dbo.rundown_stock_ajuste WHERE id_parametro = ? AND fecha = ? AND tipo_stock = 'total'",
        (parametro["id_parametro"], fecha),
    )
    assert quedan[0] == 1


def test_update_stock_inicial_guarda_la_fecha(parametro: Dict[str, Any]):
    RundownRepository().update_stock_inicial(parametro["id_parametro"], 10.0, "total", date(2026, 12, 2))
    row = _fetch(
        "SELECT fecha_stock_inicial FROM dbo.rundown_parametro_material WHERE id_parametro = ?",
        (parametro["id_parametro"],),
    )
    assert row[0] == date(2026, 12, 2)
