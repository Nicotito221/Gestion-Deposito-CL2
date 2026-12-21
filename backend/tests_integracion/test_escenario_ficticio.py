import os
from datetime import date, timedelta
from typing import Any, Dict, Iterator, List, Tuple

import pytest
from fastapi.testclient import TestClient

from app.core import config
from app.core.config import get_db_connection
from app.core.security import create_access_token
from app.main import app

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

PROVEEDOR = "ZZT-PROV"
MATERIAL = "ZZT-MAT1"
MATERIAL_SIN_USO = "ZZT-MAT2"
PRODUCTO = "ZZT-PROD"
USUARIOS = ("zzt_admin", "zzt_deposito")
IMPORTACION = "ZZT escenario ficticio"
ANIO, MES = 2033, 3
BASE = date(ANIO, MES, 1) - timedelta(days=1)
PLAN_DIARIO = 10.0
FACTOR_USO = 2.0
STOCK_BASE = 1000.0


def _dia(n: int) -> date:
    return date(ANIO, MES, n)


def _exec(sql: str, params: Tuple[Any, ...] = ()) -> None:
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(sql, params)
        conn.commit()
    finally:
        cursor.close()
        conn.close()


def _fetch(sql: str, params: Tuple[Any, ...] = ()) -> Any:
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(sql, params)
        return cursor.fetchone()
    finally:
        cursor.close()
        conn.close()


def _borrar_por_columna(columna: str, valores: List[Any]) -> None:
    if not valores:
        return
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(
            "SELECT t.name FROM sys.columns c JOIN sys.tables t ON t.object_id = c.object_id WHERE c.name = ?",
            (columna,),
        )
        tablas = [str(r[0]) for r in cursor.fetchall()]
    finally:
        cursor.close()
        conn.close()
    placeholders = ",".join("?" for _ in valores)
    pendientes = tablas
    for _ in range(len(tablas) + 1):
        fallidas = []
        for tabla in pendientes:
            try:
                _exec(f"DELETE FROM dbo.[{tabla}] WHERE [{columna}] IN ({placeholders})", tuple(valores))
            except Exception:
                fallidas.append(tabla)
        if not fallidas:
            return
        pendientes = fallidas
    raise AssertionError(f"no se pudo limpiar {columna} en {pendientes}")


def _limpiar() -> None:
    usuarios = [r[0] for r in _fetch_all("SELECT id_usuario FROM dbo.usuario WHERE username IN (?, ?)", USUARIOS)]
    proveedores = [r[0] for r in _fetch_all("SELECT id_proveedor FROM dbo.proveedor WHERE codigo_proveedor = ?", (PROVEEDOR,))]
    ingresos = [r[0] for r in _fetch_all(
        f"SELECT id_ingreso FROM dbo.ingreso_material WHERE id_proveedor IN ({','.join('?' for _ in proveedores) or 'NULL'})",
        tuple(proveedores),
    )] if proveedores else []
    parametros = [r[0] for r in _fetch_all(
        "SELECT id_parametro FROM dbo.rundown_parametro_material WHERE id_material IN (?, ?)", (MATERIAL, MATERIAL_SIN_USO)
    )]
    conteos = [r[0] for r in _fetch_all(
        f"SELECT id_conteo FROM dbo.conteo WHERE id_usuario IN ({','.join('?' for _ in usuarios) or 'NULL'})", tuple(usuarios)
    )] if usuarios else []
    _borrar_por_columna("id_conteo", conteos)
    _borrar_por_columna("id_ingreso", ingresos)
    _borrar_por_columna("id_parametro", parametros)
    _borrar_por_columna("id_material", [MATERIAL, MATERIAL_SIN_USO])
    _borrar_por_columna("id_producto", [PRODUCTO])
    importaciones = [r[0] for r in _fetch_all("SELECT id_importacion FROM dbo.importacion_archivo WHERE nombre_archivo = ?", (IMPORTACION,))]
    _borrar_por_columna("id_importacion", importaciones)
    _borrar_por_columna("id_proveedor", proveedores)
    _borrar_por_columna("id_usuario", usuarios)
    _exec("DELETE FROM dbo.plan_mes_diario WHERE anio = ? AND mes = ?", (ANIO, MES))


def _fetch_all(sql: str, params: Tuple[Any, ...] = ()) -> List[Any]:
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(sql, params)
        return cursor.fetchall()
    finally:
        cursor.close()
        conn.close()


def _crear_usuario(username: str, rol: str) -> int:
    return int(_fetch(
        "INSERT INTO dbo.usuario (username, password_hash, nombre, apellido, rol, activo) OUTPUT INSERTED.id_usuario "
        "VALUES (?, 'x', 'Prueba', 'Ficticia', ?, 1)",
        (username, rol),
    )[0])


def _commit_fetch(sql: str, params: Tuple[Any, ...] = ()) -> Any:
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


@pytest.fixture(scope="module")
def escenario() -> Iterator[Dict[str, Any]]:
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")
    _limpiar()
    try:
        id_admin = int(_commit_fetch(
            "INSERT INTO dbo.usuario (username, password_hash, nombre, apellido, rol, activo) OUTPUT INSERTED.id_usuario "
            "VALUES (?, 'x', 'Prueba', 'Ficticia', 'administrador', 1)",
            (USUARIOS[0],),
        )[0])
        id_deposito = int(_commit_fetch(
            "INSERT INTO dbo.usuario (username, password_hash, nombre, apellido, rol, activo) OUTPUT INSERTED.id_usuario "
            "VALUES (?, 'x', 'Prueba', 'Ficticia', 'deposito', 1)",
            (USUARIOS[1],),
        )[0])
        for id_material in (MATERIAL, MATERIAL_SIN_USO):
            _exec("INSERT INTO dbo.material (id_material, nombre, unidad, activo, en_cl2) VALUES (?, 'Material ficticio', 'UN', 1, 1)", (id_material,))
        _exec("INSERT INTO dbo.producto (id_producto, nombre, descripcion, sector, activo) VALUES (?, ?, ?, 'ZZT', 1)", (PRODUCTO, PRODUCTO, PRODUCTO))

        client = TestClient(app)
        admin = {"Authorization": f"Bearer {create_access_token({'id_usuario': id_admin})}"}
        deposito = {"Authorization": f"Bearer {create_access_token({'id_usuario': id_deposito})}"}

        r = client.post("/api/rundown/proveedores", headers=admin, json={"codigo_proveedor": PROVEEDOR, "nombre": "Proveedor ficticio", "deposito_en_planta": False})
        assert r.status_code == 201, r.text
        id_proveedor = r.json()["id_proveedor"]
        r = client.post(f"/api/rundown/proveedores/{id_proveedor}/materiales", headers=admin, json={"id_material": MATERIAL, "descripcion": "Material ficticio"})
        assert r.status_code == 201, r.text
        id_parametro = r.json()["id_parametro"]
        r = client.post(f"/api/rundown/proveedores/{id_proveedor}/materiales", headers=admin, json={"id_material": MATERIAL_SIN_USO, "descripcion": "Sin consumo"})
        assert r.status_code == 201, r.text
        id_parametro_sin_uso = r.json()["id_parametro"]
        _exec("INSERT INTO dbo.rundown_parametro_producto (id_parametro, id_producto, factor_uso) VALUES (?, ?, ?)", (id_parametro, PRODUCTO, FACTOR_USO))
        _exec("IF NOT EXISTS (SELECT 1 FROM dbo.plan_mes_diario WHERE anio = ? AND mes = ?) INSERT INTO dbo.plan_mes_diario (anio, mes) VALUES (?, ?)", (ANIO, MES, ANIO, MES))
        id_importacion = int(_commit_fetch(
            "INSERT INTO dbo.importacion_archivo (tipo, nombre_archivo, id_usuario, estado, observacion) OUTPUT INSERTED.id_importacion "
            "VALUES ('produccion_planificada', ?, ?, 'procesada', 'escenario ficticio')",
            (IMPORTACION, id_admin),
        )[0])
        laborales = [d for d in (date(ANIO, MES, n) for n in range(1, 32)) if d.weekday() < 5]
        for d in laborales:
            _exec(
                "INSERT INTO dbo.produccion_planificada (id_producto, fecha, cantidad_planificada, id_importacion, id_usuario, fecha_carga) "
                "VALUES (?, ?, ?, ?, ?, SYSUTCDATETIME())",
                (PRODUCTO, d, PLAN_DIARIO, id_importacion, id_admin),
            )
        r = client.put("/api/rundown/stock-ajuste", headers=admin, json={
            "id_parametro": id_parametro, "id_proveedor": id_proveedor, "id_material": MATERIAL, "fecha": BASE.isoformat(),
            "tipo_stock": "total", "stock_ajustado": STOCK_BASE, "stock_planta": STOCK_BASE, "stock_cl2": 0.0,
        })
        assert r.status_code == 200, r.text
        r = client.put("/api/rundown/stock-ajuste", headers=admin, json={
            "id_parametro": id_parametro_sin_uso, "id_proveedor": id_proveedor, "id_material": MATERIAL_SIN_USO, "fecha": BASE.isoformat(),
            "tipo_stock": "total", "stock_ajustado": 300.0, "stock_planta": 300.0, "stock_cl2": 0.0,
        })
        assert r.status_code == 200, r.text

        yield {
            "client": client, "admin": admin, "deposito": deposito, "id_proveedor": id_proveedor,
            "id_parametro": id_parametro, "laborales": set(laborales),
        }
    finally:
        _limpiar()


def _rundown(e: Dict[str, Any], anio: int = ANIO, mes: int = MES, material: str = MATERIAL) -> Dict[str, Any]:
    r = e["client"].get(f"/api/rundown/proveedor/{PROVEEDOR}", headers=e["admin"], params={"alcance": "total", "periodo": f"{anio:04d}-{mes:02d}"})
    assert r.status_code == 200, r.text
    mats = [m for m in r.json()["materiales"] if m["id_material"] == material]
    assert len(mats) == 1
    return mats[0]


def _celda(material: Dict[str, Any], d: date) -> Dict[str, Any]:
    return next(c for c in material["dias"] if c["fecha"] == d.isoformat())


def _crear_ingreso(e: Dict[str, Any], factura: str, cantidad: float, llegada: date, via: str) -> Dict[str, Any]:
    r = e["client"].post("/api/ingresos", headers=e["admin"], json={
        "id_proveedor": e["id_proveedor"], "numero_factura": factura, "fecha_estimada_llegada": llegada.isoformat(),
        "tipo_via": via, "items": [{"id_material": MATERIAL, "cantidad_facturada": cantidad}],
    })
    assert r.status_code == 201, r.text
    return r.json()


def test_01_stock_cargado_es_cierre_y_consumo_sale_del_plan(escenario):
    m = _rundown(escenario)
    assert m["stock_inicial_total"] == STOCK_BASE
    primero = _celda(m, _dia(1))
    uso = PLAN_DIARIO * FACTOR_USO if _dia(1) in escenario["laborales"] else 0.0
    assert primero["uso"] == uso
    assert primero["stock_final"] == STOCK_BASE - uso
    sabado = next(d for d in (_dia(n) for n in range(1, 8)) if d.weekday() == 5)
    assert _celda(m, sabado)["uso"] == 0.0


def test_02_ingreso_pendiente_sin_via_ni_fecha_se_rechaza(escenario):
    r = escenario["client"].post("/api/ingresos", headers=escenario["admin"], json={
        "id_proveedor": escenario["id_proveedor"], "numero_factura": "ZZT-F0",
        "items": [{"id_material": MATERIAL, "cantidad_facturada": 5}],
    })
    assert r.status_code == 422


def test_03_ingreso_pendiente_aparece_en_fecha_estimada_con_factura(escenario):
    ingreso = _crear_ingreso(escenario, "ZZT-F1", 40, _dia(10), "Maritimo")
    escenario["ingreso_f1"] = ingreso["id_ingreso"]
    assert ingreso["estado"] == "pendiente"
    celda = _celda(_rundown(escenario), _dia(10))
    assert celda["plan_maritimo"] == 40.0
    assert celda["maritimo_factura"] == "ZZT-F1"
    assert celda["maritimo_estado"] == "planificado"


def test_04_recepcion_con_faltante_confirma_lo_recibido_y_cierra_el_ingreso(escenario):
    stock_antes = _fetch("SELECT ISNULL(SUM(CAST(stock_actual AS FLOAT)), 0) FROM dbo.stock_deposito WHERE id_material = ?", (MATERIAL,))[0]
    r = escenario["client"].put(f"/api/ingresos/{escenario['ingreso_f1']}/recepcion", headers=escenario["admin"], json={
        "fecha_recepcion": _dia(10).isoformat(), "items": [{"id_material": MATERIAL, "cantidad_recibida": 38}],
    })
    assert r.status_code == 200, r.text
    ingreso = r.json()
    assert ingreso["estado"] == "incompleto"
    assert ingreso["cantidad_faltante"] == 2.0

    m = _rundown(escenario)
    celda = _celda(m, _dia(10))
    assert celda["plan_maritimo"] == 38.0
    assert celda["maritimo_estado"] == "confirmado"
    assert m["total_ingresos"] == 38.0

    stock_despues = _fetch("SELECT ISNULL(SUM(CAST(stock_actual AS FLOAT)), 0) FROM dbo.stock_deposito WHERE id_material = ?", (MATERIAL,))[0]
    assert float(stock_despues) - float(stock_antes) == 38.0


def test_05_trazabilidad_del_ingreso(escenario):
    r = escenario["client"].get("/api/auditoria/eventos", headers=escenario["admin"], params={"entidad": "ingreso", "id_entidad": str(escenario["ingreso_f1"])})
    assert r.status_code == 200, r.text
    tipos = {ev["tipo_evento"] for ev in r.json()["items"]}
    assert {"alta", "recepcion_incompleta"} <= tipos
    detalle = " ".join(ev["detalle"] or "" for ev in r.json()["items"])
    assert "2" in detalle


def test_06_deposito_ve_remitos_pero_no_trazabilidad(escenario):
    assert escenario["client"].get("/api/ingresos", headers=escenario["deposito"]).status_code == 200
    assert escenario["client"].get("/api/auditoria/eventos", headers=escenario["deposito"]).status_code == 403


def test_07_dos_facturas_el_mismo_dia_se_suman_sin_mezclarse(escenario):
    _crear_ingreso(escenario, "ZZT-F2", 15, _dia(14), "Aereo")
    _crear_ingreso(escenario, "ZZT-F3", 5, _dia(14), "Aereo")
    celda = _celda(_rundown(escenario), _dia(14))
    assert celda["pedidos_aereos"] == 20.0
    assert celda["aereo_varias_facturas"] is True
    filas = _fetch_all(
        "SELECT factura_numero, CAST(cantidad AS FLOAT) FROM dbo.rundown_transito_arribo WHERE id_material = ? AND fecha_eta = ? ORDER BY factura_numero",
        (MATERIAL, _dia(14)),
    )
    assert [(str(f), float(c)) for f, c in filas] == [("ZZT-F2", 15.0), ("ZZT-F3", 5.0)]


def test_08_arrastrar_un_arribo_lo_mueve_sin_cambiar_estado(escenario):
    _crear_ingreso(escenario, "ZZT-F4", 7, _dia(16), "Maritimo")
    r = escenario["client"].put("/api/rundown/ingreso-dia", headers=escenario["admin"], json={
        "id_proveedor": escenario["id_proveedor"], "id_material": MATERIAL, "fecha_eta": _dia(18).isoformat(),
        "tipo_via": "Maritimo", "cantidad": 7, "factura_numero": "ZZT-F4", "fecha_origen": _dia(16).isoformat(),
        "estado": "planificado", "destino": "total", "solo_mover": True,
    })
    assert r.status_code == 200, r.text
    m = _rundown(escenario)
    assert _celda(m, _dia(16))["plan_maritimo"] == 0.0
    destino = _celda(m, _dia(18))
    assert destino["plan_maritimo"] == 7.0
    assert destino["maritimo_estado"] == "planificado"
    assert destino["maritimo_factura"] == "ZZT-F4"


def test_08b_editar_en_el_modal_cambiando_fecha_aplica_tambien_la_cantidad(escenario):
    _crear_ingreso(escenario, "ZZT-F5", 9, _dia(23), "Maritimo")
    r = escenario["client"].put("/api/rundown/ingreso-dia", headers=escenario["admin"], json={
        "id_proveedor": escenario["id_proveedor"], "id_material": MATERIAL, "fecha_eta": _dia(25).isoformat(),
        "tipo_via": "Maritimo", "cantidad": 12, "factura_numero": "ZZT-F5", "factura_origen": "ZZT-F5",
        "fecha_origen": _dia(23).isoformat(), "estado": "planificado", "destino": "total", "observacion": "cambio",
    })
    assert r.status_code == 200, r.text
    m = _rundown(escenario)
    assert _celda(m, _dia(23))["plan_maritimo"] == 0.0
    destino = _celda(m, _dia(25))
    assert destino["plan_maritimo"] == 12.0
    assert destino["maritimo_obs"] == "cambio"
    r = escenario["client"].put("/api/rundown/ingreso-dia", headers=escenario["admin"], json={
        "id_proveedor": escenario["id_proveedor"], "id_material": MATERIAL, "fecha_eta": _dia(25).isoformat(),
        "tipo_via": "Maritimo", "cantidad": 9, "factura_numero": "ZZT-F5", "factura_origen": "ZZT-F5",
        "estado": "planificado", "destino": "total",
    })
    assert r.status_code == 200, r.text


def test_09_stock_final_cuadra_con_plan_e_ingresos(escenario):
    m = _rundown(escenario)
    uso_total = PLAN_DIARIO * FACTOR_USO * len(escenario["laborales"])
    ultimo = m["dias"][-1]
    assert round(ultimo["stock_final"], 2) == round(STOCK_BASE - uso_total + 38 + 20 + 7 + 9, 2)
    assert m["total_uso"] == uso_total


def test_10_mes_siguiente_abre_con_el_cierre_y_proyecta_el_ultimo_plan(escenario):
    marzo = _rundown(escenario)
    abril = _rundown(escenario, ANIO, MES + 1)
    assert abril["stock_inicial_total"] == marzo["dias"][-1]["stock_final"]
    assert abril["stock_inicial_planta"] == marzo["dias"][-1]["stock_planta"]
    assert round(abril["total_uso"], 2) == round(marzo["total_uso"], 2)


def test_10b_material_sin_consumo_no_tiene_doh_ni_alerta(escenario):
    for anio, mes in ((ANIO, MES), (ANIO, MES + 1)):
        m = _rundown(escenario, anio, mes, MATERIAL_SIN_USO)
        assert all(d["uso"] == 0.0 for d in m["dias"])
        assert all(d["stock_final"] == 300.0 for d in m["dias"])
        assert all(d["dias_cobertura"] is None for d in m["dias"])
        assert not any(d["alerta_quiebre"] for d in m["dias"])


def test_11_conteo_compara_contra_el_cierre_de_la_fecha_y_la_fija(escenario):
    fecha = _dia(21)
    siguiente = _dia(22)
    antes = _rundown(escenario)
    teorico = _celda(antes, fecha)["stock_planta"]

    r = escenario["client"].get("/api/conteo/materiales", headers=escenario["admin"], params={"search": MATERIAL, "target_date": fecha.isoformat()})
    assert r.status_code == 200, r.text
    assert next(i for i in r.json() if i["id_material"] == MATERIAL)["stock_teorico"] == teorico

    contado = teorico - 50
    r = escenario["client"].post("/api/conteo", headers=escenario["admin"], json={
        "fecha_impacto": fecha.isoformat(), "items": [{"id_material": MATERIAL, "stock_contado": contado}],
    })
    assert r.status_code == 201, r.text
    item = r.json()["items"][0]
    assert item["stock_teorico"] == teorico

    despues = _rundown(escenario)
    assert _celda(despues, fecha)["stock_planta"] == contado
    uso_siguiente = PLAN_DIARIO * FACTOR_USO if siguiente in escenario["laborales"] else 0.0
    assert _celda(despues, siguiente)["stock_planta"] == contado - uso_siguiente
