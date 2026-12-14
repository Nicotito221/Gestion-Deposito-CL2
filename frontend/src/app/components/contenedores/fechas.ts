import { fechaAIso, isoAFecha } from "../DateInputAR";
import { getTodayISODate } from "../ui/format";

export const DIAS_SEMANA = [1, 2, 3, 4, 5] as const;

export const DIAS_NOMBRES: Record<number, string> = {
  1: "Lunes",
  2: "Martes",
  3: "Miércoles",
  4: "Jueves",
  5: "Viernes",
};

export const DIAS_CORTOS: Record<number, string> = {
  1: "Lun",
  2: "Mar",
  3: "Mié",
  4: "Jue",
  5: "Vie",
};

function desdeIso(fecha: string): Date {
  return isoAFecha(fecha.split("T")[0]) ?? new Date(NaN);
}

export function hoyIso(): string {
  return getTodayISODate();
}

export function lunesActualOSiguiente(): string {
  const hoy = desdeIso(hoyIso());
  const dia = hoy.getDay();
  hoy.setDate(hoy.getDate() + (dia === 0 ? 1 : dia === 1 ? 0 : 8 - dia));
  return fechaAIso(hoy);
}

export function normalizarALunes(fecha: string): string {
  const dt = desdeIso(fecha);
  const dia = dt.getDay();
  dt.setDate(dt.getDate() + (dia === 0 ? -6 : 1 - dia));
  return fechaAIso(dt);
}

export function sumarDias(fecha: string, dias: number): string {
  const dt = desdeIso(fecha);
  dt.setDate(dt.getDate() + dias);
  return fechaAIso(dt);
}

export function semanaIso(fecha: string): { anio: number; semana: number } {
  const [y, m, d] = fecha.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d));
  const diaNum = dt.getUTCDay() || 7;
  dt.setUTCDate(dt.getUTCDate() + 4 - diaNum);
  const inicio = new Date(Date.UTC(dt.getUTCFullYear(), 0, 1));
  return {
    anio: dt.getUTCFullYear(),
    semana: Math.ceil(((dt.getTime() - inicio.getTime()) / 86400000 + 1) / 7),
  };
}

export function diasEntre(desde: string, hasta: string): number {
  return Math.round((desdeIso(hasta).getTime() - desdeIso(desde).getTime()) / 86400000);
}

export function formatoFecha(fecha: string | null | undefined): string {
  if (!fecha) return "—";
  const [y, m, d] = fecha.split("T")[0].split("-");
  return `${d}/${m}/${y}`;
}

export function formatoFechaCorta(fecha: string | null | undefined): string {
  if (!fecha) return "—";
  const [, m, d] = fecha.split("T")[0].split("-");
  return `${d}/${m}`;
}

export function formatoNumero(valor: number, decimales: number = 0): string {
  return Number(valor).toLocaleString("es-AR", { maximumFractionDigits: decimales });
}
