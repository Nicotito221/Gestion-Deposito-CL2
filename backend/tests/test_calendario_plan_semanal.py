from datetime import date

from app.repositories.rundown_repository import acciones_calendario_dia, agrupar_items_plan_semanal
from app.schemas.rundown import PlanSemanalItemConfirm


def _item(sd: str, pid: str, f: date, cant: float) -> PlanSemanalItemConfirm:
    return PlanSemanalItemConfirm(sd=sd, id_producto=pid, fecha=f, cantidad=cant)


def test_agrupa_por_producto_y_fecha_sumando():
    f = date(2026, 12, 7)
    items = [_item("SD1", "A", f, 10), _item("SD2", "A", f, 5), _item("SD1", "B", f, 3), _item("SD1", "A", date(2026, 12, 8), 2)]
    res = agrupar_items_plan_semanal(items)
    assert res == [("SD1", "A", f, 15.0), ("SD1", "B", f, 3.0), ("SD1", "A", date(2026, 12, 8), 2.0)]


def test_calendario_solo_inserta_dia_laboral_nuevo_con_detalle():
    assert acciones_calendario_dia(True, True, False) is True
    assert acciones_calendario_dia(True, False, False) is False
    assert acciones_calendario_dia(True, True, True) is False
    assert acciones_calendario_dia(False, True, False) is False
