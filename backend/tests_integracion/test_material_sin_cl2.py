import os
from datetime import date, timedelta
from typing import Any, Dict, Iterator, Optional

import pytest

from app.core import config
from app.core.config import get_db_connection
from app.repositories.pedido_repository import PedidoRepository
from app.repositories.rundown_repository import RundownRepository
from app.repositories.stock_movimientos import aplicar_ingreso_confirmado
from app.services.rundown_service import RundownService
from tests_integracion.test_escenario_ficticio import _commit_fetch, _exec, _fetch

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

PROV_NORMAL = "ZZT-CL2-NORMAL"
PROV_PLANTA = "ZZT-CL2-PLANTA"
CASOS: Dict[str, Dict[str, Any]] = {
    "ZZT-CL2-ON": {"prov": PROV_NORMAL, "mat": 1, "rpm": None, "directo": False},
    "ZZT-CL2-OFF": {"prov": PROV_NORMAL, "mat": 0, "rpm": None, "directo": True},
    "ZZT-CL2-RPM-ON": {"prov": PROV_NORMAL, "mat": 0, "rpm": 1, "directo": False},
    "ZZT-CL2-RPM-OFF": {"prov": PROV_NORMAL, "mat": 1, "rpm": 0, "directo": True},
    "ZZT-CL2-PROV-PL": {"prov": PROV_PLANTA, "mat": 1, "rpm": None, "directo": True},
}
STOCK_PLANTA = 300.0
STOCK_TOTAL = 900.0


def _limpiar() -> None:
    mats = tuple(CASOS)
    marcas = ",".join("?" * len(mats))
    _exec(f"DELETE FROM dbo.rundown_transito_arribo WHERE id_material IN ({marcas})", mats)
    _exec(f"DELETE FROM dbo.movimiento_stock WHERE id_material IN ({marcas})", mats)
    _exec(f"DELETE FROM dbo.stock_deposito WHERE id_material IN ({marcas})", mats)
    _exec(f"DELETE FROM dbo.rundown_parametro_material WHERE id_material IN ({marcas})", mats)
    _exec(f"DELETE FROM dbo.material WHERE id_material IN ({marcas})", mats)
    _exec("DELETE FROM dbo.proveedor WHERE codigo_proveedor IN (?, ?)", (PROV_NORMAL, PROV_PLANTA))


@pytest.fixture
def escenario() -> Iterator[Dict[str, Any]]:
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")
    _limpiar()
    hoy = date.today()
    fecha_base = date(hoy.year, hoy.month, 1) - timedelta(days=1)
    try:
        provs = {
            codigo: int(_commit_fetch(
                "INSERT INTO dbo.proveedor (codigo_proveedor, nombre, activo, deposito_en_planta) "
                "OUTPUT INSERTED.id_proveedor VALUES (?, ?, 1, ?)",
                (codigo, codigo, 1 if codigo == PROV_PLANTA else 0),
            )[0])
            for codigo in (PROV_NORMAL, PROV_PLANTA)
        }
        for mat, caso in CASOS.items():
            _exec(
                "INSERT INTO dbo.material (id_material, nombre, unidad, activo, en_cl2) VALUES (?, ?, 'UN', 1, ?)",
                (mat, mat, caso["mat"]),
            )
            _exec(
                "INSERT INTO dbo.rundown_parametro_material (id_proveedor, id_material, descripcion, unidad, "
                "stock_inicial_planta, stock_inicial_total, fecha_stock_inicial, en_cl2, activo) "
                "VALUES (?, ?, ?, 'UN', ?, ?, ?, ?, 1)",
                (provs[caso["prov"]], mat, mat, STOCK_PLANTA, STOCK_TOTAL, fecha_base, caso["rpm"]),
            )
        yield {"provs": provs, "periodo": f"{hoy.year:04d}-{hoy.month:02d}"}
    finally:
        _limpiar()


def _grilla(prov: str, alcance: str, periodo: str) -> Dict[str, Dict[str, Any]]:
    rep = RundownService().get_supplier_rundown(prov, alcance=alcance, periodo=periodo, incluir_contenedores=False)
    return {m.id_material: m.model_dump() for m in rep.materiales}


def _stock(mat: str) -> Optional[Any]:
    return _fetch("SELECT CAST(stock_actual AS FLOAT), CAST(stock_planta AS FLOAT) FROM dbo.stock_deposito WHERE id_material = ?", (mat,))


def test_rundown_planta_y_tbar_coinciden_solo_si_va_directo_a_planta(escenario):
    for prov in (PROV_NORMAL, PROV_PLANTA):
        planta = _grilla(prov, "planta", escenario["periodo"])
        total = _grilla(prov, "total", escenario["periodo"])
        for mat, caso in CASOS.items():
            if caso["prov"] != prov:
                continue
            assert planta[mat]["deposito_en_planta"] is caso["directo"], mat
            assert planta[mat]["stock_inicial"] == STOCK_PLANTA, mat
            esperado_total = STOCK_PLANTA if caso["directo"] else STOCK_TOTAL
            assert total[mat]["stock_inicial"] == esperado_total, mat
            fin_planta = [c["stock_final"] for c in planta[mat]["dias"]]
            fin_total = [c["stock_final"] for c in total[mat]["dias"]]
            assert (fin_planta == fin_total) is caso["directo"], mat


def test_ingreso_confirmado_va_a_planta_o_a_cl2_segun_el_switch(escenario):
    id_usuario = int(_fetch("SELECT TOP 1 id_usuario FROM dbo.usuario ORDER BY id_usuario")[0])
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        for mat, caso in CASOS.items():
            aplicar_ingreso_confirmado(cursor, mat, 40.0, caso["prov"] == PROV_PLANTA, id_usuario, "prueba switch CL2")
        conn.commit()
    finally:
        cursor.close()
        conn.close()
    for mat, caso in CASOS.items():
        cl2, planta = _stock(mat)
        assert (cl2, planta) == ((0.0, 40.0) if caso["directo"] else (40.0, 0.0)), mat


def test_sugerencia_de_pedidos_solo_trae_materiales_con_switch_activado(escenario):
    traidos = {m["id_material"] for m in PedidoRepository().get_materiales_para_sugerencia(list(CASOS))}
    assert traidos == {mat for mat, caso in CASOS.items() if caso["rpm"] == 1 or (caso["rpm"] is None and caso["mat"] == 1)}


def test_arribo_a_planta_de_material_sin_cl2_se_registra_como_total(escenario):
    repo = RundownRepository()
    for mat, caso in CASOS.items():
        assert repo.es_deposito_en_planta(escenario["provs"][caso["prov"]], mat) is caso["directo"], mat
