from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Dict, FrozenSet, List, Optional, Set, Tuple


@dataclass(frozen=True)
class PlanMes:
    diario: Dict[str, Dict[date, float]]
    volumen: Dict[str, float]
    tiene_detalle_diario: bool
    dias_con_plan: Optional[FrozenSet[date]] = None


def plan_vehiculos_mes(
    fechas: List[date], laborales: Set[date], plan: PlanMes, productos: List[str]
) -> Dict[str, Dict[date, float]]:
    if plan.dias_con_plan is not None:
        dias_con_plan = plan.dias_con_plan.intersection(fechas)
    else:
        dias_con_plan = {
            f for f in fechas if sum(plan.diario.get(p, {}).get(f, 0.0) for p in productos) > 0
        }
    restantes = sorted(laborales - dias_con_plan)
    laborales_con_plan = [f for f in sorted(dias_con_plan) if f in laborales]

    resultado: Dict[str, Dict[date, float]] = {}
    for p in productos:
        diario_p = plan.diario.get(p, {})
        volumen_p = plan.volumen.get(p, 0.0)
        valores = {f: diario_p.get(f, 0.0) for f in fechas}

        if restantes:
            if plan.tiene_detalle_diario:
                if laborales_con_plan:
                    relleno = sum(diario_p.get(f, 0.0) for f in laborales_con_plan) / len(laborales_con_plan)
                else:
                    relleno = volumen_p / len(laborales)
            else:
                consumido = sum(diario_p.get(f, 0.0) for f in fechas)
                relleno = max(0.0, volumen_p - consumido) / len(restantes)
            for f in restantes:
                if f in valores:
                    valores[f] = relleno
        resultado[p] = valores
    return resultado


@dataclass(frozen=True)
class EntradasDia:
    uso: float = 0.0
    entregas_planta: float = 0.0
    arribos_externos: float = 0.0
    scrap: float = 0.0
    ajuste_planta: Optional[float] = None
    ajuste_total: Optional[float] = None


@dataclass(frozen=True)
class EstadoDia:
    fecha: date
    stock_planta: float
    stock_total: float
    teorico_planta: float
    teorico_total: float

    @property
    def stock_cl2(self) -> float:
        return max(0.0, self.stock_total - self.stock_planta)


def simular_stock(
    fechas: List[date],
    entradas: Dict[date, EntradasDia],
    inicio_planta: float,
    inicio_total: float,
    dep_en_planta: bool,
) -> List[EstadoDia]:
    vacio = EntradasDia()
    pl_prev, tot_prev = inicio_planta, inicio_total
    estados: List[EstadoDia] = []
    for f in fechas:
        e = entradas.get(f, vacio)
        if dep_en_planta:
            teo = tot_prev - e.uso + e.entregas_planta + e.arribos_externos - e.scrap
            if e.ajuste_total is not None:
                valor = e.ajuste_total
            elif e.ajuste_planta is not None:
                valor = e.ajuste_planta
            else:
                valor = teo
            planta = total = valor
            teo_pl = teo_tot = teo
        else:
            teo_pl = pl_prev - e.uso + e.entregas_planta
            teo_tot = tot_prev - e.uso + e.arribos_externos - e.scrap
            planta = e.ajuste_planta if e.ajuste_planta is not None else teo_pl
            if e.ajuste_total is not None:
                total = e.ajuste_total
            elif e.ajuste_planta is not None:
                total = planta + max(0.0, teo_tot - teo_pl)
            else:
                total = teo_tot
        estados.append(EstadoDia(f, planta, total, teo_pl, teo_tot))
        pl_prev, tot_prev = planta, total
    return estados


def apertura_retroactiva(
    fechas: List[date],
    entradas: Dict[date, EntradasDia],
    cierre_planta: float,
    cierre_total: float,
    dep_en_planta: bool,
) -> Tuple[float, float]:
    vacio = EntradasDia()
    pl, tot = cierre_planta, cierre_total
    for f in reversed(fechas):
        e = entradas.get(f, vacio)
        if dep_en_planta:
            delta = e.uso - e.entregas_planta - e.arribos_externos + e.scrap
            pl += delta
            tot += delta
        else:
            pl += e.uso - e.entregas_planta
            tot += e.uso - e.arribos_externos + e.scrap
    return pl, tot


def calcular_cobertura(stocks: List[float], usos: List[float]) -> List[Optional[float]]:
    primero_posterior: List[Optional[float]] = [None] * len(usos)
    siguiente: Optional[float] = None
    for i in range(len(usos) - 1, -1, -1):
        primero_posterior[i] = siguiente
        if usos[i] > 0:
            siguiente = usos[i]

    resultado: List[Optional[float]] = []
    ultimo: Optional[float] = None
    for stock, uso in zip(stocks, usos):
        if uso > 0:
            ref: Optional[float] = uso
            ultimo = uso
        else:
            ref = ultimo if ultimo is not None else primero_posterior[len(resultado)]
        if stock <= 0:
            resultado.append(0.0)
        elif ref is None:
            resultado.append(None)
        else:
            resultado.append(round(stock / ref, 2))
    return resultado
