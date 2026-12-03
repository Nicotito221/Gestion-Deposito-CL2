import os
import re
from datetime import timedelta
from pathlib import Path
from typing import Any, Tuple

import pytest

from app.core import config
from app.core.config import get_db_connection
from app.core.time import get_argentina_today
from app.repositories.rundown_repository import RundownRepository

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

INIT_SQL = Path(__file__).resolve().parents[1] / "database" / "00_init_database.sql"


@pytest.fixture(autouse=True)
def solo_base_de_prueba():
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")


def _fetchall(sql: str, params: Tuple[Any, ...] = ()) -> list:
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(sql, params)
        return cursor.fetchall()
    finally:
        cursor.close()
        conn.close()


def _estados_permitidos() -> set:
    texto = INIT_SQL.read_text(encoding="utf-8", errors="ignore")
    match = re.search(r"CK_remito_estado\s+CHECK\s*\(estado IN \(([^)]*)\)\)", texto)
    assert match
    return set(re.findall(r"'([^']+)'", match.group(1)))


def test_estados_de_remito_son_los_del_check():
    estados = {str(r[0]) for r in _fetchall("SELECT DISTINCT estado FROM dbo.remito")}
    print(f"estados de remito: {sorted(estados)}")
    assert estados <= _estados_permitidos()
    assert estados <= {"emitido", "entregado", "anulado"}


def test_entregas_coinciden_con_suma_manual_de_material_remito():
    filas = _fetchall(
        """
        SELECT TOP 1 rpm.id_proveedor, rpm.id_material
        FROM dbo.rundown_parametro_material rpm
        WHERE rpm.activo = 1
          AND EXISTS (
              SELECT 1 FROM dbo.material_remito mr
              INNER JOIN dbo.remito r ON r.id_remito = mr.id_remito
              WHERE mr.id_material = rpm.id_material AND r.estado IN ('emitido', 'entregado')
          )
        """
    )
    if not filas:
        pytest.skip("sin remitos para materiales con parametro activo")
    id_proveedor, id_material = int(filas[0][0]), str(filas[0][1])
    hasta = get_argentina_today()
    desde = hasta - timedelta(days=60)
    manual = _fetchall(
        """
        SELECT CAST(ISNULL(SUM(mr.cantidad), 0) AS FLOAT)
        FROM dbo.material_remito mr
        INNER JOIN dbo.remito r ON r.id_remito = mr.id_remito
        WHERE mr.id_material = ?
          AND r.estado IN ('emitido', 'entregado')
          AND r.fecha_entrega >= ? AND r.fecha_entrega < ?
        """,
        (id_material, desde, hasta + timedelta(days=1)),
    )[0][0]
    entregas = RundownRepository().get_entregas_pedidos_planta([id_proveedor], desde, hasta)
    total = sum(v["cantidad"] for (mat, _), v in entregas.items() if mat == id_material)
    assert total == pytest.approx(float(manual))
