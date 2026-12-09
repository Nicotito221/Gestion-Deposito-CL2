import { useEffect, useMemo, useState } from "react";
import { CalendarDays, ChevronDown, ChevronLeft, ChevronRight } from "lucide-react";
import { Popover, PopoverContent, PopoverTrigger } from "./ui/popover";
import type { RundownPeriodoItem } from "../services/api";

const MESES_CORTOS = ["Ene", "Feb", "Mar", "Abr", "May", "Jun", "Jul", "Ago", "Sep", "Oct", "Nov", "Dic"];

type EstadoPeriodo = "firme" | "finalizado" | "extendido" | "proyectado";

const ESTILOS: Record<EstadoPeriodo, { celda: string; activa: string; punto: string; nombre: string }> = {
  firme: {
    celda: "border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100",
    activa: "border-emerald-600 bg-emerald-600 text-white",
    punto: "bg-emerald-500",
    nombre: "Firme",
  },
  finalizado: {
    celda: "border-slate-200 bg-slate-50 text-slate-500 hover:bg-slate-100",
    activa: "border-slate-600 bg-slate-600 text-white",
    punto: "bg-slate-400",
    nombre: "Finalizado",
  },
  extendido: {
    celda: "border-purple-300 bg-purple-50 text-purple-800 hover:bg-purple-100",
    activa: "border-purple-600 bg-purple-600 text-white",
    punto: "bg-purple-500",
    nombre: "Extendido",
  },
  proyectado: {
    celda: "border-blue-200 bg-white text-blue-800 hover:bg-blue-50",
    activa: "border-blue-600 bg-blue-600 text-white",
    punto: "bg-blue-400",
    nombre: "Proyectado",
  },
};

function estadoDe(p: RundownPeriodoItem): EstadoPeriodo {
  if (p.es_firme) return "firme";
  if (p.es_finalizado) return "finalizado";
  if (p.es_proyectado_manual) return "extendido";
  return "proyectado";
}

interface SelectorPeriodoProps {
  periodos: RundownPeriodoItem[];
  value: string;
  onChange: (periodo: string) => void;
}

export function SelectorPeriodo({ periodos, value, onChange }: SelectorPeriodoProps) {
  const [abierto, setAbierto] = useState(false);
  const porPeriodo = useMemo(() => new Map(periodos.map((p) => [p.periodo, p])), [periodos]);
  const anios = useMemo(() => Array.from(new Set(periodos.map((p) => p.anio))).sort((a, b) => a - b), [periodos]);
  const seleccionado = porPeriodo.get(value);
  const [anioVisible, setAnioVisible] = useState<number>(seleccionado?.anio ?? anios[0] ?? new Date().getFullYear());

  useEffect(() => {
    if (abierto && seleccionado) setAnioVisible(seleccionado.anio);
  }, [abierto, seleccionado]);

  const indiceAnio = anios.indexOf(anioVisible);
  const estadoSeleccionado = seleccionado ? estadoDe(seleccionado) : null;

  return (
    <Popover open={abierto} onOpenChange={setAbierto}>
      <PopoverTrigger asChild>
        <button
          type="button"
          className="h-8 w-60 inline-flex items-center justify-between gap-2 rounded-md border border-slate-300 bg-slate-50/50 px-3 text-xs font-medium text-slate-800 hover:bg-slate-100"
        >
          <span className="inline-flex items-center gap-2 truncate">
            <CalendarDays className="w-3.5 h-3.5 text-slate-500 shrink-0" />
            {seleccionado ? seleccionado.label : "Seleccionar Período"}
          </span>
          <span className="inline-flex items-center gap-1.5">
            {estadoSeleccionado && (
              <span className="inline-flex items-center gap-1 text-[10px] text-slate-500">
                <span className={`w-1.5 h-1.5 rounded-full ${ESTILOS[estadoSeleccionado].punto}`} />
                {ESTILOS[estadoSeleccionado].nombre}
              </span>
            )}
            <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
          </span>
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-72 p-3">
        <div className="flex items-center justify-between mb-2">
          <button
            type="button"
            aria-label="Año anterior"
            disabled={indiceAnio <= 0}
            onClick={() => setAnioVisible(anios[indiceAnio - 1])}
            className="h-7 w-7 inline-flex items-center justify-center rounded-md text-slate-600 hover:bg-slate-100 disabled:opacity-30 disabled:hover:bg-transparent"
          >
            <ChevronLeft className="w-4 h-4" />
          </button>
          <span className="text-sm font-semibold text-slate-800">{anioVisible}</span>
          <button
            type="button"
            aria-label="Año siguiente"
            disabled={indiceAnio === -1 || indiceAnio >= anios.length - 1}
            onClick={() => setAnioVisible(anios[indiceAnio + 1])}
            className="h-7 w-7 inline-flex items-center justify-center rounded-md text-slate-600 hover:bg-slate-100 disabled:opacity-30 disabled:hover:bg-transparent"
          >
            <ChevronRight className="w-4 h-4" />
          </button>
        </div>

        <div className="grid grid-cols-4 gap-1.5">
          {MESES_CORTOS.map((nombre, i) => {
            const clave = `${anioVisible}-${String(i + 1).padStart(2, "0")}`;
            const periodo = porPeriodo.get(clave);
            if (!periodo) {
              return (
                <div
                  key={clave}
                  className="h-10 rounded-md border border-dashed border-slate-200 text-[11px] text-slate-300 flex items-center justify-center select-none"
                >
                  {nombre}
                </div>
              );
            }
            const estilo = ESTILOS[estadoDe(periodo)];
            const activo = clave === value;
            return (
              <button
                key={clave}
                type="button"
                title={`${periodo.label} · ${estilo.nombre}`}
                onClick={() => {
                  onChange(clave);
                  setAbierto(false);
                }}
                className={`h-10 rounded-md border text-xs font-semibold flex flex-col items-center justify-center gap-0.5 transition-colors ${activo ? estilo.activa : estilo.celda}`}
              >
                {nombre}
                <span className={`w-1.5 h-1.5 rounded-full ${activo ? "bg-white" : estilo.punto}`} />
              </button>
            );
          })}
        </div>

        <div className="mt-3 pt-2 border-t border-slate-100 flex flex-wrap gap-x-3 gap-y-1">
          {(Object.keys(ESTILOS) as EstadoPeriodo[]).map((estado) => (
            <span key={estado} className="inline-flex items-center gap-1 text-[10px] text-slate-500">
              <span className={`w-1.5 h-1.5 rounded-full ${ESTILOS[estado].punto}`} />
              {ESTILOS[estado].nombre}
            </span>
          ))}
        </div>
      </PopoverContent>
    </Popover>
  );
}
