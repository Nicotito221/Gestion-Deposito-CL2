from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Dict, FrozenSet, Optional


@dataclass(frozen=True)
class PlanMes:
    diario: Dict[str, Dict[date, float]]
    volumen: Dict[str, float]
    tiene_detalle_diario: bool
    dias_con_plan: Optional[FrozenSet[date]] = None
