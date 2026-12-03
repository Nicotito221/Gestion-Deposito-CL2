import os
from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, Iterator, List, Tuple

import pytest

from app.core import config
from app.core.config import get_db_connection
from app.core.time import get_argentina_today
from app.repositories.auditoria_repository import AuditoriaRepository
from app.repositories.ingreso_repository import IngresoRepository
from app.repositories.rundown_repository import RundownRepository
from app.schemas.ingreso import IngresoConfirmarRecepcion, IngresoCreate, IngresoRecepcionItem
from database.init_db import execute_sql_file

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

FACTURA = "TEST-12A"
MIGRACION = Path(__file__).resolve().parents[1] / "database" / "25_trazabilidad.sql"


@pytest.fixture(autouse=True)
def solo_base_de_prueba():
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")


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


def _limpiar(id_material: str) -> None:
    _exec("DELETE FROM dbo.rundown_transito_arribo WHERE id_material = ? AND factura_numero = ?", (id_material, FACTURA))
    for (id_ingreso,) in _fetchall("SELECT id_ingreso FROM dbo.ingreso_material WHERE numero_factura = ?", (FACTURA,)):
        _exec("DELETE FROM dbo.auditoria WHERE entidad = 'ingreso' AND id_entidad = ?", (str(id_ingreso),))
        _exec("UPDATE dbo.movimiento_stock SET id_ingreso = NULL WHERE id_ingreso = ?", (id_ingreso,))
        _exec("DELETE FROM dbo.ingreso_material_detalle WHERE id_ingreso = ?", (id_ingreso,))
        _exec("DELETE FROM dbo.ingreso_material WHERE id_ingreso = ?", (id_ingreso,))


@pytest.fixture
def material_cl2() -> Iterator[Dict[str, Any]]:
    filas = _fetchall(
        """
        SELECT TOP 1 m.id_proveedor, m.id_material, m.id_parametro
        FROM dbo.rundown_parametro_material m
        JOIN dbo.proveedor p ON p.id_proveedor = m.id_proveedor
        WHERE m.activo = 1 AND ISNULL(p.deposito_en_planta, 0) = 0
        """
    )
    if not filas:
        pytest.fail("no hay proveedor sin deposito_en_planta en la base de prueba")
    datos: Dict[str, Any] = {
        "id_proveedor": int(filas[0][0]),
        "id_material": str(filas[0][1]),
        "id_parametro": int(filas[0][2]),
    }
    original = _fetchall("SELECT stock_actual FROM dbo.stock_deposito WHERE id_material = ?", (datos["id_material"],))
    usuario = _fetchall("SELECT TOP 1 id_usuario FROM dbo.usuario WHERE activo = 1 ORDER BY id_usuario")
    datos["id_usuario"] = int(usuario[0][0])
    _limpiar(datos["id_material"])
    try:
        yield datos
    finally:
        _limpiar(datos["id_material"])
        _exec("DELETE FROM dbo.rundown_stock_ajuste WHERE id_parametro = ? AND observacion = 'TEST-12A'", (datos["id_parametro"],))
        _exec("DELETE FROM dbo.auditoria WHERE entidad = 'stock' AND id_entidad = ? AND detalle LIKE '%TEST-12A%'", (datos["id_material"],))
        if not original:
            _exec("DELETE FROM dbo.stock_deposito WHERE id_material = ?", (datos["id_material"],))
        else:
            _exec("UPDATE dbo.stock_deposito SET stock_actual = ? WHERE id_material = ?", (original[0][0], datos["id_material"]))


def _eventos(entidad: str, id_entidad: str) -> List[Dict[str, Any]]:
    items, _ = AuditoriaRepository().get_eventos(entidad, id_entidad, None, None, 1, 200)
    return list(reversed(items))


def test_migracion_25_es_idempotente():
    execute_sql_file(MIGRACION)
    execute_sql_file(MIGRACION)

    assert _fetchall("SELECT COUNT(*) FROM dbo.schema_migration WHERE version = '25'") == [(1,)]
    assert _fetchall("SELECT 1 FROM sys.indexes WHERE name = 'IX_auditoria_entidad'") != []
    definicion = _fetchall("SELECT definition FROM sys.check_constraints WHERE name = 'CK_auditoria_entidad'")[0][0]
    assert all(valor in definicion for valor in ("'ingreso'", "'arribo'", "'rundown'", "'calendario'", "'pedido'"))
    definicion = _fetchall("SELECT definition FROM sys.check_constraints WHERE name = 'CK_auditoria_tipo_evento'")[0][0]
    assert all(valor in definicion for valor in ("'alta'", "'recepcion_incompleta'", "'plan_semanal'", "'ajuste'"))
    longitud = _fetchall(
        "SELECT max_length, TYPE_NAME(user_type_id) FROM sys.columns WHERE object_id = OBJECT_ID('dbo.auditoria') AND name = 'detalle'"
    )[0]
    assert longitud == (2000, "nvarchar")
    assert _fetchall(
        """
        SELECT COUNT(*) FROM sys.check_constraints
        WHERE parent_object_id = OBJECT_ID('dbo.auditoria')
          AND name IN ('CK_auditoria_entidad', 'CK_auditoria_tipo_evento') AND is_not_trusted = 0
        """
    ) == [(2,)]


def test_circuito_ingreso_deja_alta_recepcion_incompleta_y_eliminacion_con_usuario(material_cl2: Dict[str, Any]):
    execute_sql_file(MIGRACION)
    repo = IngresoRepository()
    id_material = material_cl2["id_material"]
    id_usuario = material_cl2["id_usuario"]
    hoy = get_argentina_today()

    id_ingreso = repo.create_ingreso(
        IngresoCreate(
            id_proveedor=material_cl2["id_proveedor"],
            numero_factura=FACTURA,
            fecha_estimada_llegada=hoy + timedelta(days=5),
            tipo_via="Maritimo",
            items=[{"id_material": id_material, "cantidad_facturada": 100}],
        ),
        id_usuario=id_usuario,
    )
    repo.confirmar_recepcion(
        id_ingreso,
        IngresoConfirmarRecepcion(
            fecha_recepcion=hoy,
            items=[IngresoRecepcionItem(id_material=id_material, cantidad_recibida=98)],
        ),
        id_usuario=id_usuario,
    )

    RundownRepository().upsert_stock_ajuste(
        id_parametro=material_cl2["id_parametro"],
        id_proveedor=material_cl2["id_proveedor"],
        id_material=id_material,
        fecha=hoy + timedelta(days=60),
        tipo_stock="total",
        stock_ajustado=500.0,
        observacion="TEST-12A",
        id_usuario=id_usuario,
    )

    repo.delete_ingreso(id_ingreso, id_usuario=id_usuario)

    eventos = _eventos("ingreso", str(id_ingreso))
    assert [e["tipo_evento"] for e in eventos] == ["alta", "recepcion_incompleta", "eliminacion"]
    assert f"{id_material}:100" in eventos[0]["detalle"]
    assert f"faltantes={id_material}:2" in eventos[1]["detalle"]
    assert f"recibidos={id_material}:98" in eventos[1]["detalle"]
    assert "estado_previo=incompleto" in eventos[2]["detalle"]
    assert all(e["usuario"] != "Sistema" for e in eventos)
    assert len({e["usuario"] for e in eventos}) == 1

    ajustes = [e for e in _eventos("stock", id_material) if "TEST-12A" in e["detalle"]]
    assert len(ajustes) == 1
    assert ajustes[0]["tipo_evento"] == "ajuste"
    assert "valor_nuevo=500" in ajustes[0]["detalle"]
