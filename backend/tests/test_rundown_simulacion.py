from datetime import date, timedelta

from app.schemas.plan import PlanMes
from app.services.rundown_simulacion import (
    EntradasDia,
    apertura_retroactiva,
    calcular_cobertura,
    plan_vehiculos_mes,
    simular_stock,
)

D = lambda d: date(2027, 1, d)


def test_detalle_diario_rellena_promedio_en_laborales_sin_plan():
    fechas = [D(i) for i in range(4, 9)]
    plan = PlanMes(diario={"P": {D(4): 100.0, D(5): 50.0}}, volumen={"P": 0.0}, tiene_detalle_diario=True)
    r = plan_vehiculos_mes(fechas, set(fechas), plan, ["P"])
    assert r["P"][D(6)] == 75.0 and r["P"][D(8)] == 75.0 and r["P"][D(4)] == 100.0


def test_dia_con_plan_de_otro_producto_no_se_rellena():
    fechas = [D(i) for i in range(4, 9)]
    plan = PlanMes(
        diario={"P": {D(4): 100.0}, "Q": {D(5): 60.0}},
        volumen={"P": 0.0, "Q": 0.0},
        tiene_detalle_diario=True,
        dias_con_plan=frozenset({D(4), D(5)}),
    )
    solo_p = plan_vehiculos_mes(fechas, set(fechas), plan, ["P"])
    ambos = plan_vehiculos_mes(fechas, set(fechas), plan, ["P", "Q"])
    assert solo_p["P"][D(5)] == 0.0
    assert solo_p["P"][D(6)] == 50.0
    assert solo_p["P"] == ambos["P"]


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


def test_sin_redondeo_consumo_fraccionario():
    fechas = [date(2027, 1, 1) + timedelta(days=i) for i in range(60)]
    ent = {d: EntradasDia(uso=0.3) for d in fechas}
    r = simular_stock(fechas, ent, 100.0, 100.0, False)
    assert abs(r[-1].stock_total - 82.0) < 1e-9


def test_serie_planta_suma_entregas_en_cualquier_alcance():
    d = date(2027, 1, 1)
    r = simular_stock([d], {d: EntradasDia(uso=100, entregas_planta=500)}, 1000.0, 3000.0, False)
    assert r[0].stock_planta == 1400.0 and r[0].stock_total == 2900.0 and r[0].stock_cl2 == 1500.0


def test_ajuste_solo_planta_recalcula_total_con_cl2_teorico():
    d = date(2027, 1, 1)
    r = simular_stock([d], {d: EntradasDia(uso=0, ajuste_planta=500)}, 800.0, 2000.0, False)
    assert r[0].stock_planta == 500.0 and r[0].stock_total == 1700.0


def test_scrap_resta_total_no_planta():
    d = date(2027, 1, 1)
    r = simular_stock([d], {d: EntradasDia(scrap=10)}, 100.0, 300.0, False)
    assert r[0].stock_planta == 100.0 and r[0].stock_total == 290.0


def test_dep_en_planta_suma_arribos():
    d = date(2027, 1, 1)
    r = simular_stock([d], {d: EntradasDia(uso=100, arribos_externos=300)}, 2000.0, 2000.0, True)
    assert r[0].stock_planta == r[0].stock_total == 2200.0


def test_dep_en_planta_ajuste_total_prevalece():
    d = date(2027, 1, 1)
    r = simular_stock([d], {d: EntradasDia(ajuste_planta=10, ajuste_total=20)}, 0.0, 0.0, True)
    assert r[0].stock_total == r[0].stock_planta == 20.0


def test_apertura_retroactiva_inversa_de_simular():
    fechas = [date(2027, 1, i) for i in range(1, 4)]
    ent = {fechas[0]: EntradasDia(uso=10, entregas_planta=5, arribos_externos=50, scrap=2),
           fechas[2]: EntradasDia(uso=7)}
    pl, tot = apertura_retroactiva(fechas, ent, 100.0, 400.0, False)
    r = simular_stock(fechas, ent, pl, tot, False)
    assert r[-1].stock_planta == 100.0 and r[-1].stock_total == 400.0


def test_cobertura_dia_normal():
    assert calcular_cobertura([1000.0], [200.0]) == [5.0]


def test_cobertura_fin_de_semana_con_arribo_usa_ultimo_uso():
    assert calcular_cobertura([400.0, 1400.0], [100.0, 0.0]) == [4.0, 14.0]


def test_cobertura_primer_dia_sin_uso_usa_siguiente():
    assert calcular_cobertura([500.0, 400.0], [0.0, 100.0]) == [5.0, 4.0]


def test_cobertura_sin_consumo_es_none():
    assert calcular_cobertura([10000.0, 10000.0], [0.0, 0.0]) == [None, None]


def test_cobertura_stock_negativo_es_cero():
    assert calcular_cobertura([-5.0], [0.0]) == [0.0]
