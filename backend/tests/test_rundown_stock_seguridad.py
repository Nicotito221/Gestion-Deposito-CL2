from datetime import date
from typing import Any, List, Optional, Sequence, Tuple

from app.repositories.despacho_repository import DespachoRepository
from app.schemas.plan import PlanMes
from app.services.rundown_service import RundownService
from tests.test_rundown_service import DespachoFalso, RepoFalso, _mes, _param

DIA = date(2026, 12, 2)


def test_stock_de_seguridad_de_una_pieza_suma_al_uso_y_baja_el_stock():
    plan = PlanMes(diario={"P1": {DIA: 100.0}}, volumen={"P1": 100.0}, tiene_detalle_diario=True)

    def reporte(piezas: Any) -> Any:
        repo = RepoFalso(
            parametros=[_param(1, "MAT1", date(2026, 11, 30), 1000.0, 1000.0, [{"id_producto": "P1", "factor_uso": 2.0}])],
            planes={(2026, 12): plan},
            meses=[_mes(2026, 12, True)],
        )
        svc = RundownService(repository=repo, despacho_repository=DespachoFalso(piezas=piezas))
        return svc.get_supplier_rundown("PROV1", periodo="2026-12", alcance="total").materiales[0]

    sin = next(c for c in reporte({}).dias if c.fecha == DIA.isoformat())
    con = next(c for c in reporte({"MAT1": {DIA: 30.0}}).dias if c.fecha == DIA.isoformat())
    assert (sin.uso, con.uso) == (200.0, 230.0)
    assert (sin.produccion_vehiculos, con.produccion_vehiculos) == (200.0, 230.0)
    assert sin.stock_final - con.stock_final == 30.0


class CursorFalso:
    def __init__(self, demanda: List[Tuple[Any, ...]]) -> None:
        self.demanda = demanda
        self.filas: List[Tuple[Any, ...]] = []

    def execute(self, sql: str, params: Optional[Sequence[Any]] = None) -> None:
        self.filas = self.demanda if "demanda_despacho" in sql else []

    def fetchall(self) -> List[Tuple[Any, ...]]:
        return self.filas

    def close(self) -> None:
        pass


class ConexionFalsa:
    def __init__(self, demanda: List[Tuple[Any, ...]]) -> None:
        self.demanda = demanda

    def cursor(self) -> CursorFalso:
        return CursorFalso(self.demanda)

    def close(self) -> None:
        pass


def test_producto_suma_despacho_y_seguridad_y_la_pieza_va_aparte():
    demanda = [
        ("P1", 2026, 12, 46.0, 0),
        ("P1", 2026, 12, 23.0, 0),
        ("MAT1", 2026, 12, 30.0, 1),
        ("AJENO", 2026, 12, 99.0, 0),
        ("AJENA", 2026, 12, 99.0, 1),
    ]
    repo = DespachoRepository(connection_factory=lambda: ConexionFalsa(demanda))
    res = repo.get_diario_rundown(["P1"], ["MAT1"], date(2026, 12, 1), date(2026, 12, 31))
    assert {p: round(sum(d.values()), 6) for p, d in res.productos.items()} == {"P1": 69.0}
    assert {p: round(sum(d.values()), 6) for p, d in res.piezas.items()} == {"MAT1": 30.0}
