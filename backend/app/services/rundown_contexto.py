from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Dict, List, NamedTuple, Optional, Set, Tuple

from app.repositories.despacho_repository import DespachoRepository
from app.repositories.rundown_repository import RundownRepository, clave_factura
from app.schemas.rundown import RundownTransitoOut
from app.services.rundown_simulacion import EntradasDia, plan_vehiculos_mes, simular_stock


@dataclass
class ContextoRundown:
    laborales: Set[date]
    plan_vehiculos: Dict[str, Dict[date, float]]
    despachos: Dict[str, Dict[date, float]]
    consumos_manuales: Dict[Tuple[str, date], float]
    transitos: List[RundownTransitoOut]
    ajustes: Dict[Tuple[int, date, str], float]
    entregas_planta: Dict[Tuple[str, date], Dict[str, Any]]
    transito_por_via: Dict[Tuple[str, date, str], float] = field(default_factory=dict)
    transito_meta: Dict[Tuple[str, date, str], Dict[str, Any]] = field(default_factory=dict)
    transito_facturas: Dict[Tuple[str, date, str], Set[str]] = field(default_factory=dict)
    envios_planta: Dict[Tuple[str, date], float] = field(default_factory=dict)
    envios_planta_meta: Dict[Tuple[str, date], Dict[str, Any]] = field(default_factory=dict)
    seguridad_piezas: Dict[str, Dict[date, float]] = field(default_factory=dict)


class ArriboContenedor(NamedTuple):
    id_material: str
    fecha: date
    factura_numero: Optional[str]
    numero_contenedor: str
    cantidad: float


def combinar_arribos_contenedores(
    transitos: List[RundownTransitoOut],
    arribos: List[ArriboContenedor],
    proveedor_por_material: Dict[str, int],
    desde: date,
    hasta: date,
) -> List[RundownTransitoOut]:
    arribos = [a for a in arribos if a.id_material in proveedor_por_material]
    planificado: Dict[Tuple[str, str], float] = {}
    for a in arribos:
        if a.factura_numero:
            clave = (a.id_material, clave_factura(a.factura_numero))
            planificado[clave] = planificado.get(clave, 0.0) + a.cantidad

    resultado: List[RundownTransitoOut] = []
    for t in sorted(transitos, key=lambda x: x.fecha_eta):
        clave = (t.id_material, clave_factura(t.factura_numero))
        pendiente = planificado.get(clave, 0.0) if t.destino != "planta" and t.factura_numero else 0.0
        if pendiente <= 0:
            resultado.append(t)
            continue
        descuento = min(pendiente, t.cantidad)
        planificado[clave] = pendiente - descuento
        if t.cantidad - descuento > 0:
            resultado.append(t.model_copy(update={"cantidad": t.cantidad - descuento}))

    agrupados: Dict[Tuple[str, date, str], List[ArriboContenedor]] = {}
    for a in arribos:
        if desde <= a.fecha <= hasta:
            agrupados.setdefault((a.id_material, a.fecha, clave_factura(a.factura_numero)), []).append(a)
    for (material, fecha, factura), grupo in sorted(agrupados.items()):
        contenedores = ", ".join(sorted({a.numero_contenedor for a in grupo}))
        resultado.append(
            RundownTransitoOut(
                id_transito=0,
                id_proveedor=proveedor_por_material[material],
                id_material=material,
                fecha_eta=fecha.isoformat(),
                tipo_via="Maritimo",
                factura_numero=factura or None,
                cantidad=sum(a.cantidad for a in grupo),
                observacion=f"Plan de contenedores: {contenedores}",
                estado="confirmado",
            )
        )
    return resultado


def _transitos_con_contenedores(
    repo: RundownRepository,
    params: List[Dict[str, Any]],
    prov_ids: List[int],
    desde: date,
    hasta: date,
    incluir_contenedores: bool,
) -> List[RundownTransitoOut]:
    transitos = repo.get_transitos(prov_ids, desde, hasta) if prov_ids else []
    if not incluir_contenedores or not params:
        return transitos
    proveedor_por_material: Dict[str, int] = {}
    for p in params:
        proveedor_por_material.setdefault(p["id_material"], int(p["id_proveedor"]))
    arribos = [ArriboContenedor(*fila) for fila in repo.get_arribos_contenedores_confirmados(sorted(proveedor_por_material))]
    return combinar_arribos_contenedores(transitos, arribos, proveedor_por_material, desde, hasta)


def rango_fechas(desde: date, hasta: date) -> List[date]:
    return [desde + timedelta(days=i) for i in range((hasta - desde).days + 1)]


def fin_de_mes(f: date) -> date:
    siguiente = date(f.year + 1, 1, 1) if f.month == 12 else date(f.year, f.month + 1, 1)
    return siguiente - timedelta(days=1)


def _indexar_transitos(ctx: ContextoRundown) -> None:
    for t in ctx.transitos:
        fecha = date.fromisoformat(t.fecha_eta)
        meta = {"po_numero": t.po_numero, "factura_numero": t.factura_numero, "observacion": t.observacion, "estado": t.estado}
        if t.destino == "planta":
            clave_envio = (t.id_material, fecha)
            ctx.envios_planta[clave_envio] = ctx.envios_planta.get(clave_envio, 0.0) + t.cantidad
            ctx.envios_planta_meta.setdefault(clave_envio, meta)
            continue
        clave = (t.id_material, fecha, t.tipo_via)
        ctx.transito_por_via[clave] = ctx.transito_por_via.get(clave, 0.0) + t.cantidad
        ctx.transito_facturas.setdefault(clave, set()).add(clave_factura(t.factura_numero))
        previo = ctx.transito_meta.get(clave)
        if previo is None:
            ctx.transito_meta[clave] = meta
            continue
        for campo in ("po_numero", "factura_numero", "observacion"):
            if meta[campo] and not previo[campo]:
                previo[campo] = meta[campo]
        if t.estado == "confirmado":
            previo["estado"] = "confirmado"


def cargar_contexto(
    repo: RundownRepository,
    despacho_repo: DespachoRepository,
    params: List[Dict[str, Any]],
    prov_ids: List[int],
    desde: date,
    hasta: date,
    ajustes: Optional[Dict[Tuple[int, date, str], float]] = None,
    incluir_contenedores: bool = True,
) -> ContextoRundown:
    productos = sorted({p["id_producto"] for param in params for p in param.get("productos", [])})
    materiales = sorted({param["id_material"] for param in params})

    inicio_cal = date(desde.year, desde.month, 1)
    fechas_cal = rango_fechas(inicio_cal, fin_de_mes(hasta))
    overrides = repo.get_calendario_overrides(fechas_cal[0], fechas_cal[-1])
    laborales = {f for f in fechas_cal if (overrides[f][0] if f in overrides else f.weekday() < 5)}

    plan_vehiculos: Dict[str, Dict[date, float]] = {p: {} for p in productos}
    if productos:
        meses: Dict[Tuple[int, int], List[date]] = {}
        for f in fechas_cal:
            meses.setdefault((f.year, f.month), []).append(f)
        planes = repo.get_plan_rango(productos, fechas_cal[0], fechas_cal[-1])
        for (anio, mes), fechas_mes in meses.items():
            plan = planes[(anio, mes)]
            laborales_mes = laborales.intersection(fechas_mes)
            for p, dias in plan_vehiculos_mes(fechas_mes, laborales_mes, plan, productos).items():
                plan_vehiculos[p].update(dias)

    demanda = despacho_repo.get_diario_rundown(productos, materiales, desde, hasta)
    ctx = ContextoRundown(
        laborales=laborales,
        plan_vehiculos=plan_vehiculos,
        despachos=demanda.productos,
        seguridad_piezas=demanda.piezas,
        consumos_manuales=repo.get_consumos_manuales(materiales, desde, hasta) if materiales else {},
        transitos=_transitos_con_contenedores(repo, params, prov_ids, desde, hasta, incluir_contenedores),
        ajustes=ajustes if ajustes is not None else (repo.get_stock_ajustes(prov_ids, desde, hasta) if prov_ids else {}),
        entregas_planta=repo.get_entregas_pedidos_planta(prov_ids, desde, hasta) if prov_ids else {},
    )
    _indexar_transitos(ctx)
    return ctx


def fecha_base_material(param: Dict[str, Any], antes_de: date) -> date:
    return param.get("fecha_stock_inicial") or antes_de - timedelta(days=1)


def ancla_material(
    param: Dict[str, Any], ajustes: Dict[Tuple[int, date, str], float], antes_de: date
) -> Tuple[date, float, float]:
    fecha_base = fecha_base_material(param, antes_de)
    dep_en_planta = bool(param.get("deposito_en_planta", False))
    id_parametro = int(param["id_parametro"])

    por_fecha: Dict[date, Dict[str, float]] = {}
    for (id_p, fecha, tipo), valor in ajustes.items():
        if id_p == id_parametro and fecha_base < fecha < antes_de:
            por_fecha.setdefault(fecha, {})[tipo] = valor
    determinadas = [f for f, tipos in por_fecha.items() if dep_en_planta or ("planta" in tipos and "total" in tipos)]

    if determinadas:
        fecha = max(determinadas)
        tipos = por_fecha[fecha]
        entrada = EntradasDia(ajuste_planta=tipos.get("planta"), ajuste_total=tipos.get("total"))
        estado = simular_stock([fecha], {fecha: entrada}, 0.0, 0.0, dep_en_planta)[0]
        return fecha, estado.stock_planta, estado.stock_total

    planta = float(param["stock_inicial_planta"])
    total = planta if dep_en_planta else float(param["stock_inicial_total"])
    return fecha_base, planta, total
