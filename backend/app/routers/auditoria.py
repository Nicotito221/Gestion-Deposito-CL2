from datetime import date
from typing import Optional
from fastapi import APIRouter, Depends, Query
from app.core.auth_deps import ROLES_CONFIG_MATERIALES, require_roles

from app.schemas.auditoria import AuditListResponse, EventosAuditoriaResponse
from app.services.auditoria_service import AuditoriaService

router = APIRouter(prefix="/api/auditoria", tags=["Auditoría"], dependencies=[Depends(require_roles(ROLES_CONFIG_MATERIALES))])
_service = AuditoriaService()


def get_auditoria_service() -> AuditoriaService:
    return _service


@router.get("/pedidos", response_model=AuditListResponse)
def listar_trazabilidad_pedidos(
    search: Optional[str] = Query(default=None, description="Filtro de búsqueda por N.º de pedido o sector"),
    sector: Optional[str] = Query(default=None, description="Filtro por sector"),
    estado: Optional[str] = Query(default=None, description="Filtro por estado de pedido"),
    limit: int = Query(default=100, ge=1, le=500),
    service: AuditoriaService = Depends(get_auditoria_service),
) -> AuditListResponse:
    return service.get_pedidos_trazabilidad(
        search=search,
        sector=sector,
        estado=estado,
        limit=limit,
    )


@router.get("/eventos", response_model=EventosAuditoriaResponse)
def listar_eventos(
    entidad: Optional[str] = Query(default=None),
    id_entidad: Optional[str] = Query(default=None),
    desde: Optional[date] = Query(default=None),
    hasta: Optional[date] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    service: AuditoriaService = Depends(get_auditoria_service),
) -> EventosAuditoriaResponse:
    return service.get_eventos(entidad, id_entidad, desde, hasta, page, page_size)
