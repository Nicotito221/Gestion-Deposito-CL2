import datetime
from decimal import Decimal
from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class ContenedorPnConversionBase(BaseModel):
    pn_factura: str = Field(..., max_length=100)
    id_material: Optional[str] = Field(None, max_length=100)
    sd: Optional[str] = Field(None, max_length=50)
    origen: Optional[str] = Field(None, max_length=50)
    activo: bool = True


class ContenedorPnConversionCreate(ContenedorPnConversionBase):
    pass


class ContenedorPnConversionOut(ContenedorPnConversionBase):
    model_config = ConfigDict(from_attributes=True)

    id_conversion: int
    fecha_creacion: str
    fecha_actualizacion: Optional[str] = None


class ContenedorFacturaBase(BaseModel):
    numero_factura: str = Field(..., max_length=100)
    origen: Optional[str] = Field(None, max_length=50)
    fecha_arribo_pais: Optional[datetime.date] = None
    arribada: bool = False
    estado_tracking: Optional[str] = Field(None, max_length=50)
    vessel: Optional[str] = Field(None, max_length=150)
    orden_compra: Optional[str] = Field(None, max_length=100)
    observaciones: Optional[str] = Field(None, max_length=255)


class ContenedorFacturaOut(ContenedorFacturaBase):
    model_config = ConfigDict(from_attributes=True)

    id_factura: int
    fecha_creacion: str
    fecha_actualizacion: Optional[str] = None


class ContenedorDetalleBase(BaseModel):
    pn_factura: str = Field(..., max_length=100)
    id_material: Optional[str] = Field(None, max_length=100)
    cantidad: Decimal = Field(..., ge=0)


class ContenedorDetalleOut(ContenedorDetalleBase):
    model_config = ConfigDict(from_attributes=True)

    id_detalle: int
    id_contenedor: int


class ContenedorOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_contenedor: int
    numero_contenedor: str
    codigo_secundario: Optional[str] = None
    id_factura: int
    numero_factura: Optional[str] = None
    origen: Optional[str] = None
    estado_operativo: str
    fecha_arribo_pais: Optional[datetime.date] = None
    arribada: bool = False
    detalles: List[ContenedorDetalleOut] = []


class PlanTraccionDetalleItem(BaseModel):
    id_contenedor: int
    numero_contenedor: Optional[str] = None
    fecha_asignada: datetime.date
    dia_semana: int = Field(..., ge=1, le=5)
    orden_dia: int = Field(1, ge=1)
    observaciones: Optional[str] = None
    origen: Optional[str] = None


class PlanTraccionSemanalCreate(BaseModel):
    anio: int
    semana: int
    origen: str = Field(..., min_length=1, max_length=50)
    fecha_inicio_semana: datetime.date
    fecha_fin_semana: datetime.date
    detalles: List[PlanTraccionDetalleItem] = []


class PlanTraccionSemanalOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_plan: int
    anio: int
    semana: int
    origen: Optional[str] = None
    fecha_inicio_semana: datetime.date
    fecha_fin_semana: datetime.date
    estado: str
    id_usuario_creacion: Optional[int] = None
    id_usuario_confirmacion: Optional[int] = None
    fecha_creacion: str
    fecha_confirmacion: Optional[str] = None
    detalles: List[PlanTraccionDetalleItem] = []


class ConversionImportResult(BaseModel):
    total_filas: int
    insertados: int
    actualizados: int
    mensaje: str


class ShipmentImportResult(BaseModel):
    total_filas: int
    facturas_procesadas: int
    contenedores_procesados: int
    mensaje: str


class PackingListImportResult(BaseModel):
    contenedores_procesados: int
    detalles_guardados: int
    piezas_sin_mapeo: int
    mensaje: str


class MaterialRundownDiaOut(BaseModel):
    fecha: datetime.date
    dia_semana: int
    stock_inicial: Decimal
    ingreso_contenedores: Decimal
    ingreso_rundown: Decimal = Decimal("0")
    consumo: Decimal
    stock_cierre: Decimal
    doh: float
    criticidad: str


class MaterialRundownFilaOut(BaseModel):
    id_material: str
    nombre_material: str
    unidad: str
    origen: Optional[str] = None
    stock_actual: Decimal
    consumo_diario_promedio: Decimal
    dias: List[MaterialRundownDiaOut]
    rescatada: bool = False
    quiebre_inevitable: bool = False


class ResumenCriticidadOut(BaseModel):
    alerta_count: int
    critica_count: int
    segura_count: int
    quiebre_count: int


class SimulacionRundownOut(BaseModel):
    fecha_inicio_semana: datetime.date
    fecha_fin_semana: datetime.date
    total_contenedores_asignados: int
    asignacion_por_dia: Dict[int, List[ContenedorOut]]
    filas: List[MaterialRundownFilaOut]
    resumen: ResumenCriticidadOut


class SimularPlanRequest(BaseModel):
    fecha_lunes: datetime.date
    asignacion: Dict[int, List[int]] = {}
    origen: Optional[str] = None


class SugerirPlanRequest(BaseModel):
    fecha_lunes: datetime.date
    origen: Optional[str] = None
    arribados_only: bool = True


PeriodoTraccion = Literal["DIARIO", "SEMANAL", "MENSUAL"]


class ReglaTraccionOrigen(BaseModel):
    origen: str = Field(..., min_length=1, max_length=50)
    periodo: PeriodoTraccion
    cantidad_max: int = Field(..., ge=1)


class UsoMensualOrigen(BaseModel):
    origen: str
    anio: int
    mes: int
    cantidad: int


class ReglasTraccionOut(BaseModel):
    reglas: List[ReglaTraccionOrigen]
    uso_mensual_externo: List[UsoMensualOrigen] = []


class ReglasTraccionUpdate(BaseModel):
    reglas: List[ReglaTraccionOrigen]
