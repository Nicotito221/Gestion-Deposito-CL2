from typing import Any, Iterator, List, Sequence, Tuple

MAX_PARAMETROS_IN = 2000


def en_lotes(filas: Sequence[Sequence[Any]], plantilla: str) -> Iterator[Tuple[str, List[Any]]]:
    columnas = max(1, plantilla.count("?"))
    por_lote = max(1, min(1000, MAX_PARAMETROS_IN // columnas))
    for i in range(0, len(filas), por_lote):
        lote = filas[i:i + por_lote]
        yield ", ".join(plantilla for _ in lote), [v for fila in lote for v in fila]


def lotes_in(valores: Sequence[Any]) -> Iterator[Tuple[str, List[Any]]]:
    for i in range(0, len(valores), MAX_PARAMETROS_IN):
        lote = list(valores[i:i + MAX_PARAMETROS_IN])
        yield ",".join("?" for _ in lote), lote
