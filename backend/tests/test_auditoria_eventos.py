from datetime import date

from app.services.auditoria_detalle import construir_detalle, items_cantidades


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
