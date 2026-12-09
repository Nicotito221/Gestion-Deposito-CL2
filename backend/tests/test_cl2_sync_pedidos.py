from typing import Any, Dict, List, Optional, Tuple

import pytest

from app.services import cl2_sync_service as modulo
from app.services.cl2_sync_service import Cl2SyncService, agrupar_por_pedido, lotes


class CursorFalso:
    def __init__(self, ids: List[int]) -> None:
        self.ids = ids
        self.consultas: List[str] = []
        self._ultimo: List[Tuple[Any, ...]] = []

    def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> None:
        self.consultas.append(sql)
        self._ultimo = [(i,) for i in self.ids] if "FROM dbo.pedido" in sql else [(7,)]

    def fetchall(self) -> List[Tuple[Any, ...]]:
        return self._ultimo

    def fetchone(self) -> Optional[Tuple[Any, ...]]:
        return self._ultimo[0] if self._ultimo else None


class ConexionFalsa:
    def __init__(self, cursor: CursorFalso) -> None:
        self._cursor = cursor
        self.commits = 0

    def cursor(self) -> CursorFalso:
        return self._cursor

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        pass


@pytest.fixture
def servicio(monkeypatch: pytest.MonkeyPatch):
    def armar(ids: List[int], remitos: List[Dict[str, Any]]):
        cursor = CursorFalso(ids)
        monkeypatch.setattr(modulo, "get_db_connection", lambda: ConexionFalsa(cursor))
        svc = Cl2SyncService()
        pedidos_pedidos: List[str] = []
        aplicados: List[Tuple[int, List[str]]] = []

        def get_todo(tabla: str, params: str, orden: str) -> List[Dict[str, Any]]:
            pedidos_pedidos.append(f"{tabla}?{params}")
            filtro = params.split("id_pedido=in.(")[1].split(")")[0]
            ids_lote = [int(x) for x in filtro.split(",")]
            if tabla == "pedidos_cl2":
                return [{"id_pedido": i, "estado": "en_preparacion"} for i in ids_lote]
            return [r for r in remitos if r["id_pedido"] in ids_lote]

        def aplicar(cursor: Any, p: Dict[str, Any], rems: List[Dict[str, Any]], usuario: int) -> None:
            aplicados.append((int(p["id_pedido"]), [r["id_remito"] for r in rems]))

        monkeypatch.setattr(svc, "_get_todo", get_todo)
        monkeypatch.setattr(svc, "_aplicar_pedido_remoto", aplicar)
        return svc, pedidos_pedidos, aplicados

    return armar


def test_solo_pide_a_cl2_los_pedidos_abiertos_o_recientes_en_lotes(servicio):
    ids = list(range(1, 161))
    svc, consultas, aplicados = servicio(ids, [{"id_pedido": 3, "id_remito": "R3"}, {"id_pedido": 160, "id_remito": "R160"}])
    svc._aplicar_pedidos_remotos()

    assert len(consultas) == 4
    assert all("id_pedido=in.(" in c for c in consultas)
    assert not any("not.is.null" in c for c in consultas)
    assert [a[0] for a in aplicados] == ids
    assert dict(aplicados)[3] == ["R3"]
    assert dict(aplicados)[160] == ["R160"]
    assert dict(aplicados)[1] == []


def test_sin_pedidos_abiertos_no_consulta_cl2(servicio):
    svc, consultas, aplicados = servicio([], [])
    svc._aplicar_pedidos_remotos()
    assert consultas == []
    assert aplicados == []


def test_lotes_y_agrupado():
    assert lotes([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]
    assert agrupar_por_pedido([{"id_pedido": 1, "x": "a"}, {"id_pedido": None}, {"id_pedido": 1, "x": "b"}]) == {
        1: [{"id_pedido": 1, "x": "a"}, {"id_pedido": 1, "x": "b"}]
    }
