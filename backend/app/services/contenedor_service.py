import io
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import datetime
from decimal import Decimal
import threading
import time
from typing import Any, Dict, FrozenSet, List, Optional, Set, Tuple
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
    ReglasTraccionOut,
    ReglaTraccionOrigen,
    ResumenCriticidadOut,
    ShipmentImportResult,
    SimulacionRundownOut,
    UsoMensualOrigen,
)
from app.services.contenedor_parser import (
    es_excel,
    get_excel_sheet_names,
    parse_conversion_file,
    parse_packing_list_file,
    parse_shipment_file,
    parse_shipment_workbook_por_hoja,
)

_SEGUNDOS_CACHE_RUNDOWN = 60

_PERIODO_TEXTO = {"DIARIO": "diario", "SEMANAL": "semanal", "MENSUAL": "mensual"}


class _ControlCupos:
    def __init__(self, reglas: List[ReglaTraccionOrigen], uso_externo: List[UsoMensualOrigen]) -> None:
        self.topes: Dict[str, Dict[str, int]] = {}
        for r in reglas:
            self.topes.setdefault(r.origen.strip().upper(), {})[r.periodo] = r.cantidad_max
        self.conteo: Dict[Tuple[Any, ...], int] = {
            ("MENSUAL", u.origen.strip().upper(), u.anio, u.mes): u.cantidad for u in uso_externo
        }

    @staticmethod
    def _claves(origen: str, fecha: datetime.date) -> Dict[str, Tuple[Any, ...]]:
        return {
            "DIARIO": ("DIARIO", origen, fecha),
            "SEMANAL": ("SEMANAL", origen),
            "MENSUAL": ("MENSUAL", origen, fecha.year, fecha.month),
        }

    def motivo_rechazo(self, origen: Optional[str], fecha: datetime.date) -> Optional[str]:
        if not origen:
            return None
        o = origen.strip().upper()
        topes = self.topes.get(o)
        if not topes:
            return None
        for periodo, clave in self._claves(o, fecha).items():
            tope = topes.get(periodo)
            if tope is not None and self.conteo.get(clave, 0) >= tope:
                return f"El origen {o} ya alcanzó el tope {_PERIODO_TEXTO[periodo]} de {tope} contenedores."
        return None

    def registrar(self, origen: Optional[str], fecha: datetime.date) -> None:
        if not origen:
            return
        for clave in self._claves(origen.strip().upper(), fecha).values():
            self.conteo[clave] = self.conteo.get(clave, 0) + 1


class ContenedorService:
    def __init__(
        self,
        repository: Optional[ContenedorRepository] = None,
        connection_factory=get_db_connection,
    ) -> None:
        self.repo = repository or ContenedorRepository(connection_factory)
        self._get_connection = connection_factory
        self._cache_rundown: Dict[
            Tuple[datetime.date, datetime.date, FrozenSet[str]],
            Tuple[float, Dict[str, Dict[datetime.date, Tuple[Decimal, Decimal]]]],
        ] = {}
        self._lock_cache_rundown = threading.Lock()

    def _rundown_por_dia(
        self, fechas: List[datetime.date], materiales: Set[str]
    ) -> Dict[str, Dict[datetime.date, Tuple[Decimal, Decimal]]]:
        if not materiales or not fechas:
            return {}
        clave = (min(fechas), max(fechas), frozenset(materiales))
        ahora = time.monotonic()
        with self._lock_cache_rundown:
            en_cache = self._cache_rundown.get(clave)
            if en_cache and en_cache[0] > ahora:
                return en_cache[1]
        from app.services.rundown_service import RundownService

        rundown = RundownService()
        buscadas = {f.strftime("%Y-%m-%d"): f for f in fechas}
        resultado: Dict[str, Dict[datetime.date, Tuple[Decimal, Decimal]]] = {}
        for periodo in sorted({f"{f.year:04d}-{f.month:02d}" for f in fechas}):
            reporte = rundown.get_supplier_rundown(
                identifier="TODOS", alcance="total", periodo=periodo, materiales=set(materiales)
            )
            for m in reporte.materiales:
                por_dia = resultado.setdefault(m.id_material, {})
                for celda in m.dias:
                    fecha = buscadas.get(celda.fecha)
                    if fecha is None:
                        continue
                    if fecha in por_dia:
                        continue
                    por_dia[fecha] = (
                        Decimal(str(celda.stock_planta)) + Decimal(str(celda.stock_cl2)),
                        Decimal(str(celda.uso)),
                    )
        with self._lock_cache_rundown:
            self._cache_rundown = {k: v for k, v in self._cache_rundown.items() if v[0] > ahora}
            self._cache_rundown[clave] = (ahora + _SEGUNDOS_CACHE_RUNDOWN, resultado)
        return resultado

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
        hojas: Optional[List[str]] = None,
    ) -> ShipmentImportResult:
        detalle_hojas = ""
        if hojas and es_excel(filename):
            por_hoja = parse_shipment_workbook_por_hoja(file_content, hojas)
            facturas = [f for fac, _ in por_hoja.values() for f in fac]
            contenedores = [c for _, conts in por_hoja.values() for c in conts]
            resumen = [f"{hoja}: {len(conts)}" for hoja, (_, conts) in por_hoja.items() if conts]
            if resumen:
                detalle_hojas = f" Contenedores por origen: {', '.join(resumen)}."
        else:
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
                f"{actualizados} actualizados y {sin_cambios} históricos omitidos sin cambios.{detalle_hojas}"
            ),
        )

    def import_packing_list(
        self,
        file_content: bytes,
        filename: str,
        default_origen: Optional[str] = None,
    ) -> PackingListImportResult:
        cont_map, cont_meta = parse_packing_list_file(file_content, filename, default_origen=default_origen)
        if not cont_map:
            return PackingListImportResult(
                contenedores_procesados=0,
                detalles_guardados=0,
                piezas_sin_mapeo=0,
                mensaje="No se encontraron datos de contenedores ni piezas en el archivo.",
            )

        res = self.repo.upsert_packing_list(cont_map, contenedor_meta=cont_meta, default_origen=default_origen)
        return PackingListImportResult(
            contenedores_procesados=res["contenedores_procesados"],
            detalles_guardados=res["detalles_guardados"],
            piezas_sin_mapeo=res["piezas_sin_mapeo"],
            mensaje=f"Inbound Plan procesado: {res['contenedores_procesados']} contenedores con {res['detalles_guardados']} piezas vinculadas ({res['piezas_sin_mapeo']} sin mapeo BOM).",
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
        Dict[Tuple[str, datetime.date], Decimal],
    ]:
        conn: pyodbc.Connection = self._get_connection()
        cursor = conn.cursor()
        try:
            cursor.execute(
                """
                SELECT m.id_material, m.nombre, COALESCE(m.unidad, 'UN'),
                       CAST(ISNULL(sd.stock_actual, 0.0) + ISNULL(sd.stock_planta, 0.0) AS DECIMAL(18,4)) AS stock_actual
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
                INNER JOIN dbo.bom_version v ON v.id_version = b.id_version AND v.es_vigente = 1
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
                    INNER JOIN dbo.bom_version v ON v.id_version = b.id_version AND v.es_vigente = 1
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

            otros_ingresos: Dict[Tuple[str, datetime.date], Decimal] = {}
            dia_previo = min(fechas_semana) - datetime.timedelta(days=1)
            rundown = self._rundown_por_dia([dia_previo] + list(fechas_semana), materiales_importacion)
            for m_id, por_dia in rundown.items():
                if dia_previo not in por_dia or any(f not in por_dia for f in fechas_semana):
                    continue
                materiales.setdefault(m_id, {"id_material": m_id, "nombre": m_id, "unidad": "UN"})
                materiales[m_id]["stock_actual"] = por_dia[dia_previo][0]
                promedios_fallback.pop(m_id, None)
                cierre_anterior = por_dia[dia_previo][0]
                for f in fechas_semana:
                    cierre, uso = por_dia[f]
                    consumos_map[(m_id, f)] = uso
                    otros = cierre - cierre_anterior + uso
                    if otros != 0:
                        otros_ingresos[(m_id, f)] = otros
                    cierre_anterior = cierre

            return materiales, consumos_map, promedios_fallback, materiales_importacion, origen_por_material, otros_ingresos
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
            otros_ingresos,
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
                ingreso_rundown = otros_ingresos.get((mat_id, f_dia), Decimal("0"))
                stock_cierre = stock_ini + ingreso + ingreso_rundown - consumo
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
                        ingreso_rundown=round(ingreso_rundown, 2),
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
        arribados_only: bool = True,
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
            otros_ingresos,
        ) = self._get_materiales_y_consumos_semana(fechas_semana, origen=origen)

        candidatos = self.repo.get_contenedores_disponibles(
            arribados_only=arribados_only,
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

        control = self._crear_control_cupos(anio_sem, num_sem, fecha_lunes)

        for dia_idx, f_dia in enumerate(fechas_semana, start=1):
            while disponibles_pool:

                materiales_en_riesgo: Dict[str, str] = {}
                for m_id, prom in promedios_consumo.items():
                    cons_dia = (
                        prom
                        if usa_fallback.get(m_id)
                        else consumos_map.get((m_id, f_dia), Decimal("0"))
                    )
                    cierre_proyectado = (
                        stock_dinamico.get(m_id, Decimal("0"))
                        + otros_ingresos.get((m_id, f_dia), Decimal("0"))
                        - cons_dia
                    )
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
                    if control.motivo_rechazo(c_obj.origen, f_dia):
                        continue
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
                    control.registrar(c_elegido.origen, f_dia)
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
                stock_dinamico[m_id] = (
                    stock_dinamico.get(m_id, Decimal("0"))
                    + otros_ingresos.get((m_id, f_dia), Decimal("0"))
                    - cons_dia
                )

        return self.simular_plan_semanal(fecha_lunes, asignacion, origen)

    def guardar_plan_semanal(
        self,
        plan: PlanTraccionSemanalCreate,
        id_usuario: int,
    ) -> PlanTraccionSemanalOut:
        origen_plan = plan.origen.strip().upper()
        control = self._crear_control_cupos(plan.anio, plan.semana, plan.fecha_inicio_semana)
        origenes = self.repo.get_origenes_contenedores([d.id_contenedor for d in plan.detalles])
        ajenos = sorted({d.numero_contenedor or str(d.id_contenedor) for d in plan.detalles if origenes.get(d.id_contenedor) != origen_plan})
        if ajenos:
            raise ValueError(
                f"El plan {origen_plan} solo puede tener contenedores de {origen_plan}. No corresponden: {', '.join(ajenos[:10])}."
            )
        for det in sorted(plan.detalles, key=lambda d: (d.fecha_asignada, d.orden_dia)):
            origen = origenes.get(det.id_contenedor)
            motivo = control.motivo_rechazo(origen, det.fecha_asignada)
            if motivo:
                raise ValueError(f"{motivo} (día {det.fecha_asignada.strftime('%d/%m/%Y')}).")
            control.registrar(origen, det.fecha_asignada)
        return self.repo.save_plan_semanal(plan, id_usuario)

    def _rango_meses_semana(self, fecha_lunes: datetime.date) -> Tuple[datetime.date, datetime.date]:
        fecha_viernes = fecha_lunes + datetime.timedelta(days=4)
        desde = fecha_lunes.replace(day=1)
        siguiente = (fecha_viernes.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
        return desde, siguiente - datetime.timedelta(days=1)

    def _crear_control_cupos(self, anio: int, semana: int, fecha_lunes: datetime.date) -> _ControlCupos:
        desde, hasta = self._rango_meses_semana(fecha_lunes)
        return _ControlCupos(
            self.repo.get_reglas_traccion(),
            self.repo.get_uso_mensual_externo(anio, semana, desde, hasta),
        )

    def obtener_reglas_traccion(self, fecha_lunes: Optional[datetime.date] = None) -> ReglasTraccionOut:
        reglas = self.repo.get_reglas_traccion()
        uso: List[UsoMensualOrigen] = []
        if fecha_lunes is not None:
            iso = fecha_lunes.isocalendar()
            desde, hasta = self._rango_meses_semana(fecha_lunes)
            uso = self.repo.get_uso_mensual_externo(int(iso[0]), int(iso[1]), desde, hasta)
        return ReglasTraccionOut(reglas=reglas, uso_mensual_externo=uso)

    def guardar_reglas_traccion(self, reglas: List[ReglaTraccionOrigen]) -> ReglasTraccionOut:
        vistos: Set[Tuple[str, str]] = set()
        for r in reglas:
            clave = (r.origen.strip().upper(), r.periodo)
            if clave in vistos:
                raise ValueError(f"La regla {_PERIODO_TEXTO[r.periodo]} para {clave[0]} está repetida.")
            vistos.add(clave)
        self.repo.replace_reglas_traccion(reglas)
        return ReglasTraccionOut(reglas=self.repo.get_reglas_traccion())

    def confirmar_plan_semanal(
        self,
        id_plan: int,
        id_usuario: int,
    ) -> bool:
        cabecera = self.repo.get_cabecera_plan(id_plan)
        if cabecera is None:
            return False

        def validar_cupos(
            detalles: List[Tuple[datetime.date, int, Optional[str]]],
            reglas: List[ReglaTraccionOrigen],
            uso_externo: List[UsoMensualOrigen],
        ) -> None:
            control = _ControlCupos(reglas, uso_externo)
            for fecha, _, origen in sorted(detalles, key=lambda d: (d[0], d[1])):
                motivo = control.motivo_rechazo(origen, fecha)
                if motivo:
                    raise ValueError(f"{motivo} (día {fecha.strftime('%d/%m/%Y')}).")
                control.registrar(origen, fecha)

        return self.repo.confirm_plan_semanal(
            id_plan, id_usuario, self._rango_meses_semana(cabecera[2]), validar_cupos
        )

    def obtener_plan_semanal(
        self,
        anio: int,
        semana: int,
        origen: str,
    ) -> Optional[PlanTraccionSemanalOut]:
        return self.repo.get_plan_semanal(anio, semana, origen)

    def obtener_planes_semana(self, anio: int, semana: int) -> List[PlanTraccionSemanalOut]:
        return self.repo.get_planes_semana(anio, semana)

    def generar_excel_plan_semanal(
        self,
        anio: int,
        semana: int,
        origen: Optional[str] = None,
    ) -> Tuple[bytes, str]:
        datos = self.repo.get_datos_exportacion_plan(anio=anio, semana=semana, origen=origen)
        if not datos:
            sufijo = f" {origen.upper()}" if origen else ""
            raise ValueError(f"No existe un plan{sufijo} guardado para la semana {semana}/{anio}.")
        etiqueta_origen = f" - {datos['origen']}" if datos.get("origen") else ""

        wb = openpyxl.Workbook()

        fill_header = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        font_header = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        font_title = Font(name="Calibri", size=13, bold=True, color="0F172A")
        font_sub = Font(name="Calibri", size=10, color="64748B")
        font_body = Font(name="Calibri", size=10, color="0F172A")
        font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
        align_center = Alignment(horizontal="center", vertical="center")
        align_left = Alignment(horizontal="left", vertical="center")
        align_right = Alignment(horizontal="right", vertical="center")
        border_thin = Border(
            left=Side(style="thin", color="CBD5E1"),
            right=Side(style="thin", color="CBD5E1"),
            top=Side(style="thin", color="CBD5E1"),
            bottom=Side(style="thin", color="CBD5E1"),
        )
        fill_zebra = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")

        dias_nombre = {1: "Lunes", 2: "Martes", 3: "Miércoles", 4: "Jueves", 5: "Viernes"}

        ws1 = wb.active
        ws1.title = "Cronograma de Tracción"
        ws1.views.sheetView[0].showGridLines = True

        ws1["A1"] = f"PLAN SEMANAL DE TRACCIÓN DE CONTENEDORES{etiqueta_origen} - SEMANA {semana} / {anio}"
        ws1["A1"].font = font_title
        ws1["A2"] = f"Período: {datos['fecha_inicio_semana']} al {datos['fecha_fin_semana']} | Estado: {datos['estado']} | Total Contenedores: {len(datos['contenedores'])}"
        ws1["A2"].font = font_sub

        headers_ws1 = [
            "Día", "Fecha Asignada", "Turno", "Contenedor", "Factura / BL",
            "Origen", "Buque / Vessel", "ETA BSAS", "Estado Tracking",
            "Total Piezas", "Cant. PNs", "Observaciones"
        ]

        for c_idx, h in enumerate(headers_ws1, start=1):
            cell = ws1.cell(row=4, column=c_idx, value=h)
            cell.fill = fill_header
            cell.font = font_header
            cell.alignment = align_center
            cell.border = border_thin

        row_idx = 5
        tot_piezas_semana = Decimal("0")
        for cont in datos["contenedores"]:
            piezas = cont.get("piezas", [])
            tot_piezas_cont = sum(p["cantidad"] for p in piezas)
            tot_piezas_semana += tot_piezas_cont
            cant_pns = len(piezas)
            dia_str = dias_nombre.get(cont["dia_semana"], f"Día {cont['dia_semana']}")

            row_data = [
                (dia_str, align_left, "@"),
                (str(cont["fecha_asignada"]), align_center, "YYYY-MM-DD"),
                (cont["orden_dia"], align_center, "0"),
                (cont["numero_contenedor"], align_center, "@"),
                (cont["numero_factura"] or "-", align_center, "@"),
                (cont["origen"] or "-", align_center, "@"),
                (cont["vessel"] or "-", align_left, "@"),
                (str(cont["fecha_arribo_pais"]) if cont["fecha_arribo_pais"] else "-", align_center, "YYYY-MM-DD"),
                (cont["estado_tracking"] or ("ARRIVED" if cont["arribada"] else "EN TRANSITO"), align_center, "@"),
                (float(tot_piezas_cont), align_right, "#,##0"),
                (cant_pns, align_center, "0"),
                (cont["observaciones"] or "", align_left, "@"),
            ]

            is_even = (row_idx % 2 == 0)
            for c_idx, (val, al, fmt) in enumerate(row_data, start=1):
                cell = ws1.cell(row=row_idx, column=c_idx, value=val)
                cell.font = font_body
                cell.alignment = al
                cell.border = border_thin
                cell.number_format = fmt
                if is_even:
                    cell.fill = fill_zebra
            row_idx += 1

        ws1.cell(row=row_idx, column=1, value="TOTAL GENERAL").font = font_bold
        ws1.cell(row=row_idx, column=1).alignment = align_left
        ws1.cell(row=row_idx, column=1).border = border_thin
        for c in range(2, 10):
            ws1.cell(row=row_idx, column=c).border = border_thin

        cell_tot = ws1.cell(row=row_idx, column=10, value=float(tot_piezas_semana))
        cell_tot.font = font_bold
        cell_tot.alignment = align_right
        cell_tot.border = border_thin
        cell_tot.number_format = "#,##0"

        cell_cnt = ws1.cell(row=row_idx, column=11, value=len(datos["contenedores"]))
        cell_cnt.font = font_bold
        cell_cnt.alignment = align_center
        cell_cnt.border = border_thin
        cell_cnt.number_format = "0"
        ws1.cell(row=row_idx, column=12).border = border_thin

        for col in ws1.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            col_letter = get_column_letter(col[0].column)
            ws1.column_dimensions[col_letter].width = max(max_len + 3, 11)

        ws2 = wb.create_sheet(title="Detalle de Piezas")
        ws2.views.sheetView[0].showGridLines = True

        ws2["A1"] = f"PACKING LIST CONSOLIDADO - PLAN SEMANA {semana} / {anio}"
        ws2["A1"].font = font_title
        ws2["A2"] = f"Desglose de partes y cantidades asignadas por contenedor"
        ws2["A2"].font = font_sub

        headers_ws2 = [
            "Día", "Fecha", "Contenedor", "Factura", "Part Number Factura",
            "Código Material BOM", "Descripción del Material", "Cantidad", "Unidad"
        ]

        for c_idx, h in enumerate(headers_ws2, start=1):
            cell = ws2.cell(row=4, column=c_idx, value=h)
            cell.fill = fill_header
            cell.font = font_header
            cell.alignment = align_center
            cell.border = border_thin

        row_idx2 = 5
        for cont in datos["contenedores"]:
            dia_str = dias_nombre.get(cont["dia_semana"], f"Día {cont['dia_semana']}")
            for p in cont.get("piezas", []):
                p_row = [
                    (dia_str, align_left, "@"),
                    (str(cont["fecha_asignada"]), align_center, "YYYY-MM-DD"),
                    (cont["numero_contenedor"], align_center, "@"),
                    (cont["numero_factura"] or "-", align_center, "@"),
                    (p["pn_factura"], align_left, "@"),
                    (p["id_material"] or "SIN_MAPEO", align_left, "@"),
                    (p["nombre_material"], align_left, "@"),
                    (float(p["cantidad"]), align_right, "#,##0.00"),
                    (p["unidad"], align_center, "@"),
                ]
                is_even2 = (row_idx2 % 2 == 0)
                for c_idx, (val, al, fmt) in enumerate(p_row, start=1):
                    cell = ws2.cell(row=row_idx2, column=c_idx, value=val)
                    cell.font = font_body
                    cell.alignment = al
                    cell.border = border_thin
                    cell.number_format = fmt
                    if is_even2:
                        cell.fill = fill_zebra
                row_idx2 += 1

        for col in ws2.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            col_letter = get_column_letter(col[0].column)
            ws2.column_dimensions[col_letter].width = max(max_len + 3, 12)

        buf = io.BytesIO()
        wb.save(buf)
        sufijo_archivo = f"_{datos['origen']}" if datos.get("origen") else ""
        filename = f"Plan_Traccion_Semana_{semana}_{anio}{sufijo_archivo}.xlsx"
        return buf.getvalue(), filename
