import datetime
from typing import Any, List, Optional, Sequence, Set, Tuple

import pytest

from app.repositories import supply_repository
from app.repositories.supply_repository import SupplyRepository, anio_orden_firme
from app.schemas.supply import DemandRowOut

HOY = datetime.date(2026, 12, 23)


class CursorFalso:
    def __init__(self) -> None:
        self.fast_executemany = False
        self.plan: List[Tuple[Any, ...]] = []
        self.meses_diarios: Set[Tuple[int, int]] = set()
        self.meses_borrados: Set[Tuple[int, int]] = set()

    def execute(self, sql: str, params: Optional[Sequence[Any]] = None) -> None:
        params = params or ()
        if "MERGE dbo.plan_mes_diario" in sql:
            self.meses_diarios.add((params[0], params[1]))
        elif "DELETE pp" in sql:
            self.meses_borrados.add((params[0].year, params[0].month))

    def executemany(self, sql: str, filas: List[Tuple[Any, ...]]) -> None:
        if "#staging_plan" in sql:
            self.plan = filas

    def fetchone(self) -> Tuple[int]:
        return (1,)

    def fetchall(self) -> List[Tuple[Any, ...]]:
        return []

    def close(self) -> None:
        pass


class ConexionFalsa:
    def __init__(self) -> None:
        self.cur = CursorFalso()

    def cursor(self) -> CursorFalso:
        return self.cur

    def commit(self) -> None:
        pass

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


def _guardar(
    monkeypatch: pytest.MonkeyPatch, diarios: dict, tentativos: dict, plan_year: int, hoy: datetime.date = HOY
) -> CursorFalso:
    monkeypatch.setattr(supply_repository, "get_argentina_today", lambda: hoy)
    conn = ConexionFalsa()
    item = DemandRowOut(
        id="1", part_number="P1", tasa_code="P1", description="P1", dock="", box_type="",
        daily_values=diarios, tentative_values=tentativos,
    )
    SupplyRepository(connection_factory=lambda: conn).save_planned_production(["orden.xlsx"], [item], plan_year)
    return conn.cur


def test_firme_de_enero_cargado_en_diciembre_va_al_anio_siguiente(monkeypatch: pytest.MonkeyPatch):
    cur = _guardar(monkeypatch, {"4-ene": 10.0, "5-ene": 20.0}, {"Feb": 30.0}, 2026)
    assert {(f[1], f[2]) for f in cur.plan} == {
        (datetime.date(2027, 1, 4), 10.0),
        (datetime.date(2027, 1, 5), 20.0),
        (datetime.date(2027, 2, 10), 30.0),
    }
    assert cur.meses_diarios == {(2027, 1)}
    assert cur.meses_borrados == {(2027, 1), (2027, 2)}


@pytest.mark.parametrize("plan_year", [2026, 2027])
def test_diciembre_y_enero_juntos_quedan_cada_uno_en_su_anio(monkeypatch: pytest.MonkeyPatch, plan_year: int):
    cur = _guardar(monkeypatch, {"28-dic": 5.0, "4-ene": 10.0}, {}, plan_year)
    assert {f[1] for f in cur.plan} == {datetime.date(2026, 12, 28), datetime.date(2027, 1, 4)}


@pytest.mark.parametrize(
    "plan_year, mes, hoy, esperado",
    [
        (2026, 1, HOY, 2027),
        (2027, 1, HOY, 2027),
        (2026, 12, HOY, 2026),
        (2027, 12, datetime.date(2027, 1, 4), 2026),
        (2027, 1, datetime.date(2027, 1, 4), 2027),
        (2026, 10, datetime.date(2026, 9, 25), 2026),
        (2026, 6, HOY, 2026),
    ],
)
def test_anio_orden_firme(plan_year: int, mes: int, hoy: datetime.date, esperado: int):
    assert anio_orden_firme(plan_year, mes, hoy) == esperado


def test_resumen_muestra_diciembre_y_enero_y_al_cambiar_de_mes_solo_enero(monkeypatch: pytest.MonkeyPatch):
    plan = [
        ("P1", datetime.date(2026, 12, 28), 5.0, "P1", "P1", "UN"),
        ("P1", datetime.date(2027, 1, 4), 10.0, "P1", "P1", "UN"),
    ]

    class CursorResumen(CursorFalso):
        filas: List[Tuple[Any, ...]] = []

        def execute(self, sql: str, params: Optional[Sequence[Any]] = None) -> None:
            self.filas = []
            if "SELECT anio, mes" in sql:
                self.filas = [(2026, 12), (2027, 1)]
            elif "FROM dbo.produccion_planificada" in sql and params:
                self.filas = [f for f in plan if f[1] >= params[0]]

        def fetchall(self) -> List[Tuple[Any, ...]]:
            return self.filas

    conn = ConexionFalsa()
    conn.cur = CursorResumen()
    repo = SupplyRepository(connection_factory=lambda: conn)

    monkeypatch.setattr(supply_repository, "get_argentina_today", lambda: HOY)
    assert repo.get_consolidated_summary().columnas_diarias == ["28-dic", "4-ene"]

    monkeypatch.setattr(supply_repository, "get_argentina_today", lambda: datetime.date(2027, 1, 1))
    assert repo.get_consolidated_summary().columnas_diarias == ["4-ene"]


def test_diario_de_enero_no_se_suma_con_su_tentativo(monkeypatch: pytest.MonkeyPatch):
    cur = _guardar(monkeypatch, {"28-dic": 5.0, "4-ene": 10.0}, {"Ene 2027": 99.0}, 2026)
    assert sorted(f[2] for f in cur.plan) == [5.0, 10.0]


def test_firme_de_febrero_cargado_en_enero_reemplaza_solo_febrero_en_adelante(monkeypatch: pytest.MonkeyPatch):
    cur = _guardar(monkeypatch, {"1-feb": 10.0}, {"Mar": 30.0}, 2027, hoy=datetime.date(2027, 1, 25))
    assert {f[1] for f in cur.plan} == {datetime.date(2027, 2, 1), datetime.date(2027, 3, 10)}
    assert cur.meses_diarios == {(2027, 2)}
    assert cur.meses_borrados == {(2027, 2), (2027, 3)}
