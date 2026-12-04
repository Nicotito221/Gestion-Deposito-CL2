import os

import pytest

from app.core import config
from app.core.config import get_db_connection
from app.core.time import get_argentina_today
from app.repositories.rundown_repository import RundownRepository

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")


@pytest.fixture(autouse=True)
def solo_base_de_prueba():
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")


@pytest.fixture
def repo() -> RundownRepository:
    return RundownRepository()


def _siguiente_mes(anio: int, mes: int) -> tuple[int, int]:
    return (anio + 1, 1) if mes == 12 else (anio, mes + 1)


def _proveedor_con_productos(repo: RundownRepository) -> tuple[int, list[str]]:
    for id_proveedor in repo.get_ids_proveedores_con_parametros():
        productos = [
            p["id_producto"]
            for parametro in repo.get_parametros_proveedores([id_proveedor])
            for p in parametro["productos"]
        ]
        if productos:
            return id_proveedor, productos
    pytest.skip("ningún proveedor con productos vinculados")


def test_el_mes_actual_es_firme(repo):
    hoy = get_argentina_today()
    meses = {(m["anio"], m["mes"]): m for m in repo.get_meses_disponibles()}
    actual = meses[(hoy.year, hoy.month)]
    assert actual["es_firme"] is True
    assert actual["es_finalizado"] is False
    assert isinstance(actual["tiene_detalle_diario"], bool)
    assert all(m["es_finalizado"] for k, m in meses.items() if k < (hoy.year, hoy.month))


def test_plan_mes_actual_y_siguiente(repo):
    hoy = get_argentina_today()
    _, productos = _proveedor_con_productos(repo)
    siguiente = _siguiente_mes(hoy.year, hoy.month)

    plan_actual = repo.get_plan_mes(productos, hoy.year, hoy.month)
    assert plan_actual.tiene_detalle_diario is True

    plan_siguiente = repo.get_plan_mes(productos, *siguiente)
    for dias in plan_siguiente.diario.values():
        assert all((f.year, f.month) == siguiente for f in dias)
    if not plan_siguiente.tiene_detalle_diario:
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT DISTINCT pp.id_producto
                FROM dbo.produccion_planificada pp
                INNER JOIN dbo.importacion_archivo ia ON ia.id_importacion = pp.id_importacion
                WHERE ia.nombre_archivo NOT LIKE 'Plan Semanal%'
                  AND pp.fecha >= DATEFROMPARTS(?, ?, 1) AND pp.fecha < DATEADD(month, 1, DATEFROMPARTS(?, ?, 1))
                """,
                (*siguiente, *siguiente),
            )
            no_semanales = {str(r[0]) for r in cursor.fetchall()} & set(productos)
        finally:
            cursor.close()
            conn.close()
        if no_semanales:
            assert sum(plan_siguiente.volumen.values()) > 0


def test_parametros_traen_deposito_en_planta(repo):
    id_proveedor, _ = _proveedor_con_productos(repo)
    parametro = repo.get_parametros_proveedores([id_proveedor])[0]
    assert isinstance(parametro["deposito_en_planta"], bool)
    assert isinstance(parametro["stock_inicial_planta"], float)
    assert isinstance(parametro["stock_inicial_total"], float)
