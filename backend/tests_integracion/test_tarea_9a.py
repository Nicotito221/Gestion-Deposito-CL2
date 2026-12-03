import os
from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

import pytest
from pydantic import ValidationError

from app.core import config
from app.core.config import get_db_connection
from app.core.time import get_argentina_today
from app.repositories.ingreso_repository import IngresoRepository
from app.repositories.rundown_repository import RundownRepository
from app.schemas.ingreso import IngresoConfirmarRecepcion, IngresoCreate, IngresoRecepcionItem
from database.init_db import execute_sql_file

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

FACTURA = "TEST-9A"
MIGRACION = Path(__file__).resolve().parents[1] / "database" / "24_ingresos_en_rundown.sql"


@pytest.fixture(autouse=True)
def solo_base_de_prueba():
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")


def _fetch(sql: str, params: Tuple[Any, ...] = ()) -> Any:
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(sql, params)
        return cursor.fetchone()
    finally:
        cursor.close()
        conn.close()


def _fetchall(sql: str, params: Tuple[Any, ...] = ()) -> List[Tuple[Any, ...]]:
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(sql, params)
        return [tuple(r) for r in cursor.fetchall()]
    finally:
        cursor.close()
        conn.close()


def _exec(sql: str, params: Tuple[Any, ...] = ()) -> None:
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(sql, params)
        conn.commit()
    finally:
        cursor.close()
        conn.close()


def _stock_actual(id_material: str) -> float:
    row = _fetch("SELECT ISNULL(stock_actual, 0.0) FROM dbo.stock_deposito WHERE id_material = ?", (id_material,))
    return float(row[0]) if row else 0.0


def _arribos(id_material: str) -> List[Tuple[Any, ...]]:
    return _fetchall(
        """
        SELECT estado, CAST(cantidad AS FLOAT), fecha_eta, tipo_via, factura_numero
        FROM dbo.rundown_transito_arribo
        WHERE id_material = ? AND factura_numero = ?
        ORDER BY id_transito
        """,
        (id_material, FACTURA),
    )


def _limpiar(id_material: str) -> None:
    _exec("DELETE FROM dbo.rundown_transito_arribo WHERE id_material = ? AND factura_numero = ?", (id_material, FACTURA))
    for (id_ingreso,) in _fetchall("SELECT id_ingreso FROM dbo.ingreso_material WHERE numero_factura = ?", (FACTURA,)):
        _exec("UPDATE dbo.movimiento_stock SET id_ingreso = NULL WHERE id_ingreso = ?", (id_ingreso,))
        _exec("DELETE FROM dbo.ingreso_material_detalle WHERE id_ingreso = ?", (id_ingreso,))
        _exec("DELETE FROM dbo.ingreso_material WHERE id_ingreso = ?", (id_ingreso,))


@pytest.fixture
def material_cl2() -> Iterator[Dict[str, Any]]:
    row = _fetch(
        """
        SELECT TOP 1 m.id_proveedor, m.id_material
        FROM dbo.rundown_parametro_material m
        JOIN dbo.proveedor p ON p.id_proveedor = m.id_proveedor
        WHERE m.activo = 1 AND ISNULL(p.deposito_en_planta, 0) = 0
        """
    )
    if not row:
        pytest.fail("no hay proveedor sin deposito_en_planta en la base de prueba")
    datos: Dict[str, Any] = {"id_proveedor": int(row[0]), "id_material": str(row[1])}
    original = _fetch("SELECT stock_actual FROM dbo.stock_deposito WHERE id_material = ?", (datos["id_material"],))
    _limpiar(datos["id_material"])
    try:
        yield datos
    finally:
        _limpiar(datos["id_material"])
        if original is None:
            _exec("DELETE FROM dbo.stock_deposito WHERE id_material = ?", (datos["id_material"],))
        else:
            _exec(
                "UPDATE dbo.stock_deposito SET stock_actual = ? WHERE id_material = ?",
                (original[0], datos["id_material"]),
            )


def _crear_pendiente(datos: Dict[str, Any], eta, via: str = "Maritimo", cantidad: float = 100.0) -> int:
    return IngresoRepository().create_ingreso(
        IngresoCreate(
            id_proveedor=datos["id_proveedor"],
            numero_factura=FACTURA,
            fecha_estimada_llegada=eta,
            tipo_via=via,
            items=[{"id_material": datos["id_material"], "cantidad_facturada": cantidad}],
        )
    )


def test_ciclo_pendiente_recepcion_incompleta_reintento_y_baja(material_cl2: Dict[str, Any]):
    repo = IngresoRepository()
    id_material = material_cl2["id_material"]
    stock_inicial = _stock_actual(id_material)
    eta = get_argentina_today() + timedelta(days=5)
    hoy = get_argentina_today()

    id_ingreso = _crear_pendiente(material_cl2, eta)
    arribos = _arribos(id_material)
    assert len(arribos) == 1
    estado, cantidad, fecha_eta, via, factura = arribos[0]
    assert (estado, cantidad, fecha_eta, via, factura) == ("planificado", 100.0, eta, "Maritimo", FACTURA)

    detalle = repo.confirmar_recepcion(
        id_ingreso,
        IngresoConfirmarRecepcion(
            fecha_recepcion=hoy,
            items=[IngresoRecepcionItem(id_material=id_material, cantidad_recibida=98)],
        ),
    )
    assert [a[0] for a in _arribos(id_material)] == ["confirmado"]
    assert _arribos(id_material)[0][1] == 98.0
    assert _arribos(id_material)[0][2] == hoy
    assert _stock_actual(id_material) == pytest.approx(stock_inicial + 98)
    assert detalle["estado"] == "incompleto"
    assert detalle["items"][0]["cantidad_faltante"] == 2

    with pytest.raises(ValueError, match="ya fue recibido"):
        repo.confirmar_recepcion(
            id_ingreso,
            IngresoConfirmarRecepcion(
                fecha_recepcion=hoy,
                items=[IngresoRecepcionItem(id_material=id_material, cantidad_recibida=100)],
            ),
        )
    assert _stock_actual(id_material) == pytest.approx(stock_inicial + 98)

    assert repo.delete_ingreso(id_ingreso) is True
    assert _arribos(id_material) == []
    assert _stock_actual(id_material) == pytest.approx(stock_inicial)


def test_ingreso_pendiente_sin_via_o_sin_fecha_es_rechazado():
    base: Dict[str, Any] = {
        "id_proveedor": 1,
        "numero_factura": FACTURA,
        "items": [{"id_material": "M", "cantidad_facturada": 1}],
    }
    with pytest.raises(ValidationError):
        IngresoCreate(**base, tipo_via="Maritimo")
    with pytest.raises(ValidationError):
        IngresoCreate(**base, fecha_estimada_llegada=get_argentina_today())


def test_arribo_cargado_a_mano_no_se_duplica(material_cl2: Dict[str, Any]):
    id_material = material_cl2["id_material"]
    eta = get_argentina_today() + timedelta(days=5)
    _exec(
        """
        INSERT INTO dbo.rundown_transito_arribo (
            id_proveedor, id_material, fecha_eta, tipo_via, factura_numero, cantidad, estado, destino
        )
        VALUES (?, ?, ?, 'Maritimo', ?, 60, 'planificado', 'total')
        """,
        (material_cl2["id_proveedor"], id_material, eta, FACTURA),
    )

    _crear_pendiente(material_cl2, eta)

    arribos = _arribos(id_material)
    assert len(arribos) == 1
    assert arribos[0][1] == 100.0


def test_dos_facturas_mismo_material_fecha_y_via_no_se_mezclan(material_cl2: Dict[str, Any]):
    repo = IngresoRepository()
    id_material = material_cl2["id_material"]
    otra = "TEST-9A-B"
    eta = get_argentina_today() + timedelta(days=5)
    id_a = _crear_pendiente(material_cl2, eta, cantidad=100.0)
    id_b = repo.create_ingreso(
        IngresoCreate(
            id_proveedor=material_cl2["id_proveedor"],
            numero_factura=otra,
            fecha_estimada_llegada=eta,
            tipo_via="Maritimo",
            items=[{"id_material": id_material, "cantidad_facturada": 30}],
        )
    )
    try:
        filas = _fetchall(
            "SELECT estado, factura_numero, CAST(cantidad AS FLOAT) FROM dbo.rundown_transito_arribo "
            "WHERE id_material = ? AND factura_numero IN (?, ?) ORDER BY factura_numero",
            (id_material, FACTURA, otra),
        )
        assert filas == [("planificado", FACTURA, 100.0), ("planificado", otra, 30.0)]

        repo.confirmar_recepcion(
            id_a,
            IngresoConfirmarRecepcion(
                fecha_recepcion=get_argentina_today(),
                items=[IngresoRecepcionItem(id_material=id_material, cantidad_recibida=100)],
            ),
        )
        filas = _fetchall(
            "SELECT estado, factura_numero, CAST(cantidad AS FLOAT) FROM dbo.rundown_transito_arribo "
            "WHERE id_material = ? AND factura_numero IN (?, ?) ORDER BY factura_numero",
            (id_material, FACTURA, otra),
        )
        assert filas == [("confirmado", FACTURA, 100.0), ("planificado", otra, 30.0)]
    finally:
        repo.delete_ingreso(id_a)
        repo.delete_ingreso(id_b)
        _exec("DELETE FROM dbo.rundown_transito_arribo WHERE id_material = ? AND factura_numero = ?", (id_material, otra))


def test_dos_facturas_con_la_misma_oc_generan_dos_arribos(material_cl2: Dict[str, Any]):
    repo = IngresoRepository()
    id_material = material_cl2["id_material"]
    otra = "TEST-9A-C"
    eta = get_argentina_today() + timedelta(days=6)
    ids = []
    try:
        for factura, cantidad in ((FACTURA, 100), (otra, 30)):
            ids.append(
                repo.create_ingreso(
                    IngresoCreate(
                        id_proveedor=material_cl2["id_proveedor"],
                        numero_factura=factura,
                        orden_compra="OC-TEST-9A",
                        fecha_estimada_llegada=eta,
                        tipo_via="Maritimo",
                        items=[{"id_material": id_material, "cantidad_facturada": cantidad}],
                    )
                )
            )
        filas = _fetchall(
            "SELECT estado, factura_numero, CAST(cantidad AS FLOAT) FROM dbo.rundown_transito_arribo "
            "WHERE id_material = ? AND po_numero = 'OC-TEST-9A' ORDER BY factura_numero",
            (id_material,),
        )
        assert filas == [("planificado", FACTURA, 100.0), ("planificado", otra, 30.0)]
    finally:
        for id_ingreso in ids:
            repo.delete_ingreso(id_ingreso)
        _exec("DELETE FROM dbo.rundown_transito_arribo WHERE id_material = ? AND po_numero = 'OC-TEST-9A'", (id_material,))


def test_edicion_manual_en_cero_no_toca_el_arribo_de_una_factura(material_cl2: Dict[str, Any]):
    id_material = material_cl2["id_material"]
    eta = get_argentina_today() + timedelta(days=5)
    _crear_pendiente(material_cl2, eta)

    RundownRepository().upsert_ingreso_dia(
        id_proveedor=material_cl2["id_proveedor"],
        id_material=id_material,
        fecha_eta=eta,
        tipo_via="Maritimo",
        cantidad=0.0,
    )

    arribos = _arribos(id_material)
    assert len(arribos) == 1
    assert arribos[0][1] == 100.0


def test_edicion_manual_confirmada_absorbe_el_planificado_de_la_misma_factura(material_cl2: Dict[str, Any]):
    id_material = material_cl2["id_material"]
    eta = get_argentina_today() + timedelta(days=5)
    stock_inicial = _stock_actual(id_material)
    for estado, cantidad in (("planificado", 50), ("confirmado", 30)):
        _exec(
            """
            INSERT INTO dbo.rundown_transito_arribo (
                id_proveedor, id_material, fecha_eta, tipo_via, factura_numero, cantidad, estado, destino
            )
            VALUES (?, ?, ?, 'Maritimo', ?, ?, ?, 'total')
            """,
            (material_cl2["id_proveedor"], id_material, eta, FACTURA, cantidad, estado),
        )

    RundownRepository().upsert_ingreso_dia(
        id_proveedor=material_cl2["id_proveedor"],
        id_material=id_material,
        fecha_eta=eta,
        tipo_via="Maritimo",
        cantidad=80.0,
        factura_numero=FACTURA,
        estado="confirmado",
    )

    arribos = _arribos(id_material)
    assert len(arribos) == 1
    assert arribos[0][0] == "confirmado"
    assert arribos[0][1] == 80.0
    assert _stock_actual(id_material) == pytest.approx(stock_inicial + 50)


def test_migracion_24_es_idempotente_y_registra_version_una_vez():
    execute_sql_file(MIGRACION)
    ingresos_antes = _fetchall("SELECT COUNT(*) FROM dbo.rundown_transito_arribo WHERE estado = 'planificado'")
    execute_sql_file(MIGRACION)

    assert _fetchall("SELECT COUNT(*) FROM dbo.rundown_transito_arribo WHERE estado = 'planificado'") == ingresos_antes
    assert _fetchall("SELECT COUNT(*) FROM dbo.schema_migration WHERE version = '24'") == [(1,)]
    assert _fetch("SELECT COL_LENGTH('dbo.ingreso_material', 'fecha_estimada_llegada')")[0] is not None
    assert _fetch("SELECT COL_LENGTH('dbo.ingreso_material', 'tipo_via')")[0] is not None
    assert _fetch("SELECT 1 FROM sys.indexes WHERE name = 'UX_rta_clave_factura'") is not None
    assert _fetch("SELECT 1 FROM sys.indexes WHERE name = 'UX_rta_clave'") is None


OC_MIGRACION = "TEST-9A-OC"


def test_migracion_24_completa_el_planificado_sin_factura_de_la_misma_oc_y_suma_lineas(material_cl2: Dict[str, Any]):
    id_material = material_cl2["id_material"]
    eta = get_argentina_today() + timedelta(days=12)
    id_ingreso = IngresoRepository().create_ingreso(
        IngresoCreate(
            id_proveedor=material_cl2["id_proveedor"],
            numero_factura=FACTURA,
            orden_compra=OC_MIGRACION,
            fecha_estimada_llegada=eta,
            tipo_via="Aereo",
            items=[{"id_material": id_material, "cantidad_facturada": 30.0}],
        )
    )
    version_original = _fetch("SELECT descripcion, aplicado_en FROM dbo.schema_migration WHERE version = '24'")
    try:
        _exec(
            """
            INSERT INTO dbo.ingreso_material_detalle (id_ingreso, id_material, cantidad_facturada, cantidad_recibida, conforme)
            VALUES (?, ?, 20.0, 0.0, 1)
            """,
            (id_ingreso, id_material),
        )
        _exec("DELETE FROM dbo.rundown_transito_arribo WHERE id_material = ? AND factura_numero = ?", (id_material, FACTURA))
        _exec(
            """
            INSERT INTO dbo.rundown_transito_arribo
            (id_proveedor, id_material, fecha_eta, tipo_via, po_numero, factura_numero, cantidad, estado, destino)
            VALUES (?, ?, ?, 'Maritimo', ?, NULL, 99.0, 'planificado', 'total')
            """,
            (material_cl2["id_proveedor"], id_material, eta - timedelta(days=5), f" {OC_MIGRACION} "),
        )
        id_manual = _fetch(
            "SELECT id_transito FROM dbo.rundown_transito_arribo WHERE id_material = ? AND LTRIM(RTRIM(po_numero)) = ?",
            (id_material, OC_MIGRACION),
        )[0]
        _exec("DELETE FROM dbo.schema_migration WHERE version = '24'")

        execute_sql_file(MIGRACION)
        filas = _fetchall(
            """
            SELECT id_transito, estado, CAST(cantidad AS FLOAT), fecha_eta, tipo_via, factura_numero
            FROM dbo.rundown_transito_arribo
            WHERE id_material = ? AND (factura_numero = ? OR LTRIM(RTRIM(po_numero)) = ?)
            """,
            (id_material, FACTURA, OC_MIGRACION),
        )
        assert filas == [(id_manual, "planificado", 50.0, eta, "Aereo", FACTURA)]

        execute_sql_file(MIGRACION)
        assert _fetchall(
            """
            SELECT id_transito, estado, CAST(cantidad AS FLOAT), fecha_eta, tipo_via, factura_numero
            FROM dbo.rundown_transito_arribo
            WHERE id_material = ? AND (factura_numero = ? OR LTRIM(RTRIM(po_numero)) = ?)
            """,
            (id_material, FACTURA, OC_MIGRACION),
        ) == filas
        assert _fetchall("SELECT COUNT(*) FROM dbo.schema_migration WHERE version = '24'") == [(1,)]
    finally:
        _exec(
            "DELETE FROM dbo.rundown_transito_arribo WHERE id_material = ? AND LTRIM(RTRIM(po_numero)) = ?",
            (id_material, OC_MIGRACION),
        )
        if version_original is not None:
            _exec("DELETE FROM dbo.schema_migration WHERE version = '24'")
            _exec(
                "INSERT INTO dbo.schema_migration (version, descripcion, aplicado_en) VALUES ('24', ?, ?)",
                (version_original[0], version_original[1]),
            )
