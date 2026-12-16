from datetime import date

from app.repositories.rundown_repository import (
    accion_calendario_dia,
    factor_desde_observacion,
    lineas_plan_semanal,
    sumas_plan_semanal,
)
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


def test_dia_sacado_del_calendario_borra_su_produccion():
    assert accion_calendario_dia(es_laboral=False, fecha_planificada=True, mes_con_plan=True) == "borrar"


def test_dia_sacado_sin_produccion_no_hace_nada():
    assert accion_calendario_dia(es_laboral=False, fecha_planificada=False, mes_con_plan=True) is None


def test_dia_habilitado_sin_produccion_se_completa_con_el_promedio():
    assert accion_calendario_dia(es_laboral=True, fecha_planificada=False, mes_con_plan=True) == "completar"


def test_dia_habilitado_ya_planificado_queda_igual():
    assert accion_calendario_dia(es_laboral=True, fecha_planificada=True, mes_con_plan=True) is None


def test_mes_sin_plan_no_completa_dias():
    assert accion_calendario_dia(es_laboral=True, fecha_planificada=False, mes_con_plan=False) is None


def test_dia_planificado_con_porcentaje_se_recalcula():
    assert accion_calendario_dia(es_laboral=True, fecha_planificada=True, mes_con_plan=True, factor=0.65) == "recalcular"


def test_dia_planificado_sin_porcentaje_tocado_queda_igual():
    assert accion_calendario_dia(es_laboral=True, fecha_planificada=True, mes_con_plan=True, factor=None) is None


def test_dia_sacado_con_porcentaje_igual_se_borra():
    assert accion_calendario_dia(es_laboral=False, fecha_planificada=True, mes_con_plan=True, factor=0.65) == "borrar"


def test_factor_previo_se_lee_de_la_observacion():
    assert factor_desde_observacion("Factor 65%") == 0.65


def test_observacion_sin_factor_vale_cien_por_ciento():
    assert factor_desde_observacion(None) == 1.0
    assert factor_desde_observacion("Sábado laboral") == 1.0


def test_volver_a_aplicar_el_mismo_porcentaje_no_acumula():
    cantidad_original = 530.0
    reducida = round(cantidad_original * 0.65, 4)
    assert round(reducida * (0.65 / factor_desde_observacion("Factor 65%")), 4) == reducida
    assert round(reducida * (1.0 / factor_desde_observacion("Factor 65%")), 4) == cantidad_original


def test_productos_chicos_al_65_suman_el_65_del_total():
    cantidades = [2.0] * 7 + [3.0, 3.0]
    assert sum(cantidades) == 20
    assert round(sum(round(c * 0.65, 4) for c in cantidades), 4) == 13.0
