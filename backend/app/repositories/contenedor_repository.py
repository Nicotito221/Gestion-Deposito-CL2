import datetime
from decimal import Decimal
from typing import Any, Callable, Dict, Iterable, List, NamedTuple, Optional, Sequence, Set, Tuple
import pyodbc

from app.core.codigos import normalizar_codigo
from app.core.config import get_db_connection
from app.core.time import SQL_AHORA_AR, SQL_HOY_AR, get_argentina_today
from app.repositories.sql_utils import MAX_PARAMETROS_IN, en_lotes, lotes_in
from app.schemas.contenedor import (
    FACTURAS_PROVISORIAS,
    PALABRAS_SIN_ARRIBO,
    VENTANA_DIAS_DEFAULT,
    ContenedorDetalleOut,
    ContenedorGestionOut,
    ContenedorOut,
    ContenedorPnConversionOut,
    PlanTraccionDetalleItem,
    PlanTraccionSemanalCreate,
    PlanTraccionSemanalOut,
    ReglaTraccionOrigen,
    UsoMensualOrigen,
    VentanaOrigen,
)


_SQL_FACTURAS_PROVISORIAS = "(" + ", ".join(f"'{n}'" for n in FACTURAS_PROVISORIAS) + ")"
_SQL_ESTADO = "UPPER(ISNULL(COALESCE(c.estado_tracking, f.estado_tracking), ''))"
_SQL_PROVISORIA = f"CASE WHEN f.numero_factura IN {_SQL_FACTURAS_PROVISORIAS} THEN 1 ELSE 0 END"
_SQL_FECHA_ARRIBO = (
    f"COALESCE(c.fecha_eta_shipment, c.fecha_eta, "
    f"CASE WHEN f.numero_factura IN {_SQL_FACTURAS_PROVISORIAS} THEN NULL ELSE f.fecha_arribo_pais END)"
)
_SQL_CANCELADO = (
    "CASE WHEN " + " OR ".join(f"{_SQL_ESTADO} LIKE '%{p}%'" for p in PALABRAS_SIN_ARRIBO) + " THEN 1 ELSE 0 END"
)
_SQL_YA_ARRIBO = (
    f"CASE WHEN {_SQL_ESTADO} LIKE '%ARRIVED%' THEN 1 "
    f"WHEN {_SQL_FECHA_ARRIBO} IS NULL AND f.numero_factura IN {_SQL_FACTURAS_PROVISORIAS} THEN 1 ELSE 0 END"
)
_SQL_DISPONIBILIDAD = f"""
    SELECT c.id_contenedor, c.numero_contenedor, c.codigo_secundario, c.id_factura, f.numero_factura,
           UPPER(LTRIM(RTRIM(COALESCE(c.origen, f.origen)))) AS origen,
           c.estado_operativo,
           {_SQL_FECHA_ARRIBO} AS fecha_arribo,
           {_SQL_PROVISORIA} AS provisoria,
           {_SQL_YA_ARRIBO} AS ya_arribo,
           {_SQL_CANCELADO} AS cancelado,
           c.desactivado,
           COALESCE(c.estado_tracking, f.estado_tracking) AS estado_tracking,
           COALESCE(c.vessel, f.vessel) AS vessel
    FROM dbo.contenedor c
    INNER JOIN dbo.contenedor_factura f ON f.id_factura = c.id_factura
"""


class LineaFactura(NamedTuple):
    id_factura: int
    numero_factura: str
    id_contenedor: int
    origen: Optional[str]
    id_material: Optional[str]
    pn_factura: str
    cantidad: Decimal
    fecha_arribo: Optional[datetime.date]


class Disponibilidad(NamedTuple):
    origen: Optional[str]
    disponible_desde: Optional[datetime.date]
    sin_eta: bool
    cancelado: bool
    desactivado: bool = False


class MapaMateriales:
    def __init__(self, bom_mats: Set[str], conversiones: Iterable[Sequence[Any]]) -> None:
        self.bom_mats = bom_mats
        self.bom_norm: Dict[str, str] = {}
        for m in sorted(bom_mats):
            self.bom_norm.setdefault(normalizar_codigo(m), m)
        self.lookup: Dict[str, str] = {}
        self.origen_por_pn: Dict[str, str] = {}
        for r in conversiones:
            pn_f = str(r[0] or "").strip()
            id_m = str(r[1] or "").strip()
            orig = str(r[2] or "").strip()
            resuelto = self.bom(id_m) or self.bom(pn_f) or id_m or None
            for codigo in (pn_f, id_m):
                if not codigo:
                    continue
                if resuelto:
                    self.lookup[codigo.upper()] = resuelto
                    self.lookup[normalizar_codigo(codigo)] = resuelto
                if orig:
                    self.origen_por_pn[normalizar_codigo(codigo)] = orig

    def bom(self, raw_code: Optional[str]) -> Optional[str]:
        clean = (raw_code or "").strip()
        if not clean:
            return None
        if clean in self.bom_mats:
            return clean
        por_norma = self.bom_norm.get(normalizar_codigo(clean))
        if por_norma:
            return por_norma
        if len(clean) > 3 and clean[-3] == "-":
            base = clean[:-3]
            if base in self.bom_mats:
                return base
            return self.bom_norm.get(normalizar_codigo(base))
        return None

    def material(self, pn: str) -> Optional[str]:
        return self.lookup.get(pn.upper()) or self.lookup.get(normalizar_codigo(pn)) or self.bom(pn)

    def origen(self, pn: str, material: Optional[str]) -> Optional[str]:
        return self.origen_por_pn.get(normalizar_codigo(pn)) or (
            self.origen_por_pn.get(normalizar_codigo(material)) if material else None
        )


class ContenedorRepository:
    def __init__(self, connection_factory=get_db_connection) -> None:
        self._get_connection = connection_factory

    def _build_bom_material_lookup(self, cursor: pyodbc.Cursor) -> Set[str]:
        cursor.execute(
            """
            SELECT id_material FROM dbo.material
            UNION
            SELECT id_material_insumo FROM dbo.bom_explosion_plana WHERE id_material_insumo IS NOT NULL
            """
        )
        return {str(r[0]).strip() for r in cursor.fetchall() if r[0]}

    def _mapa_materiales(self, cursor: pyodbc.Cursor) -> "MapaMateriales":
        bom_mats = self._build_bom_material_lookup(cursor)
        cursor.execute("SELECT pn_factura, id_material, origen FROM dbo.contenedor_pn_conversion WHERE activo = 1")
        return MapaMateriales(bom_mats, cursor.fetchall())

    def upsert_pn_conversions(self, rows: List[Dict[str, Any]]) -> Dict[str, int]:
        unicos: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            pn = str(row.get("pn_factura") or "").strip()
            if pn:
                unicos[pn] = row
        if not unicos:
            return {"insertados": 0, "actualizados": 0}

        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        insertados = 0
        actualizados = 0
        filas = [(pn, r.get("id_material"), r.get("sd"), r.get("origen")) for pn, r in unicos.items()]
        try:
            for valores, params in en_lotes(
                filas, "(?, CAST(? AS VARCHAR(100)), CAST(? AS VARCHAR(50)), CAST(? AS VARCHAR(50)))"
            ):
                cursor.execute(
                    f"""
                    SET NOCOUNT ON;
                    DECLARE @acciones TABLE (accion NVARCHAR(10));
                    MERGE dbo.contenedor_pn_conversion AS target
                    USING (VALUES {valores}) AS source (pn_factura, id_material, sd, origen)
                    ON target.pn_factura = source.pn_factura
                    WHEN MATCHED THEN
                        UPDATE SET
                            target.id_material = COALESCE(source.id_material, target.id_material),
                            target.sd = COALESCE(source.sd, target.sd),
                            target.origen = COALESCE(source.origen, target.origen),
                            target.fecha_actualizacion = {SQL_AHORA_AR}
                    WHEN NOT MATCHED THEN
                        INSERT (pn_factura, id_material, sd, origen, activo, fecha_creacion)
                        VALUES (source.pn_factura, source.id_material, source.sd, source.origen, 1, {SQL_AHORA_AR})
                    OUTPUT $action INTO @acciones;
                    SELECT
                        COALESCE(SUM(CASE WHEN accion = 'INSERT' THEN 1 ELSE 0 END), 0),
                        COALESCE(SUM(CASE WHEN accion = 'UPDATE' THEN 1 ELSE 0 END), 0)
                    FROM @acciones;
                    """,
                    params,
                )
                conteo = cursor.fetchone()
                insertados += int(conteo[0])
                actualizados += int(conteo[1])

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
        mapa = self._mapa_materiales(cursor)
        cursor.execute(
            """
            SELECT d.id_detalle, d.id_contenedor, d.pn_factura, d.id_material
            FROM dbo.contenedor_detalle d
            INNER JOIN dbo.contenedor c ON c.id_contenedor = d.id_contenedor
            WHERE c.estado_operativo IN ('DISPONIBLE', 'PLANIFICADO')
            """
        )
        cambios_material: List[Tuple[int, Optional[str]]] = []
        cont_origen_detected: Dict[int, str] = {}

        for d in cursor.fetchall():
            id_cont = int(d[1])
            pn_f = str(d[2] or "").strip()
            current_mat = str(d[3] or "").strip() if d[3] else None
            matched = mapa.material(pn_f)
            if matched != current_mat:
                cambios_material.append((int(d[0]), matched))
            if id_cont not in cont_origen_detected:
                orig_cand = mapa.origen(pn_f, matched)
                if orig_cand:
                    cont_origen_detected[id_cont] = orig_cand

        for valores, params in en_lotes(cambios_material, "(?, CAST(? AS VARCHAR(100)))"):
            cursor.execute(
                f"""
                UPDATE d SET id_material = v.id_material
                FROM dbo.contenedor_detalle d
                INNER JOIN (VALUES {valores}) AS v (id_detalle, id_material) ON v.id_detalle = d.id_detalle
                """,
                params,
            )
        for valores, params in en_lotes(list(cont_origen_detected.items()), "(?, ?)"):
            cursor.execute(
                f"""
                UPDATE c SET origen = v.origen
                FROM dbo.contenedor c
                INNER JOIN (VALUES {valores}) AS v (id_contenedor, origen) ON v.id_contenedor = c.id_contenedor
                WHERE c.origen IS NULL
                """,
                params,
            )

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

    @staticmethod
    def _leer_facturas(cursor: pyodbc.Cursor, numeros: List[str]) -> Dict[str, Dict[str, Any]]:
        facturas: Dict[str, Dict[str, Any]] = {}
        for i in range(0, len(numeros), MAX_PARAMETROS_IN):
            lote = numeros[i:i + MAX_PARAMETROS_IN]
            cursor.execute(
                f"""
                SELECT id_factura, numero_factura, origen, fecha_arribo_pais, arribada, estado_tracking, vessel, orden_compra
                FROM dbo.contenedor_factura
                WHERE numero_factura IN ({",".join("?" for _ in lote)})
                """,
                lote,
            )
            for r in cursor.fetchall():
                facturas[str(r[1]).strip().upper()] = {
                    "id_factura": int(r[0]),
                    "origen": str(r[2]).strip() if r[2] else None,
                    "fecha_arribo_pais": r[3],
                    "arribada": bool(r[4]),
                    "estado_tracking": str(r[5]).strip() if r[5] else None,
                    "vessel": str(r[6]).strip() if r[6] else None,
                    "orden_compra": str(r[7]).strip() if r[7] else None,
                }
        return facturas

    @staticmethod
    def _leer_contenedores_por_codigo(cursor: pyodbc.Cursor) -> Dict[str, Dict[str, Any]]:
        cursor.execute(
            """
            SELECT id_contenedor, numero_contenedor, codigo_secundario, id_factura, origen,
                   fecha_eta_shipment, estado_tracking, vessel, factura_desde_archivo
            FROM dbo.contenedor
            """
        )
        por_codigo: Dict[str, Dict[str, Any]] = {}
        for r in cursor.fetchall():
            info = {
                "id_contenedor": int(r[0]),
                "numero_contenedor": str(r[1]).strip(),
                "codigo_secundario": str(r[2]).strip() if r[2] else None,
                "id_factura": int(r[3]),
                "origen": str(r[4]).strip() if r[4] else None,
                "fecha_eta_shipment": r[5],
                "estado_tracking": str(r[6]).strip() if r[6] else None,
                "vessel": str(r[7]).strip() if r[7] else None,
                "factura_desde_archivo": bool(r[8]),
            }
            if r[1]:
                por_codigo[normalizar_codigo(str(r[1]))] = info
            if r[2]:
                por_codigo.setdefault(normalizar_codigo(str(r[2])), info)
        return por_codigo

    @staticmethod
    def _insertar_facturas(
        cursor: pyodbc.Cursor, filas: List[Tuple[Any, ...]]
    ) -> Dict[str, int]:
        ids: Dict[str, int] = {}
        plantilla = (
            "(?, CAST(? AS VARCHAR(50)), CAST(? AS DATE), ?, CAST(? AS VARCHAR(255)), "
            "CAST(? AS VARCHAR(150)), CAST(? AS VARCHAR(100)))"
        )
        for valores, params in en_lotes(filas, plantilla):
            cursor.execute(
                f"""
                INSERT INTO dbo.contenedor_factura
                    (numero_factura, origen, fecha_arribo_pais, arribada, estado_tracking, vessel, orden_compra, fecha_creacion)
                OUTPUT INSERTED.id_factura, INSERTED.numero_factura
                SELECT v.numero_factura, v.origen, v.fecha_arribo_pais, v.arribada, v.estado_tracking, v.vessel, v.orden_compra, {SQL_AHORA_AR}
                FROM (VALUES {valores}) AS v (numero_factura, origen, fecha_arribo_pais, arribada, estado_tracking, vessel, orden_compra)
                """,
                params,
            )
            for r in cursor.fetchall():
                ids[str(r[1]).strip().upper()] = int(r[0])
        return ids

    @staticmethod
    def _insertar_contenedores(cursor: pyodbc.Cursor, filas: List[Tuple[Any, ...]]) -> Dict[str, int]:
        ids: Dict[str, int] = {}
        plantilla = (
            "(?, CAST(? AS VARCHAR(100)), ?, CAST(? AS VARCHAR(50)), CAST(? AS DATE), "
            "CAST(? AS DATE), CAST(? AS VARCHAR(255)), CAST(? AS VARCHAR(150)))"
        )
        for valores, params in en_lotes(filas, plantilla):
            cursor.execute(
                f"""
                INSERT INTO dbo.contenedor
                    (numero_contenedor, codigo_secundario, id_factura, origen, fecha_eta,
                     fecha_eta_shipment, estado_tracking, vessel, estado_operativo, fecha_creacion)
                OUTPUT INSERTED.id_contenedor, INSERTED.numero_contenedor
                SELECT v.numero_contenedor, v.codigo_secundario, v.id_factura, v.origen, v.fecha_eta,
                       v.fecha_eta_shipment, v.estado_tracking, v.vessel, 'DISPONIBLE', {SQL_AHORA_AR}
                FROM (VALUES {valores})
                    AS v (numero_contenedor, codigo_secundario, id_factura, origen, fecha_eta, fecha_eta_shipment, estado_tracking, vessel)
                """,
                params,
            )
            for r in cursor.fetchall():
                ids[normalizar_codigo(str(r[1]))] = int(r[0])
        return ids

    def upsert_shipment_data(
        self,
        facturas: List[Dict[str, Any]],
        contenedores: List[Dict[str, Any]],
    ) -> Dict[str, Any]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        facturas_nuevas = 0
        facturas_actualizadas = 0
        contenedores_nuevos = 0
        contenedores_actualizados = 0
        contenedores_sin_cambios = 0

        try:
            numeros = sorted({str(f["numero_factura"]).strip().upper() for f in facturas})
            existing_facs = self._leer_facturas(cursor, numeros)
            changed_fac_ids: Set[int] = set()
            nuevas: Dict[str, Tuple[Any, ...]] = {}
            cambios_fac: List[Tuple[Any, ...]] = []

            for fac in facturas:
                num_f = str(fac["numero_factura"]).strip().upper()
                new_orig = fac.get("origen")
                new_eta = fac.get("fecha_arribo_pais")
                new_arr = bool(fac.get("arribada"))
                new_status = str(fac.get("estado_tracking") or "PENDIENTE").strip()[:255]
                new_vessel = fac.get("vessel")
                new_po = fac.get("orden_compra")

                curr = existing_facs.get(num_f)
                if not curr:
                    nuevas[num_f] = (num_f, new_orig, new_eta, 1 if new_arr else 0, new_status, new_vessel, new_po)
                    continue

                merged = {
                    "origen": new_orig or curr["origen"],
                    "fecha_arribo_pais": new_eta or curr["fecha_arribo_pais"],
                    "arribada": new_arr,
                    "estado_tracking": new_status,
                    "vessel": new_vessel or curr["vessel"],
                    "orden_compra": new_po or curr["orden_compra"],
                }
                if any(merged[k] != curr[k] for k in merged):
                    curr.update(merged)
                    cambios_fac.append((
                        curr["id_factura"], merged["origen"], merged["fecha_arribo_pais"],
                        1 if new_arr else 0, new_status, merged["vessel"], merged["orden_compra"],
                    ))
                    changed_fac_ids.add(curr["id_factura"])
                    facturas_actualizadas += 1

            if nuevas:
                for num_f, fid in self._insertar_facturas(cursor, list(nuevas.values())).items():
                    fila = nuevas[num_f]
                    existing_facs[num_f] = {"id_factura": fid, "origen": fila[1]}
                    changed_fac_ids.add(fid)
                facturas_nuevas = len(nuevas)

            plantilla_fac = (
                "(?, CAST(? AS VARCHAR(50)), CAST(? AS DATE), ?, CAST(? AS VARCHAR(255)), "
                "CAST(? AS VARCHAR(150)), CAST(? AS VARCHAR(100)))"
            )
            for valores, params in en_lotes(cambios_fac, plantilla_fac):
                cursor.execute(
                    f"""
                    UPDATE f
                    SET origen = v.origen,
                        fecha_arribo_pais = v.fecha_arribo_pais,
                        arribada = v.arribada,
                        estado_tracking = v.estado_tracking,
                        vessel = v.vessel,
                        orden_compra = v.orden_compra,
                        fecha_actualizacion = {SQL_AHORA_AR}
                    FROM dbo.contenedor_factura f
                    INNER JOIN (VALUES {valores})
                        AS v (id_factura, origen, fecha_arribo_pais, arribada, estado_tracking, vessel, orden_compra)
                        ON v.id_factura = f.id_factura
                    """,
                    params,
                )

            existing_by_num = self._leer_contenedores_por_codigo(cursor)
            pendientes: Dict[str, Dict[str, Any]] = {}
            cambios_cont: Dict[int, Dict[str, Any]] = {}
            duplicados_sin_fusionar: List[str] = []

            for cont in contenedores:
                fac_info = existing_facs.get(str(cont["numero_factura"]).strip().upper())
                if not fac_info:
                    continue
                id_factura = fac_info["id_factura"]

                num_c = str(cont["numero_contenedor"]).strip().upper()
                sec_c = str(cont.get("codigo_secundario") or "").strip().upper() or None
                orig = cont.get("origen")
                seguimiento = {
                    "fecha_eta_shipment": cont.get("fecha_eta_shipment"),
                    "estado_tracking": cont.get("estado_tracking"),
                    "vessel": cont.get("vessel"),
                }

                c_by_primary = existing_by_num.get(normalizar_codigo(num_c))
                c_by_sec = existing_by_num.get(normalizar_codigo(sec_c)) if sec_c else None

                duplicado = bool(
                    c_by_primary and c_by_sec
                    and c_by_primary.get("id_contenedor") and c_by_sec.get("id_contenedor")
                    and c_by_primary["id_contenedor"] != c_by_sec["id_contenedor"]
                )
                if duplicado and self._confirmados_en_planes_distintos(
                    cursor, c_by_primary["id_contenedor"], c_by_sec["id_contenedor"]
                ):
                    duplicados_sin_fusionar.append(num_c)
                    duplicado = False
                if duplicado:
                    keep_id = c_by_primary["id_contenedor"]
                    drop_id = c_by_sec["id_contenedor"]
                    cursor.execute(
                        """
                        IF EXISTS (SELECT 1 FROM dbo.contenedor_detalle WHERE id_contenedor = ?)
                            DELETE FROM dbo.contenedor_detalle WHERE id_contenedor = ?
                        ELSE
                            UPDATE dbo.contenedor_detalle SET id_contenedor = ? WHERE id_contenedor = ?
                        """,
                        (keep_id, drop_id, keep_id, drop_id),
                    )
                    cursor.execute(
                        """
                        UPDATE dbo.plan_traccion_detalle SET id_contenedor = ?
                        WHERE id_contenedor = ?
                          AND NOT EXISTS (
                              SELECT 1 FROM dbo.plan_traccion_detalle p2
                              WHERE p2.id_plan = dbo.plan_traccion_detalle.id_plan AND p2.id_contenedor = ?
                          )
                        """,
                        (keep_id, drop_id, keep_id),
                    )
                    cursor.execute("DELETE FROM dbo.plan_traccion_detalle WHERE id_contenedor = ?", (drop_id,))
                    cursor.execute(
                        """
                        UPDATE k
                        SET desactivado = 1, motivo_desactivado = d.motivo_desactivado,
                            detalle_desactivado = d.detalle_desactivado,
                            id_usuario_desactivo = d.id_usuario_desactivo, fecha_desactivado = d.fecha_desactivado
                        FROM dbo.contenedor k
                        INNER JOIN dbo.contenedor d ON d.id_contenedor = ?
                        WHERE k.id_contenedor = ? AND d.desactivado = 1 AND k.desactivado = 0
                        """,
                        (drop_id, keep_id),
                    )
                    cursor.execute("DELETE FROM dbo.contenedor WHERE id_contenedor = ?", (drop_id,))
                    cambios_cont.pop(drop_id, None)
                    for clave, valor in list(existing_by_num.items()):
                        if valor is c_by_sec:
                            existing_by_num[clave] = c_by_primary
                    existing_c = c_by_primary
                else:
                    existing_c = c_by_primary or c_by_sec

                if existing_c is None:
                    nuevo = {
                        "id_contenedor": None,
                        "numero_contenedor": num_c,
                        "codigo_secundario": sec_c,
                        "id_factura": id_factura,
                        "origen": orig,
                        **seguimiento,
                    }
                    pendientes[normalizar_codigo(num_c)] = nuevo
                    existing_by_num[normalizar_codigo(num_c)] = nuevo
                    if sec_c:
                        existing_by_num.setdefault(normalizar_codigo(sec_c), nuevo)
                    continue

                merged = {
                    "numero_contenedor": num_c or existing_c["numero_contenedor"],
                    "codigo_secundario": sec_c or existing_c["codigo_secundario"],
                    "id_factura": existing_c["id_factura"] if existing_c.get("factura_desde_archivo") else id_factura,
                    "origen": orig or existing_c["origen"],
                    "fecha_eta_shipment": seguimiento["fecha_eta_shipment"] or existing_c.get("fecha_eta_shipment"),
                    "estado_tracking": seguimiento["estado_tracking"] or existing_c.get("estado_tracking"),
                    "vessel": seguimiento["vessel"] or existing_c.get("vessel"),
                }
                if any(existing_c.get(k) != v for k, v in merged.items()):
                    existing_c.update(merged)
                    existing_by_num[normalizar_codigo(merged["numero_contenedor"])] = existing_c
                    if merged["codigo_secundario"]:
                        existing_by_num[normalizar_codigo(merged["codigo_secundario"])] = existing_c
                    if existing_c["id_contenedor"]:
                        cambios_cont[existing_c["id_contenedor"]] = existing_c
                        contenedores_actualizados += 1
                elif existing_c["id_contenedor"] and id_factura in changed_fac_ids:
                    contenedores_actualizados += 1
                elif existing_c["id_contenedor"]:
                    contenedores_sin_cambios += 1

            plantilla_cont = (
                "(?, ?, CAST(? AS VARCHAR(100)), ?, CAST(? AS VARCHAR(50)), "
                "CAST(? AS DATE), CAST(? AS VARCHAR(255)), CAST(? AS VARCHAR(150)))"
            )
            filas_cambio = [
                (
                    cid, c["numero_contenedor"], c["codigo_secundario"], c["id_factura"], c["origen"],
                    c.get("fecha_eta_shipment"), c.get("estado_tracking"), c.get("vessel"),
                )
                for cid, c in cambios_cont.items()
            ]
            for valores, params in en_lotes(filas_cambio, plantilla_cont):
                cursor.execute(
                    f"""
                    UPDATE c
                    SET numero_contenedor = v.numero_contenedor,
                        codigo_secundario = v.codigo_secundario,
                        id_factura = v.id_factura,
                        origen = v.origen,
                        fecha_eta_shipment = v.fecha_eta_shipment,
                        estado_tracking = v.estado_tracking,
                        vessel = v.vessel,
                        fecha_actualizacion = {SQL_AHORA_AR}
                    FROM dbo.contenedor c
                    INNER JOIN (VALUES {valores})
                        AS v (id_contenedor, numero_contenedor, codigo_secundario, id_factura, origen,
                              fecha_eta_shipment, estado_tracking, vessel)
                        ON v.id_contenedor = c.id_contenedor
                    """,
                    params,
                )

            if pendientes:
                self._insertar_contenedores(
                    cursor,
                    [
                        (
                            p["numero_contenedor"], p["codigo_secundario"], p["id_factura"], p["origen"], None,
                            p.get("fecha_eta_shipment"), p.get("estado_tracking"), p.get("vessel"),
                        )
                        for p in pendientes.values()
                    ],
                )
                contenedores_nuevos = len(pendientes)

            conn.commit()
            return {
                "facturas_procesadas": facturas_nuevas + facturas_actualizadas,
                "contenedores_procesados": contenedores_nuevos + contenedores_actualizados,
                "contenedores_nuevos": contenedores_nuevos,
                "contenedores_actualizados": contenedores_actualizados,
                "contenedores_sin_cambios": contenedores_sin_cambios,
                "duplicados_sin_fusionar": duplicados_sin_fusionar,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    @staticmethod
    def _confirmados_en_planes_distintos(cursor: pyodbc.Cursor, id_a: int, id_b: int) -> bool:
        cursor.execute(
            """
            SELECT CASE WHEN EXISTS (
                SELECT 1
                FROM dbo.plan_traccion_detalle a
                INNER JOIN dbo.plan_traccion_semanal sa ON sa.id_plan = a.id_plan AND sa.estado = 'Confirmado'
                INNER JOIN dbo.plan_traccion_detalle b ON b.id_contenedor = ? AND b.id_plan <> a.id_plan
                INNER JOIN dbo.plan_traccion_semanal sb ON sb.id_plan = b.id_plan AND sb.estado = 'Confirmado'
                WHERE a.id_contenedor = ?
            ) THEN 1 ELSE 0 END
            """,
            (id_b, id_a),
        )
        return bool(cursor.fetchone()[0])

    @staticmethod
    def _ids_en_planes_confirmados(cursor: pyodbc.Cursor, ids: List[int]) -> Set[int]:
        confirmados: Set[int] = set()
        for marcas, lote in lotes_in(ids):
            cursor.execute(
                f"""
                SELECT DISTINCT pd.id_contenedor
                FROM dbo.plan_traccion_detalle pd
                INNER JOIN dbo.plan_traccion_semanal ps ON ps.id_plan = pd.id_plan
                WHERE ps.estado = 'Confirmado' AND pd.id_contenedor IN ({marcas})
                """,
                lote,
            )
            confirmados.update(int(r[0]) for r in cursor.fetchall())
        return confirmados

    def upsert_packing_list(
        self,
        contenedor_map: Dict[str, List[Dict[str, Any]]],
        contenedor_meta: Optional[Dict[str, Dict[str, Any]]] = None,
        default_origen: Optional[str] = None,
        default_factura: str = "SIN_FACTURA_SHIPMENT",
    ) -> Dict[str, int]:
        if not contenedor_map:
            return {"contenedores_procesados": 0, "detalles_guardados": 0, "piezas_sin_mapeo": 0, "contenedores_confirmados_omitidos": 0}

        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        contenedor_meta = contenedor_meta or {}

        try:
            mapa = self._mapa_materiales(cursor)

            invoices = {
                str(m["invoice_no"]).strip().upper()
                for m in contenedor_meta.values()
                if m.get("invoice_no")
            } | {
                str(p["numero_factura"]).strip().upper()
                for piezas in contenedor_map.values()
                for p in piezas
                if p.get("numero_factura")
            }
            existing_fac_map = {
                num: info["id_factura"]
                for num, info in self._leer_facturas(cursor, sorted(invoices | {default_factura, "FACTURA_PROVISORIA"})).items()
            }
            if default_factura not in existing_fac_map:
                cursor.execute(
                    f"""
                    INSERT INTO dbo.contenedor_factura (numero_factura, arribada, estado_tracking, fecha_creacion)
                    OUTPUT INSERTED.id_factura
                    VALUES (?, 1, 'PACKING_LIST', {SQL_AHORA_AR})
                    """,
                    (default_factura,),
                )
                existing_fac_map[default_factura] = int(cursor.fetchone()[0])
            id_default_factura = existing_fac_map[default_factura]
            existing_by_code = self._leer_contenedores_por_codigo(cursor)
            confirmados = self._ids_en_planes_confirmados(cursor, sorted({
                existing_by_code[normalizar_codigo(n)]["id_contenedor"]
                for n in contenedor_map
                if normalizar_codigo(n) in existing_by_code
            }))

            facturas_a_crear: Dict[str, Tuple[Any, ...]] = {}
            for invoice in sorted(invoices):
                if invoice in existing_fac_map:
                    continue
                facturas_a_crear[invoice] = (invoice, default_origen, None, 0, "INBOUND_PLAN", None, None)
            if facturas_a_crear:
                existing_fac_map.update(self._insertar_facturas(cursor, list(facturas_a_crear.values())))

            cont_ids: Dict[str, int] = {}
            nuevos: Dict[str, Tuple[Any, ...]] = {}
            cambios_cont: List[Tuple[Any, ...]] = []
            con_factura_archivo: Set[str] = set()

            for num_cont in contenedor_map:
                norm_c = normalizar_codigo(num_cont)
                meta = contenedor_meta.get(num_cont, {})
                eta_val = meta.get("eta")
                invoice = str(meta.get("invoice_no") or "").strip().upper()
                target_origen = default_origen or meta.get("origen")
                c_info = existing_by_code.get(norm_c)
                if c_info is not None and c_info["id_contenedor"] in confirmados:
                    continue
                if invoice and invoice in existing_fac_map:
                    con_factura_archivo.add(num_cont)

                if c_info is None:
                    nuevos[norm_c] = (
                        num_cont.strip(), None,
                        existing_fac_map.get(invoice, id_default_factura) if invoice else id_default_factura,
                        target_origen, eta_val, None, None, None,
                    )
                    continue

                cid = c_info["id_contenedor"]
                cont_ids[num_cont] = cid
                id_factura = c_info["id_factura"]
                if invoice in existing_fac_map:
                    id_factura = existing_fac_map[invoice]
                nuevo_origen = target_origen if target_origen and target_origen != c_info["origen"] else None
                if nuevo_origen or eta_val or id_factura != c_info["id_factura"]:
                    cambios_cont.append((cid, nuevo_origen, eta_val, id_factura))
                    c_info["id_factura"] = id_factura
                    if nuevo_origen:
                        c_info["origen"] = nuevo_origen

            plantilla_cont = "(?, CAST(? AS VARCHAR(50)), CAST(? AS DATE), ?)"
            for valores, params in en_lotes(cambios_cont, plantilla_cont):
                cursor.execute(
                    f"""
                    UPDATE c
                    SET origen = COALESCE(v.origen, c.origen),
                        fecha_eta = COALESCE(v.fecha_eta, c.fecha_eta),
                        id_factura = v.id_factura,
                        fecha_actualizacion = {SQL_AHORA_AR}
                    FROM dbo.contenedor c
                    INNER JOIN (VALUES {valores}) AS v (id_contenedor, origen, fecha_eta, id_factura)
                        ON v.id_contenedor = c.id_contenedor
                    """,
                    params,
                )

            if nuevos:
                ids_nuevos = self._insertar_contenedores(cursor, list(nuevos.values()))
                for num_cont in contenedor_map:
                    norm_c = normalizar_codigo(num_cont)
                    if norm_c in ids_nuevos:
                        cont_ids[num_cont] = ids_nuevos[norm_c]

            ids_factura_archivo = sorted({cont_ids[n] for n in con_factura_archivo if n in cont_ids})
            for marcas, lote in lotes_in(ids_factura_archivo):
                cursor.execute(
                    f"UPDATE dbo.contenedor SET factura_desde_archivo = 1 WHERE id_contenedor IN ({marcas})",
                    lote,
                )

            ids_tocados = sorted(set(cont_ids.values()))
            for i in range(0, len(ids_tocados), MAX_PARAMETROS_IN):
                lote = ids_tocados[i:i + MAX_PARAMETROS_IN]
                cursor.execute(
                    f"DELETE FROM dbo.contenedor_detalle WHERE id_contenedor IN ({','.join('?' for _ in lote)})",
                    lote,
                )

            filas_detalle: List[Tuple[Any, ...]] = []
            origen_detectado: Dict[int, str] = {}
            piezas_sin_mapeo = 0
            for num_cont, piezas in contenedor_map.items():
                id_cont = cont_ids.get(num_cont)
                if id_cont is None:
                    continue
                for item in piezas:
                    pn_factura = str(item["pn_factura"]).strip()[:100]
                    id_material = mapa.material(pn_factura)
                    if not id_material:
                        piezas_sin_mapeo += 1
                    if not default_origen and id_cont not in origen_detectado:
                        detectado = mapa.origen(pn_factura, None)
                        if detectado:
                            origen_detectado[id_cont] = detectado
                    factura_linea = str(item.get("numero_factura") or "").strip().upper()[:100] or None
                    filas_detalle.append((id_cont, pn_factura, id_material, Decimal(str(item["cantidad"])), factura_linea))

            plantilla_det = "(?, ?, CAST(? AS VARCHAR(100)), CAST(? AS DECIMAL(18,4)), CAST(? AS VARCHAR(100)))"
            for valores, params in en_lotes(filas_detalle, plantilla_det):
                cursor.execute(
                    f"""
                    INSERT INTO dbo.contenedor_detalle (id_contenedor, pn_factura, id_material, cantidad, numero_factura, fecha_creacion)
                    SELECT v.id_contenedor, v.pn_factura, v.id_material, v.cantidad, v.numero_factura, {SQL_AHORA_AR}
                    FROM (VALUES {valores}) AS v (id_contenedor, pn_factura, id_material, cantidad, numero_factura)
                    """,
                    params,
                )

            for valores, params in en_lotes(list(origen_detectado.items()), "(?, ?)"):
                cursor.execute(
                    f"""
                    UPDATE c SET origen = COALESCE(c.origen, v.origen)
                    FROM dbo.contenedor c
                    INNER JOIN (VALUES {valores}) AS v (id_contenedor, origen) ON v.id_contenedor = c.id_contenedor
                    """,
                    params,
                )

            conn.commit()
            return {
                "contenedores_procesados": len(contenedor_map),
                "detalles_guardados": len(filas_detalle),
                "piezas_sin_mapeo": piezas_sin_mapeo,
                "contenedores_confirmados_omitidos": len(confirmados),
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def get_contenedores_disponibles(
        self,
        arribo_hasta: Optional[datetime.date] = None,
        origen: Optional[str] = None,
        anio: Optional[int] = None,
        semana: Optional[int] = None,
    ) -> List[ContenedorOut]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT CASE WHEN EXISTS (SELECT 1 FROM dbo.contenedor_detalle) THEN 1 ELSE 0 END")
            has_packing_details = bool(cursor.fetchone()[0])

            sql = f"""
            WITH base AS ({_SQL_DISPONIBILIDAD})
            SELECT b.id_contenedor, b.numero_contenedor, b.codigo_secundario, b.id_factura, b.numero_factura,
                   b.origen, b.estado_operativo, b.fecha_arribo, b.ya_arribo, b.estado_tracking, b.provisoria
            FROM base b
            LEFT JOIN dbo.contenedor_origen_ventana v ON v.origen = b.origen
            WHERE b.cancelado = 0
              AND b.desactivado = 0
              AND (b.fecha_arribo IS NULL OR b.fecha_arribo >= DATEADD(DAY, -COALESCE(v.ventana_dias, ?), {SQL_HOY_AR}))
            """
            params: List[Any] = [VENTANA_DIAS_DEFAULT]

            if anio is not None and semana is not None:
                sql += """
                AND NOT EXISTS (
                    SELECT 1
                    FROM dbo.plan_traccion_detalle pd
                    INNER JOIN dbo.plan_traccion_semanal ps ON pd.id_plan = ps.id_plan
                    WHERE pd.id_contenedor = b.id_contenedor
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
                    WHERE pd.id_contenedor = b.id_contenedor
                      AND ps.estado = 'Confirmado'
                )
                """

            if has_packing_details:
                sql += " AND EXISTS (SELECT 1 FROM dbo.contenedor_detalle cd WHERE cd.id_contenedor = b.id_contenedor)"

            if arribo_hasta is not None:
                sql += """
                AND (b.ya_arribo = 1 OR b.fecha_arribo <= ?)
                """
                params.append(arribo_hasta)
            if origen:
                sql += " AND b.origen = ?"
                params.append(origen.strip().upper())

            sql += " ORDER BY CASE WHEN b.fecha_arribo IS NULL THEN 0 ELSE 1 END, b.fecha_arribo ASC, b.numero_contenedor ASC"
            cursor.execute(sql, params)
            rows = cursor.fetchall()

            if not rows:
                return []

            hoy = get_argentina_today()
            cont_map: Dict[int, ContenedorOut] = {}
            for r in rows:
                c_id = int(r[0])
                provisoria = bool(r[10])
                fecha_arribo: Optional[datetime.date] = r[7]
                ya_arribo = bool(r[8])
                cont_map[c_id] = ContenedorOut(
                    id_contenedor=c_id,
                    numero_contenedor=str(r[1]),
                    codigo_secundario=str(r[2]) if r[2] else None,
                    id_factura=int(r[3]),
                    numero_factura=None if provisoria else (str(r[4]) if r[4] else None),
                    origen=str(r[5]) if r[5] else None,
                    estado_operativo=str(r[6]),
                    fecha_arribo_pais=fecha_arribo,
                    arribada=ya_arribo or (fecha_arribo is not None and fecha_arribo <= hoy),
                    disponible_desde=None if ya_arribo else fecha_arribo,
                    sin_eta=not ya_arribo and fecha_arribo is None,
                    estado_tracking=str(r[9]).strip() if r[9] else None,
                    detalles=[],
                )

            cont_ids = list(cont_map.keys())
            for i in range(0, len(cont_ids), MAX_PARAMETROS_IN):
                lote = cont_ids[i:i + MAX_PARAMETROS_IN]
                cursor.execute(
                    f"""
                    SELECT id_detalle, id_contenedor, pn_factura, id_material, cantidad
                    FROM dbo.contenedor_detalle
                    WHERE id_contenedor IN ({",".join("?" for _ in lote)})
                    ORDER BY id_contenedor, COALESCE(id_material, pn_factura)
                    """,
                    lote,
                )
                for d in cursor.fetchall():
                    c_id = int(d[1])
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
                       COALESCE(c.origen, f.origen) AS origen,
                       CASE WHEN EXISTS (
                           SELECT 1 FROM dbo.plan_traccion_detalle otro
                           INNER JOIN dbo.plan_traccion_semanal po ON po.id_plan = otro.id_plan
                           WHERE otro.id_contenedor = pd.id_contenedor
                             AND otro.id_plan <> pd.id_plan
                             AND po.estado = 'Confirmado'
                       ) THEN 1 ELSE 0 END AS confirmado_en_otro
                FROM dbo.plan_traccion_detalle pd
                INNER JOIN dbo.contenedor c ON pd.id_contenedor = c.id_contenedor
                LEFT JOIN dbo.contenedor_factura f ON f.id_factura = c.id_factura
                WHERE pd.id_plan IN ({placeholders})
                ORDER BY pd.dia_semana ASC, pd.orden_dia ASC
                """,
                ids,
            )
            borradores = {int(r[0]) for r in cabeceras if r[6] != "Confirmado"}
            detalles_por_plan: Dict[int, List[PlanTraccionDetalleItem]] = {i: [] for i in ids}
            ya_confirmados: Dict[int, List[str]] = {i: [] for i in ids}
            for d in cursor.fetchall():
                if int(d[0]) in borradores and d[8]:
                    ya_confirmados[int(d[0])].append(str(d[2]))
                    continue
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
                    contenedores_ya_confirmados=ya_confirmados[int(r[0])],
                )
                for r in cabeceras
            ]
        finally:
            cursor.close()
            conn.close()

    @staticmethod
    def _bloquear_planes(cursor: pyodbc.Cursor) -> None:
        cursor.execute(
            """
            SET NOCOUNT ON;
            DECLARE @r INT;
            IF @@TRANCOUNT = 0 BEGIN TRAN;
            EXEC @r = sp_getapplock @Resource = 'confirmar_plan_traccion', @LockMode = 'Exclusive',
                @LockOwner = 'Transaction', @LockTimeout = 15000;
            SELECT @r;
            """
        )
        resultado = int(cursor.fetchone()[0])
        cursor.execute("SET NOCOUNT OFF;")
        if resultado < 0:
            raise ValueError("Otro usuario está guardando o confirmando un plan. Intentá de nuevo en unos segundos.")

    def save_plan_semanal(
        self,
        plan: PlanTraccionSemanalCreate,
        id_usuario: int,
        modificar_confirmado: Optional[
            Tuple[
                Tuple[datetime.date, datetime.date],
                Callable[[List[Tuple[datetime.date, int, Optional[str]]], List[ReglaTraccionOrigen], List[UsoMensualOrigen]], None],
            ]
        ] = None,
    ) -> PlanTraccionSemanalOut:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        origen_plan = plan.origen.strip().upper()
        try:
            self._bloquear_planes(cursor)
            cursor.execute(
                """
                SELECT id_plan, estado FROM dbo.plan_traccion_semanal WITH (UPDLOCK, HOLDLOCK)
                WHERE anio = ? AND semana = ? AND origen = ?
                """,
                (plan.anio, plan.semana, origen_plan),
            )
            existing = cursor.fetchone()
            anteriores: List[int] = []
            if modificar_confirmado is not None and (not existing or existing[1] != "Confirmado"):
                raise ValueError(f"El plan {origen_plan} de la semana {plan.semana}/{plan.anio} ya no está confirmado. Recargá la página.")

            if existing:
                id_plan = existing[0]
                estado = existing[1]
                if estado == "Confirmado" and modificar_confirmado is None:
                    raise ValueError(
                        f"El plan {origen_plan} de la semana {plan.semana}/{plan.anio} ya está Confirmado. "
                        "Usá \"Modificar plan\" para cambiarlo."
                    )
                if modificar_confirmado is not None:
                    cursor.execute("SELECT id_contenedor FROM dbo.plan_traccion_detalle WHERE id_plan = ?", (id_plan,))
                    anteriores = [int(r[0]) for r in cursor.fetchall()]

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
                    f"""
                    SET NOCOUNT ON;
                    DECLARE @nuevo TABLE (id_plan INT);
                    INSERT INTO dbo.plan_traccion_semanal (anio, semana, origen, fecha_inicio_semana, fecha_fin_semana, estado, id_usuario_creacion, fecha_creacion)
                    OUTPUT INSERTED.id_plan INTO @nuevo
                    VALUES (?, ?, ?, ?, ?, 'Borrador', ?, {SQL_AHORA_AR});
                    SELECT id_plan FROM @nuevo;
                    SET NOCOUNT OFF;
                    """,
                    (plan.anio, plan.semana, origen_plan, plan.fecha_inicio_semana, plan.fecha_fin_semana, id_usuario),
                )
                id_plan = cursor.fetchone()[0]

            conflictos: List[str] = []
            for marcas, lote in lotes_in(sorted({item.id_contenedor for item in plan.detalles})):
                cursor.execute(
                    f"""
                    SELECT DISTINCT c.numero_contenedor, ps.semana, ps.anio
                    FROM dbo.plan_traccion_detalle pd
                    INNER JOIN dbo.plan_traccion_semanal ps ON pd.id_plan = ps.id_plan
                    INNER JOIN dbo.contenedor c ON pd.id_contenedor = c.id_contenedor
                    WHERE pd.id_contenedor IN ({marcas})
                      AND ps.estado = 'Confirmado'
                      AND ps.id_plan <> ?
                    """,
                    [*lote, id_plan],
                )
                conflictos.extend(f"{r[0]} (semana {r[1]}/{r[2]})" for r in cursor.fetchall())
            if conflictos:
                raise ValueError(
                    "Estos contenedores ya están confirmados en otro plan y no se pueden asignar de nuevo: "
                    + ", ".join(sorted(conflictos)[:15]) + ". Sacalos del tablero y volvé a guardar."
                )

            for item in plan.detalles:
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

            if modificar_confirmado is not None:
                rango_uso, validar_cupos = modificar_confirmado
                self._validar_cupos_plan(cursor, id_plan, plan.anio, plan.semana, rango_uso, validar_cupos)
                self._sincronizar_contenedores_confirmados(cursor, id_plan, anteriores)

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

    def _validar_cupos_plan(
        self,
        cursor: pyodbc.Cursor,
        id_plan: int,
        anio: int,
        semana: int,
        rango_uso: Tuple[datetime.date, datetime.date],
        validar_cupos: Callable[
            [List[Tuple[datetime.date, int, Optional[str]]], List[ReglaTraccionOrigen], List[UsoMensualOrigen]], None
        ],
    ) -> None:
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
            self._leer_uso_mensual_externo(cursor, anio, semana, rango_uso[0], rango_uso[1]),
        )

    @staticmethod
    def _sincronizar_contenedores_confirmados(cursor: pyodbc.Cursor, id_plan: int, anteriores: List[int]) -> None:
        cursor.execute(
            """
            UPDATE dbo.contenedor SET estado_operativo = 'PLANIFICADO'
            WHERE id_contenedor IN (SELECT id_contenedor FROM dbo.plan_traccion_detalle WHERE id_plan = ?)
            """,
            (id_plan,),
        )
        for marcas, lote in lotes_in(anteriores):
            cursor.execute(
                f"""
                UPDATE c SET estado_operativo = 'DISPONIBLE'
                FROM dbo.contenedor c
                WHERE c.id_contenedor IN ({marcas})
                  AND c.estado_operativo = 'PLANIFICADO'
                  AND NOT EXISTS (
                      SELECT 1 FROM dbo.plan_traccion_detalle pd
                      INNER JOIN dbo.plan_traccion_semanal ps ON ps.id_plan = pd.id_plan
                      WHERE pd.id_contenedor = c.id_contenedor AND ps.estado = 'Confirmado'
                  )
                """,
                lote,
            )
        cursor.execute(
            """
            DELETE pd
            FROM dbo.plan_traccion_detalle pd
            INNER JOIN dbo.plan_traccion_semanal ps ON ps.id_plan = pd.id_plan
            WHERE ps.estado = 'Borrador'
              AND pd.id_contenedor IN (SELECT id_contenedor FROM dbo.plan_traccion_detalle WHERE id_plan = ?)
            """,
            (id_plan,),
        )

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
            self._bloquear_planes(cursor)
            cursor.execute(
                "SELECT anio, semana FROM dbo.plan_traccion_semanal WITH (UPDLOCK) WHERE id_plan = ? AND estado = 'Borrador'",
                (id_plan,),
            )
            cabecera = cursor.fetchone()
            if not cabecera:
                conn.rollback()
                return False

            self._validar_cupos_plan(cursor, id_plan, int(cabecera[0]), int(cabecera[1]), rango_uso, validar_cupos)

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
                f"""
                UPDATE dbo.plan_traccion_semanal
                SET estado = 'Confirmado',
                    id_usuario_confirmacion = ?,
                    fecha_confirmacion = {SQL_AHORA_AR}
                WHERE id_plan = ? AND estado = 'Borrador'
                """,
                (id_usuario, id_plan),
            )
            updated = cursor.rowcount > 0

            if updated:
                self._sincronizar_contenedores_confirmados(cursor, id_plan, [])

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
                SELECT pd.id_contenedor, d.numero_contenedor, pd.fecha_asignada,
                       pd.dia_semana, pd.orden_dia, pd.observaciones,
                       d.origen,
                       CASE WHEN d.provisoria = 1 THEN NULL ELSE d.numero_factura END,
                       d.vessel, f.orden_compra, d.fecha_arribo,
                       d.estado_tracking,
                       CASE WHEN d.ya_arribo = 1 OR d.fecha_arribo <= {SQL_HOY_AR} THEN 1 ELSE 0 END
                FROM dbo.plan_traccion_detalle pd
                INNER JOIN ({_SQL_DISPONIBILIDAD}) d ON d.id_contenedor = pd.id_contenedor
                INNER JOIN dbo.contenedor_factura f ON f.id_factura = d.id_factura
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
            SELECT origen, periodo, cantidad_max, cantidad_min
            FROM dbo.regla_traccion_origen
            ORDER BY origen,
                     CASE periodo WHEN 'DIARIO' THEN 1 WHEN 'SEMANAL' THEN 2 ELSE 3 END
            """
        )
        return [
            ReglaTraccionOrigen(
                origen=str(r[0]).strip(),
                periodo=str(r[1]).strip(),
                cantidad_max=int(r[2]),
                cantidad_min=int(r[3]) if r[3] is not None else None,
            )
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

    @staticmethod
    def _leer_ventanas(cursor: pyodbc.Cursor) -> List[VentanaOrigen]:
        cursor.execute("SELECT origen, ventana_dias FROM dbo.contenedor_origen_ventana ORDER BY origen")
        return [VentanaOrigen(origen=str(r[0]).strip(), ventana_dias=int(r[1])) for r in cursor.fetchall()]

    def get_ventanas(self) -> List[VentanaOrigen]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            return self._leer_ventanas(cursor)
        finally:
            cursor.close()
            conn.close()

    def replace_reglas_traccion(
        self,
        reglas: List[ReglaTraccionOrigen],
        ventanas: Optional[List[VentanaOrigen]] = None,
    ) -> None:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("DELETE FROM dbo.regla_traccion_origen")
            if reglas:
                cursor.executemany(
                    f"""
                    INSERT INTO dbo.regla_traccion_origen (origen, periodo, cantidad_max, cantidad_min, fecha_actualizacion)
                    VALUES (?, ?, ?, ?, {SQL_AHORA_AR})
                    """,
                    [(r.origen.strip().upper(), r.periodo, r.cantidad_max, r.cantidad_min) for r in reglas],
                )
            if ventanas is not None:
                cursor.execute("DELETE FROM dbo.contenedor_origen_ventana")
                if ventanas:
                    cursor.executemany(
                        f"""
                        INSERT INTO dbo.contenedor_origen_ventana (origen, ventana_dias, fecha_actualizacion)
                        VALUES (?, ?, {SQL_AHORA_AR})
                        """,
                        [(v.origen.strip().upper(), v.ventana_dias) for v in ventanas],
                    )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def get_disponibilidad_contenedores(self, ids: List[int]) -> Dict[int, Disponibilidad]:
        if not ids:
            return {}
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            resultado: Dict[int, Disponibilidad] = {}
            for marcas, lote in lotes_in(ids):
                cursor.execute(
                    f"""
                    SELECT d.id_contenedor, d.origen, d.fecha_arribo, d.ya_arribo, d.cancelado, d.desactivado
                    FROM ({_SQL_DISPONIBILIDAD}) d
                    WHERE d.id_contenedor IN ({marcas})
                    """,
                    lote,
                )
                for r in cursor.fetchall():
                    ya_arribo = bool(r[3])
                    resultado[int(r[0])] = Disponibilidad(
                        origen=str(r[1]) if r[1] else None,
                        disponible_desde=None if ya_arribo else r[2],
                        sin_eta=not ya_arribo and r[2] is None,
                        cancelado=bool(r[4]),
                        desactivado=bool(r[5]),
                    )
            return resultado
        finally:
            cursor.close()
            conn.close()

    def ids_contenedores_factura(self, id_factura: int) -> List[int]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                f"""
                SELECT c.id_contenedor
                FROM dbo.contenedor c
                INNER JOIN dbo.contenedor_factura f ON f.id_factura = c.id_factura
                WHERE c.id_factura = ? AND f.numero_factura NOT IN {_SQL_FACTURAS_PROVISORIAS}
                """,
                (id_factura,),
            )
            return [int(r[0]) for r in cursor.fetchall()]
        finally:
            cursor.close()
            conn.close()

    def desactivar_contenedores(
        self, ids: List[int], motivo: str, detalle: Optional[str], id_usuario: Optional[int]
    ) -> List[str]:
        if not ids:
            return []
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            self._bloquear_planes(cursor)
            confirmados: List[str] = []
            for marcas, lote in lotes_in(ids):
                cursor.execute(
                    f"""
                    SELECT DISTINCT c.numero_contenedor
                    FROM dbo.plan_traccion_detalle pd
                    INNER JOIN dbo.plan_traccion_semanal ps ON ps.id_plan = pd.id_plan
                    INNER JOIN dbo.contenedor c ON c.id_contenedor = pd.id_contenedor
                    WHERE ps.estado = 'Confirmado' AND pd.id_contenedor IN ({marcas})
                    """,
                    lote,
                )
                confirmados.extend(str(r[0]).strip() for r in cursor.fetchall())
            if confirmados:
                raise ValueError(
                    "Están en un plan confirmado. Sacalos primero con Modificar plan: " + ", ".join(sorted(confirmados))
                )

            cambiados: List[str] = []
            for marcas, lote in lotes_in(ids):
                cursor.execute(
                    f"""
                    DELETE pd
                    FROM dbo.plan_traccion_detalle pd
                    INNER JOIN dbo.plan_traccion_semanal ps ON ps.id_plan = pd.id_plan
                    WHERE ps.estado = 'Borrador' AND pd.id_contenedor IN ({marcas})
                    """,
                    lote,
                )
                cursor.execute(
                    f"SELECT numero_contenedor FROM dbo.contenedor WHERE desactivado = 0 AND id_contenedor IN ({marcas})",
                    lote,
                )
                cambiados.extend(str(r[0]).strip() for r in cursor.fetchall())
                cursor.execute(
                    f"""
                    UPDATE dbo.contenedor
                    SET desactivado = 1, motivo_desactivado = ?, detalle_desactivado = ?,
                        id_usuario_desactivo = ?, fecha_desactivado = {SQL_AHORA_AR}
                    WHERE desactivado = 0 AND id_contenedor IN ({marcas})
                    """,
                    [motivo, detalle, id_usuario, *lote],
                )
            conn.commit()
            return sorted(cambiados)
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def reactivar_contenedores(self, ids: List[int]) -> List[str]:
        if not ids:
            return []
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cambiados: List[str] = []
            for marcas, lote in lotes_in(ids):
                cursor.execute(
                    f"SELECT numero_contenedor FROM dbo.contenedor WHERE desactivado = 1 AND id_contenedor IN ({marcas})",
                    lote,
                )
                cambiados.extend(str(r[0]).strip() for r in cursor.fetchall())
                cursor.execute(
                    f"""
                    UPDATE dbo.contenedor
                    SET desactivado = 0, motivo_desactivado = NULL, detalle_desactivado = NULL,
                        id_usuario_desactivo = NULL, fecha_desactivado = NULL
                    WHERE desactivado = 1 AND id_contenedor IN ({marcas})
                    """,
                    lote,
                )
            conn.commit()
            return sorted(cambiados)
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def get_contenedores_gestion(self, origen: Optional[str] = None) -> List[ContenedorGestionOut]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            sql = f"""
                SELECT b.id_contenedor, b.numero_contenedor, b.id_factura,
                       CASE WHEN b.provisoria = 1 THEN NULL ELSE b.numero_factura END,
                       b.origen, b.fecha_arribo, b.desactivado,
                       CASE WHEN EXISTS (
                           SELECT 1 FROM dbo.plan_traccion_detalle pd
                           INNER JOIN dbo.plan_traccion_semanal ps ON ps.id_plan = pd.id_plan
                           WHERE pd.id_contenedor = b.id_contenedor AND ps.estado = 'Confirmado'
                       ) THEN 1 ELSE 0 END,
                       c.motivo_desactivado, c.detalle_desactivado,
                       LTRIM(RTRIM(CONCAT(u.nombre, ' ', u.apellido))), c.fecha_desactivado
                FROM ({_SQL_DISPONIBILIDAD}) b
                INNER JOIN dbo.contenedor c ON c.id_contenedor = b.id_contenedor
                LEFT JOIN dbo.usuario u ON u.id_usuario = c.id_usuario_desactivo
                LEFT JOIN dbo.contenedor_origen_ventana v ON v.origen = b.origen
                WHERE b.cancelado = 0
                  AND (b.desactivado = 1 OR b.fecha_arribo IS NULL
                       OR b.fecha_arribo >= DATEADD(DAY, -COALESCE(v.ventana_dias, ?), {SQL_HOY_AR}))
                  AND (b.desactivado = 1
                       OR NOT EXISTS (SELECT 1 FROM dbo.contenedor_detalle)
                       OR EXISTS (SELECT 1 FROM dbo.contenedor_detalle cd WHERE cd.id_contenedor = b.id_contenedor))
            """
            params: List[Any] = [VENTANA_DIAS_DEFAULT]
            if origen:
                sql += " AND b.origen = ?"
                params.append(origen.strip().upper())
            sql += " ORDER BY b.provisoria, b.numero_factura, b.numero_contenedor"
            cursor.execute(sql, params)
            return [
                ContenedorGestionOut(
                    id_contenedor=int(r[0]),
                    numero_contenedor=str(r[1]).strip(),
                    id_factura=int(r[2]),
                    numero_factura=str(r[3]).strip() if r[3] else None,
                    origen=str(r[4]) if r[4] else None,
                    fecha_arribo=r[5],
                    desactivado=bool(r[6]),
                    en_plan_confirmado=bool(r[7]),
                    motivo=r[8] if r[8] else None,
                    detalle=r[9],
                    usuario=r[10] or None,
                    fecha=r[11],
                )
                for r in cursor.fetchall()
            ]
        finally:
            cursor.close()
            conn.close()

    def get_info_materiales(self, materiales: List[str]) -> Dict[str, Tuple[str, str]]:
        if not materiales:
            return {}
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            info: Dict[str, Tuple[str, str]] = {}
            for marcas, lote in lotes_in(materiales):
                cursor.execute(
                    f"SELECT id_material, nombre, COALESCE(unidad, 'UN') FROM dbo.material WHERE id_material IN ({marcas})",
                    lote,
                )
                for r in cursor.fetchall():
                    info[str(r[0]).strip()] = (str(r[1] or r[0]).strip(), str(r[2] or "UN").strip())
            return info
        finally:
            cursor.close()
            conn.close()

    def get_consumo_planificado(
        self, materiales: List[str], desde: datetime.date, hasta: datetime.date
    ) -> Dict[Tuple[str, datetime.date], Decimal]:
        if not materiales:
            return {}
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            consumos: Dict[Tuple[str, datetime.date], Decimal] = {}
            for marcas, lote in lotes_in(materiales):
                cursor.execute(
                    f"""
                    SELECT b.id_material_insumo, p.fecha,
                           CAST(SUM(p.cantidad_planificada * b.factor_consumo_total) AS DECIMAL(18,4))
                    FROM dbo.produccion_planificada p
                    INNER JOIN dbo.bom_explosion_plana b ON p.id_producto = b.id_producto_raiz
                    INNER JOIN dbo.bom_version v ON v.id_version = b.id_version AND v.es_vigente = 1
                    WHERE p.fecha >= ? AND p.fecha <= ? AND b.id_material_insumo IN ({marcas})
                    GROUP BY b.id_material_insumo, p.fecha
                    """,
                    [desde, hasta, *lote],
                )
                for r in cursor.fetchall():
                    consumos[(str(r[0]).strip(), r[1])] = Decimal(str(r[2] or 0))
            return consumos
        finally:
            cursor.close()
            conn.close()

    def get_consumo_promedio_mes(
        self, materiales: List[str], mes: datetime.date
    ) -> Dict[str, Decimal]:
        if not materiales:
            return {}
        desde = mes.replace(day=1)
        hasta = (desde.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT COUNT(DISTINCT fecha) FROM dbo.produccion_planificada
                WHERE fecha >= ? AND fecha < ? AND cantidad_planificada > 0
                """,
                (desde, hasta),
            )
            dias_activos = int(cursor.fetchone()[0] or 0)
            if dias_activos == 0:
                return {}
            promedios: Dict[str, Decimal] = {}
            for marcas, lote in lotes_in(materiales):
                cursor.execute(
                    f"""
                    SELECT b.id_material_insumo,
                           CAST(SUM(p.cantidad_planificada * b.factor_consumo_total) AS DECIMAL(18,4))
                    FROM dbo.produccion_planificada p
                    INNER JOIN dbo.bom_explosion_plana b ON p.id_producto = b.id_producto_raiz
                    INNER JOIN dbo.bom_version v ON v.id_version = b.id_version AND v.es_vigente = 1
                    WHERE p.fecha >= ? AND p.fecha < ? AND b.id_material_insumo IN ({marcas})
                    GROUP BY b.id_material_insumo
                    """,
                    [desde, hasta, *lote],
                )
                for r in cursor.fetchall():
                    total = Decimal(str(r[1] or 0))
                    if total > 0:
                        promedios[str(r[0]).strip()] = total / Decimal(dias_activos)
            return promedios
        finally:
            cursor.close()
            conn.close()

    def get_detalles_plan(self, id_plan: int) -> List[Tuple[int, str, datetime.date]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT pd.id_contenedor, c.numero_contenedor, pd.fecha_asignada
                FROM dbo.plan_traccion_detalle pd
                INNER JOIN dbo.contenedor c ON c.id_contenedor = pd.id_contenedor
                WHERE pd.id_plan = ?
                """,
                (id_plan,),
            )
            return [(int(r[0]), str(r[1]).strip(), r[2]) for r in cursor.fetchall()]
        finally:
            cursor.close()
            conn.close()

    def get_ingresos_planificados(
        self, desde: datetime.date, hasta: datetime.date, origen: Optional[str] = None
    ) -> Dict[Tuple[str, datetime.date], Decimal]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            sql = """
                SELECT cd.id_material, pd.fecha_asignada, SUM(cd.cantidad)
                FROM dbo.plan_traccion_detalle pd
                INNER JOIN dbo.contenedor c ON c.id_contenedor = pd.id_contenedor
                LEFT JOIN dbo.contenedor_factura f ON f.id_factura = c.id_factura
                INNER JOIN dbo.contenedor_detalle cd ON cd.id_contenedor = c.id_contenedor
                WHERE pd.fecha_asignada >= ? AND pd.fecha_asignada <= ?
                  AND cd.id_material IS NOT NULL
            """
            params: List[Any] = [desde, hasta]
            if origen:
                sql += " AND UPPER(COALESCE(c.origen, f.origen)) = ?"
                params.append(origen.strip().upper())
            cursor.execute(sql + " GROUP BY cd.id_material, pd.fecha_asignada", params)
            return {(str(r[0]).strip(), r[1]): Decimal(str(r[2] or 0)) for r in cursor.fetchall()}
        finally:
            cursor.close()
            conn.close()

    def get_previsualizaciones(
        self, desde: Optional[datetime.date] = None, hasta: Optional[datetime.date] = None
    ) -> Dict[int, datetime.date]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            sql = "SELECT id_factura, fecha FROM dbo.contenedor_previsualizacion_factura WHERE 1 = 1"
            params: List[Any] = []
            if desde is not None:
                sql += " AND fecha >= ?"
                params.append(desde)
            if hasta is not None:
                sql += " AND fecha <= ?"
                params.append(hasta)
            cursor.execute(sql, params)
            return {int(r[0]): r[1] for r in cursor.fetchall()}
        finally:
            cursor.close()
            conn.close()

    def get_facturas_por_id(self, ids: List[int]) -> Dict[int, Tuple[str, Optional[str]]]:
        if not ids:
            return {}
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            resultado: Dict[int, Tuple[str, Optional[str]]] = {}
            for marcas, lote in lotes_in(sorted(set(ids))):
                cursor.execute(
                    f"""
                    SELECT f.id_factura, f.numero_factura,
                           COALESCE(UPPER(LTRIM(RTRIM(f.origen))), MAX(UPPER(LTRIM(RTRIM(c.origen)))))
                    FROM dbo.contenedor_factura f
                    LEFT JOIN dbo.contenedor c ON c.id_factura = f.id_factura
                    WHERE f.id_factura IN ({marcas})
                    GROUP BY f.id_factura, f.numero_factura, f.origen
                    """,
                    lote,
                )
                for r in cursor.fetchall():
                    resultado[int(r[0])] = (str(r[1]), r[2])
            return resultado
        finally:
            cursor.close()
            conn.close()

    def guardar_previsualizacion(self, id_factura: int, fecha: datetime.date, id_usuario: Optional[int]) -> None:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                f"""
                MERGE dbo.contenedor_previsualizacion_factura WITH (HOLDLOCK) AS t
                USING (SELECT ? AS id_factura) AS s ON t.id_factura = s.id_factura
                WHEN MATCHED THEN
                    UPDATE SET fecha = ?, id_usuario = ?, fecha_actualizacion = {SQL_AHORA_AR}
                WHEN NOT MATCHED THEN
                    INSERT (id_factura, fecha, id_usuario, fecha_actualizacion)
                    VALUES (s.id_factura, ?, ?, {SQL_AHORA_AR});
                """,
                (id_factura, fecha, id_usuario, fecha, id_usuario),
            )
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def quitar_previsualizacion(self, id_factura: int) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute("DELETE FROM dbo.contenedor_previsualizacion_factura WHERE id_factura = ?", (id_factura,))
            borradas = cursor.rowcount
            conn.commit()
            return borradas > 0
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def get_lineas_previsualizables(self, origen: Optional[str] = None) -> List[LineaFactura]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            sql = f"""
                SELECT fx.id_factura, fx.numero_factura, c.id_contenedor,
                       UPPER(LTRIM(RTRIM(COALESCE(c.origen, f.origen)))) AS origen,
                       d.id_material, d.pn_factura, d.cantidad, {_SQL_FECHA_ARRIBO} AS fecha_arribo
                FROM dbo.contenedor_detalle d
                INNER JOIN dbo.contenedor c ON c.id_contenedor = d.id_contenedor
                INNER JOIN dbo.contenedor_factura f ON f.id_factura = c.id_factura
                INNER JOIN dbo.contenedor_factura fx ON fx.numero_factura = COALESCE(d.numero_factura, f.numero_factura)
                WHERE fx.numero_factura NOT IN {_SQL_FACTURAS_PROVISORIAS}
                  AND c.desactivado = 0
                  AND NOT EXISTS (SELECT 1 FROM dbo.plan_traccion_detalle pd WHERE pd.id_contenedor = c.id_contenedor)
            """
            params: List[Any] = []
            if origen:
                sql += " AND UPPER(LTRIM(RTRIM(COALESCE(c.origen, f.origen)))) = ?"
                params.append(origen.strip().upper())
            cursor.execute(sql, params)
            return [
                LineaFactura(
                    id_factura=int(r[0]),
                    numero_factura=str(r[1]).strip(),
                    id_contenedor=int(r[2]),
                    origen=str(r[3]).strip() if r[3] else None,
                    id_material=str(r[4]).strip() if r[4] else None,
                    pn_factura=str(r[5]).strip(),
                    cantidad=Decimal(str(r[6] or 0)),
                    fecha_arribo=r[7],
                )
                for r in cursor.fetchall()
            ]
        finally:
            cursor.close()
            conn.close()

    def get_conteo_contenedores_planificados(
        self, desde: datetime.date, hasta: datetime.date, origen: Optional[str] = None
    ) -> Dict[datetime.date, int]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            sql = """
                SELECT pd.fecha_asignada, COUNT(DISTINCT pd.id_contenedor)
                FROM dbo.plan_traccion_detalle pd
                INNER JOIN dbo.contenedor c ON c.id_contenedor = pd.id_contenedor
                LEFT JOIN dbo.contenedor_factura f ON f.id_factura = c.id_factura
                WHERE pd.fecha_asignada >= ? AND pd.fecha_asignada <= ?
            """
            params: List[Any] = [desde, hasta]
            if origen:
                sql += " AND UPPER(COALESCE(c.origen, f.origen)) = ?"
                params.append(origen.strip().upper())
            cursor.execute(sql + " GROUP BY pd.fecha_asignada", params)
            return {r[0]: int(r[1]) for r in cursor.fetchall()}
        finally:
            cursor.close()
            conn.close()

    def get_transitos_rundown_de_contenedores(
        self, materiales: List[str], desde: datetime.date, hasta: datetime.date
    ) -> Dict[Tuple[str, datetime.date], Decimal]:
        if not materiales:
            return {}
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            resultado: Dict[Tuple[str, datetime.date], Decimal] = {}
            for marcas, lote in lotes_in(materiales):
                cursor.execute(
                    f"""
                    SELECT a.id_material, a.fecha_eta, SUM(a.cantidad)
                    FROM dbo.rundown_transito_arribo a
                    WHERE a.fecha_eta >= ? AND a.fecha_eta <= ?
                      AND a.id_material IN ({marcas})
                      AND a.factura_numero IS NOT NULL
                      AND EXISTS (
                          SELECT 1 FROM dbo.contenedor_factura f
                          WHERE f.numero_factura NOT IN {_SQL_FACTURAS_PROVISORIAS}
                            AND LEFT(f.numero_factura, 50) = a.factura_numero
                      )
                    GROUP BY a.id_material, a.fecha_eta
                    """,
                    [desde, hasta, *lote],
                )
                for r in cursor.fetchall():
                    resultado[(str(r[0]).strip(), r[1])] = Decimal(str(r[2] or 0))
            return resultado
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
