import os
from pathlib import Path

import pytest

from app.core import config
from app.core.config import get_db_connection
from database.init_db import execute_sql_file

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

MIGRACION = Path(__file__).resolve().parents[1] / "database" / "23_correccion_rundown.sql"


@pytest.fixture(autouse=True)
def solo_base_de_prueba():
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")


def _consultar(sql: str) -> list[tuple]:
    conn = get_db_connection()
    cursor = conn.cursor()
    try:
        cursor.execute(sql)
        return [tuple(row) for row in cursor.fetchall()]
    finally:
        cursor.close()
        conn.close()


def test_migracion_23_es_idempotente_y_corre_el_corrimiento_una_sola_vez():
    execute_sql_file(MIGRACION)
    despues_de_primera = _consultar(
        "SELECT TOP 5 id_parametro, fecha_stock_inicial FROM dbo.rundown_parametro_material ORDER BY id_parametro"
    )

    execute_sql_file(MIGRACION)
    despues_de_segunda = _consultar(
        "SELECT TOP 5 id_parametro, fecha_stock_inicial FROM dbo.rundown_parametro_material ORDER BY id_parametro"
    )

    assert despues_de_segunda == despues_de_primera
    assert _consultar("SELECT COUNT(*) FROM dbo.schema_migration WHERE version = '23'") == [(1,)]
    assert _consultar(
        "SELECT COUNT(*) FROM dbo.rundown_parametro_material WHERE fecha_stock_inicial IS NULL"
    ) == [(0,)]


def test_migracion_23_deja_los_tipos_decimal():
    execute_sql_file(MIGRACION)
    tipos = _consultar(
        """
        SELECT OBJECT_NAME(c.object_id), c.name, TYPE_NAME(c.user_type_id), c.precision, c.scale
        FROM sys.columns c
        WHERE (c.object_id = OBJECT_ID('dbo.proveedor')
               AND c.name IN ('dias_alerta_rojo', 'dias_alerta_amarillo', 'doh_sugerido_planta'))
           OR (c.object_id = OBJECT_ID('dbo.rundown_parametro_material') AND c.name = 'doh_sugerido_planta')
        """
    )
    assert len(tipos) == 4
    assert all(t[2] == "decimal" and t[3] == 9 and t[4] == 2 for t in tipos)
