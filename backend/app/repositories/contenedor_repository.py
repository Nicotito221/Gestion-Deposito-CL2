import datetime
from decimal import Decimal
import re
from typing import Any, Dict, List, Optional, Set, Tuple
import pyodbc

from app.core.config import get_db_connection
from app.schemas.contenedor import (
    ContenedorDetalleOut,
    ContenedorOut,
    ContenedorPnConversionOut,
    PlanTraccionDetalleItem,
    PlanTraccionSemanalCreate,
    PlanTraccionSemanalOut,
)


def _norm_code(val: Optional[str]) -> str:
    if not val:
        return ""
    return re.sub(r"[\s\-_]+", "", val.strip().upper())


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
        return clean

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
            resolved_mat = self._resolve_to_bom_code(id_m, bom_mats) or self._resolve_to_bom_code(pn_f, bom_mats)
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
        updated_count = 0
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
            if matched and matched != current_mat:
                cursor.execute(
                    "UPDATE dbo.contenedor_detalle SET id_material = ? WHERE id_detalle = ?",
                    (matched, id_det),
                )
                updated_count += 1

            if id_cont not in cont_origen_detected:
                orig_cand = origen_by_pn.get(_norm_code(pn_f)) or (
                    origen_by_pn.get(_norm_code(matched)) if matched else None
                )
                if orig_cand:
                    cont_origen_detected[id_cont] = orig_cand

        for id_cont, orig_val in cont_origen_detected.items():
            cursor.execute(
                "UPDATE dbo.contenedor SET origen = ? WHERE id_contenedor = ? AND origen IS NULL",
                (orig_val, id_cont),
            )

        return updated_count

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
        default_factura: str = "SIN_FACTURA_SHIPMENT",
    ) -> Dict[str, int]:
        if not contenedor_map:
            return {"contenedores_procesados": 0, "detalles_guardados": 0, "piezas_sin_mapeo": 0}

        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        detalles_count = 0
        piezas_sin_mapeo = 0

        try:
            bom_mats = self._build_bom_material_lookup(cursor)
            cursor.execute("SELECT pn_factura, id_material, origen FROM dbo.contenedor_pn_conversion WHERE activo = 1")
            lookup: Dict[str, str] = {}
            origen_by_pn: Dict[str, str] = {}
            for r in cursor.fetchall():
                pn_f = str(r[0] or "").strip()
                id_m = str(r[1] or "").strip()
                orig = str(r[2] or "").strip()
                resolved_mat = self._resolve_to_bom_code(id_m, bom_mats) or self._resolve_to_bom_code(pn_f, bom_mats)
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

            cursor.execute("SELECT id_contenedor, numero_contenedor, codigo_secundario FROM dbo.contenedor")
            existing_by_code: Dict[str, int] = {}
            for r in cursor.fetchall():
                cid = int(r[0])
                if r[1]:
                    existing_by_code[_norm_code(str(r[1]))] = cid
                if r[2]:
                    existing_by_code[_norm_code(str(r[2]))] = cid

            cont_ids: Dict[str, int] = {}
            for num_cont in contenedor_map.keys():
                norm_c = _norm_code(num_cont)
                if norm_c in existing_by_code:
                    cont_ids[num_cont] = existing_by_code[norm_c]
                else:
                    cursor.execute(
                        """
                        INSERT INTO dbo.contenedor (numero_contenedor, id_factura, estado_operativo, fecha_creacion)
                        OUTPUT INSERTED.id_contenedor
                        VALUES (?, ?, 'DISPONIBLE', CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2))
                        """,
                        (num_cont.strip(), id_default_factura),
                    )
                    new_id = int(cursor.fetchone()[0])
                    cont_ids[num_cont] = new_id
                    existing_by_code[norm_c] = new_id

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

                if detected_origen:
                    cursor.execute(
                        "UPDATE dbo.contenedor SET origen = COALESCE(origen, ?) WHERE id_contenedor = ?",
                        (detected_origen, id_cont),
                    )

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
            self._relink_all_contenedor_detalles(cursor)
            conn.commit()

            cursor.execute("SELECT COUNT(1) FROM dbo.contenedor_detalle")
            has_packing_details = int(cursor.fetchone()[0] or 0) > 0

            sql = """
            SELECT c.id_contenedor, c.numero_contenedor, c.codigo_secundario,
                   c.id_factura, f.numero_factura, COALESCE(c.origen, f.origen) AS origen,
                   c.estado_operativo, f.fecha_arribo_pais, f.arribada, f.estado_tracking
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
                    OR f.numero_factura = 'SIN_FACTURA_SHIPMENT'
                    OR f.numero_factura = 'FACTURA_PROVISORIA'
                    OR (f.estado_tracking NOT IN ('CANCELL', 'CANCELLED', 'SIN EMBARQUE', 'NO SHIPMENT', 'VESSEL OMITE LCH') AND f.fecha_arribo_pais IS NOT NULL)
                )
                """
            if origen:
                sql += """
                AND (
                    c.origen = ?
                    OR f.origen = ?
                    OR EXISTS (
                        SELECT 1
                        FROM dbo.contenedor_detalle cd_o
                        INNER JOIN dbo.contenedor_pn_conversion conv_o
                            ON (conv_o.pn_factura = cd_o.pn_factura OR conv_o.id_material = cd_o.id_material)
                        WHERE cd_o.id_contenedor = c.id_contenedor
                          AND conv_o.origen = ?
                          AND conv_o.activo = 1
                    )
                )
                """
                params.extend([origen, origen, origen])

            sql += " ORDER BY f.arribada DESC, COALESCE(f.fecha_arribo_pais, '2099-12-31') ASC, c.numero_contenedor ASC"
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
                is_arr = bool(r[8]) if num_fac else True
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

            placeholders = ",".join("?" for _ in cont_ids)
            sql_detalles = f"""
            SELECT id_detalle, id_contenedor, pn_factura, id_material, cantidad
            FROM dbo.contenedor_detalle
            WHERE id_contenedor IN ({placeholders})
            ORDER BY id_contenedor, COALESCE(id_material, pn_factura)
            """
            cursor.execute(sql_detalles, cont_ids)
            for d in cursor.fetchall():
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

    def get_plan_semanal(self, anio: int, semana: int) -> Optional[PlanTraccionSemanalOut]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT id_plan, anio, semana, fecha_inicio_semana, fecha_fin_semana,
                       estado, id_usuario_creacion, id_usuario_confirmacion,
                       CONVERT(VARCHAR(30), fecha_creacion, 126),
                       CONVERT(VARCHAR(30), fecha_confirmacion, 126)
                FROM dbo.plan_traccion_semanal
                WHERE anio = ? AND semana = ?
                """,
                (anio, semana),
            )
            r = cursor.fetchone()
            if not r:
                return None

            id_plan = r[0]
            cursor.execute(
                """
                SELECT pd.id_contenedor, c.numero_contenedor, pd.fecha_asignada,
                       pd.dia_semana, pd.orden_dia, pd.observaciones
                FROM dbo.plan_traccion_detalle pd
                INNER JOIN dbo.contenedor c ON pd.id_contenedor = c.id_contenedor
                WHERE pd.id_plan = ?
                ORDER BY pd.dia_semana ASC, pd.orden_dia ASC
                """,
                (id_plan,),
            )
            detalles: List[PlanTraccionDetalleItem] = []
            for d in cursor.fetchall():
                detalles.append(
                    PlanTraccionDetalleItem(
                        id_contenedor=d[0],
                        numero_contenedor=d[1],
                        fecha_asignada=d[2],
                        dia_semana=d[3],
                        orden_dia=d[4],
                        observaciones=d[5],
                    )
                )

            return PlanTraccionSemanalOut(
                id_plan=id_plan,
                anio=r[1],
                semana=r[2],
                fecha_inicio_semana=r[3],
                fecha_fin_semana=r[4],
                estado=r[5],
                id_usuario_creacion=r[6],
                id_usuario_confirmacion=r[7],
                fecha_creacion=r[8] or "",
                fecha_confirmacion=r[9],
                detalles=detalles,
            )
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
        try:
            cursor.execute(
                "SELECT id_plan, estado FROM dbo.plan_traccion_semanal WHERE anio = ? AND semana = ?",
                (plan.anio, plan.semana),
            )
            existing = cursor.fetchone()

            if existing:
                id_plan = existing[0]
                estado = existing[1]
                if estado == "Confirmado":
                    raise ValueError(f"El plan para la semana {plan.semana}/{plan.anio} ya está Confirmado y no se puede sobrescribir.")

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
                    INSERT INTO dbo.plan_traccion_semanal (anio, semana, fecha_inicio_semana, fecha_fin_semana, estado, id_usuario_creacion, fecha_creacion)
                    OUTPUT INSERTED.id_plan
                    VALUES (?, ?, ?, ?, 'Borrador', ?, CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2))
                    """,
                    (plan.anio, plan.semana, plan.fecha_inicio_semana, plan.fecha_fin_semana, id_usuario),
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
            saved = self.get_plan_semanal(plan.anio, plan.semana)
            if not saved:
                raise RuntimeError("Error al recuperar el plan semanal guardado.")
            return saved
        except Exception:
            conn.rollback()
            cursor.close()
            conn.close()
            raise

    def confirm_plan_semanal(self, id_plan: int, id_usuario: int) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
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
