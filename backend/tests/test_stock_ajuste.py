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


def test_elegir_filas_arribo_prefiere_el_estado_objetivo_y_descarta_el_otro():
    from app.repositories.rundown_repository import elegir_filas_arribo

    assert elegir_filas_arribo([(1, "planificado"), (2, "confirmado")], "confirmado") == (2, [1])
    assert elegir_filas_arribo([(1, "planificado"), (2, "confirmado")], "planificado") == (1, [2])
    assert elegir_filas_arribo([(1, "planificado")], "confirmado") == (1, [])
    assert elegir_filas_arribo([], "confirmado") == (None, [])


def test_total_base_con_planta_conserva_el_cl2_de_la_base():
    from app.repositories.rundown_repository import total_base_con_planta

    assert total_base_con_planta(30.0, 100.0, 40.0) == 90.0
    assert total_base_con_planta(30.0, 100.0, None) == 130.0
    assert total_base_con_planta(30.0, 20.0, 40.0) == 30.0
    assert total_base_con_planta(30.0, None, 40.0) is None
