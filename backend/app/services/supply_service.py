from datetime import date, timedelta
import logging
import os
import tempfile
import threading
from typing import Dict, List, Optional, Set, Tuple

from app.core.time import get_argentina_today
from app.repositories.despacho_repository import DespachoRepository
from app.repositories.explosion_consumo_repository import ExplosionConsumoRepository, FilaExplosionConsumo
from app.repositories.supply_repository import SPANISH_MONTHS, SupplyRepository
from app.schemas.despacho import DespachoItem
from app.schemas.supply import DemandRowOut, SupplyConsolidateResult, SupplySummaryOut
from app.services.conversion_orden_service import ConversionOrdenService
from consolidate_production import ProductionConsolidator

logger = logging.getLogger(__name__)
_lock_explosion = threading.Lock()
_explosion_pendiente = threading.Event()


def recalcular_explosion_consumo() -> None:
    _explosion_pendiente.set()
    if not _lock_explosion.acquire(blocking=False):
        return
    try:
        while _explosion_pendiente.is_set():
            _explosion_pendiente.clear()
            try:
                SupplyService().actualizar_explosion_consumo()
            except Exception:
                logger.exception("No se pudo recalcular la explosion de consumo")
    finally:
        _lock_explosion.release()


class SupplyService:
    def __init__(
        self,
        repository: Optional[SupplyRepository] = None,
        despacho_repository: Optional[DespachoRepository] = None,
        explosion_repository: Optional[ExplosionConsumoRepository] = None,
        conversion_service: Optional[ConversionOrdenService] = None,
    ) -> None:
        self.repository = repository or SupplyRepository()
        self.conversion_service = conversion_service or ConversionOrdenService()
        self.despacho_repository = despacho_repository or DespachoRepository()
        self.explosion_repository = explosion_repository or ExplosionConsumoRepository()

    def get_summary(self) -> SupplySummaryOut:
        resumen = self.repository.get_consolidated_summary()
        if not resumen.items:
            return resumen
        hoy = get_argentina_today()
        despachos = [
            d for d in self.despacho_repository.listar(hoy.year, hoy.month, hoy.year + 3, 12) if d.cantidad > 0
        ]
        if not despachos:
            return resumen
        meses_diarios = meses_diarios_resumen(resumen, (hoy.year, hoy.month))
        en_dias = [d for d in despachos if (d.anio, d.mes) in meses_diarios]
        repartidos: Dict[str, Dict[date, float]] = {}
        if en_dias:
            desde = min(date(d.anio, d.mes, 1) for d in en_dias)
            hasta = max(date(d.anio + (d.mes == 12), d.mes % 12 + 1, 1) for d in en_dias) - timedelta(days=1)
            repartidos = self.despacho_repository.repartir_diario(
                [(clave_despacho(d), d.anio, d.mes, d.cantidad) for d in en_dias], desde, hasta
            )
        return sumar_despachos_resumen(resumen, despachos, meses_diarios, repartidos)

    def update_produccion_diaria(
        self, id_producto: str, fecha: "datetime.date", cantidad: float, id_usuario: Optional[int] = None
    ) -> None:
        self.repository.update_produccion_diaria(
            id_producto=id_producto,
            fecha=fecha,
            cantidad=cantidad,
            id_usuario=id_usuario,
        )

    def consolidar_archivos(
        self,
        f1_paths: Optional[List[str]] = None,
        f2_paths: Optional[List[str]] = None,
    ) -> SupplyConsolidateResult:
        from consolidate_production import DEFAULT_MATERIALS_CANDIDATES, find_default_file

        consolidator = ProductionConsolidator()
        consolidator.load_bom_from_db()

        mapping_file = find_default_file(DEFAULT_MATERIALS_CANDIDATES)
        if mapping_file:
            consolidator.load_mapping_file(mapping_file)
            consolidator.load_materials_catalog(mapping_file)

        for path in (f1_paths or []):
            if path and os.path.exists(path):
                consolidator.load_format_1_file(path)

        for path in (f2_paths or []):
            if path and os.path.exists(path):
                consolidator.load_format_2_file(path)

        headers, rows = consolidator.consolidate_demand()
        sorted_daily, all_tentative = consolidator.get_sorted_columns()

        parsed_items: List[DemandRowOut] = []
        total_unidades = 0.0

        for idx, r in enumerate(rows):
            pn = str(r[0])
            tasa = str(r[2]) or pn
            desc = str(r[5]) or pn
            dock = str(r[9]) if len(r) > 9 else ""
            tipo_caja = str(r[7]) if len(r) > 7 else ""
            cant_x_caja = int(r[8]) if len(r) > 8 and str(r[8]).isdigit() else 1

            daily_dict = {}
            for col_idx, col_name in enumerate(sorted_daily):
                val_idx = 11 + col_idx
                if val_idx < len(r):
                    daily_dict[col_name] = float(r[val_idx])

            tent_dict = {}
            tent_sum = 0.0
            tent_offset = 11 + len(sorted_daily)
            for col_idx, col_name in enumerate(all_tentative):
                val_idx = tent_offset + col_idx
                if val_idx < len(r):
                    val = float(r[val_idx])
                    if val > 0:
                        tent_dict[col_name] = val
                    tent_sum += val

            total_row = float(r[-1]) if r else 0.0
            total_unidades += total_row

            parsed_items.append(
                DemandRowOut(
                    id=str(idx + 1),
                    part_number=pn,
                    tasa_code=tasa,
                    description=desc,
                    dock=dock,
                    box_type=tipo_caja,
                    qty_per_box=cant_x_caja,
                    daily_values=daily_dict,
                    tentative_values=tent_dict,
                    tentative_total=tent_sum,
                    total=total_row,
                    status="validado" if consolidator.bom_items else "sin_bom",
                )
            )

        parsed_items, convertidos, sin_match = self.conversion_service.aplicar(parsed_items)

        all_names = [os.path.basename(p) for p in (f1_paths or []) + (f2_paths or [])]
        id_importacion = self.repository.save_planned_production(
            file_names=all_names,
            items=parsed_items,
            plan_year=consolidator.plan_year,
            pn_reemplazados=[original for original, _ in convertidos],
        )

        mensaje = f"Consolidación completada y guardada en base de datos (Importación #{id_importacion}): {len(parsed_items)} ítems persistidos."
        if convertidos:
            mensaje += f" {len(convertidos)} PN convertidos con la tabla de conversiones."
        if sin_match:
            mensaje += f" {len(sin_match)} PN sin BOM ni conversión: {', '.join(sin_match[:20])}{'…' if len(sin_match) > 20 else ''}."
        if f1_paths:
            try:
                filas = self.actualizar_explosion_consumo(id_importacion)
                mensaje += f" Explosión de consumo actualizada: {filas} filas."
            except Exception as err:
                mensaje += f" No se pudo actualizar la explosión de consumo: {err}"

        return SupplyConsolidateResult(
            total_items=len(parsed_items),
            total_unidades=total_unidades,
            columnas_diarias=sorted_daily,
            columnas_tentativas=all_tentative,
            items=parsed_items,
            mensaje=mensaje,
        )

    def actualizar_explosion_consumo(self, id_importacion: Optional[int] = None, meses_extra: int = 2) -> int:
        from app.repositories.supply_repository import SPANISH_MONTHS
        from consolidate_production import get_second_wednesday

        consolidator, _, mes_firme = self._construir_desde_db()
        if mes_firme is None:
            return self.explosion_repository.reemplazar([], id_importacion)

        anio_firme, num_mes_firme = mes_firme
        indice_firme = anio_firme * 12 + num_mes_firme - 1
        meses_por_abrev = {abrev: num for num, abrev in SPANISH_MONTHS.items()}

        def periodo_de_columna(col: str) -> Optional[Tuple[str, date]]:
            partes_dia = col.split("-", 1)
            if len(partes_dia) == 2 and partes_dia[0].isdigit():
                mes_dia = meses_por_abrev.get(partes_dia[1].lower())
                if mes_dia is None:
                    return None
                anio_dia = anio_firme + (1 if mes_dia < num_mes_firme else 0)
                if not 0 <= (anio_dia * 12 + mes_dia - 1) - indice_firme <= meses_extra:
                    return None
                return "D", date(anio_dia, mes_dia, int(partes_dia[0]))
            partes_mes = col.split()
            if len(partes_mes) == 2 and partes_mes[1].isdigit():
                mes = meses_por_abrev.get(partes_mes[0].lower())
                anio = int(partes_mes[1])
                if mes is not None and 0 < (anio * 12 + mes - 1) - indice_firme <= meses_extra:
                    return "M", get_second_wednesday(anio, mes)
            return None

        headers, rows = consolidator.calculate_consumption()
        columnas = [(idx, periodo_de_columna(col)) for idx, col in enumerate(headers[3:-1], start=3)]
        columnas = [(idx, periodo) for idx, periodo in columnas if periodo is not None]

        filas: List[FilaExplosionConsumo] = []
        for row in rows:
            material = str(row[0]).strip()
            if not material:
                continue
            for idx, (tipo, fecha) in columnas:
                cantidad = float(row[idx] or 0.0)
                if cantidad > 0:
                    filas.append(
                        FilaExplosionConsumo(material, str(row[1] or ""), str(row[2] or ""), tipo, fecha, cantidad)
                    )

        return self.explosion_repository.reemplazar(filas, id_importacion)

    def _build_consolidator_from_db(self) -> Tuple[ProductionConsolidator, str]:
        consolidator, filename, _ = self._construir_desde_db()
        return consolidator, filename

    def _construir_desde_db(self) -> Tuple[ProductionConsolidator, str, Optional[Tuple[int, int]]]:
        from app.repositories.supply_repository import SPANISH_MONTHS
        from consolidate_production import (
            DEFAULT_MATERIALS_CANDIDATES,
            clean_code,
            find_default_file,
            format_part_number,
            get_second_wednesday,
        )

        consolidator = ProductionConsolidator()
        consolidator.load_bom_from_db()

        mapping_file = find_default_file(DEFAULT_MATERIALS_CANDIDATES)
        if mapping_file:
            consolidator.load_mapping_file(mapping_file)
            consolidator.load_materials_catalog(mapping_file)

        filename, rows = self.repository.get_latest_demand_for_export()

        month_dates: dict = {}
        for _, fecha_dt, cant, _, _, _ in rows:
            if float(cant or 0.0) > 0 and hasattr(fecha_dt, "year") and hasattr(fecha_dt, "month"):
                k = (fecha_dt.year, fecha_dt.month)
                month_dates.setdefault(k, set()).add(fecha_dt)

        daily_month_keys: set = set()
        if month_dates:
            mes_inicial = min(month_dates.keys())
            daily_month_keys = {mes_inicial} | {
                ym for ym in self.repository.get_meses_diarios() if ym in month_dates and ym > mes_inicial
            }
        if month_dates:
            consolidator.plan_year = min(month_dates.keys())[0]

        for prod_id, fecha_dt, cant, desc, tasa, centro in rows:
            canonical = clean_code(prod_id)
            item = consolidator.get_or_create_demand(canonical)
            item.n_parte = format_part_number(prod_id)
            item.codigo_tasa_tbar = format_part_number(tasa)
            item.descripcion = str(desc or "")
            if (fecha_dt.year, fecha_dt.month) in daily_month_keys:
                col_name = f"{fecha_dt.day}-{SPANISH_MONTHS.get(fecha_dt.month, 'mes')}"
                if col_name not in consolidator.daily_columns:
                    consolidator.daily_columns.append(col_name)
                    consolidator.custom_tentative_dates[col_name] = fecha_dt.strftime("%d.%m.%Y")
                item.daily_values[col_name] = item.daily_values.get(col_name, 0.0) + float(cant)
            elif float(cant or 0.0) > 0:
                col_name = f"{SPANISH_MONTHS.get(fecha_dt.month, 'mes').capitalize()} {fecha_dt.year}"
                if col_name not in consolidator.tentative_columns_f2:
                    consolidator.tentative_columns_f2.append(col_name)
                item.tentative_values[col_name] = item.tentative_values.get(col_name, 0.0) + float(cant)
                sec_wed = get_second_wednesday(fecha_dt.year, fecha_dt.month)
                sec_wed_str = f"{sec_wed.day:02d}.{sec_wed.month:02d}.{sec_wed.year}"
                consolidator.custom_tentative_dates[col_name] = sec_wed_str
                consolidator.custom_tentative_dates[f"{fecha_dt.year}-{fecha_dt.month:02d}"] = sec_wed_str
                consolidator.custom_tentative_dates[fecha_dt.month] = sec_wed_str
            consolidator.register_demand_por_codigo(item)

        self._agregar_despachos(consolidator, month_dates, daily_month_keys)
        return consolidator, filename, (min(month_dates.keys()) if month_dates else None)

    def _agregar_despachos(
        self,
        consolidator: ProductionConsolidator,
        month_dates: Dict[Tuple[int, int], set],
        daily_month_keys: set,
    ) -> None:
        from app.repositories.supply_repository import SPANISH_MONTHS
        from app.core.time import get_argentina_today
        from consolidate_production import clean_code, format_part_number, get_second_wednesday

        hoy = get_argentina_today()
        anio_desde, mes_desde = min(month_dates.keys()) if month_dates else (hoy.year, hoy.month)
        mensuales = self.despacho_repository.get_mensual_desde(anio_desde, mes_desde)
        if not mensuales:
            return

        diarios_por_mes: Dict[Tuple[int, int], Dict[str, Dict[date, float]]] = {}
        for (anio, mes) in {(a, m) for (_, a, m) in mensuales if (a, m) in daily_month_keys}:
            fin = date(anio + 1, 1, 1) if mes == 12 else date(anio, mes + 1, 1)
            diarios_por_mes[(anio, mes)] = self.despacho_repository.get_diario(
                None, date(anio, mes, 1), fin - timedelta(days=1), incluir_stock_seguridad=True
            )

        for (prod_id, anio, mes), cant in mensuales.items():
            if cant <= 0:
                continue
            item = consolidator.get_or_create_demand(clean_code(prod_id))
            if not item.n_parte:
                item.n_parte = format_part_number(prod_id)
                item.codigo_tasa_tbar = item.n_parte
            if (anio, mes) in daily_month_keys:
                for dia, cuota in diarios_por_mes.get((anio, mes), {}).get(prod_id, {}).items():
                    col_name = f"{dia.day}-{SPANISH_MONTHS.get(dia.month, 'mes')}"
                    if col_name not in consolidator.daily_columns:
                        consolidator.daily_columns.append(col_name)
                        consolidator.custom_tentative_dates[col_name] = dia.strftime("%d.%m.%Y")
                    item.daily_values[col_name] = item.daily_values.get(col_name, 0.0) + cuota
            else:
                col_name = f"{SPANISH_MONTHS.get(mes, 'mes').capitalize()} {anio}"
                if col_name not in consolidator.tentative_columns_f2:
                    consolidator.tentative_columns_f2.append(col_name)
                item.tentative_values[col_name] = item.tentative_values.get(col_name, 0.0) + cant
                if col_name not in consolidator.custom_tentative_dates:
                    sec_wed = get_second_wednesday(anio, mes)
                    consolidator.custom_tentative_dates[col_name] = sec_wed.strftime("%d.%m.%Y")
            consolidator.register_demand_por_codigo(item)

        agregar_piezas_sin_hijos(consolidator, {prod_id for (prod_id, _, _), cant in mensuales.items() if cant > 0})

    @staticmethod
    def _aplicar_fechas_tentativas(
        consolidator: ProductionConsolidator, fechas_tentativas: Optional[Dict[str, str]]
    ) -> None:
        for col_key, iso_val in (fechas_tentativas or {}).items():
            val_clean = str(iso_val or "").strip()
            if not val_clean:
                continue
            if "-" in val_clean and len(val_clean) >= 10:
                parts = val_clean[:10].split("-")
                if len(parts) == 3 and len(parts[0]) == 4:
                    fmt_date = f"{parts[2]}.{parts[1]}.{parts[0]}"
                else:
                    fmt_date = val_clean.replace("-", ".")
            else:
                fmt_date = val_clean.replace("/", ".")
            consolidator.custom_tentative_dates[col_key] = fmt_date

    @staticmethod
    def _aplicar_descuento_hoy(consolidator: ProductionConsolidator, descuento_hoy: Optional[float]) -> None:
        if descuento_hoy:
            consolidator.aplicar_descuento_dia(get_argentina_today(), descuento_hoy)

    @staticmethod
    def _completar_dias_sin_consumo(consolidator: ProductionConsolidator) -> None:
        from app.repositories.supply_repository import SPANISH_MONTHS

        meses = {
            (d.year, d.month)
            for d in (consolidator.resolve_date_obj(c) for c in consolidator.daily_columns)
            if d is not None
        }
        for anio, mes in meses:
            dia = date(anio, mes, 1)
            while dia.month == mes:
                col_name = f"{dia.day}-{SPANISH_MONTHS.get(mes, 'mes')}"
                if col_name not in consolidator.daily_columns:
                    consolidator.daily_columns.append(col_name)
                    consolidator.custom_tentative_dates[col_name] = dia.strftime("%d.%m.%Y")
                dia += timedelta(days=1)

    def export_excel(
        self,
        fecha_corte: Optional[date] = None,
        fechas_tentativas: Optional[Dict[str, str]] = None,
        descuento_hoy: Optional[float] = None,
    ) -> Tuple[str, str]:
        consolidator, filename = self._build_consolidator_from_db()
        self._completar_dias_sin_consumo(consolidator)
        self._aplicar_fechas_tentativas(consolidator, fechas_tentativas)
        self._aplicar_descuento_hoy(consolidator, descuento_hoy)
        if fecha_corte is not None:
            consolidator.aplicar_fecha_corte(fecha_corte)
        temp_file = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
        temp_path = temp_file.name
        temp_file.close()

        consolidator.export_excel(temp_path)
        base_name = os.path.splitext(filename)[0] if filename else "Consolidado"
        corte_sufijo = f"_desde_{fecha_corte.strftime('%Y%m%d')}" if fecha_corte else ""
        out_name = f"{base_name}_Demanda_BOM_Consumo{corte_sufijo}.xlsx"
        return temp_path, out_name

    def export_sap_txt(
        self,
        fecha_corte: Optional[date] = None,
        fechas_tentativas: Optional[Dict[str, str]] = None,
        descuento_hoy: Optional[float] = None,
    ) -> Tuple[str, str]:
        consolidator, filename = self._build_consolidator_from_db()
        self._aplicar_fechas_tentativas(consolidator, fechas_tentativas)
        self._aplicar_descuento_hoy(consolidator, descuento_hoy)

        temp_file = tempfile.NamedTemporaryFile(suffix=".txt", delete=False)
        temp_path = temp_file.name
        temp_file.close()

        consolidator.export_sap_txt(temp_path, fecha_corte=fecha_corte)
        base_name = os.path.splitext(filename)[0] if filename else "Demanda"
        corte_sufijo = f"_desde_{fecha_corte.strftime('%Y%m%d')}" if fecha_corte else ""
        out_name = f"{base_name}_SAP_PIR{corte_sufijo}.txt"
        return temp_path, out_name


def agregar_piezas_sin_hijos(consolidator: ProductionConsolidator, piezas: Set[str]) -> None:
    from consolidate_production import BomItem, clean_code, format_part_number

    con_hijos = {clean_code(b.codigo_sap_padre) for b in consolidator.bom_items}
    ya_agregadas = {clean_code(b.hijo) for b in consolidator.bom_items if clean_code(b.hijo) == clean_code(b.codigo_sap_padre)}
    for pieza in sorted(piezas):
        canonica = clean_code(pieza)
        if not canonica or canonica in con_hijos or canonica in ya_agregadas:
            continue
        codigo = format_part_number(pieza) or pieza
        consolidator.bom_items.append(
            BomItem(sector="Stock de seguridad", codigo_tasa=codigo, codigo_sap_padre=codigo, hijo=codigo, uso=1.0, clave=f"{canonica}{canonica}")
        )
        ya_agregadas.add(canonica)


def clave_despacho(d: DespachoItem) -> str:
    return f"{d.tipo}|{d.empresa_destino}|{d.id_producto}"


def etiqueta_dia(d: date) -> str:
    return f"{d.day}-{SPANISH_MONTHS.get(d.month, 'mes')}"


def etiqueta_mes(anio: int, mes: int) -> str:
    return f"{SPANISH_MONTHS.get(mes, 'mes').capitalize()} {anio}"


def meses_diarios_resumen(resumen: SupplySummaryOut, mes_firme: Tuple[int, int]) -> Set[Tuple[int, int]]:
    meses = {mes_firme}
    for iso in resumen.columnas_fechas_map.values():
        f = date.fromisoformat(iso)
        meses.add((f.year, f.month))
    return meses


def sumar_despachos_resumen(
    resumen: SupplySummaryOut,
    despachos: List[DespachoItem],
    meses_diarios: Set[Tuple[int, int]],
    repartidos: Dict[str, Dict[date, float]],
) -> SupplySummaryOut:
    filas: Dict[str, DemandRowOut] = {}
    fechas_dia: Dict[str, date] = {
        etiqueta: date.fromisoformat(iso) for etiqueta, iso in resumen.columnas_fechas_map.items()
    }
    meses_tent: Dict[str, Tuple[int, int]] = {}
    for col in resumen.columnas_tentativas:
        partes = col.split()
        num = next((n for n, abrev in SPANISH_MONTHS.items() if abrev.capitalize() == partes[0]), None) if len(partes) == 2 else None
        if num is not None and partes[1].isdigit():
            meses_tent[col] = (int(partes[1]), num)

    for d in despachos:
        clave = clave_despacho(d)
        fila = filas.get(clave)
        if fila is None:
            es_seguridad = d.tipo == "stock_seguridad"
            fila = DemandRowOut(
                id=f"{d.tipo}-{len(filas) + 1}",
                part_number=d.id_producto,
                tasa_code=d.id_producto,
                description="Stock de seguridad" if es_seguridad else f"Despacho · {d.empresa_destino}",
                dock="—",
                box_type="—",
                status=d.tipo,
            )
            filas[clave] = fila
        if (d.anio, d.mes) in meses_diarios:
            for dia, cuota in repartidos.get(clave, {}).items():
                if (dia.year, dia.month) != (d.anio, d.mes):
                    continue
                etiqueta = etiqueta_dia(dia)
                fechas_dia.setdefault(etiqueta, dia)
                fila.daily_values[etiqueta] = round(fila.daily_values.get(etiqueta, 0.0) + cuota, 4)
        else:
            etiqueta = etiqueta_mes(d.anio, d.mes)
            meses_tent.setdefault(etiqueta, (d.anio, d.mes))
            fila.tentative_values[etiqueta] = fila.tentative_values.get(etiqueta, 0.0) + d.cantidad

    extras: List[DemandRowOut] = []
    for fila in filas.values():
        fila.daily_values = {k: round(v, 2) for k, v in fila.daily_values.items()}
        fila.tentative_total = round(sum(fila.tentative_values.values()), 2)
        fila.total = round(sum(fila.daily_values.values()) + fila.tentative_total, 2)
        if fila.total > 0:
            extras.append(fila)
    if not extras:
        return resumen

    por_producto: Dict[str, List[DemandRowOut]] = {}
    for fila in extras:
        por_producto.setdefault(fila.part_number, []).append(fila)
    items: List[DemandRowOut] = []
    for it in resumen.items:
        items.append(it)
        items.extend(por_producto.pop(it.part_number, []))
    for resto in por_producto.values():
        items.extend(resto)

    orden_dias = sorted(fechas_dia, key=lambda e: fechas_dia[e])
    return resumen.model_copy(update={
        "items": items,
        "total_demanda": resumen.total_demanda + sum(f.total for f in extras),
        "columnas_diarias": orden_dias,
        "columnas_fechas_map": {e: fechas_dia[e].isoformat() for e in orden_dias},
        "columnas_tentativas": sorted(
            list(dict.fromkeys(resumen.columnas_tentativas + list(meses_tent))),
            key=lambda e: meses_tent.get(e, (9999, 12)),
        ),
    })
