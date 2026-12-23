import re
from typing import Any, Iterator, List, Optional, Sequence, Tuple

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


MAX_TERMINOS_BUSQUEDA = 200
_SEPARADORES_BUSQUEDA = re.compile(r"[\s,;]+")


def terminos_busqueda(texto: str) -> List[str]:
    vistos: List[str] = []
    for termino in _SEPARADORES_BUSQUEDA.split(texto or ""):
        if termino and termino.upper() not in {v.upper() for v in vistos}:
            vistos.append(termino)
    return vistos[:MAX_TERMINOS_BUSQUEDA]


def _compactar(texto: str) -> str:
    return "".join(c for c in texto if c not in "- ")


def _sin_separadores(campo: str) -> str:
    return f"REPLACE(REPLACE({campo}, '-', ''), ' ', '')"


def condicion_busqueda(
    texto: Optional[str], campos_codigo: Sequence[str], campos_texto: Sequence[str] = ()
) -> Tuple[str, List[Any]]:
    completo = (texto or "").strip()
    if not completo:
        return "", []
    partes: List[str] = []
    params: List[Any] = []
    for campo in campos_codigo:
        partes += [f"{campo} LIKE ?", f"{_sin_separadores(campo)} LIKE ?"]
        params += [f"%{completo}%", f"%{_compactar(completo)}%"]
    for campo in campos_texto:
        partes.append(f"{campo} LIKE ?")
        params.append(f"%{completo}%")
    terminos = terminos_busqueda(completo)
    if len(terminos) > 1:
        for termino in terminos:
            for campo in campos_codigo:
                partes += [f"{campo} LIKE ?", f"{_sin_separadores(campo)} LIKE ?"]
                params += [f"%{termino}%", f"%{_compactar(termino)}%"]
    return "(" + " OR ".join(partes) + ")", params
