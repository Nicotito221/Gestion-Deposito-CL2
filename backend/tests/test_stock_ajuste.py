from app.repositories.rundown_repository import base_a_restaurar


def test_restaura_desde_el_otro_tipo():
    assert base_a_restaurar("planta", {"total": 120.0}) == {"total": 120.0}


def test_no_restaura_nada_si_no_queda_otro_ajuste():
    assert base_a_restaurar("total", {}) == {}


def test_ignora_el_tipo_borrado():
    assert base_a_restaurar("planta", {"planta": 5.0, "total": 9.0}) == {"total": 9.0}


def test_clave_factura_trata_vacio_y_none_igual():
    from app.repositories.rundown_repository import clave_factura

    assert clave_factura(None) == ""
    assert clave_factura("  ") == ""
    assert clave_factura(" F-1 ") == "F-1"
