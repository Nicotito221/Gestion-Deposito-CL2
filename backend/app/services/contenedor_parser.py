import csv
import datetime
from decimal import Decimal
import io
import re
from typing import Any, Dict, List, Optional, Tuple
import openpyxl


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

    s = _clean_cell_str(val)
    if not s:
        return None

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
    is_excel = filename.lower().endswith((".xlsx", ".xls"))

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
    facturas_map: Dict[str, Dict[str, Any]] = {}
    contenedores_map: Dict[str, Dict[str, Any]] = {}

    is_excel = filename.lower().endswith((".xlsx", ".xls"))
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
                if c_clean in ("CONT", "CONT 2", "CONT2") or c_clean.startswith("CONT"):
                    if col_cont == -1:
                        col_cont = c_idx
                    elif col_cont2 == -1:
                        col_cont2 = c_idx
                elif "EXPORT INVOICE" in c_clean or "INVOICE" in c_clean:
                    col_invoice = c_idx
                elif c_clean == "STATUS":
                    col_status = c_idx
                elif "ETA BSAS" in c_clean:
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

    eta_cols = [c for c in (col_eta_rev, col_eta_brivge, col_eta_should) if c != -1]

    for row in raw_rows[header_idx + 1:]:
        if not row or not any(row):
            continue

        raw_cont = _clean_cell_str(row[col_cont]).upper() if col_cont != -1 and col_cont < len(row) else ""
        raw_cont2 = _clean_cell_str(row[col_cont2]).upper() if col_cont2 != -1 and col_cont2 < len(row) else ""

        num_cont = raw_cont if raw_cont else raw_cont2
        if not num_cont:
            continue

        sec_cont = raw_cont2 if (raw_cont2 and raw_cont2 != num_cont) else None

        raw_fac = _clean_cell_str(row[col_invoice]).upper() if col_invoice != -1 and col_invoice < len(row) else ""
        if not raw_fac:
            raw_fac = f"FAC_{num_cont}"

        status_val = _clean_cell_str(row[col_status]).upper() if col_status != -1 and col_status < len(row) else ""
        is_arrived = "ARRIVED" in status_val

        eta_dt: Optional[datetime.date] = None
        for c_eta in eta_cols:
            if c_eta < len(row) and row[c_eta] is not None:
                eta_dt = _parse_flexible_date(row[c_eta])
                if eta_dt:
                    break

        vessel_val = _clean_cell_str(row[col_vessel]) if col_vessel != -1 and col_vessel < len(row) else None
        po_val = _clean_cell_str(row[col_po]) if col_po != -1 and col_po < len(row) else None

        facturas_map[raw_fac] = {
            "numero_factura": raw_fac,
            "origen": origen,
            "fecha_arribo_pais": eta_dt or facturas_map.get(raw_fac, {}).get("fecha_arribo_pais"),
            "arribada": is_arrived or facturas_map.get(raw_fac, {}).get("arribada", False),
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
) -> Dict[str, List[Dict[str, Any]]]:
    is_excel = filename.lower().endswith((".xlsx", ".xls"))
    if not is_excel:
        text = file_content.decode("utf-8-sig", errors="replace")
        delimiter = ";" if ";" in text.splitlines()[0] else ","
        raw_rows = [r for r in csv.reader(io.StringIO(text), delimiter=delimiter)]
    else:
        wb = openpyxl.load_workbook(io.BytesIO(file_content), data_only=True)
        sheet = wb.active
        raw_rows = list(sheet.iter_rows(values_only=True))
        wb.close()

    header_idx = -1
    for i, r in enumerate(raw_rows):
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
        return {}

    header = raw_rows[header_idx]
    pn_col_idx = 0
    for idx, cell in enumerate(header):
        if _clean_cell_str(cell):
            pn_col_idx = idx
            break

    container_cols: Dict[int, str] = {}
    for col_idx in range(pn_col_idx + 1, len(header)):
        c_name = _clean_cell_str(header[col_idx]).upper()
        if not c_name or c_name in ("GRAND TOTAL", "TOTAL", "TOTAL GENERAL"):
            continue
        container_cols[col_idx] = c_name

    contenedor_map: Dict[str, List[Dict[str, Any]]] = {name: [] for name in container_cols.values()}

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
            try:
                cant = Decimal(_clean_cell_str(val).replace(",", "."))
                if cant > 0:
                    contenedor_map[cont_name].append({
                        "pn_factura": pn_raw,
                        "cantidad": cant,
                    })
            except Exception:
                continue

    return {k: v for k, v in contenedor_map.items() if len(v) > 0}
