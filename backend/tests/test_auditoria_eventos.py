from datetime import date

from app.services.auditoria_detalle import (
    construir_detalle,
    eventos_upsert_arribo,
    items_cantidades,
    tipo_evento_recepcion,
)


def test_detalle_ordenado_y_sin_none():
    assert construir_detalle({"factura": "F1", "oc": None, "cant": 38.0}) == "factura=F1; cant=38"


def test_detalle_decimales():
    assert construir_detalle({"x": 1.234, "y": 2.5}) == "x=1.23; y=2.5"


def test_detalle_se_corta():
    d = construir_detalle({"items": "A" * 2000}, max_len=50)
    assert len(d) == 50 and d.endswith("…")


def test_detalle_fechas_y_enteros():
    assert construir_detalle({"fecha": date(2026, 12, 3), "n": 3}) == "fecha=2026-12-03; n=3"


def test_detalle_vacio():
    assert construir_detalle({"a": None}) == ""


def test_items_cantidades():
    assert items_cantidades([("M1", 100.0), ("M2", 2.5)]) == "M1:100,M2:2.5"


D1 = date(2026, 12, 1)
D2 = date(2026, 12, 8)


def _fila(id_fila, fecha, cantidad, estado="planificado", factura="F1"):
    return {"id": id_fila, "fecha": fecha, "cantidad": cantidad, "estado": estado, "factura": factura}


def _upsert(**kw):
    base = dict(
        id_material="M1", fecha_eta=D2, fecha_origen=None, tipo_via="Maritimo", cantidad=100.0,
        factura="F1", estado="planificado", id_destino="7", cantidad_anterior=None, borrados=[],
    )
    base.update(kw)
    return eventos_upsert_arribo(**base)


def test_alta_simple():
    assert _upsert() == [(
        "alta", "7",
        {"material": "M1", "fecha_eta": D2, "via": "Maritimo", "cantidad": 100.0, "factura": "F1", "estado": "planificado"},
    )]


def test_modificacion_simple():
    assert _upsert(cantidad_anterior=60.0) == [(
        "modificacion", "7", {"material": "M1", "fecha_eta": D2, "cantidad_anterior": 60.0, "cantidad": 100.0},
    )]


def test_arrastre_a_hueco_vacio_es_modificacion_y_elimina_el_origen():
    eventos = _upsert(fecha_origen=D1, borrados=[_fila(3, D1, 100.0)])
    assert eventos[0] == (
        "modificacion", "7",
        {"material": "M1", "fecha_origen": D1, "fecha_eta": D2, "cantidad_anterior": 100.0, "cantidad": 100.0},
    )
    assert eventos[1][:2] == ("eliminacion", "3")
    assert eventos[1][2]["fecha"] == D1
    assert len(eventos) == 2


def test_arrastre_sobre_fila_existente_de_la_misma_factura():
    eventos = _upsert(fecha_origen=D1, cantidad=150.0, cantidad_anterior=50.0, borrados=[_fila(3, D1, 100.0)])
    assert eventos[0][0] == "modificacion"
    assert eventos[0][2]["cantidad_anterior"] == 100.0
    assert eventos[0][2]["cantidad"] == 150.0
    assert [e[:2] for e in eventos[1:]] == [("eliminacion", "3")]


def test_fusion_por_cambio_de_factura_elimina_la_fila_de_la_factura_vieja():
    eventos = _upsert(cantidad=130.0, cantidad_anterior=30.0, borrados=[_fila(5, D2, 100.0, factura="F0")])
    assert eventos[0][0] == "modificacion"
    assert eventos[1] == (
        "eliminacion", "5",
        {"material": "M1", "fecha": D2, "cantidad": 100.0, "estado": "planificado", "factura": "F0"},
    )


def test_cantidad_cero_con_origen_registra_cada_fila_con_su_fecha():
    eventos = _upsert(
        cantidad=0.0, id_destino=None, fecha_origen=D1,
        borrados=[_fila(3, D1, 100.0), _fila(4, D2, 20.0)],
    )
    assert [(e[0], e[1], e[2]["fecha"]) for e in eventos] == [("eliminacion", "3", D1), ("eliminacion", "4", D2)]


def test_recepcion_completa_o_incompleta():
    assert tipo_evento_recepcion([]) == "recepcion"
    assert tipo_evento_recepcion([("M1", 2.0)]) == "recepcion_incompleta"
    assert construir_detalle({"faltantes": items_cantidades([("M1", 2.0)])}) == "faltantes=M1:2"
