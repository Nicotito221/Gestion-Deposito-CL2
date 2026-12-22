import io
import os
from datetime import date, timedelta
from typing import Any, Dict, Iterator

import openpyxl
import pytest
from fastapi.testclient import TestClient

from app.core import config
from app.core.security import create_access_token
from app.core.time import get_argentina_today
from app.main import app
from tests_integracion.test_escenario_ficticio import _commit_fetch, _exec, _fetch

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

PROV = "ZZT-PED-PROV"
PROV_VACIO = "ZZT-PED-VACIO"
MAT = "ZZT-PED-MAT"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _limpiar() -> None:
    _exec("DELETE FROM dbo.rundown_transito_arribo WHERE id_material = ?", (MAT,))
    _exec("DELETE FROM dbo.rundown_parametro_material WHERE id_material = ?", (MAT,))
    _exec("DELETE FROM dbo.material WHERE id_material = ?", (MAT,))
    _exec(
        "DELETE ps FROM dbo.proveedor_seccion ps JOIN dbo.proveedor p ON p.id_proveedor = ps.id_proveedor "
        "WHERE p.codigo_proveedor IN (?, ?)",
        (PROV, PROV_VACIO),
    )
    _exec("DELETE FROM dbo.proveedor WHERE codigo_proveedor IN (?, ?)", (PROV, PROV_VACIO))


@pytest.fixture
def escenario() -> Iterator[Dict[str, Any]]:
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")
    _limpiar()
    hoy = get_argentina_today()
    f = date(hoy.year, hoy.month, 1)
    try:
        id_prov = int(_commit_fetch(
            "INSERT INTO dbo.proveedor (codigo_proveedor, nombre, activo) OUTPUT INSERTED.id_proveedor VALUES (?, 'ZZT Pedidos SA', 1)",
            (PROV,),
        )[0])
        _commit_fetch(
            "INSERT INTO dbo.proveedor (codigo_proveedor, nombre, activo) OUTPUT INSERTED.id_proveedor VALUES (?, 'ZZT Vacio', 1)",
            (PROV_VACIO,),
        )
        id_seccion = int(_fetch("SELECT TOP 1 id_seccion FROM dbo.rundown_seccion WHERE activo = 1 ORDER BY orden, nombre")[0])
        _exec("INSERT INTO dbo.proveedor_seccion (id_proveedor, id_seccion) VALUES (?, ?)", (id_prov, id_seccion))
        _exec("INSERT INTO dbo.material (id_material, nombre, unidad, activo) VALUES (?, 'Material pedidos', 'UN', 1)", (MAT,))
        _exec(
            "INSERT INTO dbo.rundown_parametro_material (id_proveedor, id_material, descripcion, unidad, lote_mts, tipo_empaque, activo) "
            "VALUES (?, ?, 'Material pedidos', 'UN', 100, 'pallet', 1)",
            (id_prov, MAT),
        )
        arribos = [
            (f + timedelta(days=27), 800, "planificado", "Maritimo", "PO-1099"),
            (f + timedelta(days=35), 1200, "planificado", "Aereo", None),
            (f - timedelta(days=5), 300, "planificado", "Maritimo", None),
            (f + timedelta(days=10), 500, "confirmado", "Local", None),
            (f + timedelta(days=12), 10, "confirmado", "AjusteScrap", None),
            (f + timedelta(days=13), 10, "planificado", "AjusteScrap", None),
        ]
        for fecha, cant, estado, via, po in arribos:
            _exec(
                "INSERT INTO dbo.rundown_transito_arribo (id_proveedor, id_material, fecha_eta, tipo_via, po_numero, cantidad, estado, destino) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, 'total')",
                (id_prov, MAT, fecha, via, po, cant, estado),
            )
        id_admin = int(_fetch("SELECT TOP 1 id_usuario FROM dbo.usuario WHERE rol = 'administrador' AND activo = 1 ORDER BY id_usuario")[0])
        yield {
            "client": TestClient(app),
            "h": {"Authorization": f"Bearer {create_access_token({'id_usuario': id_admin})}"},
            "f": f,
            "id_seccion": id_seccion,
        }
    finally:
        _limpiar()


def _filas_material(contenido: bytes) -> list:
    wb = openpyxl.load_workbook(io.BytesIO(contenido))
    ws = wb["ZZT Pedidos SA"]
    return [f for f in ws.iter_rows(min_row=5, values_only=True) if f[0] == MAT]


def test_exporta_solo_planificados_desde_el_mes_en_firme(escenario):
    c, h, f = escenario["client"], escenario["h"], escenario["f"]
    r = c.get("/api/rundown/pedidos-proveedor/excel", headers=h, params={"codigo_proveedor": PROV})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith(XLSX)
    filas = _filas_material(r.content)
    assert [(fila[3], fila[5]) for fila in filas] == [(800, "PO-1099"), (1200, None)]


def test_todos_los_proveedores_de_la_linea(escenario):
    c, h = escenario["client"], escenario["h"]
    r = c.get(
        "/api/rundown/pedidos-proveedor/excel",
        headers=h,
        params={"codigo_proveedor": "TODOS", "id_seccion": escenario["id_seccion"]},
    )
    assert r.status_code == 200, r.text
    assert len(_filas_material(r.content)) == 2


def test_proveedor_sin_pedidos_devuelve_404(escenario):
    c, h = escenario["client"], escenario["h"]
    r = c.get("/api/rundown/pedidos-proveedor/excel", headers=h, params={"codigo_proveedor": PROV_VACIO})
    assert r.status_code == 404
    assert "No hay pedidos planificados" in r.json()["detail"]
