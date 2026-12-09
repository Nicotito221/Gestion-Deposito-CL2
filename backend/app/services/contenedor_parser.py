import csv
import datetime
from decimal import Decimal
import io
import re
from typing import Any, Dict, List, Optional, Tuple
import openpyxl

from app.core.time import get_argentina_today

ESTADOS_SIN_ARRIBO = ("CANCELL", "CANCELLED", "SIN EMBARQUE", "NO SHIPMENT", "VESSEL OMITE LCH")


def _norm_cont(val: str) -> str:
    return re.sub(r"[\s\-_]+", "", val)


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
    codigo = _norm_cont(_clean_cell_str(val).upper())
    return codigo if _CONTAINER_CODE_RE.match(codigo) else ""


def es_excel(filename: str) -> bool:
    nombre = filename.lower()
    if nombre.endswith(".xls"):
        raise ValueError("El formato .xls no es compatible. Guardá el archivo como .xlsx (Excel moderno) y volvé a cargarlo.")
    return nombre.endswith((".xlsx", ".xlsm"))


def get_excel_sheet_names(file_content: bytes) -> List[str]:
    wb = openpyxl.load_workbook(io.BytesIO(file_content), read_only=True, data_only=True)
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
    rows: List[Dict[str, Any]] = []
    is_excel = es_excel(filename)

    if is_excel:
        wb = openpyxl.load_workbook(io.BytesIO(file_content), data_only=True)
        sheet = wb.active
        for idx, row in enumerate(sheet.iter_rows(values_only=True), start=1):
            if idx == 1 or not row or not any(row):
                continue
            pn_raw = _clean_cell_str(row[0])
            if not pn_raw or pn_raw.lower() in ("pn", "part number"):
                continue
            id_mat_raw = _clean_cell_str(row[1]) if len(row) > 1 else ""
            sd_raw = _clean_cell_str(row[2]) if len(row) > 2 else ""
            origen_val = _clean_cell_str(row[3]) if len(row) > 3 else ""

            rows.append({
                "pn_factura": pn_raw,
                "id_material": id_mat_raw or None,
                "sd": sd_raw or None,
                "origen": origen_val or default_origen or None,
            })
        wb.close()
    else:
        text = file_content.decode("utf-8-sig", errors="replace")
        delimiter = ";" if ";" in text.splitlines()[0] else ","
        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        for idx, row in enumerate(reader, start=1):
            if idx == 1 or not row or not any(row):
                continue
            pn_raw = _clean_cell_str(row[0])
            if not pn_raw or pn_raw.lower() in ("pn", "part number"):
                continue
            id_mat_raw = _clean_cell_str(row[1]) if len(row) > 1 else ""
            sd_raw = _clean_cell_str(row[2]) if len(row) > 2 else ""
            origen_val = _clean_cell_str(row[3]) if len(row) > 3 else ""

            rows.append({
                "pn_factura": pn_raw,
                "id_material": id_mat_raw or None,
                "sd": sd_raw or None,
                "origen": origen_val or default_origen or None,
            })

    return rows


def parse_shipment_file(
    file_content: bytes,
    filename: str,
    sheet_name: Optional[str] = None,
    origen: Optional[str] = None,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    is_excel = es_excel(filename)
    if not is_excel:
        text = file_content.decode("utf-8-sig", errors="replace")
        delimiter = ";" if ";" in text.splitlines()[0] else ","
        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        raw_rows = [r for r in reader]
    else:
        wb = openpyxl.load_workbook(io.BytesIO(file_content), data_only=True)
        target_sheet_name = sheet_name or origen
        if target_sheet_name and target_sheet_name in wb.sheetnames:
            sheet = wb[target_sheet_name]
        else:
            sheet = wb.active
        raw_rows = list(sheet.iter_rows(values_only=True))
        wb.close()

    return _parse_shipment_rows(raw_rows, origen)


def parse_shipment_workbook_por_hoja(
    file_content: bytes,
    hojas: List[str],
) -> Dict[str, Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]]:
    wb = openpyxl.load_workbook(io.BytesIO(file_content), data_only=True)
    try:
        resultado: Dict[str, Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]] = {}
        for hoja in hojas:
            if hoja not in wb.sheetnames:
                continue
            raw_rows = list(wb[hoja].iter_rows(values_only=True))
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
        row_str = " ".join([str(c or "").upper() for c in row])
        if "STATUS" in row_str and ("CONT" in row_str or "INVOICE" in row_str or "LINE" in row_str):
            header_idx = i
            for c_idx, cell in enumerate(row):
                c_clean = re.sub(r"\s+", " ", str(cell or "").strip().upper())
                if "EXPORT INVOICE" in c_clean or "INVOICE" in c_clean:
                    col_invoice = c_idx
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
    for row in raw_rows[header_idx + 1:]:
        for c_idx, cell in enumerate(row or ()):
            if _codigo_contenedor(cell):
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

        sec_cont = raw_cont2 if (raw_cont2 and _norm_cont(raw_cont2) != _norm_cont(num_cont)) else None

        raw_fac = _clean_cell_str(row[col_invoice]).upper() if col_invoice != -1 and col_invoice < len(row) else ""
        if not raw_fac:
            raw_fac = f"FAC_{num_cont}"

        status_val = _clean_cell_str(row[col_status]).upper() if col_status != -1 and col_status < len(row) else ""
        puede_arribar = status_val not in ESTADOS_SIN_ARRIBO

        eta_dt: Optional[datetime.date] = None
        for c_eta in eta_cols:
            if c_eta < len(row) and row[c_eta] is not None:
                eta_dt = _parse_flexible_date(row[c_eta])
                if eta_dt:
                    break

        is_arrived = ("ARRIVED" in status_val) or (puede_arribar and eta_dt is not None and eta_dt <= today_val)

        vessel_val = _clean_cell_str(row[col_vessel]) if col_vessel != -1 and col_vessel < len(row) else None
        po_val = _clean_cell_str(row[col_po]) if col_po != -1 and col_po < len(row) else None

        final_eta = eta_dt or facturas_map.get(raw_fac, {}).get("fecha_arribo_pais")
        final_arrived = is_arrived or facturas_map.get(raw_fac, {}).get("arribada", False) or (
            puede_arribar and final_eta is not None and final_eta <= today_val
        )

        facturas_map[raw_fac] = {
            "numero_factura": raw_fac,
            "origen": origen,
            "fecha_arribo_pais": final_eta,
            "arribada": final_arrived,
            "estado_tracking": status_val if status_val else facturas_map.get(raw_fac, {}).get("estado_tracking", "EN TRANSITO"),
            "vessel": vessel_val or facturas_map.get(raw_fac, {}).get("vessel"),
            "orden_compra": po_val or facturas_map.get(raw_fac, {}).get("orden_compra"),
        }

        contenedores_map[num_cont] = {
            "numero_contenedor": num_cont,
            "codigo_secundario": sec_cont or contenedores_map.get(num_cont, {}).get("codigo_secundario"),
            "numero_factura": raw_fac,
            "origen": origen,
        }

    return list(facturas_map.values()), list(contenedores_map.values())


def parse_packing_list_file(
    file_content: bytes,
    filename: str,
    default_origen: Optional[str] = None,
) -> Tuple[Dict[str, List[Dict[str, Any]]], Dict[str, Dict[str, Any]]]:
    is_excel = es_excel(filename)
    if not is_excel:
        text = file_content.decode("utf-8-sig", errors="replace")
        delimiter = ";" if ";" in text.splitlines()[0] else ","
        raw_rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter)]
    else:
        wb = openpyxl.load_workbook(io.BytesIO(file_content), data_only=True)
        target_sheet = None
        for name in wb.sheetnames:
            if "INBOUND" in name.upper() or "IMPORT" in name.upper():
                target_sheet = wb[name]
                break
        sheet = target_sheet if target_sheet is not None else wb.active
        raw_rows = list(sheet.iter_rows(values_only=True))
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
        contenedor_map: Dict[str, Dict[str, Decimal]] = {}
        contenedor_meta: Dict[str, Dict[str, Any]] = {}
        clave_por_norm: Dict[str, str] = {}

        for row in raw_rows[header_idx + 1:]:
            if not row or not any(row):
                continue
            c_raw = _clean_cell_str(row[col_container]).upper() if col_container < len(row) else ""
            pn_raw = _clean_cell_str(row[col_pn]).upper() if col_pn < len(row) else ""
            qty_raw = _clean_cell_str(row[col_qty]) if col_qty < len(row) else ""

            if not c_raw or not pn_raw or not qty_raw:
                continue

            cant = _parse_qty(row[col_qty])
            if cant is None or cant <= 0:
                continue

            c_raw = clave_por_norm.setdefault(_norm_cont(c_raw), c_raw)

            eta_dt: Optional[datetime.date] = None
            if col_eta != -1 and col_eta < len(row) and row[col_eta] is not None:
                eta_dt = _parse_flexible_date(row[col_eta])

            invoice_raw: Optional[str] = None
            if col_invoice != -1 and col_invoice < len(row) and row[col_invoice] is not None:
                invoice_raw = _clean_cell_str(row[col_invoice]).upper() or None

            if c_raw not in contenedor_map:
                contenedor_map[c_raw] = {}
                contenedor_meta[c_raw] = {
                    "eta": eta_dt,
                    "invoice_no": invoice_raw,
                    "origen": default_origen,
                }
            else:
                if eta_dt and not contenedor_meta[c_raw].get("eta"):
                    contenedor_meta[c_raw]["eta"] = eta_dt
                if invoice_raw and not contenedor_meta[c_raw].get("invoice_no"):
                    contenedor_meta[c_raw]["invoice_no"] = invoice_raw

            contenedor_map[c_raw][pn_raw] = contenedor_map[c_raw].get(pn_raw, Decimal("0")) + cant

        result_map: Dict[str, List[Dict[str, Any]]] = {}
        for c_num, pns in contenedor_map.items():
            result_map[c_num] = [
                {"pn_factura": pn, "cantidad": qty}
                for pn, qty in pns.items()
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
        c_norm = _norm_cont(c_name)
        if not _CONTAINER_CODE_RE.match(c_norm):
            columnas_invalidas.append(c_name)
            continue
        container_cols[col_idx] = clave_matriz_por_norm.setdefault(c_norm, c_name)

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
