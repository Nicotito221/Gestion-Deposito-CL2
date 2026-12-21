import os
from datetime import date
from typing import Dict, Iterator

import pytest
from fastapi.testclient import TestClient

from app.core import config
from app.core.security import create_access_token
from app.main import app
from tests_integracion.test_escenario_ficticio import _exec, _fetch

pytestmark = pytest.mark.skipif(os.getenv("RUNDOWN_DB_PRUEBA") != "1", reason="requiere GestionDeposito_prueba")

SUBCONJUNTO = "SUB-ARM-001"


def _consumo_mes(material: str, anio: int, mes: int) -> float:
    fila = _fetch(
        "SELECT CAST(ISNULL(SUM(cantidad), 0) AS FLOAT) FROM dbo.explosion_consumo_material WHERE id_material = ? AND anio = ? AND mes = ?",
        (material, anio, mes),
    )
    return float(fila[0])


@pytest.fixture
def cliente() -> Iterator[Dict[str, object]]:
    if config.DB_NAME != "GestionDeposito_prueba":
        pytest.fail(f"DB_NAME debe ser GestionDeposito_prueba, es {config.DB_NAME}")
    if _fetch("SELECT COUNT(*) FROM dbo.bom_estructura WHERE id_padre = ?", (SUBCONJUNTO,))[0] == 0:
        pytest.skip(f"la BOM de prueba no tiene a {SUBCONJUNTO} como subconjunto")
    hijos = _fetch(
        "SELECT TOP 1 e.id_hijo, CAST(e.cantidad AS FLOAT) FROM dbo.bom_estructura e "
        "JOIN dbo.bom_version v ON v.id_version = e.id_version AND v.es_vigente = 1 WHERE e.id_padre = ? ORDER BY e.id_hijo",
        (SUBCONJUNTO,),
    )
    id_admin = int(_fetch("SELECT TOP 1 id_usuario FROM dbo.usuario WHERE rol = 'administrador' AND activo = 1 ORDER BY id_usuario")[0])
    hoy = date.today()
    _exec("DELETE FROM dbo.demanda_despacho WHERE id_producto = ? AND tipo = 'stock_seguridad'", (SUBCONJUNTO,))
    try:
        yield {
            "client": TestClient(app),
            "h": {"Authorization": f"Bearer {create_access_token({'id_usuario': id_admin})}"},
            "hijo": str(hijos[0]),
            "uso": float(hijos[1]),
            "anio": hoy.year,
            "mes": hoy.month,
        }
    finally:
        _exec("DELETE FROM dbo.demanda_despacho WHERE id_producto = ? AND tipo = 'stock_seguridad'", (SUBCONJUNTO,))
        from app.services.supply_service import recalcular_explosion_consumo
        recalcular_explosion_consumo()


def test_guardar_y_borrar_stock_de_seguridad_recalcula_la_explosion(cliente):
    c, h, hijo, uso = cliente["client"], cliente["h"], cliente["hijo"], cliente["uso"]
    anio, mes = cliente["anio"], cliente["mes"]
    from app.services.supply_service import recalcular_explosion_consumo
    recalcular_explosion_consumo()
    antes = _consumo_mes(hijo, anio, mes)

    r = c.put("/api/despachos", headers=h, json={"items": [
        {"id_producto": SUBCONJUNTO, "tipo": "stock_seguridad", "anio": anio, "mes": mes, "cantidad": 100}
    ]})
    assert r.status_code == 200, r.text
    assert _consumo_mes(hijo, anio, mes) == pytest.approx(antes + 100 * uso, abs=0.01)

    resumen = c.get("/api/suministro/resumen", headers=h)
    assert resumen.status_code == 200, resumen.text
    filas = [i for i in resumen.json()["items"] if i["status"] == "stock_seguridad" and i["part_number"] == SUBCONJUNTO]
    assert len(filas) == 1 and filas[0]["total"] == pytest.approx(100, abs=0.01)

    id_despacho = int(_fetch(
        "SELECT id_despacho FROM dbo.demanda_despacho WHERE id_producto = ? AND tipo = 'stock_seguridad'", (SUBCONJUNTO,)
    )[0])
    r = c.delete(f"/api/despachos/{id_despacho}", headers=h)
    assert r.status_code == 200, r.text
    assert _consumo_mes(hijo, anio, mes) == pytest.approx(antes, abs=0.01)


def test_correccion_de_bom_recalcula_la_explosion(cliente):
    c, h = cliente["client"], cliente["h"]
    anio, mes = cliente["anio"], cliente["mes"]
    componente = "MAT-CN-001"
    if _fetch("SELECT COUNT(*) FROM dbo.bom_extension WHERE id_padre = ? AND id_hijo = ?", (SUBCONJUNTO, componente))[0]:
        pytest.skip("ya existe esa linea en la extension de BOM de prueba")
    from app.services.supply_service import recalcular_explosion_consumo
    recalcular_explosion_consumo()
    antes = _consumo_mes(componente, anio, mes)
    subconjuntos = _consumo_mes(SUBCONJUNTO, anio, mes)
    if subconjuntos <= 0:
        pytest.skip("el subconjunto no tiene consumo en el mes en firme de prueba")

    r = c.put("/api/bom/extension", headers=h, json={"id_padre": SUBCONJUNTO, "id_hijo": componente, "cantidad": 1, "unidad": "UN"})
    assert r.status_code == 200, r.text
    try:
        assert _consumo_mes(componente, anio, mes) == pytest.approx(antes + subconjuntos, abs=0.01)
    finally:
        id_ext = int(_fetch("SELECT id_extension FROM dbo.bom_extension WHERE id_padre = ? AND id_hijo = ?", (SUBCONJUNTO, componente))[0])
        r = c.delete(f"/api/bom/extension/{id_ext}", headers=h)
        assert r.status_code == 200, r.text
    assert _consumo_mes(componente, anio, mes) == pytest.approx(antes, abs=0.01)
