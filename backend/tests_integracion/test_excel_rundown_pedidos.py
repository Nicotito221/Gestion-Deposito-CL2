import os
from datetime import date, timedelta
from typing import Any, Dict, Iterator, List

import openpyxl
import pytest

from app.core import config
from app.core.time import get_argentina_today
from app.repositories.despacho_repository import DespachoRepository
from app.services.supply_service import SupplyService
from tests_integracion.test_escenario_ficticio import (
    ANIO, FACTOR_USO, MATERIAL, MES, PLAN_DIARIO, PRODUCTO, _exec, _fetch, _rundown, escenario,  # noqa: F401
)

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")


def _limpiar_bom() -> None:
    _exec("DELETE FROM dbo.demanda_despacho WHERE id_producto IN (?, ?)", (PRODUCTO, MATERIAL))
    _exec("DELETE FROM dbo.bom_explosion_plana WHERE id_producto_raiz = ?", (PRODUCTO,))
    _exec("DELETE FROM dbo.material WHERE id_material = ?", (PRODUCTO,))


@pytest.fixture
def con_bom(escenario: Dict[str, Any]) -> Iterator[Dict[str, Any]]:  # noqa: F811
    assert config.DB_NAME == "GestionDeposito_prueba"
    _limpiar_bom()
    try:
        _exec("INSERT INTO dbo.material (id_material, nombre, unidad, activo) VALUES (?, 'Producto ficticio', 'UN', 1)", (PRODUCTO,))
        version = int(_fetch("SELECT TOP 1 id_version FROM dbo.bom_version WHERE es_vigente = 1")[0])
        _exec(
            "INSERT INTO dbo.bom_explosion_plana (id_version, id_producto_raiz, id_material_insumo, factor_consumo_total) VALUES (?, ?, ?, ?)",
            (version, PRODUCTO, MATERIAL, FACTOR_USO),
        )
        yield escenario
    finally:
        _limpiar_bom()


def _guardar(e: Dict[str, Any], items: List[Dict[str, Any]]) -> None:
    r = e["client"].put("/api/despachos", headers=e["admin"], json={"items": items})
    assert r.status_code == 200, r.text
    assert r.json()["productos_no_encontrados"] == []


def _uso_excel() -> float:
    consolidator, _ = SupplyService()._build_consolidator_from_db()
    ruta, _ = SupplyService().export_excel()
    try:
        libro = openpyxl.load_workbook(ruta, data_only=True, read_only=True)
        filas = list(libro["3. Consumo Materiales"].iter_rows(values_only=True))
        libro.close()
    finally:
        os.unlink(ruta)
    dias = {
        c for c in consolidator.daily_columns
        if (d := consolidator.resolve_date_obj(c)) is not None and (d.year, d.month) == (ANIO, MES)
    }
    fila = next(f for f in filas[1:] if f[0] == MATERIAL)
    return sum(float(v or 0.0) for h, v in zip(filas[0], fila) if h in dias)


def test_excel_y_rundown_dan_el_mismo_consumo_del_mes(con_bom: Dict[str, Any]) -> None:
    plan = len(con_bom["laborales"]) * PLAN_DIARIO * FACTOR_USO
    periodo = {"anio": ANIO, "mes": MES}
    assert _uso_excel() == pytest.approx(plan, abs=0.5)

    _guardar(con_bom, [{"id_producto": PRODUCTO, "empresa_destino": "Otra empresa", "cantidad": 46, **periodo}])
    con_despacho = plan + 46 * FACTOR_USO
    assert _uso_excel() == pytest.approx(con_despacho, abs=0.5)
    assert sum(c["uso"] for c in _rundown(con_bom)["dias"]) == pytest.approx(con_despacho, abs=0.5)

    _guardar(con_bom, [
        {"id_producto": PRODUCTO, "tipo": "stock_seguridad", "cantidad": 23, **periodo},
        {"id_producto": MATERIAL, "tipo": "stock_seguridad", "cantidad": 30, **periodo},
    ])
    con_seguridad = con_despacho + 23 * FACTOR_USO + 30
    assert _uso_excel() == pytest.approx(con_seguridad, abs=0.5)
    assert sum(c["uso"] for c in _rundown(con_bom)["dias"]) == pytest.approx(con_seguridad, abs=0.5)


def test_pedido_sugerido_cuenta_el_stock_de_seguridad(con_bom: Dict[str, Any]) -> None:
    hoy = get_argentina_today()
    fin = (hoy.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)
    cuotas = DespachoRepository().repartir_diario([("X", hoy.year, hoy.month, 100.0)], hoy + timedelta(days=1), fin).get("X", {})
    if not cuotas:
        pytest.skip("no quedan dias laborales despues de hoy en el mes")
    fecha = min(cuotas)

    def consumo() -> float:
        r = con_bom["client"].post("/api/pedidos/calcular-sugerencia", headers=con_bom["admin"], json={
            "materiales": [{"id_material": MATERIAL, "stock_contado": 0}], "fecha_requerida": fecha.isoformat(),
        })
        assert r.status_code == 200, r.text
        return next(i for i in r.json()["items"] if i["id_material"] == MATERIAL)["consumo_diario"]

    antes = consumo()
    periodo = {"anio": hoy.year, "mes": hoy.month, "tipo": "stock_seguridad"}
    _guardar(con_bom, [{"id_producto": PRODUCTO, "cantidad": 100, **periodo}, {"id_producto": MATERIAL, "cantidad": 100, **periodo}])
    assert consumo() == pytest.approx(antes + cuotas[fecha] * (FACTOR_USO + 1), abs=0.02)
