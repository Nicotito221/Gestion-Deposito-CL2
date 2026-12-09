from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple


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


def tipo_evento_recepcion(faltantes: Iterable[Tuple[str, float]]) -> str:
    return "recepcion_incompleta" if any(cantidad > 0 for _, cantidad in faltantes) else "recepcion"


def eventos_upsert_arribo(
    id_material: str,
    fecha_eta: date,
    fecha_origen: Optional[date],
    tipo_via: str,
    cantidad: float,
    factura: Optional[str],
    estado: str,
    id_destino: Optional[str],
    cantidad_anterior: Optional[float],
    borrados: List[Dict[str, Any]],
) -> List[Tuple[str, str, Dict[str, object]]]:
    es_movimiento = fecha_origen is not None and fecha_origen != fecha_eta
    eventos: List[Tuple[str, str, Dict[str, object]]] = []
    if id_destino is not None:
        if es_movimiento:
            retirado = sum(b["cantidad"] for b in borrados if b["fecha"] == fecha_origen)
            eventos.append((
                "modificacion",
                id_destino,
                {
                    "material": id_material,
                    "fecha_origen": fecha_origen,
                    "fecha_eta": fecha_eta,
                    "cantidad_anterior": retirado,
                    "cantidad": cantidad,
                },
            ))
        elif cantidad_anterior is not None:
            eventos.append((
                "modificacion",
                id_destino,
                {
                    "material": id_material,
                    "fecha_eta": fecha_eta,
                    "cantidad_anterior": cantidad_anterior,
                    "cantidad": cantidad,
                },
            ))
        else:
            eventos.append((
                "alta",
                id_destino,
                {
                    "material": id_material,
                    "fecha_eta": fecha_eta,
                    "via": tipo_via,
                    "cantidad": cantidad,
                    "factura": factura,
                    "estado": estado,
                },
            ))
    for fila in borrados:
        if str(fila["id"]) == id_destino:
            continue
        eventos.append((
            "eliminacion",
            str(fila["id"]),
            {
                "material": id_material,
                "fecha": fila["fecha"],
                "cantidad": fila["cantidad"],
                "estado": fila["estado"],
                "factura": fila.get("factura"),
            },
        ))
    return eventos
