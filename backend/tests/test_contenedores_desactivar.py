from typing import List, Optional, Tuple

import pytest
from pydantic import ValidationError

from app.schemas.contenedor import DesactivarContenedoresIn
from tests.test_contenedores_cupos import _servicio


class AuditoriaDetalle:
    def __init__(self) -> None:
        self.eventos: List[Tuple[str, str, str]] = []

    def registrar_evento(self, entidad: str, id_entidad: str, tipo_evento: str, id_usuario: Optional[int], detalle: str) -> None:
        self.eventos.append((entidad, tipo_evento, detalle))


class RepoActivacion:
    def __init__(self, cambiados: List[str], error: Optional[str] = None) -> None:
        self.cambiados = cambiados
        self.error = error
        self.llamadas: List[Tuple[str, List[int]]] = []

    def desactivar_contenedores(self, ids: List[int], motivo: str, detalle: Optional[str], id_usuario: Optional[int]) -> List[str]:
        self.llamadas.append(("desactivar", ids))
        if self.error:
            raise ValueError(self.error)
        return self.cambiados

    def reactivar_contenedores(self, ids: List[int]) -> List[str]:
        self.llamadas.append(("reactivar", ids))
        return self.cambiados

    def ids_contenedores_factura(self, id_factura: int) -> List[int]:
        return [10, 11] if id_factura == 5 else []


def _servicio_con(repo: RepoActivacion):
    servicio = _servicio(repo)
    auditoria = AuditoriaDetalle()
    servicio._auditoria = auditoria  # type: ignore[assignment]
    servicio._cache_datos[("x",)] = (0.0, None)
    return servicio, auditoria


def test_desactivar_audita_e_invalida_cache():
    servicio, auditoria = _servicio_con(RepoActivacion(["MSKU1"]))
    res = servicio.desactivar_contenedores([1], DesactivarContenedoresIn(motivo="YA_TRACCIONADO"), 7)
    assert res.contenedores == ["MSKU1"]
    assert auditoria.eventos == [("contenedor", "modificacion", "Desactivado (YA_TRACCIONADO): MSKU1")]
    assert servicio._cache_datos == {}


def test_desactivar_confirmado_propaga_error():
    servicio, auditoria = _servicio_con(RepoActivacion([], error="Sacalo primero con Modificar plan: MSKU1"))
    with pytest.raises(ValueError, match="Modificar plan"):
        servicio.desactivar_contenedores([1], DesactivarContenedoresIn(motivo="RETENIDO"), 7)
    assert auditoria.eventos == []


def test_reactivar_sin_cambios_no_audita():
    servicio, auditoria = _servicio_con(RepoActivacion([]))
    res = servicio.reactivar_contenedores([1], 7)
    assert res.contenedores == []
    assert "Ningún" in res.mensaje
    assert auditoria.eventos == []


def test_desactivar_factura_usa_todos_sus_contenedores():
    repo = RepoActivacion(["A", "B"])
    servicio, _ = _servicio_con(repo)
    servicio.desactivar_factura(5, DesactivarContenedoresIn(motivo="RETENIDO"), 7)
    assert repo.llamadas == [("desactivar", [10, 11])]


def test_factura_sin_contenedores_es_lookup_error():
    servicio, _ = _servicio_con(RepoActivacion([]))
    with pytest.raises(LookupError):
        servicio.reactivar_factura(99, 7)


def test_otro_exige_detalle():
    with pytest.raises(ValidationError):
        DesactivarContenedoresIn(motivo="OTRO")
    with pytest.raises(ValidationError):
        DesactivarContenedoresIn(motivo="OTRO", detalle="   ")
    assert DesactivarContenedoresIn(motivo="OTRO", detalle="Dañado").detalle == "Dañado"
