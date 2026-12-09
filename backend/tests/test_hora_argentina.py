import re
from pathlib import Path
from typing import List

APP = Path(__file__).resolve().parents[1] / "app"
PROHIBIDOS = re.compile(
    r"\b(SYSUTCDATETIME|GETUTCDATE|GETDATE|SYSDATETIME|CURRENT_TIMESTAMP)\b(?!OFFSET)"
    r"|datetime\.now\(\)|datetime\.utcnow\(|date\.today\(\)",
    re.IGNORECASE,
)


def _usos_prohibidos() -> List[str]:
    hallados: List[str] = []
    for archivo in APP.rglob("*.py"):
        for n, linea in enumerate(archivo.read_text(encoding="utf-8").splitlines(), start=1):
            if PROHIBIDOS.search(linea):
                hallados.append(f"{archivo.relative_to(APP)}:{n}: {linea.strip()}")
    return hallados


def test_el_codigo_solo_usa_hora_argentina():
    assert _usos_prohibidos() == []


def test_la_expresion_de_hora_argentina_no_se_marca_como_prohibida():
    assert not PROHIBIDOS.search("CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)")
    assert PROHIBIDOS.search("fecha = SYSUTCDATETIME()")
