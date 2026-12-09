from datetime import date
from typing import Any, List, Optional, Sequence, Set, Tuple

import pytest

from app.repositories import rundown_repository
from app.repositories.rundown_repository import RundownRepository

FILAS: List[Tuple[str, date, float, bool]] = [
    ("P1", date(2026, 11, 2), 10.0, False),
    ("P1", date(2026, 11, 3), 5.0, True),
    ("X", date(2026, 12, 4), 8.0, True),
]
PROYECCIONES = [(2027, 1, "2026-11")]


def _meses_de(sql: str, params: Sequence[Any]) -> Tuple[List[Any], Set[Tuple[int, int]]]:
    k = sql.count("DATEFROMPARTS(?, ?, 1) AND")
    resto = list(params[: len(params) - 4 * k])
    meses = {(params[i], params[i + 1]) for i in range(len(params) - 4 * k, len(params), 4)}
    return resto, meses


class CursorFalso:
    def __init__(self, consultas: List[str]) -> None:
        self.consultas = consultas
        self.resultado: List[Tuple[Any, ...]] = []

    def execute(self, sql: str, params: Optional[Sequence[Any]] = None) -> None:
        self.consultas.append(sql)
        params = params or []
        if "plan_mes_diario" in sql:
            self.resultado = []
        elif "rundown_periodo_proyeccion" in sql:
            self.resultado = list(PROYECCIONES)
        elif "TOP 1" in sql:
            ultimo = max(f for _, f, _, sem in FILAS if not sem)
            self.resultado = [(ultimo.year, ultimo.month)]
        elif "SELECT DISTINCT YEAR" in sql:
            _, meses = _meses_de(sql, params)
            self.resultado = sorted({(f.year, f.month) for _, f, _, sem in FILAS if not sem and (f.year, f.month) in meses})
        elif "HAVING" in sql:
            _, meses = _meses_de(sql, params)
            self.resultado = sorted({(f, int(sem)) for _, f, c, sem in FILAS if c > 0 and (f.year, f.month) in meses})
        elif "pp.id_producto IN" in sql:
            productos, meses = _meses_de(sql, params)
            self.resultado = [
                (p, f, c, int(sem)) for p, f, c, sem in FILAS if p in productos and (f.year, f.month) in meses
            ]
        else:
            raise AssertionError(sql)

    def fetchall(self) -> List[Tuple[Any, ...]]:
        return self.resultado

    def fetchone(self) -> Optional[Tuple[Any, ...]]:
        return self.resultado[0] if self.resultado else None

    def close(self) -> None:
        pass


class ConexionFalsa:
    def __init__(self, consultas: List[str]) -> None:
        self.consultas = consultas

    def cursor(self) -> CursorFalso:
        return CursorFalso(self.consultas)

    def close(self) -> None:
        pass


@pytest.fixture
def consultas(monkeypatch: pytest.MonkeyPatch) -> List[str]:
    monkeypatch.setattr(rundown_repository, "get_argentina_today", lambda: date(2026, 12, 3))
    return []


def test_plan_rango_resuelve_raices_en_consultas_constantes(consultas):
    repo = RundownRepository(connection_factory=lambda: ConexionFalsa(consultas))
    planes = repo.get_plan_rango(["P1", "P2"], date(2026, 11, 1), date(2027, 1, 31))

    nov, dic, ene = planes[(2026, 11)], planes[(2026, 12)], planes[(2027, 1)]
    assert nov.volumen == {"P1": 10.0}
    assert nov.diario == {"P1": {date(2026, 11, 2): 10.0, date(2026, 11, 3): 5.0}}
    assert nov.dias_con_plan == frozenset({date(2026, 11, 2), date(2026, 11, 3)})
    assert dic.volumen == {"P1": 10.0} and dic.diario == {}
    assert dic.dias_con_plan == frozenset({date(2026, 12, 4)})
    assert ene.tiene_detalle_diario is False and ene.volumen == {"P1": 10.0}
    assert len(consultas) == 7


def test_resolver_mes_raiz_sigue_copias_y_corta_ciclos():
    datos = {(2026, 11)}
    proy = {(2027, 1): "2026-12", (2026, 12): "2026-11", (2027, 2): "2027-03", (2027, 3): "2027-02"}
    assert RundownRepository.resolver_mes_raiz((2027, 1), datos, proy) == (2026, 11)
    assert RundownRepository.resolver_mes_raiz((2027, 2), datos, proy) is None
    assert RundownRepository.resolver_mes_raiz((2027, 4), datos, proy) is None
