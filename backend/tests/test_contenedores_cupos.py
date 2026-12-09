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

    def confirm_plan_semanal(
        self, id_plan: int, id_usuario: int, rango_uso: Tuple[datetime.date, datetime.date], validar_cupos: Validador
    ) -> bool:
        self.rango = rango_uso
        validar_cupos(self.detalles, self.reglas, self.uso)
        self.confirmado = True
        return True


def _servicio(repo: RepoFalso) -> ContenedorService:
    return ContenedorService(repository=repo)  # type: ignore[arg-type]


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


def test_stock_de_partida_es_el_cierre_total_del_rundown_del_dia_anterior(monkeypatch):
    llamadas: List[Tuple[datetime.date, set]] = []

    class RundownFalso:
        def get_cierre_stocks_map(self, fecha: datetime.date, materiales: set) -> dict:
            llamadas.append((fecha, set(materiales)))
            return {"MAT-1": {"stock_planta": 40.0, "stock_cl2": 60.0, "stock_total": 100.0}}

    monkeypatch.setattr(rs, "RundownService", RundownFalso)
    servicio = ContenedorService(repository=RepoFalso([], [], []))  # type: ignore[arg-type]
    domingo = LUNES - datetime.timedelta(days=1)

    assert servicio._stock_total_cierre(domingo, {"MAT-1"}) == {"MAT-1": 100}
    assert servicio._stock_total_cierre(domingo, {"MAT-1"}) == {"MAT-1": 100}
    assert llamadas == [(domingo, {"MAT-1"})]
    assert servicio._stock_total_cierre(domingo, set()) == {}
