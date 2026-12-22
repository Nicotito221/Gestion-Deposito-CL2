import io
from datetime import date
from typing import Any, Dict, List, Optional

import openpyxl
import pytest

from app.services.pedidos_proveedor_service import (
    PedidosProveedorService,
    generar_excel_pedidos,
    nombre_hoja,
)

ENCABEZADOS = ["Nº Parte", "Descripción", "Fecha llegada", "Cantidad", "Unidad", "PO", "Observación"]


def _fila(prov: str, mat: str, fecha: date, cant: float, po: Optional[str] = None) -> Dict[str, Any]:
    return {
        "codigo_proveedor": prov,
        "nombre_proveedor": f"Proveedor {prov}",
        "id_material": mat,
        "descripcion": f"Desc {mat}",
        "fecha": fecha,
        "cantidad": cant,
        "unidad": "UN",
        "po_numero": po,
        "observacion": None,
    }


class RepoFalso:
    def __init__(self, filas: List[Dict[str, Any]]) -> None:
        self.filas = filas
        self.desde: Optional[date] = None

    def get_pedidos_planificados(self, desde: date, codigo_proveedor: Optional[str], id_seccion: Optional[int]) -> List[Dict[str, Any]]:
        self.desde = desde
        return self.filas


def test_nombre_hoja_sanea_trunca_y_desambigua():
    assert nombre_hoja("A/B:C*", set()) == "A_B_C_"
    usados: set = set()
    largo = "X" * 40
    primero = nombre_hoja(largo, usados)
    segundo = nombre_hoja(largo, usados)
    assert len(primero) <= 31 and len(segundo) <= 31
    assert segundo.endswith(" (2)") and primero != segundo


def test_excel_una_hoja_por_proveedor_con_filas_y_totales():
    filas = [
        _fila("P1", "MAT-1", date(2026, 12, 28), 800, po="PO-1099"),
        _fila("P1", "MAT-1", date(2027, 1, 5), 1200),
        _fila("P2", "MAT-2", date(2026, 12, 15), 50),
    ]
    wb = openpyxl.load_workbook(io.BytesIO(generar_excel_pedidos(filas, date(2026, 12, 1))))
    assert len(wb.sheetnames) == 2
    ws = wb[wb.sheetnames[0]]
    valores = [[c for c in fila] for fila in ws.iter_rows(values_only=True)]
    assert any(isinstance(v, str) and "Pedidos desde el 01/12/2026" in v for fila in valores for v in fila)
    i_enc = next(i for i, f in enumerate(valores) if list(f[: len(ENCABEZADOS)]) == ENCABEZADOS)
    assert all(v is None for v in valores[i_enc][len(ENCABEZADOS):])
    datos = [f for f in valores[i_enc + 1:] if f[0] == "MAT-1"]
    assert [(f[3], f[5]) for f in datos] == [(800, "PO-1099"), (1200, None)]
    total = next(f for f in valores if f[0] == "Total MAT-1")
    assert total[3] == 2000


def test_cantidad_entera_sin_separador_decimal_y_decimal_con_decimales():
    filas = [_fila("P1", "MAT-1", date(2026, 12, 28), 800), _fila("P1", "MAT-2", date(2026, 12, 29), 75.5)]
    ws = openpyxl.load_workbook(io.BytesIO(generar_excel_pedidos(filas, date(2026, 12, 1)))).active
    formatos = {ws.cell(row=r, column=1).value: ws.cell(row=r, column=4).number_format for r in range(5, ws.max_row + 1)}
    assert formatos["MAT-1"] == "#,##0"
    assert formatos["MAT-2"] == "#,##0.00"
    assert formatos["Total MAT-1"] == "#,##0"


def test_exportar_sin_filas_lanza_value_error_y_usa_el_mes_en_firme():
    with pytest.raises(ValueError):
        PedidosProveedorService(RepoFalso([])).exportar("PROV1", None, hoy=date(2026, 12, 21))
    repo = RepoFalso([_fila("PROV1", "MAT-1", date(2026, 12, 28), 10)])
    contenido, nombre = PedidosProveedorService(repo).exportar("PROV1", None, hoy=date(2026, 12, 21))
    assert repo.desde == date(2026, 12, 1)
    assert nombre == "Pedidos_PROV1_desde_202612.xlsx"
    assert contenido[:2] == b"PK"
