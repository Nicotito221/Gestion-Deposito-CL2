from datetime import date, datetime
from typing import Dict, Iterable, Tuple


def _formatear(valor: object) -> str:
    if isinstance(valor, bool):
        return "si" if valor else "no"
    if isinstance(valor, (int, float)):
        return f"{round(float(valor), 2):.2f}".rstrip("0").rstrip(".")
    if isinstance(valor, datetime):
        return valor.strftime("%Y-%m-%d %H:%M")
    if isinstance(valor, date):
        return valor.isoformat()
    return str(valor)


def construir_detalle(campos: Dict[str, object], max_len: int = 1000) -> str:
    texto = "; ".join(f"{clave}={_formatear(valor)}" for clave, valor in campos.items() if valor is not None)
    if len(texto) > max_len:
        return texto[: max_len - 1] + "…"
    return texto


def items_cantidades(items: Iterable[Tuple[str, float]]) -> str:
    return ",".join(f"{id_material}:{_formatear(cantidad)}" for id_material, cantidad in items)
