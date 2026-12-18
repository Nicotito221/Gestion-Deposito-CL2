from app.repositories.supply_repository import agrupar_sds


def test_junta_los_sd_de_cada_producto_sin_repetir_y_ordenados():
    filas = [
        ("PROD-1", " sd-20 "),
        ("PROD-1", "SD-10"),
        ("PROD-1", "SD-20"),
        ("PROD-2", "SD-30"),
        ("PROD-3", None),
        ("PROD-3", "  "),
    ]
    assert agrupar_sds(filas) == {"PROD-1": "SD-10, SD-20", "PROD-2": "SD-30"}
