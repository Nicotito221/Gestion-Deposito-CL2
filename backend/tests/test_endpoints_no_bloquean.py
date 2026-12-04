import asyncio
import io
import time
from typing import Any, List

from starlette.datastructures import UploadFile

from app.routers.ingreso import parse_invoice_document
from app.routers.rundown import preview_plan_semanal

DEMORA = 0.4


class ParserLento:
    def parse_pdf_invoice(self, content: bytes, filename: Any) -> str:
        time.sleep(DEMORA)
        return "ok"


class RundownLento:
    def preview_plan_semanal(self, id_seccion: int, contents: bytes, override: Any) -> str:
        time.sleep(DEMORA)
        return "ok"


async def _ticks_mientras(corrutina: Any) -> int:
    ticks: List[int] = []

    async def latir() -> None:
        while True:
            ticks.append(1)
            await asyncio.sleep(0.01)

    latido = asyncio.create_task(latir())
    resultado = await corrutina
    latido.cancel()
    assert resultado == "ok"
    return len(ticks)


def _archivo(nombre: str) -> UploadFile:
    return UploadFile(file=io.BytesIO(b"contenido"), filename=nombre)


def test_parsear_pdf_no_frena_al_resto_de_la_api():
    ticks = asyncio.run(_ticks_mientras(parse_invoice_document(file=_archivo("f.pdf"), _={}, parser_service=ParserLento())))
    assert ticks >= 10


def test_previsualizar_plan_semanal_no_frena_al_resto_de_la_api():
    ticks = asyncio.run(_ticks_mientras(preview_plan_semanal(
        id_seccion=1, file=_archivo("p.xlsx"), override_fecha_inicio=None, service=RundownLento()
    )))
    assert ticks >= 10
