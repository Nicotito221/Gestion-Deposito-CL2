import os
from datetime import date
from typing import Any, Iterator, Tuple

import pytest

from app.core import config
from app.core.config import get_db_connection
from app.repositories.rundown_repository import RundownRepository
from app.schemas.rundown import PlanSemanalItemConfirm

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

ANIO, MES = 2032, 3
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


def _exec_fetch(sql: str, params: Tuple[Any, ...] = ()) -> Any:
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(sql, params)
        fila = cursor.fetchone()
        conn.commit()
        return fila
    finally:
        cursor.close()
        conn.close()


@pytest.fixture
def limpieza() -> Iterator[int]:
    _exec(
        "IF NOT EXISTS (SELECT 1 FROM dbo.rundown_seccion WHERE codigo = 'T10') "
        "INSERT INTO dbo.rundown_seccion (codigo, nombre, descripcion, orden, activo) VALUES ('T10', 'T10', 'Prueba T10', 99, 1)"
    )
    id_seccion = int(_exec_fetch("SELECT id_seccion FROM dbo.rundown_seccion WHERE codigo = 'T10'")[0])
    yield id_seccion
    _exec("DELETE FROM dbo.rundown_plan_semanal_linea WHERE id_producto = ?", (PRODUCTO,))
    _exec("DELETE FROM dbo.produccion_planificada WHERE id_producto = ?", (PRODUCTO,))
    _exec("DELETE FROM dbo.rundown_calendario_laboral WHERE fecha >= '2032-03-01' AND fecha < '2032-04-01'")
    _exec("DELETE FROM dbo.importacion_archivo WHERE nombre_archivo = 'T10 base'")
    _exec(
        "DELETE FROM dbo.importacion_archivo WHERE nombre_archivo = "
        "'Plan Semanal ' + (SELECT nombre FROM dbo.rundown_seccion WHERE id_seccion = ?) "
        "AND NOT EXISTS (SELECT 1 FROM dbo.produccion_planificada pp WHERE pp.id_importacion = importacion_archivo.id_importacion)",
        (id_seccion,),
    )
    _exec("DELETE FROM dbo.plan_mes_diario WHERE anio = ? AND mes = ?", (ANIO, MES))
    _exec("DELETE FROM dbo.producto WHERE id_producto = ?", (PRODUCTO,))
    _exec("DELETE FROM dbo.rundown_seccion WHERE codigo = 'T10'")


def test_calendario_con_detalle_inserta_promedio_sin_plan_semanal(limpieza):
    repo = RundownRepository()
    _exec("IF NOT EXISTS (SELECT 1 FROM dbo.producto WHERE id_producto = ?) INSERT INTO dbo.producto (id_producto, nombre, descripcion, sector, activo) VALUES (?, ?, ?, 'T10', 1)", (PRODUCTO, PRODUCTO, PRODUCTO, PRODUCTO))
    _exec("INSERT INTO dbo.plan_mes_diario (anio, mes) VALUES (?, ?)", (ANIO, MES))
    id_imp = _exec_fetch(
        "INSERT INTO dbo.importacion_archivo (tipo, nombre_archivo, id_usuario, estado, observacion) OUTPUT INSERTED.id_importacion "
        "VALUES ('produccion_planificada', 'T10 base', (SELECT TOP 1 id_usuario FROM dbo.usuario ORDER BY id_usuario), 'procesada', 'T10')"
    )[0]
    for dia, cant in ((2, 10), (4, 20)):
        _exec(
            "INSERT INTO dbo.produccion_planificada (id_producto, fecha, cantidad_planificada, id_importacion, id_usuario, fecha_carga) "
            "VALUES (?, ?, ?, ?, (SELECT TOP 1 id_usuario FROM dbo.usuario ORDER BY id_usuario), SYSUTCDATETIME())",
            (PRODUCTO, date(ANIO, MES, dia), cant, id_imp),
        )
    repo.save_plan_semanal_linea(limpieza, [PlanSemanalItemConfirm(sd="SD1", id_producto=PRODUCTO, fecha=date(ANIO, MES, 5), cantidad=500)])
    repo.save_calendario_dias_con_suministro(ANIO, MES, [(date(ANIO, MES, 3), True, None, 0.5)])
    insertado = _fetch(
        "SELECT cantidad_planificada FROM dbo.produccion_planificada WHERE id_producto = ? AND fecha = ?",
        (PRODUCTO, date(ANIO, MES, 3)),
    )[0]
    assert float(insertado) == (10 + 20) / 2 * 0.5


def test_dos_sd_conservan_lineas_y_una_fila_de_plan(limpieza):
    repo = RundownRepository()
    f = date(ANIO, MES, 2)
    repo.save_plan_semanal_linea(
        limpieza,
        [
            PlanSemanalItemConfirm(sd="SD1", id_producto=PRODUCTO, fecha=f, cantidad=10),
            PlanSemanalItemConfirm(sd="SD2", id_producto=PRODUCTO, fecha=f, cantidad=5),
        ],
    )
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT sd, cantidad_diaria FROM dbo.rundown_plan_semanal_linea WHERE id_producto = ? AND fecha = ? ORDER BY sd",
            (PRODUCTO, f),
        )
        lineas = [(r[0], float(r[1])) for r in cursor.fetchall()]
    finally:
        cursor.close()
        conn.close()
    assert lineas == [("SD1", 10.0), ("SD2", 5.0)]
    filas = _fetch("SELECT COUNT(*), SUM(cantidad_planificada) FROM dbo.produccion_planificada WHERE id_producto = ? AND fecha = ?", (PRODUCTO, f))
    assert filas[0] == 1 and float(filas[1]) == 15.0


def test_calendario_no_cambia_suma_del_mes_tentativo(limpieza):
    repo = RundownRepository()
    _exec("IF NOT EXISTS (SELECT 1 FROM dbo.producto WHERE id_producto = ?) INSERT INTO dbo.producto (id_producto, nombre, descripcion, sector, activo) VALUES (?, ?, ?, 'T10', 1)", (PRODUCTO, PRODUCTO, PRODUCTO, PRODUCTO))
    repo.save_plan_semanal_linea(limpieza, [PlanSemanalItemConfirm(sd="SD1", id_producto=PRODUCTO, fecha=date(ANIO, MES, 2), cantidad=10)])
    antes = _fetch("SELECT SUM(cantidad_planificada) FROM dbo.produccion_planificada WHERE fecha >= '2032-03-01' AND fecha < '2032-04-01'")[0]
    repo.save_calendario_dias_con_suministro(
        ANIO, MES, [(date(ANIO, MES, 3), True, None, 1.0), (date(ANIO, MES, 6), False, None, 1.0)]
    )
    despues = _fetch("SELECT SUM(cantidad_planificada) FROM dbo.produccion_planificada WHERE fecha >= '2032-03-01' AND fecha < '2032-04-01'")[0]
    assert antes == despues


def test_plan_semanal_confirmado_dos_veces_no_duplica(limpieza):
    repo = RundownRepository()
    items = [PlanSemanalItemConfirm(sd="SD1", id_producto=PRODUCTO, fecha=date(ANIO, MES, 2), cantidad=10)]
    repo.save_plan_semanal_linea(limpieza, items)
    primero = _fetch("SELECT COUNT(*) FROM dbo.rundown_plan_semanal_linea WHERE id_producto = ?", (PRODUCTO,))[0]
    repo.save_plan_semanal_linea(limpieza, items)
    segundo = _fetch("SELECT COUNT(*) FROM dbo.rundown_plan_semanal_linea WHERE id_producto = ?", (PRODUCTO,))[0]
    assert primero == segundo == 1
