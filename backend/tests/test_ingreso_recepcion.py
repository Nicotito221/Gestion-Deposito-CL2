import pytest
from pydantic import ValidationError

from app.repositories.ingreso_calculo import cantidad_faltante, estado_final_recepcion
from app.schemas.ingreso import IngresoCreate


def _payload(**extra):
    base = {
        "id_proveedor": 1,
        "numero_factura": "F-1",
        "items": [{"id_material": "M1", "cantidad_facturada": 40}],
    }
    base.update(extra)
    return base


def test_pendiente_sin_fecha_ni_via_es_invalido():
    with pytest.raises(ValidationError, match="obligatorias"):
        IngresoCreate(**_payload())


def test_pendiente_sin_via_es_invalido():
    with pytest.raises(ValidationError):
        IngresoCreate(**_payload(fecha_estimada_llegada="2026-12-10"))


def test_pendiente_sin_fecha_es_invalido():
    with pytest.raises(ValidationError):
        IngresoCreate(**_payload(tipo_via="Maritimo"))


def test_pendiente_con_fecha_y_via_es_valido():
    ing = IngresoCreate(**_payload(fecha_estimada_llegada="2026-12-10", tipo_via="Aereo"))
    assert ing.tipo_via == "Aereo"


def test_confirmar_inmediato_no_exige_fecha_ni_via():
    assert IngresoCreate(**_payload(confirmar_inmediato=True)).confirmar_inmediato is True


def test_via_fuera_de_lista_es_invalida():
    with pytest.raises(ValidationError):
        IngresoCreate(**_payload(fecha_estimada_llegada="2026-12-10", tipo_via="AjusteScrap"))


def test_faltante_de_40_facturadas_con_38_recibidas():
    assert cantidad_faltante(40, 38) == 2


def test_faltante_nunca_es_negativo_ni_falla_con_none():
    assert cantidad_faltante(40, 45) == 0
    assert cantidad_faltante(40, None) == 40


def test_estado_final_completo_e_incompleto():
    assert estado_final_recepcion([(40, 40), (10, 12)]) == "completo"
    assert estado_final_recepcion([(40, 38), (10, 10)]) == "incompleto"


def test_material_repetido_en_items_es_invalido():
    with pytest.raises(ValidationError, match="Material repetido en la factura: M1"):
        IngresoCreate(
            **_payload(
                fecha_estimada_llegada="2026-12-10",
                tipo_via="Local",
                items=[
                    {"id_material": "M1", "cantidad_facturada": 1},
                    {"id_material": "M1 ", "cantidad_facturada": 2},
                ],
            )
        )
