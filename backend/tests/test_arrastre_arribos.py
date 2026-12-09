from datetime import date
from typing import Any, List, Optional, Tuple

import pytest

from app.repositories.rundown_repository import (
    FilaArribo,
    RundownRepository,
    efecto_stock_filas,
    filas_tras_arrastre,
    planificar_arrastre,
)

ORIGEN = date(2026, 12, 7)
DESTINO = date(2026, 12, 9)


def _fila(id_fila: int, fecha: date, estado: str, cantidad: float, via: str = "Maritimo") -> FilaArribo:
    return FilaArribo(id=id_fila, fecha=fecha, tipo_via=via, estado=estado, cantidad=cantidad)


def _arrastrar(origen: List[FilaArribo], destino: List[FilaArribo]) -> Tuple[List[FilaArribo], float]:
    movimiento = planificar_arrastre(origen, destino)
    resultado = filas_tras_arrastre(origen, destino, movimiento, DESTINO)
    return resultado, efecto_stock_filas(resultado) - efecto_stock_filas([*origen, *destino])


def test_confirmado_a_dia_vacio_se_mueve_confirmado_sin_tocar_stock():
    resultado, delta = _arrastrar([_fila(1, ORIGEN, "confirmado", 100.0)], [])
    assert resultado == [_fila(1, DESTINO, "confirmado", 100.0)]
    assert delta == 0.0


def test_confirmado_sobre_confirmado_de_la_misma_factura_suma():
    resultado, delta = _arrastrar([_fila(1, ORIGEN, "confirmado", 100.0)], [_fila(2, DESTINO, "confirmado", 40.0)])
    assert resultado == [_fila(2, DESTINO, "confirmado", 140.0)]
    assert delta == 0.0


def test_planificado_sobre_dia_con_solo_confirmado_no_toca_el_confirmado():
    resultado, delta = _arrastrar([_fila(1, ORIGEN, "planificado", 100.0)], [_fila(2, DESTINO, "confirmado", 40.0)])
    assert sorted(resultado, key=lambda f: f.id) == [
        _fila(1, DESTINO, "planificado", 100.0),
        _fila(2, DESTINO, "confirmado", 40.0),
    ]
    assert delta == 0.0


def test_origen_mixto_mueve_cada_fila_con_su_estado():
    origen = [_fila(1, ORIGEN, "planificado", 60.0), _fila(2, ORIGEN, "confirmado", 30.0)]
    destino = [_fila(3, DESTINO, "planificado", 10.0)]
    resultado, delta = _arrastrar(origen, destino)
    assert sorted(resultado, key=lambda f: f.id) == [
        _fila(2, DESTINO, "confirmado", 30.0),
        _fila(3, DESTINO, "planificado", 70.0),
    ]
    assert delta == 0.0


def test_vias_distintas_no_se_unen():
    resultado, delta = _arrastrar([_fila(1, ORIGEN, "confirmado", 5.0, "Aereo")], [_fila(2, DESTINO, "confirmado", 7.0)])
    assert sorted(resultado, key=lambda f: f.id) == [
        _fila(1, DESTINO, "confirmado", 5.0, "Aereo"),
        _fila(2, DESTINO, "confirmado", 7.0),
    ]
    assert delta == 0.0


class CursorFalso:
    def __init__(self, respuestas: List[List[Tuple[Any, ...]]]) -> None:
        self.respuestas = respuestas
        self.ejecutados: List[Tuple[str, Tuple[Any, ...]]] = []
        self._ultima: List[Tuple[Any, ...]] = []

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> None:
        sql_plano = " ".join(sql.split())
        self.ejecutados.append((sql_plano, params))
        self._ultima = self.respuestas.pop(0) if sql_plano.startswith("SELECT id_transito") else []

    def fetchall(self) -> List[Tuple[Any, ...]]:
        return self._ultima


class AuditoriaFalsa:
    def __init__(self) -> None:
        self.eventos: List[Tuple[str, str, str]] = []

    def registrar_evento(
        self, entidad: str, id_entidad: str, tipo_evento: str, id_usuario: Optional[int], detalle: str, cursor: Any = None
    ) -> None:
        self.eventos.append((entidad, id_entidad, tipo_evento))


def _repo() -> Tuple[RundownRepository, AuditoriaFalsa]:
    repo = RundownRepository(connection_factory=lambda: None)
    auditoria = AuditoriaFalsa()
    repo._auditoria = auditoria
    return repo, auditoria


def test_arrastre_de_confirmado_sobre_planificado_no_borra_ni_pisa_el_destino():
    repo, auditoria = _repo()
    cursor = CursorFalso([
        [(1, ORIGEN, "Maritimo", "confirmado", 100.0)],
        [(2, DESTINO, "Maritimo", "planificado", 50.0)],
    ])
    delta = repo._arrastrar_arribos(cursor, 9, "M1", ORIGEN, DESTINO, "Maritimo", "total", "F1", 3)
    escrituras = [(sql, p) for sql, p in cursor.ejecutados if not sql.startswith("SELECT")]
    assert escrituras == [("UPDATE dbo.rundown_transito_arribo SET fecha_eta = ? WHERE id_transito = ?", (DESTINO, 1))]
    assert delta == 0.0
    assert auditoria.eventos == [("arribo", "1", "modificacion")]


def test_arrastre_que_suma_borra_el_origen_y_actualiza_el_destino():
    repo, auditoria = _repo()
    cursor = CursorFalso([
        [(1, ORIGEN, "Maritimo", "confirmado", 100.0)],
        [(2, DESTINO, "Maritimo", "confirmado", 40.0)],
    ])
    delta = repo._arrastrar_arribos(cursor, 9, "M1", ORIGEN, DESTINO, "Maritimo", "total", "F1", 3)
    escrituras = [(sql, p) for sql, p in cursor.ejecutados if not sql.startswith("SELECT")]
    assert escrituras == [
        ("DELETE FROM dbo.rundown_transito_arribo WHERE id_transito = ?", (1,)),
        ("UPDATE dbo.rundown_transito_arribo SET cantidad = ? WHERE id_transito = ?", (140.0, 2)),
    ]
    assert delta == 0.0
    assert auditoria.eventos == [("arribo", "2", "modificacion"), ("arribo", "1", "eliminacion")]


def test_sin_fila_en_el_origen_falla():
    repo, _ = _repo()
    cursor = CursorFalso([[], []])
    with pytest.raises(ValueError):
        repo._arrastrar_arribos(cursor, 9, "M1", ORIGEN, DESTINO, "Maritimo", "total", "F1", 3)
