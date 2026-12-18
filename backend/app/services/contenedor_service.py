import io
import logging
import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
import datetime
from decimal import Decimal
import threading
import time
from typing import Any, Callable, Dict, FrozenSet, List, Optional, Set, Tuple
import pyodbc

from app.core.cache_datos import version_datos
from app.core.config import get_db_connection
from app.core.time import get_argentina_today
from app.repositories.auditoria_repository import AuditoriaRepository
from app.repositories.contenedor_repository import ArriboConfirmado, ContenedorRepository, Disponibilidad, LineaFactura
from app.repositories.rundown_repository import RundownRepository
from app.repositories.stock_repository import StockRepository
from app.services.contenedor_serie import armar_series
from app.services.rundown_simulacion import calcular_cobertura
from app.schemas.contenedor import (
    VENTANA_DIAS_DEFAULT,
    CambioActivacionOut,
    ContenedorGestionOut,
    ContenedorOut,
    DesactivarContenedoresIn,
    FacturaPrevisualizableOut,
    ContenedorPnConversionCreate,
    ContenedorPnConversionOut,
    ConversionImportResult,
    MaterialRundownDiaOut,
    MaterialRundownFilaOut,
    ProyeccionMensualFilaOut,
    ProyeccionMensualOut,
    PackingListImportResult,
    PlanTraccionSemanalCreate,
    PlanTraccionSemanalOut,
    ReglasTraccionOut,
    ReglaTraccionOrigen,
    ResumenCriticidadOut,
    ShipmentImportResult,
    SimulacionRundownOut,
    UsoMensualOrigen,
    VentanaOrigen,
)
from app.services.contenedor_parser import (
    es_excel,
    get_excel_sheet_names,
    parse_conversion_file,
    parse_packing_list_file,
    parse_shipment_file,
    parse_shipment_workbook_por_hoja,
)

_SEGUNDOS_CACHE_RUNDOWN = 30 * 60
_SEGUNDOS_CACHE_DATOS = 30 * 60
_MESES_PRECALCULO = 12
_MARGEN_COBERTURA = 14

_PERIODO_TEXTO = {"DIARIO": "diario", "SEMANAL": "semanal", "MENSUAL": "mensual"}
_DOH_ALERTA = 2.0
_DOH_CRITICA = 4.0
_DOH_SIN_CONSUMO = 999.0
_PESO_RIESGO = {"QUIEBRE": Decimal("25"), "ALERTA": Decimal("10"), "CRITICA": Decimal("3")}
_NIVELES_EXTREMOS = ("QUIEBRE", "ALERTA")

logger = logging.getLogger(__name__)

_RundownMes = Dict[str, Tuple[Dict[datetime.date, Tuple[Decimal, Decimal]], Decimal]]


def _limite_arribo(arribados_only: bool, anio: Optional[int], semana: Optional[int]) -> Optional[datetime.date]:
    if not arribados_only:
        return None
    if anio is not None and semana is not None:
        return datetime.date.fromisocalendar(anio, semana, 5)
    return get_argentina_today()


def filtrar_por_ventana(
    facturas: List[Dict[str, Any]],
    contenedores: List[Dict[str, Any]],
    ventanas: Dict[str, int],
    hoy: datetime.date,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], int]:
    def vigente(c: Dict[str, Any]) -> bool:
        eta = c.get("fecha_eta_shipment")
        if eta is None:
            return True
        dias = ventanas.get(str(c.get("origen") or "").strip().upper(), VENTANA_DIAS_DEFAULT)
        return eta >= hoy - datetime.timedelta(days=dias)

    vigentes = [c for c in contenedores if vigente(c)]
    con_contenedores = {str(c["numero_factura"]).strip().upper() for c in vigentes}
    activas = [f for f in facturas if str(f["numero_factura"]).strip().upper() in con_contenedores]
    return activas, vigentes, len(contenedores) - len(vigentes)


def _promedio_consumo(
    consumos: List[Decimal],
    material: str,
    entorno: List[datetime.date],
    consumos_entorno: Dict[Tuple[str, datetime.date], Decimal],
) -> Decimal:
    for valores in (consumos, [consumos_entorno.get((material, f), Decimal("0")) for f in entorno]):
        positivos = [c for c in valores if c > 0]
        if positivos:
            return sum(positivos) / Decimal(len(positivos))
    return Decimal("0")


def _cobertura_vista(
    material: str,
    fechas: List[datetime.date],
    cierres: List[Decimal],
    entorno: List[datetime.date],
    consumos_entorno: Dict[Tuple[str, datetime.date], Decimal],
) -> List[Optional[float]]:
    usos = [float(consumos_entorno.get((material, f), Decimal("0"))) for f in entorno]
    if not any(u > 0 for u in usos):
        return [None] * len(fechas)
    posicion = {f: i for i, f in enumerate(entorno)}
    stocks = [0.0] * len(entorno)
    for f, cierre in zip(fechas, cierres):
        stocks[posicion[f]] = float(cierre)
    coberturas = calcular_cobertura(stocks, usos)
    return [coberturas[posicion[f]] for f in fechas]


def _inicio_correcciones(hoy: datetime.date) -> datetime.date:
    return hoy - datetime.timedelta(days=hoy.weekday())


def _normalizar_origen(origen: Optional[str]) -> Optional[str]:
    return origen.strip().upper() if origen and origen.strip() else None


def _puede_traccionarse(contenedor: ContenedorOut, fecha: datetime.date) -> bool:
    if contenedor.sin_eta:
        return False
    return contenedor.disponible_desde is None or contenedor.disponible_desde <= fecha


def _criticidad(doh: float) -> str:
    if doh <= 0:
        return "QUIEBRE"
    if doh <= _DOH_ALERTA:
        return "ALERTA"
    if doh <= _DOH_CRITICA:
        return "CRITICA"
    return "SEGURA"


class _ControlCupos:
    def __init__(self, reglas: List[ReglaTraccionOrigen], uso_externo: List[UsoMensualOrigen]) -> None:
        self.topes: Dict[str, Dict[str, int]] = {}
        self.minimos_diarios: Dict[str, int] = {}
        for r in reglas:
            origen = r.origen.strip().upper()
            self.topes.setdefault(origen, {})[r.periodo] = r.cantidad_max
            if r.periodo == "DIARIO" and r.cantidad_min:
                self.minimos_diarios[origen] = r.cantidad_min
        self.conteo: Dict[Tuple[Any, ...], int] = {
            ("MENSUAL", u.origen.strip().upper(), u.anio, u.mes): u.cantidad for u in uso_externo
        }

    @staticmethod
    def _claves(origen: str, fecha: datetime.date) -> Dict[str, Tuple[Any, ...]]:
        return {
            "DIARIO": ("DIARIO", origen, fecha),
            "SEMANAL": ("SEMANAL", origen),
            "MENSUAL": ("MENSUAL", origen, fecha.year, fecha.month),
        }

    def motivo_rechazo(self, origen: Optional[str], fecha: datetime.date) -> Optional[str]:
        if not origen:
            return None
        o = origen.strip().upper()
        topes = self.topes.get(o)
        if not topes:
            return None
        for periodo, clave in self._claves(o, fecha).items():
            tope = topes.get(periodo)
            if tope is not None and self.conteo.get(clave, 0) >= tope:
                return f"El origen {o} ya alcanzó el tope {_PERIODO_TEXTO[periodo]} de {tope} contenedores."
        return None

    def usados_en_dia(self, origen: str, fecha: datetime.date) -> int:
        return self.conteo.get(("DIARIO", origen, fecha), 0)

    def registrar(self, origen: Optional[str], fecha: datetime.date) -> None:
        if not origen:
            return
        for clave in self._claves(origen.strip().upper(), fecha).values():
            self.conteo[clave] = self.conteo.get(clave, 0) + 1


class ContenedorService:
    def __init__(
        self,
        repository: Optional[ContenedorRepository] = None,
        connection_factory=get_db_connection,
        calendario: Optional[RundownRepository] = None,
        stock: Optional[StockRepository] = None,
        auditoria: Optional[AuditoriaRepository] = None,
    ) -> None:
        self.repo = repository or ContenedorRepository(connection_factory)
        self._calendario = calendario or RundownRepository()
        self._stock = stock or StockRepository(connection_factory)
        self._auditoria = auditoria or AuditoriaRepository()
        self._get_connection = connection_factory
        self._cache_rundown: Dict[str, Tuple[float, FrozenSet[str], _RundownMes]] = {}
        self._lock_cache_rundown = threading.Lock()
        self._locks_mes: Dict[str, threading.Lock] = {}
        self._version_cache = version_datos()
        self._lock_precalentar = threading.Lock()
        self._cache_datos: Dict[Tuple[Any, ...], Tuple[float, Any]] = {}

    def _descartar_si_cambiaron_datos(self) -> None:
        version = version_datos()
        with self._lock_cache_rundown:
            if version != self._version_cache:
                self._version_cache = version
                self._cache_datos = {}
                self._cache_rundown = {}

    def _cacheado(self, clave: Tuple[Any, ...], cargar: Callable[[], Any]) -> Any:
        self._descartar_si_cambiaron_datos()
        ahora = time.monotonic()
        with self._lock_cache_rundown:
            en_cache = self._cache_datos.get(clave)
            if en_cache and en_cache[0] > ahora:
                return en_cache[1]
        valor = cargar()
        with self._lock_cache_rundown:
            self._cache_datos = {k: v for k, v in self._cache_datos.items() if v[0] > ahora}
            self._cache_datos[clave] = (ahora + _SEGUNDOS_CACHE_DATOS, valor)
        return valor

    def _invalidar_cache(self) -> None:
        with self._lock_cache_rundown:
            self._cache_datos = {}
            self._cache_rundown = {}

    def _contenedores_semana(
        self,
        origen: Optional[str],
        anio: Optional[int] = None,
        semana: Optional[int] = None,
        arribo_hasta: Optional[datetime.date] = None,
    ) -> List[ContenedorOut]:
        return self._cacheado(
            ("contenedores", origen, anio, semana, arribo_hasta),
            lambda: self.repo.get_contenedores_disponibles(
                arribo_hasta=arribo_hasta, origen=origen, anio=anio, semana=semana
            ),
        )

    def _rundown_mes(self, periodo: str, materiales: FrozenSet[str]) -> _RundownMes:
        self._descartar_si_cambiaron_datos()
        with self._lock_cache_rundown:
            lock_mes = self._locks_mes.setdefault(periodo, threading.Lock())
        with lock_mes:
            ahora = time.monotonic()
            with self._lock_cache_rundown:
                en_cache = self._cache_rundown.get(periodo)
            pedir = materiales
            if en_cache and en_cache[0] > ahora:
                if materiales <= en_cache[1]:
                    return en_cache[2]
                pedir = materiales | en_cache[1]
            from app.services.rundown_service import RundownService

            reporte = RundownService().get_supplier_rundown(
                identifier="TODOS", alcance="total", periodo=periodo, materiales=set(pedir),
                incluir_contenedores=False,
            )
            datos: _RundownMes = {
                m.id_material: (
                    {
                        datetime.date.fromisoformat(c.fecha): (Decimal(str(c.stock_final)), Decimal(str(c.uso)))
                        for c in m.dias
                    },
                    Decimal(str(m.stock_inicial)),
                )
                for m in reporte.materiales
            }
            with self._lock_cache_rundown:
                self._cache_rundown = {k: v for k, v in self._cache_rundown.items() if v[0] > ahora}
                self._cache_rundown[periodo] = (ahora + _SEGUNDOS_CACHE_RUNDOWN, pedir, datos)
            return datos

    def _rundown_por_dia(
        self, fechas: List[datetime.date], materiales: Set[str]
    ) -> Dict[str, Dict[datetime.date, Tuple[Decimal, Decimal]]]:
        if not materiales or not fechas:
            return {}
        buscadas = set(fechas)
        pedidos = frozenset(materiales)
        resultado: Dict[str, Dict[datetime.date, Tuple[Decimal, Decimal]]] = {}
        for periodo in sorted({f"{f.year:04d}-{f.month:02d}" for f in fechas}):
            vispera_mes = datetime.date(int(periodo[:4]), int(periodo[5:7]), 1) - datetime.timedelta(days=1)
            for id_material, (por_fecha, stock_inicial) in self._rundown_mes(periodo, pedidos).items():
                if id_material not in pedidos:
                    continue
                por_dia = resultado.setdefault(id_material, {})
                for fecha, valores in por_fecha.items():
                    if fecha in buscadas and fecha not in por_dia:
                        por_dia[fecha] = valores
                if vispera_mes in buscadas and vispera_mes not in por_dia:
                    por_dia[vispera_mes] = (stock_inicial, Decimal("0"))
        return resultado

    def precalentar_horizonte(self) -> None:
        if not self._lock_precalentar.acquire(blocking=False):
            return
        try:
            hoy = get_argentina_today()
            actual = f"{hoy.year:04d}-{hoy.month:02d}"
            periodos = sorted(
                {str(m["periodo"]) for m in self._calendario.get_meses_disponibles() if str(m["periodo"]) >= actual}
                | {actual}
            )[:_MESES_PRECALCULO]
            materiales = frozenset(self._materiales_importacion(None)[0])
            if not materiales:
                return
            for periodo in periodos:
                self._rundown_mes(periodo, materiales)
        except Exception:
            logger.warning("No se pudo precalcular el rundown de contenedores", exc_info=True)
        finally:
            self._lock_precalentar.release()

    def inspect_excel_sheets(self, file_content: bytes) -> List[str]:
        return get_excel_sheet_names(file_content)

    def import_conversion(
        self,
        file_content: bytes,
        filename: str,
        default_origen: Optional[str] = None,
        id_usuario: Optional[int] = None,
    ) -> ConversionImportResult:
        rows = parse_conversion_file(file_content, filename, default_origen)
        if not rows:
            return ConversionImportResult(
                total_filas=0,
                insertados=0,
                actualizados=0,
                mensaje="No se encontraron filas válidas en el archivo.",
            )

        res = self.repo.upsert_pn_conversions(rows)
        self._invalidar_cache()
        self._auditar(filename[:50], "importacion", id_usuario, f"Conversión de PN: {res['insertados']} nuevas, {res['actualizados']} actualizadas")
        return ConversionImportResult(
            total_filas=len(rows),
            insertados=res["insertados"],
            actualizados=res["actualizados"],
            mensaje=f"Procesadas {len(rows)} conversiones ({res['insertados']} nuevas, {res['actualizados']} actualizadas).",
        )

    def import_shipment(
        self,
        file_content: bytes,
        filename: str,
        sheet_name: Optional[str] = None,
        origen: Optional[str] = None,
        hojas: Optional[List[str]] = None,
        id_usuario: Optional[int] = None,
    ) -> ShipmentImportResult:
        detalle_hojas = ""
        if hojas and es_excel(filename):
            por_hoja = parse_shipment_workbook_por_hoja(file_content, hojas)
            facturas = [f for fac, _ in por_hoja.values() for f in fac]
            contenedores = [c for _, conts in por_hoja.values() for c in conts]
        else:
            facturas, contenedores = parse_shipment_file(file_content, filename, sheet_name, _normalizar_origen(origen))
        if not facturas and not contenedores:
            return ShipmentImportResult(
                total_filas=0,
                facturas_procesadas=0,
                contenedores_procesados=0,
                mensaje="No se encontraron registros de shipment válidos en la hoja seleccionada.",
            )

        facturas, contenedores, fuera = filtrar_por_ventana(
            facturas, contenedores, self._ventanas_por_origen(), get_argentina_today()
        )
        total_filas = len(contenedores) + fuera
        if not facturas:
            return ShipmentImportResult(
                total_filas=total_filas,
                facturas_procesadas=0,
                contenedores_procesados=0,
                contenedores_fuera_ventana=fuera,
                mensaje=f"Todos los contenedores del archivo ({fuera}) son anteriores a la ventana de activos de su origen.",
            )

        res = self.repo.upsert_shipment_data(facturas, contenedores)
        self._invalidar_cache()
        nuevos = res.get("contenedores_nuevos", 0)
        actualizados = res.get("contenedores_actualizados", 0)
        sin_cambios = res.get("contenedores_sin_cambios", 0)
        sin_fusionar: List[str] = res.get("duplicados_sin_fusionar", [])
        por_origen: Dict[str, int] = {}
        for c in contenedores:
            clave = str(c.get("origen") or "S/O")
            por_origen[clave] = por_origen.get(clave, 0) + 1
        self._auditar(
            filename[:50], "importacion", id_usuario,
            f"V-T Shipment: {nuevos} nuevos, {actualizados} actualizados, {fuera} fuera de ventana",
        )
        if por_origen:
            detalle_hojas = " Activos por origen: " + ", ".join(f"{o}: {n}" for o, n in sorted(por_origen.items())) + "."
        if sin_fusionar:
            detalle_hojas += (
                f" Atención: {len(sin_fusionar)} contenedor(es) figuran duplicados (código principal y secundario) "
                f"con cada registro confirmado en una semana distinta, así que no se unificaron: "
                f"{', '.join(sin_fusionar[:10])}{'…' if len(sin_fusionar) > 10 else ''}. Revisá cuál de los dos planes corresponde."
            )
        return ShipmentImportResult(
            total_filas=total_filas,
            facturas_procesadas=res["facturas_procesadas"],
            contenedores_procesados=res["contenedores_procesados"],
            contenedores_fuera_ventana=fuera,
            mensaje=(
                f"V-T Shipment procesado: {nuevos} contenedores nuevos, {actualizados} actualizados, "
                f"{sin_cambios} sin cambios y {fuera} viejos omitidos por estar fuera de la ventana.{detalle_hojas}"
            ),
        )

    def _ventanas_por_origen(self) -> Dict[str, int]:
        return {v.origen.strip().upper(): v.ventana_dias for v in self.repo.get_ventanas()}

    def import_packing_list(
        self,
        file_content: bytes,
        filename: str,
        default_origen: Optional[str] = None,
        id_usuario: Optional[int] = None,
    ) -> PackingListImportResult:
        default_origen = _normalizar_origen(default_origen)
        cont_map, cont_meta = parse_packing_list_file(file_content, filename, default_origen=default_origen)
        if not cont_map:
            return PackingListImportResult(
                contenedores_procesados=0,
                detalles_guardados=0,
                piezas_sin_mapeo=0,
                mensaje="No se encontraron datos de contenedores ni piezas en el archivo.",
            )

        res = self.repo.upsert_packing_list(cont_map, contenedor_meta=cont_meta, default_origen=default_origen)
        self._invalidar_cache()
        omitidos = res.get("contenedores_confirmados_omitidos", 0)
        self._auditar(
            filename[:50], "importacion", id_usuario,
            f"Inbound Plan: {res['contenedores_procesados']} contenedores, {res['detalles_guardados']} piezas",
        )
        aviso = f" {omitidos} contenedor(es) ya confirmados en un plan no se modificaron." if omitidos else ""
        return PackingListImportResult(
            contenedores_procesados=res["contenedores_procesados"],
            detalles_guardados=res["detalles_guardados"],
            piezas_sin_mapeo=res["piezas_sin_mapeo"],
            contenedores_confirmados_omitidos=omitidos,
            mensaje=(
                f"Inbound Plan procesado: {res['contenedores_procesados']} contenedores con {res['detalles_guardados']} "
                f"piezas vinculadas ({res['piezas_sin_mapeo']} sin mapeo BOM).{aviso}"
            ),
        )

    def get_contenedores_disponibles(
        self,
        arribados_only: bool = True,
        origen: Optional[str] = None,
        anio: Optional[int] = None,
        semana: Optional[int] = None,
    ) -> List[ContenedorOut]:
        return self.repo.get_contenedores_disponibles(
            arribo_hasta=_limite_arribo(arribados_only, anio, semana),
            origen=origen,
            anio=anio,
            semana=semana,
        )

    def get_pn_conversions(self, origen: Optional[str] = None) -> List[ContenedorPnConversionOut]:
        return self.repo.get_pn_conversions(origen=origen)

    def save_pn_conversion(self, data: ContenedorPnConversionCreate) -> Dict[str, int]:
        res = self.repo.upsert_pn_conversions([data.model_dump()])
        self._invalidar_cache()
        return res

    def _get_materiales_y_consumos_semana(
        self,
        fechas_semana: List[datetime.date],
        origen: Optional[str] = None,
        excluir_semana: Optional[Tuple[int, int]] = None,
    ) -> Tuple[
        Dict[str, Dict[str, Any]],
        Dict[Tuple[str, datetime.date], Decimal],
        Dict[str, Decimal],
        Set[str],
        Dict[str, str],
        Dict[Tuple[str, datetime.date], Decimal],
    ]:
        origen = _normalizar_origen(origen)
        return self._cacheado(
            ("materiales", tuple(fechas_semana), origen, excluir_semana),
            lambda: self._cargar_materiales_y_consumos(fechas_semana, origen, excluir_semana),
        )

    def _consumos_entorno(
        self, fechas: List[datetime.date], origen: Optional[str]
    ) -> Tuple[List[datetime.date], Dict[Tuple[str, datetime.date], Decimal]]:
        desde = fechas[0] - datetime.timedelta(days=_MARGEN_COBERTURA)
        entorno = [desde + datetime.timedelta(days=i) for i in range((fechas[-1] - desde).days + _MARGEN_COBERTURA + 1)]
        return entorno, self._get_materiales_y_consumos_semana(entorno, origen)[1]

    def _materiales_importacion(self, origen: Optional[str]) -> Tuple[Set[str], Dict[str, str]]:
        materiales: Set[str] = set()
        origen_por_material: Dict[str, str] = {}
        for c in self._contenedores_semana(origen):
            for det in c.detalles:
                if det.id_material:
                    materiales.add(det.id_material)
                    if c.origen:
                        origen_por_material.setdefault(det.id_material, c.origen)
        if not materiales:
            for conv in self.repo.get_pn_conversions(origen=origen):
                if conv.id_material:
                    materiales.add(conv.id_material.strip())
                    if conv.origen:
                        origen_por_material.setdefault(conv.id_material.strip(), conv.origen.strip().upper())
        return materiales, origen_por_material

    def _arribos_confirmados(self, desde: datetime.date, hasta: datetime.date) -> List[ArriboConfirmado]:
        return self._cacheado(("arribos", desde, hasta), lambda: self.repo.get_arribos_confirmados(desde, hasta))

    def _planificados_confirmados(
        self,
        materiales: Set[str],
        desde: datetime.date,
        hasta: datetime.date,
        origen: Optional[str] = None,
        excluir_semana: Optional[Tuple[int, int]] = None,
    ) -> Dict[Tuple[str, datetime.date], Decimal]:
        planificados: Dict[Tuple[str, datetime.date], Decimal] = {}
        if hasta < desde:
            return planificados
        for a in self._arribos_confirmados(desde, hasta):
            if a.id_material not in materiales:
                continue
            if excluir_semana and (a.anio, a.semana) == excluir_semana and (origen is None or a.origen == origen):
                continue
            clave = (a.id_material, a.fecha)
            planificados[clave] = planificados.get(clave, Decimal("0")) + a.cantidad
        return planificados

    def _cargar_materiales_y_consumos(
        self,
        fechas_semana: List[datetime.date],
        origen: Optional[str],
        excluir_semana: Optional[Tuple[int, int]] = None,
    ) -> Tuple[
        Dict[str, Dict[str, Any]],
        Dict[Tuple[str, datetime.date], Decimal],
        Dict[str, Decimal],
        Set[str],
        Dict[str, str],
        Dict[Tuple[str, datetime.date], Decimal],
    ]:
        materiales_importacion, origen_por_material = self._materiales_importacion(origen)
        lista = sorted(materiales_importacion)
        fecha_min, fecha_max = min(fechas_semana), max(fechas_semana)
        hoy = get_argentina_today()
        desde_correccion = _inicio_correcciones(hoy)
        info = self.repo.get_info_materiales(lista)

        todos = set(materiales_importacion) | (self._materiales_importacion(None)[0] if origen else set())
        dias = [fecha_min - datetime.timedelta(days=1)] + list(fechas_semana)
        rundown = {m: v for m, v in self._rundown_por_dia(dias, todos).items() if m in materiales_importacion}
        sin_rundown = [m for m in lista if any(f not in rundown.get(m, {}) for f in dias)]
        con_rundown = [m for m in lista if m not in set(sin_rundown)]

        consumo_plan: Dict[Tuple[str, datetime.date], Decimal] = {}
        stock_hoy: Dict[str, Decimal] = {}
        if sin_rundown:
            consumo_plan = self.repo.get_consumo_planificado(
                sin_rundown, min(fecha_min, hoy), max(fecha_max, hoy)
            )
            stock_hoy = {
                m: Decimal(str(total)) for m, total in self._stock.get_stock_total_por_material(sin_rundown).items()
            }
        planificados = self._planificados_confirmados(
            materiales_importacion, desde_correccion, fecha_max, origen, excluir_semana
        )
        transitos = (
            self.repo.get_transitos_rundown_de_contenedores(con_rundown, desde_correccion, fecha_max)
            if con_rundown and fecha_max >= desde_correccion
            else {}
        )
        series = armar_series(
            list(fechas_semana), lista, desde_correccion, hoy, rundown, consumo_plan, stock_hoy, planificados, transitos
        )

        materiales: Dict[str, Dict[str, Any]] = {}
        consumos_map: Dict[Tuple[str, datetime.date], Decimal] = {}
        otros_ingresos: Dict[Tuple[str, datetime.date], Decimal] = {}
        for m in lista:
            serie = series[m]
            materiales[m] = {
                "id_material": m,
                "nombre": info.get(m, (m, "UN"))[0],
                "unidad": info.get(m, (m, "UN"))[1],
                "stock_actual": serie.stock_previo,
                "desde_rundown": serie.desde_rundown,
            }
            for f in fechas_semana:
                if serie.consumo[f] != 0:
                    consumos_map[(m, f)] = serie.consumo[f]
                if serie.otros[f] != 0:
                    otros_ingresos[(m, f)] = serie.otros[f]

        return materiales, consumos_map, {}, materiales_importacion, origen_por_material, otros_ingresos

    def _dias_laborables(self, fechas: List[datetime.date]) -> Set[datetime.date]:
        def cargar() -> Set[datetime.date]:
            overrides = self._calendario.get_calendario_overrides(min(fechas), max(fechas))
            return {f for f in fechas if (overrides[f][0] if f in overrides else f.weekday() < 5)}

        return set(self._cacheado(("laborables", tuple(fechas)), cargar))

    def simular_plan_semanal(
        self,
        fecha_lunes: datetime.date,
        asignacion_contenedores: Dict[int, List[int]],
        origen: Optional[str] = None,
        datos: Optional[Tuple[Any, ...]] = None,
    ) -> SimulacionRundownOut:
        origen = _normalizar_origen(origen)
        fechas_semana = [fecha_lunes + datetime.timedelta(days=i) for i in range(5)]
        iso_cal = fecha_lunes.isocalendar()
        anio_sem, num_sem = int(iso_cal[0]), int(iso_cal[1])
        laborables = self._dias_laborables(fechas_semana)

        (
            materiales_dict,
            consumos_map,
            _,
            materiales_importacion,
            origen_por_material,
            otros_ingresos,
        ) = datos or self._get_materiales_y_consumos_semana(fechas_semana, origen, (anio_sem, num_sem))

        cont_by_id = {
            c.id_contenedor: c
            for c in self._contenedores_semana(origen, anio_sem, num_sem)
        }
        entorno, consumos_entorno = self._consumos_entorno(fechas_semana, origen)

        ingresos_por_dia_mat: Dict[int, Dict[str, Decimal]] = {dia: {} for dia in range(1, 6)}
        asignacion_out: Dict[int, List[ContenedorOut]] = {dia: [] for dia in range(1, 6)}
        total_asignados = 0
        for dia, id_conts in asignacion_contenedores.items():
            if dia not in ingresos_por_dia_mat:
                continue
            for cid in id_conts:
                c_obj = cont_by_id.get(cid)
                if not c_obj:
                    continue
                asignacion_out[dia].append(c_obj)
                total_asignados += 1
                if not _puede_traccionarse(c_obj, fechas_semana[dia - 1]):
                    continue
                for det in c_obj.detalles:
                    if det.id_material:
                        actual = ingresos_por_dia_mat[dia].get(det.id_material, Decimal("0"))
                        ingresos_por_dia_mat[dia][det.id_material] = actual + det.cantidad

        materiales_relevantes: Set[str] = set(materiales_importacion)
        for d in ingresos_por_dia_mat.values():
            for m_id in d:
                if not origen or origen_por_material.get(m_id) == origen:
                    materiales_relevantes.add(m_id)

        filas_rundown: List[MaterialRundownFilaOut] = []
        conteo = {"QUIEBRE": 0, "ALERTA": 0, "CRITICA": 0, "SEGURA": 0, "SIN_CONSUMO": 0}

        for mat_id in materiales_relevantes:
            mat_info = materiales_dict.get(mat_id, {
                "id_material": mat_id,
                "nombre": mat_id,
                "unidad": "UN",
                "stock_actual": Decimal("0"),
            })
            consumos = [consumos_map.get((mat_id, f), Decimal("0")) for f in fechas_semana]
            promedio_consumo = _promedio_consumo(consumos, mat_id, entorno, consumos_entorno)

            stock_cursor = mat_info["stock_actual"]
            iniciales: List[Decimal] = []
            cierres: List[Decimal] = []
            ingresos: List[Decimal] = []
            ingresos_rundown: List[Decimal] = []
            for dia_idx, f_dia in enumerate(fechas_semana, start=1):
                iniciales.append(stock_cursor)
                ingreso = ingresos_por_dia_mat[dia_idx].get(mat_id, Decimal("0"))
                ingreso_rundown = otros_ingresos.get((mat_id, f_dia), Decimal("0"))
                stock_cursor = stock_cursor + ingreso + ingreso_rundown - consumos[dia_idx - 1]
                ingresos.append(ingreso)
                ingresos_rundown.append(ingreso_rundown)
                cierres.append(stock_cursor)

            sin_consumo = promedio_consumo <= 0
            coberturas = _cobertura_vista(mat_id, fechas_semana, cierres, entorno, consumos_entorno)
            dias_out: List[MaterialRundownDiaOut] = []
            rescatada = False
            for i, f_dia in enumerate(fechas_semana):
                doh_val = _DOH_SIN_CONSUMO if coberturas[i] is None else float(coberturas[i])
                criticidad = "SIN_CONSUMO" if sin_consumo else _criticidad(doh_val)
                if (
                    ingresos[i] > 0
                    and promedio_consumo > 0
                    and float((iniciales[i] - consumos[i]) / promedio_consumo) <= _DOH_ALERTA
                    and doh_val > _DOH_ALERTA
                ):
                    rescatada = True
                dias_out.append(
                    MaterialRundownDiaOut(
                        fecha=f_dia,
                        dia_semana=i + 1,
                        stock_inicial=round(iniciales[i], 2),
                        ingreso_contenedores=round(ingresos[i], 2),
                        ingreso_rundown=round(ingresos_rundown[i], 2),
                        consumo=round(consumos[i], 2),
                        stock_cierre=round(cierres[i], 2),
                        doh=round(doh_val, 2),
                        criticidad=criticidad,
                    )
                )

            peor = min(d.doh for d in dias_out)
            conteo["SIN_CONSUMO" if sin_consumo else _criticidad(peor)] += 1
            filas_rundown.append(
                MaterialRundownFilaOut(
                    id_material=mat_id,
                    nombre_material=mat_info["nombre"],
                    unidad=mat_info["unidad"],
                    origen=origen_por_material.get(mat_id) or origen,
                    stock_actual=round(mat_info["stock_actual"], 2),
                    stock_desde_rundown=bool(mat_info.get("desde_rundown")),
                    consumo_diario_promedio=round(promedio_consumo, 2),
                    dias=dias_out,
                    rescatada=rescatada,
                    quiebre_inevitable=not sin_consumo and peor <= 0,
                    sin_consumo=sin_consumo,
                )
            )

        filas_rundown.sort(key=lambda f: (f.sin_consumo, min(d.doh for d in f.dias), f.id_material))

        return SimulacionRundownOut(
            fecha_inicio_semana=fecha_lunes,
            fecha_fin_semana=fechas_semana[-1],
            total_contenedores_asignados=total_asignados,
            asignacion_por_dia=asignacion_out,
            filas=filas_rundown,
            resumen=ResumenCriticidadOut(
                alerta_count=conteo["ALERTA"],
                critica_count=conteo["CRITICA"],
                segura_count=conteo["SEGURA"],
                quiebre_count=conteo["QUIEBRE"],
                sin_consumo_count=conteo["SIN_CONSUMO"],
            ),
            dias_no_laborables=[f for f in fechas_semana if f not in laborables],
            umbral_alerta=_DOH_ALERTA,
            umbral_critico=_DOH_CRITICA,
        )

    def _facturas_previsualizables(self, origen: Optional[str]) -> Dict[int, List[LineaFactura]]:
        por_factura: Dict[int, List[LineaFactura]] = {}
        for linea in self.repo.get_lineas_previsualizables(origen):
            por_factura.setdefault(linea.id_factura, []).append(linea)
        return por_factura

    @staticmethod
    def _resumen_factura(
        id_factura: int, lineas: List[LineaFactura], fecha: Optional[datetime.date]
    ) -> FacturaPrevisualizableOut:
        etas = [l.fecha_arribo for l in lineas if l.fecha_arribo]
        origenes = sorted({l.origen for l in lineas if l.origen})
        return FacturaPrevisualizableOut(
            id_factura=id_factura,
            numero_factura=lineas[0].numero_factura,
            origen="/".join(origenes) or None,
            contenedores=len({l.id_contenedor for l in lineas}),
            piezas=len({l.id_material or l.pn_factura for l in lineas}),
            unidades=round(float(sum(l.cantidad for l in lineas)), 2),
            eta=max(etas) if etas else None,
            fecha_previsualizada=fecha,
        )

    def _previsualizaciones_sin_contenedores(
        self, guardadas: Dict[int, datetime.date], con_lineas: Set[int], origen: Optional[str]
    ) -> List[FacturaPrevisualizableOut]:
        huerfanas = [fid for fid in guardadas if fid not in con_lineas]
        if not huerfanas:
            return []
        return [
            FacturaPrevisualizableOut(
                id_factura=fid,
                numero_factura=numero,
                origen=origen_fac,
                contenedores=0,
                piezas=0,
                unidades=0,
                fecha_previsualizada=guardadas[fid],
            )
            for fid, (numero, origen_fac) in self.repo.get_facturas_por_id(huerfanas).items()
            if not origen or origen_fac == origen
        ]

    def listar_facturas_previsualizables(self, origen: Optional[str] = None) -> List[FacturaPrevisualizableOut]:
        origen = _normalizar_origen(origen)
        guardadas = self.repo.get_previsualizaciones()
        por_factura = self._facturas_previsualizables(origen)
        facturas = [self._resumen_factura(fid, lineas, guardadas.get(fid)) for fid, lineas in por_factura.items()]
        facturas.extend(self._previsualizaciones_sin_contenedores(guardadas, set(por_factura), origen))
        facturas.sort(key=lambda f: (f.eta or datetime.date.max, f.numero_factura))
        return facturas

    def guardar_previsualizacion(
        self, id_factura: int, fecha: datetime.date, id_usuario: Optional[int] = None
    ) -> FacturaPrevisualizableOut:
        lineas = self._facturas_previsualizables(None).get(id_factura)
        if not lineas:
            raise ValueError("La factura no tiene contenedores disponibles para previsualizar (ya están en un plan o no tienen piezas).")
        self.repo.guardar_previsualizacion(id_factura, fecha, id_usuario)
        resumen = self._resumen_factura(id_factura, lineas, fecha)
        self._auditar(
            str(id_factura), "modificacion", id_usuario,
            f"Previsualización de la factura {resumen.numero_factura} el {fecha.strftime('%d/%m/%Y')}",
        )
        return resumen

    def listar_gestion(self, origen: Optional[str] = None) -> List[ContenedorGestionOut]:
        return self.repo.get_contenedores_gestion(origen)

    def desactivar_contenedores(
        self, ids: List[int], datos: DesactivarContenedoresIn, id_usuario: Optional[int]
    ) -> CambioActivacionOut:
        cambiados = self.repo.desactivar_contenedores(ids, datos.motivo, datos.detalle, id_usuario)
        if not cambiados:
            return CambioActivacionOut(contenedores=[], mensaje="Ningún contenedor cambió: ya estaban desactivados.")
        self._invalidar_cache()
        detalle = f" — {datos.detalle}" if datos.detalle else ""
        self._auditar(
            ",".join(cambiados)[:50], "modificacion", id_usuario,
            f"Desactivado ({datos.motivo}): {', '.join(cambiados)}{detalle}",
        )
        return CambioActivacionOut(contenedores=cambiados, mensaje=f"{len(cambiados)} contenedor(es) desactivado(s).")

    def reactivar_contenedores(self, ids: List[int], id_usuario: Optional[int]) -> CambioActivacionOut:
        cambiados = self.repo.reactivar_contenedores(ids)
        if not cambiados:
            return CambioActivacionOut(contenedores=[], mensaje="Ningún contenedor cambió: ya estaban activos.")
        self._invalidar_cache()
        self._auditar(",".join(cambiados)[:50], "modificacion", id_usuario, f"Reactivado: {', '.join(cambiados)}")
        return CambioActivacionOut(contenedores=cambiados, mensaje=f"{len(cambiados)} contenedor(es) reactivado(s).")

    def _ids_factura(self, id_factura: int) -> List[int]:
        ids = self.repo.ids_contenedores_factura(id_factura)
        if not ids:
            raise LookupError("La factura no tiene contenedores.")
        return ids

    def desactivar_factura(
        self, id_factura: int, datos: DesactivarContenedoresIn, id_usuario: Optional[int]
    ) -> CambioActivacionOut:
        return self.desactivar_contenedores(self._ids_factura(id_factura), datos, id_usuario)

    def reactivar_factura(self, id_factura: int, id_usuario: Optional[int]) -> CambioActivacionOut:
        return self.reactivar_contenedores(self._ids_factura(id_factura), id_usuario)

    def quitar_previsualizacion(self, id_factura: int, id_usuario: Optional[int] = None) -> bool:
        quitada = self.repo.quitar_previsualizacion(id_factura)
        if quitada:
            self._auditar(str(id_factura), "modificacion", id_usuario, f"Previsualización de la factura {id_factura} quitada")
        return quitada

    def proyeccion_mensual(
        self, anio: int, mes: int, origen: Optional[str] = None, incluir_previsualizacion: bool = True
    ) -> ProyeccionMensualOut:
        origen = _normalizar_origen(origen)
        primero = datetime.date(anio, mes, 1)
        siguiente = (primero.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
        fechas = [primero + datetime.timedelta(days=i) for i in range((siguiente - primero).days)]
        laborables = self._dias_laborables(fechas)

        materiales_dict, consumos_map, _, materiales_importacion, origen_por_material, otros_ingresos = (
            self._get_materiales_y_consumos_semana(fechas, origen=origen)
        )
        entorno, consumos_entorno = self._consumos_entorno(fechas, origen)
        planificados = self._planificados_confirmados(
            materiales_importacion, max(fechas[0], _inicio_correcciones(get_argentina_today())), fechas[-1]
        )
        conteo_por_dia = self.repo.get_conteo_contenedores_planificados(fechas[0], fechas[-1], origen)

        guardadas = self.repo.get_previsualizaciones(fechas[0], fechas[-1])
        previsualizaciones: List[FacturaPrevisualizableOut] = []
        ingreso_previo: Dict[Tuple[str, datetime.date], Decimal] = {}
        if guardadas:
            por_factura = self._facturas_previsualizables(origen)
            for fid, lineas in por_factura.items():
                fecha_prev = guardadas.get(fid)
                if fecha_prev is None:
                    continue
                previsualizaciones.append(self._resumen_factura(fid, lineas, fecha_prev))
                for linea in lineas:
                    if linea.id_material:
                        clave = (linea.id_material, fecha_prev)
                        ingreso_previo[clave] = ingreso_previo.get(clave, Decimal("0")) + linea.cantidad
            previsualizaciones.extend(self._previsualizaciones_sin_contenedores(guardadas, set(por_factura), origen))
        previsualizaciones.sort(key=lambda p: (p.fecha_previsualizada or fechas[0], p.numero_factura))

        filas: List[ProyeccionMensualFilaOut] = []
        for mat_id in sorted(materiales_importacion):
            info = materiales_dict.get(mat_id)
            if info is None:
                continue
            consumos = [consumos_map.get((mat_id, f), Decimal("0")) for f in fechas]
            promedio = _promedio_consumo(consumos, mat_id, entorno, consumos_entorno)
            sin_consumo = promedio <= 0

            stock = info["stock_actual"]
            cierres: List[Decimal] = []
            contenedores: List[Decimal] = []
            otros: List[Decimal] = []
            previos: List[Decimal] = []
            for i, f in enumerate(fechas):
                ingreso = planificados.get((mat_id, f), Decimal("0"))
                otro = otros_ingresos.get((mat_id, f), Decimal("0")) - ingreso
                previo = ingreso_previo.get((mat_id, f), Decimal("0")) if incluir_previsualizacion else Decimal("0")
                stock = stock + ingreso + otro + previo - consumos[i]
                cierres.append(stock)
                contenedores.append(ingreso)
                otros.append(otro)
                previos.append(previo)
            coberturas = _cobertura_vista(mat_id, fechas, cierres, entorno, consumos_entorno)
            filas.append(
                ProyeccionMensualFilaOut(
                    id_material=mat_id,
                    nombre_material=info["nombre"],
                    origen=origen_por_material.get(mat_id) or origen,
                    stock_desde_rundown=bool(info.get("desde_rundown")),
                    sin_consumo=sin_consumo,
                    consumo_diario_promedio=round(float(promedio), 2),
                    stock_cierre=[round(float(c), 2) for c in cierres],
                    consumo=[round(float(c), 2) for c in consumos],
                    contenedores=[round(float(c), 2) for c in contenedores],
                    otros_ingresos=[round(float(c), 2) for c in otros],
                    previsualizacion=[round(float(c), 2) for c in previos],
                    doh=[None if c is None else round(float(c), 2) for c in coberturas],
                )
            )

        def peor(fila: ProyeccionMensualFilaOut) -> float:
            valores = [d for d in fila.doh if d is not None]
            return min(valores) if valores else _DOH_SIN_CONSUMO

        filas.sort(key=lambda f: (f.sin_consumo, peor(f), f.id_material))
        return ProyeccionMensualOut(
            anio=anio,
            mes=mes,
            fechas=fechas,
            dias_no_laborables=[f for f in fechas if f not in laborables],
            contenedores_por_dia=[conteo_por_dia.get(f, 0) for f in fechas],
            previsualizaciones=previsualizaciones,
            filas=filas,
            umbral_alerta=_DOH_ALERTA,
            umbral_critico=_DOH_CRITICA,
        )

    def sugerir_plan_semanal(
        self,
        fecha_lunes: datetime.date,
        origen: Optional[str] = None,
        arribados_only: bool = True,
    ) -> SimulacionRundownOut:
        origen = _normalizar_origen(origen)
        fechas_semana = [fecha_lunes + datetime.timedelta(days=i) for i in range(5)]
        iso_cal = fecha_lunes.isocalendar()
        anio_sem, num_sem = int(iso_cal[0]), int(iso_cal[1])
        laborables = self._dias_laborables(fechas_semana)

        datos = self._get_materiales_y_consumos_semana(fechas_semana, origen, (anio_sem, num_sem))
        materiales_dict, consumos_map, promedios_fallback, materiales_importacion, _, otros_ingresos = datos

        candidatos = self._contenedores_semana(
            origen, anio_sem, num_sem, fechas_semana[-1] if arribados_only else None
        )
        disponibles_pool: Dict[int, ContenedorOut] = {
            c.id_contenedor: c for c in candidatos if c.detalles and not c.sin_eta
        }

        asignacion: Dict[int, List[int]] = {dia: [] for dia in range(1, 6)}
        all_mats = set(materiales_dict.keys()) | materiales_importacion
        stock_dinamico: Dict[str, Decimal] = {
            m_id: materiales_dict.get(m_id, {}).get("stock_actual", Decimal("0")) for m_id in all_mats
        }

        promedios_consumo: Dict[str, Decimal] = {}
        usa_fallback: Dict[str, bool] = {}
        for m_id in all_mats:
            consumos = [consumos_map.get((m_id, f), Decimal("0")) for f in fechas_semana]
            con_consumo = [c for c in consumos if c > 0]
            if con_consumo:
                promedios_consumo[m_id] = sum(con_consumo) / Decimal(len(con_consumo))
                usa_fallback[m_id] = False
            else:
                promedios_consumo[m_id] = promedios_fallback.get(m_id, Decimal("0"))
                usa_fallback[m_id] = True

        def consumo_dia(m_id: str, f_dia: datetime.date) -> Decimal:
            if usa_fallback.get(m_id):
                return promedios_consumo[m_id] if f_dia in laborables else Decimal("0")
            return consumos_map.get((m_id, f_dia), Decimal("0"))

        control = self._crear_control_cupos(anio_sem, num_sem, fecha_lunes)

        def niveles_en_riesgo(f_dia: datetime.date) -> Dict[str, str]:
            en_riesgo: Dict[str, str] = {}
            for m_id, prom in promedios_consumo.items():
                cons = consumo_dia(m_id, f_dia)
                cierre = stock_dinamico.get(m_id, Decimal("0")) + otros_ingresos.get((m_id, f_dia), Decimal("0")) - cons
                referencia = cons if cons > 0 else prom
                doh = float(cierre / referencia) if referencia > 0 else _DOH_SIN_CONSUMO
                nivel = _criticidad(doh)
                if nivel != "SEGURA":
                    en_riesgo[m_id] = nivel
            return en_riesgo

        def puntaje(c_obj: ContenedorOut, en_riesgo: Dict[str, str], solo_extremos: bool) -> Decimal:
            return sum(
                (det.cantidad * _PESO_RIESGO[en_riesgo[det.id_material]]
                 for det in c_obj.detalles
                 if det.id_material in en_riesgo and (not solo_extremos or en_riesgo[det.id_material] in _NIVELES_EXTREMOS)),
                Decimal("0"),
            )

        for dia_idx, f_dia in enumerate(fechas_semana, start=1):
            while disponibles_pool and f_dia in laborables:
                en_riesgo = niveles_en_riesgo(f_dia)
                mejor_cid: Optional[int] = None
                mejor_clave: Optional[Tuple[int, Decimal, datetime.date]] = None
                for cid, c_obj in disponibles_pool.items():
                    if not _puede_traccionarse(c_obj, f_dia) or control.motivo_rechazo(c_obj.origen, f_dia):
                        continue
                    origen_c = _normalizar_origen(c_obj.origen)
                    minimo = control.minimos_diarios.get(origen_c) if origen_c else None
                    if minimo is None:
                        prioridad, valor = 1, puntaje(c_obj, en_riesgo, solo_extremos=False)
                    else:
                        usados = control.usados_en_dia(origen_c, f_dia)
                        if usados < minimo:
                            prioridad, valor = 0, puntaje(c_obj, en_riesgo, solo_extremos=False)
                        elif usados == minimo:
                            prioridad, valor = 1, puntaje(c_obj, en_riesgo, solo_extremos=True)
                        else:
                            continue
                    if prioridad == 1 and valor <= 0:
                        continue
                    clave = (prioridad, -valor, c_obj.fecha_arribo_pais or datetime.date.min)
                    if mejor_clave is None or clave < mejor_clave:
                        mejor_cid, mejor_clave = cid, clave

                if mejor_cid is None:
                    break
                asignacion[dia_idx].append(mejor_cid)
                elegido = disponibles_pool.pop(mejor_cid)
                control.registrar(elegido.origen, f_dia)
                for det in elegido.detalles:
                    if det.id_material:
                        stock_dinamico[det.id_material] = stock_dinamico.get(det.id_material, Decimal("0")) + det.cantidad

            for m_id in promedios_consumo:
                stock_dinamico[m_id] = (
                    stock_dinamico.get(m_id, Decimal("0"))
                    + otros_ingresos.get((m_id, f_dia), Decimal("0"))
                    - consumo_dia(m_id, f_dia)
                )

        return self.simular_plan_semanal(fecha_lunes, asignacion, origen, datos=datos)

    def _validar_plan(
        self,
        detalles: List[Tuple[int, str, datetime.date]],
        origen_plan: Optional[str] = None,
    ) -> Dict[int, Disponibilidad]:
        disponibilidad = self.repo.get_disponibilidad_contenedores([d[0] for d in detalles])
        fechas = [d[2] for d in detalles]
        laborables = self._dias_laborables(fechas) if fechas else set()
        problemas: List[str] = []
        for cid, numero, fecha in detalles:
            datos = disponibilidad.get(cid)
            if datos is None:
                problemas.append(f"{numero}: ya no existe")
            elif origen_plan and datos.origen != origen_plan:
                problemas.append(f"{numero}: es de {datos.origen or 'origen desconocido'}, no de {origen_plan}")
            elif datos.desactivado:
                problemas.append(f"{numero}: está desactivado")
            elif datos.cancelado:
                problemas.append(f"{numero}: está cancelado en el V-T Shipment")
            elif datos.sin_eta:
                problemas.append(f"{numero}: no tiene ETA")
            elif datos.disponible_desde is not None and fecha < datos.disponible_desde:
                problemas.append(f"{numero}: llega el {datos.disponible_desde.strftime('%d/%m/%Y')}")
            elif fecha not in laborables:
                problemas.append(f"{numero}: el {fecha.strftime('%d/%m/%Y')} no es día laborable")
        if problemas:
            raise ValueError("No se puede traccionar: " + "; ".join(problemas[:10]) + ".")
        return disponibilidad

    @staticmethod
    def _validar_cupos(
        detalles: List[Tuple[datetime.date, int, Optional[str]]],
        reglas: List[ReglaTraccionOrigen],
        uso_externo: List[UsoMensualOrigen],
    ) -> None:
        control = _ControlCupos(reglas, uso_externo)
        for fecha, _, origen in sorted(detalles, key=lambda d: (d[0], d[1])):
            motivo = control.motivo_rechazo(origen, fecha)
            if motivo:
                raise ValueError(f"{motivo} (día {fecha.strftime('%d/%m/%Y')}).")
            control.registrar(origen, fecha)

    def modificar_plan_confirmado(
        self,
        plan: PlanTraccionSemanalCreate,
        id_usuario: int,
    ) -> PlanTraccionSemanalOut:
        self._validar_plan(
            [(d.id_contenedor, d.numero_contenedor or str(d.id_contenedor), d.fecha_asignada) for d in plan.detalles],
            plan.origen.strip().upper(),
        )
        guardado = self.repo.save_plan_semanal(
            plan,
            id_usuario,
            modificar_confirmado=(self._rango_meses_semana(plan.fecha_inicio_semana), self._validar_cupos),
        )
        self._invalidar_cache()
        self._auditar(
            str(guardado.id_plan), "modificacion", id_usuario,
            f"Plan de tracción {guardado.id_plan} confirmado modificado (semana {plan.semana}/{plan.anio}, "
            f"{len(plan.detalles)} contenedores)",
        )
        return guardado

    def guardar_plan_semanal(
        self,
        plan: PlanTraccionSemanalCreate,
        id_usuario: int,
    ) -> PlanTraccionSemanalOut:
        origen_plan = plan.origen.strip().upper()
        disponibilidad = self._validar_plan(
            [(d.id_contenedor, d.numero_contenedor or str(d.id_contenedor), d.fecha_asignada) for d in plan.detalles],
            origen_plan,
        )
        control = self._crear_control_cupos(plan.anio, plan.semana, plan.fecha_inicio_semana)
        for det in sorted(plan.detalles, key=lambda d: (d.fecha_asignada, d.orden_dia)):
            origen = disponibilidad[det.id_contenedor].origen
            motivo = control.motivo_rechazo(origen, det.fecha_asignada)
            if motivo:
                raise ValueError(f"{motivo} (día {det.fecha_asignada.strftime('%d/%m/%Y')}).")
            control.registrar(origen, det.fecha_asignada)
        guardado = self.repo.save_plan_semanal(plan, id_usuario)
        self._invalidar_cache()
        return guardado

    def _rango_meses_semana(self, fecha_lunes: datetime.date) -> Tuple[datetime.date, datetime.date]:
        fecha_viernes = fecha_lunes + datetime.timedelta(days=4)
        desde = fecha_lunes.replace(day=1)
        siguiente = (fecha_viernes.replace(day=28) + datetime.timedelta(days=4)).replace(day=1)
        return desde, siguiente - datetime.timedelta(days=1)

    def _crear_control_cupos(self, anio: int, semana: int, fecha_lunes: datetime.date) -> _ControlCupos:
        desde, hasta = self._rango_meses_semana(fecha_lunes)
        return _ControlCupos(
            self.repo.get_reglas_traccion(),
            self.repo.get_uso_mensual_externo(anio, semana, desde, hasta),
        )

    def obtener_reglas_traccion(self, fecha_lunes: Optional[datetime.date] = None) -> ReglasTraccionOut:
        reglas = self.repo.get_reglas_traccion()
        uso: List[UsoMensualOrigen] = []
        if fecha_lunes is not None:
            iso = fecha_lunes.isocalendar()
            desde, hasta = self._rango_meses_semana(fecha_lunes)
            uso = self.repo.get_uso_mensual_externo(int(iso[0]), int(iso[1]), desde, hasta)
        return ReglasTraccionOut(reglas=reglas, ventanas=self.repo.get_ventanas(), uso_mensual_externo=uso)

    def guardar_reglas_traccion(
        self,
        reglas: List[ReglaTraccionOrigen],
        ventanas: Optional[List[VentanaOrigen]] = None,
        id_usuario: Optional[int] = None,
    ) -> ReglasTraccionOut:
        vistos: Set[Tuple[str, str]] = set()
        for r in reglas:
            clave = (r.origen.strip().upper(), r.periodo)
            if clave in vistos:
                raise ValueError(f"La regla {_PERIODO_TEXTO[r.periodo]} para {clave[0]} está repetida.")
            vistos.add(clave)
        if ventanas is not None:
            origenes_ventana = [v.origen.strip().upper() for v in ventanas]
            repetidos = sorted({o for o in origenes_ventana if origenes_ventana.count(o) > 1})
            if repetidos:
                raise ValueError(f"La ventana de activos está repetida para: {', '.join(repetidos)}.")
        self.repo.replace_reglas_traccion(reglas, ventanas)
        self._invalidar_cache()
        self._auditar("reglas_traccion", "modificacion", id_usuario, f"Reglas de tracción: {len(reglas)} topes, ventanas {'sin cambios' if ventanas is None else len(ventanas)}")
        return ReglasTraccionOut(reglas=self.repo.get_reglas_traccion(), ventanas=self.repo.get_ventanas())

    def confirmar_plan_semanal(
        self,
        id_plan: int,
        id_usuario: int,
    ) -> bool:
        cabecera = self.repo.get_cabecera_plan(id_plan)
        if cabecera is None:
            return False
        self._validar_plan(self.repo.get_detalles_plan(id_plan))
        confirmado = self.repo.confirm_plan_semanal(
            id_plan, id_usuario, self._rango_meses_semana(cabecera[2]), self._validar_cupos
        )
        self._invalidar_cache()
        if confirmado:
            self._auditar(str(id_plan), "plan_semanal", id_usuario, f"Plan de tracción {id_plan} confirmado (semana {cabecera[1]}/{cabecera[0]})")
        return confirmado

    def _auditar(self, id_entidad: str, tipo_evento: str, id_usuario: Optional[int], detalle: str) -> None:
        try:
            self._auditoria.registrar_evento("contenedor", id_entidad, tipo_evento, id_usuario, detalle)
        except Exception as err:
            logger.warning("No se pudo registrar la auditoría de contenedores (%s): %s", tipo_evento, err)

    def obtener_plan_semanal(
        self,
        anio: int,
        semana: int,
        origen: str,
    ) -> Optional[PlanTraccionSemanalOut]:
        return self.repo.get_plan_semanal(anio, semana, origen)

    def obtener_planes_semana(self, anio: int, semana: int) -> List[PlanTraccionSemanalOut]:
        return self.repo.get_planes_semana(anio, semana)

    def generar_excel_plan_semanal(
        self,
        anio: int,
        semana: int,
        origen: Optional[str] = None,
    ) -> Tuple[bytes, str]:
        datos = self.repo.get_datos_exportacion_plan(anio=anio, semana=semana, origen=origen)
        if not datos:
            sufijo = f" {origen.upper()}" if origen else ""
            raise ValueError(f"No existe un plan{sufijo} guardado para la semana {semana}/{anio}.")
        etiqueta_origen = f" - {datos['origen']}" if datos.get("origen") else ""

        wb = openpyxl.Workbook()

        fill_header = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        font_header = Font(name="Calibri", size=10, bold=True, color="FFFFFF")
        font_title = Font(name="Calibri", size=13, bold=True, color="0F172A")
        font_sub = Font(name="Calibri", size=10, color="64748B")
        font_body = Font(name="Calibri", size=10, color="0F172A")
        font_bold = Font(name="Calibri", size=10, bold=True, color="0F172A")
        align_center = Alignment(horizontal="center", vertical="center")
        align_left = Alignment(horizontal="left", vertical="center")
        align_right = Alignment(horizontal="right", vertical="center")
        border_thin = Border(
            left=Side(style="thin", color="CBD5E1"),
            right=Side(style="thin", color="CBD5E1"),
            top=Side(style="thin", color="CBD5E1"),
            bottom=Side(style="thin", color="CBD5E1"),
        )
        fill_zebra = PatternFill(start_color="F8FAFC", end_color="F8FAFC", fill_type="solid")

        dias_nombre = {1: "Lunes", 2: "Martes", 3: "Miércoles", 4: "Jueves", 5: "Viernes"}

        ws1 = wb.active
        ws1.title = "Cronograma de Tracción"
        ws1.views.sheetView[0].showGridLines = True

        ws1["A1"] = f"PLAN SEMANAL DE TRACCIÓN DE CONTENEDORES{etiqueta_origen} - SEMANA {semana} / {anio}"
        ws1["A1"].font = font_title
        ws1["A2"] = f"Período: {datos['fecha_inicio_semana']} al {datos['fecha_fin_semana']} | Estado: {datos['estado']} | Total Contenedores: {len(datos['contenedores'])}"
        ws1["A2"].font = font_sub

        headers_ws1 = [
            "Día", "Fecha Asignada", "Contenedor", "Factura / BL",
            "Origen", "Buque / Vessel", "ETA BSAS", "Estado Tracking",
            "Total Piezas", "Cant. PNs", "Observaciones"
        ]

        for c_idx, h in enumerate(headers_ws1, start=1):
            cell = ws1.cell(row=4, column=c_idx, value=h)
            cell.fill = fill_header
            cell.font = font_header
            cell.alignment = align_center
            cell.border = border_thin

        row_idx = 5
        tot_piezas_semana = Decimal("0")
        for cont in datos["contenedores"]:
            piezas = cont.get("piezas", [])
            tot_piezas_cont = sum(p["cantidad"] for p in piezas)
            tot_piezas_semana += tot_piezas_cont
            cant_pns = len(piezas)
            dia_str = dias_nombre.get(cont["dia_semana"], f"Día {cont['dia_semana']}")

            row_data = [
                (dia_str, align_left, "@"),
                (str(cont["fecha_asignada"]), align_center, "YYYY-MM-DD"),
                (cont["numero_contenedor"], align_center, "@"),
                (cont["numero_factura"] or "-", align_center, "@"),
                (cont["origen"] or "-", align_center, "@"),
                (cont["vessel"] or "-", align_left, "@"),
                (str(cont["fecha_arribo_pais"]) if cont["fecha_arribo_pais"] else "-", align_center, "YYYY-MM-DD"),
                (cont["estado_tracking"] or ("ARRIVED" if cont["arribada"] else "EN TRANSITO"), align_center, "@"),
                (float(tot_piezas_cont), align_right, "#,##0"),
                (cant_pns, align_center, "0"),
                (cont["observaciones"] or "", align_left, "@"),
            ]

            is_even = (row_idx % 2 == 0)
            for c_idx, (val, al, fmt) in enumerate(row_data, start=1):
                cell = ws1.cell(row=row_idx, column=c_idx, value=val)
                cell.font = font_body
                cell.alignment = al
                cell.border = border_thin
                cell.number_format = fmt
                if is_even:
                    cell.fill = fill_zebra
            row_idx += 1

        ws1.cell(row=row_idx, column=1, value="TOTAL GENERAL").font = font_bold
        ws1.cell(row=row_idx, column=1).alignment = align_left
        ws1.cell(row=row_idx, column=1).border = border_thin
        for c in range(2, 9):
            ws1.cell(row=row_idx, column=c).border = border_thin

        cell_tot = ws1.cell(row=row_idx, column=9, value=float(tot_piezas_semana))
        cell_tot.font = font_bold
        cell_tot.alignment = align_right
        cell_tot.border = border_thin
        cell_tot.number_format = "#,##0"

        cell_cnt = ws1.cell(row=row_idx, column=10, value=len(datos["contenedores"]))
        cell_cnt.font = font_bold
        cell_cnt.alignment = align_center
        cell_cnt.border = border_thin
        cell_cnt.number_format = "0"
        ws1.cell(row=row_idx, column=11).border = border_thin

        for col in ws1.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            col_letter = get_column_letter(col[0].column)
            ws1.column_dimensions[col_letter].width = max(max_len + 3, 11)

        ws2 = wb.create_sheet(title="Detalle de Piezas")
        ws2.views.sheetView[0].showGridLines = True

        ws2["A1"] = f"PACKING LIST CONSOLIDADO - PLAN SEMANA {semana} / {anio}"
        ws2["A1"].font = font_title
        ws2["A2"] = f"Desglose de partes y cantidades asignadas por contenedor"
        ws2["A2"].font = font_sub

        headers_ws2 = [
            "Día", "Fecha", "Contenedor", "Factura", "Part Number Factura",
            "Código Material BOM", "Descripción del Material", "Cantidad", "Unidad"
        ]

        for c_idx, h in enumerate(headers_ws2, start=1):
            cell = ws2.cell(row=4, column=c_idx, value=h)
            cell.fill = fill_header
            cell.font = font_header
            cell.alignment = align_center
            cell.border = border_thin

        row_idx2 = 5
        for cont in datos["contenedores"]:
            dia_str = dias_nombre.get(cont["dia_semana"], f"Día {cont['dia_semana']}")
            for p in cont.get("piezas", []):
                p_row = [
                    (dia_str, align_left, "@"),
                    (str(cont["fecha_asignada"]), align_center, "YYYY-MM-DD"),
                    (cont["numero_contenedor"], align_center, "@"),
                    (cont["numero_factura"] or "-", align_center, "@"),
                    (p["pn_factura"], align_left, "@"),
                    (p["id_material"] or "SIN_MAPEO", align_left, "@"),
                    (p["nombre_material"], align_left, "@"),
                    (float(p["cantidad"]), align_right, "#,##0.00"),
                    (p["unidad"], align_center, "@"),
                ]
                is_even2 = (row_idx2 % 2 == 0)
                for c_idx, (val, al, fmt) in enumerate(p_row, start=1):
                    cell = ws2.cell(row=row_idx2, column=c_idx, value=val)
                    cell.font = font_body
                    cell.alignment = al
                    cell.border = border_thin
                    cell.number_format = fmt
                    if is_even2:
                        cell.fill = fill_zebra
                row_idx2 += 1

        for col in ws2.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            col_letter = get_column_letter(col[0].column)
            ws2.column_dimensions[col_letter].width = max(max_len + 3, 12)

        buf = io.BytesIO()
        wb.save(buf)
        sufijo_archivo = f"_{datos['origen']}" if datos.get("origen") else ""
        filename = f"Plan_Traccion_Semana_{semana}_{anio}{sufijo_archivo}.xlsx"
        return buf.getvalue(), filename
