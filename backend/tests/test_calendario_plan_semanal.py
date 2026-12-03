from datetime import date

from app.repositories.rundown_repository import lineas_plan_semanal, sumas_plan_semanal
from app.schemas.rundown import PlanSemanalItemConfirm


def _item(sd: str, pid: str, f: date, cant: float) -> PlanSemanalItemConfirm:
    return PlanSemanalItemConfirm(sd=sd, id_producto=pid, fecha=f, cantidad=cant)


def test_dos_sd_mismo_producto_y_fecha_conservan_lineas_y_suman_una_vez():
    f = date(2026, 12, 7)
    items = [_item("SD1", "A", f, 10), _item("SD2", "A", f, 5), _item("SD1", "B", f, 3)]
    assert lineas_plan_semanal(items) == [("SD1", "A", f, 10.0), ("SD2", "A", f, 5.0), ("SD1", "B", f, 3.0)]
    assert sumas_plan_semanal(items) == [("A", f, 15.0), ("B", f, 3.0)]


def test_triple_repetido_se_suma_en_la_linea():
    f = date(2026, 12, 7)
    items = [_item("SD1", "A", f, 10), _item("SD1", "A", f, 4)]
    assert lineas_plan_semanal(items) == [("SD1", "A", f, 14.0)]
    assert sumas_plan_semanal(items) == [("A", f, 14.0)]
