import csv
import datetime
from decimal import Decimal
import io
import re
from typing import Any, Dict, List, Optional, Tuple
import openpyxl

from app.core.codigos import normalizar_codigo
from app.core.time import get_argentina_today
from app.schemas.contenedor import estado_sin_arribo

_FILAS_MUESTRA_COLUMNAS = 500


_CONTAINER_CODE_RE = re.compile(r"^[A-Z]{4}\d{6,7}$")


def _parse_qty(val: Any) -> Optional[Decimal]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float, Decimal)):
        return Decimal(str(val))
    s = re.sub(r"\s+", "", _clean_cell_str(val))
    if not s:
        return None
    has_dot = "." in s
    has_comma = "," in s
    if has_dot and has_comma:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif has_dot or has_comma:
        sep = "." if has_dot else ","
        partes = s.split(sep)
        if len(partes) > 2 or (len(partes) == 2 and len(partes[1]) == 3 and partes[0].lstrip("-").isdigit() and partes[0].lstrip("-") != "0"):
            s = s.replace(sep, "")
        else:
            s = s.replace(",", ".")
    try:
        return Decimal(s)
    except Exception:
        return None


def _codigo_contenedor(val: Any) -> str:
    codigo = normalizar_codigo(_clean_cell_str(val))
    return codigo if _CONTAINER_CODE_RE.match(codigo) else ""


def es_excel(filename: str) -> bool:
    nombre = filename.lower()
    if nombre.endswith(".xls"):
        raise ValueError("El formato .xls no es compatible. Guardá el archivo como .xlsx (Excel moderno) y volvé a cargarlo.")
    return nombre.endswith((".xlsx", ".xlsm"))


def _abrir_libro(file_content: bytes) -> Any:
    return openpyxl.load_workbook(io.BytesIO(file_content), read_only=True, data_only=True)


def _filas_hoja(sheet: Any) -> List[Tuple[Any, ...]]:
    sheet.reset_dimensions()
    return [tuple(r) for r in sheet.iter_rows(values_only=True)]


def _filas_csv(file_content: bytes) -> List[List[str]]:
    text = file_content.decode("utf-8-sig", errors="replace")
    lineas = text.splitlines()
    if not lineas:
        return []
    delimiter = ";" if ";" in lineas[0] else ","
    return list(csv.reader(io.StringIO(text), delimiter=delimiter))


def get_excel_sheet_names(file_content: bytes) -> List[str]:
    wb = _abrir_libro(file_content)
    try:
        return wb.sheetnames
    finally:
        wb.close()


def _clean_cell_str(val: Any) -> str:
    if val is None:
        return ""
    s = str(val).strip()
    if s.upper() in ("NAN", "NONE", "NULL", "#N/A", "#VALUE!", "#REF!"):
        return ""
    return s


def _parse_flexible_date(val: Any) -> Optional[datetime.date]:
    if val is None:
        return None
    if isinstance(val, datetime.datetime):
        return val.date() if val.year > 1920 else None
    if isinstance(val, datetime.date):
        return val if val.year > 1920 else None

    if isinstance(val, (int, float)) and not isinstance(val, bool):
        if 20000 <= val <= 80000:
            try:
                return datetime.date(1899, 12, 30) + datetime.timedelta(days=int(val))
            except Exception:
                pass

    s = _clean_cell_str(val)
    if not s:
        return None

    if s.isdigit():
        num_val = int(s)
        if 20000 <= num_val <= 80000:
            try:
                return datetime.date(1899, 12, 30) + datetime.timedelta(days=num_val)
            except Exception:
                pass

    m_dmy = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", s)
    if m_dmy:
        d, m, y = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        if y < 100:
            y += 2000
        if 1920 < y < 2100 and 1 <= m <= 12 and 1 <= d <= 31:
            try:
                return datetime.date(y, m, d)
            except ValueError:
                pass

    m_ymd = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m_ymd:
        y, m, d = int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3))
        if 1920 < y < 2100 and 1 <= m <= 12 and 1 <= d <= 31:
            try:
                return datetime.date(y, m, d)
            except ValueError:
                pass

    return None


def parse_conversion_file(
    file_content: bytes,
    filename: str,
    default_origen: Optional[str] = None,
) -> List[Dict[str, Any]]:
    if es_excel(filename):
        wb = _abrir_libro(file_content)
        try:
            raw_rows: List[Any] = _filas_hoja(wb.active)
        finally:
            wb.close()
    else:
        raw_rows = _filas_csv(file_content)

    por_pn: Dict[str, Dict[str, Any]] = {}
    for row in raw_rows[1:]:
        if not row or not any(row):
            continue
        pn_raw = _clean_cell_str(row[0])
        if not pn_raw or pn_raw.lower() in ("pn", "part number"):
            continue
        id_mat_raw = _clean_cell_str(row[1]) if len(row) > 1 else ""
        sd_raw = _clean_cell_str(row[2]) if len(row) > 2 else ""
        origen_val = _clean_cell_str(row[3]) if len(row) > 3 else ""
        por_pn[pn_raw] = {
            "pn_factura": pn_raw[:100],
            "id_material": id_mat_raw[:100] or None,
            "sd": sd_raw[:50] or None,
            "origen": (origen_val or default_origen or "")[:50] or None,
        }

    return list(por_pn.values())


def parse_shipment_file(
    file_content: bytes,
    filename: str,
    sheet_name: Optional[str] = None,
    origen: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    if not es_excel(filename):
        raw_rows: List[Any] = _filas_csv(file_content)
    else:
        wb = _abrir_libro(file_content)
        try:
            target_sheet_name = sheet_name or origen
            if target_sheet_name and target_sheet_name in wb.sheetnames:
                sheet = wb[target_sheet_name]
            else:
                sheet = wb.active
            raw_rows = _filas_hoja(sheet)
        finally:
            wb.close()

    return _parse_shipment_rows(raw_rows, origen)


def parse_shipment_workbook_por_hoja(
    file_content: bytes,
    hojas: List[str],
) -> Dict[str, Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]]:
    wb = _abrir_libro(file_content)
    try:
        resultado: Dict[str, Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]] = {}
        for hoja in hojas:
            if hoja not in wb.sheetnames:
                continue
            raw_rows = _filas_hoja(wb[hoja])
            resultado[hoja] = _parse_shipment_rows(raw_rows, hoja.strip().upper())
        return resultado
    finally:
        wb.close()


def _parse_shipment_rows(
    raw_rows: List[Any],
    origen: Optional[str],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    facturas_map: Dict[str, Dict[str, Any]] = {}
    contenedores_map: Dict[str, Dict[str, Any]] = {}

    header_idx = -1
    col_cont = -1
    col_cont2 = -1
    col_invoice = -1
    col_status = -1
    col_eta_rev = -1
    col_eta_brivge = -1
    col_eta_should = -1
    col_vessel = -1
    col_po = -1

    for i, row in enumerate(raw_rows):
        celdas = [re.sub(r"\s+", " ", str(c or "").strip().upper()) for c in row]
        if "STATUS" not in celdas or not any("CONT" in c or "INVOICE" in c or "LINE" in c for c in celdas):
            continue
        header_idx = i
        prioridad_invoice = 0
        for c_idx, c_clean in enumerate(celdas):
            if "INVOICE" in c_clean:
                prioridad = 3 if "EXPORT INVOICE" in c_clean else 2 if c_clean in ("INVOICE", "INVOICE NO", "INVOICE NO.", "INVOICE NUMBER") else 0
                if prioridad and prioridad > prioridad_invoice:
                    col_invoice = c_idx
                    prioridad_invoice = prioridad
            elif c_clean == "STATUS":
                col_status = c_idx
            elif "ETA BSAS" in c_clean or "ETA ZAE" in c_clean:
                if "REV" in c_clean:
                    col_eta_rev = c_idx
                elif "BRIVGE" in c_clean:
                    col_eta_brivge = c_idx
                elif col_eta_should == -1:
                    col_eta_should = c_idx
            elif "VESSEL" in c_clean and col_vessel == -1:
                col_vessel = c_idx
            elif "BL N" in c_clean or "BOOKING" in c_clean or "ORDEN DE COMPRA" in c_clean:
                col_po = c_idx
        break

    if header_idx == -1:
        return [], []

    coincidencias_por_col: Dict[int, int] = {}
    for row in raw_rows[header_idx + 1:header_idx + 1 + _FILAS_MUESTRA_COLUMNAS]:
        for c_idx, cell in enumerate(row or ()):
            if isinstance(cell, str) and _codigo_contenedor(cell):
                coincidencias_por_col[c_idx] = coincidencias_por_col.get(c_idx, 0) + 1
    cols_contenedor = sorted(coincidencias_por_col, key=lambda c: (-coincidencias_por_col[c], c))[:2]
    if cols_contenedor:
        col_cont = min(cols_contenedor)
        col_cont2 = max(cols_contenedor) if len(cols_contenedor) > 1 else -1

    eta_cols = [c for c in (col_eta_rev, col_eta_brivge, col_eta_should) if c != -1]
    today_val = get_argentina_today()

    for row in raw_rows[header_idx + 1:]:
        if not row or not any(row):
            continue

        raw_cont = _codigo_contenedor(row[col_cont]) if col_cont != -1 and col_cont < len(row) else ""
        raw_cont2 = _codigo_contenedor(row[col_cont2]) if col_cont2 != -1 and col_cont2 < len(row) else ""

        num_cont = raw_cont or raw_cont2
        if not num_cont:
            continue

        sec_cont = raw_cont2 if (raw_cont2 and normalizar_codigo(raw_cont2) != normalizar_codigo(num_cont)) else None

        raw_fac = _clean_cell_str(row[col_invoice]).upper()[:100] if col_invoice != -1 and col_invoice < len(row) else ""
        if not raw_fac:
            raw_fac = f"FAC_{num_cont}"

        status_val = _clean_cell_str(row[col_status]).upper()[:255] if col_status != -1 and col_status < len(row) else ""
        puede_arribar = not estado_sin_arribo(status_val)

        eta_dt: Optional[datetime.date] = None
        for c_eta in eta_cols:
            if c_eta < len(row) and row[c_eta] is not None:
                eta_dt = _parse_flexible_date(row[c_eta])
                if eta_dt:
                    break

        vessel_val = _clean_cell_str(row[col_vessel])[:150] if col_vessel != -1 and col_vessel < len(row) else ""
        po_val = _clean_cell_str(row[col_po])[:100] if col_po != -1 and col_po < len(row) else ""

        previo_cont = contenedores_map.get(num_cont, {})
        contenedor = {
            "numero_contenedor": num_cont,
            "codigo_secundario": sec_cont or previo_cont.get("codigo_secundario"),
            "numero_factura": raw_fac,
            "origen": origen,
            "fecha_eta_shipment": eta_dt or previo_cont.get("fecha_eta_shipment"),
            "estado_tracking": status_val or previo_cont.get("estado_tracking"),
            "vessel": vessel_val or previo_cont.get("vessel"),
        }
        contenedores_map[num_cont] = contenedor

        previa = facturas_map.get(raw_fac, {})
        etas = [e for e in (previa.get("fecha_arribo_pais"), contenedor["fecha_eta_shipment"]) if e]
        eta_factura = min(etas) if etas else None
        facturas_map[raw_fac] = {
            "numero_factura": raw_fac,
            "origen": origen,
            "fecha_arribo_pais": eta_factura,
            "arribada": bool(previa.get("arribada")) or (
                puede_arribar and ("ARRIVED" in status_val or (eta_dt is not None and eta_dt <= today_val))
            ),
            "estado_tracking": status_val or previa.get("estado_tracking") or "EN TRANSITO",
            "vessel": vessel_val or previa.get("vessel"),
            "orden_compra": po_val or previa.get("orden_compra"),
        }

    return list(facturas_map.values()), list(contenedores_map.values())


def parse_packing_list_file(
    file_content: bytes,
    filename: str,
    default_origen: Optional[str] = None,
) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[str, Dict[str, Any]]]:
    if not es_excel(filename):
        raw_rows: List[Any] = _filas_csv(file_content)
    else:
        wb = _abrir_libro(file_content)
        try:
            nombre_hoja = next(
                (n for n in wb.sheetnames if "INBOUND" in n.upper() or "IMPORT" in n.upper()),
                None,
            )
            raw_rows = _filas_hoja(wb[nombre_hoja] if nombre_hoja else wb.active)
        finally:
            wb.close()

    header_idx = -1
    col_container = -1
    col_pn = -1
    col_qty = -1
    col_eta = -1
    col_invoice = -1

    for i, r in enumerate(raw_rows[:15]):
        if not r or not any(r):
            continue
        row_cells = [_clean_cell_str(c).upper() for c in r]
        has_cont = any("CONTAINER" in c for c in row_cells)
        has_pn = any(c == "PN" or "PART NUMBER" in c or "PART NO" in c or "PARTNO" in c for c in row_cells)
        if has_cont and has_pn:
            header_idx = i
            for c_idx, cell in enumerate(r):
                c_clean = re.sub(r"\s+", " ", _clean_cell_str(cell).upper())
                if "CONTAINER NO" in c_clean or c_clean == "CONTAINER NO." or c_clean == "CONTAINER":
                    if col_container == -1:
                        col_container = c_idx
                elif c_clean == "PN":
                    col_pn = c_idx
                elif col_pn == -1 and ("PART NUMBER" in c_clean or "PART NO" in c_clean):
                    col_pn = c_idx
                elif "TOTAL QTY" in c_clean or re.match(r"^(QTY|QUANTITY|CANTIDAD|PCS|PIEZAS)\b", c_clean):
                    if col_qty == -1 or "TOTAL QTY" in c_clean:
                        col_qty = c_idx
                elif "ETA" in c_clean and col_eta == -1:
                    col_eta = c_idx
                elif "INVOICE" in c_clean and (col_invoice == -1 or "INVOICE NO" in c_clean):
                    col_invoice = c_idx
            break

    if header_idx != -1:
        faltantes = [
            nombre
            for nombre, idx in (("CONTAINER NO", col_container), ("PN", col_pn), ("QTY", col_qty))
            if idx == -1
        ]
        if faltantes:
            encabezados = [_clean_cell_str(c) for c in raw_rows[header_idx] if _clean_cell_str(c)]
            raise ValueError(
                f"El archivo parece un Inbound Plan (fila {header_idx + 1}) pero no se reconocieron las columnas: "
                f"{', '.join(faltantes)}. Encabezados encontrados: {', '.join(encabezados)}."
            )

    # 1. TABULAR INBOUND PLAN FORMAT
    if header_idx != -1:
        contenedor_map: Dict[str, Dict[Tuple[str, Optional[str]], Decimal]] = {}
        contenedor_meta: Dict[str, Dict[str, Any]] = {}
        clave_por_norm: Dict[str, str] = {}
        cantidad_por_factura: Dict[str, Dict[str, Decimal]] = {}

        for row in raw_rows[header_idx + 1:]:
            if not row or not any(row):
                continue
            c_raw = normalizar_codigo(_clean_cell_str(row[col_container]))[:100] if col_container < len(row) else ""
            pn_raw = _clean_cell_str(row[col_pn]).upper()[:100] if col_pn < len(row) else ""
            qty_raw = _clean_cell_str(row[col_qty]) if col_qty < len(row) else ""

            if not c_raw or not pn_raw or not qty_raw:
                continue

            cant = _parse_qty(row[col_qty])
            if cant is None or cant <= 0:
                continue

            c_raw = clave_por_norm.setdefault(normalizar_codigo(c_raw), c_raw)

            eta_dt: Optional[datetime.date] = None
            if col_eta != -1 and col_eta < len(row) and row[col_eta] is not None:
                eta_dt = _parse_flexible_date(row[col_eta])

            invoice_raw: Optional[str] = None
            if col_invoice != -1 and col_invoice < len(row) and row[col_invoice] is not None:
                invoice_raw = _clean_cell_str(row[col_invoice]).upper()[:100] or None

            if c_raw not in contenedor_map:
                contenedor_map[c_raw] = {}
                contenedor_meta[c_raw] = {"eta": eta_dt, "invoice_no": None, "origen": default_origen}
            elif eta_dt and not contenedor_meta[c_raw].get("eta"):
                contenedor_meta[c_raw]["eta"] = eta_dt
            if invoice_raw:
                por_factura = cantidad_por_factura.setdefault(c_raw, {})
                por_factura[invoice_raw] = por_factura.get(invoice_raw, Decimal("0")) + cant

            clave = (pn_raw, invoice_raw)
            contenedor_map[c_raw][clave] = contenedor_map[c_raw].get(clave, Decimal("0")) + cant

        for c_num, por_factura in cantidad_por_factura.items():
            contenedor_meta[c_num]["invoice_no"] = max(por_factura.items(), key=lambda kv: (kv[1], kv[0]))[0]

        result_map: Dict[str, List[Dict[str, Any]]] = {}
        for c_num, pns in contenedor_map.items():
            factura_contenedor = contenedor_meta[c_num].get("invoice_no")
            if factura_contenedor:
                unificadas: Dict[Tuple[str, Optional[str]], Decimal] = {}
                for (pn, factura), qty in pns.items():
                    clave = (pn, factura or factura_contenedor)
                    unificadas[clave] = unificadas.get(clave, Decimal("0")) + qty
                pns = unificadas
            result_map[c_num] = [
                {"pn_factura": pn, "cantidad": qty, "numero_factura": factura}
                for (pn, factura), qty in pns.items()
            ]

        return result_map, contenedor_meta

    # 2. MATRIX / PIVOT TABLE FORMAT FALLBACK
    header_idx = -1
    for i, r in enumerate(raw_rows[:15]):
        non_empty = [_clean_cell_str(c) for c in r if _clean_cell_str(c)]
        if len(non_empty) < 2:
            continue
        line_str = " ".join(non_empty).upper()
        if "SUM OF" in line_str and "COLUMN LABELS" in line_str:
            continue
        if (
            "ROW LABELS" in line_str
            or "ETIQUETAS DE FILA" in line_str
            or "PARTNUMBER" in line_str
            or "GRAND TOTAL" in line_str
            or "TOTAL GENERAL" in line_str
            or ("CONTENEDOR" in line_str and "TOTAL" in line_str)
            or ("PN" in non_empty and len(non_empty) >= 2)
        ):
            header_idx = i
            break

    if header_idx == -1:
        for i, r in enumerate(raw_rows[:10]):
            non_empty = [_clean_cell_str(c) for c in r if _clean_cell_str(c)]
            if len(non_empty) >= 3:
                header_idx = i
                break

    if header_idx == -1:
        return {}, {}

    header = raw_rows[header_idx]
    pn_col_idx = 0
    for idx, cell in enumerate(header):
        if _clean_cell_str(cell):
            pn_col_idx = idx
            break

    container_cols: Dict[int, str] = {}
    clave_matriz_por_norm: Dict[str, str] = {}
    columnas_invalidas: List[str] = []
    for col_idx in range(pn_col_idx + 1, len(header)):
        c_name = _clean_cell_str(header[col_idx]).upper()
        if not c_name or c_name in ("GRAND TOTAL", "TOTAL", "TOTAL GENERAL"):
            continue
        c_norm = normalizar_codigo(c_name)
        if not _CONTAINER_CODE_RE.match(c_norm):
            columnas_invalidas.append(c_name)
            continue
        container_cols[col_idx] = clave_matriz_por_norm.setdefault(c_norm, c_norm)

    if not container_cols:
        detalle = f" Encabezados encontrados: {', '.join(columnas_invalidas[:8])}." if columnas_invalidas else ""
        raise ValueError(
            "No se reconoció el formato del archivo: no hay columnas con números de contenedor válidos "
            f"(4 letras + 6/7 dígitos).{detalle}"
        )

    matrix_map: Dict[str, Dict[str, Decimal]] = {name: {} for name in container_cols.values()}
    matrix_meta: Dict[str, Dict[str, Any]] = {name: {"origen": default_origen} for name in container_cols.values()}

    for row in raw_rows[header_idx + 1:]:
        if not row or not any(row) or pn_col_idx >= len(row):
            continue
        pn_raw = _clean_cell_str(row[pn_col_idx])
        if not pn_raw or pn_raw.upper() in ("TOTAL", "GRAND TOTAL", "TOTAL GENERAL"):
            continue

        for col_idx, cont_name in container_cols.items():
            if col_idx >= len(row):
                continue
            val = row[col_idx]
            if val is None or _clean_cell_str(val) == "":
                continue
            cant = _parse_qty(val)
            if cant is not None and cant > 0:
                piezas_cont = matrix_map[cont_name]
                piezas_cont[pn_raw] = piezas_cont.get(pn_raw, Decimal("0")) + cant

    return (
        {
            k: [{"pn_factura": pn, "cantidad": qty} for pn, qty in v.items()]
            for k, v in matrix_map.items()
            if v
        },
        matrix_meta,
    )
