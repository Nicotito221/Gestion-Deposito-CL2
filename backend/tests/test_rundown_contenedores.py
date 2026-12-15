from datetime import date

from app.schemas.rundown import RundownTransitoOut
from app.services.rundown_contexto import ArriboContenedor, combinar_arribos_contenedores

DESDE = date(2026, 12, 1)
HASTA = date(2026, 12, 31)


def _transito(factura: str, eta: str, cantidad: float, destino: str = "total") -> RundownTransitoOut:
    return RundownTransitoOut(
        id_transito=1, id_proveedor=2, id_material="MAT-1", fecha_eta=eta, tipo_via="Maritimo",
        factura_numero=factura, cantidad=cantidad, destino=destino,
    )


def test_contenedor_planificado_reemplaza_su_parte_del_transito_de_la_factura():
    arribos = [ArriboContenedor("MAT-1", date(2026, 12, 22), "INV-1", "THAU1", 60.0)]
    res = combinar_arribos_contenedores([_transito("INV-1", "2026-12-17", 100.0)], arribos, {"MAT-1": 2}, DESDE, HASTA)

    por_fecha = {(t.fecha_eta, t.factura_numero): t for t in res}
    assert por_fecha[("2026-12-17", "INV-1")].cantidad == 40.0
    plan = por_fecha[("2026-12-22", "INV-1")]
    assert plan.cantidad == 60.0
    assert plan.tipo_via == "Maritimo"
    assert plan.estado == "confirmado"
    assert "THAU1" in (plan.observacion or "")


def test_factura_completamente_planificada_no_deja_transito_y_no_duplica():
    arribos = [
        ArriboContenedor("MAT-1", date(2026, 12, 21), "INV-1", "THAU1", 70.0),
        ArriboContenedor("MAT-1", date(2026, 12, 22), "INV-1", "THAU2", 50.0),
    ]
    res = combinar_arribos_contenedores([_transito("INV-1", "2026-12-17", 100.0)], arribos, {"MAT-1": 2}, DESDE, HASTA)

    assert sum(t.cantidad for t in res) == 120.0
    assert all(t.fecha_eta != "2026-12-17" for t in res)


def test_contenedor_sin_transito_previo_se_agrega():
    arribos = [ArriboContenedor("MAT-1", date(2026, 12, 23), None, "THAU3", 30.0)]
    res = combinar_arribos_contenedores([], arribos, {"MAT-1": 2}, DESDE, HASTA)

    assert [(t.fecha_eta, t.cantidad, t.id_proveedor) for t in res] == [("2026-12-23", 30.0, 2)]


def test_contenedor_fuera_del_rango_descuenta_pero_no_se_muestra():
    arribos = [ArriboContenedor("MAT-1", date(2027, 1, 5), "INV-1", "THAU4", 100.0)]
    res = combinar_arribos_contenedores([_transito("INV-1", "2026-12-17", 100.0)], arribos, {"MAT-1": 2}, DESDE, HASTA)

    assert res == []


def test_envio_a_planta_y_material_de_otro_proveedor_no_se_tocan():
    envio = _transito("INV-1", "2026-12-17", 100.0, destino="planta")
    arribos = [
        ArriboContenedor("MAT-1", date(2026, 12, 22), "INV-1", "THAU1", 60.0),
        ArriboContenedor("MAT-9", date(2026, 12, 22), "INV-1", "THAU1", 10.0),
    ]
    res = combinar_arribos_contenedores([envio], arribos, {"MAT-1": 2}, DESDE, HASTA)

    assert envio in res
    assert {t.id_material for t in res} == {"MAT-1"}
