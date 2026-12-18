import datetime
from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, List, Tuple

_CERO = Decimal("0")

PorDia = Dict[Tuple[str, datetime.date], Decimal]


@dataclass(frozen=True)
class SerieMaterial:
    stock_previo: Decimal
    consumo: Dict[datetime.date, Decimal]
    otros: Dict[datetime.date, Decimal]
    cierre: Dict[datetime.date, Decimal]
    desde_rundown: bool


def _rango(desde: datetime.date, hasta: datetime.date) -> List[datetime.date]:
    return [desde + datetime.timedelta(days=i) for i in range((hasta - desde).days + 1)]


def _tiene_rundown_completo(
    por_dia: Dict[datetime.date, Tuple[Decimal, Decimal]], dias: List[datetime.date]
) -> bool:
    return all(f in por_dia for f in dias)


def armar_series(
    fechas: List[datetime.date],
    materiales: List[str],
    desde_correccion: datetime.date,
    hoy: datetime.date,
    rundown: Dict[str, Dict[datetime.date, Tuple[Decimal, Decimal]]],
    consumo_plan: PorDia,
    stock_hoy: Dict[str, Decimal],
    planificados: PorDia,
    transitos: PorDia,
) -> Dict[str, SerieMaterial]:
    previo = fechas[0] - datetime.timedelta(days=1)
    dias_vista = [previo] + list(fechas)
    ayer = hoy - datetime.timedelta(days=1)
    inicio = min(previo, desde_correccion, ayer)
    calendario = _rango(inicio, max(fechas[-1], ayer))

    series: Dict[str, SerieMaterial] = {}
    for m in materiales:
        por_dia = rundown.get(m, {})
        if _tiene_rundown_completo(por_dia, dias_vista):
            acumulado = _CERO
            cierre: Dict[datetime.date, Decimal] = {}
            for f in calendario:
                if f >= desde_correccion:
                    acumulado += planificados.get((m, f), _CERO) - transitos.get((m, f), _CERO)
                if f in por_dia:
                    cierre[f] = por_dia[f][0] + acumulado
            consumo = {f: por_dia[f][1] for f in fechas}
            desde_rundown = True
        else:
            neto = {
                f: (planificados.get((m, f), _CERO) if f >= desde_correccion else _CERO) - consumo_plan.get((m, f), _CERO)
                for f in calendario
            }
            base = stock_hoy.get(m, _CERO)
            cierre = {ayer: base}
            for f in calendario:
                if f > ayer:
                    cierre[f] = cierre[f - datetime.timedelta(days=1)] + neto[f]
            for f in reversed(calendario):
                if f < ayer:
                    siguiente = f + datetime.timedelta(days=1)
                    cierre[f] = cierre[siguiente] - neto[siguiente]
            consumo = {f: consumo_plan.get((m, f), _CERO) for f in fechas}
            desde_rundown = False

        otros = {
            f: cierre[f] - cierre[f - datetime.timedelta(days=1)] + consumo[f]
            for f in fechas
        }
        series[m] = SerieMaterial(
            stock_previo=cierre[previo],
            consumo=consumo,
            otros=otros,
            cierre={f: cierre[f] for f in fechas},
            desde_rundown=desde_rundown,
        )
    return series
