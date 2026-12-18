import datetime
import re
from typing import Any, Callable, Dict, List, Optional
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from fastapi.concurrency import run_in_threadpool

from app.core.auth_deps import id_usuario_de, require_editor_planificacion
from app.core.errors import error_interno
from app.schemas.contenedor import (
    CambioActivacionOut,
    ContenedorGestionOut,
    DesactivarContenedoresIn,
    FacturaPrevisualizableOut,
    PrevisualizacionFacturaIn,
    ProyeccionMensualOut,
    ContenedorOut,
    ContenedorPnConversionCreate,
    ContenedorPnConversionOut,
    ConversionImportResult,
    PackingListImportResult,
    PlanTraccionSemanalCreate,
    PlanTraccionSemanalOut,
    ReglasTraccionOut,
    ReglasTraccionUpdate,
    ShipmentImportResult,
    SimulacionRundownOut,
    SimularPlanRequest,
    SugerirPlanRequest,
)
from app.services.contenedor_service import ContenedorService

router = APIRouter(prefix="/api/contenedores", tags=["Contenedores"])
_service = ContenedorService()

MAX_ARCHIVO_BYTES = 25 * 1024 * 1024


def get_contenedor_service() -> ContenedorService:
    return _service


def _usuario_obligatorio(current_user: Dict[str, Any]) -> int:
    id_usuario = id_usuario_de(current_user)
    if id_usuario is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="La sesión no identifica al usuario.")
    return id_usuario


async def _leer_archivo(file: UploadFile) -> bytes:
    contenido = await file.read(MAX_ARCHIVO_BYTES + 1)
    if len(contenido) > MAX_ARCHIVO_BYTES:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail="El archivo supera los 25 MB.")
    return contenido


@router.post("/inspect-sheets", response_model=List[str])
async def inspect_sheets(
    file: UploadFile = File(...),
    _: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> List[str]:
    content = await _leer_archivo(file)
    try:
        return await run_in_threadpool(service.inspect_excel_sheets, content)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"No se pudo leer el archivo como Excel: {type(e).__name__}.",
        )


@router.post("/importar-conversion", response_model=ConversionImportResult)
async def importar_conversion(
    file: UploadFile = File(...),
    origen: Optional[str] = Form(None, max_length=50),
    current_user: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> ConversionImportResult:
    content = await _leer_archivo(file)
    filename = file.filename or "conversion.csv"
    try:
        return await run_in_threadpool(
            service.import_conversion, content, filename, origen, id_usuario_de(current_user)
        )
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise error_interno("Error al importar la conversión de Part Numbers", e)


@router.post("/importar-shipment", response_model=ShipmentImportResult)
async def importar_shipment(
    file: UploadFile = File(...),
    sheet_name: Optional[str] = Form(None),
    origen: Optional[str] = Form(None, max_length=50),
    hojas: Optional[str] = Form(None),
    current_user: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> ShipmentImportResult:
    content = await _leer_archivo(file)
    filename = file.filename or "shipment.xlsx"
    lista_hojas = [h.strip() for h in hojas.split(",") if h.strip()] if hojas else None
    try:
        return await run_in_threadpool(
            service.import_shipment, content, filename, sheet_name, origen, lista_hojas, id_usuario_de(current_user)
        )
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise error_interno("Error al importar el V-T Shipment", e)


@router.post("/importar-packing-list", response_model=PackingListImportResult)
async def importar_packing_list(
    file: UploadFile = File(...),
    origen: Optional[str] = Form(None, max_length=50),
    current_user: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> PackingListImportResult:
    content = await _leer_archivo(file)
    filename = file.filename or "inbound_plan.xlsx"
    try:
        return await run_in_threadpool(
            service.import_packing_list, content, filename, origen, id_usuario_de(current_user)
        )
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise error_interno("Error al importar el Inbound Plan", e)


@router.get("/disponibles", response_model=List[ContenedorOut])
def get_contenedores_disponibles(
    arribados_only: bool = Query(True),
    origen: Optional[str] = Query(None, max_length=50),
    anio: Optional[int] = Query(None, ge=2000, le=2100),
    semana: Optional[int] = Query(None, ge=1, le=53),
    _: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> List[ContenedorOut]:
    try:
        return service.get_contenedores_disponibles(
            arribados_only=arribados_only,
            origen=origen,
            anio=anio,
            semana=semana,
        )
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))


@router.get("/conversiones", response_model=List[ContenedorPnConversionOut])
def get_conversiones(
    origen: Optional[str] = Query(None, max_length=50),
    _: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> List[ContenedorPnConversionOut]:
    return service.get_pn_conversions(origen=origen)


@router.post("/conversiones", response_model=Dict[str, int])
def save_conversion(
    data: ContenedorPnConversionCreate,
    _: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> Dict[str, int]:
    return service.save_pn_conversion(data)


@router.post("/simular", response_model=SimulacionRundownOut)
def simular_plan(
    req: SimularPlanRequest,
    tareas: BackgroundTasks,
    _: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> SimulacionRundownOut:
    try:
        resultado = service.simular_plan_semanal(
            fecha_lunes=req.fecha_lunes,
            asignacion_contenedores=req.asignacion,
            origen=req.origen,
        )
        tareas.add_task(service.precalentar_horizonte)
        return resultado
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise error_interno("Error al simular el plan semanal", e)


@router.get("/proyeccion-mensual", response_model=ProyeccionMensualOut)
def get_proyeccion_mensual(
    tareas: BackgroundTasks,
    anio: int = Query(..., ge=2000, le=2100),
    mes: int = Query(..., ge=1, le=12),
    origen: Optional[str] = Query(None, max_length=50),
    incluir_previsualizacion: bool = Query(True),
    _: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> ProyeccionMensualOut:
    try:
        resultado = service.proyeccion_mensual(anio, mes, origen, incluir_previsualizacion)
        tareas.add_task(service.precalentar_horizonte)
        return resultado
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise error_interno("Error al calcular la proyección mensual", e)


@router.get("/previsualizacion/facturas", response_model=List[FacturaPrevisualizableOut])
def get_facturas_previsualizables(
    origen: Optional[str] = Query(None, max_length=50),
    _: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> List[FacturaPrevisualizableOut]:
    try:
        return service.listar_facturas_previsualizables(origen)
    except Exception as e:
        raise error_interno("Error al consultar las facturas para previsualizar", e)


@router.put("/previsualizacion", response_model=FacturaPrevisualizableOut)
def put_previsualizacion(
    req: PrevisualizacionFacturaIn,
    current_user: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> FacturaPrevisualizableOut:
    try:
        return service.guardar_previsualizacion(req.id_factura, req.fecha, id_usuario_de(current_user))
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise error_interno("Error al guardar la previsualización", e)


@router.delete("/previsualizacion/{id_factura}", status_code=status.HTTP_204_NO_CONTENT)
def delete_previsualizacion(
    id_factura: int,
    current_user: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> Response:
    try:
        if not service.quitar_previsualizacion(id_factura, id_usuario_de(current_user)):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="La factura no estaba previsualizada.")
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except HTTPException:
        raise
    except Exception as e:
        raise error_interno("Error al quitar la previsualización", e)


@router.get("/gestion", response_model=List[ContenedorGestionOut])
def get_gestion_contenedores(
    origen: Optional[str] = Query(None, max_length=50),
    _: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> List[ContenedorGestionOut]:
    try:
        return service.listar_gestion(origen)
    except Exception as e:
        raise error_interno("Error al listar los contenedores", e)


def _cambiar_activacion(accion: Callable[[], CambioActivacionOut], mensaje_error: str) -> CambioActivacionOut:
    try:
        return accion()
    except LookupError as le:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(le))
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(ve))
    except Exception as e:
        raise error_interno(mensaje_error, e)


@router.post("/facturas/{id_factura}/desactivar", response_model=CambioActivacionOut)
def desactivar_factura(
    id_factura: int,
    datos: DesactivarContenedoresIn,
    current_user: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> CambioActivacionOut:
    return _cambiar_activacion(
        lambda: service.desactivar_factura(id_factura, datos, id_usuario_de(current_user)),
        "Error al desactivar la factura",
    )


@router.post("/facturas/{id_factura}/reactivar", response_model=CambioActivacionOut)
def reactivar_factura(
    id_factura: int,
    current_user: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> CambioActivacionOut:
    return _cambiar_activacion(
        lambda: service.reactivar_factura(id_factura, id_usuario_de(current_user)),
        "Error al reactivar la factura",
    )


@router.post("/{id_contenedor}/desactivar", response_model=CambioActivacionOut)
def desactivar_contenedor(
    id_contenedor: int,
    datos: DesactivarContenedoresIn,
    current_user: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> CambioActivacionOut:
    return _cambiar_activacion(
        lambda: service.desactivar_contenedores([id_contenedor], datos, id_usuario_de(current_user)),
        "Error al desactivar el contenedor",
    )


@router.post("/{id_contenedor}/reactivar", response_model=CambioActivacionOut)
def reactivar_contenedor(
    id_contenedor: int,
    current_user: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> CambioActivacionOut:
    return _cambiar_activacion(
        lambda: service.reactivar_contenedores([id_contenedor], id_usuario_de(current_user)),
        "Error al reactivar el contenedor",
    )


@router.post("/sugerir", response_model=SimulacionRundownOut)
def sugerir_plan(
    req: SugerirPlanRequest,
    _: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> SimulacionRundownOut:
    try:
        return service.sugerir_plan_semanal(
            fecha_lunes=req.fecha_lunes,
            origen=req.origen,
            arribados_only=req.arribados_only,
        )
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise error_interno("Error al generar la sugerencia automática", e)


@router.get("/reglas-traccion", response_model=ReglasTraccionOut)
def get_reglas_traccion(
    fecha_lunes: Optional[datetime.date] = Query(None),
    _: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> ReglasTraccionOut:
    return service.obtener_reglas_traccion(fecha_lunes)


@router.put("/reglas-traccion", response_model=ReglasTraccionOut)
def put_reglas_traccion(
    req: ReglasTraccionUpdate,
    current_user: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> ReglasTraccionOut:
    try:
        return service.guardar_reglas_traccion(req.reglas, req.ventanas, id_usuario_de(current_user))
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))


@router.get("/plan", response_model=Optional[PlanTraccionSemanalOut])
def get_plan(
    anio: int = Query(..., ge=2000, le=2100),
    semana: int = Query(..., ge=1, le=53),
    origen: str = Query(..., min_length=1, max_length=50),
    _: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> Optional[PlanTraccionSemanalOut]:
    return service.obtener_plan_semanal(anio=anio, semana=semana, origen=origen)


@router.get("/planes", response_model=List[PlanTraccionSemanalOut])
def get_planes_semana(
    anio: int = Query(..., ge=2000, le=2100),
    semana: int = Query(..., ge=1, le=53),
    _: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> List[PlanTraccionSemanalOut]:
    return service.obtener_planes_semana(anio=anio, semana=semana)


@router.post("/guardar-plan", response_model=PlanTraccionSemanalOut)
def guardar_plan(
    plan: PlanTraccionSemanalCreate,
    current_user: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> PlanTraccionSemanalOut:
    id_usuario = _usuario_obligatorio(current_user)
    try:
        return service.guardar_plan_semanal(plan=plan, id_usuario=id_usuario)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise error_interno("Error al guardar el plan", e)


@router.put("/modificar-plan", response_model=PlanTraccionSemanalOut)
def modificar_plan_confirmado(
    plan: PlanTraccionSemanalCreate,
    current_user: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> PlanTraccionSemanalOut:
    id_usuario = _usuario_obligatorio(current_user)
    try:
        return service.modificar_plan_confirmado(plan=plan, id_usuario=id_usuario)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(ve))
    except Exception as e:
        raise error_interno("Error al modificar el plan confirmado", e)


@router.post("/confirmar-plan/{id_plan}")
def confirmar_plan(
    id_plan: int,
    current_user: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> Dict[str, object]:
    id_usuario = _usuario_obligatorio(current_user)
    try:
        success = service.confirmar_plan_semanal(id_plan=id_plan, id_usuario=id_usuario)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(ve))
    except Exception as e:
        raise error_interno("Error al confirmar el plan", e)
    if not success:
        if service.repo.get_cabecera_plan(id_plan) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"El plan {id_plan} no existe.")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"El plan {id_plan} ya estaba confirmado.")
    return {"ok": True, "mensaje": f"Plan {id_plan} confirmado exitosamente."}


@router.get("/plan/exportar-excel")
def exportar_plan_excel(
    anio: int = Query(..., ge=2000, le=2100),
    semana: int = Query(..., ge=1, le=53),
    origen: Optional[str] = Query(None, max_length=50),
    _: Dict[str, Any] = Depends(require_editor_planificacion),
    service: ContenedorService = Depends(get_contenedor_service),
) -> Response:
    try:
        content, filename = service.generar_excel_plan_semanal(anio=anio, semana=semana, origen=origen)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))
    except Exception as e:
        raise error_interno("Error al generar la exportación Excel del plan", e)
    nombre_seguro = re.sub(r"[^A-Za-z0-9_.-]", "_", filename)
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="{nombre_seguro}"',
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )
