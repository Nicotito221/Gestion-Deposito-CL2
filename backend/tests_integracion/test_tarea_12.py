import os
from datetime import timedelta
from typing import Any, Dict, Iterator, List, Tuple

import pytest

from app.core import config
from app.core.config import get_db_connection
from app.core.time import get_argentina_today
from app.repositories.rundown_repository import RundownRepository

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

FACTURA_VIEJA = "TEST-12-A"
FACTURA_NUEVA = "TEST-12-B"


@pytest.fixture(autouse=True)
def solo_base_de_prueba():
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")


def _run(sql: str, params: Tuple[Any, ...] = (), fetch: bool = False) -> List[Tuple[Any, ...]]:
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(sql, params)
        if fetch:
            return [tuple(r) for r in cursor.fetchall()]
        conn.commit()
        return []
    finally:
        cursor.close()
        conn.close()


def _limpiar(id_material: str) -> None:
    _run(
        "DELETE FROM dbo.rundown_transito_arribo WHERE id_material = ? AND factura_numero IN (?, ?)",
        (id_material, FACTURA_VIEJA, FACTURA_NUEVA),
    )


def _arribos(id_material: str) -> List[Tuple[Any, ...]]:
    return _run(
        """
        SELECT estado, CAST(cantidad AS FLOAT), factura_numero
        FROM dbo.rundown_transito_arribo
        WHERE id_material = ? AND factura_numero IN (?, ?)
        ORDER BY id_transito
        """,
        (id_material, FACTURA_VIEJA, FACTURA_NUEVA),
        fetch=True,
    )


@pytest.fixture
def material_cl2() -> Iterator[Dict[str, Any]]:
    filas = _run(
        """
        SELECT TOP 1 m.id_proveedor, m.id_material
        FROM dbo.rundown_parametro_material m
        JOIN dbo.proveedor p ON p.id_proveedor = m.id_proveedor
        WHERE m.activo = 1 AND ISNULL(p.deposito_en_planta, 0) = 0
        """,
        fetch=True,
    )
    if not filas:
        pytest.fail("no hay proveedor sin deposito_en_planta en la base de prueba")
    datos = {"id_proveedor": int(filas[0][0]), "id_material": str(filas[0][1])}
    _limpiar(datos["id_material"])
    try:
        yield datos
    finally:
        _limpiar(datos["id_material"])


def test_cambiar_factura_de_un_planificado_deja_una_sola_fila(material_cl2: Dict[str, Any]):
    repo = RundownRepository()
    eta = get_argentina_today() + timedelta(days=7)
    comunes = {
        "id_proveedor": material_cl2["id_proveedor"],
        "id_material": material_cl2["id_material"],
        "fecha_eta": eta,
        "tipo_via": "Maritimo",
    }
    repo.upsert_ingreso_dia(cantidad=100.0, factura_numero=FACTURA_VIEJA, **comunes)
    assert _arribos(material_cl2["id_material"]) == [("planificado", 100.0, FACTURA_VIEJA)]

    repo.upsert_ingreso_dia(cantidad=100.0, factura_numero=FACTURA_NUEVA, factura_origen=FACTURA_VIEJA, **comunes)
    assert _arribos(material_cl2["id_material"]) == [("planificado", 100.0, FACTURA_NUEVA)]
