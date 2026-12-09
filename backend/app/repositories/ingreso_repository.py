from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple
import pyodbc

from app.core.config import get_db_connection
from app.core.time import get_argentina_now, get_argentina_today
from app.repositories.auditoria_repository import AuditoriaRepository
from app.repositories.ingreso_calculo import cantidad_faltante, estado_final_recepcion
from app.repositories.stock_movimientos import aplicar_ingreso_confirmado
from app.schemas.ingreso import IngresoConfirmarRecepcion, IngresoCreate, IngresoRecepcionItem
from app.core.auditoria_detalle import construir_detalle, items_cantidades, tipo_evento_recepcion


class IngresoRepository:
    def __init__(self, connection_factory=get_db_connection) -> None:
        self._get_connection = connection_factory
        self._auditoria = AuditoriaRepository()

    def get_ingresos(
        self,
        estado: Optional[str] = None,
        id_proveedor: Optional[int] = None,
        search: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            where_clauses: List[str] = []
            params: List[Any] = []

            if estado and estado != "all":
                where_clauses.append("im.estado = ?")
                params.append(estado)

            if id_proveedor and id_proveedor > 0:
                where_clauses.append("im.id_proveedor = ?")
                params.append(id_proveedor)

            if search and search.strip():
                term = f"%{search.strip()}%"
                compacto = "%" + "".join(c for c in search.strip() if c not in "- ") + "%"
                where_clauses.append(
                    "(im.numero_factura LIKE ? OR im.orden_compra LIKE ? OR p.nombre LIKE ? "
                    "OR REPLACE(REPLACE(im.numero_factura, '-', ''), ' ', '') LIKE ? OR REPLACE(REPLACE(im.orden_compra, '-', ''), ' ', '') LIKE ?)"
                )
                params.extend([term, term, term, compacto, compacto])

            where_str = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

            sql = f"""
                SELECT TOP (?)
                    im.id_ingreso, im.id_proveedor, p.nombre AS nombre_proveedor,
                    p.codigo_proveedor, ISNULL(p.deposito_en_planta, 0) AS deposito_en_planta,
                    im.numero_factura, im.orden_compra, im.estado,
                    im.fecha_emision, im.fecha_recepcion,
                    im.id_usuario AS id_usuario_creacion,
                    u_crea.nombre AS usuario_creacion,
                    im.id_usuario_recepcion,
                    u_rec.nombre AS usuario_recepcion,
                    im.observacion, im.fecha_estimada_llegada, im.tipo_via
                FROM dbo.ingreso_material im
                INNER JOIN dbo.proveedor p ON im.id_proveedor = p.id_proveedor
                LEFT JOIN dbo.usuario u_crea ON im.id_usuario = u_crea.id_usuario
                LEFT JOIN dbo.usuario u_rec ON im.id_usuario_recepcion = u_rec.id_usuario
                {where_str}
                ORDER BY im.id_ingreso DESC
            """
            cursor.execute(sql, [max(1, min(int(limit), 500)), *params])
            rows = cursor.fetchall()
            if not rows:
                return []

            ingresos: List[Dict[str, Any]] = []
            ingreso_ids: List[int] = []
            for r in rows:
                i_id = int(r[0])
                ingreso_ids.append(i_id)
                ingresos.append({
                    "id_ingreso": i_id,
                    "id_proveedor": int(r[1]),
                    "nombre_proveedor": str(r[2]),
                    "codigo_proveedor": str(r[3]),
                    "deposito_en_planta": bool(r[4]),
                    "numero_factura": str(r[5] or ""),
                    "orden_compra": str(r[6]) if r[6] else None,
                    "estado": str(r[7] or "pendiente"),
                    "fecha_emision": r[8],
                    "fecha_recepcion": r[9],
                    "id_usuario_creacion": int(r[10]) if r[10] is not None else None,
                    "usuario_creacion": str(r[11]).strip() if r[11] else None,
                    "id_usuario_recepcion": int(r[12]) if r[12] is not None else None,
                    "usuario_recepcion": str(r[13]).strip() if r[13] else None,
                    "observacion": str(r[14]) if r[14] else None,
                    "fecha_estimada_llegada": r[15],
                    "tipo_via": str(r[16]) if r[16] else None,
                    "cantidad_faltante": 0.0,
                    "total_items": 0,
                    "items": [],
                })

            placeholders = ",".join("?" for _ in ingreso_ids)
            sql_items = f"""
                SELECT imd.id_ingreso, imd.id_ingreso_detalle, imd.id_material,
                       m.nombre AS nombre_material, ISNULL(m.unidad, 'UN') AS unidad,
                       CAST(imd.cantidad_facturada AS FLOAT) AS cantidad_facturada,
                       CAST(imd.cantidad_recibida AS FLOAT) AS cantidad_recibida,
                       ISNULL(imd.conforme, 1) AS conforme, imd.observacion
                FROM dbo.ingreso_material_detalle imd
                LEFT JOIN dbo.material m ON imd.id_material = m.id_material
                WHERE imd.id_ingreso IN ({placeholders})
                ORDER BY imd.id_ingreso, imd.id_ingreso_detalle ASC
            """
            cursor.execute(sql_items, ingreso_ids)
            items_by_ingreso: Dict[int, List[Dict[str, Any]]] = {i_id: [] for i_id in ingreso_ids}
            for ir in cursor.fetchall():
                ing_id = int(ir[0])
                items_by_ingreso[ing_id].append({
                    "id_ingreso_detalle": int(ir[1]),
                    "id_material": str(ir[2]),
                    "nombre_material": str(ir[3] or ir[2]),
                    "unidad": str(ir[4] or "UN"),
                    "cantidad_facturada": float(ir[5] or 0.0),
                    "cantidad_recibida": float(ir[6]) if ir[6] is not None else None,
                    "conforme": bool(ir[7]),
                    "observacion": str(ir[8]) if ir[8] else None,
                    "cantidad_faltante": cantidad_faltante(float(ir[5] or 0.0), float(ir[6]) if ir[6] is not None else None),
                })

            for ing in ingresos:
                ing["items"] = items_by_ingreso.get(ing["id_ingreso"], [])
                ing["total_items"] = len(ing["items"])
                ing["cantidad_faltante"] = (
                    0.0 if ing["estado"] == "pendiente" else sum(it["cantidad_faltante"] for it in ing["items"])
                )

            return ingresos
        finally:
            cursor.close()
            conn.close()

    def get_ingreso_by_id(self, id_ingreso: int) -> Optional[Dict[str, Any]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            sql = """
                SELECT im.id_ingreso, im.id_proveedor, p.nombre AS nombre_proveedor,
                       p.codigo_proveedor, ISNULL(p.deposito_en_planta, 0) AS deposito_en_planta,
                       im.numero_factura, im.orden_compra, im.estado,
                       im.fecha_emision, im.fecha_recepcion,
                       im.id_usuario AS id_usuario_creacion,
                       u_crea.nombre AS usuario_creacion,
                       im.id_usuario_recepcion,
                       u_rec.nombre AS usuario_recepcion,
                       im.observacion, im.fecha_estimada_llegada, im.tipo_via
                FROM dbo.ingreso_material im
                INNER JOIN dbo.proveedor p ON im.id_proveedor = p.id_proveedor
                LEFT JOIN dbo.usuario u_crea ON im.id_usuario = u_crea.id_usuario
                LEFT JOIN dbo.usuario u_rec ON im.id_usuario_recepcion = u_rec.id_usuario
                WHERE im.id_ingreso = ?
            """
            cursor.execute(sql, (id_ingreso,))
            r = cursor.fetchone()
            if not r:
                return None

            ingreso = {
                "id_ingreso": int(r[0]),
                "id_proveedor": int(r[1]),
                "nombre_proveedor": str(r[2]),
                "codigo_proveedor": str(r[3]),
                "deposito_en_planta": bool(r[4]),
                "numero_factura": str(r[5] or ""),
                "orden_compra": str(r[6]) if r[6] else None,
                "estado": str(r[7] or "pendiente"),
                "fecha_emision": r[8],
                "fecha_recepcion": r[9],
                "id_usuario_creacion": int(r[10]) if r[10] is not None else None,
                "usuario_creacion": str(r[11]).strip() if r[11] else None,
                "id_usuario_recepcion": int(r[12]) if r[12] is not None else None,
                "usuario_recepcion": str(r[13]).strip() if r[13] else None,
                "observacion": str(r[14]) if r[14] else None,
                "fecha_estimada_llegada": r[15],
                "tipo_via": str(r[16]) if r[16] else None,
                "cantidad_faltante": 0.0,
                "total_items": 0,
                "items": [],
            }

            cursor.execute(
                """
                SELECT imd.id_ingreso_detalle, imd.id_material,
                       m.nombre AS nombre_material, ISNULL(m.unidad, 'UN') AS unidad,
                       CAST(imd.cantidad_facturada AS FLOAT) AS cantidad_facturada,
                       CAST(imd.cantidad_recibida AS FLOAT) AS cantidad_recibida,
                       ISNULL(imd.conforme, 1) AS conforme, imd.observacion
                FROM dbo.ingreso_material_detalle imd
                LEFT JOIN dbo.material m ON imd.id_material = m.id_material
                WHERE imd.id_ingreso = ?
                ORDER BY imd.id_ingreso_detalle ASC
                """,
                (id_ingreso,),
            )
            items = []
            for ir in cursor.fetchall():
                items.append({
                    "id_ingreso_detalle": int(ir[0]),
                    "id_material": str(ir[1]),
                    "nombre_material": str(ir[2] or ir[1]),
                    "unidad": str(ir[3] or "UN"),
                    "cantidad_facturada": float(ir[4] or 0.0),
                    "cantidad_recibida": float(ir[5]) if ir[5] is not None else None,
                    "conforme": bool(ir[6]),
                    "observacion": str(ir[7]) if ir[7] else None,
                    "cantidad_faltante": cantidad_faltante(float(ir[4] or 0.0), float(ir[5]) if ir[5] is not None else None),
                })

            ingreso["items"] = items
            ingreso["total_items"] = len(items)
            ingreso["cantidad_faltante"] = (
                0.0 if ingreso["estado"] == "pendiente" else sum(it["cantidad_faltante"] for it in items)
            )
            return ingreso
        finally:
            cursor.close()
            conn.close()

    def create_ingreso(self, data: IngresoCreate, id_usuario: Optional[int] = None) -> int:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            clean_factura = data.numero_factura.strip()
            cursor.execute(
                "SELECT 1 FROM dbo.ingreso_material WHERE UPPER(LTRIM(RTRIM(numero_factura))) = UPPER(LTRIM(RTRIM(?)))",
                (clean_factura,),
            )
            if cursor.fetchone():
                raise ValueError(
                    f"El número de factura '{clean_factura}' ya existe en el sistema. Los números de factura deben ser únicos."
                )

            user_id = id_usuario
            if user_id:
                cursor.execute("SELECT 1 FROM dbo.usuario WHERE id_usuario = ?", (user_id,))
                if not cursor.fetchone():
                    user_id = None
            if not user_id:
                cursor.execute("SELECT TOP 1 id_usuario FROM dbo.usuario WHERE activo = 1 ORDER BY id_usuario ASC")
                u_row = cursor.fetchone()
                user_id = int(u_row[0]) if u_row else 1

            cursor.execute(
                """
                INSERT INTO dbo.ingreso_material (
                    id_proveedor, nro_remito_proveedor, numero_factura, orden_compra,
                    id_usuario, fecha_recibida, fecha_emision, completo, estado, observacion,
                    fecha_estimada_llegada, tipo_via
                )
                OUTPUT INSERTED.id_ingreso
                VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'pendiente', ?, ?, ?)
                """,
                (
                    data.id_proveedor,
                    data.numero_factura.strip(),
                    data.numero_factura.strip(),
                    data.orden_compra.strip() if data.orden_compra else None,
                    user_id,
                    data.fecha_emision or get_argentina_today(),
                    data.fecha_emision or get_argentina_today(),
                    data.observacion,
                    data.fecha_estimada_llegada,
                    data.tipo_via,
                ),
            )
            id_ingreso = int(cursor.fetchone()[0])
            po_numero = data.orden_compra.strip() if data.orden_compra else None
            cursor.execute("SELECT nombre FROM dbo.proveedor WHERE id_proveedor = ?", (data.id_proveedor,))
            fila_proveedor = cursor.fetchone()

            for it in data.items:
                cursor.execute(
                    """
                    INSERT INTO dbo.ingreso_material_detalle (
                        id_ingreso, id_material, cantidad_facturada, cantidad_recibida, conforme, observacion
                    )
                    VALUES (?, ?, ?, 0.0, 1, ?)
                    """,
                    (id_ingreso, it.id_material.strip(), it.cantidad_facturada, it.observacion),
                )
                if not data.confirmar_inmediato and data.fecha_estimada_llegada and data.tipo_via:
                    self._upsert_arribo_planificado(
                        cursor,
                        data.id_proveedor,
                        it.id_material.strip(),
                        clean_factura,
                        po_numero,
                        it.cantidad_facturada,
                        data.fecha_estimada_llegada,
                        data.tipo_via,
                    )

            self._auditoria.registrar_evento(
                "ingreso",
                str(id_ingreso),
                "alta",
                user_id,
                construir_detalle({
                    "factura": clean_factura,
                    "oc": po_numero,
                    "proveedor": str(fila_proveedor[0]) if fila_proveedor else None,
                    "via": data.tipo_via,
                    "fecha_estimada": data.fecha_estimada_llegada,
                    "items": items_cantidades((it.id_material.strip(), it.cantidad_facturada) for it in data.items),
                }),
                cursor=cursor,
            )
            conn.commit()

            if data.confirmar_inmediato:
                recep_payload = IngresoConfirmarRecepcion(
                    fecha_recepcion=data.fecha_recepcion or data.fecha_emision or get_argentina_today(),
                    observacion=data.observacion,
                    items=[
                        IngresoRecepcionItem(
                            id_material=it.id_material.strip(),
                            cantidad_recibida=it.cantidad_facturada,
                            conforme=True,
                            observacion=it.observacion,
                        )
                        for it in data.items
                    ],
                )
                self.confirmar_recepcion(id_ingreso, recep_payload, id_usuario=user_id)

            return id_ingreso
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def _upsert_arribo_planificado(
        self, cursor: pyodbc.Cursor, id_proveedor: int, id_material: str,
        factura: str, po: Optional[str], cantidad: float, fecha_eta: date, tipo_via: str,
    ) -> None:
        factura = factura.strip()
        po = (po.strip() or None) if po else None
        cursor.execute(
            """
            SELECT TOP 1 id_transito
            FROM dbo.rundown_transito_arribo
            WHERE id_proveedor = ? AND id_material = ? AND destino = 'total' AND estado = 'planificado'
              AND (
                LTRIM(RTRIM(ISNULL(factura_numero, ''))) = ?
                OR (
                  ? IS NOT NULL
                  AND LTRIM(RTRIM(ISNULL(factura_numero, ''))) = ''
                  AND LTRIM(RTRIM(ISNULL(po_numero, ''))) = ?
                )
              )
            ORDER BY CASE WHEN LTRIM(RTRIM(ISNULL(factura_numero, ''))) = ? THEN 0 ELSE 1 END, id_transito DESC
            """,
            (id_proveedor, id_material, factura, po, po, factura),
        )
        existente = cursor.fetchone()
        id_existente = int(existente[0]) if existente else None

        if id_existente is not None:
            cursor.execute(
                """
                UPDATE dbo.rundown_transito_arribo
                SET cantidad = ?, fecha_eta = ?, tipo_via = ?, factura_numero = ?, po_numero = ?
                WHERE id_transito = ?
                """,
                (cantidad, fecha_eta, tipo_via, factura, po, id_existente),
            )
            return

        cursor.execute(
            """
            INSERT INTO dbo.rundown_transito_arribo (
                id_proveedor, id_material, fecha_eta, tipo_via, po_numero, factura_numero,
                cantidad, observacion, estado, destino
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'planificado', 'total')
            """,
            (
                id_proveedor, id_material, fecha_eta, tipo_via, po, factura, cantidad,
                f"Factura {factura} pendiente de recepción",
            ),
        )

    def _sumar_arribo_confirmado(
        self, cursor: pyodbc.Cursor, id_proveedor: int, id_material: str, fecha_eta: date,
        tipo_via: str, po: Optional[str], factura: str, cantidad: float,
    ) -> None:
        cursor.execute(
            """
            SELECT TOP 1 id_transito
            FROM dbo.rundown_transito_arribo
            WHERE id_material = ? AND destino = 'total' AND estado = 'confirmado'
              AND fecha_eta = ? AND tipo_via = ? AND LTRIM(RTRIM(factura_numero)) = ?
            ORDER BY id_transito DESC
            """,
            (id_material, fecha_eta, tipo_via, factura),
        )
        propio = cursor.fetchone()
        if propio:
            cursor.execute(
                "UPDATE dbo.rundown_transito_arribo SET cantidad = cantidad + ? WHERE id_transito = ?",
                (cantidad, int(propio[0])),
            )
            return

        cursor.execute(
            """
            INSERT INTO dbo.rundown_transito_arribo (
                id_proveedor, id_material, fecha_eta, tipo_via, po_numero, factura_numero,
                cantidad, observacion, estado, destino
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'confirmado', 'total')
            """,
            (
                id_proveedor, id_material, fecha_eta, tipo_via, po, factura, cantidad,
                f"Recepción confirmada el {fecha_eta.strftime('%d/%m/%Y')} | Factura {factura}",
            ),
        )

    def confirmar_recepcion(
        self, id_ingreso: int, data: IngresoConfirmarRecepcion, id_usuario: Optional[int] = None
    ) -> Dict[str, Any]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT im.id_proveedor, im.numero_factura, im.orden_compra, im.estado,
                       ISNULL(p.deposito_en_planta, 0) AS deposito_en_planta, im.tipo_via
                FROM dbo.ingreso_material im WITH (UPDLOCK, HOLDLOCK)
                INNER JOIN dbo.proveedor p ON im.id_proveedor = p.id_proveedor
                WHERE im.id_ingreso = ?
                """,
                (id_ingreso,),
            )
            row = cursor.fetchone()
            if not row:
                raise ValueError(f"Comprobante de ingreso #{id_ingreso} no encontrado")

            id_prov = int(row[0])
            nro_factura = str(row[1] or "")
            po_numero = str(row[2]) if row[2] else None
            estado_actual = str(row[3] or "pendiente")
            dep_planta = bool(row[4])
            tipo_via_ingreso = str(row[5]) if row[5] else "Local"

            if estado_actual in ("completo", "incompleto"):
                raise ValueError(f"El ingreso #{id_ingreso} ya fue recibido")

            user_id = id_usuario
            if user_id:
                cursor.execute("SELECT 1 FROM dbo.usuario WHERE id_usuario = ?", (user_id,))
                if not cursor.fetchone():
                    user_id = None
            if not user_id:
                cursor.execute("SELECT TOP 1 id_usuario FROM dbo.usuario WHERE activo = 1 ORDER BY id_usuario ASC")
                u_row = cursor.fetchone()
                user_id = int(u_row[0]) if u_row else 1

            fecha_recep_date = data.fecha_recepcion or get_argentina_today()
            now_dt = get_argentina_now()

            cursor.execute(
                """
                SELECT id_ingreso_detalle, id_material, CAST(cantidad_facturada AS FLOAT), CAST(ISNULL(cantidad_recibida, 0.0) AS FLOAT)
                FROM dbo.ingreso_material_detalle WITH (UPDLOCK, HOLDLOCK)
                WHERE id_ingreso = ?
                """,
                (id_ingreso,),
            )
            detalles_map = {str(r[1]): {"id_detalle": int(r[0]), "facturada": float(r[2]), "recibida_ant": float(r[3])} for r in cursor.fetchall()}

            rec_input_map = {it.id_material.strip(): it for it in data.items}

            cantidades_finales: List[Tuple[float, float]] = []
            recibidos: List[Tuple[str, float]] = []
            faltantes: List[Tuple[str, float]] = []

            for id_mat, det_info in detalles_map.items():
                in_item = rec_input_map.get(id_mat)
                cant_rec_ahora = float(in_item.cantidad_recibida) if in_item is not None else det_info["facturada"]
                conforme_val = bool(in_item.conforme) if in_item is not None else True
                obs_val = in_item.observacion if in_item is not None else None

                cant_delta = round(cant_rec_ahora - det_info["recibida_ant"], 2)
                cursor.execute(
                    """
                    UPDATE dbo.ingreso_material_detalle
                    SET cantidad_recibida = ?, conforme = ?, observacion = COALESCE(?, observacion)
                    WHERE id_ingreso = ? AND id_material = ?
                    """,
                    (cant_rec_ahora, 1 if conforme_val else 0, obs_val, id_ingreso, id_mat),
                )
                cantidades_finales.append((det_info["facturada"], cant_rec_ahora))
                recibidos.append((id_mat, cant_rec_ahora))
                faltante_item = cantidad_faltante(det_info["facturada"], cant_rec_ahora)
                if faltante_item > 0:
                    faltantes.append((id_mat, faltante_item))

                cursor.execute(
                    """
                    DELETE FROM dbo.rundown_transito_arribo
                    WHERE id_proveedor = ? AND id_material = ? AND estado = 'planificado'
                      AND LTRIM(RTRIM(factura_numero)) = ?
                    """,
                    (id_prov, id_mat, nro_factura.strip()),
                )

                if cant_delta > 0:
                    aplicar_ingreso_confirmado(
                        cursor,
                        id_mat,
                        cant_delta,
                        dep_planta,
                        user_id,
                        f"Recepción factura {nro_factura} (#{id_ingreso}) en {'Planta' if dep_planta else 'CL2'}",
                    )
                    self._sumar_arribo_confirmado(
                        cursor, id_prov, id_mat, fecha_recep_date, tipo_via_ingreso,
                        po_numero, nro_factura.strip(), cant_delta,
                    )

            nuevo_estado = estado_final_recepcion(cantidades_finales)

            cursor.execute(
                """
                UPDATE dbo.ingreso_material
                SET estado = ?,
                    completo = ?,
                    fecha_recepcion = ?,
                    id_usuario_recepcion = ?,
                    observacion = COALESCE(?, observacion)
                WHERE id_ingreso = ?
                """,
                (
                    nuevo_estado,
                    1 if nuevo_estado == "completo" else 0,
                    now_dt,
                    user_id,
                    data.observacion,
                    id_ingreso,
                ),
            )

            self._auditoria.registrar_evento(
                "ingreso",
                str(id_ingreso),
                tipo_evento_recepcion(faltantes),
                user_id,
                construir_detalle({
                    "factura": nro_factura.strip(),
                    "fecha_recepcion": fecha_recep_date,
                    "recibidos": items_cantidades(recibidos),
                    "faltantes": items_cantidades(faltantes) if faltantes else None,
                }),
                cursor=cursor,
            )

            conn.commit()
            return self.get_ingreso_by_id(id_ingreso) or {}
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def delete_ingreso(self, id_ingreso: int, id_usuario: Optional[int] = None) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT im.id_ingreso, im.numero_factura, im.estado, im.id_proveedor, ISNULL(p.deposito_en_planta, 0) AS deposito_en_planta
                FROM dbo.ingreso_material im
                INNER JOIN dbo.proveedor p ON im.id_proveedor = p.id_proveedor
                WHERE im.id_ingreso = ?
                """,
                (id_ingreso,),
            )
            ing_row = cursor.fetchone()
            if not ing_row:
                return False

            nro_factura = str(ing_row[1] or "")
            id_proveedor = int(ing_row[3])
            deposito_en_planta = bool(ing_row[4])
            estado_previo = str(ing_row[2] or "")
            revertidos: List[Tuple[str, float]] = []

            user_id = id_usuario
            if user_id:
                cursor.execute("SELECT 1 FROM dbo.usuario WHERE id_usuario = ?", (user_id,))
                if not cursor.fetchone():
                    user_id = None
            if not user_id:
                cursor.execute("SELECT TOP 1 id_usuario FROM dbo.usuario WHERE activo = 1 ORDER BY id_usuario ASC")
                u_row = cursor.fetchone()
                user_id = int(u_row[0]) if u_row else 1

            cursor.execute(
                "SELECT id_material, CAST(ISNULL(cantidad_recibida, 0.0) AS FLOAT) FROM dbo.ingreso_material_detalle WHERE id_ingreso = ?",
                (id_ingreso,),
            )
            for r in cursor.fetchall():
                id_mat = str(r[0])
                cant_rec = float(r[1] or 0.0)
                if cant_rec > 0:
                    revertidos.append((id_mat, cant_rec))
                    aplicar_ingreso_confirmado(
                        cursor,
                        id_mat,
                        -cant_rec,
                        deposito_en_planta,
                        user_id,
                        f"Reversión stock por eliminación remito #{nro_factura}",
                    )
                cursor.execute(
                    "DELETE FROM dbo.rundown_transito_arribo WHERE id_proveedor = ? AND id_material = ? AND LTRIM(RTRIM(factura_numero)) = ?",
                    (id_proveedor, id_mat, nro_factura.strip()),
                )

            self._auditoria.registrar_evento(
                "ingreso",
                str(id_ingreso),
                "eliminacion",
                id_usuario,
                construir_detalle({
                    "factura": nro_factura.strip(),
                    "estado_previo": estado_previo,
                    "revertido": items_cantidades(revertidos) if revertidos else None,
                }),
                cursor=cursor,
            )
            cursor.execute("UPDATE dbo.movimiento_stock SET id_ingreso = NULL WHERE id_ingreso = ?", (id_ingreso,))
            cursor.execute("DELETE FROM dbo.ingreso_material_detalle WHERE id_ingreso = ?", (id_ingreso,))
            cursor.execute("DELETE FROM dbo.ingreso_material WHERE id_ingreso = ?", (id_ingreso,))

            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()
