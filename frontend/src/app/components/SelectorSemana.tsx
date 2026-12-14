import { useMemo, useState } from "react";
import { CalendarDays, ChevronLeft, ChevronRight } from "lucide-react";
import { es } from "date-fns/locale";
import { fechaAIso, isoAFecha } from "./DateInputAR";
import { Button } from "./ui/button";
import { Calendar } from "./ui/calendar";
import { Popover, PopoverContent, PopoverTrigger } from "./ui/popover";
import { formatoFechaCorta, normalizarALunes, semanaIso, sumarDias } from "./contenedores/fechas";

interface SelectorSemanaProps {
  lunes: string;
  onCambio: (lunes: string) => void;
  diasPorSemana?: number;
}

export function SelectorSemana({ lunes, onCambio, diasPorSemana = 5 }: SelectorSemanaProps) {
  const [abierto, setAbierto] = useState<boolean>(false);
  const { anio, semana } = useMemo(() => semanaIso(lunes), [lunes]);
  const fin = sumarDias(lunes, diasPorSemana - 1);
  const rango = useMemo(() => {
    const desde = isoAFecha(lunes);
    const hasta = isoAFecha(fin);
    return desde && hasta ? { from: desde, to: hasta } : undefined;
  }, [lunes, fin]);

  return (
    <div className="flex items-center bg-slate-50 border border-slate-200 rounded-lg p-0.5">
      <Button variant="ghost" size="sm" className="h-7 w-7 p-0" onClick={() => onCambio(sumarDias(lunes, -7))} title="Semana anterior">
        <ChevronLeft className="w-4 h-4" />
      </Button>
      <Popover open={abierto} onOpenChange={setAbierto}>
        <PopoverTrigger asChild>
          <button
            type="button"
            className="flex items-center gap-1.5 px-2.5 h-7 text-xs font-semibold text-slate-800 rounded-md hover:bg-white"
          >
            <CalendarDays className="w-3.5 h-3.5 text-slate-500" />
            <span className="font-mono">
              {formatoFechaCorta(lunes)} al {formatoFechaCorta(fin)}
            </span>
            <span className="text-slate-500 font-medium">· Sem. {semana}/{anio}</span>
          </button>
        </PopoverTrigger>
        <PopoverContent className="w-auto p-0" align="start">
          <Calendar
            mode="range"
            locale={es}
            weekStartsOn={1}
            selected={rango}
            defaultMonth={isoAFecha(lunes)}
            onDayClick={(dia) => {
              onCambio(normalizarALunes(fechaAIso(dia)));
              setAbierto(false);
            }}
            initialFocus
          />
        </PopoverContent>
      </Popover>
      <Button variant="ghost" size="sm" className="h-7 w-7 p-0" onClick={() => onCambio(sumarDias(lunes, 7))} title="Semana siguiente">
        <ChevronRight className="w-4 h-4" />
      </Button>
    </div>
  );
}
