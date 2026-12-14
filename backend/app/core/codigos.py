import re
from typing import Optional

_SEPARADORES = re.compile(r"[\s\-_]+")


def normalizar_codigo(valor: Optional[str]) -> str:
    if not valor:
        return ""
    return _SEPARADORES.sub("", valor.strip().upper())
