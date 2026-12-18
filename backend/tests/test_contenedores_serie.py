import datetime
from decimal import Decimal as D

from app.services.contenedor_serie import armar_series

LUNES = datetime.date(2033, 3, 14)
DOMINGO = LUNES - datetime.timedelta(days=1)
SEMANA = [LUNES + datetime.timedelta(days=i) for i in range(5)]


def _dia(n: int) -> datetime.date:
    return LUNES + datetime.timedelta(days=n)


def _rundown_plano(desde: datetime.date, dias: int, inicio: int, uso: int):
    por_dia = {}
    stock = inicio
    for i in range(dias):
        stock -= uso
        por_dia[desde + datetime.timedelta(days=i)] = (D(stock), D(uso))
    return por_dia


def test_pieza_con_rundown_usa_su_cierre_tal_cual_antes_de_las_correcciones():
    rundown = {"MAT-1": _rundown_plano(DOMINGO, 6, 110, 10)}
    series = armar_series(
        SEMANA, ["MAT-1"], desde_correccion=_dia(30), hoy=_dia(30),
        rundown=rundown, consumo_plan={}, stock_hoy={}, planificados={}, transitos={},
    )
    s = series["MAT-1"]
    assert s.desde_rundown and s.stock_previo == D(100)
    assert [s.cierre[f] for f in SEMANA] == [D(90), D(80), D(70), D(60), D(50)]
    assert [s.consumo[f] for f in SEMANA] == [D(10)] * 5
    assert all(s.otros[f] == 0 for f in SEMANA)


def test_factura_de_contenedor_sale_de_su_eta_y_el_plan_confirmado_entra_su_dia():
    desde = _dia(-7)
    rundown = {"MAT-1": _rundown_plano(desde - datetime.timedelta(days=1), 13, 200, 10)}
    rundown["MAT-1"][_dia(-3)] = (rundown["MAT-1"][_dia(-3)][0] + 50, D(10))
    for n in range(-2, 5):
        rundown["MAT-1"][_dia(n)] = (rundown["MAT-1"][_dia(n)][0] + 50, D(10))
    series = armar_series(
        SEMANA, ["MAT-1"], desde_correccion=desde, hoy=desde,
        rundown=rundown, consumo_plan={}, stock_hoy={},
        planificados={("MAT-1", _dia(-5)): D(30), ("MAT-1", _dia(2)): D(20)},
        transitos={("MAT-1", _dia(-3)): D(50)},
    )
    s = series["MAT-1"]
    assert s.stock_previo == D(150)
    assert s.cierre[_dia(0)] == D(140)
    assert s.cierre[_dia(2)] == D(140)
    assert s.otros[_dia(2)] == D(20)
    assert s.otros[_dia(1)] == 0


def test_correcciones_empiezan_en_la_fecha_indicada():
    rundown = {"MAT-1": _rundown_plano(DOMINGO, 6, 110, 10)}
    series = armar_series(
        SEMANA, ["MAT-1"], desde_correccion=_dia(2), hoy=_dia(2),
        rundown=rundown, consumo_plan={}, stock_hoy={},
        planificados={("MAT-1", _dia(2)): D(40)}, transitos={},
    )
    s = series["MAT-1"]
    assert s.cierre[_dia(1)] == D(80)
    assert s.cierre[_dia(2)] == D(110)
    assert s.cierre[_dia(4)] == D(90)


def test_pieza_sin_rundown_arranca_del_stock_de_hoy_y_avanza_con_el_plan_firme():
    hoy = _dia(-3)
    consumo = {("MAT-2", _dia(n)): D(5) for n in range(-3, 5) if _dia(n).weekday() < 5}
    series = armar_series(
        SEMANA, ["MAT-2"], desde_correccion=_dia(-7), hoy=hoy,
        rundown={}, consumo_plan=consumo, stock_hoy={"MAT-2": D(100)},
        planificados={("MAT-2", _dia(1)): D(60)}, transitos={},
    )
    s = series["MAT-2"]
    assert not s.desde_rundown
    assert s.stock_previo == D(95)
    assert s.cierre[_dia(0)] == D(90)
    assert s.cierre[_dia(1)] == D(145)
    assert s.otros[_dia(1)] == D(60)
    assert s.consumo[_dia(1)] == D(5)


def test_pieza_sin_rundown_mirando_el_pasado_devuelve_el_consumo():
    hoy = _dia(10)
    consumo = {("MAT-2", f): D(4) for f in SEMANA}
    series = armar_series(
        SEMANA, ["MAT-2"], desde_correccion=hoy, hoy=hoy,
        rundown={}, consumo_plan=consumo, stock_hoy={"MAT-2": D(100)}, planificados={}, transitos={},
    )
    s = series["MAT-2"]
    assert s.cierre[_dia(4)] == D(100)
    assert s.stock_previo == D(120)


def test_sin_consumo_en_el_plan_no_inventa_consumo():
    series = armar_series(
        SEMANA, ["MAT-3"], desde_correccion=LUNES, hoy=LUNES,
        rundown={}, consumo_plan={}, stock_hoy={"MAT-3": D(12)}, planificados={}, transitos={},
    )
    s = series["MAT-3"]
    assert all(s.consumo[f] == 0 for f in SEMANA)
    assert all(s.cierre[f] == D(12) for f in SEMANA)


def test_rundown_incompleto_se_trata_como_pieza_sin_rundown():
    rundown = {"MAT-1": {DOMINGO: (D(100), D(0)), LUNES: (D(90), D(10))}}
    series = armar_series(
        SEMANA, ["MAT-1"], desde_correccion=LUNES, hoy=LUNES,
        rundown=rundown, consumo_plan={}, stock_hoy={"MAT-1": D(7)}, planificados={}, transitos={},
    )
    assert not series["MAT-1"].desde_rundown
    assert series["MAT-1"].stock_previo == D(7)


def test_vista_semanal_y_mensual_muestran_el_mismo_stock_y_consumo(monkeypatch):
    import app.services.contenedor_service as cs
    from app.repositories.contenedor_repository import ArriboConfirmado
    from app.schemas.contenedor import ContenedorDetalleOut, ContenedorOut
    from tests.test_contenedores_cupos import _servicio

    inicio = datetime.date(2033, 2, 27)
    eta_factura = datetime.date(2033, 3, 10)

    def contenedor(cid: int, material: str, cantidad: int) -> ContenedorOut:
        return ContenedorOut(
            id_contenedor=cid, numero_contenedor=f"ABCU{cid:07d}", id_factura=1, origen="TH",
            estado_operativo="DISPONIBLE", arribada=True,
            detalles=[ContenedorDetalleOut(id_detalle=cid, id_contenedor=cid, pn_factura=material, id_material=material, cantidad=D(cantidad))],
        )

    class Repo:
        def get_contenedores_disponibles(self, arribo_hasta=None, origen=None, anio=None, semana=None):
            return [
                contenedor(1, "MAT-1", 100), contenedor(2, "MAT-1", 70), contenedor(3, "MAT-2", 40),
                contenedor(4, "MAT-3", 10),
            ]

        def get_info_materiales(self, materiales):
            return {m: (m, "UN") for m in materiales}

        def get_consumo_planificado(self, materiales, desde, hasta):
            dias = (hasta - desde).days + 1
            consumos = {}
            for m in materiales:
                for i in range(dias):
                    f = desde + datetime.timedelta(days=i)
                    if f.weekday() >= 5 or (m == "MAT-2" and f == LUNES):
                        continue
                    if m == "MAT-3" and f < LUNES + datetime.timedelta(days=7):
                        continue
                    consumos[(m, f)] = D(5)
            return consumos

        def get_arribos_confirmados(self, desde, hasta):
            arribos = [
                ArriboConfirmado("MAT-1", datetime.date(2033, 3, 8), 2033, 10, "TH", D(70)),
                ArriboConfirmado("MAT-1", datetime.date(2033, 3, 16), 2033, 11, "TH", D(100)),
                ArriboConfirmado("MAT-2", datetime.date(2033, 3, 17), 2033, 11, "TH", D(40)),
            ]
            return [a for a in arribos if desde <= a.fecha <= hasta]

        def get_transitos_rundown_de_contenedores(self, materiales, desde, hasta):
            return {("MAT-1", eta_factura): D(80)} if desde <= eta_factura <= hasta else {}

        def get_conteo_contenedores_planificados(self, desde, hasta, origen=None):
            return {}

        def get_previsualizaciones(self, desde=None, hasta=None):
            return {}

    class Stock:
        def get_stock_total_por_material(self, materiales):
            return {m: 500.0 for m in materiales}

    def rundown(fechas, materiales):
        por_dia = {}
        for f in fechas:
            n = (f - inicio).days
            por_dia[f] = (D(1000 - 10 * n + (80 if f >= eta_factura else 0)), D(10))
        return {"MAT-1": por_dia}

    monkeypatch.setattr(cs, "get_argentina_today", lambda: datetime.date(2033, 3, 1))
    servicio = _servicio(Repo())
    servicio._stock = Stock()
    monkeypatch.setattr(servicio, "_rundown_por_dia", rundown)

    semanal = servicio.simular_plan_semanal(LUNES, {3: [1], 4: [3]}, "TH")
    mensual = servicio.proyeccion_mensual(2033, 3, "TH", incluir_previsualizacion=False)

    indice = {f: i for i, f in enumerate(mensual.fechas)}
    por_material = {f.id_material: f for f in mensual.filas}
    for fila in semanal.filas:
        m = por_material[fila.id_material]
        for dia in fila.dias:
            i = indice[dia.fecha]
            assert float(dia.stock_cierre) == m.stock_cierre[i], (fila.id_material, dia.fecha)
            assert float(dia.consumo) == m.consumo[i], (fila.id_material, dia.fecha)
            doh_mensual = 999.0 if m.doh[i] is None else m.doh[i]
            assert float(dia.doh) == doh_mensual, (fila.id_material, dia.fecha, dia.doh, m.doh[i])
        assert fila.sin_consumo == m.sin_consumo, fila.id_material

    mat1 = next(f for f in semanal.filas if f.id_material == "MAT-1")
    assert mat1.stock_actual == D(1000 - 10 * 14 + 80 + 70 - 80)
    assert mat1.dias[2].ingreso_contenedores == D(100)
