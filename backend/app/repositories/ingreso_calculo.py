from typing import Iterable, Optional, Tuple


def cantidad_faltante(facturada: float, recibida: Optional[float]) -> float:
    return max(0.0, float(facturada) - float(recibida or 0.0))


def estado_final_recepcion(cantidades: Iterable[Tuple[float, float]]) -> str:
    return "completo" if all(recibida >= facturada for facturada, recibida in cantidades) else "incompleto"
