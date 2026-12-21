from typing import Any, List, Optional, Tuple

from app.repositories.stock_movimientos import aplicar_ingreso_confirmado


class CursorFalso:
    def __init__(self, fila: Optional[Tuple[Any, ...]], en_cl2: bool = True) -> None:
        self.fila = fila
        self.en_cl2 = en_cl2
        self.consulta_cl2 = False
        self.ejecutados: List[Tuple[str, Tuple[Any, ...]]] = []

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> None:
        if "en_cl2" in sql:
            self.consulta_cl2 = True
            return
        self.ejecutados.append((" ".join(sql.split()), params))

    def fetchone(self) -> Optional[Tuple[Any, ...]]:
        if self.consulta_cl2:
            self.consulta_cl2 = False
            return (1 if self.en_cl2 else 0,)
        return self.fila


def test_material_sin_cl2_va_a_stock_planta_aunque_el_proveedor_no_sea_en_planta():
    cur = CursorFalso((10.0,), en_cl2=False)
    aplicar_ingreso_confirmado(cur, "M1", 5.0, False, 1, "obs")
    assert "SELECT stock_planta" in cur.ejecutados[0][0]
    assert "SET stock_planta = ?" in cur.ejecutados[1][0]


def test_material_sin_cl2_inexistente_inserta_en_planta():
    cur = CursorFalso(None, en_cl2=False)
    aplicar_ingreso_confirmado(cur, "M1", 20.0, False, 1, "obs")
    sql, _ = cur.ejecutados[1]
    assert sql.startswith("INSERT INTO dbo.stock_deposito") and "stock_planta" in sql


def test_sin_deposito_en_planta_suma_a_stock_actual():
    cur = CursorFalso((100.0,))
    aplicar_ingreso_confirmado(cur, "M1", 50.0, False, 7, "obs")
    assert "SELECT stock_actual" in cur.ejecutados[0][0]
    sql, params = cur.ejecutados[1]
    assert "UPDATE dbo.stock_deposito SET stock_actual = ?" in sql
    assert params[0] == 150.0 and params[2] == "M1"
    mov_sql, mov = cur.ejecutados[2]
    assert "movimiento_stock" in mov_sql
    assert mov[:7] == ("M1", "ingreso_proveedor", 50.0, 100.0, 150.0, 7, params[1])
    assert mov[7] == "obs"


def test_con_deposito_en_planta_suma_a_stock_planta():
    cur = CursorFalso((10.0,))
    aplicar_ingreso_confirmado(cur, "M1", 300.0, True, 1, "obs")
    assert "SELECT stock_planta" in cur.ejecutados[0][0]
    assert "SET stock_planta = ?" in cur.ejecutados[1][0]
    assert cur.ejecutados[1][1][0] == 310.0
    assert not any("rundown_stock_ajuste" in s for s, _ in cur.ejecutados)


def test_fila_inexistente_inserta_en_planta():
    cur = CursorFalso(None)
    aplicar_ingreso_confirmado(cur, "M1", 20.0, True, 1, "obs")
    sql, params = cur.ejecutados[1]
    assert sql.startswith("INSERT INTO dbo.stock_deposito")
    assert "stock_planta" in sql
    assert params[1] == 20.0


def test_fila_inexistente_inserta_en_stock_actual():
    cur = CursorFalso(None)
    aplicar_ingreso_confirmado(cur, "M1", 20.0, False, 1, "obs")
    sql, params = cur.ejecutados[1]
    assert sql.startswith("INSERT INTO dbo.stock_deposito (id_material, stock_actual")
    assert params[1] == 20.0


def test_cantidad_negativa_se_clampa_a_cero_y_es_ajuste_manual():
    cur = CursorFalso((30.0,))
    aplicar_ingreso_confirmado(cur, "M1", -300.0, True, 1, "rev")
    assert cur.ejecutados[1][1][0] == 0.0
    mov = cur.ejecutados[2][1]
    assert mov[1] == "ajuste_manual"
    assert mov[2] == -300.0 and mov[3] == 30.0 and mov[4] == 0.0


from app.repositories.stock_movimientos import delta_confirmado, signo_stock


def test_signo_stock_invierte_solo_scrap():
    assert signo_stock("AjusteScrap") == -1.0
    assert signo_stock("Maritimo") == 1.0


def test_planificado_a_confirmado_aplica_cantidad_completa():
    assert delta_confirmado([], ("planificado", 100.0, "Local"), "confirmado", 100.0, "Local") == 100.0


def test_confirmado_con_cambio_de_cantidad_aplica_diferencia():
    assert delta_confirmado([], ("confirmado", 100.0, "Local"), "confirmado", 130.0, "Local") == 30.0


def test_confirmado_a_planificado_revierte():
    assert delta_confirmado([], ("confirmado", 100.0, "Local"), "planificado", 100.0, "Local") == -100.0


def test_mover_fila_confirmada_por_fecha_origen_netea_cero():
    assert delta_confirmado([("confirmado", 100.0, "Local")], None, "confirmado", 100.0, "Local") == 0.0


def test_borrar_confirmado_con_cantidad_cero_revierte():
    assert delta_confirmado([("confirmado", 40.0, "Local")], None, "planificado", 0.0, "Local") == -40.0


def test_scrap_confirmado_descuenta_y_su_borrado_repone():
    assert delta_confirmado([], None, "confirmado", 25.0, "AjusteScrap") == -25.0
    assert delta_confirmado([("confirmado", 25.0, "AjusteScrap")], None, "planificado", 0.0, "AjusteScrap") == 25.0
