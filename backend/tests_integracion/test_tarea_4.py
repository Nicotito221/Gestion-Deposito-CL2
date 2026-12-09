import os
from datetime import timedelta
from pathlib import Path

import pytest

from app.core import config
from app.core.config import get_db_connection
from app.core.time import get_argentina_today
from database.init_db import execute_sql_file

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

MIGRACION = Path(__file__).resolve().parents[1] / "database" / "23_correccion_rundown.sql"
SNAPSHOT = "SELECT id_parametro, fecha_stock_inicial FROM dbo.rundown_parametro_material ORDER BY id_parametro"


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


def _migracion_23_registrada() -> bool:
    existe = _consultar("SELECT OBJECT_ID(N'dbo.schema_migration', N'U')")[0][0] is not None
    return existe and _consultar("SELECT COUNT(*) FROM dbo.schema_migration WHERE version = '23'")[0][0] > 0


def test_migracion_23_corre_el_corrimiento_una_sola_vez():
    if _migracion_23_registrada():
        pytest.skip("migración 23 ya aplicada en esta base")

    original = dict(_consultar(SNAPSHOT))
    primer_dia_del_mes = get_argentina_today().replace(day=1)

    execute_sql_file(MIGRACION)
    despues_de_primera = dict(_consultar(SNAPSHOT))

    assert despues_de_primera.keys() == original.keys()
    for id_parametro, fecha_original in original.items():
        esperada = (
            fecha_original - timedelta(days=1)
            if fecha_original is not None
            else primer_dia_del_mes - timedelta(days=1)
        )
        assert despues_de_primera[id_parametro] == esperada

    execute_sql_file(MIGRACION)

    assert dict(_consultar(SNAPSHOT)) == despues_de_primera
    assert _consultar("SELECT COUNT(*) FROM dbo.schema_migration WHERE version = '23'") == [(1,)]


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
