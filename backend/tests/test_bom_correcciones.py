from decimal import Decimal

from app.services.bom_parser import BomParser
from app.services.bom_service import combinar_componentes


def _explotar(directos, filas_set=(), correcciones=()):
    return BomParser.explotar(combinar_componentes(directos, filas_set, correcciones))


DIRECTOS = [
    ("PROD", "SUB", Decimal("2"), "UN"),
    ("PROD", "TORNILLO", Decimal("4"), "UN"),
    ("SUB", "CHAPA", Decimal("1.5"), "KG"),
]


def test_sin_correcciones_respeta_sap():
    explosion = _explotar(DIRECTOS)
    assert explosion["PROD"]["CHAPA"] == (Decimal("3.0"), "KG")
    assert explosion["PROD"]["TORNILLO"][0] == Decimal("4")


def test_correccion_de_uso_pisa_la_cantidad_de_sap():
    explosion = _explotar(DIRECTOS, correcciones=[("SUB", "CHAPA", Decimal("2"), "KG", False)])
    assert explosion["PROD"]["CHAPA"][0] == Decimal("4")


def test_baja_quita_el_componente_en_todos_los_niveles():
    explosion = _explotar(DIRECTOS, correcciones=[("SUB", "CHAPA", Decimal("0"), "KG", True)])
    assert "CHAPA" not in explosion["PROD"]
    assert "SUB" not in explosion
    assert explosion["PROD"]["SUB"][0] == Decimal("2")


def test_reemplazo_de_pn_es_baja_mas_alta():
    explosion = _explotar(
        DIRECTOS,
        correcciones=[
            ("PROD", "TORNILLO", Decimal("0"), "UN", True),
            ("PROD", "TORNILLO-B", Decimal("4"), "UN", False),
        ],
    )
    assert "TORNILLO" not in explosion["PROD"]
    assert explosion["PROD"]["TORNILLO-B"][0] == Decimal("4")


def test_baja_sobre_componente_de_set():
    filas_set = [("SET1", "PROD", Decimal("1"), "UN"), ("SET1", "OTRO", Decimal("1"), "UN")]
    explosion = _explotar(DIRECTOS, filas_set, [("SET1", "OTRO", Decimal("0"), "UN", True)])
    assert "OTRO" not in explosion["SET1"]
    assert explosion["SET1"]["CHAPA"][0] == Decimal("3.0")


def test_baja_de_linea_inexistente_no_rompe():
    explosion = _explotar(DIRECTOS, correcciones=[("NADA", "X", Decimal("0"), "UN", True)])
    assert "NADA" not in explosion


def test_upsert_acepta_cantidad_cero_como_baja():
    from app.schemas.bom import BomExtensionUpsert

    assert BomExtensionUpsert(id_padre="prod", id_hijo="tornillo", cantidad=0).cantidad == 0
