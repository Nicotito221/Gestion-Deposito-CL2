import os
from datetime import date
from typing import Any, Dict, Iterator

import pytest
from fastapi.testclient import TestClient

from app.core import config
from app.core.security import create_access_token
from app.main import app
from app.repositories.despacho_repository import DespachoRepository
import tests_integracion.test_escenario_ficticio as e

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

ANIO, MES = 2033, 3


def _limpiar() -> None:
    e._exec("DELETE FROM dbo.demanda_despacho WHERE id_producto IN (?, ?)", (e.MATERIAL, e.MATERIAL_SIN_USO))
    e._limpiar()


@pytest.fixture
def cliente() -> Iterator[Dict[str, Any]]:
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")
    _limpiar()
    try:
        id_admin = int(e._commit_fetch(
            "INSERT INTO dbo.usuario (username, password_hash, nombre, apellido, rol, activo) OUTPUT INSERTED.id_usuario "
            "VALUES (?, 'x', 'Prueba', 'Ficticia', 'administrador', 1)",
            (e.USUARIOS[0],),
        )[0])
        e._exec("INSERT INTO dbo.material (id_material, nombre, unidad, activo) VALUES (?, 'Pieza ficticia', 'UN', 1)", (e.MATERIAL,))
        yield {"client": TestClient(app), "h": {"Authorization": f"Bearer {create_access_token({'id_usuario': id_admin})}"}}
    finally:
        _limpiar()


def _guardar(c: Dict[str, Any], **item: Any) -> Dict[str, Any]:
    r = c["client"].put("/api/despachos", headers=c["h"], json={"items": [{"anio": ANIO, "mes": MES, **item}]})
    assert r.status_code == 200, r.text
    return r.json()


def test_stock_de_seguridad_acepta_una_pieza_y_despacho_no(cliente):
    res = _guardar(cliente, id_producto=e.MATERIAL, tipo="stock_seguridad", cantidad=30)
    assert res["guardados"] == 1 and res["productos_no_encontrados"] == []

    res = _guardar(cliente, id_producto=e.MATERIAL, empresa_destino="Otra empresa", cantidad=30)
    assert res["guardados"] == 0 and res["productos_no_encontrados"] == [e.MATERIAL]

    r = cliente["client"].get("/api/despachos", headers=cliente["h"], params={"anio_desde": ANIO, "mes_desde": MES, "anio_hasta": ANIO, "mes_hasta": MES})
    filas = [f for f in r.json() if f["id_producto"] == e.MATERIAL]
    assert [(f["tipo"], f["empresa_destino"], f["cantidad"]) for f in filas] == [("stock_seguridad", "Stock de seguridad", 30.0)]


def test_stock_de_seguridad_no_cuenta_para_pedidos_pero_si_para_suministro(cliente):
    _guardar(cliente, id_producto=e.MATERIAL, tipo="stock_seguridad", cantidad=30)
    repo = DespachoRepository()
    desde, hasta = date(ANIO, MES, 1), date(ANIO, MES, 31)

    assert repo.get_diario([e.MATERIAL], desde, hasta) == {}
    con_seguridad = repo.get_diario([e.MATERIAL], desde, hasta, incluir_stock_seguridad=True)
    assert round(sum(con_seguridad[e.MATERIAL].values()), 6) == 30.0
    assert repo.get_mensual_desde(ANIO, MES)[(e.MATERIAL, ANIO, MES)] == 30.0


def test_poner_cero_borra_solo_el_stock_de_seguridad(cliente):
    _guardar(cliente, id_producto=e.MATERIAL, tipo="stock_seguridad", cantidad=30)
    res = _guardar(cliente, id_producto=e.MATERIAL, tipo="stock_seguridad", cantidad=0)
    assert res["eliminados"] == 1


def test_stock_de_seguridad_de_una_pieza_suma_al_rundown(cliente):
    _guardar(cliente, id_producto=e.MATERIAL, tipo="stock_seguridad", cantidad=30)
    demanda = DespachoRepository().get_diario_rundown([], [e.MATERIAL], date(ANIO, MES, 1), date(ANIO, MES, 31))
    assert demanda.productos == {}
    assert round(sum(demanda.piezas[e.MATERIAL].values()), 6) == 30.0
