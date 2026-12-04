from datetime import date
from typing import Any, Dict, List, Optional

from app.schemas.conteo import ConteoCreateRequest, MaterialConteoItemInput
from app.services.conteo_service import ConteoService


class RundownFalso:
    def __init__(self) -> None:
        self.fechas: List[date] = []

    def get_planta_cierre_map(self, fecha: date) -> Dict[str, float]:
        self.fechas.append(fecha)
        return {"MAT1": 1100.0}


class RepoConteoFalso:
    def __init__(self) -> None:
        self.recibido: Dict[str, Any] = {}

    def search_materiales_para_conteo(self, **kwargs: Any) -> List[Dict[str, Any]]:
        return [{"id_material": "MAT1", "nombre": "M", "unidad": "UN", "stock_teorico": 0.0}]

    def crear_conteo_con_sincronizacion(
        self, target_date: date, items: List[Dict[str, Any]], id_usuario: Optional[int], observacion: Optional[str]
    ) -> Dict[str, Any]:
        self.recibido = {"target_date": target_date, "items": items}
        return {
            "id_conteo": 1, "tipo": "planta", "id_usuario": 7, "nombre_usuario": None, "estado": "finalizado",
            "fecha_impacto": target_date, "fecha_inicio": target_date, "fecha_finalizacion": target_date,
            "observacion": observacion, "total_items": 0, "items": [],
        }


def test_conteo_compara_contra_cierre_de_la_fecha_marcada() -> None:
    rs, repo = RundownFalso(), RepoConteoFalso()
    svc = ConteoService(repo=repo, rundown_service=rs)
    svc.crear_conteo(
        ConteoCreateRequest(fecha_impacto=date(2026, 12, 4), items=[MaterialConteoItemInput(id_material="MAT1", stock_contado=1000.0)])
    )
    assert rs.fechas == [date(2026, 12, 4)]
    assert repo.recibido["target_date"] == date(2026, 12, 4)
    assert repo.recibido["items"][0]["stock_teorico"] == 1100.0


def test_busqueda_muestra_teorico_del_cierre_de_la_fecha_marcada() -> None:
    rs = RundownFalso()
    items = ConteoService(repo=RepoConteoFalso(), rundown_service=rs).search_materiales(target_date=date(2026, 12, 4))
    assert rs.fechas == [date(2026, 12, 4)]
    assert items[0].stock_teorico == 1100.0
