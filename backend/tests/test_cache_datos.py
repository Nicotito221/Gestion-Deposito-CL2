import datetime

import pytest

import app.services.rundown_service as rs
from app.core import cache_datos
from app.core.cache_datos import marcar_cambio_datos, pedido_modifica_datos
from tests.test_contenedores_cupos import RepoFalso, _rundown_que_cuenta, _servicio


@pytest.mark.parametrize(
    "metodo,ruta,estado,esperado",
    [
        ("POST", "/api/stock/ajuste", 200, True),
        ("PUT", "/api/rundown/parametros/3", 204, True),
        ("DELETE", "/api/pedidos/5", 200, True),
        ("PATCH", "/api/conteo/2", 200, True),
        ("POST", "/api/stock/ajuste", 400, False),
        ("GET", "/api/stock", 200, False),
        ("POST", "/api/contenedores/simular", 200, False),
        ("POST", "/api/contenedores/sugerir", 200, False),
        ("POST", "/api/auth/login", 200, False),
    ],
)
def test_que_pedidos_cuentan_como_cambio_de_datos(metodo, ruta, estado, esperado):
    assert pedido_modifica_datos(metodo, ruta, estado) is esperado


def test_un_cambio_de_datos_obliga_a_recalcular_el_rundown(monkeypatch):
    llamadas = []
    monkeypatch.setattr(rs, "RundownService", _rundown_que_cuenta(llamadas))
    servicio = _servicio(RepoFalso([], [], []))
    semana = [datetime.date(2033, 3, d) for d in range(7, 12)]

    servicio._rundown_por_dia(semana, {"MAT-1"})
    servicio._rundown_por_dia(semana, {"MAT-1"})
    marcar_cambio_datos()
    servicio._rundown_por_dia(semana, {"MAT-1"})

    assert len(llamadas) == 2


def test_un_cambio_de_datos_descarta_los_datos_cacheados():
    servicio = _servicio(RepoFalso([], [], []))
    cargas = []

    def cargar():
        cargas.append(1)
        return len(cargas)

    assert servicio._cacheado(("x",), cargar) == 1
    assert servicio._cacheado(("x",), cargar) == 1
    marcar_cambio_datos()
    assert servicio._cacheado(("x",), cargar) == 2


def test_la_version_sube_en_cada_cambio():
    antes = cache_datos.version_datos()
    marcar_cambio_datos()
    assert cache_datos.version_datos() == antes + 1
