import os
from typing import List

import pyodbc
import pytest

from app.core import config
from app.core.config import get_db_connection
from app.core.time import get_argentina_today
from app.repositories.despacho_repository import DespachoRepository
from app.repositories.rundown_repository import RundownRepository
from app.services.rundown_service import RundownService

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")


@pytest.fixture(autouse=True)
def solo_base_de_prueba():
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")


def _codigo_proveedor_con_parametros(repo: RundownRepository) -> str:
    for id_proveedor in repo.get_ids_proveedores_con_parametros():
        conn = get_db_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT codigo_proveedor FROM dbo.proveedor WHERE id_proveedor = ?", (id_proveedor,))
            row = cursor.fetchone()
        finally:
            cursor.close()
            conn.close()
        if row and row[0]:
            return str(row[0])
    pytest.skip("ningún proveedor con parámetros y código")


def _tres_periodos() -> List[str]:
    hoy = get_argentina_today()
    periodos: List[str] = []
    anio, mes = hoy.year, hoy.month
    for _ in range(3):
        periodos.append(f"{anio:04d}-{mes:02d}")
        anio, mes = (anio + 1, 1) if mes == 12 else (anio, mes + 1)
    return periodos


def test_inicial_de_cada_mes_igual_al_cierre_del_anterior():
    repo = RundownRepository()
    svc = RundownService(repository=repo, despacho_repository=DespachoRepository())
    codigo = _codigo_proveedor_con_parametros(repo)
    reportes = [svc.get_supplier_rundown(codigo, periodo=p, alcance="total") for p in _tres_periodos()]
    for anterior, siguiente in zip(reportes, reportes[1:]):
        cierres = {m.id_parametro: m.dias[-1] for m in anterior.materiales}
        for m in siguiente.materiales:
            assert m.stock_inicial_total == cierres[m.id_parametro].stock_final
            assert m.stock_inicial_planta == cierres[m.id_parametro].stock_planta


def test_menos_de_20_consultas_por_request():
    conexiones: List[int] = []

    def contar() -> pyodbc.Connection:
        conexiones.append(1)
        return get_db_connection()

    repo = RundownRepository(connection_factory=contar)
    svc = RundownService(repository=repo, despacho_repository=DespachoRepository(connection_factory=contar))
    codigo = _codigo_proveedor_con_parametros(RundownRepository())
    periodo = _tres_periodos()[2]
    svc.get_supplier_rundown(codigo, periodo=periodo, alcance="total")
    assert len(conexiones) < 20
