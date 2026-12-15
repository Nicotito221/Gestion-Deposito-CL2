import datetime
from decimal import Decimal
from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator

PALABRAS_SIN_ARRIBO = ("CANCEL", "SIN EMBARQUE", "NO SHIPMENT", "VESSEL OMITE")
FACTURAS_PROVISORIAS = ("SIN_FACTURA_SHIPMENT", "FACTURA_PROVISORIA")
VENTANA_DIAS_DEFAULT = 365


def estado_sin_arribo(estado: Optional[str]) -> bool:
    texto = (estado or "").upper()
    return any(p in texto for p in PALABRAS_SIN_ARRIBO)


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
    estado_tracking: Optional[str] = Field(None, max_length=255)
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
    disponible_desde: Optional[datetime.date] = None
    sin_eta: bool = False
    estado_tracking: Optional[str] = None
    detalles: List[ContenedorDetalleOut] = []


class PlanTraccionDetalleItem(BaseModel):
    id_contenedor: int
    numero_contenedor: Optional[str] = None
    fecha_asignada: datetime.date
    dia_semana: int = Field(..., ge=1, le=5)
    orden_dia: int = Field(1, ge=1)
    observaciones: Optional[str] = Field(None, max_length=255)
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
    contenedores_ya_confirmados: List[str] = []


class ConversionImportResult(BaseModel):
    total_filas: int
    insertados: int
    actualizados: int
    mensaje: str


class ShipmentImportResult(BaseModel):
    total_filas: int
    facturas_procesadas: int
    contenedores_procesados: int
    contenedores_fuera_ventana: int = 0
    mensaje: str


class PackingListImportResult(BaseModel):
    contenedores_procesados: int
    detalles_guardados: int
    piezas_sin_mapeo: int
    contenedores_confirmados_omitidos: int = 0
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
    stock_desde_rundown: bool = False
    consumo_diario_promedio: Decimal
    dias: List[MaterialRundownDiaOut]
    rescatada: bool = False
    quiebre_inevitable: bool = False
    sin_consumo: bool = False


class ResumenCriticidadOut(BaseModel):
    alerta_count: int
    critica_count: int
    segura_count: int
    quiebre_count: int
    sin_consumo_count: int = 0


class SimulacionRundownOut(BaseModel):
    fecha_inicio_semana: datetime.date
    fecha_fin_semana: datetime.date
    total_contenedores_asignados: int
    asignacion_por_dia: Dict[int, List[ContenedorOut]]
    filas: List[MaterialRundownFilaOut]
    resumen: ResumenCriticidadOut
    dias_no_laborables: List[datetime.date] = []
    umbral_alerta: float = 2.0
    umbral_critico: float = 4.0


class ProyeccionMensualFilaOut(BaseModel):
    id_material: str
    nombre_material: str
    origen: Optional[str] = None
    stock_desde_rundown: bool = False
    sin_consumo: bool = False
    consumo_diario_promedio: float
    stock_cierre: List[float]
    consumo: List[float]
    contenedores: List[float]
    otros_ingresos: List[float]
    previsualizacion: List[float] = []
    doh: List[Optional[float]]


class PrevisualizacionFacturaIn(BaseModel):
    id_factura: int = Field(..., ge=1)
    fecha: datetime.date


class FacturaPrevisualizableOut(BaseModel):
    id_factura: int
    numero_factura: str
    origen: Optional[str] = None
    contenedores: int
    piezas: int
    unidades: float
    eta: Optional[datetime.date] = None
    fecha_previsualizada: Optional[datetime.date] = None


class ProyeccionMensualOut(BaseModel):
    anio: int
    mes: int
    fechas: List[datetime.date]
    dias_no_laborables: List[datetime.date] = []
    contenedores_por_dia: List[int] = []
    previsualizaciones: List[FacturaPrevisualizableOut] = []
    filas: List[ProyeccionMensualFilaOut]
    umbral_alerta: float = 2.0
    umbral_critico: float = 4.0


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
    cantidad_min: Optional[int] = Field(None, ge=0)

    @model_validator(mode="after")
    def _minimo_valido(self) -> "ReglaTraccionOrigen":
        if self.cantidad_min is not None:
            if self.periodo != "DIARIO":
                raise ValueError("El mínimo solo se define en la regla diaria.")
            if self.cantidad_min > self.cantidad_max:
                raise ValueError("El mínimo diario no puede superar el máximo diario.")
        return self


class UsoMensualOrigen(BaseModel):
    origen: str
    anio: int
    mes: int
    cantidad: int


class VentanaOrigen(BaseModel):
    origen: str = Field(..., min_length=1, max_length=50)
    ventana_dias: int = Field(..., ge=1, le=3650)


class ReglasTraccionOut(BaseModel):
    reglas: List[ReglaTraccionOrigen]
    ventanas: List[VentanaOrigen] = []
    ventana_dias_default: int = VENTANA_DIAS_DEFAULT
    uso_mensual_externo: List[UsoMensualOrigen] = []


class ReglasTraccionUpdate(BaseModel):
    reglas: List[ReglaTraccionOrigen]
    ventanas: Optional[List[VentanaOrigen]] = None


MotivoDesactivacion = Literal["YA_TRACCIONADO", "RETENIDO", "OTRO"]


class DesactivarContenedoresIn(BaseModel):
    motivo: MotivoDesactivacion
    detalle: Optional[str] = Field(None, max_length=255)

    @model_validator(mode="after")
    def _detalle_si_es_otro(self) -> "DesactivarContenedoresIn":
        self.detalle = (self.detalle or "").strip() or None
        if self.motivo == "OTRO" and not self.detalle:
            raise ValueError("Con el motivo Otro hay que escribir el detalle.")
        return self


class CambioActivacionOut(BaseModel):
    contenedores: List[str]
    mensaje: str


class ContenedorGestionOut(BaseModel):
    id_contenedor: int
    numero_contenedor: str
    id_factura: int
    numero_factura: Optional[str] = None
    origen: Optional[str] = None
    fecha_arribo: Optional[datetime.date] = None
    desactivado: bool
    en_plan_confirmado: bool
    motivo: Optional[MotivoDesactivacion] = None
    detalle: Optional[str] = None
    usuario: Optional[str] = None
    fecha: Optional[datetime.datetime] = None
