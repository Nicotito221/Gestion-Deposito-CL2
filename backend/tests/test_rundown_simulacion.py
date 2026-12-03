from datetime import date

from app.services.rundown_simulacion import PlanMes, plan_vehiculos_mes

D = lambda d: date(2027, 1, d)


def test_detalle_diario_rellena_promedio_en_laborales_sin_plan():
    fechas = [D(i) for i in range(4, 9)]
    plan = PlanMes(diario={"P": {D(4): 100.0, D(5): 50.0}}, volumen={"P": 0.0}, tiene_detalle_diario=True)
    r = plan_vehiculos_mes(fechas, set(fechas), plan, ["P"])
    assert r["P"][D(6)] == 75.0 and r["P"][D(8)] == 75.0 and r["P"][D(4)] == 100.0


def test_detalle_diario_sin_dias_con_plan_usa_volumen():
    fechas = [D(4), D(5), D(9)]
    plan = PlanMes(diario={}, volumen={"P": 300.0}, tiene_detalle_diario=True)
    r = plan_vehiculos_mes(fechas, {D(4), D(5)}, plan, ["P"])
    assert r["P"] == {D(4): 150.0, D(5): 150.0, D(9): 0.0}


def test_mes_sin_detalle_con_semanal_reparte_remanente():
    fechas = [D(i) for i in range(1, 11)]
    lab = {D(i) for i in range(1, 11)}
    plan = PlanMes(diario={"P": {D(1): 100.0, D(2): 100.0}}, volumen={"P": 1000.0}, tiene_detalle_diario=False)
    r = plan_vehiculos_mes(fechas, lab, plan, ["P"])
    assert sum(r["P"].values()) == 1000.0 and r["P"][D(3)] == 100.0


def test_mes_sin_detalle_tentativo_no_consume_total_cada_dia():
    fechas = [D(i) for i in range(1, 21)]
    plan = PlanMes(diario={}, volumen={"P": 2000.0}, tiene_detalle_diario=False)
    r = plan_vehiculos_mes(fechas, set(fechas), plan, ["P"])
    assert r["P"][D(13)] == 100.0 and sum(r["P"].values()) == 2000.0


def test_plan_en_dia_no_laboral_se_consume():
    fechas = [D(8), D(9)]
    plan = PlanMes(diario={"P": {D(9): 40.0}}, volumen={}, tiene_detalle_diario=True)
    r = plan_vehiculos_mes(fechas, {D(8)}, plan, ["P"])
    assert r["P"][D(9)] == 40.0


def test_remanente_negativo_queda_en_cero():
    fechas = [D(1), D(2)]
    plan = PlanMes(diario={"P": {D(1): 500.0}}, volumen={"P": 100.0}, tiene_detalle_diario=False)
    assert plan_vehiculos_mes(fechas, set(fechas), plan, ["P"])["P"][D(2)] == 0.0
