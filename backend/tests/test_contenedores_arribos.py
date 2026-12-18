import datetime
import io
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

import openpyxl
import pytest

from app.schemas.contenedor import (
    ContenedorDetalleOut,
    ContenedorPnConversionCreate,
    ContenedorOut,
    PlanTraccionDetalleItem,
    PlanTraccionSemanalCreate,
    ReglaTraccionOrigen,
    UsoMensualOrigen,
    estado_sin_arribo,
)
from app.services import contenedor_parser
from app.repositories.contenedor_repository import ArriboConfirmado, Disponibilidad, LineaFactura
from app.services.contenedor_service import ContenedorService, _limite_arribo, filtrar_por_ventana
from tests.test_contenedores_cupos import CalendarioFalso, _servicio

LUNES = datetime.date(2033, 3, 14)
HOY = datetime.date(2033, 3, 10)


@pytest.mark.parametrize(
    "estado,esperado",
    [
        ("CANCELLED", True),
        ("CANCELL", True),
        ("CANCELLED POR FALTA DE ESPACIO EN EL BUQUE", True),
        ("SIN EMBARQUE ESTA SEMANA", True),
        ("VESSEL OMITE LCH - REPROGRAMADO", True),
        ("ARRIVED. PASO DEL 29/09 AL 06/10 POR SKIP DEL PUERTO", False),
        ("EN TRANSITO", False),
        (None, False),
    ],
)
def test_estado_sin_arribo_reconoce_comentarios_largos(estado: Optional[str], esperado: bool):
    assert estado_sin_arribo(estado) is esperado


def test_shipment_cancelado_con_comentario_no_arriba(monkeypatch):
    monkeypatch.setattr(contenedor_parser, "get_argentina_today", lambda: HOY)
    filas = [
        ("CONTAINER", "EXPORT INVOICE", "STATUS", "ETA BSAS REV"),
        ("ABCU1234567", "INV-1", "CANCELLED POR SKIP DEL PUERTO", datetime.date(2033, 3, 1)),
        ("ABCU7654321", "INV-2", "ARRIVED. PASO DEL 29/09 AL 06/10 POR SKIP DEL PUERTO", datetime.date(2033, 3, 1)),
    ]
    facturas, contenedores = contenedor_parser._parse_shipment_rows(filas, "TH")
    por_numero = {f["numero_factura"]: f for f in facturas}
    assert por_numero["INV-1"]["arribada"] is False
    assert por_numero["INV-2"]["arribada"] is True
    por_cont = {c["numero_contenedor"]: c for c in contenedores}
    assert por_cont["ABCU1234567"]["estado_tracking"].startswith("CANCELLED")
    assert por_cont["ABCU7654321"]["fecha_eta_shipment"] == datetime.date(2033, 3, 1)


def test_shipment_guarda_estado_y_eta_por_contenedor_aunque_compartan_factura(monkeypatch):
    monkeypatch.setattr(contenedor_parser, "get_argentina_today", lambda: HOY)
    filas = [
        ("CONTAINER", "INVOICE DATE", "EXPORT INVOICE", "STATUS", "ETA BSAS REV", "INVOICE VALUE"),
        ("ABCU1111111", "2033-01-01", "INV-9", "EN TRANSITO", datetime.date(2033, 3, 20), 1000),
        ("ABCU2222222", "2033-01-01", "INV-9", "VESSEL OMITE LCH", datetime.date(2033, 3, 25), 2000),
    ]
    facturas, contenedores = contenedor_parser._parse_shipment_rows(filas, "TH")
    assert [f["numero_factura"] for f in facturas] == ["INV-9"]
    assert facturas[0]["fecha_arribo_pais"] == datetime.date(2033, 3, 20)
    por_cont = {c["numero_contenedor"]: c for c in contenedores}
    assert por_cont["ABCU1111111"]["estado_tracking"] == "EN TRANSITO"
    assert por_cont["ABCU2222222"]["estado_tracking"] == "VESSEL OMITE LCH"
    assert por_cont["ABCU2222222"]["fecha_eta_shipment"] == datetime.date(2033, 3, 25)


def test_filtrar_por_ventana_descarta_viejos_segun_su_origen_y_por_contenedor():
    facturas = [{"numero_factura": n} for n in ("VIEJA-TH", "VIEJA-JP", "FUTURA", "SIN-ETA", "MIXTA")]
    contenedores = [
        {"numero_factura": "VIEJA-TH", "origen": "TH", "fecha_eta_shipment": HOY - datetime.timedelta(days=40)},
        {"numero_factura": "VIEJA-JP", "origen": "JP", "fecha_eta_shipment": HOY - datetime.timedelta(days=40)},
        {"numero_factura": "FUTURA", "origen": "TH", "fecha_eta_shipment": HOY + datetime.timedelta(days=20)},
        {"numero_factura": "SIN-ETA", "origen": "TH", "fecha_eta_shipment": None},
        {"numero_factura": "MIXTA", "origen": "TH", "fecha_eta_shipment": HOY - datetime.timedelta(days=40)},
        {"numero_factura": "MIXTA", "origen": "TH", "fecha_eta_shipment": HOY - datetime.timedelta(days=5)},
    ]

    activas, vigentes, fuera = filtrar_por_ventana(facturas, contenedores, {"TH": 30}, HOY)

    assert {f["numero_factura"] for f in activas} == {"VIEJA-JP", "FUTURA", "SIN-ETA", "MIXTA"}
    assert len(vigentes) == 4
    assert fuera == 2


def test_limite_de_arribo_es_el_viernes_de_la_semana_planificada():
    assert _limite_arribo(True, 2033, 11) == datetime.date(2033, 3, 18)
    assert _limite_arribo(False, 2033, 11) is None


def _contenedor(cid: int, material: str, cantidad: int, fecha_arribo: Optional[datetime.date], disponible_desde: Optional[datetime.date]) -> ContenedorOut:
    return ContenedorOut(
        id_contenedor=cid,
        numero_contenedor=f"ABCU{cid:07d}",
        id_factura=1,
        origen="TH",
        estado_operativo="DISPONIBLE",
        fecha_arribo_pais=fecha_arribo,
        arribada=disponible_desde is None,
        disponible_desde=disponible_desde,
        detalles=[ContenedorDetalleOut(id_detalle=cid, id_contenedor=cid, pn_factura=material, id_material=material, cantidad=Decimal(cantidad))],
    )


class RepoSugerencia:
    def __init__(self, contenedores: List[ContenedorOut], reglas: Optional[List[ReglaTraccionOrigen]] = None) -> None:
        self.contenedores = contenedores
        self.reglas = reglas if reglas is not None else [ReglaTraccionOrigen(origen="TH", periodo="DIARIO", cantidad_max=1)]

    def get_contenedores_disponibles(self, arribo_hasta=None, origen=None, anio=None, semana=None) -> List[ContenedorOut]:
        return [
            c for c in self.contenedores
            if arribo_hasta is None or c.disponible_desde is None or c.disponible_desde <= arribo_hasta
        ]

    def get_reglas_traccion(self) -> List[ReglaTraccionOrigen]:
        return self.reglas

    def get_uso_mensual_externo(self, *args: object) -> List[UsoMensualOrigen]:
        return []


def _servicio_con_quiebre(monkeypatch: pytest.MonkeyPatch, contenedores: List[ContenedorOut]) -> ContenedorService:
    servicio = _servicio(RepoSugerencia(contenedores))
    fechas = [LUNES + datetime.timedelta(days=i) for i in range(5)]
    materiales = {"MAT-1": {"id_material": "MAT-1", "nombre": "Mat 1", "unidad": "UN", "stock_actual": Decimal("0")}}
    consumos = {("MAT-1", f): Decimal("10") for f in fechas}

    def falso(fechas_semana: List[datetime.date], origen: Optional[str] = None, excluir_semana=None) -> Tuple[object, ...]:
        return materiales, consumos, {}, {"MAT-1"}, {"MAT-1": "TH"}, {}

    monkeypatch.setattr(servicio, "_get_materiales_y_consumos_semana", falso)
    return servicio


def test_sugerencia_no_asigna_un_contenedor_antes_de_su_eta(monkeypatch):
    miercoles = LUNES + datetime.timedelta(days=2)
    servicio = _servicio_con_quiebre(monkeypatch, [_contenedor(1, "MAT-1", 100, miercoles, miercoles)])

    resultado = servicio.sugerir_plan_semanal(LUNES, origen="TH", arribados_only=True)

    asignados = {dia: [c.id_contenedor for c in conts] for dia, conts in resultado.asignacion_por_dia.items()}
    assert asignados[1] == [] and asignados[2] == []
    assert asignados[3] == [1]


def test_sugerencia_desempata_por_el_contenedor_mas_viejo(monkeypatch):
    viejo = _contenedor(1, "MAT-1", 100, LUNES - datetime.timedelta(days=90), None)
    nuevo = _contenedor(2, "MAT-1", 100, LUNES - datetime.timedelta(days=2), None)
    servicio = _servicio_con_quiebre(monkeypatch, [nuevo, viejo])

    resultado = servicio.sugerir_plan_semanal(LUNES, origen="TH", arribados_only=True)

    assert [c.id_contenedor for c in resultado.asignacion_por_dia[1]] == [1]


def _servicio_minimo(
    monkeypatch: pytest.MonkeyPatch,
    contenedores: List[ContenedorOut],
    reglas: List[ReglaTraccionOrigen],
    stock: Decimal,
    materiales_extra: Tuple[str, ...] = (),
) -> ContenedorService:
    servicio = _servicio(RepoSugerencia(contenedores, reglas))
    fechas = [LUNES + datetime.timedelta(days=i) for i in range(5)]
    ids = ("MAT-1",) + materiales_extra
    materiales = {m: {"id_material": m, "nombre": m, "unidad": "UN", "stock_actual": stock} for m in ids}
    consumos = {(m, f): Decimal("10") for m in ids for f in fechas}

    def falso(fechas_semana: List[datetime.date], origen: Optional[str] = None, excluir_semana=None) -> Tuple[object, ...]:
        return materiales, consumos, {}, set(ids), {m: "TH" for m in ids}, {}

    monkeypatch.setattr(servicio, "_get_materiales_y_consumos_semana", falso)
    return servicio


def _por_dia(resultado: object) -> Dict[int, List[int]]:
    return {dia: [c.id_contenedor for c in conts] for dia, conts in resultado.asignacion_por_dia.items()}


def test_sugerencia_trae_el_minimo_diario_aunque_no_haya_riesgo(monkeypatch):
    contenedores = [_contenedor(i, "MAT-1", 10, LUNES - datetime.timedelta(days=i), None) for i in range(1, 13)]
    reglas = [ReglaTraccionOrigen(origen="TH", periodo="DIARIO", cantidad_max=3, cantidad_min=2)]
    servicio = _servicio_minimo(monkeypatch, contenedores, reglas, stock=Decimal("100000"))

    por_dia = _por_dia(servicio.sugerir_plan_semanal(LUNES, origen="TH", arribados_only=True))

    assert all(len(por_dia[d]) == 2 for d in range(1, 6))
    assert por_dia[1] == [12, 11]


def test_sugerencia_suma_uno_al_minimo_solo_en_casos_extremos(monkeypatch):
    contenedores = [_contenedor(1, "MAT-1", 1, LUNES, None), _contenedor(2, "MAT-1", 1, LUNES, None)]
    contenedores += [_contenedor(i, "MAT-2", 1000, LUNES, None) for i in range(3, 8)]
    reglas = [ReglaTraccionOrigen(origen="TH", periodo="DIARIO", cantidad_max=5, cantidad_min=1)]
    servicio = _servicio_minimo(monkeypatch, contenedores, reglas, stock=Decimal("0"), materiales_extra=("MAT-2",))

    por_dia = _por_dia(servicio.sugerir_plan_semanal(LUNES, origen="TH", arribados_only=True))

    assert len(por_dia[1]) == 2


def test_sugerencia_no_supera_el_tope_semanal_aunque_haya_minimo(monkeypatch):
    contenedores = [_contenedor(i, "MAT-1", 10, LUNES, None) for i in range(1, 20)]
    reglas = [
        ReglaTraccionOrigen(origen="TH", periodo="DIARIO", cantidad_max=3, cantidad_min=3),
        ReglaTraccionOrigen(origen="TH", periodo="SEMANAL", cantidad_max=10),
    ]
    servicio = _servicio_minimo(monkeypatch, contenedores, reglas, stock=Decimal("0"))

    por_dia = _por_dia(servicio.sugerir_plan_semanal(LUNES, origen="TH", arribados_only=True))

    assert sum(len(v) for v in por_dia.values()) == 10
    assert all(len(v) <= 3 for v in por_dia.values())


@pytest.mark.parametrize(
    "periodo,minimo,maximo",
    [("SEMANAL", 1, 5), ("DIARIO", 4, 3)],
)
def test_regla_rechaza_minimo_invalido(periodo: str, minimo: int, maximo: int):
    with pytest.raises(ValueError):
        ReglaTraccionOrigen(origen="TH", periodo=periodo, cantidad_max=maximo, cantidad_min=minimo)


class RepoGuardar:
    def __init__(self, disponibilidad: Dict[int, Disponibilidad]) -> None:
        self.disponibilidad = disponibilidad
        self.guardado = False

    def get_disponibilidad_contenedores(self, ids: List[int]) -> Dict[int, Disponibilidad]:
        return {i: self.disponibilidad[i] for i in ids if i in self.disponibilidad}

    def get_reglas_traccion(self) -> List[ReglaTraccionOrigen]:
        return []

    def get_uso_mensual_externo(self, *args: object) -> List[UsoMensualOrigen]:
        return []

    def save_plan_semanal(self, plan: PlanTraccionSemanalCreate, id_usuario: int) -> object:
        self.guardado = True
        return plan


def _plan(fecha: datetime.date) -> PlanTraccionSemanalCreate:
    return PlanTraccionSemanalCreate(
        anio=2033, semana=11, origen="TH",
        fecha_inicio_semana=LUNES, fecha_fin_semana=LUNES + datetime.timedelta(days=4),
        detalles=[PlanTraccionDetalleItem(id_contenedor=1, numero_contenedor="ABCU0000001", fecha_asignada=fecha, dia_semana=fecha.weekday() + 1)],
    )


def test_guardar_rechaza_traccionar_antes_de_la_eta():
    jueves = LUNES + datetime.timedelta(days=3)
    repo = RepoGuardar({1: Disponibilidad("TH", jueves, False, False)})
    with pytest.raises(ValueError, match="llega el"):
        _servicio(repo).guardar_plan_semanal(_plan(LUNES), 7)
    assert not repo.guardado


def test_guardar_acepta_desde_el_dia_de_la_eta():
    jueves = LUNES + datetime.timedelta(days=3)
    repo = RepoGuardar({1: Disponibilidad("TH", jueves, False, False)})
    _servicio(repo).guardar_plan_semanal(_plan(jueves), 7)
    assert repo.guardado


@pytest.mark.parametrize(
    "disponibilidad,mensaje",
    [
        (Disponibilidad("TH", None, False, True), "cancelado"),
        (Disponibilidad("TH", None, True, False), "no tiene ETA"),
        (Disponibilidad("JP", None, False, False), "es de JP"),
        (Disponibilidad("TH", None, False, False, True), "está desactivado"),
    ],
)
def test_guardar_rechaza_cancelados_sin_eta_y_de_otro_origen(disponibilidad: Disponibilidad, mensaje: str):
    repo = RepoGuardar({1: disponibilidad})
    with pytest.raises(ValueError, match=mensaje):
        _servicio(repo).guardar_plan_semanal(_plan(LUNES), 7)
    assert not repo.guardado


def test_guardar_rechaza_un_feriado_del_calendario():
    class CalendarioFeriado(CalendarioFalso):
        def get_calendario_overrides(self, desde: datetime.date, hasta: datetime.date) -> dict:
            return {LUNES: (False, "Feriado")}

    repo = RepoGuardar({1: Disponibilidad("TH", None, False, False)})
    servicio = _servicio(repo)
    servicio._calendario = CalendarioFeriado()  # type: ignore[assignment]
    with pytest.raises(ValueError, match="no es día laborable"):
        servicio.guardar_plan_semanal(_plan(LUNES), 7)


class RepoConfirmar(RepoGuardar):
    def __init__(self, disponibilidad: Dict[int, Disponibilidad]) -> None:
        super().__init__(disponibilidad)
        self.confirmado = False

    def get_cabecera_plan(self, id_plan: int) -> Tuple[int, int, datetime.date]:
        return (2033, 11, LUNES)

    def get_detalles_plan(self, id_plan: int) -> List[Tuple[int, str, datetime.date]]:
        return [(1, "ABCU0000001", LUNES)]

    def confirm_plan_semanal(self, *args: object) -> bool:
        self.confirmado = True
        return True


def test_confirmar_revalida_la_eta_despues_de_reimportar():
    repo = RepoConfirmar({1: Disponibilidad("TH", LUNES + datetime.timedelta(days=2), False, False)})
    with pytest.raises(ValueError, match="llega el"):
        _servicio(repo).confirmar_plan_semanal(1, 7)
    assert not repo.confirmado


def _xlsx(hojas: Dict[str, List[Tuple[object, ...]]]) -> bytes:
    import io

    import openpyxl

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for nombre, filas in hojas.items():
        ws = wb.create_sheet(nombre)
        for fila in filas:
            ws.append(list(fila))
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def test_inbound_plan_xlsx_se_lee_en_modo_lectura():
    contenido = _xlsx({
        "Inbound Plan": [
            ("CONTAINER NO", "PN", "TOTAL QTY", "ETA", "INVOICE NO"),
            ("ABCU1234567", "71303-0K040", 84, datetime.date(2033, 3, 15), "INV-1"),
            ("ABCU1234567", "71303-0K040", 16, None, None),
            ("ABCU7654321", "79030-0K050", "1.200", None, "INV-2"),
        ]
    })
    piezas, meta = contenedor_parser.parse_packing_list_file(contenido, "inbound.xlsx", default_origen="TH")
    assert piezas["ABCU1234567"] == [{"pn_factura": "71303-0K040", "cantidad": Decimal("100"), "numero_factura": "INV-1"}]
    assert piezas["ABCU7654321"] == [{"pn_factura": "79030-0K050", "cantidad": Decimal("1200"), "numero_factura": "INV-2"}]
    assert meta["ABCU1234567"]["eta"] == datetime.date(2033, 3, 15)
    assert meta["ABCU1234567"]["invoice_no"] == "INV-1"


def test_shipment_por_hoja_y_conversion_xlsx():
    shipment = _xlsx({
        "TH": [("CONTAINER", "EXPORT INVOICE", "STATUS", "ETA BSAS"), ("ABCU1234567", "INV-1", "EN TRANSITO", None)],
        "JP": [("CONTAINER", "EXPORT INVOICE", "STATUS", "ETA BSAS"), ("JPXU7654321", "INV-9", "EN TRANSITO", None)],
    })
    por_hoja = contenedor_parser.parse_shipment_workbook_por_hoja(shipment, ["TH", "JP"])
    assert [c["origen"] for c in por_hoja["TH"][1]] == ["TH"]
    assert [c["numero_contenedor"] for c in por_hoja["JP"][1]] == ["JPXU7654321"]

    conversion = _xlsx({"Hoja1": [("PN", "MATERIAL", "SD", "ORIGEN"), ("713030K040", "71303-0K040", None, "TH"), ("713030K040", "71303-0K041", None, None)]})
    filas = contenedor_parser.parse_conversion_file(conversion, "conv.xlsx", default_origen="JP")
    assert filas == [{"pn_factura": "713030K040", "id_material": "71303-0K041", "sd": None, "origen": "JP"}]


class RepoMateriales:
    def get_contenedores_disponibles(self, arribo_hasta=None, origen=None, anio=None, semana=None) -> List[ContenedorOut]:
        return [_contenedor(1, "MAT-1", 50, LUNES, None), _contenedor(2, "MAT-2", 10, LUNES, None)]

    def get_info_materiales(self, materiales: List[str]) -> Dict[str, Tuple[str, str]]:
        return {m: (f"Material {m}", "UN") for m in materiales}

    def get_consumo_planificado(self, *args: object) -> Dict[Tuple[str, datetime.date], Decimal]:
        return {}

    def get_arribos_confirmados(self, desde, hasta) -> List[ArriboConfirmado]:
        return []

    def get_transitos_rundown_de_contenedores(self, *args: object) -> Dict[Tuple[str, datetime.date], Decimal]:
        return {("MAT-1", LUNES): Decimal("40")}


class StockFalso:
    def get_stock_total_por_material(self, materiales: List[str]) -> Dict[str, float]:
        return {m: 77.0 for m in materiales}


def test_materiales_descuentan_arribos_duplicados_y_usan_el_stock_total_sin_rundown(monkeypatch):
    servicio = _servicio(RepoMateriales())
    servicio._stock = StockFalso()  # type: ignore[assignment]
    domingo = LUNES - datetime.timedelta(days=1)
    fechas = [LUNES + datetime.timedelta(days=i) for i in range(5)]
    por_dia = {domingo: (Decimal("100"), Decimal("0")), LUNES: (Decimal("130"), Decimal("10"))}
    por_dia.update({f: (Decimal("130"), Decimal("0")) for f in fechas[1:]})
    monkeypatch.setattr(servicio, "_rundown_por_dia", lambda f, m: {"MAT-1": por_dia})

    materiales, _, _, importacion, _, otros = servicio._get_materiales_y_consumos_semana(fechas)

    assert importacion == {"MAT-1", "MAT-2"}
    assert materiales["MAT-1"]["stock_actual"] == Decimal("100") and materiales["MAT-1"]["desde_rundown"]
    assert materiales["MAT-2"]["stock_actual"] == Decimal("77") and not materiales["MAT-2"]["desde_rundown"]
    assert ("MAT-1", LUNES) not in otros


def test_pieza_sin_consumo_ni_stock_no_cuenta_como_alerta(monkeypatch):
    servicio = _servicio(RepoSugerencia([]))
    fechas = [LUNES + datetime.timedelta(days=i) for i in range(5)]
    materiales = {
        m: {"id_material": m, "nombre": m, "unidad": "UN", "stock_actual": Decimal("0")} for m in ("VIEJA", "ACTIVA")
    }
    consumos = {("ACTIVA", f): Decimal("10") for f in fechas}

    def falso(fechas_semana: List[datetime.date], origen: Optional[str] = None, excluir_semana=None) -> Tuple[object, ...]:
        return materiales, consumos, {}, {"VIEJA", "ACTIVA"}, {}, {}

    monkeypatch.setattr(servicio, "_get_materiales_y_consumos_semana", falso)
    resultado = servicio.simular_plan_semanal(LUNES, {}, "TH")

    por_id = {f.id_material: f for f in resultado.filas}
    assert por_id["VIEJA"].sin_consumo and not por_id["VIEJA"].quiebre_inevitable
    assert {d.criticidad for d in por_id["VIEJA"].dias} == {"SIN_CONSUMO"}
    assert resultado.resumen.sin_consumo_count == 1
    assert resultado.resumen.quiebre_count == 1
    assert [f.id_material for f in resultado.filas] == ["ACTIVA", "VIEJA"]


class RepoMensual(RepoSugerencia):
    def __init__(self, planificados: Dict[Tuple[str, datetime.date], Decimal]) -> None:
        super().__init__([])
        self.planificados = planificados

    def get_arribos_confirmados(self, desde, hasta) -> List[ArriboConfirmado]:
        return [ArriboConfirmado(m, f, 2033, 9, "TH", c) for (m, f), c in self.planificados.items()]

    def get_conteo_contenedores_planificados(self, desde, hasta, origen=None) -> Dict[datetime.date, int]:
        return {f: 1 for (_, f) in self.planificados}

    def get_previsualizaciones(self, desde=None, hasta=None) -> Dict[int, datetime.date]:
        return getattr(self, "previas", {})

    def get_lineas_previsualizables(self, origen=None) -> List[LineaFactura]:
        return getattr(self, "lineas", [])

    def guardar_previsualizacion(self, id_factura, fecha, id_usuario) -> None:
        self.previas = {**getattr(self, "previas", {}), id_factura: fecha}


def test_proyeccion_mensual_suma_contenedores_planificados(monkeypatch):
    dia_5 = datetime.date(2033, 3, 5)
    servicio = _servicio(RepoMensual({("MAT-1", dia_5): Decimal("50")}))
    materiales = {"MAT-1": {"id_material": "MAT-1", "nombre": "Mat 1", "unidad": "UN", "stock_actual": Decimal("100")}}

    def falso(fechas: List[datetime.date], origen: Optional[str] = None, excluir_semana=None) -> Tuple[object, ...]:
        consumos = {("MAT-1", f): Decimal("10") for f in fechas}
        return materiales, consumos, {}, {"MAT-1"}, {"MAT-1": "TH"}, {("MAT-1", dia_5): Decimal("50")}

    monkeypatch.setattr(servicio, "_get_materiales_y_consumos_semana", falso)
    resultado = servicio.proyeccion_mensual(2033, 3)

    assert len(resultado.fechas) == 31
    fila = resultado.filas[0]
    assert fila.stock_cierre[0] == 90
    assert fila.contenedores[4] == 50
    assert fila.stock_cierre[4] == 100
    assert fila.stock_cierre[-1] == 100 + 50 - 310
    assert resultado.contenedores_por_dia[4] == 1 and sum(resultado.contenedores_por_dia) == 1


def _servicio_previsualizacion(monkeypatch, repo: "RepoMensual") -> ContenedorService:
    servicio = _servicio(repo)
    materiales = {"MAT-1": {"id_material": "MAT-1", "nombre": "Mat 1", "unidad": "UN", "stock_actual": Decimal("100")}}

    def falso(fechas: List[datetime.date], origen: Optional[str] = None, excluir_semana=None) -> Tuple[object, ...]:
        return materiales, {("MAT-1", f): Decimal("10") for f in fechas}, {}, {"MAT-1"}, {"MAT-1": "TH"}, {}

    monkeypatch.setattr(servicio, "_get_materiales_y_consumos_semana", falso)
    return servicio


def _linea(fid: int, numero: str, cid: int, material: str, cantidad: int, origen: str = "TH") -> LineaFactura:
    return LineaFactura(fid, numero, cid, origen, material, material, Decimal(cantidad), None)


def test_previsualizacion_suma_la_factura_completa_solo_en_la_vista(monkeypatch):
    dia_10 = datetime.date(2033, 3, 10)
    repo = RepoMensual({})
    repo.lineas = [_linea(1, "FAC-1", 1, "MAT-1", 30), _linea(1, "FAC-1", 2, "MAT-1", 20), _linea(2, "FAC-2", 2, "MAT-1", 5)]
    servicio = _servicio_previsualizacion(monkeypatch, repo)

    guardada = servicio.guardar_previsualizacion(1, dia_10, 7)
    assert guardada.contenedores == 2 and guardada.unidades == 50

    con = servicio.proyeccion_mensual(2033, 3)
    sin = servicio.proyeccion_mensual(2033, 3, incluir_previsualizacion=False)
    assert con.filas[0].previsualizacion[9] == 50
    assert con.filas[0].stock_cierre[9] == sin.filas[0].stock_cierre[9] + 50
    assert [p.numero_factura for p in con.previsualizaciones] == ["FAC-1"]


def test_previsualizacion_sin_lineas_disponibles_no_se_guarda(monkeypatch):
    repo = RepoMensual({})
    repo.lineas = []
    servicio = _servicio_previsualizacion(monkeypatch, repo)
    with pytest.raises(ValueError, match="no tiene contenedores disponibles"):
        servicio.guardar_previsualizacion(1, datetime.date(2033, 3, 10))


def test_inbound_plan_guarda_la_factura_de_cada_linea():
    filas = [
        ("CONTAINER NO", "PN", "TOTAL QTY", "INVOICE NO"),
        ("ABCU1234567", "PN-1", 10, "FAC-A"),
        ("ABCU1234567", "PN-2", 30, "FAC-B"),
        ("ABCU1234567", "PN-1", 5, "FAC-B"),
    ]
    wb = openpyxl.Workbook()
    for f in filas:
        wb.active.append(list(f))
    buffer = io.BytesIO()
    wb.save(buffer)

    mapa, meta = contenedor_parser.parse_packing_list_file(buffer.getvalue(), "inbound.xlsx", "TH")

    lineas = {(p["pn_factura"], p["numero_factura"]): p["cantidad"] for p in mapa["ABCU1234567"]}
    assert lineas == {("PN-1", "FAC-A"): 10, ("PN-2", "FAC-B"): 30, ("PN-1", "FAC-B"): 5}
    assert meta["ABCU1234567"]["invoice_no"] == "FAC-B"


class RepoContado(RepoSugerencia):
    def __init__(self, contenedores: List[ContenedorOut]) -> None:
        super().__init__(contenedores)
        self.lecturas = 0

    def get_contenedores_disponibles(self, arribo_hasta=None, origen=None, anio=None, semana=None) -> List[ContenedorOut]:
        self.lecturas += 1
        return super().get_contenedores_disponibles(arribo_hasta, origen, anio, semana)

    def upsert_pn_conversions(self, rows: List[Dict[str, object]]) -> Dict[str, int]:
        return {"insertados": len(rows), "actualizados": 0}


def test_mover_contenedores_reutiliza_los_datos_base_hasta_que_algo_cambia(monkeypatch):
    repo = RepoContado([_contenedor(1, "MAT-1", 100, LUNES - datetime.timedelta(days=3), None)])
    servicio = _servicio(repo)
    cargas: List[int] = []
    materiales = {"MAT-1": {"id_material": "MAT-1", "nombre": "Mat 1", "unidad": "UN", "stock_actual": Decimal("50")}}

    def cargar(fechas_semana: List[datetime.date], origen: Optional[str], excluir_semana=None) -> Tuple[object, ...]:
        cargas.append(1)
        return materiales, {}, {}, {"MAT-1"}, {"MAT-1": "TH"}, {}

    monkeypatch.setattr(servicio, "_cargar_materiales_y_consumos", cargar)

    primera = servicio.simular_plan_semanal(LUNES, {1: [1]}, "TH")
    segunda = servicio.simular_plan_semanal(LUNES, {2: [1]}, "TH")
    assert (len(cargas), repo.lecturas) == (2, 1)
    assert primera.filas[0].dias[0].ingreso_contenedores == 100
    assert segunda.filas[0].dias[0].ingreso_contenedores == 0

    servicio.save_pn_conversion(ContenedorPnConversionCreate(pn_factura="PN-1", id_material="MAT-1", origen="TH"))
    servicio.simular_plan_semanal(LUNES, {1: [1]}, "TH")
    assert (len(cargas), repo.lecturas) == (4, 2)


class RepoModificar(RepoGuardar):
    def __init__(self, disponibilidad: Dict[int, Disponibilidad]) -> None:
        super().__init__(disponibilidad)
        self.modificar: Optional[Tuple[object, object]] = None

    def save_plan_semanal(self, plan: PlanTraccionSemanalCreate, id_usuario: int, modificar_confirmado=None) -> object:
        self.guardado = True
        self.modificar = modificar_confirmado
        return type("Guardado", (), {"id_plan": 9})()


def test_modificar_plan_confirmado_revalida_eta_y_topes():
    jueves = LUNES + datetime.timedelta(days=3)
    repo = RepoModificar({1: Disponibilidad("TH", jueves, False, False)})
    with pytest.raises(ValueError, match="llega el"):
        _servicio(repo).modificar_plan_confirmado(_plan(LUNES), 7)
    assert not repo.guardado

    _servicio(repo).modificar_plan_confirmado(_plan(jueves), 7)
    assert repo.guardado and repo.modificar is not None
    _, validar_cupos = repo.modificar
    reglas = [ReglaTraccionOrigen(origen="TH", periodo="DIARIO", cantidad_max=1)]
    validar_cupos([(jueves, 1, "TH")], reglas, [])
    with pytest.raises(ValueError):
        validar_cupos([(jueves, 1, "TH"), (jueves, 2, "TH")], reglas, [])


def test_previsualizacion_con_contenedores_ya_asignados_sigue_visible_para_quitarla(monkeypatch):
    dia_10 = datetime.date(2033, 3, 10)
    repo = RepoMensual({})
    repo.lineas = [_linea(1, "FAC-1", 1, "MAT-1", 30)]
    servicio = _servicio_previsualizacion(monkeypatch, repo)
    servicio.guardar_previsualizacion(1, dia_10, 7)
    repo.lineas = []
    repo.get_facturas_por_id = lambda ids: {1: ("FAC-1", "TH")}

    mes = servicio.proyeccion_mensual(2033, 3)
    listado = servicio.listar_facturas_previsualizables("TH")

    assert [(p.numero_factura, p.contenedores) for p in mes.previsualizaciones] == [("FAC-1", 0)]
    assert mes.filas[0].previsualizacion[9] == 0
    assert [(f.numero_factura, f.fecha_previsualizada) for f in listado] == [("FAC-1", dia_10)]
    assert servicio.proyeccion_mensual(2033, 3, "JP").previsualizaciones == []
