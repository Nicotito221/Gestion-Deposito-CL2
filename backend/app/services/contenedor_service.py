import datetime
from decimal import Decimal
from typing import Any, Dict, List, Optional, Set, Tuple
import pyodbc

from app.core.config import get_db_connection
from app.repositories.contenedor_repository import ContenedorRepository
from app.schemas.contenedor import (
    ContenedorOut,
    ContenedorPnConversionCreate,
    ContenedorPnConversionOut,
    ConversionImportResult,
    MaterialRundownDiaOut,
    MaterialRundownFilaOut,
    PackingListImportResult,
    PlanTraccionSemanalCreate,
    PlanTraccionSemanalOut,
    ResumenCriticidadOut,
    ShipmentImportResult,
    SimulacionRundownOut,
)
from app.services.contenedor_parser import (
    get_excel_sheet_names,
    parse_conversion_file,
    parse_packing_list_file,
    parse_shipment_file,
)


class ContenedorService:
    def __init__(
        self,
        repository: Optional[ContenedorRepository] = None,
        connection_factory=get_db_connection,
    ) -> None:
        self.repo = repository or ContenedorRepository(connection_factory)
        self._get_connection = connection_factory

    def inspect_excel_sheets(self, file_content: bytes) -> List[str]:
        return get_excel_sheet_names(file_content)

    def import_conversion(
        self,
        file_content: bytes,
        filename: str,
        default_origen: Optional[str] = None,
    ) -> ConversionImportResult:
        rows = parse_conversion_file(file_content, filename, default_origen)
        if not rows:
            return ConversionImportResult(
                total_filas=0,
                insertados=0,
                actualizados=0,
                mensaje="No se encontraron filas válidas en el archivo.",
            )

        res = self.repo.upsert_pn_conversions(rows)
        return ConversionImportResult(
            total_filas=len(rows),
            insertados=res["insertados"],
            actualizados=res["actualizados"],
            mensaje=f"Procesadas {len(rows)} conversiones ({res['insertados']} nuevas, {res['actualizados']} actualizadas).",
        )

    def import_shipment(
        self,
        file_content: bytes,
        filename: str,
        sheet_name: Optional[str] = None,
        origen: Optional[str] = None,
    ) -> ShipmentImportResult:
        facturas, contenedores = parse_shipment_file(file_content, filename, sheet_name, origen)
        if not facturas and not contenedores:
            return ShipmentImportResult(
                total_filas=0,
                facturas_procesadas=0,
                contenedores_procesados=0,
                mensaje="No se encontraron registros de shipment válidos en la hoja seleccionada.",
            )

        res = self.repo.upsert_shipment_data(facturas, contenedores)
        nuevos = res.get("contenedores_nuevos", 0)
        actualizados = res.get("contenedores_actualizados", 0)
        sin_cambios = res.get("contenedores_sin_cambios", 0)
        return ShipmentImportResult(
            total_filas=len(contenedores),
            facturas_procesadas=res["facturas_procesadas"],
            contenedores_procesados=res["contenedores_procesados"],
            mensaje=(
                f"V-T Shipment procesado: {nuevos} contenedores nuevos, "
                f"{actualizados} actualizados y {sin_cambios} históricos omitidos sin cambios."
            ),
        )

    def import_packing_list(
        self,
        file_content: bytes,
        filename: str,
    ) -> PackingListImportResult:
        cont_map = parse_packing_list_file(file_content, filename)
        if not cont_map:
            return PackingListImportResult(
                contenedores_procesados=0,
                detalles_guardados=0,
                piezas_sin_mapeo=0,
                mensaje="No se encontraron columnas de contenedores ni filas de piezas.",
            )

        res = self.repo.upsert_packing_list(cont_map)
        return PackingListImportResult(
            contenedores_procesados=res["contenedores_procesados"],
            detalles_guardados=res["detalles_guardados"],
            piezas_sin_mapeo=res["piezas_sin_mapeo"],
            mensaje=f"Procesados {res['contenedores_procesados']} contenedores con {res['detalles_guardados']} piezas vinculadas ({res['piezas_sin_mapeo']} sin mapeo BOM).",
        )

    def get_contenedores_disponibles(
        self,
        arribados_only: bool = True,
        origen: Optional[str] = None,
        anio: Optional[int] = None,
        semana: Optional[int] = None,
    ) -> List[ContenedorOut]:
        return self.repo.get_contenedores_disponibles(
            arribados_only=arribados_only,
            origen=origen,
            anio=anio,
            semana=semana,
        )

    def get_pn_conversions(self, origen: Optional[str] = None) -> List[ContenedorPnConversionOut]:
        return self.repo.get_pn_conversions(origen=origen)

    def save_pn_conversion(self, data: ContenedorPnConversionCreate) -> Dict[str, int]:
        return self.repo.upsert_pn_conversions([data.model_dump()])

    def _get_materiales_y_consumos_semana(
        self,
        fechas_semana: List[datetime.date],
        origen: Optional[str] = None,
    ) -> Tuple[
        Dict[str, Dict[str, Any]],
        Dict[Tuple[str, datetime.date], Decimal],
        Dict[str, Decimal],
        Set[str],
        Dict[str, str],
    ]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            self.repo._relink_all_contenedor_detalles(cursor)
            conn.commit()

            cursor.execute(
                """
                SELECT m.id_material, m.nombre, COALESCE(m.unidad, 'UN'),
                       CAST(ISNULL(sd.stock_actual, 0.0) AS DECIMAL(18,4)) AS stock_actual
                FROM dbo.material m
                LEFT JOIN dbo.stock_deposito sd ON m.id_material = sd.id_material
                WHERE m.activo = 1
                """
            )
            materiales = {
                str(r[0]).strip(): {
                    "id_material": str(r[0]).strip(),
                    "nombre": str(r[1] or r[0]).strip(),
                    "unidad": str(r[2] or "UN").strip(),
                    "stock_actual": Decimal(str(r[3] or 0)),
                }
                for r in cursor.fetchall()
            }

            bom_mats = set(materiales.keys())
            materiales_importacion: Set[str] = set()
            origen_por_material: Dict[str, str] = {}

            cursor.execute(
                "SELECT id_material, pn_factura, origen FROM dbo.contenedor_pn_conversion WHERE activo = 1"
            )
            for r in cursor.fetchall():
                orig_conv = str(r[2]).strip() if r[2] else None
                for raw_c in (r[0], r[1]):
                    if not raw_c:
                        continue
                    code = str(raw_c).strip()
                    resolved = self.repo._resolve_to_bom_code(code, bom_mats) or code
                    if resolved and orig_conv:
                        origen_por_material[resolved] = orig_conv

            cursor.execute(
                """
                SELECT DISTINCT cd.id_material, cd.pn_factura, COALESCE(c.origen, f.origen)
                FROM dbo.contenedor_detalle cd
                INNER JOIN dbo.contenedor c ON cd.id_contenedor = c.id_contenedor
                INNER JOIN dbo.contenedor_factura f ON c.id_factura = f.id_factura
                """
            )
            for r in cursor.fetchall():
                code = str(r[0] or r[1] or "").strip()
                resolved = self.repo._resolve_to_bom_code(code, bom_mats) or code
                if not resolved:
                    continue
                orig_row = (str(r[2]).strip() if r[2] else None) or origen_por_material.get(resolved)
                if orig_row and resolved not in origen_por_material:
                    origen_por_material[resolved] = orig_row
                if origen and orig_row != origen:
                    continue
                materiales_importacion.add(resolved)

            if not materiales_importacion:
                sql_conv = "SELECT id_material, pn_factura, origen FROM dbo.contenedor_pn_conversion WHERE activo = 1"
                params_conv: List[Any] = []
                if origen:
                    sql_conv += " AND origen = ?"
                    params_conv.append(origen)
                cursor.execute(sql_conv, params_conv)
                for r in cursor.fetchall():
                    code = str(r[0] or r[1] or "").strip()
                    resolved = self.repo._resolve_to_bom_code(code, bom_mats) or code
                    if resolved:
                        materiales_importacion.add(resolved)

            fecha_min = min(fechas_semana)
            fecha_max = max(fechas_semana)

            cursor.execute(
                """
                SELECT b.id_material_insumo, p.fecha,
                       CAST(SUM(p.cantidad_planificada * b.factor_consumo_total) AS DECIMAL(18,4)) AS consumo
                FROM dbo.produccion_planificada p
                INNER JOIN dbo.bom_explosion_plana b ON p.id_producto = b.id_producto_raiz
                WHERE p.fecha >= ? AND p.fecha <= ?
                GROUP BY b.id_material_insumo, p.fecha
                """,
                (fecha_min, fecha_max),
            )
            consumos_map: Dict[Tuple[str, datetime.date], Decimal] = {
                (str(r[0]).strip(), r[1]): Decimal(str(r[2] or 0)) for r in cursor.fetchall()
            }

            cursor.execute(
                """
                SELECT TOP 1 YEAR(fecha), MONTH(fecha)
                FROM dbo.produccion_planificada
                WHERE cantidad_planificada > 0
                GROUP BY YEAR(fecha), MONTH(fecha)
                ORDER BY YEAR(fecha) DESC, MONTH(fecha) DESC
                """
            )
            ultimo_mes = cursor.fetchone()
            promedios_fallback: Dict[str, Decimal] = {}
            if ultimo_mes:
                u_anio, u_mes = int(ultimo_mes[0]), int(ultimo_mes[1])
                cursor.execute(
                    """
                    SELECT COUNT(DISTINCT fecha)
                    FROM dbo.produccion_planificada
                    WHERE YEAR(fecha) = ? AND MONTH(fecha) = ? AND cantidad_planificada > 0
                    """,
                    (u_anio, u_mes),
                )
                dias_activos_row = cursor.fetchone()
                dias_activos = max(int(dias_activos_row[0] or 20), 1)

                cursor.execute(
                    """
                    SELECT b.id_material_insumo,
                           CAST(SUM(p.cantidad_planificada * b.factor_consumo_total) AS DECIMAL(18,4)) AS consumo_mes
                    FROM dbo.produccion_planificada p
                    INNER JOIN dbo.bom_explosion_plana b ON p.id_producto = b.id_producto_raiz
                    WHERE YEAR(p.fecha) = ? AND MONTH(p.fecha) = ?
                    GROUP BY b.id_material_insumo
                    """,
                    (u_anio, u_mes),
                )
                for r in cursor.fetchall():
                    m_id = str(r[0]).strip()
                    tot_mes = Decimal(str(r[1] or 0))
                    if tot_mes > 0:
                        promedios_fallback[m_id] = tot_mes / Decimal(str(dias_activos))

            return materiales, consumos_map, promedios_fallback, materiales_importacion, origen_por_material
        finally:
            cursor.close()
            conn.close()

    def simular_plan_semanal(
        self,
        fecha_lunes: datetime.date,
        asignacion_contenedores: Dict[int, List[int]],
        origen: Optional[str] = None,
    ) -> SimulacionRundownOut:
        fechas_semana = [fecha_lunes + datetime.timedelta(days=i) for i in range(5)]
        fecha_viernes = fechas_semana[-1]
        iso_cal = fecha_lunes.isocalendar()
        anio_sem, num_sem = int(iso_cal[0]), int(iso_cal[1])

        (
            materiales_dict,
            consumos_map,
            promedios_fallback,
            materiales_importacion,
            origen_por_material,
        ) = self._get_materiales_y_consumos_semana(fechas_semana, origen=origen)

        todos_contenedores = self.repo.get_contenedores_disponibles(
            arribados_only=False,
            origen=origen,
            anio=anio_sem,
            semana=num_sem,
        )
        cont_by_id = {c.id_contenedor: c for c in todos_contenedores}

        ingresos_por_dia_mat: Dict[int, Dict[str, Decimal]] = {dia: {} for dia in range(1, 6)}
        asignacion_out: Dict[int, List[ContenedorOut]] = {dia: [] for dia in range(1, 6)}
        total_asignados = 0

        for dia, id_conts in asignacion_contenedores.items():
            if dia not in ingresos_por_dia_mat:
                continue
            for cid in id_conts:
                c_obj = cont_by_id.get(cid)
                if not c_obj:
                    continue
                asignacion_out[dia].append(c_obj)
                total_asignados += 1
                for det in c_obj.detalles:
                    mat_id = det.id_material or det.pn_factura
                    if not mat_id:
                        continue
                    actual_ingreso = ingresos_por_dia_mat[dia].get(mat_id, Decimal("0"))
                    ingresos_por_dia_mat[dia][mat_id] = actual_ingreso + det.cantidad

        filas_rundown: List[MaterialRundownFilaOut] = []
        alerta_count = 0
        critica_count = 0
        segura_count = 0
        quiebre_count = 0

        materiales_relevantes: Set[str] = set(materiales_importacion)
        for d in ingresos_por_dia_mat.values():
            for m_id in d.keys():
                if not origen or origen_por_material.get(m_id) == origen:
                    materiales_relevantes.add(m_id)

        if not materiales_relevantes and not origen:
            for (m_id, _) in consumos_map.keys():
                materiales_relevantes.add(m_id)

        for mat_id in materiales_relevantes:
            mat_info = materiales_dict.get(mat_id, {
                "id_material": mat_id,
                "nombre": mat_id,
                "unidad": "UN",
                "stock_actual": Decimal("0"),
            })

            consumos_semana = [consumos_map.get((mat_id, f), Decimal("0")) for f in fechas_semana]
            tot_consumo = sum(consumos_semana)
            if tot_consumo > 0:
                promedio_consumo = tot_consumo / Decimal("5")
            else:
                promedio_consumo = promedios_fallback.get(mat_id, Decimal("0"))

            dias_out: List[MaterialRundownDiaOut] = []
            stock_cursor = mat_info["stock_actual"]
            rescatada = False
            quiebre_inevitable = False

            for dia_idx, f_dia in enumerate(fechas_semana, start=1):
                stock_ini = stock_cursor
                ingreso = ingresos_por_dia_mat[dia_idx].get(mat_id, Decimal("0"))
                consumo_exacto = consumos_map.get((mat_id, f_dia), Decimal("0"))
                consumo = consumo_exacto if tot_consumo > 0 else promedio_consumo
                stock_cierre = stock_ini + ingreso - consumo
                stock_cursor = stock_cierre

                if promedio_consumo > 0:
                    doh_val = float(stock_cierre / promedio_consumo)
                else:
                    doh_val = 999.0

                if doh_val <= 0:
                    criticidad = "QUIEBRE"
                    quiebre_inevitable = True
                elif doh_val <= 2.0:
                    criticidad = "ALERTA"
                elif doh_val <= 4.0:
                    criticidad = "CRITICA"
                else:
                    criticidad = "SEGURA"

                if (
                    ingreso > 0
                    and promedio_consumo > 0
                    and float((stock_ini - consumo) / promedio_consumo) <= 2.0
                    and doh_val > 2.0
                ):
                    rescatada = True

                dias_out.append(
                    MaterialRundownDiaOut(
                        fecha=f_dia,
                        dia_semana=dia_idx,
                        stock_inicial=round(stock_ini, 2),
                        ingreso_contenedores=round(ingreso, 2),
                        consumo=round(consumo, 2),
                        stock_cierre=round(stock_cierre, 2),
                        doh=round(doh_val, 2),
                        criticidad=criticidad,
                    )
                )

            peor_criticidad = min(d.doh for d in dias_out)
            if peor_criticidad <= 0:
                quiebre_count += 1
            elif peor_criticidad <= 2.0:
                alerta_count += 1
            elif peor_criticidad <= 4.0:
                critica_count += 1
            else:
                segura_count += 1

            filas_rundown.append(
                MaterialRundownFilaOut(
                    id_material=mat_id,
                    nombre_material=mat_info["nombre"],
                    unidad=mat_info["unidad"],
                    origen=origen_por_material.get(mat_id) or origen,
                    stock_actual=round(mat_info["stock_actual"], 2),
                    consumo_diario_promedio=round(promedio_consumo, 2),
                    dias=dias_out,
                    rescatada=rescatada,
                    quiebre_inevitable=quiebre_inevitable,
                )
            )

        filas_rundown.sort(key=lambda f: (min(d.doh for d in f.dias), f.id_material))

        resumen = ResumenCriticidadOut(
            alerta_count=alerta_count,
            critica_count=critica_count,
            segura_count=segura_count,
            quiebre_count=quiebre_count,
        )

        return SimulacionRundownOut(
            fecha_inicio_semana=fecha_lunes,
            fecha_fin_semana=fecha_viernes,
            total_contenedores_asignados=total_asignados,
            asignacion_por_dia=asignacion_out,
            filas=filas_rundown,
            resumen=resumen,
        )

    def sugerir_plan_semanal(
        self,
        fecha_lunes: datetime.date,
        origen: Optional[str] = None,
    ) -> SimulacionRundownOut:
        fechas_semana = [fecha_lunes + datetime.timedelta(days=i) for i in range(5)]
        iso_cal = fecha_lunes.isocalendar()
        anio_sem, num_sem = int(iso_cal[0]), int(iso_cal[1])

        (
            materiales_dict,
            consumos_map,
            promedios_fallback,
            materiales_importacion,
            _,
        ) = self._get_materiales_y_consumos_semana(fechas_semana, origen=origen)

        candidatos = self.repo.get_contenedores_disponibles(
            arribados_only=True,
            origen=origen,
            anio=anio_sem,
            semana=num_sem,
        )
        if not candidatos:
            candidatos = self.repo.get_contenedores_disponibles(
                arribados_only=False,
                origen=origen,
                anio=anio_sem,
                semana=num_sem,
            )

        disponibles_pool: Dict[int, ContenedorOut] = {
            c.id_contenedor: c for c in candidatos if len(c.detalles) > 0
        }

        asignacion: Dict[int, List[int]] = {dia: [] for dia in range(1, 6)}
        all_mats = set(materiales_dict.keys()) | materiales_importacion
        stock_dinamico: Dict[str, Decimal] = {
            m_id: materiales_dict.get(m_id, {}).get("stock_actual", Decimal("0"))
            for m_id in all_mats
        }

        promedios_consumo: Dict[str, Decimal] = {}
        usa_fallback: Dict[str, bool] = {}
        for m_id in all_mats:
            tot = sum(consumos_map.get((m_id, f), Decimal("0")) for f in fechas_semana)
            if tot > 0:
                promedios_consumo[m_id] = tot / Decimal("5")
                usa_fallback[m_id] = False
            else:
                promedios_consumo[m_id] = promedios_fallback.get(m_id, Decimal("0"))
                usa_fallback[m_id] = True

        total_asignados = 0
        MAX_SEMANAL = 12

        for dia_idx, f_dia in enumerate(fechas_semana, start=1):
            if total_asignados >= MAX_SEMANAL:
                break

            for _ in range(3):
                if total_asignados >= MAX_SEMANAL or not disponibles_pool:
                    break

                materiales_en_riesgo: Dict[str, str] = {}
                for m_id, prom in promedios_consumo.items():
                    cons_dia = (
                        prom
                        if usa_fallback.get(m_id)
                        else consumos_map.get((m_id, f_dia), Decimal("0"))
                    )
                    cierre_proyectado = stock_dinamico.get(m_id, Decimal("0")) - cons_dia
                    if prom > 0:
                        doh_estimado = float(cierre_proyectado / prom)
                    else:
                        doh_estimado = 999.0

                    if doh_estimado <= 0:
                        materiales_en_riesgo[m_id] = "QUIEBRE"
                    elif doh_estimado <= 2.0:
                        materiales_en_riesgo[m_id] = "ALERTA"
                    elif doh_estimado <= 4.0:
                        materiales_en_riesgo[m_id] = "CRITICA"

                if not materiales_en_riesgo:
                    break

                mejor_cid: Optional[int] = None
                mejor_puntaje = Decimal("0")

                for cid, c_obj in disponibles_pool.items():
                    puntaje = Decimal("0")
                    for det in c_obj.detalles:
                        mat_key = det.id_material or det.pn_factura
                        if not mat_key:
                            continue
                        riesgo = materiales_en_riesgo.get(mat_key)
                        if riesgo == "QUIEBRE":
                            puntaje += det.cantidad * Decimal("25")
                        elif riesgo == "ALERTA":
                            puntaje += det.cantidad * Decimal("10")
                        elif riesgo == "CRITICA":
                            puntaje += det.cantidad * Decimal("3")

                    if puntaje > mejor_puntaje:
                        mejor_puntaje = puntaje
                        mejor_cid = cid

                if mejor_cid is not None and mejor_puntaje > 0:
                    asignacion[dia_idx].append(mejor_cid)
                    c_elegido = disponibles_pool.pop(mejor_cid)
                    total_asignados += 1
                    for det in c_elegido.detalles:
                        mat_key = det.id_material or det.pn_factura
                        if mat_key:
                            stock_dinamico[mat_key] = stock_dinamico.get(mat_key, Decimal("0")) + det.cantidad
                else:
                    break

            for m_id, prom in promedios_consumo.items():
                cons_dia = (
                    prom
                    if usa_fallback.get(m_id)
                    else consumos_map.get((m_id, f_dia), Decimal("0"))
                )
                stock_dinamico[m_id] = stock_dinamico.get(m_id, Decimal("0")) - cons_dia

        return self.simular_plan_semanal(fecha_lunes, asignacion, origen)

    def guardar_plan_semanal(
        self,
        plan: PlanTraccionSemanalCreate,
        id_usuario: int,
    ) -> PlanTraccionSemanalOut:
        return self.repo.save_plan_semanal(plan, id_usuario)

    def confirmar_plan_semanal(
        self,
        id_plan: int,
        id_usuario: int,
    ) -> bool:
        return self.repo.confirm_plan_semanal(id_plan, id_usuario)

    def obtener_plan_semanal(
        self,
        anio: int,
        semana: int,
    ) -> Optional[PlanTraccionSemanalOut]:
        return self.repo.get_plan_semanal(anio, semana)
