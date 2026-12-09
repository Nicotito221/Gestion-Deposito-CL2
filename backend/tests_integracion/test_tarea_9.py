import os
from datetime import timedelta
from typing import Any, Dict, Iterator, Tuple

import pytest

from app.core import config
from app.core.config import get_db_connection
from app.core.time import get_argentina_today
from app.repositories.rundown_repository import RundownRepository
from app.schemas.rundown import RundownTransitoCreate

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


def _stock_planta(id_material: str) -> float:
    row = _fetch("SELECT ISNULL(stock_planta, 0.0) FROM dbo.stock_deposito WHERE id_material = ?", (id_material,))
    return float(row[0]) if row else 0.0


def _cant_ajustes(id_parametro: int) -> Tuple[int, float]:
    row = _fetch(
        "SELECT COUNT(*), ISNULL(SUM(CAST(stock_ajustado AS FLOAT)), 0.0) FROM dbo.rundown_stock_ajuste WHERE id_parametro = ?",
        (id_parametro,),
    )
    return int(row[0]), float(row[1])


@pytest.fixture
def parametro_planta() -> Iterator[Dict[str, Any]]:
    row = _fetch(
        """
        SELECT TOP 1 m.id_parametro, m.id_proveedor, m.id_material, ISNULL(p.deposito_en_planta, 0)
        FROM dbo.rundown_parametro_material m
        JOIN dbo.proveedor p ON p.id_proveedor = m.id_proveedor
        WHERE m.activo = 1
        ORDER BY ISNULL(p.deposito_en_planta, 0) DESC, m.id_parametro
        """
    )
    if not row:
        pytest.fail("no hay parametros de rundown activos en la base de prueba")
    datos = {"id_parametro": int(row[0]), "id_proveedor": int(row[1]), "id_material": str(row[2])}
    marcado_por_el_test = not bool(row[3])
    if marcado_por_el_test:
        _exec("UPDATE dbo.proveedor SET deposito_en_planta = 1 WHERE id_proveedor = ?", (datos["id_proveedor"],))
    original = _fetch("SELECT stock_planta FROM dbo.stock_deposito WHERE id_material = ?", (datos["id_material"],))
    datos["transitos"] = []
    try:
        yield datos
    finally:
        for id_transito in datos["transitos"]:
            _exec("DELETE FROM dbo.rundown_transito_arribo WHERE id_transito = ?", (id_transito,))
        if original is None:
            _exec("DELETE FROM dbo.stock_deposito WHERE id_material = ?", (datos["id_material"],))
        else:
            _exec(
                "UPDATE dbo.stock_deposito SET stock_planta = ? WHERE id_material = ?",
                (original[0], datos["id_material"]),
            )
        if marcado_por_el_test:
            _exec("UPDATE dbo.proveedor SET deposito_en_planta = 0 WHERE id_proveedor = ?", (datos["id_proveedor"],))


def test_transito_confirmado_con_deposito_en_planta_no_crea_ajustes_y_se_revierte(parametro_planta: Dict[str, Any]):
    repo = RundownRepository()
    id_material = parametro_planta["id_material"]
    stock_inicial = _stock_planta(id_material)
    ajustes_antes = _cant_ajustes(parametro_planta["id_parametro"])

    id_transito = repo.create_transito(
        RundownTransitoCreate(
            id_proveedor=parametro_planta["id_proveedor"],
            id_material=id_material,
            fecha_eta=get_argentina_today() + timedelta(days=1),
            tipo_via="Local",
            cantidad=300,
            estado="confirmado",
            destino="total",
        )
    )
    parametro_planta["transitos"].append(id_transito)

    assert _cant_ajustes(parametro_planta["id_parametro"]) == ajustes_antes
    assert _stock_planta(id_material) == pytest.approx(stock_inicial + 300)

    assert repo.delete_transito(id_transito) is True
    parametro_planta["transitos"].remove(id_transito)

    assert _stock_planta(id_material) == pytest.approx(stock_inicial)
    assert _cant_ajustes(parametro_planta["id_parametro"]) == ajustes_antes


def test_upsert_ingreso_dia_confirmado_aplica_stock_una_sola_vez(parametro_planta: Dict[str, Any]):
    repo = RundownRepository()
    id_material = parametro_planta["id_material"]
    stock_inicial = _stock_planta(id_material)
    fecha = get_argentina_today() + timedelta(days=2)
    args: Dict[str, Any] = dict(
        id_proveedor=parametro_planta["id_proveedor"],
        id_material=id_material,
        fecha_eta=fecha,
        tipo_via="Local",
        cantidad=120.0,
        estado="confirmado",
    )
    try:
        repo.upsert_ingreso_dia(**args)
        repo.upsert_ingreso_dia(**args)
        assert _stock_planta(id_material) == pytest.approx(stock_inicial + 120)

        repo.upsert_ingreso_dia(**{**args, "cantidad": 0.0})
        assert _stock_planta(id_material) == pytest.approx(stock_inicial)
    finally:
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "DELETE FROM dbo.rundown_transito_arribo WHERE id_proveedor = ? AND id_material = ? AND fecha_eta = ?",
                (parametro_planta["id_proveedor"], id_material, fecha),
            )
            conn.commit()
        finally:
            cursor.close()
            conn.close()
