from dataclasses import dataclass, field
from decimal import Decimal
from typing import Dict, List, Optional


@dataclass(slots=True)
class MaterialRecord:
    id_material: str
    nombre: str
    unidad: str = "UN"


@dataclass(slots=True)
class BomRelationRecord:
    id_producto_raiz: str
    id_padre: str
    id_hijo: str
    cantidad: Decimal
    unidad: str
    nivel: int
    orden: int


@dataclass(slots=True)
class BomComponenteDirecto:
    id_hijo: str
    cantidad: Decimal
    unidad: str


@dataclass(slots=True)
class BomParseResult:
    materiales: Dict[str, MaterialRecord]
    relaciones: List[BomRelationRecord]
    total_lineas_archivo: int
    hijos_por_padre: Dict[str, List[BomComponenteDirecto]] = field(default_factory=dict)
    sd_raices: List["SdSetRecord"] = field(default_factory=list)
    formato_con_sd: bool = False


@dataclass(slots=True)
class SdSetRecord:
    codigo_sd: str
    id_set: str
    descripcion_sd: str
    cantidad: Decimal
    unidad: str


@dataclass(slots=True)
class SdParseResult:
    materiales: Dict[str, MaterialRecord]
    sd_sets: List[SdSetRecord]
    set_productos: Dict[str, List[BomComponenteDirecto]]
    total_lineas_archivo: int


@dataclass(slots=True)
class BomImportResult:
    id_version: int
    nombre_archivo: str
    total_lineas_procesadas: int
    nuevos_materiales_registrados: int
    total_relaciones_creadas: int
    tiempo_segundos: float
    mensaje: str
    total_sd: int = 0


from pydantic import BaseModel, ConfigDict, Field, field_validator


class BomExtensionItem(BaseModel):
    id_extension: int
    id_padre: str
    nombre_padre: str
    id_hijo: str
    nombre_hijo: str
    cantidad: float
    unidad: str
    observacion: Optional[str] = None
    es_baja: bool = False


def _normalizar_codigo(v: str) -> str:
    limpio = v.strip().upper()
    if not limpio:
        raise ValueError("El código no puede estar vacío.")
    return limpio


class BomBajaInput(BaseModel):
    id_padre: str = Field(..., min_length=1, max_length=30)
    id_hijo: str = Field(..., min_length=1, max_length=30)
    observacion: Optional[str] = Field(None, max_length=250)

    @field_validator("id_padre", "id_hijo")
    @classmethod
    def _codigo(cls, v: str) -> str:
        return _normalizar_codigo(v)


class BomReemplazoInput(BaseModel):
    id_padre: str = Field(..., min_length=1, max_length=30)
    id_hijo_actual: str = Field(..., min_length=1, max_length=30)
    id_hijo_nuevo: str = Field(..., min_length=1, max_length=30)
    nombre_hijo_nuevo: Optional[str] = Field(None, max_length=100)
    cantidad: float = Field(..., gt=0)
    unidad: str = Field("UN", min_length=1, max_length=10)
    observacion: Optional[str] = Field(None, max_length=250)

    @field_validator("id_padre", "id_hijo_actual", "id_hijo_nuevo")
    @classmethod
    def _codigo(cls, v: str) -> str:
        return _normalizar_codigo(v)

    @field_validator("unidad")
    @classmethod
    def _unidad(cls, v: str) -> str:
        return v.strip().upper() or "UN"


class BomExtensionUpsert(BaseModel):
    id_padre: str = Field(..., min_length=1, max_length=30)
    nombre_padre: Optional[str] = Field(None, max_length=100)
    id_hijo: str = Field(..., min_length=1, max_length=30)
    nombre_hijo: Optional[str] = Field(None, max_length=100)
    cantidad: float = Field(..., ge=0)
    unidad: str = Field("UN", min_length=1, max_length=10)
    observacion: Optional[str] = Field(None, max_length=250)

    @field_validator("id_padre", "id_hijo")
    @classmethod
    def _codigo(cls, v: str) -> str:
        return _normalizar_codigo(v)

    @field_validator("unidad")
    @classmethod
    def _unidad(cls, v: str) -> str:
        return v.strip().upper() or "UN"


class BomExtensionResult(BaseModel):
    ok: bool
    filas_explosion: int


class BomExtensionImportResult(BaseModel):
    nombre_archivo: str
    productos_importados: int
    lineas_importadas: int
    nuevos_materiales_registrados: int
    filas_explosion: int


class SdSetImportResult(BaseModel):
    nombre_archivo: str
    total_sd: int
    total_sets: int
    total_set_producto: int
    nuevos_materiales_registrados: int
    filas_explosion: int
    sets_sin_estructura: List[str]
    productos_sin_bom: List[str]


class BomVersionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_version: int
    nombre_archivo: str
    fecha_importacion: str
    total_lineas: int
    es_vigente: bool
    observacion: Optional[str] = None


class BomEstructuraItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_bom: int
    id_version: int
    nivel: int
    id_producto_raiz: str
    id_padre: str
    id_hijo: str
    descripcion_hijo: Optional[str] = None
    cantidad: float
    unidad: str
    orden: int
    id_extension: Optional[int] = None
    cantidad_corregida: Optional[float] = None
    unidad_corregida: Optional[str] = None
    dado_de_baja: bool = False
    observacion_correccion: Optional[str] = None


class BomEstructuraResponse(BaseModel):
    id_version: Optional[int] = None
    nombre_archivo: Optional[str] = None
    total: int = 0
    items: List[BomEstructuraItemOut] = []


class SetComponenteOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_set_componente: int
    sector: Optional[str] = None
    sd: Optional[str] = None
    codigo_tasa: str
    codigo_sap_padre: str
    id_material_hijo: str
    descripcion_hijo: Optional[str] = None
    cantidad: float
    unidad: str = "UN"
    activo: bool = True


class SetComponenteCreate(BaseModel):
    sector: Optional[str] = None
    sd: Optional[str] = None
    codigo_tasa: str = Field(min_length=1, max_length=50)
    codigo_sap_padre: str = Field(min_length=1, max_length=50)
    id_material_hijo: str = Field(min_length=1, max_length=50)
    cantidad: float = Field(gt=0)
    unidad: str = Field(default="UN", max_length=10)

    @field_validator("sector", mode="before")
    @classmethod
    def sanitize_sector(cls, v: Optional[str]) -> Optional[str]:
        if isinstance(v, str) and v.strip().lower() == "amnrest":
            return "Armrest"
        return v


class SetComponenteUpdate(BaseModel):
    sector: Optional[str] = None
    sd: Optional[str] = None
    codigo_tasa: Optional[str] = Field(default=None, max_length=50)
    codigo_sap_padre: Optional[str] = Field(default=None, max_length=50)
    id_material_hijo: Optional[str] = Field(default=None, max_length=50)
    cantidad: Optional[float] = Field(default=None, gt=0)
    unidad: Optional[str] = Field(default=None, max_length=10)
    activo: Optional[bool] = None

    @field_validator("sector", mode="before")
    @classmethod
    def sanitize_sector(cls, v: Optional[str]) -> Optional[str]:
        if isinstance(v, str) and v.strip().lower() == "amnrest":
            return "Armrest"
        return v


