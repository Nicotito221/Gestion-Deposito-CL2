import { getAuthHeaders } from "./api";

const API_BASE_URL =
  import.meta.env.VITE_API_URL ||
  (typeof window !== "undefined" && window.location.port === "5174"
    ? `http://${window.location.hostname || "127.0.0.1"}:8002`
    : "http://127.0.0.1:8000");

function getMultipartAuthHeaders(): HeadersInit {
  const token = localStorage.getItem("auth_token");
  return token ? { Authorization: `Bearer ${token}` } : {};
}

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
}

export interface MaterialRundownDiaOut {
  fecha: string;
  dia_semana: number;
  stock_inicial: number;
  ingreso_contenedores: number;
  consumo: number;
  stock_cierre: number;
  doh: number;
  criticidad: "QUIEBRE" | "ALERTA" | "CRITICA" | "SEGURA";
}

export interface MaterialRundownFilaOut {
  id_material: string;
  nombre_material: string;
  unidad: string;
  origen?: string | null;
  stock_actual: number;
  consumo_diario_promedio: number;
  dias: MaterialRundownDiaOut[];
  rescatada: boolean;
  quiebre_inevitable: boolean;
}

export interface ResumenCriticidadOut {
  alerta_count: number;
  critica_count: number;
  segura_count: number;
  quiebre_count: number;
}

export interface SimulacionRundownOut {
  fecha_inicio_semana: string;
  fecha_fin_semana: string;
  total_contenedores_asignados: number;
  asignacion_por_dia: Record<string, ContenedorItem[]>;
  filas: MaterialRundownFilaOut[];
  resumen: ResumenCriticidadOut;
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
  mensaje: string;
}

export interface PackingListImportResult {
  contenedores_procesados: number;
  detalles_guardados: number;
  piezas_sin_mapeo: number;
  mensaje: string;
}

export async function inspectExcelSheets(file: File): Promise<string[]> {
  const formData = new FormData();
  formData.append("file", file);
  const res = await fetch(`${API_BASE_URL}/api/contenedores/inspect-sheets`, {
    method: "POST",
    headers: getMultipartAuthHeaders(),
    body: formData,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al inspeccionar hojas del archivo Excel");
  }
  return res.json();
}

export async function importarConversion(
  file: File,
  origen?: string
): Promise<ConversionImportResult> {
  const formData = new FormData();
  formData.append("file", file);
  if (origen) {
    formData.append("origen", origen);
  }
  const res = await fetch(`${API_BASE_URL}/api/contenedores/importar-conversion`, {
    method: "POST",
    headers: getMultipartAuthHeaders(),
    body: formData,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al importar tabla de conversión");
  }
  return res.json();
}

export async function importarShipment(
  file: File,
  sheetName?: string,
  origen?: string,
  hojas?: string[]
): Promise<ShipmentImportResult> {
  const formData = new FormData();
  formData.append("file", file);
  if (hojas && hojas.length > 0) {
    formData.append("hojas", hojas.join(","));
  }
  if (sheetName) {
    formData.append("sheet_name", sheetName);
  }
  if (origen) {
    formData.append("origen", origen);
  }
  const res = await fetch(`${API_BASE_URL}/api/contenedores/importar-shipment`, {
    method: "POST",
    headers: getMultipartAuthHeaders(),
    body: formData,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al importar archivo V-T Shipment");
  }
  return res.json();
}

export async function importarPackingList(
  file: File,
  origen?: string
): Promise<PackingListImportResult> {
  const formData = new FormData();
  formData.append("file", file);
  if (origen) {
    formData.append("origen", origen);
  }
  const res = await fetch(`${API_BASE_URL}/api/contenedores/importar-packing-list`, {
    method: "POST",
    headers: getMultipartAuthHeaders(),
    body: formData,
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al importar Inbound Plan / Packing List de contenedores");
  }
  return res.json();
}

export async function getContenedoresDisponibles(
  arribadosOnly: boolean = true,
  origen?: string,
  anio?: number,
  semana?: number
): Promise<ContenedorItem[]> {
  const qs = new URLSearchParams();
  qs.append("arribados_only", String(arribadosOnly));
  if (origen) {
    qs.append("origen", origen);
  }
  if (anio !== undefined) {
    qs.append("anio", String(anio));
  }
  if (semana !== undefined) {
    qs.append("semana", String(semana));
  }
  const res = await fetch(`${API_BASE_URL}/api/contenedores/disponibles?${qs.toString()}`, {
    headers: getAuthHeaders(),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al consultar contenedores disponibles");
  }
  return res.json();
}

export async function getConversionesPn(origen?: string): Promise<ContenedorPnConversionItem[]> {
  const qs = new URLSearchParams();
  if (origen) {
    qs.append("origen", origen);
  }
  const queryStr = qs.toString();
  const res = await fetch(
    `${API_BASE_URL}/api/contenedores/conversiones${queryStr ? `?${queryStr}` : ""}`,
    { headers: getAuthHeaders() }
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al consultar conversiones de Part Numbers");
  }
  return res.json();
}

export async function guardarConversionPn(
  data: ContenedorPnConversionInput
): Promise<{ insertados: number; actualizados: number }> {
  const res = await fetch(`${API_BASE_URL}/api/contenedores/conversiones`, {
    method: "POST",
    headers: getAuthHeaders(),
    body: JSON.stringify(data),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al guardar conversión de Part Number");
  }
  return res.json();
}

export async function simularPlanSemanal(params: {
  fecha_lunes: string;
  asignacion: Record<number, number[]>;
  origen?: string;
}): Promise<SimulacionRundownOut> {
  const res = await fetch(`${API_BASE_URL}/api/contenedores/simular`, {
    method: "POST",
    headers: getAuthHeaders(),
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al ejecutar simulación del plan semanal");
  }
  return res.json();
}

export async function sugerirPlanSemanal(params: {
  fecha_lunes: string;
  origen?: string;
  arribados_only: boolean;
}): Promise<SimulacionRundownOut> {
  const res = await fetch(`${API_BASE_URL}/api/contenedores/sugerir`, {
    method: "POST",
    headers: getAuthHeaders(),
    body: JSON.stringify(params),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al calcular sugerencia inteligente");
  }
  return res.json();
}

export async function getPlanSemanal(
  anio: number,
  semana: number
): Promise<PlanTraccionSemanalOut | null> {
  const qs = new URLSearchParams({
    anio: String(anio),
    semana: String(semana),
  });
  const res = await fetch(`${API_BASE_URL}/api/contenedores/plan?${qs.toString()}`, {
    headers: getAuthHeaders(),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al consultar plan semanal");
  }
  return res.json();
}

export async function guardarPlanSemanal(
  data: PlanTraccionSemanalInput
): Promise<PlanTraccionSemanalOut> {
  const res = await fetch(`${API_BASE_URL}/api/contenedores/guardar-plan`, {
    method: "POST",
    headers: getAuthHeaders(),
    body: JSON.stringify(data),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al guardar borrador del plan semanal");
  }
  return res.json();
}

export async function confirmarPlanSemanal(
  idPlan: number
): Promise<{ ok: boolean; mensaje: string }> {
  const res = await fetch(`${API_BASE_URL}/api/contenedores/confirmar-plan/${idPlan}`, {
    method: "POST",
    headers: getAuthHeaders(),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al confirmar plan semanal");
  }
  return res.json();
}

export async function exportarPlanExcel(anio: number, semana: number, origen?: string): Promise<void> {
  const qs = new URLSearchParams({ anio: String(anio), semana: String(semana) });
  if (origen) qs.set("origen", origen);
  const res = await fetch(
    `${API_BASE_URL}/api/contenedores/plan/exportar-excel?${qs.toString()}`,
    {
      method: "GET",
      headers: getMultipartAuthHeaders(),
    }
  );
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al exportar el plan semanal a Excel");
  }
  const blob = await res.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = `Plan_Traccion_Semana_${semana}_${anio}${origen ? `_${origen}` : ""}.xlsx`;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  window.URL.revokeObjectURL(url);
}

export type PeriodoTraccion = "DIARIO" | "SEMANAL" | "MENSUAL";

export interface ReglaTraccionOrigen {
  origen: string;
  periodo: PeriodoTraccion;
  cantidad_max: number;
}

export interface UsoMensualOrigen {
  origen: string;
  anio: number;
  mes: number;
  cantidad: number;
}

export interface ReglasTraccionOut {
  reglas: ReglaTraccionOrigen[];
  uso_mensual_externo: UsoMensualOrigen[];
}

export async function getReglasTraccion(fechaLunes?: string): Promise<ReglasTraccionOut> {
  const qs = fechaLunes ? `?${new URLSearchParams({ fecha_lunes: fechaLunes }).toString()}` : "";
  const res = await fetch(`${API_BASE_URL}/api/contenedores/reglas-traccion${qs}`, {
    headers: getAuthHeaders(),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al consultar reglas de tracción");
  }
  return res.json();
}

export async function guardarReglasTraccion(reglas: ReglaTraccionOrigen[]): Promise<ReglasTraccionOut> {
  const res = await fetch(`${API_BASE_URL}/api/contenedores/reglas-traccion`, {
    method: "PUT",
    headers: getAuthHeaders(),
    body: JSON.stringify({ reglas }),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al guardar reglas de tracción");
  }
  return res.json();
}

export async function getPlanesSemana(anio: number, semana: number): Promise<PlanTraccionSemanalOut[]> {
  const qs = new URLSearchParams({ anio: String(anio), semana: String(semana) });
  const res = await fetch(`${API_BASE_URL}/api/contenedores/planes?${qs.toString()}`, {
    headers: getAuthHeaders(),
  });
  if (!res.ok) {
    const err = await res.json().catch(() => ({}));
    throw new Error(err.detail || "Error al consultar planes de la semana");
  }
  return res.json();
}
