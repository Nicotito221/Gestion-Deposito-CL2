from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Dict, List, Set


@dataclass(frozen=True)
class PlanMes:
    diario: Dict[str, Dict[date, float]]
    volumen: Dict[str, float]
    tiene_detalle_diario: bool


def plan_vehiculos_mes(
    fechas: List[date], laborales: Set[date], plan: PlanMes, productos: List[str]
) -> Dict[str, Dict[date, float]]:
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
