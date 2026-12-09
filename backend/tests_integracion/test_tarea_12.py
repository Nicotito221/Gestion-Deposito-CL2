import os
from datetime import date, timedelta
from typing import Any, Dict, Iterator, List, Optional, Tuple

import pytest
from fastapi import HTTPException

from app.core import config
from app.core.config import get_db_connection
from app.core.time import get_argentina_today
from app.repositories.rundown_repository import RundownRepository
from app.schemas.rundown import RundownIngresoDiaUpdate
from app.services.rundown_service import RundownService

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
        SELECT estado, CAST(cantidad AS FLOAT), factura_numero, fecha_eta
        FROM dbo.rundown_transito_arribo
        WHERE id_material = ? AND factura_numero IN (?, ?)
        ORDER BY fecha_eta, id_transito
        """,
        (id_material, FACTURA_VIEJA, FACTURA_NUEVA),
        fetch=True,
    )


def _stock(id_material: str) -> Optional[float]:
    filas = _run("SELECT stock_actual FROM dbo.stock_deposito WHERE id_material = ?", (id_material,), fetch=True)
    return float(filas[0][0]) if filas else None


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
    datos: Dict[str, Any] = {"id_proveedor": int(filas[0][0]), "id_material": str(filas[0][1])}
    stock_original = _stock(datos["id_material"])
    _limpiar(datos["id_material"])
    try:
        yield datos
    finally:
        _limpiar(datos["id_material"])
        if stock_original is None:
            _run("DELETE FROM dbo.stock_deposito WHERE id_material = ?", (datos["id_material"],))
        else:
            _run(
                "UPDATE dbo.stock_deposito SET stock_actual = ? WHERE id_material = ?",
                (stock_original, datos["id_material"]),
            )


def _comunes(datos: Dict[str, Any], eta: date) -> Dict[str, Any]:
    return {
        "id_proveedor": datos["id_proveedor"],
        "id_material": datos["id_material"],
        "fecha_eta": eta,
        "tipo_via": "Maritimo",
    }


def test_cambiar_factura_de_un_planificado_deja_una_sola_fila(material_cl2: Dict[str, Any]):
    repo = RundownRepository()
    eta = get_argentina_today() + timedelta(days=7)
    comunes = _comunes(material_cl2, eta)
    repo.upsert_ingreso_dia(cantidad=100.0, factura_numero=FACTURA_VIEJA, **comunes)
    assert _arribos(material_cl2["id_material"]) == [("planificado", 100.0, FACTURA_VIEJA, eta)]

    repo.upsert_ingreso_dia(cantidad=100.0, factura_numero=FACTURA_NUEVA, factura_origen=FACTURA_VIEJA, **comunes)
    assert _arribos(material_cl2["id_material"]) == [("planificado", 100.0, FACTURA_NUEVA, eta)]


@pytest.mark.parametrize(
    "estado_existente,estado_pedido",
    [("planificado", "confirmado"), ("confirmado", "planificado")],
)
def test_unir_facturas_de_distinto_estado_responde_409(
    material_cl2: Dict[str, Any], estado_existente: str, estado_pedido: str
):
    repo = RundownRepository()
    servicio = RundownService()
    id_material = material_cl2["id_material"]
    eta = get_argentina_today() + timedelta(days=7)
    comunes = _comunes(material_cl2, eta)
    repo.upsert_ingreso_dia(cantidad=60.0, factura_numero=FACTURA_NUEVA, estado=estado_existente, **comunes)
    repo.upsert_ingreso_dia(cantidad=100.0, factura_numero=FACTURA_VIEJA, estado=estado_pedido, **comunes)
    antes = _arribos(id_material)
    stock_antes = _stock(id_material)

    with pytest.raises(HTTPException) as err:
        servicio.upsert_ingreso_dia(
            RundownIngresoDiaUpdate(
                cantidad=100.0,
                factura_numero=FACTURA_NUEVA,
                factura_origen=FACTURA_VIEJA,
                estado=estado_pedido,
                **comunes,
            )
        )
    assert err.value.status_code == 409
    assert _arribos(id_material) == antes
    assert _stock(id_material) == stock_antes


@pytest.mark.parametrize("estado", ["planificado", "confirmado"])
def test_arrastrar_a_un_dia_con_la_misma_factura_suma_cantidades(material_cl2: Dict[str, Any], estado: str):
    repo = RundownRepository()
    id_material = material_cl2["id_material"]
    dia_a = get_argentina_today() + timedelta(days=7)
    dia_b = dia_a + timedelta(days=2)
    repo.upsert_ingreso_dia(cantidad=100.0, factura_numero=FACTURA_VIEJA, estado=estado, **_comunes(material_cl2, dia_a))
    repo.upsert_ingreso_dia(cantidad=40.0, factura_numero=FACTURA_VIEJA, estado=estado, **_comunes(material_cl2, dia_b))
    stock_antes = _stock(id_material)

    repo.upsert_ingreso_dia(
        cantidad=100.0,
        factura_numero=FACTURA_VIEJA,
        fecha_origen=dia_a,
        estado=estado,
        solo_mover=True,
        **_comunes(material_cl2, dia_b),
    )
    assert _arribos(id_material) == [(estado, 140.0, FACTURA_VIEJA, dia_b)]
    assert _stock(id_material) == stock_antes


def _insertar(datos: Dict[str, Any], eta: date, estado: str, cantidad: float) -> None:
    _run(
        """
        INSERT INTO dbo.rundown_transito_arribo
        (id_proveedor, id_material, fecha_eta, tipo_via, factura_numero, cantidad, estado, destino)
        VALUES (?, ?, ?, 'Maritimo', ?, ?, ?, 'total')
        """,
        (datos["id_proveedor"], datos["id_material"], eta, FACTURA_VIEJA, cantidad, estado),
    )


def _arrastrar(datos: Dict[str, Any], dia_a: date, dia_b: date, cantidad: float) -> None:
    RundownRepository().upsert_ingreso_dia(
        cantidad=cantidad, factura_numero=FACTURA_VIEJA, fecha_origen=dia_a, solo_mover=True, **_comunes(datos, dia_b)
    )


def test_arrastrar_confirmado_a_dia_vacio_lo_mantiene_confirmado_sin_tocar_stock(material_cl2: Dict[str, Any]):
    id_material = material_cl2["id_material"]
    dia_a = get_argentina_today() + timedelta(days=7)
    dia_b = dia_a + timedelta(days=2)
    _insertar(material_cl2, dia_a, "confirmado", 100.0)
    stock_antes = _stock(id_material)

    _arrastrar(material_cl2, dia_a, dia_b, 100.0)
    assert _arribos(id_material) == [("confirmado", 100.0, FACTURA_VIEJA, dia_b)]
    assert _stock(id_material) == stock_antes


def test_arrastrar_confirmado_sobre_confirmado_suma_sin_tocar_stock(material_cl2: Dict[str, Any]):
    id_material = material_cl2["id_material"]
    dia_a = get_argentina_today() + timedelta(days=7)
    dia_b = dia_a + timedelta(days=2)
    _insertar(material_cl2, dia_a, "confirmado", 100.0)
    _insertar(material_cl2, dia_b, "confirmado", 40.0)
    stock_antes = _stock(id_material)

    _arrastrar(material_cl2, dia_a, dia_b, 100.0)
    assert _arribos(id_material) == [("confirmado", 140.0, FACTURA_VIEJA, dia_b)]
    assert _stock(id_material) == stock_antes


def test_arrastrar_planificado_sobre_dia_con_confirmado_no_lo_toca(material_cl2: Dict[str, Any]):
    id_material = material_cl2["id_material"]
    dia_a = get_argentina_today() + timedelta(days=7)
    dia_b = dia_a + timedelta(days=2)
    _insertar(material_cl2, dia_a, "planificado", 100.0)
    _insertar(material_cl2, dia_b, "confirmado", 40.0)
    stock_antes = _stock(id_material)

    _arrastrar(material_cl2, dia_a, dia_b, 100.0)
    assert sorted(_arribos(id_material)) == [
        ("confirmado", 40.0, FACTURA_VIEJA, dia_b),
        ("planificado", 100.0, FACTURA_VIEJA, dia_b),
    ]
    assert _stock(id_material) == stock_antes


def test_arrastrar_origen_mixto_mueve_cada_fila_con_su_estado(material_cl2: Dict[str, Any]):
    id_material = material_cl2["id_material"]
    dia_a = get_argentina_today() + timedelta(days=7)
    dia_b = dia_a + timedelta(days=2)
    _insertar(material_cl2, dia_a, "planificado", 60.0)
    _insertar(material_cl2, dia_a, "confirmado", 30.0)
    stock_antes = _stock(id_material)

    _arrastrar(material_cl2, dia_a, dia_b, 90.0)
    assert sorted(_arribos(id_material)) == [
        ("confirmado", 30.0, FACTURA_VIEJA, dia_b),
        ("planificado", 60.0, FACTURA_VIEJA, dia_b),
    ]
    assert _stock(id_material) == stock_antes


def test_modal_cambia_fecha_cantidad_y_factura_aplica_todo(material_cl2: Dict[str, Any]):
    id_material = material_cl2["id_material"]
    dia_a = get_argentina_today() + timedelta(days=7)
    dia_b = dia_a + timedelta(days=3)
    _insertar(material_cl2, dia_a, "planificado", 100.0)

    RundownRepository().upsert_ingreso_dia(
        cantidad=80.0, factura_numero=FACTURA_NUEVA, factura_origen=FACTURA_VIEJA, fecha_origen=dia_a,
        observacion="editado", **_comunes(material_cl2, dia_b),
    )
    assert _arribos(id_material) == [("planificado", 80.0, FACTURA_NUEVA, dia_b)]


def test_modal_con_fecha_cambiada_en_celda_sin_arribo_crea_el_arribo(material_cl2: Dict[str, Any]):
    id_material = material_cl2["id_material"]
    dia_a = get_argentina_today() + timedelta(days=7)
    dia_b = dia_a + timedelta(days=1)

    RundownRepository().upsert_ingreso_dia(
        cantidad=25.0, factura_numero=FACTURA_VIEJA, fecha_origen=dia_a, **_comunes(material_cl2, dia_b),
    )
    assert _arribos(id_material) == [("planificado", 25.0, FACTURA_VIEJA, dia_b)]
