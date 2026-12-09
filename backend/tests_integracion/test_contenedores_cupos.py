import os
from datetime import date, timedelta
from typing import Any, Dict, Iterator, List

import pytest
from fastapi.testclient import TestClient

from app.core import config
from app.core.auth_deps import _cache_usuarios
from app.core.security import create_access_token
from app.main import app
import tests_integracion.test_escenario_ficticio as e

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

ORIGEN = "ZZ"
OTRO_ORIGEN = "ZY"
FACTURA = "ZZT-FACTURA-CUPOS"
CONTENEDORES = [f"ZZTU{n:07d}" for n in range(1, 6)]
SEMANA_A, LUNES_A = 11, date(2033, 3, 14)
SEMANA_B, LUNES_B = 12, date(2033, 3, 21)


def _limpiar() -> None:
    marcas = ",".join("?" for _ in CONTENEDORES)
    e._exec(
        "DELETE FROM dbo.plan_traccion_detalle WHERE id_plan IN "
        "(SELECT id_plan FROM dbo.plan_traccion_semanal WHERE anio = 2033 AND origen IN (?, ?))",
        (ORIGEN, OTRO_ORIGEN),
    )
    e._exec("DELETE FROM dbo.plan_traccion_semanal WHERE anio = 2033 AND origen IN (?, ?)", (ORIGEN, OTRO_ORIGEN))
    e._exec(
        f"DELETE FROM dbo.contenedor_detalle WHERE id_contenedor IN (SELECT id_contenedor FROM dbo.contenedor WHERE numero_contenedor IN ({marcas}))",
        tuple(CONTENEDORES),
    )
    e._exec(f"DELETE FROM dbo.contenedor WHERE numero_contenedor IN ({marcas})", tuple(CONTENEDORES))
    e._exec("DELETE FROM dbo.contenedor_factura WHERE numero_factura = ?", (FACTURA,))
    e._exec("DELETE FROM dbo.regla_traccion_origen WHERE origen IN (?, ?)", (ORIGEN, OTRO_ORIGEN))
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
        id_factura = int(e._commit_fetch(
            "INSERT INTO dbo.contenedor_factura (numero_factura, origen, fecha_arribo_pais, arribada, estado_tracking) "
            "OUTPUT INSERTED.id_factura VALUES (?, ?, '2033-01-10', 1, 'ARRIVED')",
            (FACTURA, ORIGEN),
        )[0])
        ids: List[int] = []
        for i, numero in enumerate(CONTENEDORES):
            origen_contenedor = OTRO_ORIGEN if i == len(CONTENEDORES) - 1 else ORIGEN
            id_cont = int(e._commit_fetch(
                "INSERT INTO dbo.contenedor (numero_contenedor, id_factura, origen, estado_operativo) "
                "OUTPUT INSERTED.id_contenedor VALUES (?, ?, ?, 'DISPONIBLE')",
                (numero, id_factura, origen_contenedor),
            )[0])
            e._exec(
                "INSERT INTO dbo.contenedor_detalle (id_contenedor, pn_factura, cantidad) VALUES (?, 'ZZT-PN', 10)",
                (id_cont,),
            )
            ids.append(id_cont)
        e._exec(
            "INSERT INTO dbo.regla_traccion_origen (origen, periodo, cantidad_max) VALUES (?, 'MENSUAL', 3)",
            (ORIGEN,),
        )
        token = create_access_token({"id_usuario": id_admin, "rol": "administrador"})
        yield {"client": TestClient(app), "h": {"Authorization": f"Bearer {token}"}, "ids": ids}
    finally:
        _limpiar()


def _guardar(c: Dict[str, Any], semana: int, lunes: date, ids: List[int]) -> Dict[str, Any]:
    detalles = [
        {"id_contenedor": cid, "fecha_asignada": (lunes + timedelta(days=i)).isoformat(), "dia_semana": i + 1, "orden_dia": 1}
        for i, cid in enumerate(ids)
    ]
    r = c["client"].post("/api/contenedores/guardar-plan", headers=c["h"], json={
        "anio": 2033, "semana": semana, "origen": ORIGEN,
        "fecha_inicio_semana": lunes.isoformat(), "fecha_fin_semana": (lunes + timedelta(days=4)).isoformat(),
        "detalles": detalles,
    })
    assert r.status_code == 200, r.text
    return r.json()


def test_confirmar_respeta_el_tope_mensual_entre_borradores(cliente):
    ids = cliente["ids"]
    plan_a = _guardar(cliente, SEMANA_A, LUNES_A, ids[0:2])
    plan_b = _guardar(cliente, SEMANA_B, LUNES_B, ids[2:4])

    r = cliente["client"].post(f"/api/contenedores/confirmar-plan/{plan_a['id_plan']}", headers=cliente["h"])
    assert r.status_code == 200, r.text

    r = cliente["client"].post(f"/api/contenedores/confirmar-plan/{plan_b['id_plan']}", headers=cliente["h"])
    assert r.status_code == 409, r.text
    assert "tope mensual de 3" in r.json()["detail"]

    estado = e._fetch_all("SELECT estado FROM dbo.plan_traccion_semanal WHERE id_plan = ?", (plan_b["id_plan"],))
    assert estado[0][0] == "Borrador"


def test_disponibles_por_origen_usa_el_mismo_origen_que_el_guardado(cliente):
    r = cliente["client"].get(
        "/api/contenedores/disponibles", headers=cliente["h"],
        params={"origen": ORIGEN.lower(), "arribados_only": "false", "anio": 2033, "semana": SEMANA_A},
    )
    assert r.status_code == 200, r.text
    numeros = {c["numero_contenedor"] for c in r.json()}
    assert numeros == set(CONTENEDORES[:-1])


def test_usuario_desactivado_pierde_acceso_aunque_tenga_token(cliente):
    e._exec("UPDATE dbo.usuario SET activo = 0 WHERE username = ?", (e.USUARIOS[0],))
    _cache_usuarios.clear()
    r = cliente["client"].get("/api/contenedores/reglas-traccion", headers=cliente["h"])
    assert r.status_code == 401
