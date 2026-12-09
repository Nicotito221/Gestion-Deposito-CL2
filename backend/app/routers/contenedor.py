import datetime
from typing import Dict, List, Optional
from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Query, Response, UploadFile, status

from app.core.security import verify_access_token
from app.schemas.contenedor import (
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

ROLES_PERMITIDOS = {"analista", "jefe", "administrador", "gerente"}


def get_contenedor_service() -> ContenedorService:
    return _service


def require_authorized_user(authorization: Optional[str] = Header(None)) -> Dict[str, object]:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de autenticación requerido.",
        )
    token = authorization.split("Bearer ", 1)[1].strip()
    payload = verify_access_token(token)
    if not payload:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token inválido o expirado.",
        )
    rol = str(payload.get("rol", "")).lower()
    if rol not in ROLES_PERMITIDOS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permisos insuficientes para el módulo de contenedores.",
        )
    return payload


@router.post("/inspect-sheets", response_model=List[str])
async def inspect_sheets(
    file: UploadFile = File(...),
    _: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> List[str]:
    content = await file.read()
    try:
        return service.inspect_excel_sheets(content)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Error al inspeccionar hojas del archivo: {str(e)}",
        )


@router.post("/importar-conversion", response_model=ConversionImportResult)
async def importar_conversion(
    file: UploadFile = File(...),
    origen: Optional[str] = Form(None),
    _: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> ConversionImportResult:
    content = await file.read()
    filename = file.filename or "conversion.csv"
    try:
        return service.import_conversion(content, filename, default_origen=origen)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Error al importar conversión de Part Numbers: {str(e)}",
        )


@router.post("/importar-shipment", response_model=ShipmentImportResult)
async def importar_shipment(
    file: UploadFile = File(...),
    sheet_name: Optional[str] = Form(None),
    origen: Optional[str] = Form(None),
    hojas: Optional[str] = Form(None),
    _: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> ShipmentImportResult:
    content = await file.read()
    filename = file.filename or "shipment.xlsx"
    lista_hojas = [h.strip() for h in hojas.split(",") if h.strip()] if hojas else None
    try:
        return service.import_shipment(content, filename, sheet_name=sheet_name, origen=origen, hojas=lista_hojas)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Error al importar shipment: {str(e)}",
        )


@router.post("/importar-packing-list", response_model=PackingListImportResult)
async def importar_packing_list(
    file: UploadFile = File(...),
    origen: Optional[str] = Form(None),
    _: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> PackingListImportResult:
    content = await file.read()
    filename = file.filename or "inbound_plan.xlsx"
    try:
        return service.import_packing_list(content, filename, default_origen=origen)
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Error al importar packing list de contenedores: {str(e)}",
        )


@router.get("/disponibles", response_model=List[ContenedorOut])
def get_contenedores_disponibles(
    arribados_only: bool = Query(True),
    origen: Optional[str] = Query(None),
    anio: Optional[int] = Query(None),
    semana: Optional[int] = Query(None),
    _: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> List[ContenedorOut]:
    return service.get_contenedores_disponibles(
        arribados_only=arribados_only,
        origen=origen,
        anio=anio,
        semana=semana,
    )


@router.get("/conversiones", response_model=List[ContenedorPnConversionOut])
def get_conversiones(
    origen: Optional[str] = Query(None),
    _: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> List[ContenedorPnConversionOut]:
    return service.get_pn_conversions(origen=origen)


@router.post("/conversiones")
def save_conversion(
    data: ContenedorPnConversionCreate,
    _: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> Dict[str, int]:
    return service.save_pn_conversion(data)


@router.post("/simular", response_model=SimulacionRundownOut)
def simular_plan(
    req: SimularPlanRequest,
    _: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> SimulacionRundownOut:
    try:
        return service.simular_plan_semanal(
            fecha_lunes=req.fecha_lunes,
            asignacion_contenedores=req.asignacion,
            origen=req.origen,
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Error al simular plan semanal: {str(e)}",
        )


@router.post("/sugerir", response_model=SimulacionRundownOut)
def sugerir_plan(
    req: SugerirPlanRequest,
    _: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> SimulacionRundownOut:
    try:
        return service.sugerir_plan_semanal(
            fecha_lunes=req.fecha_lunes,
            origen=req.origen,
            arribados_only=req.arribados_only,
        )
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Error al generar sugerencia automática: {str(e)}",
        )


@router.get("/reglas-traccion", response_model=ReglasTraccionOut)
def get_reglas_traccion(
    fecha_lunes: Optional[datetime.date] = Query(None),
    _: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> ReglasTraccionOut:
    return service.obtener_reglas_traccion(fecha_lunes)


@router.put("/reglas-traccion", response_model=ReglasTraccionOut)
def put_reglas_traccion(
    req: ReglasTraccionUpdate,
    _: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> ReglasTraccionOut:
    try:
        return service.guardar_reglas_traccion(req.reglas)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))


@router.get("/plan", response_model=Optional[PlanTraccionSemanalOut])
def get_plan(
    anio: int = Query(...),
    semana: int = Query(...),
    origen: str = Query(..., min_length=1),
    _: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> Optional[PlanTraccionSemanalOut]:
    return service.obtener_plan_semanal(anio=anio, semana=semana, origen=origen)


@router.get("/planes", response_model=List[PlanTraccionSemanalOut])
def get_planes_semana(
    anio: int = Query(...),
    semana: int = Query(...),
    _: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> List[PlanTraccionSemanalOut]:
    return service.obtener_planes_semana(anio=anio, semana=semana)


@router.post("/guardar-plan", response_model=PlanTraccionSemanalOut)
def guardar_plan(
    plan: PlanTraccionSemanalCreate,
    current_user: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> PlanTraccionSemanalOut:
    id_usuario = int(current_user.get("id_usuario") or 0)
    try:
        return service.guardar_plan_semanal(plan=plan, id_usuario=id_usuario)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ve))
    except Exception as e:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"Error al guardar plan: {str(e)}")


@router.post("/confirmar-plan/{id_plan}")
def confirmar_plan(
    id_plan: int,
    current_user: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> Dict[str, object]:
    id_usuario = int(current_user.get("id_usuario") or 0)
    try:
        success = service.confirmar_plan_semanal(id_plan=id_plan, id_usuario=id_usuario)
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(ve))
    if not success:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No se pudo confirmar el plan (posiblemente inexistente o ya confirmado).",
        )
    return {"ok": True, "mensaje": f"Plan {id_plan} confirmado exitosamente."}


@router.get("/plan/exportar-excel")
def exportar_plan_excel(
    anio: int = Query(...),
    semana: int = Query(...),
    origen: Optional[str] = Query(None),
    _: Dict[str, object] = Depends(require_authorized_user),
    service: ContenedorService = Depends(get_contenedor_service),
) -> Response:
    try:
        content, filename = service.generar_excel_plan_semanal(anio=anio, semana=semana, origen=origen)
        return Response(
            content=content,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Access-Control-Expose-Headers": "Content-Disposition",
            },
        )
    except ValueError as ve:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ve))
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al generar exportación Excel del plan: {str(e)}",
        )
