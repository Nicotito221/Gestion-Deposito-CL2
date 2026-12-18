import os
from typing import Any, Dict, Iterator, List, Tuple

import pytest

from app.core import config
from app.repositories.stock_repository import StockRepository
from tests_integracion.test_escenario_ficticio import _commit_fetch, _exec, _fetch_all

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

MATERIAL = "ZZT-CAMBIO-PROV"
PRODUCTO = "ZZT-CAMBIO-PROD"
PROVEEDORES = ("ZZT-PROV-A", "ZZT-PROV-B")


def _limpiar() -> None:
    _exec(
        "DELETE a FROM dbo.rundown_stock_ajuste a JOIN dbo.rundown_parametro_material m ON m.id_parametro = a.id_parametro "
        "WHERE m.id_material = ?",
        (MATERIAL,),
    )
    _exec("DELETE FROM dbo.rundown_parametro_material WHERE id_material = ?", (MATERIAL,))
    _exec("DELETE FROM dbo.proveedor_material WHERE id_material = ?", (MATERIAL,))
    _exec("DELETE FROM dbo.material WHERE id_material = ?", (MATERIAL,))
    _exec("DELETE FROM dbo.proveedor WHERE codigo_proveedor IN (?, ?)", PROVEEDORES)


@pytest.fixture
def escenario() -> Iterator[Dict[str, Any]]:
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")
    _limpiar()
    try:
        ids = [
            int(_commit_fetch(
                "INSERT INTO dbo.proveedor (codigo_proveedor, nombre, activo) OUTPUT INSERTED.id_proveedor VALUES (?, ?, 1)",
                (codigo, codigo),
            )[0])
            for codigo in PROVEEDORES
        ]
        _exec("INSERT INTO dbo.material (id_material, nombre, unidad, activo) VALUES (?, 'Cambio de proveedor', 'UN', 1)", (MATERIAL,))
        id_parametro = int(_commit_fetch(
            "INSERT INTO dbo.rundown_parametro_material (id_proveedor, id_material, stock_inicial_planta, stock_inicial_total, activo) "
            "OUTPUT INSERTED.id_parametro VALUES (?, ?, 300, 900, 1)",
            (ids[0], MATERIAL),
        )[0])
        _exec("INSERT INTO dbo.rundown_parametro_producto (id_parametro, id_producto, factor_uso) VALUES (?, ?, 2)", (id_parametro, PRODUCTO))
        yield {"a": ids[0], "b": ids[1], "id_parametro": id_parametro}
    finally:
        _limpiar()


def _cambiar(id_proveedor: int) -> None:
    StockRepository().update_material_configuracion(MATERIAL, id_proveedor, False, "pallet", 10.0, 1.0, 1, 5.0, "UN", True)


def _filas() -> List[Tuple[int, int, bool, float, int]]:
    return [
        (int(r[0]), int(r[1]), bool(r[2]), float(r[3] or 0), int(r[4]))
        for r in _fetch_all(
            "SELECT m.id_parametro, m.id_proveedor, m.activo, m.stock_inicial_total, "
            "(SELECT COUNT(*) FROM dbo.rundown_parametro_producto p WHERE p.id_parametro = m.id_parametro) "
            "FROM dbo.rundown_parametro_material m WHERE m.id_material = ? ORDER BY m.id_parametro",
            (MATERIAL,),
        )
    ]


def test_cambiar_proveedor_conserva_productos_y_stock_inicial(escenario):
    _cambiar(escenario["b"])
    assert _filas() == [(escenario["id_parametro"], escenario["b"], True, 900.0, 1)]

    _cambiar(escenario["a"])
    assert _filas() == [(escenario["id_parametro"], escenario["a"], True, 900.0, 1)]


def test_cambiar_a_un_proveedor_con_configuracion_vieja_intercambia_las_filas(escenario):
    vieja = int(_commit_fetch(
        "INSERT INTO dbo.rundown_parametro_material (id_proveedor, id_material, stock_inicial_total, activo) "
        "OUTPUT INSERTED.id_parametro VALUES (?, ?, 5, 0)",
        (escenario["b"], MATERIAL),
    )[0])

    _cambiar(escenario["b"])

    assert _filas() == [
        (escenario["id_parametro"], escenario["b"], True, 900.0, 1),
        (vieja, escenario["a"], False, 5.0, 0),
    ]
