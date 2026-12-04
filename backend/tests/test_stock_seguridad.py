import pytest

from app.schemas.despacho import DESTINO_STOCK_SEGURIDAD, DespachoUpsert
from app.services.supply_service import agregar_piezas_sin_hijos
from consolidate_production import BomItem, ProductionConsolidator, ProductionItem, clean_code

COLUMNA = "Marzo 2033"


def _consolidador() -> ProductionConsolidator:
    c = ProductionConsolidator()
    c.tentative_columns_f2.append(COLUMNA)
    c.bom_items.extend([
        BomItem(codigo_tasa="SET-1", codigo_sap_padre="SET-1", hijo="TELA-1", uso=2.0, clave="SET1TELA1"),
        BomItem(codigo_tasa="SET-1", codigo_sap_padre="SET-1", hijo="CLIP-1", uso=4.0, clave="SET1CLIP1"),
    ])
    return c


def _demanda(c: ProductionConsolidator, pn: str, cantidad: float) -> None:
    item = ProductionItem(canonical_pn=clean_code(pn), n_parte=pn)
    item.tentative_values[COLUMNA] = cantidad
    c.register_demand_item(item)


def _consumo(c: ProductionConsolidator) -> dict:
    c.consolidate_bom()
    total: dict = {}
    for b in c.bom_items:
        valor = b.daily_calculated.get(COLUMNA, 0.0)
        if valor:
            total[clean_code(b.hijo)] = total.get(clean_code(b.hijo), 0.0) + valor
    return total


def test_pieza_con_hijos_explota_a_sus_hijos():
    c = _consolidador()
    _demanda(c, "SET-1", 10)
    agregar_piezas_sin_hijos(c, {"SET-1"})
    assert _consumo(c) == {"TELA1": 20.0, "CLIP1": 40.0}


def test_pieza_sin_hijos_suma_la_pieza_misma():
    c = _consolidador()
    _demanda(c, "CLIP-1", 15)
    agregar_piezas_sin_hijos(c, {"CLIP-1"})
    assert _consumo(c) == {"CLIP1": 15.0}


def test_pieza_hoja_y_producto_que_la_usa_se_suman():
    c = _consolidador()
    _demanda(c, "SET-1", 10)
    _demanda(c, "CLIP-1", 15)
    agregar_piezas_sin_hijos(c, {"SET-1", "CLIP-1"})
    assert _consumo(c) == {"TELA1": 20.0, "CLIP1": 55.0}


def test_agregar_dos_veces_no_duplica():
    c = _consolidador()
    _demanda(c, "CLIP-1", 15)
    agregar_piezas_sin_hijos(c, {"CLIP-1"})
    agregar_piezas_sin_hijos(c, {"CLIP-1"})
    assert _consumo(c) == {"CLIP1": 15.0}


def test_stock_de_seguridad_no_pide_empresa():
    d = DespachoUpsert(id_producto="clip-1", tipo="stock_seguridad", anio=2033, mes=3, cantidad=5)
    assert d.empresa_destino == DESTINO_STOCK_SEGURIDAD
    assert d.id_producto == "CLIP-1"


def test_despacho_sigue_pidiendo_empresa():
    with pytest.raises(ValueError):
        DespachoUpsert(id_producto="SET-1", anio=2033, mes=3, cantidad=5)
