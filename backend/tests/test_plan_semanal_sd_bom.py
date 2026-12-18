from typing import Any, Dict, List

from app.services.rundown_service import filas_plan_semanal, normalizar_sd


def _fila(sd: str, cant: float = 10.0) -> Dict[str, Any]:
    return {"sd": sd, "cantidades": {"2026-12-21": cant, "2026-12-22": cant}, "total_semana": cant * 2}


def test_sd_de_la_bom_se_reconoce_aunque_no_este_en_la_seccion():
    bom: Dict[str, List[Dict[str, Any]]] = {
        "H123": [{"id_producto": "SET-A", "descripcion": "Set A", "cantidad": 1.0}]
    }
    filas, advertencias = filas_plan_semanal([_fila(" h123 ")], {}, bom)
    assert advertencias == []
    assert len(filas) == 1
    assert filas[0].sd == "H123"
    assert filas[0].id_producto == "SET-A"
    assert filas[0].mapeado is True


def test_sd_con_varios_sets_genera_una_fila_por_set_con_su_cantidad():
    bom = {
        "SD9": [
            {"id_producto": "SET-A", "descripcion": "A", "cantidad": 1.0},
            {"id_producto": "SET-B", "descripcion": "B", "cantidad": 2.0},
        ]
    }
    filas, _ = filas_plan_semanal([_fila("SD9", 5)], {}, bom)
    assert [(f.id_producto, f.cantidades["2026-12-21"], f.total_semana) for f in filas] == [
        ("SET-A", 5.0, 10.0),
        ("SET-B", 10.0, 20.0),
    ]


def test_mapeo_de_la_seccion_tiene_prioridad_sobre_la_bom():
    seccion = {"SD1": {"id_producto": "P-SEC", "descripcion": "Sec"}}
    bom = {"SD1": [{"id_producto": "SET-X", "descripcion": "X", "cantidad": 1.0}]}
    filas, _ = filas_plan_semanal([_fila("SD1")], seccion, bom)
    assert [f.id_producto for f in filas] == ["P-SEC"]


def test_sd_desconocido_queda_sin_mapear_con_advertencia():
    filas, advertencias = filas_plan_semanal([_fila("ZZZ")], {}, {})
    assert filas[0].mapeado is False
    assert filas[0].id_producto is None
    assert len(advertencias) == 1


def test_sd_numerico_leido_como_float_se_normaliza():
    assert normalizar_sd("12345.0") == "12345"
    assert normalizar_sd(" ab.0 ") == "AB.0"
