import os
from datetime import date
from typing import Any, Iterator, Tuple

import pytest

from app.core import config
from app.core.config import get_db_connection
from app.repositories.rundown_repository import RundownRepository
from app.schemas.rundown import PlanSemanalItemConfirm

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

ANIO, MES = 2027, 3
PRODUCTO = "T10-PROD"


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


@pytest.fixture
def limpieza() -> Iterator[None]:
    yield
    _exec("DELETE FROM dbo.rundown_plan_semanal_linea WHERE id_producto = ?", (PRODUCTO,))
    _exec("DELETE FROM dbo.produccion_planificada WHERE id_producto = ?", (PRODUCTO,))
    _exec("DELETE FROM dbo.rundown_calendario_laboral WHERE fecha >= '2027-03-01' AND fecha < '2027-04-01'")
    _exec("DELETE FROM dbo.producto WHERE id_producto = ?", (PRODUCTO,))


def test_calendario_no_cambia_suma_del_mes_tentativo(limpieza):
    repo = RundownRepository()
    _exec("IF NOT EXISTS (SELECT 1 FROM dbo.producto WHERE id_producto = ?) INSERT INTO dbo.producto (id_producto, nombre, descripcion, sector, activo) VALUES (?, ?, ?, 'T10', 1)", (PRODUCTO, PRODUCTO, PRODUCTO, PRODUCTO))
    repo.save_plan_semanal_linea(1, [PlanSemanalItemConfirm(sd="SD1", id_producto=PRODUCTO, fecha=date(ANIO, MES, 2), cantidad=10)])
    antes = _fetch("SELECT SUM(cantidad_planificada) FROM dbo.produccion_planificada WHERE fecha >= '2027-03-01' AND fecha < '2027-04-01'")[0]
    repo.save_calendario_dias_con_suministro(
        ANIO, MES, [(date(ANIO, MES, 3), True, None, 1.0), (date(ANIO, MES, 6), False, None, 1.0)]
    )
    despues = _fetch("SELECT SUM(cantidad_planificada) FROM dbo.produccion_planificada WHERE fecha >= '2027-03-01' AND fecha < '2027-04-01'")[0]
    assert antes == despues


def test_plan_semanal_confirmado_dos_veces_no_duplica(limpieza):
    repo = RundownRepository()
    items = [PlanSemanalItemConfirm(sd="SD1", id_producto=PRODUCTO, fecha=date(ANIO, MES, 2), cantidad=10)]
    repo.save_plan_semanal_linea(1, items)
    primero = _fetch("SELECT COUNT(*) FROM dbo.rundown_plan_semanal_linea WHERE id_producto = ?", (PRODUCTO,))[0]
    repo.save_plan_semanal_linea(1, items)
    segundo = _fetch("SELECT COUNT(*) FROM dbo.rundown_plan_semanal_linea WHERE id_producto = ?", (PRODUCTO,))[0]
    assert primero == segundo == 1
