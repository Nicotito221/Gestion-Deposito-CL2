from typing import Any, List, Optional, Tuple

from app.repositories.stock_movimientos import aplicar_ingreso_confirmado


class CursorFalso:
    def __init__(self, fila: Optional[Tuple[Any, ...]]) -> None:
        self.fila = fila
        self.ejecutados: List[Tuple[str, Tuple[Any, ...]]] = []

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> None:
        self.ejecutados.append((" ".join(sql.split()), params))

    def fetchone(self) -> Optional[Tuple[Any, ...]]:
        return self.fila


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
