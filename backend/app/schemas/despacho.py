from typing import List, Literal, Optional

from pydantic import BaseModel, Field, field_validator, model_validator

TipoDemanda = Literal["despacho", "stock_seguridad"]
DESTINO_STOCK_SEGURIDAD = "Stock de seguridad"


class DespachoItem(BaseModel):
    id_despacho: int
    id_producto: str
    empresa_destino: str
    anio: int
    mes: int
    cantidad: float
    observacion: Optional[str] = None
    tipo: TipoDemanda = "despacho"


class DespachoUpsert(BaseModel):
    id_producto: str = Field(..., min_length=1, max_length=30)
    empresa_destino: Optional[str] = Field(None, max_length=100)
    tipo: TipoDemanda = "despacho"
    anio: int = Field(..., ge=2000, le=2100)
    mes: int = Field(..., ge=1, le=12)
    cantidad: float = Field(..., ge=0)
    observacion: Optional[str] = Field(None, max_length=250)

    @field_validator("id_producto")
    @classmethod
    def _limpiar(cls, v: str) -> str:
        limpio = v.strip()
        if not limpio:
            raise ValueError("No puede estar vacío.")
        return limpio

    @model_validator(mode="after")
    def _destino_segun_tipo(self) -> "DespachoUpsert":
        if self.tipo == "stock_seguridad":
            self.empresa_destino = DESTINO_STOCK_SEGURIDAD
        elif not (self.empresa_destino or "").strip():
            raise ValueError("La empresa destino es obligatoria para un despacho.")
        else:
            self.empresa_destino = self.empresa_destino.strip()
        return self

    @field_validator("id_producto")
    @classmethod
    def _mayusculas(cls, v: str) -> str:
        return v.upper()


class DespachoUpsertBatch(BaseModel):
    items: List[DespachoUpsert] = Field(..., min_length=1)


class DespachoUpsertResult(BaseModel):
    guardados: int
    eliminados: int
    productos_no_encontrados: List[str]
