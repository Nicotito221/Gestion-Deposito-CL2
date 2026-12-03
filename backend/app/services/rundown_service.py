from datetime import date, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple
from fastapi import HTTPException, status

from app.repositories.despacho_repository import DespachoRepository
from app.repositories.rundown_repository import RundownRepository
from app.schemas.rundown import ProveedorAdminItem
from app.schemas.rundown import (
    RundownDayCell,
    RundownMaterialGrid,
    RundownSupplierReport,
    RundownTransitoCreate,
    RundownTransitoOut,
    RundownSeccionItem,
    RundownSeccionCreate,
    RundownProveedorItem,
    RundownProveedorCreate,
    RundownProveedorUpdate,
    RundownIngresoDiaUpdate,
    RundownConsumoDiaUpdate,
    RundownStockAjusteUpdate,
    RundownPeriodoItem,
    RundownCalendarioDia,
    RundownCalendarioMesOut,
    RundownCalendarioDiaUpdate,
    RundownCalendarioMesSave,
    MaterialCatalogoItem,
    RundownParametroMaterialCreate,
    RundownParametroMaterialItem,
    RundownLoteMaterialUpdate,
    RundownPeriodoProyeccionItem,
    RundownPeriodoProyeccionCreate,
    PlanSemanalPreviewOut,
    PlanSemanalDiaHeader,
    PlanSemanalFila,
    PlanSemanalConfirmRequest,
    PlanSemanalConfirmOut,
)
from app.services.plan_semanal_parser import parse_plan_semanal_excel
from app.core.errors import error_interno
from app.core.time import get_argentina_today

DIAS_ESP = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]


class RundownService:
    def __init__(
        self,
        repository: Optional[RundownRepository] = None,
        despacho_repository: Optional[DespachoRepository] = None,
    ) -> None:
        self._repo = repository or RundownRepository()
        self._despacho_repo = despacho_repository or DespachoRepository()

    @staticmethod
    def _a_periodos(meses_raw: List[Dict[str, object]]) -> List[RundownPeriodoItem]:
        return [
            RundownPeriodoItem(
                periodo=str(m["periodo"]),
                anio=int(m["anio"]),
                mes=int(m["mes"]),
                label=str(m["label"]),
                es_firme=bool(m["es_firme"]),
                es_finalizado=bool(m.get("es_finalizado", False)),
                es_proyectado_manual=bool(m.get("es_proyectado_manual", False)),
                periodo_copia=m.get("periodo_copia"),
                total_volumen=float(m.get("total_volumen", 0.0)),
                tiene_detalle_diario=bool(m.get("tiene_detalle_diario", False)),
            )
            for m in meses_raw
        ]

    def get_meses_disponibles(self) -> List[RundownPeriodoItem]:
        return self._a_periodos(self._repo.get_meses_disponibles())

    def get_supplier_rundown(
        self,
        identifier: str,
        fecha_desde: Optional[date] = None,
        fecha_hasta: Optional[date] = None,
        alcance: str = "total",
        periodo: Optional[str] = None,
        id_seccion: Optional[int] = None,
    ) -> RundownSupplierReport:
        is_multi_prov = str(identifier).upper() in ["TODOS", "ALL"]
        if is_multi_prov:
            secciones_raw = self._repo.get_secciones_con_proveedores()
            if id_seccion:
                target_sec = next((s for s in secciones_raw if s["id_seccion"] == id_seccion), None)
                prov_list = target_sec["proveedores"] if target_sec else []
            else:
                prov_list = list({p["id_proveedor"]: p for s in secciones_raw for p in s["proveedores"]}.values())

            prov_ids = [p["id_proveedor"] for p in prov_list]
            prov_map = {p["id_proveedor"]: p for p in prov_list}
            parametros = []
            for pid in prov_ids:
                parametros.extend(self._repo.get_parametros_proveedor(pid))
            if id_seccion:
                parametros = [p for p in parametros if p.get("id_seccion_efectiva") == id_seccion]

            proveedor_nombre = "Todos los Proveedores"
            proveedor_codigo = "TODOS"
            proveedor_id = 0
            default_rojo = 5.0
            default_amarillo = 15.0
        else:
            proveedor = self._repo.get_proveedor(identifier)
            if not proveedor:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Proveedor '{identifier}' no encontrado en el sistema",
                )

            parametros = self._repo.get_parametros_proveedor(proveedor["id_proveedor"])
            if not parametros:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"No se encontraron parámetros de rundown configurados para {proveedor['nombre']}",
                )

            if id_seccion:
                parametros = [p for p in parametros if p.get("id_seccion_efectiva") == id_seccion]

            prov_ids = [proveedor["id_proveedor"]]
            prov_map = {proveedor["id_proveedor"]: proveedor}
            proveedor_nombre = proveedor["nombre"]
            proveedor_codigo = proveedor["codigo_proveedor"]
            proveedor_id = proveedor["id_proveedor"]
            default_rojo = float(proveedor.get("dias_alerta_rojo") if proveedor.get("dias_alerta_rojo") is not None else 5.0)
            default_amarillo = float(proveedor.get("dias_alerta_amarillo") if proveedor.get("dias_alerta_amarillo") is not None else 15.0)

        all_products = sorted(
            list(
                {
                    prod["id_producto"]
                    for param in parametros
                    for prod in param.get("productos", [])
                }
            )
        )

        meses_raw = self._repo.get_meses_disponibles()
        meses_disponibles = self._a_periodos(meses_raw)

        if periodo:
            target_periodo = periodo
        elif fecha_desde:
            target_periodo = f"{fecha_desde.year:04d}-{fecha_desde.month:02d}"
        else:
            firme_p = next((m["periodo"] for m in meses_raw if m.get("es_firme")), None)
            target_periodo = firme_p or (meses_raw[0]["periodo"] if meses_raw else get_argentina_today().strftime("%Y-%m"))

        anio, mes = [int(x) for x in target_periodo.split("-")]
        mes_info = next((m for m in meses_raw if m["periodo"] == target_periodo), None)
        es_mes_firme = mes_info["es_firme"] if mes_info else ((anio, mes) == (get_argentina_today().year, get_argentina_today().month))
        es_mes_finalizado = bool(mes_info.get("es_finalizado", False)) if mes_info else False

        d_start = date(anio, mes, 1)
        d_next = date(anio + 1, 1, 1) if mes == 12 else date(anio, mes + 1, 1)
        d_end = d_next - timedelta(days=1)

        dates_timeline: List[date] = []
        curr = d_start
        while curr <= d_end:
            dates_timeline.append(curr)
            curr += timedelta(days=1)

        overrides = self._repo.get_calendario_overrides(d_start, d_end)
        dias_laborales = [
            d for d in dates_timeline
            if (overrides[d][0] if d in overrides else d.weekday() < 5)
        ]
        cant_laborales = len(dias_laborales)

        raw_prod_map = self._repo.get_produccion_planificada(all_products, d_start, d_end)
        prod_map = {p: {} for p in all_products}

        dias_con_prod = [
            d for d in dias_laborales
            if sum(raw_prod_map.get(p, {}).get(d, 0.0) for p in all_products) > 0
        ]

        if es_mes_firme or es_mes_finalizado:
            avg_per_prod = {}
            if dias_con_prod:
                for p in all_products:
                    tot_prod = sum(raw_prod_map.get(p, {}).get(d, 0.0) for d in dias_con_prod)
                    avg_per_prod[p] = round(tot_prod / len(dias_con_prod), 2)
            else:
                monthly_vols = self._repo.get_produccion_mensual_productos(all_products, anio, mes)
                for p in all_products:
                    tot_prod = monthly_vols.get(p, 0.0)
                    avg_per_prod[p] = round(tot_prod / cant_laborales, 2) if cant_laborales > 0 else 0.0

            for d in dates_timeline:
                if d in dias_laborales:
                    if d in dias_con_prod:
                        for p in all_products:
                            prod_map[p][d] = raw_prod_map.get(p, {}).get(d, 0.0)
                    else:
                        for p in all_products:
                            prod_map[p][d] = avg_per_prod.get(p, 0.0)
                else:
                    for p in all_products:
                        prod_map[p][d] = 0.0
        else:
            monthly_vols = self._repo.get_produccion_mensual_productos(all_products, anio, mes)
            prod_map = {}
            for p in all_products:
                tot_p = monthly_vols.get(p, 0.0)
                daily_p = round(tot_p / cant_laborales, 2) if cant_laborales > 0 else 0.0
                prod_map[p] = {d: (daily_p if d in dias_laborales else 0.0) for d in dates_timeline}

        despachos_map = self._despacho_repo.get_diario(all_products, d_start, d_end)
        for p, por_dia in despachos_map.items():
            destino = prod_map.setdefault(p, {})
            for d, cant in por_dia.items():
                destino[d] = destino.get(d, 0.0) + cant

        transitos = self._repo.get_transitos(prov_ids, d_start, d_end)
        ajustes_map = self._repo.get_stock_ajustes(prov_ids, d_start, d_end)
        consumos_manuales_map = self._repo.get_consumos_manuales(
            list({p["id_material"] for p in parametros}), d_start, d_end
        )
        pedidos_planta_map = (
            self._repo.get_entregas_pedidos_planta(prov_ids, d_start, d_end)
            if alcance == "planta"
            else {}
        )

        transito_map: Dict[Tuple[str, date, str], float] = {}
        transito_meta_map: Dict[Tuple[str, date, str], Dict[str, Any]] = {}
        envios_planta_map: Dict[Tuple[str, date], float] = {}
        envios_planta_meta: Dict[Tuple[str, date], Dict[str, Any]] = {}
        for t in transitos:
            t_date = date.fromisoformat(t.fecha_eta)
            if t.destino == "planta":
                key_envio = (t.id_material, t_date)
                envios_planta_map[key_envio] = envios_planta_map.get(key_envio, 0.0) + t.cantidad
                envios_planta_meta.setdefault(
                    key_envio,
                    {"po_numero": t.po_numero, "factura_numero": t.factura_numero, "observacion": t.observacion, "estado": t.estado},
                )
                continue
            key = (t.id_material, t_date, t.tipo_via)
            transito_map[key] = transito_map.get(key, 0.0) + t.cantidad
            if key not in transito_meta_map:
                transito_meta_map[key] = {
                    "po_numero": t.po_numero,
                    "factura_numero": t.factura_numero,
                    "observacion": t.observacion,
                    "estado": t.estado,
                }
            else:
                if t.po_numero and not transito_meta_map[key]["po_numero"]:
                    transito_meta_map[key]["po_numero"] = t.po_numero
                if t.factura_numero and not transito_meta_map[key]["factura_numero"]:
                    transito_meta_map[key]["factura_numero"] = t.factura_numero
                if t.observacion and not transito_meta_map[key]["observacion"]:
                    transito_meta_map[key]["observacion"] = t.observacion
                if t.estado == "confirmado":
                    transito_meta_map[key]["estado"] = "confirmado"

        columnas_fechas = [d.strftime("%Y-%m-%d") for d in dates_timeline]
        material_grids: List[RundownMaterialGrid] = []
        cache_arrastre: Dict[Tuple[Any, ...], Any] = {}

        for param in parametros:
            p_info = prov_map.get(param["id_proveedor"], {})
            dias_rojo = float(p_info.get("dias_alerta_rojo", default_rojo))
            dias_amarillo = float(p_info.get("dias_alerta_amarillo", default_amarillo))
            es_dep_en_planta = bool(p_info.get("deposito_en_planta", False))
            stock_cl2 = 0.0 if es_dep_en_planta else float(param.get("stock_cl2", 0.0))

            s_planta = float(round(self._compute_carryover_stock(param, all_products, d_start, "planta", meses_raw, cache_arrastre)))
            s_total = float(round(self._compute_carryover_stock(param, all_products, d_start, "total", meses_raw, cache_arrastre)))
            if es_dep_en_planta:
                s_total = s_planta
            s_inicial_periodo = s_planta if alcance == "planta" else s_total

            stock_corriente_planta = s_planta
            stock_corriente_total = s_total
            cells: List[RundownDayCell] = []
            total_uso = 0.0
            total_ingresos = 0.0

            for d in dates_timeline:
                planta_key = (param["id_parametro"], d, "planta")
                total_key = (param["id_parametro"], d, "total")

                manual_key = (param["id_material"], d)
                if manual_key in consumos_manuales_map:
                    tiene_consumo_manual = True
                    veh_prod = round(consumos_manuales_map[manual_key], 2)
                    uso = veh_prod
                else:
                    tiene_consumo_manual = False
                    veh_prod = sum(
                        prod_map.get(p["id_producto"], {}).get(d, 0.0) * p["factor_uso"]
                        for p in param["productos"]
                    )
                    uso = round(
                        veh_prod
                        * param["factor_conversion"]
                        * (1.0 + param["scrap_porcentaje"]),
                        2,
                    )

                ped_info = pedidos_planta_map.get((param["id_material"], d))
                entregas_planta = ped_info["cantidad"] if ped_info else 0.0
                envio_planificado = (
                    envios_planta_map.get((param["id_material"], d), 0.0)
                    if alcance == "planta" and not ped_info and not es_dep_en_planta
                    else 0.0
                )
                entregas_planta += envio_planificado

                maritimo = transito_map.get((param["id_material"], d, "Maritimo"), 0.0)
                aereo = transito_map.get((param["id_material"], d, "Aereo"), 0.0)
                local_ext = transito_map.get((param["id_material"], d, "Local"), 0.0)
                scrap = transito_map.get((param["id_material"], d, "AjusteScrap"), 0.0)
                arribos_externos = maritimo + aereo + local_ext

                stk_teorico_planta = float(round(stock_corriente_planta - uso + entregas_planta))
                stk_teorico_total = float(round(stock_corriente_total - uso + arribos_externos - scrap))

                tiene_ajuste_pl = planta_key in ajustes_map
                tiene_ajuste_tot = total_key in ajustes_map

                if tiene_ajuste_pl:
                    stock_corriente_planta = float(round(ajustes_map[planta_key]))
                else:
                    stock_corriente_planta = stk_teorico_planta

                if es_dep_en_planta:
                    stock_corriente_total = stock_corriente_planta
                    stock_dia_cl2 = 0.0
                    tiene_ajuste = tiene_ajuste_pl or tiene_ajuste_tot
                    desvio = float(round(stock_corriente_planta - stk_teorico_planta)) if tiene_ajuste else 0.0
                else:
                    if tiene_ajuste_tot:
                        stock_corriente_total = float(round(ajustes_map[total_key]))
                    elif tiene_ajuste_pl:
                        cl2_previo = max(0.0, stk_teorico_total - stk_teorico_planta)
                        stock_corriente_total = float(round(stock_corriente_planta + cl2_previo))
                    else:
                        stock_corriente_total = stk_teorico_total

                    stock_dia_cl2 = max(0.0, stock_corriente_total - stock_corriente_planta)

                    if alcance == "planta":
                        tiene_ajuste = tiene_ajuste_pl
                        desvio = float(round(stock_corriente_planta - stk_teorico_planta)) if tiene_ajuste else 0.0
                    else:
                        tiene_ajuste = tiene_ajuste_tot or tiene_ajuste_pl
                        desvio = float(round(stock_corriente_total - stk_teorico_total)) if tiene_ajuste else 0.0

                stock_corriente = stock_corriente_planta if alcance == "planta" else stock_corriente_total

                if uso > 0:
                    dias_cobertura = round(stock_corriente / uso, 2)
                elif stock_corriente > 0:
                    if cells:
                        dias_cobertura = cells[-1].dias_cobertura
                    else:
                        primer_uso = next(
                            (
                                round(
                                    sum(prod_map.get(p["id_producto"], {}).get(dt, 0.0) * p["factor_uso"] for p in param["productos"])
                                    * param["factor_conversion"]
                                    * (1.0 + param["scrap_porcentaje"]),
                                    2,
                                )
                                for dt in dates_timeline
                                if sum(prod_map.get(p["id_producto"], {}).get(dt, 0.0) * p["factor_uso"] for p in param["productos"]) > 0
                            ),
                            0.0,
                        )
                        dias_cobertura = round(stock_corriente / primer_uso, 2) if primer_uso > 0 else 0.0
                else:
                    dias_cobertura = 0.0

                alerta_quiebre = dias_cobertura < dias_rojo or stock_corriente <= 0

                m_meta = transito_meta_map.get((param["id_material"], d, "Maritimo"), {})
                a_meta = transito_meta_map.get((param["id_material"], d, "Aereo"), {})
                l_meta = transito_meta_map.get((param["id_material"], d, "Local"), {})

                if alcance == "planta" and not es_dep_en_planta and envio_planificado > 0:
                    envio_meta = envios_planta_meta.get((param["id_material"], d), {})
                    local_po = envio_meta.get("po_numero")
                    local_factura = envio_meta.get("factura_numero")
                    local_obs = envio_meta.get("observacion")
                    local_estado = envio_meta.get("estado")
                    maritimo_mostrar = 0.0
                    aereo_mostrar = 0.0
                    local_mostrar = entregas_planta
                elif alcance == "planta" and not es_dep_en_planta:
                    local_po = f"Ped #{ped_info['id_pedido']}" if (ped_info and ped_info.get("id_pedido")) else None
                    local_factura = ped_info.get("id_remito") if ped_info else None
                    local_obs = f"Remito {ped_info['id_remito']}" if (ped_info and ped_info.get("id_remito")) else None
                    local_estado = "confirmado" if entregas_planta > 0 else None
                    maritimo_mostrar = 0.0
                    aereo_mostrar = 0.0
                    local_mostrar = entregas_planta
                else:
                    local_po = l_meta.get("po_numero")
                    local_factura = l_meta.get("factura_numero")
                    local_obs = l_meta.get("observacion")
                    local_estado = l_meta.get("estado")
                    maritimo_mostrar = maritimo
                    aereo_mostrar = aereo
                    local_mostrar = local_ext
                    if alcance == "planta" and ped_info:
                        local_mostrar += ped_info["cantidad"]

                ingresos_dia = local_mostrar if (alcance == "planta" and not es_dep_en_planta) else (maritimo + aereo + local_ext)

                cells.append(
                    RundownDayCell(
                        fecha=d.strftime("%Y-%m-%d"),
                        dia_nombre=f"{d.strftime('%d/%m')} {DIAS_ESP[d.weekday()]}",
                        produccion_vehiculos=round(veh_prod, 2) if tiene_consumo_manual else round(veh_prod, 1),
                        uso=uso,
                        tiene_consumo_manual=tiene_consumo_manual,
                        plan_maritimo=maritimo_mostrar,
                        maritimo_po=m_meta.get("po_numero"),
                        maritimo_factura=m_meta.get("factura_numero"),
                        maritimo_obs=m_meta.get("observacion"),
                        maritimo_estado=m_meta.get("estado"),
                        pedidos_aereos=aereo_mostrar,
                        aereo_po=a_meta.get("po_numero"),
                        aereo_factura=a_meta.get("factura_numero"),
                        aereo_obs=a_meta.get("observacion"),
                        aereo_estado=a_meta.get("estado"),
                        entregas_locales=local_mostrar,
                        local_po=local_po,
                        local_factura=local_factura,
                        local_obs=local_obs,
                        local_estado=local_estado,
                        ajuste_scrap=scrap,
                        stock_final=stock_corriente,
                        stock_planta=float(round(stock_corriente_planta)),
                        stock_cl2=float(round(stock_dia_cl2)),
                        dias_cobertura=dias_cobertura,
                        alerta_quiebre=alerta_quiebre,
                        tiene_ajuste=tiene_ajuste,
                        desvio_ajuste=desvio,
                    )
                )

                total_uso += uso
                total_ingresos += ingresos_dia

            material_grids.append(
                RundownMaterialGrid(
                    id_parametro=param["id_parametro"],
                    id_material=param["id_material"],
                    descripcion=param["descripcion"],
                    categoria_cabina=param["categoria_cabina"],
                    unidad=param["unidad"],
                    lote_mts=param["lote_mts"],
                    tipo_empaque=param.get("tipo_empaque", "pallet"),
                    scrap_porcentaje=param["scrap_porcentaje"],
                    stock_inicial=s_inicial_periodo,
                    stock_inicial_planta=s_planta,
                    stock_inicial_total=s_total,
                    stock_cl2_actual=stock_cl2,
                    dias=cells,
                    total_uso=round(total_uso, 2),
                    total_ingresos=round(total_ingresos, 2),
                    id_proveedor=param["id_proveedor"],
                    nombre_proveedor=p_info.get("nombre"),
                )
            )

        return RundownSupplierReport(
            id_proveedor=proveedor_id,
            codigo_proveedor=proveedor_codigo,
            nombre_proveedor=proveedor_nombre,
            fecha_desde=d_start.strftime("%Y-%m-%d"),
            fecha_hasta=d_end.strftime("%Y-%m-%d"),
            alcance=alcance,
            periodo_actual=target_periodo,
            es_mes_firme=es_mes_firme,
            dias_laborales_mes=cant_laborales,
            meses_disponibles=meses_disponibles,
            columnas_fechas=columnas_fechas,
            materiales=material_grids,
            dias_alerta_rojo=default_rojo,
            dias_alerta_amarillo=default_amarillo,
            deposito_en_planta=bool(proveedor.get("deposito_en_planta", False)) if not is_multi_prov else False,
            doh_sugerido_planta=float(proveedor.get("doh_sugerido_planta", 1.0)) if not is_multi_prov else 1.0,
        )

    def _resolver_destino(self, id_proveedor: int, destino: str) -> str:
        if destino == "planta" and self._repo.es_deposito_en_planta(id_proveedor):
            return "total"
        return destino

    def add_transito(self, data: RundownTransitoCreate) -> int:
        destino = self._resolver_destino(data.id_proveedor, data.destino)
        cambios: Dict[str, Any] = {"destino": destino}
        if destino == "planta":
            cambios["tipo_via"] = "Local"
        return self._repo.create_transito(data.model_copy(update=cambios))

    def delete_transito(self, id_transito: int) -> bool:
        deleted = self._repo.delete_transito(id_transito)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Tránsito ID {id_transito} no encontrado",
            )
        return True

    def update_stock_inicial(self, id_parametro: int, stock_inicial: float, tipo_stock: str = "total") -> bool:
        updated = self._repo.update_stock_inicial(id_parametro, stock_inicial, tipo_stock)
        if not updated:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Parámetro ID {id_parametro} no encontrado",
            )
        return True

    def upsert_stock_ajuste(self, data: RundownStockAjusteUpdate) -> bool:
        return self._repo.upsert_stock_ajuste(
            id_parametro=data.id_parametro,
            id_proveedor=data.id_proveedor,
            id_material=data.id_material,
            fecha=data.fecha,
            tipo_stock=data.tipo_stock,
            stock_ajustado=data.stock_ajustado,
            stock_planta=data.stock_planta,
            stock_cl2=data.stock_cl2,
            observacion=data.observacion,
        )

    def delete_stock_ajuste(self, id_parametro: int, fecha: date, tipo_stock: str = "total") -> bool:
        return self._repo.delete_stock_ajuste(id_parametro, fecha, tipo_stock)

    def update_scrap_porcentaje(self, id_parametro: int, scrap_porcentaje: float) -> bool:
        if scrap_porcentaje < 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="El porcentaje de scrap no puede ser negativo",
            )
        updated = self._repo.update_scrap_porcentaje(id_parametro, scrap_porcentaje)
        if not updated:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Parámetro ID {id_parametro} no encontrado",
            )
        return True

    def upsert_ingreso_dia(self, data: RundownIngresoDiaUpdate) -> bool:
        destino = self._resolver_destino(data.id_proveedor, data.destino)
        return self._repo.upsert_ingreso_dia(
            id_proveedor=data.id_proveedor,
            id_material=data.id_material,
            fecha_eta=data.fecha_eta,
            tipo_via="Local" if destino == "planta" else data.tipo_via,
            cantidad=data.cantidad,
            po_numero=data.po_numero,
            factura_numero=data.factura_numero,
            observacion=data.observacion,
            fecha_origen=data.fecha_origen,
            estado=data.estado,
            destino=destino,
        )

    def upsert_consumo_dia(self, data: RundownConsumoDiaUpdate, id_usuario: Optional[int] = None) -> bool:
        return self._repo.upsert_consumo_diario_manual(
            id_material=data.id_material,
            fecha=data.fecha,
            cantidad=data.cantidad,
            id_usuario=id_usuario,
        )

    def get_secciones(self) -> List[RundownSeccionItem]:
        raw_list = self._repo.get_secciones_con_proveedores()
        result: List[RundownSeccionItem] = []
        for s in raw_list:
            provs = [
                RundownProveedorItem(
                    id_proveedor=p["id_proveedor"],
                    codigo_proveedor=p["codigo_proveedor"],
                    nombre=p["nombre"],
                    id_seccion=p["id_seccion"],
                    activo=p["activo"],
                    tiene_parametros=p["tiene_parametros"],
                    dias_alerta_rojo=float(p.get("dias_alerta_rojo") or 5.0),
                    dias_alerta_amarillo=float(p.get("dias_alerta_amarillo") or 15.0),
                    deposito_en_planta=bool(p.get("deposito_en_planta", False)),
                    doh_sugerido_planta=float(p.get("doh_sugerido_planta", 1.0)),
                )
                for p in s["proveedores"]
            ]
            result.append(
                RundownSeccionItem(
                    id_seccion=s["id_seccion"],
                    codigo=s["codigo"],
                    nombre=s["nombre"],
                    descripcion=s["descripcion"],
                    orden=s["orden"],
                    activo=s["activo"],
                    proveedores=provs,
                )
            )
        return result

    def create_seccion(self, data: RundownSeccionCreate) -> int:
        return self._repo.create_seccion(
            codigo=data.codigo,
            nombre=data.nombre,
            descripcion=data.descripcion,
            orden=data.orden,
        )

    def create_proveedor(self, data: RundownProveedorCreate) -> int:
        return self._repo.create_proveedor(
            codigo_proveedor=data.codigo_proveedor,
            nombre=data.nombre,
            id_seccion=data.id_seccion,
            pais=data.pais,
            deposito_en_planta=data.deposito_en_planta,
            doh_sugerido_planta=data.doh_sugerido_planta if data.doh_sugerido_planta is not None else 1.0,
            dias_alerta_rojo=data.dias_alerta_rojo if data.dias_alerta_rojo is not None else 5.0,
            dias_alerta_amarillo=data.dias_alerta_amarillo if data.dias_alerta_amarillo is not None else 15.0,
            secciones=data.secciones,
        )

    def list_proveedores_admin(self) -> List[ProveedorAdminItem]:
        return [ProveedorAdminItem(**p) for p in self._repo.list_proveedores_admin()]

    def update_proveedor(self, id_proveedor: int, data: RundownProveedorUpdate) -> bool:
        updated = self._repo.update_proveedor(
            id_proveedor=id_proveedor,
            nombre=data.nombre,
            id_seccion=data.id_seccion,
            activo=data.activo,
            dias_alerta_rojo=data.dias_alerta_rojo,
            dias_alerta_amarillo=data.dias_alerta_amarillo,
            deposito_en_planta=data.deposito_en_planta,
            doh_sugerido_planta=data.doh_sugerido_planta,
            pais=data.pais,
            secciones=data.secciones,
        )
        if not updated:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Proveedor ID {id_proveedor} no encontrado",
            )
        return True

    def search_materiales_catalogo(self, query: str) -> List[MaterialCatalogoItem]:
        rows = self._repo.search_materiales_catalogo(query, limit=40)
        return [
            MaterialCatalogoItem(
                id_material=r["id_material"],
                nombre=r["nombre"],
                unidad=r["unidad"],
                categoria=r["categoria"],
                tipo_empaque=r.get("tipo_empaque", "unidad"),
                tamanio_lote=r.get("tamanio_lote", 1.0),
                bultos_por_pallet=r.get("bultos_por_pallet"),
                unidad_por_bulto=r.get("unidad_por_bulto"),
                id_proveedor=r.get("id_proveedor"),
                proveedor_nombre=r.get("proveedor_nombre"),
                stock_planta=r.get("stock_planta", 0.0),
                stock_cl2=r.get("stock_cl2", 0.0),
                stock_total=r.get("stock_total", 0.0),
                deposito_en_planta=r.get("deposito_en_planta", False),
            )
            for r in rows
        ]

    def get_material_catalogo(self, id_material: str) -> Optional[MaterialCatalogoItem]:
        r = self._repo.get_material_catalogo(id_material)
        if not r:
            return None
        return MaterialCatalogoItem(
            id_material=r["id_material"],
            nombre=r["nombre"],
            unidad=r["unidad"],
            categoria=r["categoria"],
            tipo_empaque=r.get("tipo_empaque", "unidad"),
            tamanio_lote=r.get("tamanio_lote", 1.0),
            bultos_por_pallet=r.get("bultos_por_pallet"),
            unidad_por_bulto=r.get("unidad_por_bulto"),
            id_proveedor=r.get("id_proveedor"),
            proveedor_nombre=r.get("proveedor_nombre"),
            stock_planta=r.get("stock_planta", 0.0),
            stock_cl2=r.get("stock_cl2", 0.0),
            stock_total=r.get("stock_total", 0.0),
            deposito_en_planta=r.get("deposito_en_planta", False),
        )

    def get_materiales_proveedor(
        self, id_proveedor: int
    ) -> List[RundownParametroMaterialItem]:
        rows = self._repo.get_parametros_material_proveedor(id_proveedor)
        return [
            RundownParametroMaterialItem(
                id_parametro=r["id_parametro"],
                id_proveedor=r["id_proveedor"],
                id_material=r["id_material"],
                descripcion=r["descripcion"],
                unidad=r["unidad"],
                lote_mts=r["lote_mts"],
                tipo_empaque=r.get("tipo_empaque", "pallet"),
                scrap_porcentaje=r["scrap_porcentaje"],
                factor_conversion=r["factor_conversion"],
                categoria_cabina=r["categoria_cabina"],
                stock_inicial_planta=r["stock_inicial_planta"],
                stock_inicial_total=r["stock_inicial_total"],
                doh_sugerido_planta=r.get("doh_sugerido_planta"),
                cant_productos=r["cant_productos"],
                activo=r["activo"],
                id_seccion=r.get("id_seccion"),
                id_seccion_efectiva=r.get("id_seccion_efectiva"),
            )
            for r in rows
        ]

    def set_linea_material(self, id_proveedor: int, id_parametro: int, id_seccion: Optional[int]) -> None:
        try:
            actualizado = self._repo.set_linea_material(id_proveedor, id_parametro, id_seccion)
        except ValueError as err:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(err))
        if not actualizado:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Parámetro de material ID {id_parametro} no encontrado",
            )

    def update_lote_material(self, data: RundownLoteMaterialUpdate) -> None:
        self._repo.update_lote_material(
            id_parametro=data.id_parametro,
            lote_mts=data.lote_mts,
            tipo_empaque=data.tipo_empaque,
            id_material=data.id_material,
        )

    def add_material_proveedor(
        self, id_proveedor: int, data: RundownParametroMaterialCreate
    ) -> int:
        try:
            param_id = self._repo.create_or_update_parametro_material(
                id_proveedor=id_proveedor,
                data=data.model_dump(),
            )
        except ValueError as err:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(err))
        self._repo.auto_link_bom_productos(param_id, data.id_material)
        return param_id

    def delete_material_proveedor(self, id_parametro: int) -> bool:
        deleted = self._repo.delete_parametro_material(id_parametro)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Parámetro de material ID {id_parametro} no encontrado",
            )
        return True

    def get_calendario_mes(self, anio: int, mes: int) -> RundownCalendarioMesOut:
        MESES_NOMBRES = (
            "", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
            "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"
        )
        d_start = date(anio, mes, 1)
        d_next = date(anio + 1, 1, 1) if mes == 12 else date(anio, mes + 1, 1)
        d_end = d_next - timedelta(days=1)

        overrides = self._repo.get_calendario_overrides(d_start, d_end)
        meses_disp = self._repo.get_meses_disponibles()
        mes_info = next((m for m in meses_disp if m["anio"] == anio and m["mes"] == mes), None)
        es_firme = mes_info["es_firme"] if mes_info else ((anio, mes) == (get_argentina_today().year, get_argentina_today().month))
        volumen_total = mes_info["total_volumen"] if mes_info else 0.0

        dias: List[RundownCalendarioDia] = []
        curr = d_start
        dias_laborales_count = 0
        while curr <= d_end:
            if curr in overrides:
                es_lab, obs = overrides[curr]
            else:
                es_lab = (curr.weekday() < 5)
                obs = None

            if es_lab:
                dias_laborales_count += 1

            dias.append(
                RundownCalendarioDia(
                    fecha=curr.strftime("%Y-%m-%d"),
                    dia=curr.day,
                    dia_semana=curr.weekday(),
                    dia_nombre=f"{curr.strftime('%d/%m')} {DIAS_ESP[curr.weekday()]}",
                    es_laboral=es_lab,
                    observacion=obs,
                )
            )
            curr += timedelta(days=1)

        promedio_diario = round(volumen_total / dias_laborales_count, 1) if dias_laborales_count > 0 else 0.0

        return RundownCalendarioMesOut(
            anio=anio,
            mes=mes,
            mes_nombre=f"{MESES_NOMBRES[mes]} {anio}",
            es_mes_firme=es_firme,
            dias_laborales_count=dias_laborales_count,
            volumen_total_planificado=volumen_total,
            promedio_diario_estimado=promedio_diario,
            dias=dias,
        )

    def save_calendario_mes(self, data: RundownCalendarioMesSave) -> bool:
        tuplas = [
            (date.fromisoformat(d.fecha), d.es_laboral, d.observacion, getattr(d, "factor", 1.0) or 1.0)
            for d in data.dias
        ]
        return self._repo.save_calendario_dias_con_suministro(data.anio, data.mes, tuplas)

    def get_periodos_proyeccion(self) -> List[RundownPeriodoProyeccionItem]:
        MESES_NOMBRES = (
            "", "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
            "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"
        )
        rows = self._repo.get_periodos_proyeccion()
        meses_disp = self._repo.get_meses_disponibles()
        official_set = {(m["anio"], m["mes"]) for m in meses_disp if not m.get("es_proyectado_manual")}

        result = []
        for r in rows:
            anio = r["anio"]
            mes = r["mes"]
            nom = MESES_NOMBRES[mes] if 1 <= mes <= 12 else str(mes)
            c_part = r["periodo_copia"].split("-")
            c_nom = MESES_NOMBRES[int(c_part[1])] if len(c_part) == 2 and 1 <= int(c_part[1]) <= 12 else r["periodo_copia"]
            result.append(
                RundownPeriodoProyeccionItem(
                    id_proyeccion=r["id_proyeccion"],
                    anio=anio,
                    mes=mes,
                    periodo=r["periodo"],
                    periodo_copia=r["periodo_copia"],
                    label=f"{nom} {anio} (Copia de {c_nom})",
                    observacion=r.get("observacion"),
                    es_oficial=(anio, mes) in official_set,
                    activo=r["activo"],
                )
            )
        return result

    def create_periodo_proyeccion(self, data: RundownPeriodoProyeccionCreate) -> int:
        return self._repo.create_or_update_periodo_proyeccion(
            anio=data.anio,
            mes=data.mes,
            periodo_copia=data.periodo_copia,
            observacion=data.observacion,
        )

    def delete_periodo_proyeccion(self, id_proyeccion: int) -> bool:
        deleted = self._repo.delete_periodo_proyeccion(id_proyeccion)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Proyección ID {id_proyeccion} no encontrada",
            )
        return True

    def _compute_carryover_stock(
        self,
        param: Dict[str, Any],
        all_products: List[str],
        target_start: date,
        alcance: str,
        meses_raw: List[Dict[str, Any]],
        cache: Optional[Dict[Tuple[Any, ...], Any]] = None,
    ) -> float:
        def memo(clave: Tuple[Any, ...], consulta: Callable[[], Any]) -> Any:
            if cache is None:
                return consulta()
            if clave not in cache:
                cache[clave] = consulta()
            return cache[clave]

        end_prev = target_start - timedelta(days=1)
        pid = int(param["id_parametro"])
        dep_planta = bool(param.get("deposito_en_planta", False))
        stock_cl2_val = float(param.get("stock_cl2", 0.0))

        init_date = param.get("fecha_stock_inicial") or memo(("fecha_firme",), self._repo.get_fecha_inicio_firme)
        init_stock_field = "stock_inicial_planta" if alcance == "planta" else "stock_inicial_total"
        raw_val = param.get(init_stock_field)
        s_base = float(raw_val) if raw_val is not None else float(param.get("stock_inicial_referencia") or 0.0)

        query_min = min(init_date, target_start - timedelta(days=90))
        prev_ajustes = memo(
            ("ajustes", param["id_proveedor"], query_min, end_prev),
            lambda: self._repo.get_stock_ajustes(param["id_proveedor"], query_min, end_prev),
        )

        applicable_adj_dates: List[date] = []
        for (adj_pid, adj_d, adj_tipo), val in prev_ajustes.items():
            if adj_pid != pid or adj_d > end_prev:
                continue
            if alcance == "planta":
                if adj_tipo == "planta" or (dep_planta and adj_tipo == "total"):
                    applicable_adj_dates.append(adj_d)
            else:
                if adj_tipo == "total" or (dep_planta and adj_tipo == "planta"):
                    applicable_adj_dates.append(adj_d)

        if applicable_adj_dates:
            d_anchor = max(applicable_adj_dates)
            pl_key = (pid, d_anchor, "planta")
            tot_key = (pid, d_anchor, "total")
            if alcance == "planta":
                if pl_key in prev_ajustes:
                    s_val = float(round(prev_ajustes[pl_key]))
                elif dep_planta and tot_key in prev_ajustes:
                    s_val = float(round(prev_ajustes[tot_key]))
                elif tot_key in prev_ajustes:
                    s_val = float(round(max(0.0, prev_ajustes[tot_key] - stock_cl2_val)))
                else:
                    s_val = s_base
            else:
                if tot_key in prev_ajustes:
                    s_val = float(round(prev_ajustes[tot_key]))
                elif dep_planta and pl_key in prev_ajustes:
                    s_val = float(round(prev_ajustes[pl_key]))
                else:
                    s_val = s_base

            start_sim = d_anchor + timedelta(days=1)
        else:
            if target_start <= init_date:
                return float(round(s_base))
            s_val = s_base
            start_sim = init_date

        if start_sim > end_prev:
            return float(round(s_val))

        prev_transitos = memo(
            ("transitos", param["id_proveedor"], start_sim, end_prev),
            lambda: self._repo.get_transitos(param["id_proveedor"], start_sim, end_prev),
        )
        transito_map: Dict[Tuple[str, date, str], float] = {}
        envios_planta_prev: Dict[date, float] = {}
        for t in prev_transitos:
            t_date = date.fromisoformat(t.fecha_eta)
            if t.destino == "planta":
                if t.id_material == param["id_material"]:
                    envios_planta_prev[t_date] = envios_planta_prev.get(t_date, 0.0) + t.cantidad
                continue
            transito_map[(t.id_material, t_date, t.tipo_via)] = transito_map.get((t.id_material, t_date, t.tipo_via), 0.0) + t.cantidad

        pedidos_planta_map = (
            memo(
                ("entregas_planta", param["id_proveedor"], start_sim, end_prev),
                lambda: self._repo.get_entregas_pedidos_planta(param["id_proveedor"], start_sim, end_prev),
            )
            if alcance == "planta"
            else {}
        )

        productos_clave = tuple(all_products)
        firm_prod_map = memo(
            ("produccion", productos_clave, start_sim, end_prev),
            lambda: self._repo.get_produccion_planificada(all_products, start_sim, end_prev),
        )
        prev_consumos_manuales = memo(
            ("consumos_manuales", param["id_material"], start_sim, end_prev),
            lambda: self._repo.get_consumos_manuales([param["id_material"]], start_sim, end_prev),
        )
        prev_despachos = memo(
            ("despachos", productos_clave, start_sim, end_prev),
            lambda: self._despacho_repo.get_diario(all_products, start_sim, end_prev),
        )
        forecast_cache: Dict[Tuple[int, int], Dict[date, float]] = {}
        cal_overrides_cache: Dict[Tuple[int, int], Dict[date, Tuple[bool, Optional[str]]]] = {}

        curr = start_sim
        while curr <= end_prev:
            manual_key = (param["id_material"], curr)
            if manual_key in prev_consumos_manuales:
                uso = round(prev_consumos_manuales[manual_key], 2)
            else:
                m_key = (curr.year, curr.month)
                m_info = next((m for m in meses_raw if m["anio"] == curr.year and m["mes"] == curr.month), None)
                is_firm = m_info["es_firme"] if m_info else ((curr.year, curr.month) == (get_argentina_today().year, get_argentina_today().month))

                m_start = date(curr.year, curr.month, 1)
                m_next = date(curr.year + 1, 1, 1) if curr.month == 12 else date(curr.year, curr.month + 1, 1)
                m_end = m_next - timedelta(days=1)
                if m_key not in cal_overrides_cache:
                    cal_overrides_cache[m_key] = self._repo.get_calendario_overrides(m_start, m_end)
                ovs = cal_overrides_cache[m_key]
                is_lab = ovs[curr][0] if curr in ovs else (curr.weekday() < 5)

                if is_firm:
                    if not is_lab:
                        veh_prod = 0.0
                    else:
                        veh_prod = sum(
                            firm_prod_map.get(p["id_producto"], {}).get(curr, 0.0) * p["factor_uso"]
                            for p in param["productos"]
                        )
                else:
                    if m_key not in forecast_cache:
                        m_start = date(curr.year, curr.month, 1)
                        m_next = date(curr.year + 1, 1, 1) if curr.month == 12 else date(curr.year, curr.month + 1, 1)
                        m_end = m_next - timedelta(days=1)
                        m_ovs = self._repo.get_calendario_overrides(m_start, m_end)
                        m_days: List[date] = []
                        c_tmp = m_start
                        while c_tmp <= m_end:
                            m_days.append(c_tmp)
                            c_tmp += timedelta(days=1)
                        m_lab = [d for d in m_days if (m_ovs[d][0] if d in m_ovs else d.weekday() < 5)]
                        n_lab = len(m_lab)
                        m_vols = self._repo.get_produccion_mensual_productos(all_products, curr.year, curr.month)
                        forecast_cache[m_key] = {}
                        for d_lab in m_lab:
                            forecast_cache[m_key][d_lab] = sum(
                                (m_vols.get(p["id_producto"], 0.0) / n_lab if n_lab > 0 else 0.0) * p["factor_uso"]
                                for p in param["productos"]
                            )
                    veh_prod = forecast_cache[m_key].get(curr, 0.0)

                veh_prod += sum(
                    prev_despachos.get(p["id_producto"], {}).get(curr, 0.0) * p["factor_uso"]
                    for p in param["productos"]
                )
                uso = round(veh_prod * param["factor_conversion"] * (1.0 + param["scrap_porcentaje"]), 2)
            ped_info = pedidos_planta_map.get((param["id_material"], curr))
            if alcance == "planta" and not dep_planta:
                maritimo = 0.0
                aereo = 0.0
                local = ped_info["cantidad"] if ped_info else envios_planta_prev.get(curr, 0.0)
            else:
                maritimo = transito_map.get((param["id_material"], curr, "Maritimo"), 0.0)
                aereo = transito_map.get((param["id_material"], curr, "Aereo"), 0.0)
                local = transito_map.get((param["id_material"], curr, "Local"), 0.0)
                if alcance == "planta" and ped_info:
                    local += ped_info["cantidad"]
            scrap = transito_map.get((param["id_material"], curr, "AjusteScrap"), 0.0)
            ingresos_dia = maritimo + aereo + local

            stock_teorico = float(round(s_val - uso + ingresos_dia - scrap))
            s_val = stock_teorico
            curr += timedelta(days=1)

        return float(round(s_val))

    def preview_plan_semanal(
        self, id_seccion: int, file_bytes: bytes, override_fecha_inicio: Optional[date] = None
    ) -> PlanSemanalPreviewOut:
        seccion = self._repo.get_seccion_info(id_seccion)
        if not seccion:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Sección con ID {id_seccion} no encontrada",
            )

        try:
            parsed = parse_plan_semanal_excel(file_bytes, override_fecha_inicio)
        except ValueError as e:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Error al interpretar el archivo de plan semanal: {e}")
        except Exception as e:
            raise error_interno("Error al interpretar el archivo de plan semanal", e)

        sd_mapping = self._repo.get_sd_mappings_by_seccion(id_seccion)
        advertencias: List[str] = []
        filas_out: List[PlanSemanalFila] = []

        for f in parsed["filas"]:
            sd_code = f["sd"].strip().upper()
            mapping_info = sd_mapping.get(sd_code)
            is_mapped = mapping_info is not None
            if not is_mapped:
                advertencias.append(f"El código SD '{sd_code}' no tiene un número de parte asociado en la sección.")

            filas_out.append(
                PlanSemanalFila(
                    sd=sd_code,
                    id_producto=mapping_info["id_producto"] if mapping_info else None,
                    descripcion=mapping_info["descripcion"] if mapping_info else None,
                    cantidades=f["cantidades"],
                    total_semana=f["total_semana"],
                    mapeado=is_mapped,
                )
            )

        dias_out = [
            PlanSemanalDiaHeader(
                nombre=d["nombre"],
                fecha=d["fecha"],
                total=d["total"],
            )
            for d in parsed["dias"]
        ]

        return PlanSemanalPreviewOut(
            id_seccion=id_seccion,
            seccion_nombre=seccion["nombre"],
            fecha_inicio=parsed["fecha_inicio"],
            fecha_fin=parsed["fecha_fin"],
            dias=dias_out,
            filas=filas_out,
            totales_dia=parsed["totales_dia"],
            total_general=parsed["total_general"],
            advertencias=advertencias,
        )

    def confirm_plan_semanal(
        self, id_seccion: int, payload: PlanSemanalConfirmRequest, id_usuario: Optional[int] = None
    ) -> PlanSemanalConfirmOut:
        seccion = self._repo.get_seccion_info(id_seccion)
        if not seccion:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Sección con ID {id_seccion} no encontrada",
            )

        if not payload.items:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No se enviaron registros para confirmar en el plan semanal",
            )

        reg_linea, reg_plan = self._repo.save_plan_semanal_linea(
            id_seccion=id_seccion,
            items=payload.items,
            id_usuario=id_usuario,
        )

        return PlanSemanalConfirmOut(
            success=True,
            registros_plan_linea=reg_linea,
            registros_produccion_planificada=reg_plan,
            mensaje=f"Plan semanal para {seccion['nombre']} guardado exitosamente. Se sincronizaron {reg_plan} registros de producción.",
        )

    def get_cierre_ayer_stocks_map(self, target_date: Optional[date] = None) -> Dict[str, Dict[str, float]]:
        from app.core.time import get_fecha_operativa_stock
        t_date = target_date or get_fecha_operativa_stock()
        periodo_str = f"{t_date.year:04d}-{t_date.month:02d}"
        report = self.get_supplier_rundown(identifier="TODOS", alcance="total", periodo=periodo_str)
        t_str = t_date.strftime("%Y-%m-%d")
        result: Dict[str, Dict[str, float]] = {}
        for m in report.materiales:
            idx = next((i for i, c in enumerate(m.dias) if c.fecha == t_str), None)
            if idx is not None and idx > 0:
                cell_ayer = m.dias[idx - 1]
                stk_pl = round(cell_ayer.stock_planta, 2)
                stk_cl = round(cell_ayer.stock_cl2, 2)
            elif idx == 0:
                stk_pl = round(m.stock_inicial_planta, 2)
                stk_cl = round(m.stock_cl2_actual if m.stock_cl2_actual is not None else max(0.0, m.stock_inicial_total - m.stock_inicial_planta), 2)
            elif m.dias:
                if t_str < m.dias[0].fecha:
                    stk_pl = round(m.stock_inicial_planta, 2)
                    stk_cl = round(m.stock_cl2_actual if m.stock_cl2_actual is not None else max(0.0, m.stock_inicial_total - m.stock_inicial_planta), 2)
                else:
                    cell_last = m.dias[-1]
                    stk_pl = round(cell_last.stock_planta, 2)
                    stk_cl = round(cell_last.stock_cl2, 2)
            else:
                stk_pl = round(m.stock_inicial_planta, 2)
                stk_cl = round(m.stock_cl2_actual if m.stock_cl2_actual is not None else max(0.0, m.stock_inicial_total - m.stock_inicial_planta), 2)

            result[m.id_material] = {
                "stock_planta": stk_pl,
                "stock_cl2": stk_cl,
                "stock_total": round(stk_pl + stk_cl, 2),
            }
        return result

    def get_planta_stocks_map(self, target_date: Optional[date] = None) -> Dict[str, float]:
        m = self.get_cierre_ayer_stocks_map(target_date)
        return {k: v["stock_planta"] for k, v in m.items()}


