import { API_BASE_URL, apiFetch, descargarRespuesta, leerJson } from "./api";

const URL_CONTENEDORES = `${API_BASE_URL}/api/contenedores`;
const JSON_HEADERS: HeadersInit = { "Content-Type": "application/json" };

type Decimal = number | string;

export interface ContenedorPnConversionItem {
  id_conversion: number;
  pn_factura: string;
  id_material: string | null;
  sd: string | null;
  origen: string | null;
  activo: boolean;
  fecha_creacion: string;
  fecha_actualizacion: string | null;
}

export interface ContenedorPnConversionInput {
  pn_factura: string;
  id_material?: string | null;
  sd?: string | null;
  origen?: string | null;
  activo?: boolean;
}

export interface ContenedorDetalleItem {
  id_detalle: number;
  id_contenedor: number;
  pn_factura: string;
  id_material: string | null;
  cantidad: number;
}

export interface ContenedorItem {
  id_contenedor: number;
  numero_contenedor: string;
  codigo_secundario: string | null;
  id_factura: number;
  numero_factura: string | null;
  origen: string | null;
  estado_operativo: string;
  fecha_arribo_pais: string | null;
  arribada: boolean;
  disponible_desde: string | null;
  sin_eta: boolean;
  estado_tracking: string | null;
  detalles: ContenedorDetalleItem[];
}

export interface PlanTraccionDetalleItem {
  id_contenedor: number;
  numero_contenedor?: string | null;
  fecha_asignada: string;
  dia_semana: number;
  orden_dia: number;
  observaciones?: string | null;
  origen?: string | null;
}

export interface PlanTraccionSemanalInput {
  anio: number;
  semana: number;
  origen: string;
  fecha_inicio_semana: string;
  fecha_fin_semana: string;
  detalles: PlanTraccionDetalleItem[];
}

export interface PlanTraccionSemanalOut {
  id_plan: number;
  anio: number;
  semana: number;
  origen: string | null;
  fecha_inicio_semana: string;
  fecha_fin_semana: string;
  estado: "Borrador" | "Confirmado";
  id_usuario_creacion: number | null;
  id_usuario_confirmacion: number | null;
  fecha_creacion: string;
  fecha_confirmacion: string | null;
  detalles: PlanTraccionDetalleItem[];
  contenedores_ya_confirmados?: string[];
}

export type Criticidad = "QUIEBRE" | "ALERTA" | "CRITICA" | "SEGURA" | "SIN_CONSUMO";

export interface MaterialRundownDiaOut {
  fecha: string;
  dia_semana: number;
  stock_inicial: number;
  ingreso_contenedores: number;
  ingreso_rundown: number;
  ingreso_previsualizacion?: number;
  consumo: number;
  stock_cierre: number;
  doh: number;
  criticidad: Criticidad;
}

export interface MaterialRundownFilaOut {
  id_material: string;
  nombre_material: string;
  unidad: string;
  origen?: string | null;
  stock_actual: number;
  stock_desde_rundown: boolean;
  consumo_diario_promedio: number;
  dias: MaterialRundownDiaOut[];
  rescatada: boolean;
  quiebre_inevitable: boolean;
  sin_consumo: boolean;
}

export interface ResumenCriticidadOut {
  alerta_count: number;
  critica_count: number;
  segura_count: number;
  quiebre_count: number;
  sin_consumo_count: number;
}

export interface ProyeccionMensualFila {
  id_material: string;
  nombre_material: string;
  origen?: string | null;
  stock_desde_rundown: boolean;
  sin_consumo: boolean;
  consumo_diario_promedio: number;
  stock_cierre: number[];
  consumo: number[];
  contenedores: number[];
  otros_ingresos: number[];
  previsualizacion: number[];
  doh: (number | null)[];
}

export interface FacturaPrevisualizable {
  id_factura: number;
  numero_factura: string;
  origen?: string | null;
  contenedores: number;
  piezas: number;
  unidades: number;
  eta: string | null;
  fecha_previsualizada: string | null;
}

export interface ProyeccionMensualOut {
  anio: number;
  mes: number;
  fechas: string[];
  dias_no_laborables: string[];
  contenedores_por_dia: number[];
  previsualizaciones: FacturaPrevisualizable[];
  filas: ProyeccionMensualFila[];
  umbral_alerta: number;
  umbral_critico: number;
}

export interface SimulacionRundownOut {
  fecha_inicio_semana: string;
  fecha_fin_semana: string;
  total_contenedores_asignados: number;
  asignacion_por_dia: Record<string, ContenedorItem[]>;
  filas: MaterialRundownFilaOut[];
  resumen: ResumenCriticidadOut;
  dias_no_laborables: string[];
  umbral_alerta: number;
  umbral_critico: number;
}

export interface ConversionImportResult {
  total_filas: number;
  insertados: number;
  actualizados: number;
  mensaje: string;
}

export interface ShipmentImportResult {
  total_filas: number;
  facturas_procesadas: number;
  contenedores_procesados: number;
  contenedores_fuera_ventana: number;
  mensaje: string;
}

export interface PackingListImportResult {
  contenedores_procesados: number;
  detalles_guardados: number;
  piezas_sin_mapeo: number;
  contenedores_confirmados_omitidos: number;
  mensaje: string;
}

export type PeriodoTraccion = "DIARIO" | "SEMANAL" | "MENSUAL";

export interface ReglaTraccionOrigen {
  origen: string;
  periodo: PeriodoTraccion;
  cantidad_max: number;
  cantidad_min?: number | null;
}

export interface UsoMensualOrigen {
  origen: string;
  anio: number;
  mes: number;
  cantidad: number;
}

export interface VentanaOrigen {
  origen: string;
  ventana_dias: number;
}

export interface ReglasTraccionOut {
  reglas: ReglaTraccionOrigen[];
  ventanas: VentanaOrigen[];
  ventana_dias_default: number;
  uso_mensual_externo: UsoMensualOrigen[];
}

type ConDecimales<T, K extends keyof T> = Omit<T, K> & { [P in K]: Decimal };

type DetalleCrudo = ConDecimales<ContenedorDetalleItem, "cantidad">;
type ContenedorCrudo = Omit<ContenedorItem, "detalles"> & { detalles: DetalleCrudo[] };
type DiaCrudo = ConDecimales<
  MaterialRundownDiaOut,
  "stock_inicial" | "ingreso_contenedores" | "ingreso_rundown" | "consumo" | "stock_cierre"
>;
type FilaCruda = Omit<ConDecimales<MaterialRundownFilaOut, "stock_actual" | "consumo_diario_promedio">, "dias"> & {
  dias: DiaCrudo[];
};
type SimulacionCruda = Omit<SimulacionRundownOut, "filas" | "asignacion_por_dia"> & {
  filas: FilaCruda[];
  asignacion_por_dia: Record<string, ContenedorCrudo[]>;
};

function aContenedor(c: ContenedorCrudo): ContenedorItem {
  return { ...c, detalles: c.detalles.map((d) => ({ ...d, cantidad: Number(d.cantidad) })) };
}

function aSimulacion(s: SimulacionCruda): SimulacionRundownOut {
  return {
    ...s,
    asignacion_por_dia: Object.fromEntries(
      Object.entries(s.asignacion_por_dia).map(([dia, lista]) => [dia, lista.map(aContenedor)])
    ),
    filas: s.filas.map((f) => ({
      ...f,
      stock_actual: Number(f.stock_actual),
      consumo_diario_promedio: Number(f.consumo_diario_promedio),
      dias: f.dias.map((d) => ({
        ...d,
        stock_inicial: Number(d.stock_inicial),
        ingreso_contenedores: Number(d.ingreso_contenedores),
        ingreso_rundown: Number(d.ingreso_rundown),
        consumo: Number(d.consumo),
        stock_cierre: Number(d.stock_cierre),
      })),
    })),
  };
}

function archivo(file: File, extras: Record<string, string | undefined> = {}): FormData {
  const formData = new FormData();
  formData.append("file", file);
  Object.entries(extras).forEach(([clave, valor]) => {
    if (valor) formData.append(clave, valor);
  });
  return formData;
}

export async function inspectExcelSheets(file: File): Promise<string[]> {
  const res = await apiFetch(`${URL_CONTENEDORES}/inspect-sheets`, { method: "POST", body: archivo(file) });
  return leerJson<string[]>(res, "Error al inspeccionar hojas del archivo Excel");
}

export async function importarConversion(file: File, origen?: string): Promise<ConversionImportResult> {
  const res = await apiFetch(`${URL_CONTENEDORES}/importar-conversion`, {
    method: "POST",
    body: archivo(file, { origen }),
  });
  return leerJson<ConversionImportResult>(res, "Error al importar tabla de conversión");
}

export async function importarShipment(
  file: File,
  sheetName?: string,
  origen?: string,
  hojas?: string[]
): Promise<ShipmentImportResult> {
  const res = await apiFetch(`${URL_CONTENEDORES}/importar-shipment`, {
    method: "POST",
    body: archivo(file, { hojas: hojas && hojas.length > 0 ? hojas.join(",") : undefined, sheet_name: sheetName, origen }),
  });
  return leerJson<ShipmentImportResult>(res, "Error al importar archivo V-T Shipment");
}

export async function importarPackingList(file: File, origen?: string): Promise<PackingListImportResult> {
  const res = await apiFetch(`${URL_CONTENEDORES}/importar-packing-list`, {
    method: "POST",
    body: archivo(file, { origen }),
  });
  return leerJson<PackingListImportResult>(res, "Error al importar Inbound Plan");
}

export async function getContenedoresDisponibles(
  arribadosOnly: boolean = true,
  origen?: string,
  anio?: number,
  semana?: number
): Promise<ContenedorItem[]> {
  const qs = new URLSearchParams({ arribados_only: String(arribadosOnly) });
  if (origen) qs.append("origen", origen);
  if (anio !== undefined) qs.append("anio", String(anio));
  if (semana !== undefined) qs.append("semana", String(semana));
  const res = await apiFetch(`${URL_CONTENEDORES}/disponibles?${qs.toString()}`);
  const lista = await leerJson<ContenedorCrudo[]>(res, "Error al consultar contenedores disponibles");
  return lista.map(aContenedor);
}

export async function getConversionesPn(origen?: string): Promise<ContenedorPnConversionItem[]> {
  const qs = origen ? `?${new URLSearchParams({ origen }).toString()}` : "";
  const res = await apiFetch(`${URL_CONTENEDORES}/conversiones${qs}`);
  return leerJson<ContenedorPnConversionItem[]>(res, "Error al consultar conversiones de Part Numbers");
}

export async function guardarConversionPn(
  data: ContenedorPnConversionInput
): Promise<{ insertados: number; actualizados: number }> {
  const res = await apiFetch(`${URL_CONTENEDORES}/conversiones`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(data),
  });
  return leerJson<{ insertados: number; actualizados: number }>(res, "Error al guardar conversión de Part Number");
}

export async function simularPlanSemanal(params: {
  fecha_lunes: string;
  asignacion: Record<number, number[]>;
  origen?: string;
}): Promise<SimulacionRundownOut> {
  const res = await apiFetch(`${URL_CONTENEDORES}/simular`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(params),
  });
  return aSimulacion(await leerJson<SimulacionCruda>(res, "Error al simular el plan semanal"));
}

export async function sugerirPlanSemanal(params: {
  fecha_lunes: string;
  origen?: string;
  arribados_only: boolean;
}): Promise<SimulacionRundownOut> {
  const res = await apiFetch(`${URL_CONTENEDORES}/sugerir`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(params),
  });
  return aSimulacion(await leerJson<SimulacionCruda>(res, "Error al calcular la sugerencia"));
}

export async function guardarPlanSemanal(plan: PlanTraccionSemanalInput): Promise<PlanTraccionSemanalOut> {
  const res = await apiFetch(`${URL_CONTENEDORES}/guardar-plan`, {
    method: "POST",
    headers: JSON_HEADERS,
    body: JSON.stringify(plan),
  });
  return leerJson<PlanTraccionSemanalOut>(res, "Error al guardar el plan semanal");
}

export async function modificarPlanConfirmado(plan: PlanTraccionSemanalInput): Promise<PlanTraccionSemanalOut> {
  const res = await apiFetch(`${URL_CONTENEDORES}/modificar-plan`, {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify(plan),
  });
  return leerJson<PlanTraccionSemanalOut>(res, "Error al modificar el plan confirmado");
}

export async function confirmarPlanSemanal(idPlan: number): Promise<{ ok: boolean; mensaje: string }> {
  const res = await apiFetch(`${URL_CONTENEDORES}/confirmar-plan/${idPlan}`, { method: "POST" });
  return leerJson<{ ok: boolean; mensaje: string }>(res, "Error al confirmar el plan semanal");
}

export async function exportarPlanExcel(anio: number, semana: number, origen?: string): Promise<void> {
  const qs = new URLSearchParams({ anio: String(anio), semana: String(semana) });
  if (origen) qs.append("origen", origen);
  const res = await apiFetch(`${URL_CONTENEDORES}/plan/exportar-excel?${qs.toString()}`);
  await descargarRespuesta(res, `Plan_Traccion_Sem${semana}_${anio}.xlsx`, "Error al exportar el plan semanal a Excel");
}

export async function getProyeccionMensual(
  anio: number,
  mes: number,
  origen?: string,
  incluirPrevisualizacion: boolean = true
): Promise<ProyeccionMensualOut> {
  const qs = new URLSearchParams({
    anio: String(anio),
    mes: String(mes),
    incluir_previsualizacion: String(incluirPrevisualizacion),
  });
  if (origen) qs.set("origen", origen);
  const res = await apiFetch(`${URL_CONTENEDORES}/proyeccion-mensual?${qs.toString()}`);
  return leerJson<ProyeccionMensualOut>(res, "Error al calcular la proyección mensual");
}

export async function getFacturasPrevisualizables(origen?: string): Promise<FacturaPrevisualizable[]> {
  const qs = origen ? `?${new URLSearchParams({ origen }).toString()}` : "";
  const res = await apiFetch(`${URL_CONTENEDORES}/previsualizacion/facturas${qs}`);
  return leerJson<FacturaPrevisualizable[]>(res, "Error al consultar las facturas");
}

export async function guardarPrevisualizacion(idFactura: number, fecha: string): Promise<FacturaPrevisualizable> {
  const res = await apiFetch(`${URL_CONTENEDORES}/previsualizacion`, {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify({ id_factura: idFactura, fecha }),
  });
  return leerJson<FacturaPrevisualizable>(res, "Error al guardar la previsualización");
}

export async function quitarPrevisualizacion(idFactura: number): Promise<void> {
  const res = await apiFetch(`${URL_CONTENEDORES}/previsualizacion/${idFactura}`, { method: "DELETE" });
  if (!res.ok) await leerJson<unknown>(res, "Error al quitar la previsualización");
}

export type MotivoDesactivacion = "YA_TRACCIONADO" | "RETENIDO" | "OTRO";

export const MOTIVOS_DESACTIVACION: Record<MotivoDesactivacion, string> = {
  YA_TRACCIONADO: "Ya traccionado con el Excel",
  RETENIDO: "Retenido",
  OTRO: "Otro",
};

export interface DesactivarContenedoresIn {
  motivo: MotivoDesactivacion;
  detalle?: string | null;
}

export interface CambioActivacionOut {
  contenedores: string[];
  mensaje: string;
}

export interface ContenedorGestion {
  id_contenedor: number;
  numero_contenedor: string;
  id_factura: number;
  numero_factura: string | null;
  origen: string | null;
  fecha_arribo: string | null;
  desactivado: boolean;
  en_plan_confirmado: boolean;
  motivo: MotivoDesactivacion | null;
  detalle: string | null;
  usuario: string | null;
  fecha: string | null;
}

export async function getContenedoresGestion(origen?: string): Promise<ContenedorGestion[]> {
  const qs = origen ? `?${new URLSearchParams({ origen }).toString()}` : "";
  const res = await apiFetch(`${URL_CONTENEDORES}/gestion${qs}`);
  return leerJson<ContenedorGestion[]>(res, "Error al listar los contenedores");
}

async function cambiarActivacion(ruta: string, datos: DesactivarContenedoresIn | null, error: string): Promise<CambioActivacionOut> {
  const res = await apiFetch(`${URL_CONTENEDORES}/${ruta}`, {
    method: "POST",
    headers: datos ? JSON_HEADERS : undefined,
    body: datos ? JSON.stringify(datos) : undefined,
  });
  return leerJson<CambioActivacionOut>(res, error);
}

export function desactivarContenedor(idContenedor: number, datos: DesactivarContenedoresIn): Promise<CambioActivacionOut> {
  return cambiarActivacion(`${idContenedor}/desactivar`, datos, "Error al desactivar el contenedor");
}

export function reactivarContenedor(idContenedor: number): Promise<CambioActivacionOut> {
  return cambiarActivacion(`${idContenedor}/reactivar`, null, "Error al reactivar el contenedor");
}

export function desactivarFactura(idFactura: number, datos: DesactivarContenedoresIn): Promise<CambioActivacionOut> {
  return cambiarActivacion(`facturas/${idFactura}/desactivar`, datos, "Error al desactivar la factura");
}

export function reactivarFactura(idFactura: number): Promise<CambioActivacionOut> {
  return cambiarActivacion(`facturas/${idFactura}/reactivar`, null, "Error al reactivar la factura");
}

export async function getReglasTraccion(fechaLunes?: string): Promise<ReglasTraccionOut> {
  const qs = fechaLunes ? `?${new URLSearchParams({ fecha_lunes: fechaLunes }).toString()}` : "";
  const res = await apiFetch(`${URL_CONTENEDORES}/reglas-traccion${qs}`);
  return leerJson<ReglasTraccionOut>(res, "Error al consultar reglas de tracción");
}

export async function guardarReglasTraccion(
  reglas: ReglaTraccionOrigen[],
  ventanas: VentanaOrigen[]
): Promise<ReglasTraccionOut> {
  const res = await apiFetch(`${URL_CONTENEDORES}/reglas-traccion`, {
    method: "PUT",
    headers: JSON_HEADERS,
    body: JSON.stringify({ reglas, ventanas }),
  });
  return leerJson<ReglasTraccionOut>(res, "Error al guardar reglas de tracción");
}

export async function getPlanesSemana(anio: number, semana: number): Promise<PlanTraccionSemanalOut[]> {
  const qs = new URLSearchParams({ anio: String(anio), semana: String(semana) });
  const res = await apiFetch(`${URL_CONTENEDORES}/planes?${qs.toString()}`);
  return leerJson<PlanTraccionSemanalOut[]>(res, "Error al consultar planes de la semana");
}
