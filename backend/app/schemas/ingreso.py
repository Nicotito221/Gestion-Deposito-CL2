from datetime import date, datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator


class IngresoDetalleCreate(BaseModel):
    id_material: str
    cantidad_facturada: float = Field(gt=0, description="Cantidad facturada en unidad del material")
    observacion: Optional[str] = None


class IngresoCreate(BaseModel):
    id_proveedor: int
    numero_factura: str = Field(min_length=1, max_length=100)
    orden_compra: Optional[str] = Field(default=None, max_length=100)
    fecha_emision: Optional[date] = None
    observacion: Optional[str] = None
    confirmar_inmediato: bool = False
    fecha_recepcion: Optional[date] = None
    fecha_estimada_llegada: Optional[date] = None
    tipo_via: Optional[Literal["Maritimo", "Aereo", "Local"]] = None
    items: List[IngresoDetalleCreate] = Field(min_length=1)

    @model_validator(mode="after")
    def sin_materiales_repetidos(self) -> "IngresoCreate":
        vistos: set[str] = set()
        for it in self.items:
            clave = it.id_material.strip()
            if clave in vistos:
                raise ValueError(f"Material repetido en la factura: {clave}")
            vistos.add(clave)
        return self

    @model_validator(mode="after")
    def exigir_llegada_si_pendiente(self) -> "IngresoCreate":
        if not self.confirmar_inmediato and (self.fecha_estimada_llegada is None or self.tipo_via is None):
            raise ValueError("La fecha estimada de llegada y la vía son obligatorias para un ingreso pendiente")
        return self


class IngresoRecepcionItem(BaseModel):
    id_material: str
    cantidad_recibida: float = Field(ge=0, description="Cantidad efectivamente recibida en depósito")
    conforme: bool = True
    observacion: Optional[str] = None


class IngresoConfirmarRecepcion(BaseModel):
    fecha_recepcion: Optional[date] = None
    observacion: Optional[str] = None
    items: List[IngresoRecepcionItem] = Field(min_length=1)


class IngresoDetalleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_ingreso_detalle: int
    id_material: str
    nombre_material: Optional[str] = None
    unidad: str = "UN"
    cantidad_facturada: float
    cantidad_recibida: Optional[float] = None
    conforme: bool = True
    observacion: Optional[str] = None
    cantidad_faltante: float = 0.0


class IngresoOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id_ingreso: int
    id_proveedor: int
    nombre_proveedor: Optional[str] = None
    codigo_proveedor: Optional[str] = None
    deposito_en_planta: bool = False
    numero_factura: str
    orden_compra: Optional[str] = None
    estado: str
    fecha_emision: Optional[date] = None
    fecha_recepcion: Optional[datetime] = None
    id_usuario_creacion: Optional[int] = None
    usuario_creacion: Optional[str] = None
    id_usuario_recepcion: Optional[int] = None
    usuario_recepcion: Optional[str] = None
    observacion: Optional[str] = None
    fecha_estimada_llegada: Optional[date] = None
    tipo_via: Optional[str] = None
    cantidad_faltante: float = 0.0
    total_items: int = 0
    items: List[IngresoDetalleOut] = []


class ParsedInvoiceItem(BaseModel):
    id_material: str
    nombre_material: Optional[str] = None
    unidad: Optional[str] = None
    cantidad_facturada: float
    confianza: float = 1.0
    linea_origen: Optional[str] = None


class ParsedInvoiceResult(BaseModel):
    id_proveedor: Optional[int] = None
    nombre_proveedor: Optional[str] = None
    codigo_proveedor: Optional[str] = None
    numero_factura: Optional[str] = None
    orden_compra: Optional[str] = None
    fecha_emision: Optional[str] = None
    items: List[ParsedInvoiceItem] = []
    total_paginas: int = 1
    warnings: List[str] = []
    debug_log_file: Optional[str] = None

