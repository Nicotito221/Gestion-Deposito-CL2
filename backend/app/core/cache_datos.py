import itertools
import threading

_METODOS_QUE_ESCRIBEN = {"POST", "PUT", "PATCH", "DELETE"}
_RUTAS_SOLO_LECTURA = ("/api/contenedores/simular", "/api/contenedores/sugerir", "/api/auth/")

_lock = threading.Lock()
_contador = itertools.count(1)
_version = 0


def version_datos() -> int:
    return _version


def marcar_cambio_datos() -> None:
    global _version
    with _lock:
        _version = next(_contador)


def pedido_modifica_datos(metodo: str, ruta: str, estado: int) -> bool:
    if metodo.upper() not in _METODOS_QUE_ESCRIBEN or estado >= 400:
        return False
    return not ruta.startswith(_RUTAS_SOLO_LECTURA)
