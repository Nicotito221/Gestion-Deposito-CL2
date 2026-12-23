from app.repositories.sql_utils import MAX_TERMINOS_BUSQUEDA, condicion_busqueda, terminos_busqueda


def test_separa_terminos_por_coma_espacio_punto_y_coma_y_salto_de_linea():
    assert terminos_busqueda(" PN-1, pn-2;PN3\nPN4\tPN5  PN-1 ") == ["PN-1", "pn-2", "PN3", "PN4", "PN5"]


def test_el_texto_completo_busca_en_codigos_y_textos_como_antes():
    sql, params = condicion_busqueda("MAT-TH 001", ["m.id_material"], ["m.nombre"])
    assert sql.startswith("(m.id_material LIKE ? OR REPLACE(REPLACE(m.id_material, '-', ''), ' ', '') LIKE ? OR m.nombre LIKE ?")
    assert params[:3] == ["%MAT-TH 001%", "%MATTH001%", "%MAT-TH 001%"]


def test_varios_codigos_suman_un_or_por_cada_codigo():
    sql, params = condicion_busqueda("PN-1, PN-2", ["m.id_material"], ["m.nombre"])
    assert sql.count("m.id_material LIKE ?") == 3
    assert params[3:] == ["%PN-1%", "%PN1%", "%PN-2%", "%PN2%"]


def test_limita_la_cantidad_de_terminos():
    texto = " ".join(f"PN{i}" for i in range(MAX_TERMINOS_BUSQUEDA + 50))
    _, params = condicion_busqueda(texto, ["a", "b"], [])
    assert len(params) == 4 + MAX_TERMINOS_BUSQUEDA * 4


def test_busqueda_vacia_no_filtra():
    assert condicion_busqueda("   ", ["a"], ["b"]) == ("", [])


def test_un_solo_codigo_no_agrega_condiciones_extra():
    sql, params = condicion_busqueda("PN-1", ["m.id_material"], ["m.nombre"])
    assert sql == "(m.id_material LIKE ? OR REPLACE(REPLACE(m.id_material, '-', ''), ' ', '') LIKE ? OR m.nombre LIKE ?)"
    assert params == ["%PN-1%", "%PN1%", "%PN-1%"]
