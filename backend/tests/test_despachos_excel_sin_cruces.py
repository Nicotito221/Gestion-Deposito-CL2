import datetime
from typing import Any, Dict, List, Set, Tuple

import pytest

from app.services.supply_service import SupplyService
from consolidate_production import BomItem, ProductionConsolidator

DIA = datetime.date(2026, 12, 28)


class RepoFalso:
    def get_latest_demand_for_export(self) -> Tuple[str, List[Tuple[Any, ...]]]:
        return "orden.xlsx", [
            ("PX", DIA, 10, "Producto X", "PY", "1000"),
            ("PY", DIA, 100, "Producto Y", "PY", "1000"),
        ]

    def get_meses_diarios(self) -> Set[Tuple[int, int]]:
        return set()


class DespachosFalso:
    def __init__(self, mensuales: Dict[Tuple[str, int, int], float]) -> None:
        self.mensuales = mensuales

    def get_mensual_desde(self, anio: int, mes: int) -> Dict[Tuple[str, int, int], float]:
        return self.mensuales

    def get_diario(self, *args: Any, **kwargs: Any) -> Dict[str, Dict[datetime.date, float]]:
        return {p: {DIA: c} for (p, _, _), c in self.mensuales.items()}


@pytest.mark.parametrize(
    "mensuales, esperado",
    [
        ({}, {"MX": 10.0, "MY": 100.0}),
        ({("PX", 2026, 12): 5.0}, {"MX": 15.0, "MY": 100.0}),
        ({("PX", 2026, 12): 5.0, ("PY", 2026, 12): 7.0}, {"MX": 15.0, "MY": 107.0}),
        ({("PX", 2027, 1): 5.0}, {"MX": 15.0, "MY": 100.0}),
    ],
)
def test_despacho_no_cambia_el_consumo_de_otro_producto_con_su_codigo_tasa(
    monkeypatch: pytest.MonkeyPatch, mensuales: Dict[Tuple[str, int, int], float], esperado: Dict[str, float]
):
    def bom(self: ProductionConsolidator) -> None:
        for raiz, hijo in (("PX", "MX"), ("PY", "MY")):
            self.bom_items.append(BomItem(codigo_tasa=raiz, codigo_sap_padre=raiz, hijo=hijo, uso=1.0, clave=raiz + hijo))

    monkeypatch.setattr(ProductionConsolidator, "load_bom_from_db", bom)
    monkeypatch.setattr(ProductionConsolidator, "cargar_proveedores_materiales", lambda self: {})
    servicio = SupplyService(
        repository=RepoFalso(), despacho_repository=DespachosFalso(mensuales),
        explosion_repository=object(), conversion_service=object(),
    )
    consolidator, _, _ = servicio._construir_desde_db()
    _, filas = consolidator.calculate_consumption()
    assert {f[0]: f[-1] for f in filas} == esperado
