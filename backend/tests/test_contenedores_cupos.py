import datetime
from typing import Callable, List, Optional, Tuple

import pytest

import app.services.rundown_service as rs
from app.schemas.contenedor import ReglaTraccionOrigen, UsoMensualOrigen
from app.services.contenedor_parser import es_excel
from app.services.contenedor_service import ContenedorService

Detalle = Tuple[datetime.date, int, Optional[str]]
Validador = Callable[[List[Detalle], List[ReglaTraccionOrigen], List[UsoMensualOrigen]], None]

LUNES = datetime.date(2033, 3, 14)


class RepoFalso:
    def __init__(self, detalles: List[Detalle], reglas: List[ReglaTraccionOrigen], uso: List[UsoMensualOrigen]) -> None:
        self.detalles = detalles
        self.reglas = reglas
        self.uso = uso
        self.confirmado = False
        self.rango: Optional[Tuple[datetime.date, datetime.date]] = None

    def get_cabecera_plan(self, id_plan: int) -> Optional[Tuple[int, int, datetime.date]]:
        return (2033, 11, LUNES) if id_plan == 1 else None

    def get_detalles_plan(self, id_plan: int) -> List[Tuple[int, str, datetime.date]]:
        return []

    def get_disponibilidad_contenedores(self, ids: List[int]) -> dict:
        return {}

    def confirm_plan_semanal(
        self, id_plan: int, id_usuario: int, rango_uso: Tuple[datetime.date, datetime.date], validar_cupos: Validador
    ) -> bool:
        self.rango = rango_uso
        validar_cupos(self.detalles, self.reglas, self.uso)
        self.confirmado = True
        return True


class CalendarioFalso:
    def get_calendario_overrides(self, desde: datetime.date, hasta: datetime.date) -> dict:
        return {}


class AuditoriaFalsa:
    def __init__(self) -> None:
        self.eventos: List[Tuple[str, str]] = []

    def registrar_evento(self, entidad: str, id_entidad: str, tipo_evento: str, id_usuario: Optional[int], detalle: str) -> None:
        self.eventos.append((entidad, tipo_evento))


def _servicio(repo: object) -> ContenedorService:
    return ContenedorService(
        repository=repo,  # type: ignore[arg-type]
        calendario=CalendarioFalso(),  # type: ignore[arg-type]
        stock=object(),  # type: ignore[arg-type]
        auditoria=AuditoriaFalsa(),  # type: ignore[arg-type]
    )


def _semana_th(cantidad_por_dia: int) -> List[Detalle]:
    return [
        (LUNES + datetime.timedelta(days=d), orden, "TH")
        for d in range(5)
        for orden in range(1, cantidad_por_dia + 1)
    ]


def test_confirmar_rechaza_si_supera_el_tope_mensual_con_otras_semanas_confirmadas():
    repo = RepoFalso(
        _semana_th(2),
        [ReglaTraccionOrigen(origen="TH", periodo="MENSUAL", cantidad_max=20)],
        [UsoMensualOrigen(origen="TH", anio=2033, mes=3, cantidad=12)],
    )
    with pytest.raises(ValueError, match="tope mensual de 20"):
        _servicio(repo).confirmar_plan_semanal(1, 7)
    assert not repo.confirmado


def test_confirmar_acepta_si_queda_dentro_del_tope():
    repo = RepoFalso(
        _semana_th(1),
        [ReglaTraccionOrigen(origen="TH", periodo="MENSUAL", cantidad_max=20)],
        [UsoMensualOrigen(origen="TH", anio=2033, mes=3, cantidad=12)],
    )
    assert _servicio(repo).confirmar_plan_semanal(1, 7)
    assert repo.confirmado
    assert repo.rango == (datetime.date(2033, 3, 1), datetime.date(2033, 3, 31))


def test_confirmar_aplica_un_tope_diario_bajado_despues_de_guardar():
    repo = RepoFalso(_semana_th(3), [ReglaTraccionOrigen(origen="TH", periodo="DIARIO", cantidad_max=2)], [])
    with pytest.raises(ValueError, match="tope diario de 2"):
        _servicio(repo).confirmar_plan_semanal(1, 7)


def test_confirmar_plan_inexistente_devuelve_falso():
    repo = RepoFalso([], [], [])
    assert _servicio(repo).confirmar_plan_semanal(99, 7) is False
    assert not repo.confirmado


@pytest.mark.parametrize("nombre", ["plan.xls", "PLAN.XLS"])
def test_xls_viejo_se_rechaza_con_mensaje_claro(nombre: str):
    with pytest.raises(ValueError, match="xlsx"):
        es_excel(nombre)


@pytest.mark.parametrize("nombre,esperado", [("plan.xlsx", True), ("plan.xlsm", True), ("plan.csv", False)])
def test_formatos_aceptados(nombre: str, esperado: bool):
    assert es_excel(nombre) is esperado


class _Celda:
    def __init__(self, fecha: datetime.date, final: float, uso: float) -> None:
        self.fecha = fecha.strftime("%Y-%m-%d")
        self.stock_final = final
        self.stock_planta = final / 2
        self.stock_cl2 = 0.0
        self.uso = uso


class _Material:
    def __init__(self, id_material: str, dias: list, stock_inicial: float = 0.0) -> None:
        self.id_material = id_material
        self.dias = dias
        self.stock_inicial = stock_inicial


def test_cada_dia_toma_el_cierre_total_del_rundown_y_guarda_el_resultado(monkeypatch):
    domingo = LUNES - datetime.timedelta(days=1)
    martes = LUNES + datetime.timedelta(days=1)
    llamadas: List[str] = []

    class RundownFalso:
        def get_supplier_rundown(
            self, identifier: str, alcance: str, periodo: str, materiales: set, incluir_contenedores: bool = True
        ) -> object:
            assert not incluir_contenedores
            llamadas.append(periodo)
            dias = [_Celda(domingo, 100, 0), _Celda(LUNES, 90, 10), _Celda(martes, 140, 5)]
            return type("Reporte", (), {"materiales": [_Material("MAT-1", dias)]})()

    monkeypatch.setattr(rs, "RundownService", RundownFalso)
    servicio = _servicio(RepoFalso([], [], []))
    fechas = [domingo, LUNES, martes]

    esperado = {"MAT-1": {domingo: (100, 0), LUNES: (90, 10), martes: (140, 5)}}
    assert servicio._rundown_por_dia(fechas, {"MAT-1"}) == esperado
    assert servicio._rundown_por_dia(fechas, {"MAT-1"}) == esperado
    assert llamadas == ["2033-03"]
    assert servicio._rundown_por_dia(fechas, set()) == {}


def test_semana_que_arranca_el_primero_toma_la_apertura_del_mes(monkeypatch):
    lunes = datetime.date(2033, 8, 1)
    domingo = lunes - datetime.timedelta(days=1)

    class RundownFalso:
        def get_supplier_rundown(
            self, identifier: str, alcance: str, periodo: str, materiales: set, incluir_contenedores: bool = True
        ) -> object:
            if periodo == "2033-07":
                return type("Reporte", (), {"materiales": []})()
            return type("Reporte", (), {"materiales": [_Material("MAT-1", [_Celda(lunes, 70, 30)], stock_inicial=100)]})()

    monkeypatch.setattr(rs, "RundownService", RundownFalso)
    servicio = _servicio(RepoFalso([], [], []))

    resultado = servicio._rundown_por_dia([domingo, lunes], {"MAT-1"})
    assert resultado == {"MAT-1": {domingo: (100, 0), lunes: (70, 30)}}


def _rundown_que_cuenta(llamadas: List[Tuple[str, frozenset]]):
    class RundownFalso:
        def get_supplier_rundown(
            self, identifier: str, alcance: str, periodo: str, materiales: set, incluir_contenedores: bool = True
        ) -> object:
            llamadas.append((periodo, frozenset(materiales)))
            anio, mes = int(periodo[:4]), int(periodo[5:7])
            dias = [_Celda(datetime.date(anio, mes, d), 100 - d, 1) for d in range(1, 29)]
            return type("Reporte", (), {"materiales": [_Material(m, dias, 100) for m in materiales]})()

    return RundownFalso


def test_semanas_del_mismo_mes_calculan_el_rundown_una_sola_vez(monkeypatch):
    llamadas: List[Tuple[str, frozenset]] = []
    monkeypatch.setattr(rs, "RundownService", _rundown_que_cuenta(llamadas))
    servicio = _servicio(RepoFalso([], [], []))
    semana1 = [datetime.date(2033, 3, d) for d in range(7, 12)]
    semana2 = [datetime.date(2033, 3, d) for d in range(14, 19)]

    primera = servicio._rundown_por_dia(semana1, {"MAT-1"})
    segunda = servicio._rundown_por_dia(semana2, {"MAT-1"})

    assert llamadas == [("2033-03", frozenset({"MAT-1"}))]
    assert primera["MAT-1"][datetime.date(2033, 3, 7)] == (93, 1)
    assert segunda["MAT-1"][datetime.date(2033, 3, 14)] == (86, 1)
    assert set(segunda["MAT-1"]) == set(semana2)


def test_el_cache_del_mes_sirve_para_menos_materiales_y_suma_los_nuevos(monkeypatch):
    llamadas: List[Tuple[str, frozenset]] = []
    monkeypatch.setattr(rs, "RundownService", _rundown_que_cuenta(llamadas))
    servicio = _servicio(RepoFalso([], [], []))
    semana = [datetime.date(2033, 3, d) for d in range(7, 12)]

    servicio._rundown_por_dia(semana, {"MAT-1", "MAT-2"})
    solo_uno = servicio._rundown_por_dia(semana, {"MAT-1"})
    servicio._rundown_por_dia(semana, {"MAT-1", "MAT-3"})

    assert set(solo_uno) == {"MAT-1"}
    assert llamadas == [
        ("2033-03", frozenset({"MAT-1", "MAT-2"})),
        ("2033-03", frozenset({"MAT-1", "MAT-2", "MAT-3"})),
    ]


def test_precalentar_calcula_una_vez_cada_mes_desde_el_actual(monkeypatch):
    import app.services.contenedor_service as cs

    servicio = _servicio(RepoFalso([], [], []))
    monkeypatch.setattr(cs, "get_argentina_today", lambda: datetime.date(2033, 3, 20))
    servicio._calendario = type(
        "Cal", (), {"get_meses_disponibles": lambda self: [{"periodo": p} for p in ("2033-02", "2033-04", "2033-05")]}
    )()
    monkeypatch.setattr(servicio, "_materiales_importacion", lambda origen: ({"MAT-1", "MAT-2"}, {}))
    pedidos: List[Tuple[str, frozenset]] = []
    monkeypatch.setattr(servicio, "_rundown_mes", lambda periodo, mats: pedidos.append((periodo, mats)))

    servicio.precalentar_horizonte()

    todos = frozenset({"MAT-1", "MAT-2"})
    assert pedidos == [("2033-03", todos), ("2033-04", todos), ("2033-05", todos)]
