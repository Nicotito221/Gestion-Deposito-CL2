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


def test_migracion_24_es_idempotente_y_registra_version_una_vez():
    execute_sql_file(MIGRACION)
    ingresos_antes = _fetchall("SELECT COUNT(*) FROM dbo.rundown_transito_arribo WHERE estado = 'planificado'")
    execute_sql_file(MIGRACION)

    assert _fetchall("SELECT COUNT(*) FROM dbo.rundown_transito_arribo WHERE estado = 'planificado'") == ingresos_antes
    assert _fetchall("SELECT COUNT(*) FROM dbo.schema_migration WHERE version = '24'") == [(1,)]
    assert _fetch("SELECT COL_LENGTH('dbo.ingreso_material', 'fecha_estimada_llegada')")[0] is not None
    assert _fetch("SELECT COL_LENGTH('dbo.ingreso_material', 'tipo_via')")[0] is not None
