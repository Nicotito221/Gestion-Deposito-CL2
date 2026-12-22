import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Set, Tuple, Union
import pyodbc

from app.core.config import get_db_connection
from app.core.time import get_argentina_today, get_fecha_operativa_stock
from app.core.auditoria_detalle import construir_detalle, eventos_upsert_arribo
from app.repositories.auditoria_repository import AuditoriaRepository
from app.repositories.stock_movimientos import (
    aplicar_ingreso_confirmado,
    delta_confirmado,
    efecto_stock_confirmado,
    signo_stock,
    va_directo_a_planta,
)
from app.schemas.plan import PlanMes
from app.schemas.rundown import (
    PlanSemanalItemConfirm,
    RundownTransitoCreate,
    RundownTransitoOut,
)

_RANGO_MES = "fecha >= DATEFROMPARTS(?, ?, 1) AND fecha < DATEADD(month, 1, DATEFROMPARTS(?, ?, 1))"
_NO_SEMANAL = "ISNULL(ia.nombre_archivo, '') NOT LIKE 'Plan Semanal%'"


def _rango_mes(anio: int, mes: int) -> Tuple[int, int, int, int]:
    return (anio, mes, anio, mes)


def base_a_restaurar(tipo_borrado: str, restantes: Dict[str, float]) -> Dict[str, float]:
    return {tipo: valor for tipo, valor in restantes.items() if tipo != tipo_borrado}


PREDICADO_FACTURA = "LTRIM(RTRIM(ISNULL(factura_numero, ''))) = ?"


def lineas_plan_semanal(items: List[Any]) -> List[Tuple[str, str, date, float]]:
    grupos: Dict[Tuple[str, str, date], float] = {}
    for item in items:
        clave = (item.sd, item.id_producto, item.fecha)
        grupos[clave] = grupos.get(clave, 0.0) + float(item.cantidad)
    return [(sd, pid, f, cant) for (sd, pid, f), cant in grupos.items()]


def sumas_plan_semanal(items: List[Any]) -> List[Tuple[str, date, float]]:
    grupos: Dict[Tuple[str, date], float] = {}
    for item in items:
        clave = (item.id_producto, item.fecha)
        grupos[clave] = grupos.get(clave, 0.0) + float(item.cantidad)
    return [(pid, f, cant) for (pid, f), cant in grupos.items()]


def accion_calendario_dia(
    es_laboral: bool, fecha_planificada: bool, mes_con_plan: bool, factor: Optional[float] = None
) -> Optional[str]:
    if not es_laboral:
        return "borrar" if fecha_planificada else None
    if mes_con_plan and not fecha_planificada:
        return "completar"
    if fecha_planificada and factor is not None:
        return "recalcular"
    return None


def factor_desde_observacion(observacion: Optional[str]) -> float:
    m = re.match(r"\s*Factor\s+(\d+(?:[.,]\d+)?)\s*%", observacion or "")
    if not m:
        return 1.0
    valor = float(m.group(1).replace(",", ".")) / 100
    return valor if 0 < valor <= 1.0 else 1.0


def clave_factura(factura_numero: Optional[str]) -> str:
    return (factura_numero or "").strip()


def clave_busqueda_factura(factura_numero: Optional[str], factura_origen: Optional[str]) -> str:
    return clave_factura(factura_origen if factura_origen is not None else factura_numero)


def cantidad_en_destino(
    cantidad: float, fila_destino: Optional[Tuple[str, float, str]], estado: str, sumar: bool
) -> float:
    if sumar and fila_destino is not None and fila_destino[0] == estado:
        return cantidad + fila_destino[1]
    return cantidad


@dataclass(frozen=True)
class FilaArribo:
    id: int
    fecha: date
    tipo_via: str
    estado: str
    cantidad: float


@dataclass(frozen=True)
class MovimientoArribos:
    reubicados: Tuple[int, ...]
    absorbidos: Tuple[Tuple[int, int], ...]
    cantidades: Dict[int, float]


def planificar_arrastre(origen: List[FilaArribo], destino: List[FilaArribo]) -> MovimientoArribos:
    por_clave: Dict[Tuple[str, str], Tuple[int, float]] = {
        (f.tipo_via, f.estado): (f.id, f.cantidad) for f in destino
    }
    reubicados: List[int] = []
    absorbidos: List[Tuple[int, int]] = []
    cantidades: Dict[int, float] = {}
    for fila in origen:
        clave = (fila.tipo_via, fila.estado)
        if clave in por_clave:
            id_destino, acumulado = por_clave[clave]
            por_clave[clave] = (id_destino, acumulado + fila.cantidad)
            cantidades[id_destino] = acumulado + fila.cantidad
            absorbidos.append((fila.id, id_destino))
        else:
            por_clave[clave] = (fila.id, fila.cantidad)
            reubicados.append(fila.id)
    return MovimientoArribos(tuple(reubicados), tuple(absorbidos), cantidades)


def filas_tras_arrastre(
    origen: List[FilaArribo], destino: List[FilaArribo], movimiento: MovimientoArribos, fecha_destino: date
) -> List[FilaArribo]:
    eliminados = {id_origen for id_origen, _ in movimiento.absorbidos}
    reubicados = set(movimiento.reubicados)
    resultado: List[FilaArribo] = []
    for fila in [*destino, *origen]:
        if fila.id in eliminados:
            continue
        resultado.append(FilaArribo(
            id=fila.id,
            fecha=fecha_destino if fila.id in reubicados else fila.fecha,
            tipo_via=fila.tipo_via,
            estado=fila.estado,
            cantidad=movimiento.cantidades.get(fila.id, fila.cantidad),
        ))
    return resultado


def efecto_stock_filas(filas: List[FilaArribo]) -> float:
    return sum(efecto_stock_confirmado(f.estado, f.cantidad, f.tipo_via) for f in filas)


def total_base_con_planta(
    planta: float, base_total: Optional[float], base_planta: Optional[float]
) -> Optional[float]:
    if base_total is None:
        return None
    return planta + max(0.0, base_total - (base_planta or 0.0))


def elegir_filas_arribo(filas: List[Tuple[int, str]], estado_objetivo: str) -> Tuple[Optional[int], List[int]]:
    if not filas:
        return None, []
    ordenadas = sorted(filas, key=lambda f: 0 if f[1] == estado_objetivo else 1)
    return ordenadas[0][0], [f[0] for f in ordenadas[1:]]


class RundownRepository:
    def __init__(self, connection_factory=get_db_connection) -> None:
        self._get_connection = connection_factory
        self._auditoria = AuditoriaRepository()

    def get_proveedor(self, identifier: str) -> Optional[Dict[str, Any]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            if identifier.isdigit():
                cursor.execute(
                    """
                    SELECT id_proveedor, codigo_proveedor, nombre, pais, activo,
                           ISNULL(dias_alerta_rojo, 5.0), ISNULL(dias_alerta_amarillo, 15.0),
                           ISNULL(deposito_en_planta, 0), ISNULL(doh_sugerido_planta, 1.0)
                    FROM dbo.proveedor WHERE id_proveedor = ?
                    """,
                    (int(identifier),),
                )
            else:
                cursor.execute(
                    """
                    SELECT id_proveedor, codigo_proveedor, nombre, pais, activo,
                           ISNULL(dias_alerta_rojo, 5.0), ISNULL(dias_alerta_amarillo, 15.0),
                           ISNULL(deposito_en_planta, 0), ISNULL(doh_sugerido_planta, 1.0)
                    FROM dbo.proveedor WHERE UPPER(codigo_proveedor) = UPPER(?)
                    """,
                    (identifier.strip(),),
                )
            row = cursor.fetchone()
            if not row:
                return None
            return {
                "id_proveedor": int(row[0]),
                "codigo_proveedor": str(row[1]),
                "nombre": str(row[2]),
                "pais": str(row[3]) if row[3] else None,
                "activo": bool(row[4]),
                "dias_alerta_rojo": float(row[5]) if row[5] is not None else 5.0,
                "dias_alerta_amarillo": float(row[6]) if row[6] is not None else 15.0,
                "deposito_en_planta": bool(row[7]),
                "doh_sugerido_planta": float(row[8]) if len(row) > 8 and row[8] is not None else 1.0,
            }
        finally:
            cursor.close()
            conn.close()

    def get_ids_proveedores_con_parametros(self) -> List[int]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "SELECT DISTINCT id_proveedor FROM dbo.rundown_parametro_material WHERE activo = 1 ORDER BY id_proveedor"
            )
            return [int(r[0]) for r in cursor.fetchall()]
        finally:
            cursor.close()
            conn.close()

    def get_parametros_proveedores(self, ids_proveedor: List[int]) -> List[Dict[str, Any]]:
        if not ids_proveedor:
            return []
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            placeholders = ",".join("?" for _ in ids_proveedor)
            cursor.execute(
                f"""
                SELECT m.id_parametro, m.id_proveedor, m.id_material, m.descripcion, m.unidad,
                       m.lote_mts, m.scrap_porcentaje, m.factor_conversion, m.categoria_cabina,
                       m.stock_inicial_referencia, m.fecha_stock_inicial,
                       m.stock_inicial_planta, m.stock_inicial_total,
                       p.id_producto, p.factor_uso,
                       CAST(ISNULL(sd.stock_actual, 0.0) AS FLOAT) AS stock_cl2,
                       ISNULL(m.tipo_empaque, 'pallet') AS tipo_empaque,
                       ef.id_seccion_efectiva,
                       CASE WHEN ISNULL(pr.deposito_en_planta, 0) = 1 OR COALESCE(m.en_cl2, mat.en_cl2, 0) = 0
                            THEN 1 ELSE 0 END AS deposito_en_planta
                FROM dbo.rundown_parametro_material m
                INNER JOIN dbo.proveedor pr ON pr.id_proveedor = m.id_proveedor
                LEFT JOIN dbo.material mat ON mat.id_material = m.id_material
                LEFT JOIN dbo.rundown_parametro_producto p ON m.id_parametro = p.id_parametro
                LEFT JOIN dbo.stock_deposito sd ON m.id_material = sd.id_material
                OUTER APPLY (
                    SELECT CASE
                        WHEN m.id_seccion IS NOT NULL AND EXISTS (
                            SELECT 1 FROM dbo.proveedor_seccion ps
                            INNER JOIN dbo.rundown_seccion s ON s.id_seccion = ps.id_seccion
                            WHERE ps.id_proveedor = m.id_proveedor AND ps.id_seccion = m.id_seccion AND s.activo = 1
                        ) THEN m.id_seccion
                        ELSE (
                            SELECT TOP 1 ps.id_seccion FROM dbo.proveedor_seccion ps
                            INNER JOIN dbo.rundown_seccion s ON s.id_seccion = ps.id_seccion
                            WHERE ps.id_proveedor = m.id_proveedor AND s.activo = 1
                            ORDER BY s.orden, s.nombre
                        )
                    END AS id_seccion_efectiva
                ) ef
                WHERE m.id_proveedor IN ({placeholders}) AND m.activo = 1
                ORDER BY m.id_proveedor, m.id_parametro, p.id_producto
                """,
                tuple(ids_proveedor),
            )
            params_dict: Dict[int, Dict[str, Any]] = {}
            for r in cursor.fetchall():
                p_id = int(r[0])
                if p_id not in params_dict:
                    referencia = float(r[9]) if r[9] is not None else None
                    stock_total = float(r[12]) if r[12] is not None else (referencia if referencia is not None else 0.0)
                    stock_planta = float(r[11]) if r[11] is not None else stock_total
                    params_dict[p_id] = {
                        "id_parametro": p_id,
                        "id_proveedor": int(r[1]),
                        "id_material": str(r[2]),
                        "descripcion": str(r[3] or ""),
                        "unidad": str(r[4] or "UN"),
                        "lote_mts": float(r[5]) if r[5] is not None else None,
                        "scrap_porcentaje": float(r[6]),
                        "factor_conversion": float(r[7]),
                        "categoria_cabina": str(r[8]) if r[8] else None,
                        "stock_inicial_referencia": referencia if referencia is not None else 0.0,
                        "fecha_stock_inicial": r[10],
                        "stock_inicial_planta": stock_planta,
                        "stock_inicial_total": stock_total,
                        "stock_cl2": float(r[15]) if r[15] is not None else 0.0,
                        "tipo_empaque": str(r[16]) if r[16] else "pallet",
                        "id_seccion_efectiva": int(r[17]) if r[17] is not None else None,
                        "deposito_en_planta": bool(r[18]),
                        "productos": [],
                    }
                if r[13]:
                    params_dict[p_id]["productos"].append({
                        "id_producto": str(r[13]),
                        "factor_uso": float(r[14]),
                    })
            return list(params_dict.values())
        finally:
            cursor.close()
            conn.close()

    def get_available_production_dates(
        self, product_ids: List[str], fecha_desde: Optional[date] = None, fecha_hasta: Optional[date] = None
    ) -> List[date]:
        if not product_ids:
            return []
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            placeholders = ",".join("?" for _ in product_ids)
            where_sql = f"WHERE id_producto IN ({placeholders})"
            params: List[Any] = list(product_ids)
            if fecha_desde:
                where_sql += " AND fecha >= ?"
                params.append(fecha_desde)
            if fecha_hasta:
                where_sql += " AND fecha <= ?"
                params.append(fecha_hasta)

            sql = f"SELECT DISTINCT fecha FROM dbo.produccion_planificada {where_sql} ORDER BY fecha"
            cursor.execute(sql, params)
            return [r[0] for r in cursor.fetchall()]
        finally:
            cursor.close()
            conn.close()

    def get_consumos_manuales(
        self, material_ids: List[str], fecha_desde: date, fecha_hasta: date
    ) -> Dict[Tuple[str, date], float]:
        if not material_ids:
            return {}
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            placeholders = ",".join("?" for _ in material_ids)
            sql = f"""
                SELECT id_material, fecha, CAST(consumo_real AS FLOAT)
                FROM dbo.rundown_diario
                WHERE id_material IN ({placeholders})
                  AND fecha >= ? AND fecha <= ?
                  AND consumo_real IS NOT NULL
            """
            params: List[Any] = list(material_ids) + [fecha_desde, fecha_hasta]
            cursor.execute(sql, params)
            return {
                (str(r[0]), r[1]): float(r[2])
                for r in cursor.fetchall()
                if r[0] is not None and r[1] is not None and r[2] is not None
            }
        finally:
            cursor.close()
            conn.close()

    def upsert_consumo_diario_manual(
        self,
        id_material: str,
        fecha: date,
        cantidad: Optional[float],
        id_usuario: Optional[int] = None,
    ) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            user_id = id_usuario
            if not user_id:
                cursor.execute("SELECT TOP 1 id_usuario FROM dbo.usuario WHERE activo = 1 ORDER BY id_usuario ASC")
                u_row = cursor.fetchone()
                user_id = int(u_row[0]) if u_row else 1
            else:
                cursor.execute("SELECT 1 FROM dbo.usuario WHERE id_usuario = ?", (user_id,))
                if not cursor.fetchone():
                    cursor.execute("SELECT TOP 1 id_usuario FROM dbo.usuario WHERE activo = 1 ORDER BY id_usuario ASC")
                    u_row = cursor.fetchone()
                    user_id = int(u_row[0]) if u_row else 1

            cursor.execute(
                "SELECT CAST(consumo_real AS FLOAT) FROM dbo.rundown_diario WHERE id_material = ? AND fecha = ?",
                (id_material, fecha),
            )
            fila_previa = cursor.fetchone()
            consumo_anterior = float(fila_previa[0]) if fila_previa and fila_previa[0] is not None else None

            if cantidad is None:
                cursor.execute(
                    """
                    UPDATE dbo.rundown_diario
                    SET consumo_real = NULL,
                        fecha_actualizacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2),
                        id_usuario_actualizacion = ?
                    WHERE id_material = ? AND fecha = ?
                    """,
                    (user_id, id_material, fecha),
                )
            else:
                val = round(float(cantidad), 4)
                cursor.execute(
                    """
                    MERGE dbo.rundown_diario WITH (HOLDLOCK) AS target
                    USING (SELECT ? AS id_material, ? AS fecha, ? AS val, ? AS id_usuario) AS src
                    ON target.id_material = src.id_material AND target.fecha = src.fecha
                    WHEN MATCHED THEN
                        UPDATE SET
                            target.consumo_estimado = src.val,
                            target.consumo_real = src.val,
                            target.fecha_actualizacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2),
                            target.id_usuario_actualizacion = src.id_usuario
                    WHEN NOT MATCHED BY TARGET THEN
                        INSERT (
                            id_material, fecha, stock_teorico_inicio,
                            consumo_estimado, consumo_real,
                            fecha_actualizacion, id_usuario_actualizacion
                        )
                        VALUES (
                            src.id_material, src.fecha, 0,
                            src.val, src.val,
                            CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2), src.id_usuario
                        );
                    """,
                    (id_material, fecha, val, user_id),
                )
            self._auditoria.registrar_evento(
                "rundown",
                id_material,
                "modificacion",
                user_id,
                construir_detalle({
                    "fecha": fecha,
                    "consumo_anterior": consumo_anterior,
                    "consumo_nuevo": None if cantidad is None else float(cantidad),
                }),
                cursor=cursor,
            )
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def get_arribos_contenedores_confirmados(
        self, materiales: List[str]
    ) -> List[Tuple[str, date, Optional[str], str, float]]:
        if not materiales:
            return []
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            filas: List[Tuple[str, date, Optional[str], str, float]] = []
            for i in range(0, len(materiales), 1000):
                lote = materiales[i : i + 1000]
                marcas = ",".join("?" for _ in lote)
                cursor.execute(
                    f"""
                    SELECT d.id_material, pd.fecha_asignada,
                           CASE WHEN fx.numero_factura IN ('SIN_FACTURA_SHIPMENT', 'FACTURA_PROVISORIA') THEN NULL
                                ELSE LEFT(fx.numero_factura, 50) END,
                           c.numero_contenedor, CAST(SUM(d.cantidad) AS FLOAT)
                    FROM dbo.plan_traccion_detalle pd
                    INNER JOIN dbo.plan_traccion_semanal ps ON ps.id_plan = pd.id_plan AND ps.estado = 'Confirmado'
                    INNER JOIN dbo.contenedor c ON c.id_contenedor = pd.id_contenedor
                    INNER JOIN dbo.contenedor_factura f ON f.id_factura = c.id_factura
                    INNER JOIN dbo.contenedor_detalle d ON d.id_contenedor = c.id_contenedor
                    OUTER APPLY (SELECT COALESCE(d.numero_factura, f.numero_factura) AS numero_factura) fx
                    WHERE d.id_material IN ({marcas})
                    GROUP BY d.id_material, pd.fecha_asignada, fx.numero_factura, c.numero_contenedor
                    """,
                    lote,
                )
                filas.extend(
                    (str(r[0]).strip(), r[1], str(r[2]).strip() if r[2] else None, str(r[3]).strip(), float(r[4] or 0.0))
                    for r in cursor.fetchall()
                )
            return filas
        finally:
            cursor.close()
            conn.close()

    def get_transitos(
        self, id_proveedor: Union[int, List[int]], fecha_desde: date, fecha_hasta: date
    ) -> List[RundownTransitoOut]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            if isinstance(id_proveedor, (list, tuple)):
                if not id_proveedor:
                    return []
                placeholders = ",".join("?" for _ in id_proveedor)
                where_clause = f"id_proveedor IN ({placeholders})"
                query_params = (*id_proveedor, fecha_desde, fecha_hasta)
            else:
                where_clause = "id_proveedor = ?"
                query_params = (id_proveedor, fecha_desde, fecha_hasta)

            cursor.execute(
                f"""
                SELECT id_transito, id_proveedor, id_material, fecha_eta, tipo_via,
                       po_numero, factura_numero, CAST(cantidad AS FLOAT), observacion, estado, destino
                FROM dbo.rundown_transito_arribo
                WHERE {where_clause} AND fecha_eta >= ? AND fecha_eta <= ?
                ORDER BY fecha_eta
                """,
                query_params,
            )
            rows = cursor.fetchall()
            return [
                RundownTransitoOut(
                    id_transito=int(r[0]),
                    id_proveedor=int(r[1]),
                    id_material=str(r[2]),
                    fecha_eta=r[3].strftime("%Y-%m-%d"),
                    tipo_via=str(r[4]),
                    po_numero=str(r[5]) if r[5] else None,
                    factura_numero=str(r[6]) if r[6] else None,
                    cantidad=float(r[7]),
                    observacion=str(r[8]) if r[8] else None,
                    estado=str(r[9]) if len(r) > 9 and r[9] else "planificado",
                    destino=str(r[10]) if r[10] else "total",
                )
                for r in rows
            ]
        finally:
            cursor.close()
            conn.close()

    def get_pedidos_planificados(
        self, desde: date, codigo_proveedor: Optional[str], id_seccion: Optional[int]
    ) -> List[Dict[str, Any]]:
        if codigo_proveedor is None and id_seccion is None:
            return []
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            filtro = (
                "p.codigo_proveedor = ?"
                if codigo_proveedor is not None
                else "EXISTS (SELECT 1 FROM dbo.proveedor_seccion ps WHERE ps.id_proveedor = p.id_proveedor AND ps.id_seccion = ?)"
            )
            cursor.execute(
                f"""
                SELECT p.codigo_proveedor, p.nombre, t.id_material,
                       COALESCE(NULLIF(LTRIM(RTRIM(rpm.descripcion)), ''), m.nombre, t.id_material),
                       t.fecha_eta, CAST(t.cantidad AS FLOAT),
                       COALESCE(NULLIF(rpm.unidad, ''), m.unidad, 'UN'),
                       NULLIF(LTRIM(RTRIM(t.po_numero)), ''), t.observacion
                FROM dbo.rundown_transito_arribo t
                JOIN dbo.proveedor p ON p.id_proveedor = t.id_proveedor
                LEFT JOIN dbo.material m ON m.id_material = t.id_material
                OUTER APPLY (
                    SELECT TOP 1 r.descripcion, r.unidad
                    FROM dbo.rundown_parametro_material r
                    WHERE r.id_material = t.id_material AND r.id_proveedor = t.id_proveedor AND r.activo = 1
                    ORDER BY r.id_parametro DESC
                ) rpm
                WHERE t.estado = 'planificado' AND t.tipo_via <> 'AjusteScrap' AND t.cantidad > 0
                  AND t.fecha_eta >= ? AND {filtro}
                ORDER BY p.codigo_proveedor, t.fecha_eta, t.id_material
                """,
                (desde, codigo_proveedor if codigo_proveedor is not None else id_seccion),
            )
            return [
                {
                    "codigo_proveedor": str(r[0]),
                    "nombre_proveedor": str(r[1] or r[0]),
                    "id_material": str(r[2]),
                    "descripcion": str(r[3] or r[2]),
                    "fecha": r[4],
                    "cantidad": float(r[5] or 0.0),
                    "unidad": str(r[6] or "UN"),
                    "po_numero": str(r[7]) if r[7] else None,
                    "observacion": str(r[8]) if r[8] else None,
                }
                for r in cursor.fetchall()
            ]
        finally:
            cursor.close()
            conn.close()

    def es_deposito_en_planta(self, id_proveedor: int, id_material: str) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "SELECT ISNULL(deposito_en_planta, 0) FROM dbo.proveedor WHERE id_proveedor = ?",
                (id_proveedor,),
            )
            row = cursor.fetchone()
            return va_directo_a_planta(cursor, id_material, bool(row[0]) if row else False)
        finally:
            cursor.close()
            conn.close()

    def get_entregas_pedidos_planta(
        self, id_proveedor: Union[int, List[int]], fecha_desde: date, fecha_hasta: date
    ) -> Dict[Tuple[str, date], Dict[str, Any]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            if isinstance(id_proveedor, (list, tuple)):
                if not id_proveedor:
                    return {}
                placeholders = ",".join("?" for _ in id_proveedor)
                where_clause = f"rpm.id_proveedor IN ({placeholders})"
                prov_params: Tuple[Any, ...] = tuple(id_proveedor)
            else:
                where_clause = "rpm.id_proveedor = ?"
                prov_params = (id_proveedor,)

            fecha_hasta_exclusiva = fecha_hasta + timedelta(days=1)

            cursor.execute("SELECT 1 FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_NAME = 'caja_pedido'")
            has_cajas = bool(cursor.fetchone())

            if has_cajas:
                sql = f"""
                    SELECT src.id_material, src.fecha_ent, CAST(SUM(src.cantidad) AS FLOAT),
                           MAX(src.id_remito), MAX(src.id_pedido)
                    FROM (
                        SELECT mr.id_material AS id_material,
                               CAST(r.fecha_entrega AS DATE) AS fecha_ent,
                               CAST(mr.cantidad AS FLOAT) AS cantidad,
                               r.id_remito,
                               r.id_pedido
                        FROM dbo.material_remito mr
                        INNER JOIN dbo.remito r ON mr.id_remito = r.id_remito
                        WHERE r.estado IN ('emitido', 'entregado')
                          AND r.fecha_entrega >= ?
                          AND r.fecha_entrega < ?
                        UNION ALL
                        SELECT cpi.id_material AS id_material,
                               CAST(r.fecha_entrega AS DATE) AS fecha_ent,
                               CAST(mr.cantidad * cpi.cantidad AS FLOAT) AS cantidad,
                               r.id_remito,
                               r.id_pedido
                        FROM dbo.material_remito mr
                        INNER JOIN dbo.remito r ON mr.id_remito = r.id_remito
                        INNER JOIN dbo.caja_pedido cp ON mr.id_material = cp.codigo_caja AND cp.activo = 1
                        INNER JOIN dbo.caja_pedido_item cpi ON cp.id_caja = cpi.id_caja
                        WHERE r.estado IN ('emitido', 'entregado')
                          AND r.fecha_entrega >= ?
                          AND r.fecha_entrega < ?
                    ) src
                    WHERE EXISTS (
                        SELECT 1
                        FROM dbo.rundown_parametro_material rpm
                        WHERE rpm.id_material = src.id_material
                          AND rpm.activo = 1
                          AND {where_clause}
                    )
                    GROUP BY src.id_material, src.fecha_ent
                """
                query_params = (
                    fecha_desde,
                    fecha_hasta_exclusiva,
                    fecha_desde,
                    fecha_hasta_exclusiva,
                    *prov_params,
                )
            else:
                sql = f"""
                    SELECT mr.id_material, CAST(r.fecha_entrega AS DATE), CAST(SUM(mr.cantidad) AS FLOAT),
                           MAX(r.id_remito), MAX(r.id_pedido)
                    FROM dbo.material_remito mr
                    INNER JOIN dbo.remito r ON mr.id_remito = r.id_remito
                    WHERE r.estado IN ('emitido', 'entregado')
                      AND r.fecha_entrega >= ?
                      AND r.fecha_entrega < ?
                      AND EXISTS (
                          SELECT 1
                          FROM dbo.rundown_parametro_material rpm
                          WHERE rpm.id_material = mr.id_material
                            AND rpm.activo = 1
                            AND {where_clause}
                      )
                    GROUP BY mr.id_material, CAST(r.fecha_entrega AS DATE)
                """
                query_params = (fecha_desde, fecha_hasta_exclusiva, *prov_params)

            cursor.execute(sql, query_params)
            rows = cursor.fetchall()
            return {
                (str(r[0]), r[1]): {
                    "cantidad": float(r[2]),
                    "id_remito": str(r[3]) if r[3] else None,
                    "id_pedido": int(r[4]) if r[4] is not None else None,
                }
                for r in rows
                if r[0] and r[1]
            }
        finally:
            cursor.close()
            conn.close()

    def create_transito(self, data: RundownTransitoCreate, id_usuario: Optional[int] = None) -> int:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                INSERT INTO dbo.rundown_transito_arribo
                (id_proveedor, id_material, fecha_eta, tipo_via, po_numero, factura_numero, cantidad, observacion, estado, destino)
                OUTPUT INSERTED.id_transito
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data.id_proveedor,
                    data.id_material,
                    data.fecha_eta,
                    data.tipo_via,
                    data.po_numero,
                    data.factura_numero,
                    data.cantidad,
                    data.observacion,
                    data.estado,
                    data.destino,
                ),
            )
            new_id = int(cursor.fetchone()[0])

            if data.estado == "confirmado" and data.cantidad > 0 and data.destino == "total":
                cursor.execute(
                    "SELECT ISNULL(deposito_en_planta, 0) FROM dbo.proveedor WHERE id_proveedor = ?",
                    (data.id_proveedor,),
                )
                p_row = cursor.fetchone()
                dep_planta = bool(p_row[0]) if p_row else False

                cursor.execute("SELECT TOP 1 id_usuario FROM dbo.usuario WHERE activo = 1 ORDER BY id_usuario ASC")
                u_row = cursor.fetchone()
                default_uid = int(u_row[0]) if u_row else 1
                aplicar_ingreso_confirmado(
                    cursor,
                    data.id_material,
                    data.cantidad * signo_stock(data.tipo_via),
                    dep_planta,
                    default_uid,
                    f"Ingreso confirmado desde Rundown #{new_id} | PO {data.po_numero or 'S/P'} | Factura {data.factura_numero or 'S/F'}",
                )

            self._auditoria.registrar_evento(
                "arribo",
                str(new_id),
                "alta",
                id_usuario,
                construir_detalle({
                    "material": data.id_material,
                    "fecha_eta": data.fecha_eta,
                    "via": data.tipo_via,
                    "cantidad": float(data.cantidad),
                    "factura": data.factura_numero,
                    "estado": data.estado,
                }),
                cursor=cursor,
            )
            conn.commit()
            return new_id
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def delete_transito(self, id_transito: int, id_usuario: Optional[int] = None) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT t.id_material, t.id_proveedor, CAST(t.cantidad AS FLOAT), t.estado,
                       ISNULL(p.deposito_en_planta, 0), t.destino, t.tipo_via, t.fecha_eta
                FROM dbo.rundown_transito_arribo t
                JOIN dbo.proveedor p ON t.id_proveedor = p.id_proveedor
                WHERE t.id_transito = ?
                """,
                (id_transito,),
            )
            t_row = cursor.fetchone()
            if not t_row:
                return False

            id_mat, id_prov, cant, est, dep_planta = str(t_row[0]), int(t_row[1]), float(t_row[2] or 0.0), str(t_row[3]), bool(t_row[4])

            via = str(t_row[6])

            if est == "confirmado" and cant > 0 and str(t_row[5]) == "total":
                cursor.execute("SELECT TOP 1 id_usuario FROM dbo.usuario WHERE activo = 1 ORDER BY id_usuario ASC")
                u_row = cursor.fetchone()
                default_uid = int(u_row[0]) if u_row else 1

                aplicar_ingreso_confirmado(
                    cursor,
                    id_mat,
                    -cant * signo_stock(via),
                    dep_planta,
                    default_uid,
                    f"Reversión por eliminación de arribo confirmado #{id_transito}",
                )

            cursor.execute(
                "DELETE FROM dbo.rundown_transito_arribo WHERE id_transito = ?",
                (id_transito,),
            )
            affected = cursor.rowcount
            if affected > 0:
                self._auditoria.registrar_evento(
                    "arribo",
                    str(id_transito),
                    "eliminacion",
                    id_usuario,
                    construir_detalle({
                        "material": id_mat,
                        "fecha_eta": t_row[7],
                        "cantidad": cant,
                        "estado": est,
                    }),
                    cursor=cursor,
                )
            conn.commit()
            return affected > 0
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def update_stock_inicial(
        self, id_parametro: int, stock_inicial: float, tipo_stock: str, fecha: date,
        id_usuario: Optional[int] = None,
    ) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT ISNULL(p.deposito_en_planta, 0), ISNULL(sd.stock_actual, 0.0), m.id_material,
                       CAST(m.stock_inicial_planta AS FLOAT), CAST(m.stock_inicial_total AS FLOAT)
                FROM dbo.rundown_parametro_material m
                JOIN dbo.proveedor p ON m.id_proveedor = p.id_proveedor
                LEFT JOIN dbo.stock_deposito sd ON m.id_material = sd.id_material
                WHERE m.id_parametro = ?
                """,
                (id_parametro,),
            )
            row = cursor.fetchone()
            stock_cl2 = float(row[1]) if row and row[1] is not None else 0.0
            id_material_param = str(row[2]) if row else None
            dep_en_planta = (
                va_directo_a_planta(cursor, id_material_param, bool(row[0])) if row and id_material_param else False
            )
            usa_planta = dep_en_planta or tipo_stock == "planta"
            valor_anterior = (row[3] if usa_planta else row[4]) if row else None

            if dep_en_planta:
                cursor.execute(
                    "UPDATE dbo.rundown_parametro_material SET stock_inicial_planta = ?, stock_inicial_total = ?, stock_inicial_referencia = ?, fecha_stock_inicial = ? WHERE id_parametro = ?",
                    (stock_inicial, stock_inicial, stock_inicial, fecha, id_parametro),
                )
            elif tipo_stock == "planta":
                nuevo_total = stock_inicial + stock_cl2
                cursor.execute(
                    "UPDATE dbo.rundown_parametro_material SET stock_inicial_planta = ?, stock_inicial_total = ?, stock_inicial_referencia = ?, fecha_stock_inicial = ? WHERE id_parametro = ?",
                    (stock_inicial, nuevo_total, nuevo_total, fecha, id_parametro),
                )
            else:
                cursor.execute(
                    "UPDATE dbo.rundown_parametro_material SET stock_inicial_total = ?, stock_inicial_referencia = ?, fecha_stock_inicial = ? WHERE id_parametro = ?",
                    (stock_inicial, stock_inicial, fecha, id_parametro),
                )
            affected = cursor.rowcount
            if affected > 0 and id_material_param:
                self._auditoria.registrar_evento(
                    "stock",
                    id_material_param,
                    "stock_inicial",
                    id_usuario,
                    construir_detalle({
                        "fecha": fecha,
                        "tipo_stock": "planta" if usa_planta else "total",
                        "valor_anterior": None if valor_anterior is None else float(valor_anterior),
                        "valor_nuevo": float(stock_inicial),
                    }),
                    cursor=cursor,
                )
            conn.commit()
            return affected > 0
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def get_stock_ajustes(
        self, id_proveedor: Union[int, List[int]], fecha_desde: date, fecha_hasta: date
    ) -> Dict[Tuple[int, date, str], float]:
        ids = list(id_proveedor) if isinstance(id_proveedor, (list, tuple)) else [id_proveedor]
        if not ids:
            return {}
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            placeholders = ",".join("?" for _ in ids)
            cursor.execute(
                f"""
                SELECT a.id_parametro, a.fecha, a.tipo_stock, CAST(a.stock_ajustado AS FLOAT)
                FROM dbo.rundown_stock_ajuste a
                INNER JOIN dbo.rundown_parametro_material m ON m.id_parametro = a.id_parametro
                WHERE m.id_proveedor IN ({placeholders}) AND a.fecha >= ? AND a.fecha <= ?
                """,
                (*ids, fecha_desde, fecha_hasta),
            )
            return {
                (int(r[0]), r[1], str(r[2])): float(r[3])
                for r in cursor.fetchall()
            }
        finally:
            cursor.close()
            conn.close()

    def upsert_stock_ajuste(
        self,
        id_parametro: int,
        id_proveedor: int,
        id_material: str,
        fecha: date,
        tipo_stock: str,
        stock_ajustado: float,
        stock_planta: Optional[float] = None,
        stock_cl2: Optional[float] = None,
        observacion: Optional[str] = None,
        id_usuario: Optional[int] = None,
    ) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT m.fecha_stock_inicial, ISNULL(p.deposito_en_planta, 0),
                       CAST(m.stock_inicial_total AS FLOAT), CAST(m.stock_inicial_planta AS FLOAT)
                FROM dbo.rundown_parametro_material m
                JOIN dbo.proveedor p ON m.id_proveedor = p.id_proveedor
                WHERE m.id_parametro = ?
                """,
                (id_parametro,),
            )
            row = cursor.fetchone()
            fecha_init = row[0] if row else None
            dep_en_planta = va_directo_a_planta(cursor, id_material, bool(row[1])) if row else False
            base_total = float(row[2]) if row and row[2] is not None else None
            base_planta = float(row[3]) if row and row[3] is not None else None

            cursor.execute(
                "SELECT ISNULL(stock_actual, 0.0), ISNULL(stock_planta, 0.0) FROM dbo.stock_deposito WHERE id_material = ?",
                (id_material,),
            )
            sd_row = cursor.fetchone()
            ant_cl2 = float(sd_row[0]) if sd_row else 0.0
            ant_planta = float(sd_row[1]) if sd_row else 0.0

            target_planta: Optional[float] = None
            target_cl2: Optional[float] = None
            target_total: Optional[float] = None

            if dep_en_planta:
                target_planta = float(stock_planta if stock_planta is not None else stock_ajustado)
                target_cl2 = 0.0
                target_total = target_planta
                valores_a_guardar = [("planta", target_planta), ("total", target_total)]
            elif tipo_stock == "planta" or (stock_planta is not None and stock_cl2 is None):
                target_planta = float(stock_planta if stock_planta is not None else stock_ajustado)
                cursor.execute(
                    """
                    SELECT 
                        MAX(CASE WHEN tipo_stock = 'total' THEN stock_ajustado END),
                        MAX(CASE WHEN tipo_stock = 'planta' THEN stock_ajustado END)
                    FROM dbo.rundown_stock_ajuste
                    WHERE id_parametro = ? AND fecha = ?
                    """,
                    (id_parametro, fecha),
                )
                existing_row = cursor.fetchone()
                existing_total = float(existing_row[0]) if (existing_row and existing_row[0] is not None) else None
                existing_planta = float(existing_row[1]) if (existing_row and existing_row[1] is not None) else None

                if existing_total is not None:
                    date_cl2 = max(0.0, existing_total - (existing_planta if existing_planta is not None else ant_planta))
                    target_total = target_planta + date_cl2
                    valores_a_guardar = [("planta", target_planta), ("total", target_total)]
                else:
                    valores_a_guardar = [("planta", target_planta)]
            elif stock_planta is not None or stock_cl2 is not None:
                target_planta = float(stock_planta if stock_planta is not None else ant_planta)
                target_cl2 = float(stock_cl2 if stock_cl2 is not None else ant_cl2)
                target_total = target_planta + target_cl2
                valores_a_guardar = [("planta", target_planta), ("total", target_total)]
            else:
                target_total = float(stock_ajustado)
                valores_a_guardar = [("total", target_total)]

            if fecha_init and fecha <= fecha_init:
                if target_planta is not None and target_total is None:
                    target_total = total_base_con_planta(target_planta, base_total, base_planta)
                if target_planta is not None and target_total is not None:
                    cursor.execute(
                        "UPDATE dbo.rundown_parametro_material SET fecha_stock_inicial = ?, stock_inicial_planta = ?, stock_inicial_total = ?, stock_inicial_referencia = ? WHERE id_parametro = ?",
                        (fecha, target_planta, target_total, target_total, id_parametro),
                    )
                elif target_planta is not None:
                    cursor.execute(
                        "UPDATE dbo.rundown_parametro_material SET fecha_stock_inicial = ?, stock_inicial_planta = ? WHERE id_parametro = ?",
                        (fecha, target_planta, id_parametro),
                    )
                elif target_total is not None:
                    cursor.execute(
                        "UPDATE dbo.rundown_parametro_material SET fecha_stock_inicial = ?, stock_inicial_total = ?, stock_inicial_referencia = ? WHERE id_parametro = ?",
                        (fecha, target_total, target_total, id_parametro),
                    )

            tipo_evento_stock = tipo_stock if tipo_stock in dict(valores_a_guardar) else valores_a_guardar[0][0]
            cursor.execute(
                "SELECT CAST(stock_ajustado AS FLOAT) FROM dbo.rundown_stock_ajuste WHERE id_parametro = ? AND fecha = ? AND tipo_stock = ?",
                (id_parametro, fecha, tipo_evento_stock),
            )
            previo = cursor.fetchone()
            valor_anterior_ajuste = float(previo[0]) if previo and previo[0] is not None else None

            for t_stock, val in valores_a_guardar:
                cursor.execute(
                    """
                    MERGE dbo.rundown_stock_ajuste AS target
                    USING (SELECT ? AS id_parametro, ? AS fecha, ? AS tipo_stock) AS source
                    ON (target.id_parametro = source.id_parametro AND target.fecha = source.fecha AND target.tipo_stock = source.tipo_stock)
                    WHEN MATCHED THEN
                        UPDATE SET stock_ajustado = ?, observacion = ?, fecha_creacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)
                    WHEN NOT MATCHED THEN
                        INSERT (id_parametro, id_proveedor, id_material, fecha, tipo_stock, stock_ajustado, observacion)
                        VALUES (?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        id_parametro, fecha, t_stock,
                        val, observacion,
                        id_parametro, id_proveedor, id_material, fecha, t_stock, val, observacion,
                    ),
                )

            es_stock_actual = fecha == get_fecha_operativa_stock()
            if es_stock_actual:
                cursor.execute("SELECT TOP 1 id_usuario FROM dbo.usuario WHERE activo = 1 ORDER BY id_usuario ASC")
                u_row = cursor.fetchone()
                user_id = int(u_row[0]) if u_row else 1

                if target_cl2 is not None:
                    cursor.execute(
                        """
                        MERGE dbo.stock_deposito AS target
                        USING (SELECT ? AS id_material, ? AS stock_actual) AS source
                        ON (target.id_material = source.id_material)
                        WHEN MATCHED THEN
                            UPDATE SET stock_actual = source.stock_actual, fecha_actualizacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)
                        WHEN NOT MATCHED THEN
                            INSERT (id_material, stock_actual, stock_planta, stock_warehouse, fecha_actualizacion)
                            VALUES (source.id_material, source.stock_actual, 0.0, 0.0, CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2));
                        """,
                        (id_material, target_cl2),
                    )
                    if abs(target_cl2 - ant_cl2) > 0.0001:
                        cursor.execute(
                            """
                            INSERT INTO dbo.movimiento_stock (
                                id_material, tipo, cantidad, stock_anterior, stock_posterior,
                                id_usuario, fecha, observacion
                            )
                            VALUES (?, 'ajuste_manual', ?, ?, ?, ?, CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2), ?);
                            """,
                            (
                                id_material,
                                abs(target_cl2 - ant_cl2),
                                ant_cl2,
                                target_cl2,
                                user_id,
                                observacion or f"Ajuste manual CL2 desde Rundown TBAR ({fecha})",
                            ),
                        )

                if target_planta is not None:
                    cursor.execute(
                        """
                        MERGE dbo.stock_deposito AS target
                        USING (SELECT ? AS id_material, ? AS stock_planta) AS source
                        ON (target.id_material = source.id_material)
                        WHEN MATCHED THEN
                            UPDATE SET stock_planta = source.stock_planta, fecha_actualizacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)
                        WHEN NOT MATCHED THEN
                            INSERT (id_material, stock_actual, stock_planta, stock_warehouse, fecha_actualizacion)
                            VALUES (source.id_material, 0.0, source.stock_planta, 0.0, CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2));
                        """,
                        (id_material, target_planta),
                    )
                    if abs(target_planta - ant_planta) > 0.0001:
                        cursor.execute(
                            """
                            INSERT INTO dbo.movimiento_stock (
                                id_material, tipo, cantidad, stock_anterior, stock_posterior,
                                id_usuario, fecha, observacion
                            )
                            VALUES (?, 'ajuste_manual', ?, ?, ?, ?, CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2), ?);
                            """,
                            (
                                id_material,
                                abs(target_planta - ant_planta),
                                ant_planta,
                                target_planta,
                                user_id,
                                observacion or f"Ajuste manual Planta desde Rundown ({fecha})",
                            ),
                        )

            self._auditoria.registrar_evento(
                "stock",
                id_material,
                "ajuste",
                id_usuario,
                construir_detalle({
                    "fecha": fecha,
                    "tipo_stock": tipo_evento_stock,
                    "valor_anterior": valor_anterior_ajuste,
                    "valor_nuevo": dict(valores_a_guardar)[tipo_evento_stock],
                    "observacion": observacion,
                }),
                cursor=cursor,
            )
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def delete_stock_ajuste(
        self, id_parametro: int, fecha: date, tipo_stock: str = "total",
        id_usuario: Optional[int] = None,
    ) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                DELETE FROM dbo.rundown_stock_ajuste
                OUTPUT DELETED.id_material, CAST(DELETED.stock_ajustado AS FLOAT)
                WHERE id_parametro = ? AND fecha = ? AND tipo_stock = ?
                """,
                (id_parametro, fecha, tipo_stock),
            )
            borrado = cursor.fetchall()
            affected = len(borrado)

            cursor.execute(
                "SELECT fecha_stock_inicial FROM dbo.rundown_parametro_material WHERE id_parametro = ?",
                (id_parametro,),
            )
            row = cursor.fetchone()
            if row and row[0] is not None and row[0] == fecha:
                cursor.execute(
                    """
                    SELECT tipo_stock, CAST(stock_ajustado AS FLOAT)
                    FROM dbo.rundown_stock_ajuste
                    WHERE id_parametro = ? AND fecha = ?
                    """,
                    (id_parametro, fecha),
                )
                restantes = {str(r[0]): float(r[1]) for r in cursor.fetchall()}
                restaurar = base_a_restaurar(tipo_stock, restantes)
                if "planta" in restaurar:
                    cursor.execute(
                        "UPDATE dbo.rundown_parametro_material SET stock_inicial_planta = ? WHERE id_parametro = ?",
                        (restaurar["planta"], id_parametro),
                    )
                if "total" in restaurar:
                    cursor.execute(
                        "UPDATE dbo.rundown_parametro_material SET stock_inicial_total = ?, stock_inicial_referencia = ? WHERE id_parametro = ?",
                        (restaurar["total"], restaurar["total"], id_parametro),
                    )

            for fila_borrada in borrado:
                self._auditoria.registrar_evento(
                    "stock",
                    str(fila_borrada[0]),
                    "anulacion",
                    id_usuario,
                    construir_detalle({
                        "fecha": fecha,
                        "tipo_stock": tipo_stock,
                        "valor": float(fila_borrada[1]) if fila_borrada[1] is not None else None,
                    }),
                    cursor=cursor,
                )
            conn.commit()
            return affected > 0
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def update_scrap_porcentaje(self, id_parametro: int, scrap_porcentaje: float) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE dbo.rundown_parametro_material SET scrap_porcentaje = ? WHERE id_parametro = ?",
                (scrap_porcentaje, id_parametro),
            )
            affected = cursor.rowcount
            conn.commit()
            return affected > 0
        finally:
            cursor.close()
            conn.close()

    def upsert_ingreso_dia(
        self,
        id_proveedor: int,
        id_material: str,
        fecha_eta: date,
        tipo_via: str,
        cantidad: float,
        po_numero: Optional[str] = None,
        factura_numero: Optional[str] = None,
        observacion: Optional[str] = None,
        fecha_origen: Optional[date] = None,
        estado: str = "planificado",
        destino: str = "total",
        factura_origen: Optional[str] = None,
        id_usuario: Optional[int] = None,
        solo_mover: bool = False,
    ) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            borrados: List[Tuple[str, float, str]] = []
            filas_borradas: List[Dict[str, Any]] = []
            anterior: Optional[Tuple[str, float, str]] = None
            factura_clave = clave_factura(factura_numero)
            factura_busqueda = clave_busqueda_factura(factura_numero, factura_origen)

            def borrar(where: str, params: Tuple[Any, ...]) -> int:
                cursor.execute(
                    f"""
                    DELETE FROM dbo.rundown_transito_arribo
                    OUTPUT DELETED.estado, CAST(DELETED.cantidad AS FLOAT), DELETED.tipo_via, DELETED.id_transito,
                           DELETED.fecha_eta, DELETED.factura_numero
                    WHERE id_proveedor = ? AND id_material = ? AND fecha_eta = ? AND destino = ?
                      AND {PREDICADO_FACTURA}{where}
                    """,
                    params,
                )
                filas = cursor.fetchall()
                borrados.extend((str(f[0]), float(f[1] or 0.0), str(f[2])) for f in filas)
                filas_borradas.extend(
                    {
                        "id": int(f[3]), "fecha": f[4], "cantidad": float(f[1] or 0.0),
                        "estado": str(f[0]), "factura": str(f[5]) if f[5] else None,
                    }
                    for f in filas
                )
                return len(filas)

            def borrar_por_via_o_dia(fecha: date) -> None:
                base = (id_proveedor, id_material, fecha, destino, factura_busqueda)
                if borrar(" AND tipo_via = ?", (*base, tipo_via)) == 0:
                    borrar("", base)

            mover = fecha_origen is not None and fecha_origen != fecha_eta
            if mover and not solo_mover:
                try:
                    self._arrastrar_arribos(
                        cursor, id_proveedor, id_material, fecha_origen, fecha_eta, tipo_via, destino,
                        factura_busqueda, id_usuario,
                    )
                except ValueError:
                    pass

            if mover and solo_mover:
                delta = self._arrastrar_arribos(
                    cursor, id_proveedor, id_material, fecha_origen, fecha_eta, tipo_via, destino,
                    factura_busqueda, id_usuario,
                )
            elif cantidad == 0:
                borrar_por_via_o_dia(fecha_eta)
                for tipo_evento, id_entidad, campos in eventos_upsert_arribo(
                    id_material, fecha_eta, fecha_origen, tipo_via, 0.0, factura_clave or None,
                    estado, None, None, filas_borradas,
                ):
                    self._auditoria.registrar_evento(
                        "arribo", id_entidad, tipo_evento, id_usuario, construir_detalle(campos), cursor=cursor
                    )
                delta = delta_confirmado(borrados, None, "planificado", 0.0, tipo_via)
            else:
                def leer_existentes(factura: str) -> Dict[int, Tuple[str, float, str]]:
                    cursor.execute(
                        f"""
                        SELECT id_transito, estado, CAST(cantidad AS FLOAT), tipo_via FROM dbo.rundown_transito_arribo
                        WHERE id_proveedor = ? AND id_material = ? AND fecha_eta = ? AND tipo_via = ? AND destino = ?
                          AND {PREDICADO_FACTURA}
                        """,
                        (id_proveedor, id_material, fecha_eta, tipo_via, destino, factura),
                    )
                    return {int(r[0]): (str(r[1]), float(r[2] or 0.0), str(r[3])) for r in cursor.fetchall()}

                existentes = leer_existentes(factura_busqueda)
                fusion_destino: Dict[int, Tuple[str, float, str]] = {}
                if factura_busqueda != factura_clave:
                    fusion_destino = leer_existentes(factura_clave)
                if fusion_destino:
                    if any(fila[0] != estado for fila in fusion_destino.values()):
                        raise ValueError(f"No se puede unir con la factura {factura_clave or 'S/F'}: tiene otro estado")
                    for id_origen, fila_origen in existentes.items():
                        cursor.execute("DELETE FROM dbo.rundown_transito_arribo WHERE id_transito = ?", (id_origen,))
                        borrados.append(fila_origen)
                        filas_borradas.append({
                            "id": id_origen, "fecha": fecha_eta, "cantidad": fila_origen[1],
                            "estado": fila_origen[0], "factura": factura_busqueda or None,
                        })
                    existentes = fusion_destino
                id_destino, ids_sobrantes = elegir_filas_arribo(
                    [(i, v[0]) for i, v in existentes.items()], estado
                )
                for id_sobrante in ids_sobrantes:
                    cursor.execute(
                        "DELETE FROM dbo.rundown_transito_arribo WHERE id_transito = ?", (id_sobrante,)
                    )
                    borrados.append(existentes[id_sobrante])
                    filas_borradas.append({
                        "id": id_sobrante, "fecha": fecha_eta, "cantidad": existentes[id_sobrante][1],
                        "estado": existentes[id_sobrante][0], "factura": factura_clave or None,
                    })
                if id_destino is not None:
                    cantidad = cantidad_en_destino(cantidad, existentes[id_destino], estado, bool(fusion_destino))
                    anterior = existentes[id_destino]
                    cursor.execute(
                        """
                        UPDATE dbo.rundown_transito_arribo
                        SET cantidad = ?,
                            po_numero = ?,
                            factura_numero = ?,
                            observacion = ?,
                            estado = ?
                        WHERE id_transito = ?
                        """,
                        (cantidad, po_numero, factura_clave or None, observacion, estado, id_destino),
                    )
                    id_evento_destino = id_destino
                else:
                    cursor.execute(
                        """
                        INSERT INTO dbo.rundown_transito_arribo
                        (id_proveedor, id_material, fecha_eta, tipo_via, po_numero, factura_numero, cantidad, observacion, estado, destino)
                        OUTPUT INSERTED.id_transito
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (id_proveedor, id_material, fecha_eta, tipo_via, po_numero, factura_clave or None, cantidad, observacion, estado, destino),
                    )
                    id_evento_destino = int(cursor.fetchone()[0])
                for tipo_evento, id_entidad, campos in eventos_upsert_arribo(
                    id_material, fecha_eta, fecha_origen, tipo_via, cantidad, factura_clave or None,
                    estado, str(id_evento_destino), anterior[1] if anterior else None, filas_borradas,
                ):
                    self._auditoria.registrar_evento(
                        "arribo", id_entidad, tipo_evento, id_usuario, construir_detalle(campos), cursor=cursor
                    )
                delta = delta_confirmado(borrados, anterior, estado, cantidad, tipo_via)

            if destino == "total" and delta != 0:
                cursor.execute(
                    "SELECT ISNULL(deposito_en_planta, 0) FROM dbo.proveedor WHERE id_proveedor = ?",
                    (id_proveedor,),
                )
                p_row = cursor.fetchone()
                cursor.execute("SELECT TOP 1 id_usuario FROM dbo.usuario WHERE activo = 1 ORDER BY id_usuario ASC")
                u_row = cursor.fetchone()
                aplicar_ingreso_confirmado(
                    cursor,
                    id_material,
                    delta,
                    bool(p_row[0]) if p_row else False,
                    int(u_row[0]) if u_row else 1,
                    f"Arribo confirmado desde Rundown | {fecha_eta.isoformat()} | PO {po_numero or 'S/P'} | Factura {factura_numero or 'S/F'}",
                )
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def _arrastrar_arribos(
        self,
        cursor: pyodbc.Cursor,
        id_proveedor: int,
        id_material: str,
        fecha_origen: date,
        fecha_eta: date,
        tipo_via: str,
        destino: str,
        factura: str,
        id_usuario: Optional[int],
    ) -> float:
        def leer(fecha: date, via: Optional[str]) -> List[FilaArribo]:
            filtro_via = " AND tipo_via = ?" if via is not None else ""
            params: Tuple[Any, ...] = (id_proveedor, id_material, fecha, destino, factura)
            cursor.execute(
                f"""
                SELECT id_transito, fecha_eta, tipo_via, estado, CAST(cantidad AS FLOAT)
                FROM dbo.rundown_transito_arribo WITH (UPDLOCK, HOLDLOCK)
                WHERE id_proveedor = ? AND id_material = ? AND fecha_eta = ? AND destino = ?
                  AND {PREDICADO_FACTURA}{filtro_via}
                ORDER BY id_transito
                """,
                (*params, via) if via is not None else params,
            )
            return [
                FilaArribo(int(r[0]), r[1], str(r[2]), str(r[3]), float(r[4] or 0.0))
                for r in cursor.fetchall()
            ]

        origen = leer(fecha_origen, tipo_via) or leer(fecha_origen, None)
        if not origen:
            raise ValueError("No se encontró el arribo a mover: actualizar la pantalla")
        destino_filas = leer(fecha_eta, None)
        movimiento = planificar_arrastre(origen, destino_filas)

        for id_origen, _ in movimiento.absorbidos:
            cursor.execute("DELETE FROM dbo.rundown_transito_arribo WHERE id_transito = ?", (id_origen,))
        for id_reubicado in movimiento.reubicados:
            cursor.execute(
                "UPDATE dbo.rundown_transito_arribo SET fecha_eta = ? WHERE id_transito = ?",
                (fecha_eta, id_reubicado),
            )
        for id_fila, cantidad_final in movimiento.cantidades.items():
            cursor.execute(
                "UPDATE dbo.rundown_transito_arribo SET cantidad = ? WHERE id_transito = ?",
                (cantidad_final, id_fila),
            )

        resultado = filas_tras_arrastre(origen, destino_filas, movimiento, fecha_eta)
        por_id = {f.id: f for f in resultado}
        destinos_de: Dict[int, int] = {id_o: id_d for id_o, id_d in movimiento.absorbidos}
        destinos_de.update({id_r: id_r for id_r in movimiento.reubicados})
        for id_destino in dict.fromkeys(destinos_de[f.id] for f in origen):
            fila_destino = por_id[id_destino]
            movidas = [f for f in origen if destinos_de[f.id] == id_destino]
            for tipo_evento, id_entidad, campos in eventos_upsert_arribo(
                id_material, fecha_eta, fecha_origen, fila_destino.tipo_via, fila_destino.cantidad,
                factura or None, fila_destino.estado, str(id_destino), None,
                [
                    {"id": f.id, "fecha": f.fecha, "cantidad": f.cantidad, "estado": f.estado, "factura": factura or None}
                    for f in movidas
                ],
            ):
                self._auditoria.registrar_evento(
                    "arribo", id_entidad, tipo_evento, id_usuario, construir_detalle(campos), cursor=cursor
                )

        return efecto_stock_filas(resultado) - efecto_stock_filas([*origen, *destino_filas])

    def get_secciones_con_proveedores(self) -> List[Dict[str, Any]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT s.id_seccion, s.codigo, s.nombre, s.descripcion, s.orden, s.activo,
                       p.id_proveedor, p.codigo_proveedor, p.nombre AS prov_nombre, p.activo AS prov_activo,
                       CASE WHEN m.cant_params > 0 THEN 1 ELSE 0 END AS tiene_parametros,
                       ISNULL(p.dias_alerta_rojo, 5.0) AS dias_alerta_rojo,
                       ISNULL(p.dias_alerta_amarillo, 15.0) AS dias_alerta_amarillo,
                       ISNULL(p.deposito_en_planta, 0) AS deposito_en_planta,
                       ISNULL(p.doh_sugerido_planta, 1.0) AS doh_sugerido_planta
                FROM dbo.rundown_seccion s
                LEFT JOIN dbo.proveedor_seccion ps ON ps.id_seccion = s.id_seccion
                LEFT JOIN dbo.proveedor p ON p.id_proveedor = ps.id_proveedor
                LEFT JOIN (
                    SELECT id_proveedor, COUNT(*) AS cant_params
                    FROM dbo.rundown_parametro_material
                    WHERE activo = 1
                    GROUP BY id_proveedor
                ) m ON p.id_proveedor = m.id_proveedor
                WHERE s.activo = 1
                ORDER BY s.orden, s.nombre, p.nombre
                """
            )
            rows = cursor.fetchall()
            secciones_map: Dict[int, Dict[str, Any]] = {}
            for r in rows:
                s_id = int(r[0])
                if s_id not in secciones_map:
                    secciones_map[s_id] = {
                        "id_seccion": s_id,
                        "codigo": str(r[1]),
                        "nombre": str(r[2]),
                        "descripcion": str(r[3]) if r[3] else None,
                        "orden": int(r[4]),
                        "activo": bool(r[5]),
                        "proveedores": [],
                    }
                if r[6] is not None:
                    secciones_map[s_id]["proveedores"].append({
                        "id_proveedor": int(r[6]),
                        "codigo_proveedor": str(r[7]),
                        "nombre": str(r[8]),
                        "id_seccion": s_id,
                        "activo": bool(r[9]),
                        "tiene_parametros": bool(r[10]),
                        "dias_alerta_rojo": float(r[11]) if r[11] is not None else 5.0,
                        "dias_alerta_amarillo": float(r[12]) if r[12] is not None else 15.0,
                        "deposito_en_planta": bool(r[13]),
                        "doh_sugerido_planta": float(r[14]) if len(r) > 14 and r[14] is not None else 1.0,
                    })
            return list(secciones_map.values())
        finally:
            cursor.close()
            conn.close()

    def create_seccion(self, codigo: str, nombre: str, descripcion: Optional[str], orden: int) -> int:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                INSERT INTO dbo.rundown_seccion (codigo, nombre, descripcion, orden, activo)
                OUTPUT INSERTED.id_seccion
                VALUES (?, ?, ?, ?, 1)
                """,
                (codigo.strip().upper(), nombre.strip(), descripcion, orden),
            )
            new_id = int(cursor.fetchone()[0])
            conn.commit()
            return new_id
        finally:
            cursor.close()
            conn.close()

    def create_proveedor(
        self,
        codigo_proveedor: str,
        nombre: str,
        id_seccion: Optional[int],
        pais: Optional[str],
        deposito_en_planta: bool = False,
        doh_sugerido_planta: float = 1.0,
        dias_alerta_rojo: float = 5.0,
        dias_alerta_amarillo: float = 15.0,
        secciones: Optional[List[int]] = None,
    ) -> int:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                INSERT INTO dbo.proveedor (
                    codigo_proveedor, nombre, pais, activo, id_seccion, deposito_en_planta,
                    doh_sugerido_planta, dias_alerta_rojo, dias_alerta_amarillo
                )
                OUTPUT INSERTED.id_proveedor
                VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?)
                """,
                (
                    codigo_proveedor.strip().upper(), nombre.strip(), pais, id_seccion,
                    1 if deposito_en_planta else 0, doh_sugerido_planta, dias_alerta_rojo, dias_alerta_amarillo,
                ),
            )
            new_id = int(cursor.fetchone()[0])
            lineas = secciones if secciones is not None else ([id_seccion] if id_seccion else [])
            self._reemplazar_secciones_proveedor(cursor, new_id, lineas)
            conn.commit()
            return new_id
        finally:
            cursor.close()
            conn.close()

    @staticmethod
    def _reemplazar_secciones_proveedor(cursor: Any, id_proveedor: int, secciones: List[int]) -> None:
        cursor.execute("DELETE FROM dbo.proveedor_seccion WHERE id_proveedor = ?", (id_proveedor,))
        unicas = list(dict.fromkeys(s for s in secciones if s and s > 0))
        if unicas:
            cursor.executemany(
                "INSERT INTO dbo.proveedor_seccion (id_proveedor, id_seccion) VALUES (?, ?)",
                [(id_proveedor, s) for s in unicas],
            )
            cursor.execute("UPDATE dbo.proveedor SET id_seccion = ? WHERE id_proveedor = ?", (unicas[0], id_proveedor))
        else:
            cursor.execute("UPDATE dbo.proveedor SET id_seccion = NULL WHERE id_proveedor = ?", (id_proveedor,))
        cursor.execute(
            """
            UPDATE rpm SET id_seccion = NULL
            FROM dbo.rundown_parametro_material rpm
            WHERE rpm.id_proveedor = ? AND rpm.id_seccion IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1 FROM dbo.proveedor_seccion ps
                  WHERE ps.id_proveedor = rpm.id_proveedor AND ps.id_seccion = rpm.id_seccion
              )
            """,
            (id_proveedor,),
        )

    def list_proveedores_admin(self) -> List[Dict[str, Any]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT p.id_proveedor, ISNULL(p.codigo_proveedor, ''), p.nombre, p.pais,
                       (SELECT STRING_AGG(CAST(ps.id_seccion AS VARCHAR(10)), ',') WITHIN GROUP (ORDER BY s.orden, s.nombre)
                        FROM dbo.proveedor_seccion ps INNER JOIN dbo.rundown_seccion s ON s.id_seccion = ps.id_seccion
                        WHERE ps.id_proveedor = p.id_proveedor),
                       (SELECT STRING_AGG(s.nombre, '|') WITHIN GROUP (ORDER BY s.orden, s.nombre)
                        FROM dbo.proveedor_seccion ps INNER JOIN dbo.rundown_seccion s ON s.id_seccion = ps.id_seccion
                        WHERE ps.id_proveedor = p.id_proveedor),
                       p.activo, ISNULL(p.dias_alerta_rojo, 5.0), ISNULL(p.dias_alerta_amarillo, 15.0),
                       ISNULL(p.deposito_en_planta, 0), ISNULL(p.doh_sugerido_planta, 1.0),
                       (SELECT COUNT(*) FROM dbo.rundown_parametro_material rpm
                        WHERE rpm.id_proveedor = p.id_proveedor AND rpm.activo = 1)
                FROM dbo.proveedor p
                ORDER BY p.activo DESC, p.nombre
                """
            )
            return [
                {
                    "id_proveedor": int(r[0]),
                    "codigo_proveedor": str(r[1]),
                    "nombre": str(r[2]),
                    "pais": str(r[3]) if r[3] else None,
                    "secciones": [int(x) for x in str(r[4]).split(",")] if r[4] else [],
                    "nombres_secciones": str(r[5]).split("|") if r[5] else [],
                    "activo": bool(r[6]),
                    "dias_alerta_rojo": float(r[7]),
                    "dias_alerta_amarillo": float(r[8]),
                    "deposito_en_planta": bool(r[9]),
                    "doh_sugerido_planta": float(r[10]),
                    "materiales_activos": int(r[11] or 0),
                }
                for r in cursor.fetchall()
            ]
        finally:
            cursor.close()
            conn.close()

    def update_proveedor(
        self,
        id_proveedor: int,
        nombre: Optional[str],
        id_seccion: Optional[int],
        activo: Optional[bool],
        dias_alerta_rojo: Optional[float] = None,
        dias_alerta_amarillo: Optional[float] = None,
        deposito_en_planta: Optional[bool] = None,
        doh_sugerido_planta: Optional[float] = None,
        pais: Optional[str] = None,
        secciones: Optional[List[int]] = None,
    ) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "SELECT ISNULL(deposito_en_planta, 0) FROM dbo.proveedor WITH (UPDLOCK) WHERE id_proveedor = ?",
                (id_proveedor,),
            )
            fila_actual = cursor.fetchone()
            pasa_a_deposito_planta = bool(deposito_en_planta) and fila_actual is not None and not bool(fila_actual[0])
            updates: List[str] = []
            params: List[Any] = []
            if nombre is not None:
                updates.append("nombre = ?")
                params.append(nombre.strip())
            if pais is not None:
                updates.append("pais = ?")
                params.append(pais.strip() or None)
            lineas: Optional[List[int]] = None
            if secciones is not None:
                lineas = [s for s in secciones if s > 0]
            elif id_seccion is not None:
                lineas = [id_seccion] if id_seccion > 0 else []
            if lineas is not None:
                updates.append("id_seccion = ?")
                params.append(lineas[0] if lineas else None)
            if activo is not None:
                updates.append("activo = ?")
                params.append(1 if activo else 0)
            if dias_alerta_rojo is not None:
                updates.append("dias_alerta_rojo = ?")
                params.append(float(dias_alerta_rojo))
            if dias_alerta_amarillo is not None:
                updates.append("dias_alerta_amarillo = ?")
                params.append(float(dias_alerta_amarillo))
            if deposito_en_planta is not None:
                updates.append("deposito_en_planta = ?")
                params.append(1 if deposito_en_planta else 0)
            if doh_sugerido_planta is not None:
                updates.append("doh_sugerido_planta = ?")
                params.append(float(doh_sugerido_planta))

            if not updates:
                return False

            if lineas is not None:
                self._reemplazar_secciones_proveedor(cursor, id_proveedor, lineas)

            params.append(id_proveedor)
            sql = f"UPDATE dbo.proveedor SET {', '.join(updates)} WHERE id_proveedor = ?"
            cursor.execute(sql, params)
            affected = cursor.rowcount

            if pasa_a_deposito_planta:
                cursor.execute(
                    """
                    UPDATE dbo.rundown_parametro_material
                    SET stock_inicial_total = stock_inicial_planta, stock_inicial_referencia = stock_inicial_planta
                    WHERE id_proveedor = ?
                    """,
                    (id_proveedor,),
                )
                cursor.execute(
                    """
                    MERGE dbo.stock_deposito AS target
                    USING (
                        SELECT DISTINCT id_material
                        FROM dbo.rundown_parametro_material
                        WHERE id_proveedor = ?
                        UNION
                        SELECT DISTINCT id_material
                        FROM dbo.proveedor_material
                        WHERE id_proveedor = ?
                        UNION
                        SELECT DISTINCT id_material
                        FROM dbo.material
                        WHERE id_proveedor_principal = ?
                    ) AS source
                    ON (target.id_material = source.id_material)
                    WHEN MATCHED THEN
                        UPDATE SET stock_actual = 0.0, fecha_actualizacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)
                    WHEN NOT MATCHED THEN
                        INSERT (id_material, stock_actual, fecha_actualizacion)
                        VALUES (source.id_material, 0.0, CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2));
                    """,
                    (id_proveedor, id_proveedor, id_proveedor),
                )

            conn.commit()
            return affected > 0
        finally:
            cursor.close()
            conn.close()

    def _get_fecha_inicio_firme_cursor(self, cursor: pyodbc.Cursor) -> date:
        hoy = get_argentina_today()
        return date(hoy.year, hoy.month, 1)

    def get_meses_con_detalle_diario(self) -> Set[Tuple[int, int]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            return self._meses_con_detalle_diario_cursor(cursor)
        finally:
            cursor.close()
            conn.close()

    @staticmethod
    def _meses_con_detalle_diario_cursor(cursor: pyodbc.Cursor) -> Set[Tuple[int, int]]:
        cursor.execute("SELECT anio, mes FROM dbo.plan_mes_diario")
        return {(int(r[0]), int(r[1])) for r in cursor.fetchall()}

    def get_meses_disponibles(self) -> List[Dict[str, Any]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            hoy = get_argentina_today()
            actual = (hoy.year, hoy.month)
            con_detalle = self._meses_con_detalle_diario_cursor(cursor)

            def _tiene_detalle(anio: int, mes: int) -> bool:
                return (anio, mes) in con_detalle or (anio, mes) <= actual

            cursor.execute(
                f"""
                SELECT YEAR(pp.fecha) AS anio, MONTH(pp.fecha) AS mes, COUNT(DISTINCT pp.fecha) AS cant_dias,
                       SUM(pp.cantidad_planificada) AS total_volumen,
                       SUM(CASE WHEN {_NO_SEMANAL} THEN 1 ELSE 0 END) AS filas_no_semanales
                FROM dbo.produccion_planificada pp
                LEFT JOIN dbo.importacion_archivo ia ON ia.id_importacion = pp.id_importacion
                GROUP BY YEAR(pp.fecha), MONTH(pp.fecha)
                ORDER BY YEAR(pp.fecha), MONTH(pp.fecha)
                """
            )
            meses_nombres = (
                "", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
                "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"
            )
            result_map: Dict[Tuple[int, int], Dict[str, Any]] = {}
            filas_no_semanales: Dict[Tuple[int, int], int] = {}
            for r in cursor.fetchall():
                anio = int(r[0])
                mes = int(r[1])
                filas_no_semanales[(anio, mes)] = int(r[4] or 0)

                es_firme = (anio, mes) == actual
                es_finalizado = (anio, mes) < actual
                nombre = meses_nombres[mes] if 1 <= mes <= 12 else str(mes)
                if es_firme:
                    label = f"{nombre} {anio} (En Firme)"
                elif es_finalizado:
                    label = f"{nombre} {anio} (Finalizado)"
                else:
                    label = f"{nombre} {anio}"

                result_map[(anio, mes)] = {
                    "periodo": f"{anio:04d}-{mes:02d}",
                    "anio": anio,
                    "mes": mes,
                    "cant_dias_datos": int(r[2]),
                    "total_volumen": float(r[3] or 0.0),
                    "es_firme": es_firme,
                    "es_finalizado": es_finalizado,
                    "es_proyectado_manual": False,
                    "periodo_copia": None,
                    "label": label,
                    "tiene_detalle_diario": _tiene_detalle(anio, mes),
                }

            cursor.execute(
                """
                SELECT id_proyeccion, anio, mes, periodo_copia, observacion
                FROM dbo.rundown_periodo_proyeccion
                WHERE activo = 1
                ORDER BY anio, mes
                """
            )
            for r in cursor.fetchall():
                p_anio = int(r[1])
                p_mes = int(r[2])
                p_copia = str(r[3])

                if filas_no_semanales.get((p_anio, p_mes), 0) > 0:
                    continue

                try:
                    c_anio, c_mes = [int(x) for x in p_copia.split("-")]
                    c_nom = meses_nombres[c_mes] if 1 <= c_mes <= 12 else str(c_mes)
                    c_volumen = result_map.get((c_anio, c_mes), {}).get("total_volumen", 0.0)
                except Exception:
                    c_nom = p_copia
                    c_volumen = 0.0

                nombre = meses_nombres[p_mes] if 1 <= p_mes <= 12 else str(p_mes)
                existente = result_map.get((p_anio, p_mes))
                result_map[(p_anio, p_mes)] = {
                    "periodo": f"{p_anio:04d}-{p_mes:02d}",
                    "anio": p_anio,
                    "mes": p_mes,
                    "cant_dias_datos": existente["cant_dias_datos"] if existente else 0,
                    "total_volumen": c_volumen,
                    "es_firme": (p_anio, p_mes) == actual,
                    "es_finalizado": (p_anio, p_mes) < actual,
                    "es_proyectado_manual": True,
                    "periodo_copia": p_copia,
                    "label": f"{nombre} {p_anio} (Proy. de {c_nom})",
                    "tiene_detalle_diario": _tiene_detalle(p_anio, p_mes),
                }

            if actual not in result_map:
                nombre = meses_nombres[actual[1]]
                result_map[actual] = {
                    "periodo": f"{actual[0]:04d}-{actual[1]:02d}",
                    "anio": actual[0],
                    "mes": actual[1],
                    "cant_dias_datos": 0,
                    "total_volumen": 0.0,
                    "es_firme": True,
                    "es_finalizado": False,
                    "es_proyectado_manual": False,
                    "periodo_copia": None,
                    "label": f"{nombre} {actual[0]} (En Firme)",
                    "tiene_detalle_diario": True,
                }

            return [result_map[k] for k in sorted(result_map.keys())]
        finally:
            cursor.close()
            conn.close()

    def get_calendario_overrides(
        self, fecha_desde: date, fecha_hasta: date
    ) -> Dict[date, Tuple[bool, Optional[str]]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT fecha, es_laboral, observacion
                FROM dbo.rundown_calendario_laboral
                WHERE fecha >= ? AND fecha <= ?
                """,
                (fecha_desde, fecha_hasta),
            )
            return {
                r[0]: (bool(r[1]), str(r[2]) if r[2] else None)
                for r in cursor.fetchall()
            }
        finally:
            cursor.close()
            conn.close()

    def save_calendario_dias(
        self, dias: List[Tuple[date, bool, Optional[str]]]
    ) -> bool:
        if not dias:
            return True
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            for f, es_lab, obs in dias:
                cursor.execute(
                    """
                    MERGE dbo.rundown_calendario_laboral AS target
                    USING (SELECT ? AS fecha) AS source
                    ON (target.fecha = source.fecha)
                    WHEN MATCHED THEN
                        UPDATE SET es_laboral = ?, observacion = ?, fecha_actualizacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)
                    WHEN NOT MATCHED THEN
                        INSERT (fecha, es_laboral, observacion) VALUES (?, ?, ?);
                    """,
                    (f, 1 if es_lab else 0, obs, f, 1 if es_lab else 0, obs),
                )
            conn.commit()
            return True
        finally:
            cursor.close()
            conn.close()

    def save_calendario_dias_con_suministro(
        self,
        anio: int,
        mes: int,
        dias: List[Tuple[date, bool, Optional[str], Optional[float]]],
        id_usuario: Optional[int] = None,
    ) -> bool:
        if not dias:
            return True
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "SELECT fecha, es_laboral, observacion FROM dbo.rundown_calendario_laboral WHERE fecha >= ? AND fecha <= ?",
                (min(d[0] for d in dias), max(d[0] for d in dias)),
            )
            filas_previas = cursor.fetchall()
            previos = {r[0]: bool(r[1]) for r in filas_previas}
            factores_previos = {r[0]: factor_desde_observacion(r[2]) for r in filas_previas}
            cambios = [
                f"{f.isoformat()}:{'laboral' if es_lab else 'no_laboral'}"
                for f, es_lab, _, _ in dias
                if previos.get(f, f.weekday() < 5) != es_lab
            ]

            for f, es_lab, obs, _ in dias:
                cursor.execute(
                    """
                    MERGE dbo.rundown_calendario_laboral AS target
                    USING (SELECT ? AS fecha) AS source
                    ON (target.fecha = source.fecha)
                    WHEN MATCHED THEN
                        UPDATE SET es_laboral = ?, observacion = ?, fecha_actualizacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)
                    WHEN NOT MATCHED THEN
                        INSERT (fecha, es_laboral, observacion) VALUES (?, ?, ?);
                    """,
                    (f, 1 if es_lab else 0, obs, f, 1 if es_lab else 0, obs),
                )

            if cambios:
                self._auditoria.registrar_evento(
                    "calendario",
                    f"{anio}-{mes:02d}",
                    "calendario",
                    id_usuario,
                    construir_detalle({"dias": ",".join(cambios)}),
                    cursor=cursor,
                )

            if (anio, mes) not in self._meses_con_detalle_diario_cursor(cursor):
                conn.commit()
                return True

            cursor.execute(
                f"""
                SELECT DISTINCT fecha
                FROM dbo.produccion_planificada
                WHERE {_RANGO_MES}
                """,
                _rango_mes(anio, mes),
            )
            fechas_existentes = {r[0] for r in cursor.fetchall()}

            for f, es_lab, _, _ in dias:
                if accion_calendario_dia(es_lab, f in fechas_existentes, True) == "borrar":
                    cursor.execute("DELETE FROM dbo.produccion_planificada WHERE fecha = ?", (f,))
                    fechas_existentes.discard(f)

            mes_con_plan = bool(fechas_existentes)
            acciones = [
                (f, factor, accion_calendario_dia(es_lab, f in fechas_existentes, mes_con_plan, factor))
                for f, es_lab, _, factor in dias
            ]
            acciones = [(f, factor, accion) for f, factor, accion in acciones if accion in ("completar", "recalcular")]
            if not acciones:
                conn.commit()
                return True

            excluidas = [f for f, factor, _ in acciones if factor is not None]
            excluir_sql = f"AND pp.fecha NOT IN ({','.join('?' for _ in excluidas)})" if excluidas else ""
            cursor.execute(
                f"""
                SELECT
                    pp.id_producto,
                    SUM(pp.cantidad_planificada) AS total_cant,
                    COUNT(DISTINCT pp.fecha) AS cant_dias,
                    MAX(pp.id_importacion) AS id_imp,
                    MAX(pp.id_usuario) AS id_usr
                FROM dbo.produccion_planificada pp
                LEFT JOIN dbo.importacion_archivo ia ON ia.id_importacion = pp.id_importacion
                WHERE pp.fecha >= DATEFROMPARTS(?, ?, 1)
                  AND pp.fecha < DATEADD(month, 1, DATEFROMPARTS(?, ?, 1))
                  {excluir_sql}
                  AND {_NO_SEMANAL}
                GROUP BY pp.id_producto
                """,
                (*_rango_mes(anio, mes), *excluidas),
            )
            prods = cursor.fetchall()

            for f, factor, accion in acciones:
                if accion == "recalcular":
                    cursor.execute(
                        f"""
                        UPDATE pp
                        SET cantidad_planificada = ROUND(CAST(pp.cantidad_planificada AS FLOAT) * ?, 4)
                        FROM dbo.produccion_planificada pp
                        LEFT JOIN dbo.importacion_archivo ia ON ia.id_importacion = pp.id_importacion
                        WHERE pp.fecha = ? AND {_NO_SEMANAL}
                        """,
                        (factor / factores_previos.get(f, 1.0), f),
                    )
                    continue
                if not prods:
                    continue
                eff_factor = factor if (factor and 0 < factor <= 1.0) else 1.0
                for p_row in prods:
                    pid = str(p_row[0])
                    total_c = float(p_row[1] or 0.0)
                    dias_c = int(p_row[2] or 1)
                    id_imp = int(p_row[3] or 1)
                    id_usr = int(p_row[4] or 1)
                    prom = (total_c / dias_c) if dias_c > 0 else 0.0
                    nueva_cant = round(prom * eff_factor, 4)
                    if nueva_cant > 0:
                        cursor.execute(
                            """
                            INSERT INTO dbo.produccion_planificada
                            (id_producto, fecha, cantidad_planificada, id_importacion, id_usuario, fecha_carga)
                            VALUES (?, ?, ?, ?, ?, CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2))
                            """,
                            (pid, f, nueva_cant, id_imp, id_usr),
                        )
                fechas_existentes.add(f)

            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    @staticmethod
    def _rangos_sql(meses: List[Tuple[int, int]], columna: str) -> Tuple[str, List[Any]]:
        condiciones = " OR ".join(
            f"({columna} >= DATEFROMPARTS(?, ?, 1) AND {columna} < DATEADD(month, 1, DATEFROMPARTS(?, ?, 1)))"
            for _ in meses
        )
        params: List[Any] = [v for anio, mes in meses for v in _rango_mes(anio, mes)]
        return f"({condiciones})", params

    def _filas_plan(
        self, cursor: pyodbc.Cursor, product_ids: List[str], meses: List[Tuple[int, int]]
    ) -> List[Tuple[str, date, float, bool]]:
        placeholders = ",".join("?" for _ in product_ids)
        rangos, params_rangos = self._rangos_sql(meses, "pp.fecha")
        cursor.execute(
            f"""
            SELECT pp.id_producto, pp.fecha,
                   SUM(CAST(pp.cantidad_planificada AS FLOAT)) AS cantidad,
                   CASE WHEN {_NO_SEMANAL} THEN 0 ELSE 1 END AS es_semanal
            FROM dbo.produccion_planificada pp
            LEFT JOIN dbo.importacion_archivo ia ON ia.id_importacion = pp.id_importacion
            WHERE pp.id_producto IN ({placeholders}) AND {rangos}
            GROUP BY pp.id_producto, pp.fecha, CASE WHEN {_NO_SEMANAL} THEN 0 ELSE 1 END
            """,
            list(product_ids) + params_rangos,
        )
        return [(str(r[0]), r[1], float(r[2] or 0.0), bool(r[3])) for r in cursor.fetchall()]

    @staticmethod
    def _copia_como_mes(copia: str) -> Optional[Tuple[int, int]]:
        try:
            anio_str, mes_str = copia.split("-")
            return int(anio_str), int(mes_str)
        except ValueError:
            return None

    @classmethod
    def resolver_mes_raiz(
        cls,
        mes: Tuple[int, int],
        meses_con_datos: Set[Tuple[int, int]],
        proyecciones: Dict[Tuple[int, int], str],
        max_depth: int = 10,
    ) -> Optional[Tuple[int, int]]:
        visitados: Set[str] = set()
        actual: Optional[Tuple[int, int]] = mes
        for _ in range(max_depth):
            if actual is None:
                return None
            if actual in meses_con_datos:
                return actual
            copia = proyecciones.get(actual)
            if not copia or copia in visitados:
                return None
            visitados.add(copia)
            actual = cls._copia_como_mes(copia)
        return None

    def _meses_raiz(
        self, cursor: pyodbc.Cursor, meses: List[Tuple[int, int]], hoy: date, max_depth: int = 10
    ) -> Dict[Tuple[int, int], Tuple[int, int]]:
        cursor.execute("SELECT anio, mes, periodo_copia FROM dbo.rundown_periodo_proyeccion WHERE activo = 1")
        proyecciones = {
            (int(r[0]), int(r[1])): str(r[2]).strip() for r in cursor.fetchall() if r[2]
        }

        candidatos: Set[Tuple[int, int]] = set()
        for mes in meses:
            visitados: Set[str] = set()
            actual: Optional[Tuple[int, int]] = mes
            for _ in range(max_depth):
                if actual is None:
                    break
                candidatos.add(actual)
                copia = proyecciones.get(actual)
                if not copia or copia in visitados:
                    break
                visitados.add(copia)
                actual = self._copia_como_mes(copia)

        rangos, params_rangos = self._rangos_sql(sorted(candidatos), "pp.fecha")
        cursor.execute(
            f"""
            SELECT DISTINCT YEAR(pp.fecha), MONTH(pp.fecha)
            FROM dbo.produccion_planificada pp
            LEFT JOIN dbo.importacion_archivo ia ON ia.id_importacion = pp.id_importacion
            WHERE {_NO_SEMANAL} AND {rangos}
            """,
            params_rangos,
        )
        meses_con_datos = {(int(r[0]), int(r[1])) for r in cursor.fetchall()}

        resueltos = {m: self.resolver_mes_raiz(m, meses_con_datos, proyecciones, max_depth) for m in meses}
        if all(r is not None for r in resueltos.values()):
            return {m: r for m, r in resueltos.items() if r is not None}

        cursor.execute(
            f"""
            SELECT TOP 1 YEAR(pp.fecha), MONTH(pp.fecha)
            FROM dbo.produccion_planificada pp
            LEFT JOIN dbo.importacion_archivo ia ON ia.id_importacion = pp.id_importacion
            WHERE {_NO_SEMANAL}
            ORDER BY pp.fecha DESC
            """
        )
        row = cursor.fetchone()
        respaldo = (int(row[0]), int(row[1])) if row else (hoy.year, hoy.month)
        return {m: r if r is not None else respaldo for m, r in resueltos.items()}

    def get_plan_rango(
        self, product_ids: List[str], desde: date, hasta: date
    ) -> Dict[Tuple[int, int], PlanMes]:
        meses: List[Tuple[int, int]] = []
        anio, mes = desde.year, desde.month
        while (anio, mes) <= (hasta.year, hasta.month):
            meses.append((anio, mes))
            anio, mes = (anio + 1, 1) if mes == 12 else (anio, mes + 1)

        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            hoy = get_argentina_today()
            con_detalle = self._meses_con_detalle_diario_cursor(cursor)
            detalle = {m: m <= (hoy.year, hoy.month) or m in con_detalle for m in meses}

            rangos, params_rangos = self._rangos_sql(meses, "pp.fecha")
            cursor.execute(
                f"""
                SELECT pp.fecha, CASE WHEN {_NO_SEMANAL} THEN 0 ELSE 1 END AS es_semanal
                FROM dbo.produccion_planificada pp
                LEFT JOIN dbo.importacion_archivo ia ON ia.id_importacion = pp.id_importacion
                WHERE {rangos}
                GROUP BY pp.fecha, CASE WHEN {_NO_SEMANAL} THEN 0 ELSE 1 END
                HAVING SUM(CAST(pp.cantidad_planificada AS FLOAT)) > 0
                """,
                params_rangos,
            )
            dias_con_plan: Dict[Tuple[int, int], Set[date]] = {m: set() for m in meses}
            for fecha, es_semanal in cursor.fetchall():
                clave = (fecha.year, fecha.month)
                if clave in dias_con_plan and (bool(es_semanal) or detalle[clave]):
                    dias_con_plan[clave].add(fecha)

            diario: Dict[Tuple[int, int], Dict[str, Dict[date, float]]] = {m: {} for m in meses}
            volumen: Dict[Tuple[int, int], Dict[str, float]] = {m: {} for m in meses}
            if product_ids:
                for producto, fecha, cantidad, es_semanal in self._filas_plan(cursor, product_ids, meses):
                    clave = (fecha.year, fecha.month)
                    if not es_semanal:
                        volumen[clave][producto] = volumen[clave].get(producto, 0.0) + cantidad
                    if es_semanal or detalle[clave]:
                        dias = diario[clave].setdefault(producto, {})
                        dias[fecha] = dias.get(fecha, 0.0) + cantidad

                sin_volumen = [m for m in meses if not volumen[m]]
                if sin_volumen:
                    raices = {m: r for m, r in self._meses_raiz(cursor, sin_volumen, hoy).items() if r != m}
                    if raices:
                        volumen_raiz: Dict[Tuple[int, int], Dict[str, float]] = {}
                        filas_raiz = self._filas_plan(cursor, product_ids, sorted(set(raices.values())))
                        for producto, fecha, cantidad, es_semanal in filas_raiz:
                            if not es_semanal:
                                destino = volumen_raiz.setdefault((fecha.year, fecha.month), {})
                                destino[producto] = destino.get(producto, 0.0) + cantidad
                        for m, raiz in raices.items():
                            volumen[m] = dict(volumen_raiz.get(raiz, {}))

            return {
                m: PlanMes(
                    diario=diario[m],
                    volumen=volumen[m],
                    tiene_detalle_diario=detalle[m],
                    dias_con_plan=frozenset(dias_con_plan[m]),
                )
                for m in meses
            }
        finally:
            cursor.close()
            conn.close()

    def get_plan_mes(self, product_ids: List[str], anio: int, mes: int) -> PlanMes:
        return self.get_plan_rango(product_ids, date(anio, mes, 1), date(anio, mes, 1))[(anio, mes)]

    def search_materiales_catalogo(
        self, query: str, limit: int = 50
    ) -> List[Dict[str, Any]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            term = f"%{query.strip()}%" if query.strip() else "%"
            compacto = "%" + "".join(c for c in query.strip() if c not in "- ") + "%"
            cursor.execute(
                """
                SELECT TOP (?)
                    m.id_material,
                    m.nombre,
                    ISNULL(m.unidad, 'UN') AS unidad,
                    m.categoria,
                    COALESCE(rpm.tipo_empaque, m.tipo_empaque, 'unidad') AS tipo_empaque,
                    CAST(COALESCE(
                        NULLIF(rpm.lote_mts, 0),
                        NULLIF(m.lote_minimo, 0),
                        NULLIF(ISNULL(rpm.unidad_por_bulto, m.unidad_por_bulto) * ISNULL(rpm.bultos_por_pallet, m.bultos_por_pallet), 0),
                        1.0
                    ) AS FLOAT) AS tamanio_lote,
                    prov.id_proveedor,
                    prov.nombre AS proveedor_nombre,
                    ISNULL(prov.deposito_en_planta, 0) AS deposito_en_planta,
                    CAST(ISNULL(sd.stock_actual, 0.0) AS FLOAT) AS stock_cl2,
                    CAST(COALESCE(latest_adj.stock_ajustado, sd.stock_planta, rpm.stock_inicial_planta, 0.0) AS FLOAT) AS stock_planta,
                    COALESCE(rpm.bultos_por_pallet, m.bultos_por_pallet) AS bultos_por_pallet,
                    CAST(COALESCE(rpm.unidad_por_bulto, m.unidad_por_bulto) AS FLOAT) AS unidad_por_bulto
                FROM dbo.material m
                LEFT JOIN dbo.stock_deposito sd ON m.id_material = sd.id_material
                OUTER APPLY (
                    SELECT TOP 1 
                        CAST(rsa.stock_ajustado AS FLOAT) AS stock_ajustado
                    FROM dbo.rundown_stock_ajuste rsa
                    WHERE rsa.id_material = m.id_material AND rsa.tipo_stock = 'planta'
                    ORDER BY rsa.fecha DESC, rsa.fecha_creacion DESC
                ) latest_adj
                OUTER APPLY (
                    SELECT TOP 1
                        p.id_proveedor,
                        p.nombre,
                        ISNULL(p.deposito_en_planta, 0) AS deposito_en_planta
                    FROM (
                        SELECT id_proveedor_principal AS id_proveedor, 1 AS prioridad 
                        FROM dbo.material 
                        WHERE id_material = m.id_material AND id_proveedor_principal IS NOT NULL
                        UNION ALL
                        SELECT id_proveedor, 2 AS prioridad 
                        FROM dbo.rundown_parametro_material 
                        WHERE id_material = m.id_material AND activo = 1
                        UNION ALL
                        SELECT id_proveedor, 3 AS prioridad 
                        FROM dbo.proveedor_material 
                        WHERE id_material = m.id_material AND activo = 1
                    ) src
                    JOIN dbo.proveedor p ON src.id_proveedor = p.id_proveedor
                    ORDER BY src.prioridad ASC
                ) prov
                OUTER APPLY (
                    SELECT TOP 1 
                        tipo_empaque, 
                        lote_mts,
                        unidad_por_bulto,
                        bultos_por_pallet,
                        stock_inicial_planta
                    FROM dbo.rundown_parametro_material
                    WHERE id_material = m.id_material AND activo = 1
                    ORDER BY id_parametro DESC
                ) rpm
                WHERE m.activo = 1 AND (m.id_material LIKE ? OR m.nombre LIKE ? OR REPLACE(REPLACE(m.id_material, '-', ''), ' ', '') LIKE ?)
                ORDER BY m.id_material
                """,
                (limit, term, term, compacto),
            )
            rows = cursor.fetchall()
            result = []
            for r in rows:
                dep_planta = bool(r[8])
                stk_cl2 = float(r[9] or 0.0)
                stk_planta = float(r[10] or 0.0)
                stk_total = stk_planta if dep_planta else (stk_planta + stk_cl2)
                b_pp = int(r[11]) if r[11] is not None and int(r[11]) > 0 else None
                u_pb = float(r[12]) if r[12] is not None and float(r[12]) > 0 else None
                result.append({
                    "id_material": str(r[0]),
                    "nombre": str(r[1] or ""),
                    "unidad": str(r[2] or "UN"),
                    "categoria": str(r[3]) if r[3] else None,
                    "tipo_empaque": str(r[4] or "unidad"),
                    "tamanio_lote": float(r[5] or 1.0),
                    "id_proveedor": int(r[6]) if r[6] is not None else None,
                    "proveedor_nombre": str(r[7]) if r[7] else None,
                    "deposito_en_planta": dep_planta,
                    "stock_cl2": 0.0 if dep_planta else stk_cl2,
                    "stock_planta": stk_planta,
                    "stock_total": stk_total,
                    "bultos_por_pallet": b_pp,
                    "unidad_por_bulto": u_pb,
                })
            return result
        finally:
            cursor.close()
            conn.close()

    def get_material_catalogo(self, id_material: str) -> Optional[Dict[str, Any]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT TOP 1
                    m.id_material,
                    m.nombre,
                    ISNULL(m.unidad, 'UN') AS unidad,
                    m.categoria,
                    COALESCE(rpm.tipo_empaque, m.tipo_empaque, 'unidad') AS tipo_empaque,
                    CAST(COALESCE(
                        NULLIF(rpm.lote_mts, 0),
                        NULLIF(m.lote_minimo, 0),
                        NULLIF(ISNULL(rpm.unidad_por_bulto, m.unidad_por_bulto) * ISNULL(rpm.bultos_por_pallet, m.bultos_por_pallet), 0),
                        1.0
                    ) AS FLOAT) AS tamanio_lote,
                    prov.id_proveedor,
                    prov.nombre AS proveedor_nombre,
                    ISNULL(prov.deposito_en_planta, 0) AS deposito_en_planta,
                    CAST(ISNULL(sd.stock_actual, 0.0) AS FLOAT) AS stock_cl2,
                    CAST(COALESCE(latest_adj.stock_ajustado, sd.stock_planta, rpm.stock_inicial_planta, 0.0) AS FLOAT) AS stock_planta,
                    COALESCE(rpm.bultos_por_pallet, m.bultos_por_pallet) AS bultos_por_pallet,
                    CAST(COALESCE(rpm.unidad_por_bulto, m.unidad_por_bulto) AS FLOAT) AS unidad_por_bulto
                FROM dbo.material m
                LEFT JOIN dbo.stock_deposito sd ON m.id_material = sd.id_material
                OUTER APPLY (
                    SELECT TOP 1 
                        CAST(rsa.stock_ajustado AS FLOAT) AS stock_ajustado
                    FROM dbo.rundown_stock_ajuste rsa
                    WHERE rsa.id_material = m.id_material AND rsa.tipo_stock = 'planta'
                    ORDER BY rsa.fecha DESC, rsa.fecha_creacion DESC
                ) latest_adj
                OUTER APPLY (
                    SELECT TOP 1
                        p.id_proveedor,
                        p.nombre,
                        ISNULL(p.deposito_en_planta, 0) AS deposito_en_planta
                    FROM (
                        SELECT id_proveedor_principal AS id_proveedor, 1 AS prioridad 
                        FROM dbo.material 
                        WHERE id_material = m.id_material AND id_proveedor_principal IS NOT NULL
                        UNION ALL
                        SELECT id_proveedor, 2 AS prioridad 
                        FROM dbo.rundown_parametro_material 
                        WHERE id_material = m.id_material AND activo = 1
                        UNION ALL
                        SELECT id_proveedor, 3 AS prioridad 
                        FROM dbo.proveedor_material 
                        WHERE id_material = m.id_material AND activo = 1
                    ) src
                    JOIN dbo.proveedor p ON src.id_proveedor = p.id_proveedor
                    ORDER BY src.prioridad ASC
                ) prov
                OUTER APPLY (
                    SELECT TOP 1 
                        tipo_empaque, 
                        lote_mts,
                        unidad_por_bulto,
                        bultos_por_pallet,
                        stock_inicial_planta
                    FROM dbo.rundown_parametro_material
                    WHERE id_material = m.id_material AND activo = 1
                    ORDER BY id_parametro DESC
                ) rpm
                WHERE m.activo = 1 AND UPPER(RTRIM(LTRIM(m.id_material))) = UPPER(RTRIM(LTRIM(?)))
                """,
                (id_material,),
            )
            r = cursor.fetchone()
            if not r:
                return None
            dep_planta = bool(r[8])
            stk_cl2 = float(r[9] or 0.0)
            stk_planta = float(r[10] or 0.0)
            stk_total = stk_planta if dep_planta else (stk_planta + stk_cl2)
            b_pp = int(r[11]) if r[11] is not None and int(r[11]) > 0 else None
            u_pb = float(r[12]) if r[12] is not None and float(r[12]) > 0 else None
            return {
                "id_material": str(r[0]),
                "nombre": str(r[1] or ""),
                "unidad": str(r[2] or "UN"),
                "categoria": str(r[3]) if r[3] else None,
                "tipo_empaque": str(r[4] or "unidad"),
                "tamanio_lote": float(r[5] or 1.0),
                "id_proveedor": int(r[6]) if r[6] is not None else None,
                "proveedor_nombre": str(r[7]) if r[7] else None,
                "deposito_en_planta": dep_planta,
                "stock_cl2": 0.0 if dep_planta else stk_cl2,
                "stock_planta": stk_planta,
                "stock_total": stk_total,
                "bultos_por_pallet": b_pp,
                "unidad_por_bulto": u_pb,
            }
        finally:
            cursor.close()
            conn.close()

    def get_parametros_material_proveedor(
        self, id_proveedor: int
    ) -> List[Dict[str, Any]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT m.id_parametro, m.id_proveedor, m.id_material, m.descripcion, m.unidad,
                       m.lote_mts, m.scrap_porcentaje, m.factor_conversion, m.categoria_cabina,
                       m.stock_inicial_planta, m.stock_inicial_total, m.activo,
                       COUNT(p.id_producto) AS cant_productos,
                       m.doh_sugerido_planta,
                       ISNULL(m.tipo_empaque, 'pallet') AS tipo_empaque,
                       m.id_seccion,
                       ef.id_seccion_efectiva
                FROM dbo.rundown_parametro_material m
                LEFT JOIN dbo.rundown_parametro_producto p ON m.id_parametro = p.id_parametro
                OUTER APPLY (
                    SELECT CASE
                        WHEN m.id_seccion IS NOT NULL AND EXISTS (
                            SELECT 1 FROM dbo.proveedor_seccion ps
                            INNER JOIN dbo.rundown_seccion s ON s.id_seccion = ps.id_seccion
                            WHERE ps.id_proveedor = m.id_proveedor AND ps.id_seccion = m.id_seccion AND s.activo = 1
                        ) THEN m.id_seccion
                        ELSE (
                            SELECT TOP 1 ps.id_seccion FROM dbo.proveedor_seccion ps
                            INNER JOIN dbo.rundown_seccion s ON s.id_seccion = ps.id_seccion
                            WHERE ps.id_proveedor = m.id_proveedor AND s.activo = 1
                            ORDER BY s.orden, s.nombre
                        )
                    END AS id_seccion_efectiva
                ) ef
                WHERE m.id_proveedor = ? AND m.activo = 1
                GROUP BY m.id_parametro, m.id_proveedor, m.id_material, m.descripcion, m.unidad,
                         m.lote_mts, m.scrap_porcentaje, m.factor_conversion, m.categoria_cabina,
                         m.stock_inicial_planta, m.stock_inicial_total, m.activo, m.doh_sugerido_planta,
                         m.tipo_empaque, m.id_seccion, ef.id_seccion_efectiva
                ORDER BY m.id_parametro
                """,
                (id_proveedor,),
            )
            return [
                {
                    "id_parametro": int(r[0]),
                    "id_proveedor": int(r[1]),
                    "id_material": str(r[2]),
                    "descripcion": str(r[3] or ""),
                    "unidad": str(r[4] or "UN"),
                    "lote_mts": float(r[5]) if r[5] is not None else None,
                    "scrap_porcentaje": float(r[6]),
                    "factor_conversion": float(r[7]),
                    "categoria_cabina": str(r[8]) if r[8] else None,
                    "stock_inicial_planta": float(r[9] or 0.0),
                    "stock_inicial_total": float(r[10] or 0.0),
                    "activo": bool(r[11]),
                    "cant_productos": int(r[12]),
                    "doh_sugerido_planta": float(r[13]) if len(r) > 13 and r[13] is not None else None,
                    "tipo_empaque": str(r[14]) if len(r) > 14 and r[14] else "pallet",
                    "id_seccion": int(r[15]) if r[15] is not None else None,
                    "id_seccion_efectiva": int(r[16]) if r[16] is not None else None,
                }
                for r in cursor.fetchall()
            ]
        finally:
            cursor.close()
            conn.close()

    def create_or_update_parametro_material(
        self, id_proveedor: int, data: Dict[str, Any]
    ) -> int:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        id_material = data["id_material"]
        try:
            cursor.execute(
                """
                SELECT TOP 1 p.nombre
                FROM dbo.rundown_parametro_material rpm
                INNER JOIN dbo.proveedor p ON p.id_proveedor = rpm.id_proveedor
                WHERE rpm.id_material = ? AND rpm.activo = 1 AND rpm.id_proveedor <> ?
                """,
                (id_material, id_proveedor),
            )
            otro = cursor.fetchone()
            if otro:
                raise ValueError(
                    f"El material {id_material} ya está asignado al proveedor {otro[0]}. "
                    "Para cambiarlo de proveedor usá Configuración de Materiales."
                )

            cursor.execute(
                "SELECT id_parametro FROM dbo.rundown_parametro_material WITH (UPDLOCK, HOLDLOCK) WHERE id_proveedor = ? AND id_material = ?",
                (id_proveedor, id_material),
            )
            existing = cursor.fetchone()

            cursor.execute(
                "SELECT nombre, unidad, lote_minimo, tipo_empaque, en_cl2 FROM dbo.material WHERE id_material = ?",
                (id_material,),
            )
            material = cursor.fetchone()

            hay_stock = data.get("stock_inicial_planta") is not None or data.get("stock_inicial_total") is not None
            horizon_date = get_fecha_operativa_stock()

            cursor.execute(
                "SELECT ISNULL(stock_actual, 0.0), ISNULL(stock_planta, 0.0) FROM dbo.stock_deposito WHERE id_material = ?",
                (id_material,),
            )
            row_sd = cursor.fetchone()
            curr_cl2 = float(row_sd[0]) if row_sd else 0.0
            curr_planta = float(row_sd[1]) if row_sd else 0.0

            cursor.execute("SELECT ISNULL(deposito_en_planta, 0) FROM dbo.proveedor WHERE id_proveedor = ?", (id_proveedor,))
            row_dep = cursor.fetchone()
            is_dep_planta = bool(row_dep[0]) if row_dep else False

            raw_planta = data.get("stock_inicial_planta")
            planta_in = float(raw_planta) if raw_planta is not None else curr_planta
            explicit_total = data.get("stock_inicial_total")
            if is_dep_planta:
                total_in = planta_in
            elif explicit_total is not None:
                total_in = float(explicit_total)
            else:
                total_in = planta_in + curr_cl2

            if raw_planta is not None:
                cursor.execute(
                    """
                    MERGE dbo.stock_deposito AS target
                    USING (SELECT ? AS id_material, ? AS stock_planta) AS source
                    ON (target.id_material = source.id_material)
                    WHEN MATCHED THEN
                        UPDATE SET stock_planta = source.stock_planta, fecha_actualizacion = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)
                    WHEN NOT MATCHED THEN
                        INSERT (id_material, stock_actual, stock_planta, stock_warehouse, fecha_actualizacion)
                        VALUES (source.id_material, 0.0, source.stock_planta, 0.0, CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2));
                    """,
                    (id_material, planta_in),
                )

            linea = data.get("id_seccion")
            if linea is not None and linea > 0:
                self._validar_linea_proveedor(cursor, id_proveedor, linea)

            if existing:
                param_id = int(existing[0])
                sets: List[str] = ["activo = 1"]
                params: List[Any] = []
                if linea is not None:
                    sets.append("id_seccion = ?")
                    params.append(linea if linea > 0 else None)
                for campo in (
                    "descripcion", "unidad", "lote_mts", "scrap_porcentaje", "factor_conversion",
                    "categoria_cabina", "doh_sugerido_planta", "tipo_empaque",
                ):
                    if data.get(campo) is not None:
                        sets.append(f"{campo} = ?")
                        params.append(data[campo])
                if hay_stock:
                    sets.extend([
                        "stock_inicial_planta = ?", "stock_inicial_total = ?",
                        "stock_inicial_referencia = ?", "fecha_stock_inicial = ?",
                    ])
                    params.extend([planta_in, total_in, total_in, horizon_date])
                params.append(param_id)
                cursor.execute(
                    f"UPDATE dbo.rundown_parametro_material SET {', '.join(sets)} WHERE id_parametro = ?",
                    params,
                )
            else:
                lote = data.get("lote_mts")
                if lote is None and material is not None and material[2] is not None:
                    lote = float(material[2])
                tipo_empaque = data.get("tipo_empaque") or (str(material[3]) if material is not None and material[3] else None)
                if not tipo_empaque:
                    tipo_empaque = "pallet" if lote and float(lote) > 1 else "unidad"
                cursor.execute(
                    """
                    INSERT INTO dbo.rundown_parametro_material (
                        id_proveedor, id_material, descripcion, unidad, lote_mts,
                        scrap_porcentaje, factor_conversion, categoria_cabina,
                        stock_inicial_planta, stock_inicial_total, stock_inicial_referencia,
                        fecha_stock_inicial, doh_sugerido_planta, tipo_empaque, en_cl2, id_seccion, activo
                    )
                    OUTPUT INSERTED.id_parametro
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1)
                    """,
                    (
                        id_proveedor,
                        id_material,
                        data.get("descripcion") or (str(material[0]) if material is not None and material[0] else id_material),
                        data.get("unidad") or (str(material[1]) if material is not None and material[1] else "UN"),
                        lote,
                        data.get("scrap_porcentaje") if data.get("scrap_porcentaje") is not None else 0.0,
                        data.get("factor_conversion") if data.get("factor_conversion") is not None else 1.0,
                        data.get("categoria_cabina"),
                        planta_in,
                        total_in,
                        total_in,
                        horizon_date,
                        data.get("doh_sugerido_planta"),
                        tipo_empaque,
                        material[4] if material is not None else None,
                        linea if linea is not None and linea > 0 else None,
                    ),
                )
                param_id = int(cursor.fetchone()[0])
            conn.commit()
            return param_id
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    @staticmethod
    def _validar_linea_proveedor(cursor: Any, id_proveedor: int, id_seccion: int) -> None:
        cursor.execute(
            "SELECT 1 FROM dbo.proveedor_seccion WHERE id_proveedor = ? AND id_seccion = ?",
            (id_proveedor, id_seccion),
        )
        if not cursor.fetchone():
            raise ValueError("La línea elegida no pertenece a este proveedor. Asignala primero en Proveedores.")

    def set_linea_material(self, id_proveedor: int, id_parametro: int, id_seccion: Optional[int]) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            if id_seccion is not None:
                self._validar_linea_proveedor(cursor, id_proveedor, id_seccion)
            cursor.execute(
                "UPDATE dbo.rundown_parametro_material SET id_seccion = ? WHERE id_parametro = ? AND id_proveedor = ?",
                (id_seccion, id_parametro, id_proveedor),
            )
            actualizado = cursor.rowcount > 0
            conn.commit()
            return actualizado
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def update_lote_material(
        self,
        id_parametro: Optional[int],
        lote_mts: Optional[float],
        tipo_empaque: str,
        id_material: Optional[str] = None,
    ) -> None:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            if id_parametro is not None and id_parametro > 0:
                cursor.execute(
                    """
                    UPDATE dbo.rundown_parametro_material
                    SET lote_mts = ?, tipo_empaque = ?
                    WHERE id_parametro = ?
                    """,
                    (lote_mts, tipo_empaque, id_parametro),
                )
                cursor.execute(
                    """
                    UPDATE m
                    SET m.lote_minimo = ?, m.tipo_empaque = ?
                    FROM dbo.material m
                    INNER JOIN dbo.rundown_parametro_material rpm ON m.id_material = rpm.id_material
                    WHERE rpm.id_parametro = ?
                    """,
                    (lote_mts, tipo_empaque, id_parametro),
                )
            elif id_material:
                cursor.execute(
                    """
                    UPDATE dbo.material
                    SET lote_minimo = ?, tipo_empaque = ?
                    WHERE id_material = ?
                    """,
                    (lote_mts, tipo_empaque, id_material),
                )
                cursor.execute(
                    """
                    UPDATE dbo.rundown_parametro_material
                    SET lote_mts = ?, tipo_empaque = ?
                    WHERE id_material = ?
                    """,
                    (lote_mts, tipo_empaque, id_material),
                )
            conn.commit()
        finally:
            cursor.close()
            conn.close()

    def auto_link_bom_productos(
        self, id_parametro: int, id_material: str
    ) -> int:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "SELECT TOP 1 id_version FROM dbo.bom_version WHERE es_vigente = 1 ORDER BY fecha_importacion DESC"
            )
            version = cursor.fetchone()
            if not version:
                return 0

            cursor.execute(
                """
                SELECT DISTINCT b.id_producto_raiz, b.factor_consumo_total
                FROM dbo.bom_explosion_plana b
                WHERE b.id_material_insumo = ? AND b.id_version = ?
                """,
                (id_material, version[0]),
            )
            bom_rows = cursor.fetchall()

            count = 0
            for prod_id, factor in bom_rows:
                cursor.execute(
                    """
                    IF NOT EXISTS (SELECT 1 FROM dbo.rundown_parametro_producto WHERE id_parametro = ? AND id_producto = ?)
                    BEGIN
                        INSERT INTO dbo.rundown_parametro_producto (id_parametro, id_producto, factor_uso)
                        VALUES (?, ?, ?)
                    END
                    """,
                    (id_parametro, str(prod_id), id_parametro, str(prod_id), float(factor)),
                )
                count += 1
            conn.commit()
            return count
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()

    def delete_parametro_material(self, id_parametro: int) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE dbo.rundown_parametro_material SET activo = 0 WHERE id_parametro = ?",
                (id_parametro,),
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            cursor.close()
            conn.close()

    def get_periodos_proyeccion(self) -> List[Dict[str, Any]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT id_proyeccion, anio, mes, periodo_copia, observacion, activo
                FROM dbo.rundown_periodo_proyeccion
                WHERE activo = 1
                ORDER BY anio, mes
                """
            )
            return [
                {
                    "id_proyeccion": int(r[0]),
                    "anio": int(r[1]),
                    "mes": int(r[2]),
                    "periodo": f"{int(r[1]):04d}-{int(r[2]):02d}",
                    "periodo_copia": str(r[3]),
                    "observacion": str(r[4]) if r[4] else None,
                    "activo": bool(r[5]),
                }
                for r in cursor.fetchall()
            ]
        finally:
            cursor.close()
            conn.close()

    def create_or_update_periodo_proyeccion(
        self, anio: int, mes: int, periodo_copia: str, observacion: Optional[str] = None
    ) -> int:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                IF EXISTS (SELECT 1 FROM dbo.rundown_periodo_proyeccion WHERE anio = ? AND mes = ?)
                BEGIN
                    UPDATE dbo.rundown_periodo_proyeccion
                    SET periodo_copia = ?, observacion = ?, activo = 1
                    OUTPUT INSERTED.id_proyeccion
                    WHERE anio = ? AND mes = ?
                END
                ELSE
                BEGIN
                    INSERT INTO dbo.rundown_periodo_proyeccion (anio, mes, periodo_copia, observacion, activo)
                    OUTPUT INSERTED.id_proyeccion
                    VALUES (?, ?, ?, ?, 1)
                END
                """,
                (
                    anio, mes,
                    periodo_copia, observacion, anio, mes,
                    anio, mes, periodo_copia, observacion,
                ),
            )
            row = cursor.fetchone()
            conn.commit()
            return int(row[0]) if row else 0
        finally:
            cursor.close()
            conn.close()

    def delete_periodo_proyeccion(self, id_proyeccion: int) -> bool:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE dbo.rundown_periodo_proyeccion SET activo = 0 WHERE id_proyeccion = ?",
                (id_proyeccion,),
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            cursor.close()
            conn.close()

    def get_seccion_info(self, id_seccion: int) -> Optional[Dict[str, Any]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                "SELECT id_seccion, codigo, nombre FROM dbo.rundown_seccion WHERE id_seccion = ?",
                (id_seccion,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return {
                "id_seccion": int(row[0]),
                "codigo": str(row[1]),
                "nombre": str(row[2]),
            }
        finally:
            cursor.close()
            conn.close()

    def get_sd_mappings_by_seccion(self, id_seccion: int) -> Dict[str, Dict[str, str]]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT sc.sd, sc.id_material_hijo, ISNULL(p.nombre, ISNULL(m.nombre, sc.id_material_hijo)) as descrip
                FROM dbo.set_componente sc
                INNER JOIN dbo.rundown_seccion rs ON (
                    UPPER(sc.sector) = UPPER(rs.nombre) OR
                    UPPER(sc.sector) = UPPER(rs.codigo) OR
                    (
                        (rs.id_seccion = 1 OR UPPER(rs.codigo) = 'HEADLINER' OR UPPER(rs.nombre) = 'HEADLINER')
                        AND (UPPER(sc.sector) IN ('HEADLINER', 'HEAD LINER') OR sc.sd LIKE 'H%')
                    )
                )
                LEFT JOIN dbo.producto p ON sc.id_material_hijo = p.id_producto
                LEFT JOIN dbo.material m ON sc.id_material_hijo = m.id_material
                WHERE rs.id_seccion = ? AND sc.sd IS NOT NULL AND sc.sd != '' AND sc.activo = 1
                """,
                (id_seccion,),
            )
            rows = cursor.fetchall()
            mapping: Dict[str, Dict[str, str]] = {}
            for r in rows:
                sd_code = str(r[0]).strip().upper()
                if sd_code not in mapping:
                    mapping[sd_code] = {
                        "id_producto": str(r[1]).strip(),
                        "descripcion": str(r[2]).strip() if r[2] else str(r[1]).strip(),
                    }
            return mapping
        finally:
            cursor.close()
            conn.close()

    def get_sd_sets_bom(self, codigos_sd: List[str]) -> Dict[str, List[Dict[str, Any]]]:
        codigos = sorted({c for c in codigos_sd if c})
        if not codigos:
            return {}
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            resultado: Dict[str, List[Dict[str, Any]]] = {}
            for i in range(0, len(codigos), 1000):
                lote = codigos[i : i + 1000]
                marcas = ",".join("?" * len(lote))
                cursor.execute(
                    f"""
                    SELECT UPPER(LTRIM(RTRIM(s.codigo_sd))), LTRIM(RTRIM(s.id_set)), s.cantidad,
                           ISNULL(NULLIF(LTRIM(RTRIM(m.nombre)), ''), s.id_set)
                    FROM dbo.bom_sd_set s
                    LEFT JOIN dbo.material m ON m.id_material = s.id_set
                    WHERE UPPER(LTRIM(RTRIM(s.codigo_sd))) IN ({marcas})
                    ORDER BY s.codigo_sd, s.id_set
                    """,
                    lote,
                )
                for sd, id_set, cantidad, nombre in cursor.fetchall():
                    resultado.setdefault(str(sd), []).append({
                        "id_producto": str(id_set),
                        "descripcion": str(nombre),
                        "cantidad": float(cantidad) if cantidad is not None else 1.0,
                    })
            return resultado
        finally:
            cursor.close()
            conn.close()

    def save_plan_semanal_linea(
        self, id_seccion: int, items: List[PlanSemanalItemConfirm], id_usuario: Optional[int] = None
    ) -> Tuple[int, int]:
        if not items:
            return 0, 0
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            conn.autocommit = False
            user_id = id_usuario
            if not user_id:
                cursor.execute("SELECT TOP 1 id_usuario FROM dbo.usuario WHERE activo = 1 ORDER BY id_usuario ASC")
                u_row = cursor.fetchone()
                user_id = int(u_row[0]) if u_row else 1
            else:
                cursor.execute("SELECT id_usuario FROM dbo.usuario WHERE id_usuario = ?", (user_id,))
                if not cursor.fetchone():
                    cursor.execute("SELECT TOP 1 id_usuario FROM dbo.usuario WHERE activo = 1 ORDER BY id_usuario ASC")
                    u_row = cursor.fetchone()
                    user_id = int(u_row[0]) if u_row else 1

            cursor.execute(
                "SELECT nombre FROM dbo.rundown_seccion WHERE id_seccion = ?",
                (id_seccion,),
            )
            sec_row = cursor.fetchone()
            sec_nombre = str(sec_row[0]) if sec_row else f"Seccion_{id_seccion}"

            cursor.execute(
                """
                INSERT INTO dbo.importacion_archivo (tipo, nombre_archivo, id_usuario, estado, observacion)
                OUTPUT INSERTED.id_importacion
                VALUES (?, ?, ?, 'procesada', ?)
                """,
                (
                    "produccion_planificada",
                    f"Plan Semanal {sec_nombre}",
                    user_id,
                    f"Carga de plan semanal por línea para {sec_nombre} ({len(items)} registros)",
                ),
            )
            imp_row = cursor.fetchone()
            id_importacion = int(imp_row[0]) if imp_row else 1

            registros_linea = 0
            registros_plan = 0

            lineas = lineas_plan_semanal(items)
            sumas = sumas_plan_semanal(items)
            for fecha_carga in sorted({f for _, _, f, _ in lineas}):
                cursor.execute(
                    "DELETE FROM dbo.rundown_plan_semanal_linea WHERE id_seccion = ? AND fecha = ?",
                    (id_seccion, fecha_carga),
                )

            for sd, id_producto, fecha, cantidad in lineas:
                cursor.execute(
                    """
                    INSERT INTO dbo.rundown_plan_semanal_linea
                        (id_seccion, sd, id_producto, fecha, cantidad_diaria)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (id_seccion, sd, id_producto, fecha, cantidad),
                )
                registros_linea += 1

            for id_producto, fecha, cantidad in sumas:
                cursor.execute(
                    """
                    IF NOT EXISTS (SELECT 1 FROM dbo.producto WHERE id_producto = ?)
                        INSERT INTO dbo.producto (id_producto, nombre, descripcion, sector, activo)
                        VALUES (?, ?, ?, ?, 1)
                    """,
                    (id_producto, id_producto, id_producto[:50], id_producto[:100], sec_nombre[:50]),
                )

                cursor.execute(
                    """
                    MERGE dbo.produccion_planificada AS target
                    USING (SELECT ? AS id_producto, ? AS fecha, ? AS cantidad_planificada, ? AS id_importacion, ? AS id_usuario) AS src
                    ON target.id_producto = src.id_producto AND target.fecha = src.fecha
                    WHEN MATCHED THEN
                        UPDATE SET target.cantidad_planificada = src.cantidad_planificada,
                                   target.id_importacion = src.id_importacion,
                                   target.id_usuario = src.id_usuario,
                                   target.fecha_carga = CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)
                    WHEN NOT MATCHED THEN
                        INSERT (id_producto, fecha, cantidad_planificada, id_importacion, id_usuario, fecha_carga)
                        VALUES (src.id_producto, src.fecha, src.cantidad_planificada, src.id_importacion, src.id_usuario, CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2));
                    """,
                    (id_producto, fecha, cantidad, id_importacion, user_id),
                )
                registros_plan += 1

            fechas_plan = [f for _, f, _ in sumas]
            self._auditoria.registrar_evento(
                "produccion",
                str(id_seccion),
                "plan_semanal",
                user_id,
                construir_detalle({
                    "desde": min(fechas_plan) if fechas_plan else None,
                    "hasta": max(fechas_plan) if fechas_plan else None,
                    "registros": registros_linea,
                    "total": sum(float(c) for _, _, c in sumas),
                }),
                cursor=cursor,
            )
            conn.commit()
            return registros_linea, registros_plan
        except Exception:
            conn.rollback()
            raise
        finally:
            cursor.close()
            conn.close()


