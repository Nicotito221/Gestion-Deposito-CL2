from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

import pytest

from app.repositories.despacho_repository import DemandaDiariaRundown
from app.repositories.rundown_repository import cantidad_en_destino, clave_busqueda_factura
from app.schemas.rundown import RundownTransitoOut
from app.services.rundown_service import RundownService
from app.schemas.plan import PlanMes

PROVEEDOR = {
    "id_proveedor": 1,
    "codigo_proveedor": "PROV1",
    "nombre": "Proveedor Uno",
    "dias_alerta_rojo": 5.0,
    "dias_alerta_amarillo": 15.0,
    "deposito_en_planta": False,
    "doh_sugerido_planta": 1.0,
}


def _param(
    id_parametro: int,
    id_material: str,
    fecha: Optional[date],
    planta: float,
    total: float,
    productos: List[Dict[str, Any]],
    factor_conversion: float = 1.0,
    scrap: float = 0.0,
) -> Dict[str, Any]:
    return {
        "id_parametro": id_parametro,
        "id_proveedor": 1,
        "id_material": id_material,
        "descripcion": id_material,
        "unidad": "UN",
        "lote_mts": None,
        "scrap_porcentaje": scrap,
        "factor_conversion": factor_conversion,
        "categoria_cabina": None,
        "stock_inicial_referencia": total,
        "fecha_stock_inicial": fecha,
        "stock_inicial_planta": planta,
        "stock_inicial_total": total,
        "stock_cl2": total - planta,
        "tipo_empaque": "pallet",
        "id_seccion_efectiva": None,
        "deposito_en_planta": False,
        "productos": productos,
    }


def _mes(anio: int, mes: int, firme: bool) -> Dict[str, Any]:
    return {
        "periodo": f"{anio:04d}-{mes:02d}",
        "anio": anio,
        "mes": mes,
        "label": f"{mes}/{anio}",
        "es_firme": firme,
        "es_finalizado": False,
        "total_volumen": 0.0,
        "tiene_detalle_diario": firme,
    }


def _transito(id_t: int, id_material: str, fecha: date, via: str, cantidad: float, destino: str = "total") -> RundownTransitoOut:
    return RundownTransitoOut(
        id_transito=id_t,
        id_proveedor=1,
        id_material=id_material,
        fecha_eta=fecha.isoformat(),
        tipo_via=via,
        cantidad=cantidad,
        destino=destino,
    )


class RepoFalso:
    def __init__(
        self,
        parametros: List[Dict[str, Any]],
        planes: Dict[Tuple[int, int], PlanMes],
        meses: List[Dict[str, Any]],
        overrides: Optional[Dict[date, Tuple[bool, Optional[str]]]] = None,
        ajustes: Optional[Dict[Tuple[int, date, str], float]] = None,
        transitos: Optional[List[RundownTransitoOut]] = None,
        entregas: Optional[Dict[Tuple[str, date], Dict[str, Any]]] = None,
        consumos: Optional[Dict[Tuple[str, date], float]] = None,
    ) -> None:
        self.parametros = parametros
        self.planes = planes
        self.meses = meses
        self.overrides = overrides or {}
        self.ajustes = ajustes or {}
        self.transitos = transitos or []
        self.entregas = entregas or {}
        self.consumos = consumos or {}

    def get_proveedor(self, identifier: str) -> Optional[Dict[str, Any]]:
        return dict(PROVEEDOR) if identifier == "PROV1" else None

    def get_secciones_con_proveedores(self) -> List[Dict[str, Any]]:
        return []

    def get_ids_proveedores_con_parametros(self) -> List[int]:
        return [1]

    def get_parametros_proveedores(self, ids: List[int]) -> List[Dict[str, Any]]:
        return [dict(p) for p in self.parametros if p["id_proveedor"] in ids]

    def get_meses_disponibles(self) -> List[Dict[str, Any]]:
        return self.meses

    def get_calendario_overrides(self, desde: date, hasta: date) -> Dict[date, Tuple[bool, Optional[str]]]:
        return {f: v for f, v in self.overrides.items() if desde <= f <= hasta}

    def get_plan_rango(self, productos: List[str], desde: date, hasta: date) -> Dict[Tuple[int, int], PlanMes]:
        meses = {(f.year, f.month) for f in (desde + timedelta(days=i) for i in range((hasta - desde).days + 1))}
        return {m: self.planes.get(m, PlanMes(diario={}, volumen={}, tiene_detalle_diario=False)) for m in meses}

    def get_stock_ajustes(self, ids: Any, desde: date, hasta: date) -> Dict[Tuple[int, date, str], float]:
        return {k: v for k, v in self.ajustes.items() if desde <= k[1] <= hasta}

    def get_arribos_contenedores_confirmados(self, materiales: List[str]) -> List[Any]:
        return []

    def get_transitos(self, ids: Any, desde: date, hasta: date) -> List[RundownTransitoOut]:
        return [t for t in self.transitos if desde <= date.fromisoformat(t.fecha_eta) <= hasta]

    def get_entregas_pedidos_planta(self, ids: Any, desde: date, hasta: date) -> Dict[Tuple[str, date], Dict[str, Any]]:
        return {k: v for k, v in self.entregas.items() if desde <= k[1] <= hasta}

    def get_consumos_manuales(self, materiales: List[str], desde: date, hasta: date) -> Dict[Tuple[str, date], float]:
        return {k: v for k, v in self.consumos.items() if desde <= k[1] <= hasta}


class DespachoFalso:
    def __init__(
        self,
        diario: Optional[Dict[str, Dict[date, float]]] = None,
        piezas: Optional[Dict[str, Dict[date, float]]] = None,
    ) -> None:
        self.diario = diario or {}
        self.piezas = piezas or {}

    def get_diario_rundown(
        self, productos: List[str], materiales: List[str], desde: date, hasta: date
    ) -> DemandaDiariaRundown:
        def filtrar(origen: Dict[str, Dict[date, float]], codigos: List[str]) -> Dict[str, Dict[date, float]]:
            return {
                p: {f: c for f, c in dias.items() if desde <= f <= hasta} for p, dias in origen.items() if p in codigos
            }

        return DemandaDiariaRundown(filtrar(self.diario, productos), filtrar(self.piezas, materiales))


def _laborales(desde: date, n: int) -> List[date]:
    res: List[date] = []
    f = desde
    while len(res) < n:
        if f.weekday() < 5:
            res.append(f)
        f += timedelta(days=1)
    return res


@pytest.fixture
def svc_con_plan_parcial() -> RundownService:
    primeros = _laborales(date(2026, 11, 1), 10)
    plan_nov = PlanMes(
        diario={"P1": {f: 40.0 for f in primeros}, "P2": {f: 15.0 for f in primeros}},
        volumen={"P1": 800.0, "P2": 300.0},
        tiene_detalle_diario=True,
    )
    plan_dic = PlanMes(diario={}, volumen={"P1": 700.0, "P2": 330.0}, tiene_detalle_diario=False)
    parametros = [
        _param(1, "MAT1", date(2026, 10, 31), 3000.0, 9000.0, [{"id_producto": "P1", "factor_uso": 2.0}], 1.5, 0.05),
        _param(2, "MAT2", date(2026, 10, 31), 400.0, 1200.0,
               [{"id_producto": "P1", "factor_uso": 1.0}, {"id_producto": "P2", "factor_uso": 0.5}], 0.3, 0.0),
    ]
    repo = RepoFalso(
        parametros=parametros,
        planes={(2026, 11): plan_nov, (2026, 12): plan_dic},
        meses=[_mes(2026, 11, True), _mes(2026, 12, False)],
        overrides={date(2026, 12, 8): (False, "Feriado")},
        ajustes={(1, date(2026, 11, 28), "planta"): 500.0},
        transitos=[
            _transito(1, "MAT1", date(2026, 11, 20), "Maritimo", 1000.0),
            _transito(2, "MAT2", date(2026, 11, 10), "Local", 50.0, destino="planta"),
            _transito(3, "MAT1", date(2026, 11, 25), "AjusteScrap", 7.5),
        ],
        entregas={("MAT1", date(2026, 11, 16)): {"cantidad": 400.0, "id_pedido": 7, "id_remito": "R-1"}},
    )
    despachos = DespachoFalso({"P1": {date(2026, 11, 5): 3.0}})
    return RundownService(repository=repo, despacho_repository=despachos)


@pytest.fixture
def svc_base_2_dic() -> RundownService:
    plan_dic = PlanMes(
        diario={"P1": {date(2026, 12, d): 100.0 for d in (1, 2, 3)}},
        volumen={"P1": 2100.0},
        tiene_detalle_diario=True,
    )
    repo = RepoFalso(
        parametros=[_param(1, "MAT1", date(2026, 12, 2), 2000.0, 5000.0, [{"id_producto": "P1", "factor_uso": 1.0}], 1.0, 0.1)],
        planes={(2026, 12): plan_dic},
        meses=[_mes(2026, 12, True)],
    )
    return RundownService(repository=repo, despacho_repository=DespachoFalso())


@pytest.fixture
def svc_ajuste_viejo() -> RundownService:
    plan_dic = PlanMes(diario={}, volumen={"P1": 400.0}, tiene_detalle_diario=False)
    plan_ene = PlanMes(diario={}, volumen={"P1": 400.0}, tiene_detalle_diario=False)
    repo = RepoFalso(
        parametros=[
            _param(1, "MAT1", date(2026, 12, 31), 1000.0, 1000.0, [{"id_producto": "P1", "factor_uso": 1.0}]),
            _param(2, "MAT2", date(2026, 11, 30), 500.0, 500.0, [{"id_producto": "P1", "factor_uso": 1.0}]),
        ],
        planes={(2026, 12): plan_dic, (2027, 1): plan_ene},
        meses=[_mes(2026, 12, True), _mes(2027, 1, False)],
        ajustes={(1, date(2026, 12, 20), "total"): 200.0, (1, date(2026, 12, 20), "planta"): 200.0},
    )
    return RundownService(repository=repo, despacho_repository=DespachoFalso())


@pytest.fixture
def svc_remito_dia_3() -> RundownService:
    plan_dic = PlanMes(
        diario={"P1": {date(2026, 12, d): 100.0 for d in range(1, 6)}},
        volumen={"P1": 3100.0},
        tiene_detalle_diario=True,
    )
    repo = RepoFalso(
        parametros=[_param(1, "MAT1", date(2026, 11, 30), 1000.0, 3000.0, [{"id_producto": "P1", "factor_uso": 1.0}])],
        planes={(2026, 12): plan_dic},
        meses=[_mes(2026, 12, True)],
        overrides={date(2026, 12, d): (True, None) for d in range(1, 32)},
        entregas={("MAT1", date(2026, 12, 3)): {"cantidad": 500.0, "id_pedido": 9, "id_remito": "R-9"}},
    )
    return RundownService(repository=repo, despacho_repository=DespachoFalso())


def test_apertura_mes_siguiente_igual_cierre_mes_anterior(svc_con_plan_parcial):
    nov = svc_con_plan_parcial.get_supplier_rundown("PROV1", periodo="2026-11", alcance="total")
    dic = svc_con_plan_parcial.get_supplier_rundown("PROV1", periodo="2026-12", alcance="total")
    for i in range(len(nov.materiales)):
        assert dic.materiales[i].stock_inicial_total == nov.materiales[i].dias[-1].stock_final
        assert dic.materiales[i].stock_inicial_planta == nov.materiales[i].dias[-1].stock_planta


def test_base_dentro_del_mes_cierra_exacto(svc_base_2_dic):
    r = svc_base_2_dic.get_supplier_rundown("PROV1", periodo="2026-12", alcance="total")
    dia2 = next(c for c in r.materiales[0].dias if c.fecha == "2026-12-02")
    assert dia2.stock_final == 5000.0 and dia2.desvio_ajuste == 0.0


def test_ajuste_previo_a_base_se_ignora(svc_ajuste_viejo):
    repo = svc_ajuste_viejo._repo
    llamadas: List[Tuple[date, date]] = []
    original = repo.get_stock_ajustes

    def registrar(ids: Any, desde: date, hasta: date) -> Dict[Tuple[int, date, str], float]:
        llamadas.append((desde, hasta))
        return original(ids, desde, hasta)

    repo.get_stock_ajustes = registrar
    r = svc_ajuste_viejo.get_supplier_rundown("PROV1", periodo="2027-01", alcance="total")
    assert llamadas and llamadas[0][0] <= date(2026, 12, 20)
    assert r.materiales[0].stock_inicial_total == 1000.0


def test_cierre_ayer_planta_incluye_remitos(svc_remito_dia_3):
    m = svc_remito_dia_3.get_cierre_ayer_stocks_map(date(2026, 12, 6))
    assert m["MAT1"]["stock_planta"] == 1000.0 - 5 * 100.0 + 500.0


def _svc_con_transitos(transitos: List[RundownTransitoOut]) -> RundownService:
    plan_dic = PlanMes(diario={"P1": {date(2026, 12, 1): 100.0}}, volumen={"P1": 100.0}, tiene_detalle_diario=True)
    repo = RepoFalso(
        parametros=[_param(1, "MAT1", date(2026, 11, 30), 1000.0, 3000.0, [{"id_producto": "P1", "factor_uso": 1.0}])],
        planes={(2026, 12): plan_dic},
        meses=[_mes(2026, 12, True)],
        transitos=transitos,
    )
    return RundownService(repository=repo, despacho_repository=DespachoFalso())


def _con_factura(t: RundownTransitoOut, factura: Optional[str]) -> RundownTransitoOut:
    return t.model_copy(update={"factura_numero": factura})


def test_celda_con_dos_facturas_marca_varias_y_suma_cantidad():
    dia = date(2026, 12, 3)
    svc = _svc_con_transitos([
        _con_factura(_transito(1, "MAT1", dia, "Maritimo", 100.0), "F-1"),
        _con_factura(_transito(2, "MAT1", dia, "Maritimo", 40.0), "F-2"),
        _con_factura(_transito(3, "MAT1", dia, "Aereo", 10.0), "F-1"),
    ])
    celda = next(c for c in svc.get_supplier_rundown("PROV1", periodo="2026-12", alcance="total").materiales[0].dias if c.fecha == "2026-12-03")
    assert celda.maritimo_varias_facturas is True
    assert celda.plan_maritimo == 140.0
    assert celda.aereo_varias_facturas is False
    assert celda.local_varias_facturas is False


def test_factura_vacia_y_nula_cuentan_como_un_solo_valor():
    dia = date(2026, 12, 3)
    svc = _svc_con_transitos([
        _con_factura(_transito(1, "MAT1", dia, "Maritimo", 100.0), None),
        _con_factura(_transito(2, "MAT1", dia, "Maritimo", 40.0), " "),
    ])
    celda = next(c for c in svc.get_supplier_rundown("PROV1", periodo="2026-12", alcance="total").materiales[0].dias if c.fecha == "2026-12-03")
    assert celda.maritimo_varias_facturas is False
    assert celda.plan_maritimo == 140.0


def test_clave_busqueda_factura_prefiere_el_origen():
    assert clave_busqueda_factura("NUEVA", "VIEJA") == "VIEJA"
    assert clave_busqueda_factura("NUEVA", "") == ""
    assert clave_busqueda_factura(" NUEVA ", None) == "NUEVA"
    assert clave_busqueda_factura(None, None) == ""


def test_cantidad_en_destino_suma_solo_con_mismo_estado():
    fila = ("planificado", 40.0, "Maritimo")
    assert cantidad_en_destino(100.0, fila, "planificado", True) == 140.0
    assert cantidad_en_destino(100.0, fila, "confirmado", True) == 100.0
    assert cantidad_en_destino(100.0, fila, "planificado", False) == 100.0
    assert cantidad_en_destino(100.0, None, "planificado", True) == 100.0


def test_cierre_del_dia_es_el_de_la_fecha_pedida(svc_remito_dia_3):
    m = svc_remito_dia_3.get_cierre_stocks_map(date(2026, 12, 4))
    assert m["MAT1"]["stock_planta"] == 1000.0 - 4 * 100.0 + 500.0
    assert svc_remito_dia_3.get_planta_cierre_map(date(2026, 12, 4)) == {"MAT1": 1100.0}
