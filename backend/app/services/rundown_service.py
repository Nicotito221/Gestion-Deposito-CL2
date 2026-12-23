from dataclasses import replace
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Set, Tuple
from fastapi import HTTPException, status

from app.repositories.despacho_repository import DespachoRepository
from app.repositories.rundown_repository import RundownRepository
from app.schemas.rundown import ProveedorAdminItem
from app.schemas.rundown import (
    RundownDayCell,
    RundownMaterialGrid,
    RundownSupplierReport,
    RundownTransitoCreate,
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
from app.services.rundown_contexto import (
    ContextoRundown,
    ancla_material,
    cargar_contexto,
    fecha_base_material,
    fin_de_mes,
    rango_fechas,
)
from app.services.rundown_simulacion import (
    EntradasDia,
    EstadoDia,
    apertura_retroactiva,
    calcular_cobertura,
    simular_stock,
)
from app.core.errors import error_interno
from app.core.time import get_argentina_today, get_fecha_operativa_stock

DIAS_ESP = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]


def normalizar_sd(valor: str) -> str:
    sd = valor.strip().upper()
    if sd.endswith(".0") and sd[:-2].isdigit():
        sd = sd[:-2]
    return sd


def filas_plan_semanal(
    filas_parseadas: List[Dict[str, Any]],
    sd_seccion: Dict[str, Dict[str, str]],
    sd_bom: Dict[str, List[Dict[str, Any]]],
) -> Tuple[List[PlanSemanalFila], List[str]]:
    filas: List[PlanSemanalFila] = []
    advertencias: List[str] = []
    for f in filas_parseadas:
        sd = normalizar_sd(f["sd"])
        propio = sd_seccion.get(sd)
        if propio is not None:
            filas.append(PlanSemanalFila(
                sd=sd,
                id_producto=propio["id_producto"],
                descripcion=propio["descripcion"],
                cantidades=f["cantidades"],
                total_semana=f["total_semana"],
            ))
            continue
        sets = sd_bom.get(sd)
        if sets:
            for s in sets:
                factor = s["cantidad"] or 1.0
                filas.append(PlanSemanalFila(
                    sd=sd,
                    id_producto=s["id_producto"],
                    descripcion=s["descripcion"],
                    cantidades={d: round(c * factor, 4) for d, c in f["cantidades"].items()},
                    total_semana=round(f["total_semana"] * factor, 4),
                ))
            continue
        advertencias.append(f"El código SD '{sd}' no tiene un SET asociado en la BOM ni en la sección.")
        filas.append(PlanSemanalFila(
            sd=sd,
            cantidades=f["cantidades"],
            total_semana=f["total_semana"],
            mapeado=False,
        ))
    return filas, advertencias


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
        alcance: str = "total",
        periodo: Optional[str] = None,
        id_seccion: Optional[int] = None,
        materiales: Optional[Set[str]] = None,
        incluir_contenedores: bool = True,
    ) -> RundownSupplierReport:
        is_multi_prov = str(identifier).upper() in ["TODOS", "ALL"]
        proveedor: Dict[str, Any] = {}
        if is_multi_prov:
            secciones_raw = self._repo.get_secciones_con_proveedores()
            prov_map = {p["id_proveedor"]: p for s in secciones_raw for p in s["proveedores"]}
            if id_seccion:
                target_sec = next((s for s in secciones_raw if s["id_seccion"] == id_seccion), None)
                prov_ids = [p["id_proveedor"] for p in target_sec["proveedores"]] if target_sec else []
            else:
                prov_ids = self._repo.get_ids_proveedores_con_parametros()
            parametros = self._repo.get_parametros_proveedores(prov_ids)

            proveedor_nombre = "Todos los Proveedores"
            proveedor_codigo = "TODOS"
            proveedor_id = 0
            default_rojo = 5.0
            default_amarillo = 15.0
        else:
            proveedor = self._repo.get_proveedor(identifier) or {}
            if not proveedor:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Proveedor '{identifier}' no encontrado en el sistema",
                )

            parametros = self._repo.get_parametros_proveedores([proveedor["id_proveedor"]])
            if not parametros:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"No se encontraron parámetros de rundown configurados para {proveedor['nombre']}",
                )

            prov_ids = [proveedor["id_proveedor"]]
            prov_map = {proveedor["id_proveedor"]: proveedor}
            proveedor_nombre = proveedor["nombre"]
            proveedor_codigo = proveedor["codigo_proveedor"]
            proveedor_id = proveedor["id_proveedor"]
            default_rojo = float(proveedor["dias_alerta_rojo"] if proveedor.get("dias_alerta_rojo") is not None else 5.0)
            default_amarillo = float(proveedor["dias_alerta_amarillo"] if proveedor.get("dias_alerta_amarillo") is not None else 15.0)

        if id_seccion:
            parametros = [p for p in parametros if p.get("id_seccion_efectiva") == id_seccion]
        if materiales is not None:
            parametros = [p for p in parametros if p["id_material"] in materiales]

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
        hoy = get_argentina_today()
        es_mes_firme = mes_info["es_firme"] if mes_info else ((anio, mes) == (hoy.year, hoy.month))

        d_start = date(anio, mes, 1)
        d_end = fin_de_mes(d_start)
        fechas_mes = rango_fechas(d_start, d_end)

        fechas_base = [fecha_base_material(p, d_start) for p in parametros]
        ajustes = (
            self._repo.get_stock_ajustes(prov_ids, min(fechas_base), d_end)
            if parametros and prov_ids
            else {}
        )
        anclas = {p["id_parametro"]: ancla_material(p, ajustes, d_start) for p in parametros}
        desde_sim = min([a[0] + timedelta(days=1) for a in anclas.values()] + [d_start])
        hasta_sim = max(fechas_base + [d_end])
        ctx = cargar_contexto(
            self._repo, self._despacho_repo, parametros, prov_ids, desde_sim, hasta_sim, ajustes, incluir_contenedores
        )
        cant_laborales = sum(1 for f in fechas_mes if f in ctx.laborales)

        material_grids: List[RundownMaterialGrid] = []
        for param, fecha_base in zip(parametros, fechas_base):
            p_info = prov_map.get(param["id_proveedor"], {})
            dias_rojo = float(p_info["dias_alerta_rojo"]) if p_info.get("dias_alerta_rojo") is not None else default_rojo
            es_dep_en_planta = bool(param.get("deposito_en_planta", False))
            apertura, estados, entradas = self._simular_material(
                param, ctx, anclas[param["id_parametro"]], fecha_base, d_start, d_end
            )
            material_grids.append(
                self._armar_grilla(
                    param, ctx, fechas_mes, estados, entradas, apertura, fecha_base,
                    alcance, es_dep_en_planta, dias_rojo, p_info.get("nombre"),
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
            columnas_fechas=[d.strftime("%Y-%m-%d") for d in fechas_mes],
            materiales=material_grids,
            dias_alerta_rojo=default_rojo,
            dias_alerta_amarillo=default_amarillo,
            deposito_en_planta=bool(proveedor.get("deposito_en_planta", False)) if not is_multi_prov else False,
            doh_sugerido_planta=float(proveedor.get("doh_sugerido_planta", 1.0)) if not is_multi_prov else 1.0,
        )

    @staticmethod
    def _vehiculos_dia(param: Dict[str, Any], ctx: ContextoRundown, fecha: date) -> float:
        return sum(
            (
                ctx.plan_vehiculos.get(p["id_producto"], {}).get(fecha, 0.0)
                + ctx.despachos.get(p["id_producto"], {}).get(fecha, 0.0)
            )
            * p["factor_uso"]
            for p in param["productos"]
        )

    def entradas_material(
        self, param: Dict[str, Any], ctx: ContextoRundown, fechas: List[date]
    ) -> Dict[date, EntradasDia]:
        id_material = param["id_material"]
        id_parametro = param["id_parametro"]
        es_dep_en_planta = bool(param.get("deposito_en_planta", False))
        entradas: Dict[date, EntradasDia] = {}
        for f in fechas:
            manual = ctx.consumos_manuales.get((id_material, f))
            if manual is not None:
                uso = manual
            else:
                uso = (
                    self._vehiculos_dia(param, ctx, f)
                    * param["factor_conversion"]
                    * (1.0 + param["scrap_porcentaje"])
                    + ctx.seguridad_piezas.get(id_material, {}).get(f, 0.0)
                )

            ped_info = ctx.entregas_planta.get((id_material, f))
            if ped_info:
                entregas_planta = ped_info["cantidad"]
            elif not es_dep_en_planta:
                entregas_planta = ctx.envios_planta.get((id_material, f), 0.0)
            else:
                entregas_planta = 0.0

            arribos = sum(ctx.transito_por_via.get((id_material, f, via), 0.0) for via in ("Maritimo", "Aereo", "Local"))
            entradas[f] = EntradasDia(
                uso=uso,
                entregas_planta=entregas_planta,
                arribos_externos=arribos,
                scrap=ctx.transito_por_via.get((id_material, f, "AjusteScrap"), 0.0),
                ajuste_planta=ctx.ajustes.get((id_parametro, f, "planta")),
                ajuste_total=ctx.ajustes.get((id_parametro, f, "total")),
            )
        return entradas

    def _simular_material(
        self,
        param: Dict[str, Any],
        ctx: ContextoRundown,
        ancla: Tuple[date, float, float],
        fecha_base: date,
        d_start: date,
        d_end: date,
    ) -> Tuple[Tuple[float, float], List[EstadoDia], Dict[date, EntradasDia]]:
        fecha_ancla, cierre_planta, cierre_total = ancla
        es_dep_en_planta = bool(param.get("deposito_en_planta", False))
        dias_mes = (d_end - d_start).days + 1

        if fecha_ancla < d_start:
            fechas_sim = rango_fechas(fecha_ancla + timedelta(days=1), d_end)
            entradas = self.entradas_material(param, ctx, fechas_sim)
            estados = simular_stock(fechas_sim, entradas, cierre_planta, cierre_total, es_dep_en_planta)
            idx = (d_start - fechas_sim[0]).days
            if idx > 0:
                apertura = (estados[idx - 1].stock_planta, estados[idx - 1].stock_total)
            else:
                apertura = (cierre_planta, cierre_total)
            return apertura, estados[idx:], entradas

        fechas_sim = rango_fechas(d_start, max(d_end, fecha_ancla))
        entradas = self.entradas_material(param, ctx, fechas_sim)
        for f in fechas_sim:
            if f <= fecha_ancla:
                entradas[f] = replace(entradas[f], ajuste_planta=None, ajuste_total=None)
        apertura = apertura_retroactiva(
            rango_fechas(d_start, fecha_ancla), entradas, cierre_planta, cierre_total, es_dep_en_planta
        )
        entradas[fecha_ancla] = replace(entradas[fecha_ancla], ajuste_planta=cierre_planta, ajuste_total=cierre_total)
        estados = simular_stock(fechas_sim, entradas, apertura[0], apertura[1], es_dep_en_planta)
        return apertura, estados[:dias_mes], entradas

    def _armar_grilla(
        self,
        param: Dict[str, Any],
        ctx: ContextoRundown,
        fechas_mes: List[date],
        estados: List[EstadoDia],
        entradas: Dict[date, EntradasDia],
        apertura: Tuple[float, float],
        fecha_base: date,
        alcance: str,
        es_dep_en_planta: bool,
        dias_rojo: float,
        nombre_proveedor: Optional[str],
    ) -> RundownMaterialGrid:
        id_material = param["id_material"]
        id_parametro = param["id_parametro"]
        serie = [e.stock_planta if alcance == "planta" else e.stock_total for e in estados]
        usos = [entradas[f].uso for f in fechas_mes]
        coberturas = calcular_cobertura(serie, usos)

        cells: List[RundownDayCell] = []
        total_uso = 0.0
        total_ingresos = 0.0
        for d, estado, stock, cobertura in zip(fechas_mes, estados, serie, coberturas):
            e = entradas[d]
            tiene_consumo_manual = (id_material, d) in ctx.consumos_manuales
            veh_prod = (
                e.uso
                if tiene_consumo_manual
                else self._vehiculos_dia(param, ctx, d) + ctx.seguridad_piezas.get(id_material, {}).get(d, 0.0)
            )

            ajuste_valido = d > fecha_base
            tiene_ajuste_pl = ajuste_valido and (id_parametro, d, "planta") in ctx.ajustes
            tiene_ajuste_tot = ajuste_valido and (id_parametro, d, "total") in ctx.ajustes
            if es_dep_en_planta:
                tiene_ajuste = tiene_ajuste_pl or tiene_ajuste_tot
                desvio = estado.stock_planta - estado.teorico_planta
            elif alcance == "planta":
                tiene_ajuste = tiene_ajuste_pl
                desvio = estado.stock_planta - estado.teorico_planta
            else:
                tiene_ajuste = tiene_ajuste_tot or tiene_ajuste_pl
                desvio = estado.stock_total - estado.teorico_total

            ped_info = ctx.entregas_planta.get((id_material, d))
            envio_planificado = (
                ctx.envios_planta.get((id_material, d), 0.0)
                if alcance == "planta" and not ped_info and not es_dep_en_planta
                else 0.0
            )
            maritimo = ctx.transito_por_via.get((id_material, d, "Maritimo"), 0.0)
            aereo = ctx.transito_por_via.get((id_material, d, "Aereo"), 0.0)
            local_ext = ctx.transito_por_via.get((id_material, d, "Local"), 0.0)
            m_meta = ctx.transito_meta.get((id_material, d, "Maritimo"), {})
            a_meta = ctx.transito_meta.get((id_material, d, "Aereo"), {})
            l_meta = ctx.transito_meta.get((id_material, d, "Local"), {})
            m_varias = len(ctx.transito_facturas.get((id_material, d, "Maritimo"), ())) > 1
            a_varias = len(ctx.transito_facturas.get((id_material, d, "Aereo"), ())) > 1
            l_varias = len(ctx.transito_facturas.get((id_material, d, "Local"), ())) > 1

            local_por_remito = False
            if alcance == "planta" and not es_dep_en_planta and envio_planificado > 0:
                envio_meta = ctx.envios_planta_meta.get((id_material, d), {})
                local_po = envio_meta.get("po_numero")
                local_factura = envio_meta.get("factura_numero")
                local_obs = envio_meta.get("observacion")
                local_estado = envio_meta.get("estado")
                maritimo_mostrar = 0.0
                aereo_mostrar = 0.0
                local_mostrar = e.entregas_planta
            elif alcance == "planta" and not es_dep_en_planta:
                local_po = f"Ped #{ped_info['id_pedido']}" if (ped_info and ped_info.get("id_pedido")) else None
                local_factura = ped_info.get("id_remito") if ped_info else None
                local_obs = f"Remito {ped_info['id_remito']}" if (ped_info and ped_info.get("id_remito")) else None
                local_estado = "confirmado" if e.entregas_planta > 0 else None
                local_por_remito = ped_info is not None
                maritimo_mostrar = 0.0
                aereo_mostrar = 0.0
                local_mostrar = e.entregas_planta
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
                    uso=round(e.uso, 2),
                    tiene_consumo_manual=tiene_consumo_manual,
                    plan_maritimo=maritimo_mostrar,
                    maritimo_po=m_meta.get("po_numero"),
                    maritimo_factura=m_meta.get("factura_numero"),
                    maritimo_obs=m_meta.get("observacion"),
                    maritimo_estado=m_meta.get("estado"),
                    maritimo_varias_facturas=m_varias,
                    pedidos_aereos=aereo_mostrar,
                    aereo_po=a_meta.get("po_numero"),
                    aereo_factura=a_meta.get("factura_numero"),
                    aereo_obs=a_meta.get("observacion"),
                    aereo_estado=a_meta.get("estado"),
                    aereo_varias_facturas=a_varias,
                    entregas_locales=local_mostrar,
                    local_po=local_po,
                    local_factura=local_factura,
                    local_obs=local_obs,
                    local_estado=local_estado,
                    local_por_remito=local_por_remito,
                    local_varias_facturas=l_varias and (alcance != "planta" or es_dep_en_planta),
                    ajuste_scrap=e.scrap,
                    stock_final=round(stock, 2),
                    stock_planta=round(estado.stock_planta, 2),
                    stock_cl2=round(estado.stock_cl2, 2),
                    dias_cobertura=cobertura,
                    alerta_quiebre=stock <= 0 or (cobertura is not None and cobertura < dias_rojo),
                    tiene_ajuste=tiene_ajuste,
                    desvio_ajuste=round(desvio, 2) if tiene_ajuste else 0.0,
                )
            )
            total_uso += e.uso
            total_ingresos += ingresos_dia

        apertura_planta, apertura_total = apertura
        return RundownMaterialGrid(
            id_parametro=id_parametro,
            id_material=id_material,
            descripcion=param["descripcion"],
            categoria_cabina=param["categoria_cabina"],
            unidad=param["unidad"],
            lote_mts=param["lote_mts"],
            tipo_empaque=param.get("tipo_empaque", "pallet"),
            scrap_porcentaje=param["scrap_porcentaje"],
            stock_inicial=round(apertura_planta if alcance == "planta" else apertura_total, 2),
            stock_inicial_planta=round(apertura_planta, 2),
            stock_inicial_total=round(apertura_total, 2),
            stock_cl2_actual=0.0 if es_dep_en_planta else float(param.get("stock_cl2", 0.0)),
            dias=cells,
            total_uso=round(total_uso, 2),
            total_ingresos=round(total_ingresos, 2),
            id_proveedor=param["id_proveedor"],
            nombre_proveedor=nombre_proveedor,
            deposito_en_planta=es_dep_en_planta,
        )

    def _resolver_destino(self, id_proveedor: int, id_material: str, destino: str) -> str:
        if destino == "planta" and self._repo.es_deposito_en_planta(id_proveedor, id_material):
            return "total"
        return destino

    def add_transito(self, data: RundownTransitoCreate, id_usuario: Optional[int] = None) -> int:
        destino = self._resolver_destino(data.id_proveedor, data.id_material, data.destino)
        cambios: Dict[str, Any] = {"destino": destino}
        if destino == "planta":
            cambios["tipo_via"] = "Local"
        return self._repo.create_transito(data.model_copy(update=cambios), id_usuario=id_usuario)

    def delete_transito(self, id_transito: int, id_usuario: Optional[int] = None) -> bool:
        deleted = self._repo.delete_transito(id_transito, id_usuario=id_usuario)
        if not deleted:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Tránsito ID {id_transito} no encontrado",
            )
        return True

    def update_stock_inicial(
        self, id_parametro: int, stock_inicial: float, tipo_stock: str, fecha: date, id_usuario: Optional[int] = None
    ) -> bool:
        updated = self._repo.update_stock_inicial(id_parametro, stock_inicial, tipo_stock, fecha, id_usuario=id_usuario)
        if not updated:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Parámetro ID {id_parametro} no encontrado",
            )
        return True

    def upsert_stock_ajuste(self, data: RundownStockAjusteUpdate, id_usuario: Optional[int] = None) -> bool:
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
            id_usuario=id_usuario,
        )

    def delete_stock_ajuste(
        self, id_parametro: int, fecha: date, tipo_stock: str = "total", id_usuario: Optional[int] = None
    ) -> bool:
        return self._repo.delete_stock_ajuste(id_parametro, fecha, tipo_stock, id_usuario=id_usuario)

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

    def upsert_ingreso_dia(self, data: RundownIngresoDiaUpdate, id_usuario: Optional[int] = None) -> bool:
        destino = self._resolver_destino(data.id_proveedor, data.id_material, data.destino)
        try:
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
                factura_origen=data.factura_origen,
                id_usuario=id_usuario,
                solo_mover=data.solo_mover,
            )
        except ValueError as err:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(err))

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

    def save_calendario_mes(self, data: RundownCalendarioMesSave, id_usuario: Optional[int] = None) -> bool:
        tuplas = [
            (date.fromisoformat(d.fecha), d.es_laboral, d.observacion, d.factor)
            for d in data.dias
        ]
        return self._repo.save_calendario_dias_con_suministro(data.anio, data.mes, tuplas, id_usuario=id_usuario)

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

        sd_seccion = self._repo.get_sd_mappings_by_seccion(id_seccion)
        sin_seccion = [
            sd for sd in (normalizar_sd(f["sd"]) for f in parsed["filas"]) if sd not in sd_seccion
        ]
        sd_bom = self._repo.get_sd_sets_bom(sin_seccion)
        filas_out, advertencias = filas_plan_semanal(parsed["filas"], sd_seccion, sd_bom)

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

    def get_cierre_stocks_map(
        self, fecha: date, materiales: Optional[Set[str]] = None
    ) -> Dict[str, Dict[str, float]]:
        report = self.get_supplier_rundown(
            identifier="TODOS", alcance="total", periodo=f"{fecha.year:04d}-{fecha.month:02d}", materiales=materiales
        )
        fecha_str = fecha.strftime("%Y-%m-%d")
        result: Dict[str, Dict[str, float]] = {}
        for m in report.materiales:
            celda = next((c for c in m.dias if c.fecha == fecha_str), None)
            if celda is None:
                continue
            result[m.id_material] = {
                "stock_planta": celda.stock_planta,
                "stock_cl2": celda.stock_cl2,
                "stock_total": round(celda.stock_planta + celda.stock_cl2, 2),
            }
        return result

    def get_cierre_ayer_stocks_map(
        self, target_date: Optional[date] = None, materiales: Optional[Set[str]] = None
    ) -> Dict[str, Dict[str, float]]:
        t_date = target_date or get_fecha_operativa_stock()
        return self.get_cierre_stocks_map(t_date - timedelta(days=1), materiales)

    def get_planta_cierre_map(self, fecha: date) -> Dict[str, float]:
        return {k: v["stock_planta"] for k, v in self.get_cierre_stocks_map(fecha).items()}

    def get_planta_stocks_map(self, target_date: Optional[date] = None) -> Dict[str, float]:
        m = self.get_cierre_ayer_stocks_map(target_date)
        return {k: v["stock_planta"] for k, v in m.items()}
