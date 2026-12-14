import io
import os
from datetime import date, timedelta
from typing import Any, Dict, Iterator, List, Tuple

import openpyxl
import pyodbc
import pytest
from fastapi.testclient import TestClient

from app.core import config
from app.core.security import create_access_token
from app.core.time import get_argentina_today
from app.main import app
import tests_integracion.test_escenario_ficticio as e

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

ORIGEN = "ZX"
CONT_ACTIVO = "ZXAU0000001"
CONT_FUTURO = "ZXAU0000002"
CONT_VIEJO = "ZXAU0000003"
CONT_CANCELADO = "ZXAU0000004"
CONTENEDORES = [CONT_ACTIVO, CONT_FUTURO, CONT_VIEJO, CONT_CANCELADO]
FACTURAS = ["ZX-INV-ACTIVA", "ZX-INV-FUTURA", "ZX-INV-VIEJA", "ZX-INV-CANCELADA"]


def _limpiar() -> None:
    marcas = ",".join("?" for _ in CONTENEDORES)
    e._exec("DELETE FROM dbo.plan_traccion_semanal WHERE origen = ?", (ORIGEN,))
    e._exec(
        f"DELETE FROM dbo.contenedor_detalle WHERE id_contenedor IN (SELECT id_contenedor FROM dbo.contenedor WHERE numero_contenedor IN ({marcas}))",
        tuple(CONTENEDORES),
    )
    e._exec(f"DELETE FROM dbo.contenedor WHERE numero_contenedor IN ({marcas})", tuple(CONTENEDORES))
    e._exec(f"DELETE FROM dbo.contenedor_factura WHERE numero_factura IN ({','.join('?' for _ in FACTURAS)})", tuple(FACTURAS))
    e._exec("DELETE FROM dbo.contenedor_origen_ventana WHERE origen = ?", (ORIGEN,))
    e._limpiar()


def _xlsx(hojas: Dict[str, List[Tuple[Any, ...]]]) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for nombre, filas in hojas.items():
        ws = wb.create_sheet(nombre)
        for fila in filas:
            ws.append(list(fila))
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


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
        e._exec("INSERT INTO dbo.contenedor_origen_ventana (origen, ventana_dias) VALUES (?, 30)", (ORIGEN,))
        token = create_access_token({"id_usuario": id_admin, "rol": "administrador"})
        yield {"client": TestClient(app), "h": {"Authorization": f"Bearer {token}"}}
    finally:
        _limpiar()


def test_importar_shipment_y_packing_deja_solo_activos(cliente):
    hoy = get_argentina_today()
    largo = "ARRIVED. PASO DEL 29/09 AL 06/10 POR SKIP DEL PUERTO DE SINGAPUR Y REPROGRAMACION DEL BUQUE"
    shipment = _xlsx({ORIGEN: [
        ("CONTAINER", "EXPORT INVOICE", "STATUS", "ETA BSAS REV", "VESSEL"),
        (CONT_ACTIVO, FACTURAS[0], largo, hoy - timedelta(days=5), "BUQUE A"),
        (CONT_FUTURO, FACTURAS[1], "EN TRANSITO", hoy + timedelta(days=10), "BUQUE B"),
        (CONT_VIEJO, FACTURAS[2], "ARRIVED", hoy - timedelta(days=200), "BUQUE C"),
        (CONT_CANCELADO, FACTURAS[3], "CANCELLED POR FALTA DE ESPACIO", hoy - timedelta(days=2), "BUQUE D"),
    ]})
    r = cliente["client"].post(
        "/api/contenedores/importar-shipment", headers=cliente["h"],
        files={"file": ("vt.xlsx", shipment, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data={"hojas": ORIGEN},
    )
    assert r.status_code == 200, r.text
    assert r.json()["contenedores_fuera_ventana"] == 1

    estado = e._fetch_all("SELECT estado_tracking FROM dbo.contenedor_factura WHERE numero_factura = ?", (FACTURAS[0],))
    assert estado[0][0] == largo
    assert e._fetch_all("SELECT COUNT(*) FROM dbo.contenedor WHERE numero_contenedor = ?", (CONT_VIEJO,))[0][0] == 0

    packing = _xlsx({"Inbound Plan": [
        ("CONTAINER NO", "PN", "TOTAL QTY", "ETA", "INVOICE NO"),
        (CONT_ACTIVO, "ZX-PN-1", 10, hoy + timedelta(days=30), FACTURAS[0]),
        (CONT_FUTURO, "ZX-PN-1", 5, None, FACTURAS[1]),
        (CONT_CANCELADO, "ZX-PN-1", 7, None, FACTURAS[3]),
    ]})
    for _ in range(2):
        r = cliente["client"].post(
            "/api/contenedores/importar-packing-list", headers=cliente["h"],
            files={"file": ("inbound.xlsx", packing, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            data={"origen": ORIGEN},
        )
        assert r.status_code == 200, r.text
        assert r.json()["detalles_guardados"] == 3

    detalles = e._fetch_all(
        "SELECT COUNT(*) FROM dbo.contenedor_detalle d JOIN dbo.contenedor c ON c.id_contenedor = d.id_contenedor WHERE c.numero_contenedor = ?",
        (CONT_ACTIVO,),
    )
    assert detalles[0][0] == 1

    r = cliente["client"].get(
        "/api/contenedores/disponibles", headers=cliente["h"], params={"origen": ORIGEN, "arribados_only": "false"},
    )
    assert r.status_code == 200, r.text
    por_numero = {c["numero_contenedor"]: c for c in r.json()}
    assert set(por_numero) == {CONT_ACTIVO, CONT_FUTURO}
    assert por_numero[CONT_ACTIVO]["arribada"] is True
    assert por_numero[CONT_ACTIVO]["disponible_desde"] is None
    assert por_numero[CONT_ACTIVO]["fecha_arribo_pais"] == (hoy - timedelta(days=5)).isoformat()
    assert por_numero[CONT_FUTURO]["disponible_desde"] == (hoy + timedelta(days=10)).isoformat()

    r = cliente["client"].get(
        "/api/contenedores/disponibles", headers=cliente["h"], params={"origen": ORIGEN, "arribados_only": "true"},
    )
    assert {c["numero_contenedor"] for c in r.json()} == {CONT_ACTIVO}


def test_reglas_guardan_la_ventana_por_origen(cliente):
    r = cliente["client"].get("/api/contenedores/reglas-traccion", headers=cliente["h"])
    assert r.status_code == 200, r.text
    actual = r.json()
    ventanas = [v for v in actual["ventanas"] if v["origen"] != ORIGEN] + [{"origen": ORIGEN, "ventana_dias": 45}]
    r = cliente["client"].put(
        "/api/contenedores/reglas-traccion", headers=cliente["h"],
        json={"reglas": actual["reglas"], "ventanas": ventanas},
    )
    assert r.status_code == 200, r.text
    assert {"origen": ORIGEN, "ventana_dias": 45} in r.json()["ventanas"]


def _subir(cliente: Dict[str, Any], ruta: str, nombre: str, contenido: bytes, data: Dict[str, str]) -> None:
    r = cliente["client"].post(
        ruta, headers=cliente["h"],
        files={"file": (nombre, contenido, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        data=data,
    )
    assert r.status_code == 200, r.text


def _factura_de(contenedor: str) -> str:
    return e._fetch_all(
        "SELECT f.numero_factura FROM dbo.contenedor c JOIN dbo.contenedor_factura f ON f.id_factura = c.id_factura "
        "WHERE c.numero_contenedor = ?",
        (contenedor,),
    )[0][0]


def test_la_factura_del_archivo_domina_sobre_el_vt_shipment(cliente):
    hoy = get_argentina_today()

    def shipment(eta) -> bytes:
        return _xlsx({ORIGEN: [
            ("CONTAINER", "EXPORT INVOICE", "STATUS", "ETA BSAS REV", "VESSEL"),
            (CONT_ACTIVO, FACTURAS[1], "EN TRANSITO", eta, "BUQUE A"),
        ]})

    _subir(cliente, "/api/contenedores/importar-shipment", "vt.xlsx", shipment(hoy + timedelta(days=3)), {"hojas": ORIGEN})
    assert _factura_de(CONT_ACTIVO) == FACTURAS[1]

    packing = _xlsx({"Inbound Plan": [
        ("CONTAINER NO", "PN", "TOTAL QTY", "ETA", "INVOICE NO"),
        (CONT_ACTIVO, "ZX-PN-1", 10, None, FACTURAS[0]),
    ]})
    _subir(cliente, "/api/contenedores/importar-packing-list", "inbound.xlsx", packing, {"origen": ORIGEN})
    assert _factura_de(CONT_ACTIVO) == FACTURAS[0]

    nueva_eta = hoy + timedelta(days=8)
    _subir(cliente, "/api/contenedores/importar-shipment", "vt.xlsx", shipment(nueva_eta), {"hojas": ORIGEN})
    assert _factura_de(CONT_ACTIVO) == FACTURAS[0]
    eta = e._fetch_all("SELECT fecha_eta_shipment FROM dbo.contenedor WHERE numero_contenedor = ?", (CONT_ACTIVO,))[0][0]
    assert eta == nueva_eta


def _confirmar_en_plan(contenedor: str, semana: int) -> None:
    lunes = date.fromisocalendar(2099, semana, 1)
    id_plan = int(e._commit_fetch(
        "SET NOCOUNT ON; DECLARE @nuevo TABLE (id_plan INT); "
        "INSERT INTO dbo.plan_traccion_semanal (anio, semana, origen, fecha_inicio_semana, fecha_fin_semana, estado) "
        "OUTPUT INSERTED.id_plan INTO @nuevo VALUES (2099, ?, ?, ?, ?, 'Confirmado'); SELECT id_plan FROM @nuevo;",
        (semana, ORIGEN, lunes, lunes + timedelta(days=4)),
    )[0])
    e._exec(
        "INSERT INTO dbo.plan_traccion_detalle (id_plan, id_contenedor, fecha_asignada, dia_semana, orden_dia) "
        "SELECT ?, id_contenedor, ?, 1, 1 FROM dbo.contenedor WHERE numero_contenedor = ?",
        (id_plan, lunes, contenedor),
    )


def _shipment_activo() -> bytes:
    return _xlsx({ORIGEN: [
        ("CONTAINER", "EXPORT INVOICE", "STATUS", "ETA BSAS REV", "VESSEL"),
        (CONT_ACTIVO, FACTURAS[1], "EN TRANSITO", get_argentina_today() + timedelta(days=3), "BUQUE A"),
    ]})


def test_packing_list_no_modifica_contenedores_confirmados(cliente):
    _subir(cliente, "/api/contenedores/importar-shipment", "vt.xlsx", _shipment_activo(), {"hojas": ORIGEN})
    _confirmar_en_plan(CONT_ACTIVO, 1)

    packing = _xlsx({"Inbound Plan": [
        ("CONTAINER NO", "PN", "TOTAL QTY", "ETA", "INVOICE NO"),
        (CONT_ACTIVO, "ZX-PN-1", 10, get_argentina_today() + timedelta(days=20), FACTURAS[0]),
    ]})
    _subir(cliente, "/api/contenedores/importar-packing-list", "inbound.xlsx", packing, {"origen": ORIGEN})

    assert _factura_de(CONT_ACTIVO) == FACTURAS[1]
    fila = e._fetch_all(
        "SELECT fecha_eta, factura_desde_archivo FROM dbo.contenedor WHERE numero_contenedor = ?", (CONT_ACTIVO,)
    )[0]
    assert fila[0] is None
    assert not fila[1]


def test_la_base_impide_confirmar_un_contenedor_en_dos_planes(cliente):
    if not e._fetch_all("SELECT 1 FROM sys.triggers WHERE name = 'TR_plan_traccion_detalle_confirmado_unico'"):
        pytest.skip("falta aplicar la migracion 35")
    _subir(cliente, "/api/contenedores/importar-shipment", "vt.xlsx", _shipment_activo(), {"hojas": ORIGEN})
    _confirmar_en_plan(CONT_ACTIVO, 1)
    with pytest.raises(pyodbc.Error):
        _confirmar_en_plan(CONT_ACTIVO, 2)
