import io
import re
from datetime import date
from typing import Any, Dict, List, Optional, Protocol, Set, Tuple

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from app.core.time import get_argentina_today

ENCABEZADOS = ["Nº Parte", "Descripción", "Fecha llegada", "Cantidad", "Unidad", "PO", "Observación"]
ANCHOS = [18, 40, 14, 12, 9, 18, 40]
_INVALIDOS_HOJA = re.compile(r"[\[\]:*?/\\]")


class RepositorioPedidos(Protocol):
    def get_pedidos_planificados(
        self, desde: date, codigo_proveedor: Optional[str], id_seccion: Optional[int]
    ) -> List[Dict[str, Any]]: ...


def formato_cantidad(valor: float) -> str:
    return "#,##0" if float(valor).is_integer() else "#,##0.00"


def nombre_hoja(nombre: str, usados: Set[str]) -> str:
    base = _INVALIDOS_HOJA.sub("_", nombre).strip() or "Proveedor"
    candidato = base[:31]
    n = 2
    while candidato.lower() in usados:
        sufijo = f" ({n})"
        candidato = base[: 31 - len(sufijo)] + sufijo
        n += 1
    usados.add(candidato.lower())
    return candidato


def _escribir_hoja(ws: Any, nombre_proveedor: str, filas: List[Dict[str, Any]], desde: date) -> None:
    ws["A1"] = nombre_proveedor
    ws["A1"].font = Font(bold=True, size=14)
    ws["A2"] = f"Pedidos desde el {desde.strftime('%d/%m/%Y')} (mes en firme en adelante)"
    ws["A2"].font = Font(italic=True, color="555555")
    relleno = PatternFill("solid", fgColor="DDE4F0")
    for col, titulo in enumerate(ENCABEZADOS, start=1):
        celda = ws.cell(row=4, column=col, value=titulo)
        celda.font = Font(bold=True)
        celda.fill = relleno
        celda.alignment = Alignment(horizontal="center")
    for col, ancho in enumerate(ANCHOS, start=1):
        ws.column_dimensions[get_column_letter(col)].width = ancho

    totales: Dict[str, float] = {}
    fila_excel = 5
    for f in sorted(filas, key=lambda x: (x["fecha"], x["id_material"])):
        valores = [
            f["id_material"], f["descripcion"], f["fecha"], f["cantidad"], f["unidad"],
            f["po_numero"] or None, f["observacion"] or None,
        ]
        for col, valor in enumerate(valores, start=1):
            ws.cell(row=fila_excel, column=col, value=valor)
        ws.cell(row=fila_excel, column=3).number_format = "DD/MM/YYYY"
        ws.cell(row=fila_excel, column=4).number_format = formato_cantidad(f["cantidad"])
        totales[f["id_material"]] = totales.get(f["id_material"], 0.0) + f["cantidad"]
        fila_excel += 1

    fila_excel += 1
    ws.cell(row=fila_excel, column=1, value="Totales por material").font = Font(bold=True)
    fila_excel += 1
    for material in sorted(totales):
        cantidad = round(totales[material], 4)
        ws.cell(row=fila_excel, column=1, value=f"Total {material}").font = Font(bold=True)
        celda = ws.cell(row=fila_excel, column=4, value=cantidad)
        celda.font = Font(bold=True)
        celda.number_format = formato_cantidad(cantidad)
        fila_excel += 1
    ws.freeze_panes = "A5"


def generar_excel_pedidos(filas: List[Dict[str, Any]], desde: date) -> bytes:
    por_proveedor: Dict[str, List[Dict[str, Any]]] = {}
    nombres: Dict[str, str] = {}
    for f in filas:
        por_proveedor.setdefault(f["codigo_proveedor"], []).append(f)
        nombres[f["codigo_proveedor"]] = f["nombre_proveedor"] or f["codigo_proveedor"]

    wb = Workbook()
    wb.remove(wb.active)
    usados: Set[str] = set()
    for codigo in sorted(por_proveedor, key=lambda c: nombres[c].lower()):
        ws = wb.create_sheet(nombre_hoja(nombres[codigo], usados))
        _escribir_hoja(ws, nombres[codigo], por_proveedor[codigo], desde)

    salida = io.BytesIO()
    wb.save(salida)
    return salida.getvalue()


class PedidosProveedorService:
    def __init__(self, repo: Optional[RepositorioPedidos] = None) -> None:
        if repo is None:
            from app.repositories.rundown_repository import RundownRepository

            repo = RundownRepository()
        self._repo = repo

    def exportar(
        self, codigo_proveedor: Optional[str], id_seccion: Optional[int], hoy: Optional[date] = None
    ) -> Tuple[bytes, str]:
        hoy = hoy or get_argentina_today()
        desde = date(hoy.year, hoy.month, 1)
        filas = self._repo.get_pedidos_planificados(desde, codigo_proveedor, id_seccion)
        if not filas:
            raise ValueError(f"No hay pedidos planificados desde el {desde.strftime('%d/%m/%Y')}")
        nombre = f"Pedidos_{codigo_proveedor or 'TODOS'}_desde_{desde.strftime('%Y%m')}.xlsx"
        return generar_excel_pedidos(filas, desde), nombre
