import datetime
from decimal import Decimal
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
import pyodbc

from app.core.config import get_db_connection
from app.core.time import get_argentina_today
from app.schemas.contenedor import (
    ContenedorDetalleOut,
    ContenedorOut,
    ContenedorPnConversionOut,
    PlanTraccionDetalleItem,
    PlanTraccionSemanalCreate,
    PlanTraccionSemanalOut,
    ReglaTraccionOrigen,
    UsoMensualOrigen,
)


def _norm_code(val: Optional[str]) -> str:
    if not val:
        return ""
    return re.sub(r"[\s\-_]+", "", val.strip().upper())


_MAX_PARAMETROS_IN = 2000


class ContenedorRepository:
    def __init__(self, connection_factory=get_db_connection) -> None:
        self._get_connection = connection_factory

    def _build_bom_material_lookup(self, cursor: pyodbc.Cursor) -> Set[str]:
        cursor.execute("SELECT id_material FROM dbo.material")
        mats = {str(r[0]).strip() for r in cursor.fetchall() if r[0]}
        cursor.execute("SELECT DISTINCT id_material_insumo FROM dbo.bom_explosion_plana")
        for r in cursor.fetchall():
            if r[0]:
                mats.add(str(r[0]).strip())
        return mats

    def _resolve_to_bom_code(self, raw_code: Optional[str], bom_mats: Set[str]) -> Optional[str]:
        if not raw_code:
            return None
        clean = raw_code.strip()
        if not clean:
            return None
        if clean in bom_mats:
            return clean
        if len(clean) > 3 and clean[-3] == "-" and clean[:-3] in bom_mats:
            return clean[:-3]
        return None

    def upsert_pn_conversions(self, rows: List[Dict[str, Any]]) -> Dict[str, int]:
        if not rows:
            return {"insertados": 0, "actualizados": 0}

        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        insertados = 0
        actualizados = 0

        query = """
        MERGE dbo.contenedor_pn_conversion AS target
        USING (SELECT ? AS pn_factura, ? AS id_material, ? AS sd, ? AS origen) AS source
        ON (target.pn_factura = source.pn_factura)
        WHEN MATCHED THEN
            UPDATE SET 
                target.id_material = COALESCE(source.id_material, target.id_material),
                target.sd = COALESCE(source.sd, target.sd),
                target.origen = COALESCE(source.origen, target.origen),
                target.fecha_actualizacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)
        WHEN NOT MATCHED THEN
            INSERT (pn_factura, id_material, sd, origen, activo, fecha_creacion)
            VALUES (source.pn_factura, source.id_material, source.sd, source.origen, 1, CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2))
        OUTPUT $action;
        """

        try:
            for row in rows:
                cursor.execute(
                    query,
                    (
                        row["pn_factura"],
                        row.get("id_material"),
                        row.get("sd"),
                        row.get("origen"),
                    ),
                )
                action = cursor.fetchone()
                if action and action[0] == "INSERT":
                    insertados += 1
                elif action and action[0] == "UPDATE":
                    actualizados += 1

            self._relink_all_contenedor_detalles(cursor)
            conn.commit()
            return {"insertados": insertados, "actualizados": actualizados}
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def _relink_all_contenedor_detalles(self, cursor: pyodbc.Cursor) -> int:
        bom_mats = self._build_bom_material_lookup(cursor)
        cursor.execute("SELECT pn_factura, id_material, origen FROM dbo.contenedor_pn_conversion WHERE activo = 1")
        conv_rows = cursor.fetchall()

        lookup: Dict[str, str] = {}
        origen_by_pn: Dict[str, str] = {}
        for r in conv_rows:
            pn_f = str(r[0] or "").strip()
            id_m = str(r[1] or "").strip()
            orig = str(r[2] or "").strip()
            resolved_mat = self._resolve_to_bom_code(id_m, bom_mats) or self._resolve_to_bom_code(pn_f, bom_mats) or id_m or None
            if resolved_mat:
                if pn_f:
                    lookup[pn_f.upper()] = resolved_mat
                    lookup[_norm_code(pn_f)] = resolved_mat
                if id_m:
                    lookup[id_m.upper()] = resolved_mat
                    lookup[_norm_code(id_m)] = resolved_mat
            if orig:
                if pn_f:
                    origen_by_pn[_norm_code(pn_f)] = orig
                if id_m:
                    origen_by_pn[_norm_code(id_m)] = orig

        cursor.execute("SELECT id_detalle, id_contenedor, pn_factura, id_material FROM dbo.contenedor_detalle")
        det_rows = cursor.fetchall()
        cambios_material: List[Tuple[Optional[str], int]] = []
        cont_origen_detected: Dict[int, str] = {}

        for d in det_rows:
            id_det = d[0]
            id_cont = int(d[1])
            pn_f = str(d[2] or "").strip()
            current_mat = str(d[3] or "").strip() if d[3] else None

            matched = (
                lookup.get(pn_f.upper())
                or lookup.get(_norm_code(pn_f))
                or self._resolve_to_bom_code(pn_f, bom_mats)
            )
            if matched != current_mat:
                cambios_material.append((matched, int(id_det)))

            if id_cont not in cont_origen_detected:
                orig_cand = origen_by_pn.get(_norm_code(pn_f)) or (
                    origen_by_pn.get(_norm_code(matched)) if matched else None
                )
                if orig_cand:
                    cont_origen_detected[id_cont] = orig_cand

        if cambios_material:
            cursor.fast_executemany = True
            cursor.executemany(
                "UPDATE dbo.contenedor_detalle SET id_material = ? WHERE id_detalle = ?",
                cambios_material,
            )
        if cont_origen_detected:
            cursor.fast_executemany = True
            cursor.executemany(
                "UPDATE dbo.contenedor SET origen = ? WHERE id_contenedor = ? AND origen IS NULL",
                [(orig_val, id_cont) for id_cont, orig_val in cont_origen_detected.items()],
            )
        cursor.fast_executemany = False

        return len(cambios_material)

    def get_pn_conversions(self, origen: Optional[str] = None) -> List[ContenedorPnConversionOut]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            sql = """
            SELECT id_conversion, pn_factura, id_material, sd, origen, activo,
                   CONVERT(VARCHAR(30), fecha_creacion, 126) AS fecha_creacion,
                   CONVERT(VARCHAR(30), fecha_actualizacion, 126) AS fecha_actualizacion
            FROM dbo.contenedor_pn_conversion
            WHERE activo = 1
            """
            params: List[Any] = []
            if origen:
                sql += " AND (origen = ? OR origen IS NULL)"
                params.append(origen)
            sql += " ORDER BY pn_factura ASC"

            cursor.execute(sql, params)
            results: List[ContenedorPnConversionOut] = []
            for r in cursor.fetchall():
                results.append(
                    ContenedorPnConversionOut(
                        id_conversion=r[0],
                        pn_factura=r[1],
                        id_material=r[2],
                        sd=r[3],
                        origen=r[4],
                        activo=bool(r[5]),
                        fecha_creacion=r[6] or "",
                        fecha_actualizacion=r[7],
                    )
                )
            return results
        finally:
            cursor.close()
            conn.close()

    def get_pn_conversion_map(self) -> Dict[str, Tuple[Optional[str], Optional[str]]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT pn_factura, id_material, sd
                FROM dbo.contenedor_pn_conversion
                WHERE activo = 1
                """
            )
            return {r[0].strip(): (r[1].strip() if r[1] else None, r[2].strip() if r[2] else None) for r in cursor.fetchall()}
        finally:
            cursor.close()
            conn.close()

    def upsert_shipment_data(
        self,
        facturas: List[Dict[str, Any]],
        contenedores: List[Dict[str, Any]],
    ) -> Dict[str, int]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        facturas_nuevas = 0
        facturas_actualizadas = 0
        contenedores_nuevos = 0
        contenedores_actualizados = 0
        contenedores_sin_cambios = 0

        try:
            cursor.execute(
                """
                SELECT id_factura, numero_factura, origen, fecha_arribo_pais, arribada, estado_tracking, vessel, orden_compra
                FROM dbo.contenedor_factura
                """
            )
            existing_facs: Dict[str, Dict[str, Any]] = {}
            for r in cursor.fetchall():
                num_f = str(r[1]).strip().upper()
                existing_facs[num_f] = {
                    "id_factura": int(r[0]),
                    "origen": str(r[2]).strip() if r[2] else None,
                    "fecha_arribo_pais": r[3],
                    "arribada": bool(r[4]),
                    "estado_tracking": str(r[5]).strip() if r[5] else None,
                    "vessel": str(r[6]).strip() if r[6] else None,
                    "orden_compra": str(r[7]).strip() if r[7] else None,
                }

            changed_fac_ids: Set[int] = set()

            for fac in facturas:
                num_f = str(fac["numero_factura"]).strip().upper()
                new_orig = fac.get("origen")
                new_eta = fac.get("fecha_arribo_pais")
                new_arr = bool(fac.get("arribada"))
                new_status = str(fac.get("estado_tracking") or "PENDIENTE").strip()
                new_vessel = fac.get("vessel")
                new_po = fac.get("orden_compra")

                curr = existing_facs.get(num_f)
                if not curr:
                    cursor.execute(
                        """
                        INSERT INTO dbo.contenedor_factura
                            (numero_factura, origen, fecha_arribo_pais, arribada, estado_tracking, vessel, orden_compra, fecha_creacion)
                        OUTPUT INSERTED.id_factura
                        VALUES (?, ?, ?, ?, ?, ?, ?, CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2))
                        """,
                        (num_f, new_orig, new_eta, 1 if new_arr else 0, new_status, new_vessel, new_po),
                    )
                    fid = int(cursor.fetchone()[0])
                    existing_facs[num_f] = {
                        "id_factura": fid,
                        "origen": new_orig,
                        "fecha_arribo_pais": new_eta,
                        "arribada": new_arr,
                        "estado_tracking": new_status,
                        "vessel": new_vessel,
                        "orden_compra": new_po,
                    }
                    changed_fac_ids.add(fid)
                    facturas_nuevas += 1
                else:
                    merged_orig = new_orig or curr["origen"]
                    merged_eta = new_eta or curr["fecha_arribo_pais"]
                    merged_vessel = new_vessel or curr["vessel"]
                    merged_po = new_po or curr["orden_compra"]

                    has_diff = (
                        merged_orig != curr["origen"]
                        or merged_eta != curr["fecha_arribo_pais"]
                        or new_arr != curr["arribada"]
                        or new_status != curr["estado_tracking"]
                        or merged_vessel != curr["vessel"]
                        or merged_po != curr["orden_compra"]
                    )
                    if has_diff:
                        cursor.execute(
                            """
                            UPDATE dbo.contenedor_factura
                            SET origen = ?,
                                fecha_arribo_pais = ?,
                                arribada = ?,
                                estado_tracking = ?,
                                vessel = ?,
                                orden_compra = ?,
                                fecha_actualizacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)
                            WHERE id_factura = ?
                            """,
                            (
                                merged_orig,
                                merged_eta,
                                1 if new_arr else 0,
                                new_status,
                                merged_vessel,
                                merged_po,
                                curr["id_factura"],
                            ),
                        )
                        curr["origen"] = merged_orig
                        curr["fecha_arribo_pais"] = merged_eta
                        curr["arribada"] = new_arr
                        curr["estado_tracking"] = new_status
                        curr["vessel"] = merged_vessel
                        curr["orden_compra"] = merged_po
                        changed_fac_ids.add(curr["id_factura"])
                        facturas_actualizadas += 1

            cursor.execute(
                "SELECT id_contenedor, numero_contenedor, codigo_secundario, id_factura, origen FROM dbo.contenedor"
            )
            existing_by_num: Dict[str, Dict[str, Any]] = {}
            for r in cursor.fetchall():
                c_info = {
                    "id_contenedor": int(r[0]),
                    "numero_contenedor": str(r[1]).strip(),
                    "codigo_secundario": str(r[2]).strip() if r[2] else None,
                    "id_factura": int(r[3]),
                    "origen": str(r[4]).strip() if r[4] else None,
                }
                if r[1]:
                    existing_by_num[_norm_code(str(r[1]))] = c_info
                if r[2]:
                    existing_by_num[_norm_code(str(r[2]))] = c_info

            for cont in contenedores:
                num_f = str(cont["numero_factura"]).strip().upper()
                fac_info = existing_facs.get(num_f)
                if not fac_info:
                    continue
                id_factura = fac_info["id_factura"]

                num_c = str(cont["numero_contenedor"]).strip().upper()
                sec_c = str(cont.get("codigo_secundario") or "").strip().upper() or None
                orig = cont.get("origen")

                c_by_primary = existing_by_num.get(_norm_code(num_c))
                c_by_sec = existing_by_num.get(_norm_code(sec_c)) if sec_c else None

                if c_by_primary and c_by_sec and c_by_primary["id_contenedor"] != c_by_sec["id_contenedor"]:
                    keep_id = c_by_primary["id_contenedor"]
                    drop_id = c_by_sec["id_contenedor"]
                    cursor.execute(
                        "UPDATE dbo.contenedor_detalle SET id_contenedor = ? WHERE id_contenedor = ?",
                        (keep_id, drop_id),
                    )
                    cursor.execute(
                        "UPDATE dbo.plan_traccion_detalle SET id_contenedor = ? WHERE id_contenedor = ? AND NOT EXISTS (SELECT 1 FROM dbo.plan_traccion_detalle p2 WHERE p2.id_plan = dbo.plan_traccion_detalle.id_plan AND p2.id_contenedor = ?)",
                        (keep_id, drop_id, keep_id),
                    )
                    cursor.execute("DELETE FROM dbo.plan_traccion_detalle WHERE id_contenedor = ?", (drop_id,))
                    cursor.execute("DELETE FROM dbo.contenedor WHERE id_contenedor = ?", (drop_id,))
                    existing_c = c_by_primary
                else:
                    existing_c = c_by_primary or c_by_sec

                if existing_c:
                    cid = existing_c["id_contenedor"]
                    merged_num = num_c or existing_c["numero_contenedor"]
                    merged_sec = sec_c or existing_c["codigo_secundario"]
                    merged_orig = orig or existing_c["origen"]

                    cont_diff = (
                        existing_c["numero_contenedor"] != merged_num
                        or existing_c["id_factura"] != id_factura
                        or existing_c["codigo_secundario"] != merged_sec
                        or existing_c["origen"] != merged_orig
                    )
                    if cont_diff:
                        cursor.execute(
                            """
                            UPDATE dbo.contenedor
                            SET numero_contenedor = ?,
                                codigo_secundario = ?,
                                id_factura = ?,
                                origen = ?,
                                fecha_actualizacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)
                            WHERE id_contenedor = ?
                            """,
                            (merged_num, merged_sec, id_factura, merged_orig, cid),
                        )
                        existing_c["numero_contenedor"] = merged_num
                        existing_c["id_factura"] = id_factura
                        existing_c["codigo_secundario"] = merged_sec
                        existing_c["origen"] = merged_orig
                        existing_by_num[_norm_code(merged_num)] = existing_c
                        if merged_sec:
                            existing_by_num[_norm_code(merged_sec)] = existing_c
                        contenedores_actualizados += 1
                    elif id_factura in changed_fac_ids:
                        contenedores_actualizados += 1
                    else:
                        contenedores_sin_cambios += 1
                else:
                    cursor.execute(
                        """
                        INSERT INTO dbo.contenedor (numero_contenedor, codigo_secundario, id_factura, origen, estado_operativo, fecha_creacion)
                        OUTPUT INSERTED.id_contenedor
                        VALUES (?, ?, ?, ?, 'DISPONIBLE', CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2))
                        """,
                        (num_c, sec_c, id_factura, orig),
                    )
                    new_id = int(cursor.fetchone()[0])
                    new_info = {
                        "id_contenedor": new_id,
                        "numero_contenedor": num_c,
                        "codigo_secundario": sec_c,
                        "id_factura": id_factura,
                        "origen": orig,
                    }
                    existing_by_num[_norm_code(num_c)] = new_info
                    if sec_c:
                        existing_by_num[_norm_code(sec_c)] = new_info
                    contenedores_nuevos += 1

            cursor.execute(
                """
                UPDATE dbo.contenedor_factura
                SET arribada = 1
                WHERE arribada = 0
                  AND fecha_arribo_pais IS NOT NULL
                  AND fecha_arribo_pais <= CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATE)
                  AND estado_tracking NOT IN ('CANCELL', 'CANCELLED', 'SIN EMBARQUE', 'NO SHIPMENT', 'VESSEL OMITE LCH');
                """
            )
            self._relink_all_contenedor_detalles(cursor)
            conn.commit()
            return {
                "facturas_procesadas": facturas_nuevas + facturas_actualizadas,
                "contenedores_procesados": contenedores_nuevos + contenedores_actualizados,
                "contenedores_nuevos": contenedores_nuevos,
                "contenedores_actualizados": contenedores_actualizados,
                "contenedores_sin_cambios": contenedores_sin_cambios,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def upsert_packing_list(
        self,
        contenedor_map: Dict[str, List[Dict[str, Any]]],
        contenedor_meta: Optional[Dict[str, Dict[str, Any]]] = None,
        default_origen: Optional[str] = None,
        default_factura: str = "SIN_FACTURA_SHIPMENT",
    ) -> Dict[str, int]:
        if not contenedor_map:
            return {"contenedores_procesados": 0, "detalles_guardados": 0, "piezas_sin_mapeo": 0}

        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        detalles_count = 0
        piezas_sin_mapeo = 0
        contenedor_meta = contenedor_meta or {}

        try:
            bom_mats = self._build_bom_material_lookup(cursor)
            cursor.execute("SELECT pn_factura, id_material, origen FROM dbo.contenedor_pn_conversion WHERE activo = 1")
            lookup: Dict[str, str] = {}
            origen_by_pn: Dict[str, str] = {}
            for r in cursor.fetchall():
                pn_f = str(r[0] or "").strip()
                id_m = str(r[1] or "").strip()
                orig = str(r[2] or "").strip()
                resolved_mat = self._resolve_to_bom_code(id_m, bom_mats) or self._resolve_to_bom_code(pn_f, bom_mats) or id_m or None
                if resolved_mat:
                    if pn_f:
                        lookup[pn_f.upper()] = resolved_mat
                        lookup[_norm_code(pn_f)] = resolved_mat
                    if id_m:
                        lookup[id_m.upper()] = resolved_mat
                        lookup[_norm_code(id_m)] = resolved_mat
                if orig:
                    if pn_f:
                        origen_by_pn[_norm_code(pn_f)] = orig
                    if id_m:
                        origen_by_pn[_norm_code(id_m)] = orig

            cursor.execute("SELECT id_factura FROM dbo.contenedor_factura WHERE numero_factura = ?", (default_factura,))
            r_fac = cursor.fetchone()
            if r_fac:
                id_default_factura = int(r_fac[0])
            else:
                cursor.execute(
                    """
                    INSERT INTO dbo.contenedor_factura (numero_factura, arribada, estado_tracking, fecha_creacion)
                    OUTPUT INSERTED.id_factura
                    VALUES (?, 1, 'PACKING_LIST', CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2))
                    """,
                    (default_factura,),
                )
                id_default_factura = int(cursor.fetchone()[0])

            cursor.execute("SELECT id_contenedor, numero_contenedor, codigo_secundario, id_factura, origen FROM dbo.contenedor")
            existing_by_code: Dict[str, Dict[str, Any]] = {}
            for r in cursor.fetchall():
                c_info_db = {
                    "id_contenedor": int(r[0]),
                    "id_factura": int(r[3]),
                    "origen": str(r[4]).strip() if r[4] else None,
                }
                if r[1]:
                    existing_by_code[_norm_code(str(r[1]))] = c_info_db
                if r[2]:
                    existing_by_code.setdefault(_norm_code(str(r[2])), c_info_db)

            cursor.execute("SELECT numero_factura, id_factura FROM dbo.contenedor_factura")
            existing_fac_map: Dict[str, int] = {str(r[0]).strip().upper(): int(r[1]) for r in cursor.fetchall()}
            placeholder_fac_ids: Set[int] = {id_default_factura}
            if "FACTURA_PROVISORIA" in existing_fac_map:
                placeholder_fac_ids.add(existing_fac_map["FACTURA_PROVISORIA"])

            def resolver_factura(invoice_val: Optional[str], eta_val: Optional[datetime.date], origen_val: Optional[str]) -> Optional[int]:
                if not invoice_val:
                    return None
                fac_clean = str(invoice_val).strip().upper()
                if fac_clean in existing_fac_map:
                    return existing_fac_map[fac_clean]
                is_arr = 1 if (eta_val and eta_val <= get_argentina_today()) else 0
                cursor.execute(
                    """
                    INSERT INTO dbo.contenedor_factura (numero_factura, origen, fecha_arribo_pais, arribada, estado_tracking, fecha_creacion)
                    OUTPUT INSERTED.id_factura
                    VALUES (?, ?, ?, ?, 'INBOUND_PLAN', CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2))
                    """,
                    (fac_clean, origen_val, eta_val, is_arr),
                )
                new_fac_id = int(cursor.fetchone()[0])
                existing_fac_map[fac_clean] = new_fac_id
                return new_fac_id

            cont_ids: Dict[str, int] = {}
            for num_cont in contenedor_map.keys():
                norm_c = _norm_code(num_cont)
                meta = contenedor_meta.get(num_cont, {})
                eta_val = meta.get("eta")
                invoice_val = meta.get("invoice_no")
                target_origen = default_origen or meta.get("origen")

                if norm_c in existing_by_code:
                    c_info = existing_by_code[norm_c]
                    cid = c_info["id_contenedor"]
                    cont_ids[num_cont] = cid
                    if target_origen and target_origen != c_info.get("origen"):
                        cursor.execute(
                            "UPDATE dbo.contenedor SET origen = ?, fecha_actualizacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2) WHERE id_contenedor = ?",
                            (target_origen, cid),
                        )
                        c_info["origen"] = target_origen

                    if eta_val:
                        cursor.execute(
                            "UPDATE dbo.contenedor SET fecha_eta = ?, fecha_actualizacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2) WHERE id_contenedor = ?",
                            (eta_val, cid),
                        )

                    if c_info["id_factura"] in placeholder_fac_ids:
                        invoice_fac_id = resolver_factura(invoice_val, eta_val, target_origen)
                        if invoice_fac_id is not None:
                            cursor.execute(
                                "UPDATE dbo.contenedor SET id_factura = ?, fecha_actualizacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2) WHERE id_contenedor = ?",
                                (invoice_fac_id, cid),
                            )
                            c_info["id_factura"] = invoice_fac_id

                    if eta_val and c_info["id_factura"] not in placeholder_fac_ids:
                        cursor.execute(
                            """
                            UPDATE dbo.contenedor_factura
                            SET fecha_arribo_pais = COALESCE(fecha_arribo_pais, ?),
                                arribada = CASE
                                    WHEN COALESCE(fecha_arribo_pais, ?) <= CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATE)
                                         AND ISNULL(estado_tracking, '') NOT IN ('CANCELL', 'CANCELLED', 'SIN EMBARQUE', 'NO SHIPMENT', 'VESSEL OMITE LCH')
                                    THEN 1 ELSE arribada END,
                                origen = COALESCE(origen, ?)
                            WHERE id_factura = ?
                            """,
                            (eta_val, eta_val, target_origen, c_info["id_factura"]),
                        )
                else:
                    target_fac_id = resolver_factura(invoice_val, eta_val, target_origen) or id_default_factura
                    cursor.execute(
                        """
                        INSERT INTO dbo.contenedor (numero_contenedor, id_factura, origen, fecha_eta, estado_operativo, fecha_creacion)
                        OUTPUT INSERTED.id_contenedor
                        VALUES (?, ?, ?, ?, 'DISPONIBLE', CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2))
                        """,
                        (num_cont.strip(), target_fac_id, target_origen, eta_val),
                    )
                    new_id = int(cursor.fetchone()[0])
                    cont_ids[num_cont] = new_id
                    existing_by_code[norm_c] = {
                        "id_contenedor": new_id,
                        "id_factura": target_fac_id,
                        "origen": target_origen,
                    }

            for num_cont, piezas in contenedor_map.items():
                id_cont = cont_ids[num_cont]
                cursor.execute("DELETE FROM dbo.contenedor_detalle WHERE id_contenedor = ?", (id_cont,))

                detected_origen: Optional[str] = None
                for item in piezas:
                    pn_factura = str(item["pn_factura"]).strip()
                    cant = Decimal(str(item["cantidad"]))
                    id_material = (
                        lookup.get(pn_factura.upper())
                        or lookup.get(_norm_code(pn_factura))
                        or self._resolve_to_bom_code(pn_factura, bom_mats)
                    )
                    if not id_material:
                        piezas_sin_mapeo += 1
                    if not detected_origen:
                        detected_origen = origen_by_pn.get(_norm_code(pn_factura))

                    cursor.execute(
                        """
                        INSERT INTO dbo.contenedor_detalle (id_contenedor, pn_factura, id_material, cantidad, fecha_creacion)
                        VALUES (?, ?, ?, ?, CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2))
                        """,
                        (id_cont, pn_factura, id_material, cant),
                    )
                    detalles_count += 1

                if not default_origen and detected_origen:
                    cursor.execute(
                        "UPDATE dbo.contenedor SET origen = COALESCE(origen, ?) WHERE id_contenedor = ?",
                        (detected_origen, id_cont),
                    )

            self._relink_all_contenedor_detalles(cursor)
            conn.commit()
            return {
                "contenedores_procesados": len(contenedor_map),
                "detalles_guardados": detalles_count,
                "piezas_sin_mapeo": piezas_sin_mapeo,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def get_contenedores_disponibles(
        self,
        arribados_only: bool = True,
        origen: Optional[str] = None,
        anio: Optional[int] = None,
        semana: Optional[int] = None,
    ) -> List[ContenedorOut]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT COUNT(1) FROM dbo.contenedor_detalle")
            has_packing_details = int(cursor.fetchone()[0] or 0) > 0

            sql = """
            SELECT c.id_contenedor, c.numero_contenedor, c.codigo_secundario,
                   c.id_factura, f.numero_factura, COALESCE(c.origen, f.origen) AS origen,
                   c.estado_operativo, COALESCE(f.fecha_arribo_pais, c.fecha_eta) AS fecha_arribo,
                   f.arribada, f.estado_tracking, c.fecha_eta
            FROM dbo.contenedor c
            INNER JOIN dbo.contenedor_factura f ON c.id_factura = f.id_factura
            WHERE c.estado_operativo IN ('DISPONIBLE', 'PLANIFICADO')
            """
            params: List[Any] = []

            if anio is not None and semana is not None:
                sql += """
                AND NOT EXISTS (
                    SELECT 1
                    FROM dbo.plan_traccion_detalle pd
                    INNER JOIN dbo.plan_traccion_semanal ps ON pd.id_plan = ps.id_plan
                    WHERE pd.id_contenedor = c.id_contenedor
                      AND ps.estado = 'Confirmado'
                      AND (ps.anio <> ? OR ps.semana <> ?)
                )
                """
                params.extend([anio, semana])
            else:
                sql += """
                AND NOT EXISTS (
                    SELECT 1
                    FROM dbo.plan_traccion_detalle pd
                    INNER JOIN dbo.plan_traccion_semanal ps ON pd.id_plan = ps.id_plan
                    WHERE pd.id_contenedor = c.id_contenedor
                      AND ps.estado = 'Confirmado'
                )
                """

            if has_packing_details:
                sql += " AND EXISTS (SELECT 1 FROM dbo.contenedor_detalle cd WHERE cd.id_contenedor = c.id_contenedor)"

            if arribados_only:
                sql += """
                AND (
                    f.arribada = 1
                    OR (
                        f.numero_factura IN ('SIN_FACTURA_SHIPMENT', 'FACTURA_PROVISORIA')
                        AND (c.fecha_eta IS NULL OR c.fecha_eta <= CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATE))
                    )
                    OR (
                        f.estado_tracking NOT IN ('CANCELL', 'CANCELLED', 'SIN EMBARQUE', 'NO SHIPMENT', 'VESSEL OMITE LCH')
                        AND f.fecha_arribo_pais IS NOT NULL
                        AND f.fecha_arribo_pais <= CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATE)
                    )
                )
                """
            if origen:
                sql += " AND UPPER(COALESCE(c.origen, f.origen)) = ?"
                params.append(origen.strip().upper())

            sql += " ORDER BY f.arribada DESC, COALESCE(f.fecha_arribo_pais, c.fecha_eta, '2099-12-31') ASC, c.numero_contenedor ASC"
            cursor.execute(sql, params)
            rows = cursor.fetchall()

            if not rows:
                return []

            cont_map: Dict[int, ContenedorOut] = {}
            cont_ids: List[int] = []
            for r in rows:
                c_id = int(r[0])
                cont_ids.append(c_id)
                num_fac = str(r[4]) if r[4] and r[4] not in ("FACTURA_PROVISORIA", "SIN_FACTURA_SHIPMENT") else None
                is_arr = bool(r[8]) if num_fac else (r[10] is None or r[10] <= get_argentina_today())
                cont_map[c_id] = ContenedorOut(
                    id_contenedor=c_id,
                    numero_contenedor=str(r[1]),
                    codigo_secundario=str(r[2]) if r[2] else None,
                    id_factura=int(r[3]),
                    numero_factura=num_fac,
                    origen=str(r[5]) if r[5] else None,
                    estado_operativo=str(r[6]),
                    fecha_arribo_pais=r[7],
                    arribada=is_arr,
                    detalles=[],
                )

            filas_detalle: List[Any] = []
            for i in range(0, len(cont_ids), _MAX_PARAMETROS_IN):
                lote = cont_ids[i:i + _MAX_PARAMETROS_IN]
                cursor.execute(
                    f"""
                    SELECT id_detalle, id_contenedor, pn_factura, id_material, cantidad
                    FROM dbo.contenedor_detalle
                    WHERE id_contenedor IN ({",".join("?" for _ in lote)})
                    ORDER BY id_contenedor, COALESCE(id_material, pn_factura)
                    """,
                    lote,
                )
                filas_detalle.extend(cursor.fetchall())
            for d in filas_detalle:
                c_id = int(d[1])
                if c_id in cont_map:
                    cont_map[c_id].detalles.append(
                        ContenedorDetalleOut(
                            id_detalle=int(d[0]),
                            id_contenedor=c_id,
                            pn_factura=str(d[2]),
                            id_material=str(d[3]) if d[3] else None,
                            cantidad=Decimal(str(d[4])),
                        )
                    )

            return list(cont_map.values())
        finally:
            cursor.close()
            conn.close()

    def get_plan_semanal(self, anio: int, semana: int, origen: str) -> Optional[PlanTraccionSemanalOut]:
        planes = self.get_planes_semana(anio, semana, origen)
        return planes[0] if planes else None

    def get_planes_semana(
        self,
        anio: int,
        semana: int,
        origen: Optional[str] = None,
    ) -> List[PlanTraccionSemanalOut]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            sql = """
                SELECT id_plan, anio, semana, origen, fecha_inicio_semana, fecha_fin_semana,
                       estado, id_usuario_creacion, id_usuario_confirmacion,
                       CONVERT(VARCHAR(30), fecha_creacion, 126),
                       CONVERT(VARCHAR(30), fecha_confirmacion, 126)
                FROM dbo.plan_traccion_semanal
                WHERE anio = ? AND semana = ?
            """
            params: List[Any] = [anio, semana]
            if origen is not None:
                sql += " AND origen = ?"
                params.append(origen.strip().upper())
            cursor.execute(sql + " ORDER BY origen", params)
            cabeceras = cursor.fetchall()
            if not cabeceras:
                return []

            ids = [int(r[0]) for r in cabeceras]
            placeholders = ",".join("?" for _ in ids)
            cursor.execute(
                f"""
                SELECT pd.id_plan, pd.id_contenedor, c.numero_contenedor, pd.fecha_asignada,
                       pd.dia_semana, pd.orden_dia, pd.observaciones,
                       COALESCE(c.origen, f.origen) AS origen
                FROM dbo.plan_traccion_detalle pd
                INNER JOIN dbo.contenedor c ON pd.id_contenedor = c.id_contenedor
                LEFT JOIN dbo.contenedor_factura f ON f.id_factura = c.id_factura
                WHERE pd.id_plan IN ({placeholders})
                ORDER BY pd.dia_semana ASC, pd.orden_dia ASC
                """,
                ids,
            )
            detalles_por_plan: Dict[int, List[PlanTraccionDetalleItem]] = {i: [] for i in ids}
            for d in cursor.fetchall():
                detalles_por_plan[int(d[0])].append(
                    PlanTraccionDetalleItem(
                        id_contenedor=d[1],
                        numero_contenedor=d[2],
                        fecha_asignada=d[3],
                        dia_semana=d[4],
                        orden_dia=d[5],
                        observaciones=d[6],
                        origen=str(d[7]).strip().upper() if d[7] else None,
                    )
                )

            return [
                PlanTraccionSemanalOut(
                    id_plan=int(r[0]),
                    anio=r[1],
                    semana=r[2],
                    origen=str(r[3]).strip().upper() if r[3] else None,
                    fecha_inicio_semana=r[4],
                    fecha_fin_semana=r[5],
                    estado=r[6],
                    id_usuario_creacion=r[7],
                    id_usuario_confirmacion=r[8],
                    fecha_creacion=r[9] or "",
                    fecha_confirmacion=r[10],
                    detalles=detalles_por_plan[int(r[0])],
                )
                for r in cabeceras
            ]
        finally:
            cursor.close()
            conn.close()

    def save_plan_semanal(
        self,
        plan: PlanTraccionSemanalCreate,
        id_usuario: int,
    ) -> PlanTraccionSemanalOut:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        origen_plan = plan.origen.strip().upper()
        try:
            cursor.execute(
                "SELECT id_plan, estado FROM dbo.plan_traccion_semanal WHERE anio = ? AND semana = ? AND origen = ?",
                (plan.anio, plan.semana, origen_plan),
            )
            existing = cursor.fetchone()

            if existing:
                id_plan = existing[0]
                estado = existing[1]
                if estado == "Confirmado":
                    raise ValueError(f"El plan {origen_plan} de la semana {plan.semana}/{plan.anio} ya está Confirmado y no se puede sobrescribir.")

                cursor.execute(
                    """
                    UPDATE dbo.plan_traccion_semanal
                    SET fecha_inicio_semana = ?, fecha_fin_semana = ?
                    WHERE id_plan = ?
                    """,
                    (plan.fecha_inicio_semana, plan.fecha_fin_semana, id_plan),
                )
                cursor.execute("DELETE FROM dbo.plan_traccion_detalle WHERE id_plan = ?", (id_plan,))
            else:
                cursor.execute(
                    """
                    INSERT INTO dbo.plan_traccion_semanal (anio, semana, origen, fecha_inicio_semana, fecha_fin_semana, estado, id_usuario_creacion, fecha_creacion)
                    OUTPUT INSERTED.id_plan
                    VALUES (?, ?, ?, ?, ?, 'Borrador', ?, CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2))
                    """,
                    (plan.anio, plan.semana, origen_plan, plan.fecha_inicio_semana, plan.fecha_fin_semana, id_usuario),
                )
                id_plan = cursor.fetchone()[0]

            for item in plan.detalles:
                cursor.execute(
                    """
                    SELECT TOP 1 c.numero_contenedor, ps.semana, ps.anio
                    FROM dbo.plan_traccion_detalle pd
                    INNER JOIN dbo.plan_traccion_semanal ps ON pd.id_plan = ps.id_plan
                    INNER JOIN dbo.contenedor c ON pd.id_contenedor = c.id_contenedor
                    WHERE pd.id_contenedor = ?
                      AND ps.estado = 'Confirmado'
                      AND (ps.anio <> ? OR ps.semana <> ?)
                    """,
                    (item.id_contenedor, plan.anio, plan.semana),
                )
                conf_dup = cursor.fetchone()
                if conf_dup:
                    raise ValueError(
                        f"El contenedor {conf_dup[0]} ya fue confirmado en la semana {conf_dup[1]}/{conf_dup[2]} y no puede asignarse dos veces."
                    )

                cursor.execute(
                    """
                    INSERT INTO dbo.plan_traccion_detalle (id_plan, id_contenedor, fecha_asignada, dia_semana, orden_dia, observaciones)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        id_plan,
                        item.id_contenedor,
                        item.fecha_asignada,
                        item.dia_semana,
                        item.orden_dia,
                        item.observaciones,
                    ),
                )

            conn.commit()
            cursor.close()
            conn.close()
            saved = self.get_plan_semanal(plan.anio, plan.semana, origen_plan)
            if not saved:
                raise RuntimeError("Error al recuperar el plan semanal guardado.")
            return saved
        except Exception:
            conn.rollback()
            cursor.close()
            conn.close()
            raise

    def get_cabecera_plan(self, id_plan: int) -> Optional[Tuple[int, int, datetime.date]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "SELECT anio, semana, fecha_inicio_semana FROM dbo.plan_traccion_semanal WHERE id_plan = ?",
                (id_plan,),
            )
            r = cursor.fetchone()
            return (int(r[0]), int(r[1]), r[2]) if r else None
        finally:
            cursor.close()
            conn.close()

    def confirm_plan_semanal(
        self,
        id_plan: int,
        id_usuario: int,
        rango_uso: Tuple[datetime.date, datetime.date],
        validar_cupos: Callable[
            [List[Tuple[datetime.date, int, Optional[str]]], List[ReglaTraccionOrigen], List[UsoMensualOrigen]], None
        ],
    ) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "EXEC sp_getapplock @Resource = 'confirmar_plan_traccion', @LockMode = 'Exclusive', @LockOwner = 'Transaction', @LockTimeout = 15000"
            )
            cursor.execute(
                "SELECT anio, semana FROM dbo.plan_traccion_semanal WITH (UPDLOCK) WHERE id_plan = ? AND estado = 'Borrador'",
                (id_plan,),
            )
            cabecera = cursor.fetchone()
            if not cabecera:
                conn.rollback()
                return False

            cursor.execute(
                """
                SELECT pd.fecha_asignada, pd.orden_dia, UPPER(COALESCE(c.origen, f.origen))
                FROM dbo.plan_traccion_detalle pd
                INNER JOIN dbo.contenedor c ON c.id_contenedor = pd.id_contenedor
                LEFT JOIN dbo.contenedor_factura f ON f.id_factura = c.id_factura
                WHERE pd.id_plan = ?
                """,
                (id_plan,),
            )
            detalles = [(r[0], int(r[1]), str(r[2]).strip() if r[2] else None) for r in cursor.fetchall()]
            validar_cupos(
                detalles,
                self._leer_reglas_traccion(cursor),
                self._leer_uso_mensual_externo(cursor, int(cabecera[0]), int(cabecera[1]), rango_uso[0], rango_uso[1]),
            )

            cursor.execute(
                """
                SELECT TOP 1 c.numero_contenedor, ps.semana, ps.anio
                FROM dbo.plan_traccion_detalle pd
                INNER JOIN dbo.contenedor c ON c.id_contenedor = pd.id_contenedor
                INNER JOIN dbo.plan_traccion_detalle otro WITH (UPDLOCK, HOLDLOCK)
                    ON otro.id_contenedor = pd.id_contenedor AND otro.id_plan <> pd.id_plan
                INNER JOIN dbo.plan_traccion_semanal ps ON ps.id_plan = otro.id_plan
                WHERE pd.id_plan = ? AND ps.estado = 'Confirmado'
                """,
                (id_plan,),
            )
            conf_dup = cursor.fetchone()
            if conf_dup:
                raise ValueError(
                    f"El contenedor {conf_dup[0]} ya fue confirmado en la semana {conf_dup[1]}/{conf_dup[2]} y no puede asignarse dos veces."
                )

            cursor.execute(
                """
                UPDATE dbo.plan_traccion_semanal
                SET estado = 'Confirmado',
                    id_usuario_confirmacion = ?,
                    fecha_confirmacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)
                WHERE id_plan = ? AND estado = 'Borrador'
                """,
                (id_usuario, id_plan),
            )
            updated = cursor.rowcount > 0

            if updated:
                cursor.execute(
                    """
                    UPDATE dbo.contenedor
                    SET estado_operativo = 'PLANIFICADO'
                    WHERE id_contenedor IN (
                        SELECT id_contenedor FROM dbo.plan_traccion_detalle WHERE id_plan = ?
                    )
                    """,
                    (id_plan,),
                )

            conn.commit()
            return updated
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def get_datos_exportacion_plan(
        self,
        anio: int,
        semana: int,
        origen: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            sql_planes = """
                SELECT id_plan, anio, semana, fecha_inicio_semana, fecha_fin_semana, estado, origen
                FROM dbo.plan_traccion_semanal
                WHERE anio = ? AND semana = ?
            """
            params_planes: List[Any] = [anio, semana]
            if origen:
                sql_planes += " AND origen = ?"
                params_planes.append(origen.strip().upper())
            cursor.execute(sql_planes + " ORDER BY origen", params_planes)
            planes = cursor.fetchall()
            if not planes:
                return None

            ids_plan = [int(p[0]) for p in planes]
            r_plan = planes[0]
            estado_txt = (
                str(r_plan[5])
                if len(planes) == 1
                else ", ".join(f"{p[6] or 'S/O'}: {p[5]}" for p in planes)
            )
            plan_info: Dict[str, Any] = {
                "id_plan": ids_plan[0],
                "anio": int(r_plan[1]),
                "semana": int(r_plan[2]),
                "fecha_inicio_semana": r_plan[3],
                "fecha_fin_semana": r_plan[4],
                "estado": estado_txt,
                "origen": str(r_plan[6]) if len(planes) == 1 and r_plan[6] else None,
            }
            placeholders_plan = ",".join("?" for _ in ids_plan)

            cursor.execute(
                f"""
                SELECT pd.id_contenedor, c.numero_contenedor, pd.fecha_asignada,
                       pd.dia_semana, pd.orden_dia, pd.observaciones,
                       COALESCE(c.origen, f.origen) AS origen,
                       f.numero_factura, f.vessel, f.orden_compra, COALESCE(f.fecha_arribo_pais, c.fecha_eta),
                       f.estado_tracking,
                       CASE
                           WHEN f.numero_factura IN ('SIN_FACTURA_SHIPMENT', 'FACTURA_PROVISORIA')
                           THEN CASE WHEN c.fecha_eta IS NULL OR c.fecha_eta <= CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATE) THEN 1 ELSE 0 END
                           ELSE f.arribada
                       END
                FROM dbo.plan_traccion_detalle pd
                INNER JOIN dbo.contenedor c ON pd.id_contenedor = c.id_contenedor
                LEFT JOIN dbo.contenedor_factura f ON c.id_factura = f.id_factura
                WHERE pd.id_plan IN ({placeholders_plan})
                ORDER BY pd.dia_semana ASC, pd.orden_dia ASC
                """,
                ids_plan,
            )
            rows_cont = cursor.fetchall()
            contenedores: List[Dict[str, Any]] = []
            cont_ids: List[int] = []

            for r in rows_cont:
                cid = int(r[0])
                cont_ids.append(cid)
                contenedores.append({
                    "id_contenedor": cid,
                    "numero_contenedor": str(r[1]).strip(),
                    "fecha_asignada": r[2],
                    "dia_semana": int(r[3]),
                    "orden_dia": int(r[4]),
                    "observaciones": str(r[5] or "").strip(),
                    "origen": str(r[6] or "").strip() or None,
                    "numero_factura": str(r[7] or "").strip() or None,
                    "vessel": str(r[8] or "").strip() or None,
                    "orden_compra": str(r[9] or "").strip() or None,
                    "fecha_arribo_pais": r[10],
                    "estado_tracking": str(r[11] or "").strip() or None,
                    "arribada": bool(r[12]),
                    "piezas": [],
                })

            if cont_ids:
                placeholders = ",".join(["?"] * len(cont_ids))
                cursor.execute(
                    f"""
                    SELECT cd.id_contenedor, cd.pn_factura, cd.id_material,
                           m.nombre, COALESCE(m.unidad, 'UN'), cd.cantidad
                    FROM dbo.contenedor_detalle cd
                    LEFT JOIN dbo.material m ON cd.id_material = m.id_material
                    WHERE cd.id_contenedor IN ({placeholders})
                    ORDER BY cd.id_contenedor, COALESCE(cd.id_material, cd.pn_factura)
                    """,
                    cont_ids,
                )
                piezas_by_cont: Dict[int, List[Dict[str, Any]]] = {cid: [] for cid in cont_ids}
                for r in cursor.fetchall():
                    c_id = int(r[0])
                    piezas_by_cont[c_id].append({
                        "pn_factura": str(r[1]).strip(),
                        "id_material": str(r[2] or "").strip() or None,
                        "nombre_material": str(r[3] or "").strip() or str(r[2] or r[1]),
                        "unidad": str(r[4] or "UN").strip(),
                        "cantidad": Decimal(str(r[5] or 0)),
                    })

                for c in contenedores:
                    c["piezas"] = piezas_by_cont.get(c["id_contenedor"], [])

            plan_info["contenedores"] = contenedores
            return plan_info
        finally:
            cursor.close()
            conn.close()

    @staticmethod
    def _leer_reglas_traccion(cursor: pyodbc.Cursor) -> List[ReglaTraccionOrigen]:
        cursor.execute(
            """
            SELECT origen, periodo, cantidad_max
            FROM dbo.regla_traccion_origen
            ORDER BY origen,
                     CASE periodo WHEN 'DIARIO' THEN 1 WHEN 'SEMANAL' THEN 2 ELSE 3 END
            """
        )
        return [
            ReglaTraccionOrigen(origen=str(r[0]).strip(), periodo=str(r[1]).strip(), cantidad_max=int(r[2]))
            for r in cursor.fetchall()
        ]

    def get_reglas_traccion(self) -> List[ReglaTraccionOrigen]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            return self._leer_reglas_traccion(cursor)
        finally:
            cursor.close()
            conn.close()

    def replace_reglas_traccion(self, reglas: List[ReglaTraccionOrigen]) -> None:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("DELETE FROM dbo.regla_traccion_origen")
            if reglas:
                cursor.executemany(
                    """
                    INSERT INTO dbo.regla_traccion_origen (origen, periodo, cantidad_max, fecha_actualizacion)
                    VALUES (?, ?, ?, CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2))
                    """,
                    [(r.origen.strip().upper(), r.periodo, r.cantidad_max) for r in reglas],
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def get_origenes_contenedores(self, ids: List[int]) -> Dict[int, Optional[str]]:
        if not ids:
            return {}
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            origenes: Dict[int, Optional[str]] = {}
            for i in range(0, len(ids), _MAX_PARAMETROS_IN):
                lote = ids[i:i + _MAX_PARAMETROS_IN]
                cursor.execute(
                    f"""
                    SELECT c.id_contenedor, COALESCE(c.origen, f.origen)
                    FROM dbo.contenedor c
                    LEFT JOIN dbo.contenedor_factura f ON f.id_factura = c.id_factura
                    WHERE c.id_contenedor IN ({",".join("?" for _ in lote)})
                    """,
                    lote,
                )
                for r in cursor.fetchall():
                    origenes[int(r[0])] = str(r[1]).strip().upper() if r[1] else None
            return origenes
        finally:
            cursor.close()
            conn.close()

    @staticmethod
    def _leer_uso_mensual_externo(
        cursor: pyodbc.Cursor,
        anio: int,
        semana: int,
        fecha_desde: datetime.date,
        fecha_hasta: datetime.date,
    ) -> List[UsoMensualOrigen]:
        cursor.execute(
            """
            SELECT UPPER(COALESCE(c.origen, f.origen)) AS origen,
                   YEAR(pd.fecha_asignada), MONTH(pd.fecha_asignada), COUNT(*)
            FROM dbo.plan_traccion_detalle pd
            INNER JOIN dbo.plan_traccion_semanal ps ON ps.id_plan = pd.id_plan
            INNER JOIN dbo.contenedor c ON c.id_contenedor = pd.id_contenedor
            LEFT JOIN dbo.contenedor_factura f ON f.id_factura = c.id_factura
            WHERE ps.estado = 'Confirmado'
              AND (ps.anio <> ? OR ps.semana <> ?)
              AND pd.fecha_asignada >= ? AND pd.fecha_asignada <= ?
              AND COALESCE(c.origen, f.origen) IS NOT NULL
            GROUP BY UPPER(COALESCE(c.origen, f.origen)), YEAR(pd.fecha_asignada), MONTH(pd.fecha_asignada)
            """,
            (anio, semana, fecha_desde, fecha_hasta),
        )
        return [
            UsoMensualOrigen(origen=str(r[0]).strip(), anio=int(r[1]), mes=int(r[2]), cantidad=int(r[3]))
            for r in cursor.fetchall()
        ]

    def get_uso_mensual_externo(
        self,
        anio: int,
        semana: int,
        fecha_desde: datetime.date,
        fecha_hasta: datetime.date,
    ) -> List[UsoMensualOrigen]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            return self._leer_uso_mensual_externo(cursor, anio, semana, fecha_desde, fecha_hasta)
        finally:
            cursor.close()
            conn.close()
