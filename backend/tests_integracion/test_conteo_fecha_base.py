import os
from datetime import date, timedelta
from typing import Any, Dict, Iterator

import pytest
from fastapi.testclient import TestClient

from app.core import config
from app.core.security import create_access_token
from app.main import app
import tests_integracion.test_escenario_ficticio as e

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")


@pytest.fixture
def material_nuevo() -> Iterator[Dict[str, Any]]:
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")
    e._limpiar()
    try:
        id_admin = int(e._commit_fetch(
            "INSERT INTO dbo.usuario (username, password_hash, nombre, apellido, rol, activo) OUTPUT INSERTED.id_usuario "
            "VALUES (?, 'x', 'Prueba', 'Ficticia', 'administrador', 1)",
            (e.USUARIOS[0],),
        )[0])
        e._exec("INSERT INTO dbo.material (id_material, nombre, unidad, activo) VALUES (?, 'Material ficticio', 'UN', 1)", (e.MATERIAL,))
        client = TestClient(app)
        h = {"Authorization": f"Bearer {create_access_token({'id_usuario': id_admin})}"}
        r = client.post("/api/rundown/proveedores", headers=h, json={"codigo_proveedor": e.PROVEEDOR, "nombre": "Proveedor ficticio", "deposito_en_planta": False})
        assert r.status_code == 201, r.text
        id_proveedor = r.json()["id_proveedor"]
        r = client.post(f"/api/rundown/proveedores/{id_proveedor}/materiales", headers=h, json={
            "id_material": e.MATERIAL, "stock_inicial_planta": 500, "stock_inicial_total": 800,
        })
        assert r.status_code == 201, r.text
        fecha_base: date = e._fetch("SELECT fecha_stock_inicial FROM dbo.rundown_parametro_material WHERE id_material = ?", (e.MATERIAL,))[0]
        assert fecha_base is not None
        yield {"client": client, "h": h, "fecha_base": fecha_base}
    finally:
        e._limpiar()


def _celda(m: Dict[str, Any], f: date) -> Dict[str, Any]:
    r = m["client"].get(f"/api/rundown/proveedor/{e.PROVEEDOR}", headers=m["h"], params={"alcance": "total", "periodo": f"{f.year:04d}-{f.month:02d}"})
    assert r.status_code == 200, r.text
    mat = next(x for x in r.json()["materiales"] if x["id_material"] == e.MATERIAL)
    return next(c for c in mat["dias"] if c["fecha"] == f.isoformat())


def _contar(m: Dict[str, Any], f: date, cantidad: float) -> Dict[str, Any]:
    r = m["client"].post("/api/conteo", headers=m["h"], json={"fecha_impacto": f.isoformat(), "items": [{"id_material": e.MATERIAL, "stock_contado": cantidad}]})
    assert r.status_code == 201, r.text
    return r.json()


def test_conteo_en_la_fecha_del_stock_inicial_se_refleja_en_el_rundown(material_nuevo):
    f = material_nuevo["fecha_base"]
    assert _celda(material_nuevo, f)["stock_planta"] == 500.0
    _contar(material_nuevo, f, 300)
    celda = _celda(material_nuevo, f)
    assert celda["stock_planta"] == 300.0
    assert celda["stock_cl2"] == 300.0
    assert tuple(e._fetch("SELECT CAST(stock_inicial_planta AS FLOAT), CAST(stock_inicial_total AS FLOAT) FROM dbo.rundown_parametro_material WHERE id_material = ?", (e.MATERIAL,))) == (300.0, 600.0)


def test_conteo_anterior_al_stock_inicial_pasa_a_ser_el_nuevo_punto_de_partida(material_nuevo):
    base = material_nuevo["fecha_base"]
    f = base - timedelta(days=1)
    _contar(material_nuevo, f, 200)
    fila = tuple(e._fetch(
        "SELECT fecha_stock_inicial, CAST(stock_inicial_planta AS FLOAT), CAST(stock_inicial_total AS FLOAT) "
        "FROM dbo.rundown_parametro_material WHERE id_material = ?",
        (e.MATERIAL,),
    ))
    assert fila == (f, 200.0, 500.0)
    assert _celda(material_nuevo, f)["stock_planta"] == 200.0
    siguiente = _celda(material_nuevo, base)
    assert siguiente["stock_planta"] == 200.0 - siguiente["uso"]
    assert siguiente["stock_cl2"] == 300.0
