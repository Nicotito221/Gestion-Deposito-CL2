from datetime import date

from app.schemas.despacho import DespachoItem
from app.schemas.supply import DemandRowOut, SupplySummaryOut
from app.services.supply_service import clave_despacho, meses_diarios_resumen, sumar_despachos_resumen


def _resumen() -> SupplySummaryOut:
    return SupplySummaryOut(
        periodo="Diciembre 2026",
        total_demanda=60.0,
        piezas_validadas=1,
        total_piezas=1,
        columnas_diarias=["1-dic", "2-dic"],
        columnas_tentativas=["Ene 2027"],
        columnas_fechas_map={"1-dic": "2026-12-01", "2-dic": "2026-12-02"},
        items=[
            DemandRowOut(
                id="1", part_number="P1", tasa_code="P1", description="Prod",
                daily_values={"1-dic": 20, "2-dic": 20}, tentative_values={"Ene 2027": 20},
                tentative_total=20, total=60,
            )
        ],
    )


def _desp(pn: str, anio: int, mes: int, cant: float, tipo: str = "despacho", empresa: str = "Cliente") -> DespachoItem:
    return DespachoItem(id_despacho=1, id_producto=pn, empresa_destino=empresa, anio=anio, mes=mes, cantidad=cant, tipo=tipo)


def test_despacho_del_mes_en_firme_va_por_dia_en_fila_aparte_debajo_del_producto():
    res = _resumen()
    d = _desp("P1", 2026, 12, 10)
    out = sumar_despachos_resumen(
        res, [d], meses_diarios_resumen(res, (2026, 12)), {clave_despacho(d): {date(2026, 12, 1): 5, date(2026, 12, 2): 5}}
    )
    assert [i.status for i in out.items] == ["validado", "despacho"]
    extra = out.items[1]
    assert extra.part_number == "P1" and extra.description == "Despacho · Cliente"
    assert extra.daily_values == {"1-dic": 5, "2-dic": 5}
    assert extra.total == 10
    assert out.items[0].daily_values == {"1-dic": 20, "2-dic": 20}
    assert out.total_demanda == 70


def test_stock_de_seguridad_de_subcomponente_sin_plan_aparece_al_final():
    res = _resumen()
    d = _desp("SUB-1", 2026, 12, 3, tipo="stock_seguridad", empresa="Stock de seguridad")
    out = sumar_despachos_resumen(
        res, [d], meses_diarios_resumen(res, (2026, 12)), {clave_despacho(d): {date(2026, 12, 1): 1.5, date(2026, 12, 2): 1.5}}
    )
    assert out.items[-1].part_number == "SUB-1"
    assert out.items[-1].status == "stock_seguridad"
    assert out.items[-1].total == 3


def test_mes_no_firme_va_a_columna_tentativa_y_agrega_las_que_faltan():
    res = _resumen()
    despachos = [_desp("P1", 2027, 1, 7), _desp("P1", 2027, 3, 4)]
    out = sumar_despachos_resumen(res, despachos, meses_diarios_resumen(res, (2026, 12)), {})
    extra = out.items[1]
    assert extra.tentative_values == {"Ene 2027": 7, "Mar 2027": 4}
    assert extra.tentative_total == 11
    assert out.columnas_tentativas == ["Ene 2027", "Mar 2027"]


def test_dia_repartido_fuera_de_las_columnas_se_agrega_en_orden():
    res = _resumen()
    d = _desp("P1", 2026, 12, 9)
    out = sumar_despachos_resumen(
        res, [d], meses_diarios_resumen(res, (2026, 12)),
        {clave_despacho(d): {date(2026, 12, 1): 3, date(2026, 12, 2): 3, date(2026, 12, 3): 3}},
    )
    assert out.columnas_diarias == ["1-dic", "2-dic", "3-dic"]
    assert out.columnas_fechas_map["3-dic"] == "2026-12-03"


def test_sin_despachos_el_resumen_queda_igual():
    res = _resumen()
    assert sumar_despachos_resumen(res, [], meses_diarios_resumen(res, (2026, 12)), {}) is res
