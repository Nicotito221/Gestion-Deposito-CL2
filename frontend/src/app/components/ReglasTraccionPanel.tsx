import { useRef, useState } from "react";
import { CalendarClock, Loader2, Plus, Save, Settings2, Trash2, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "./ui/button";
import { Card, CardContent } from "./ui/card";
import { Input } from "./ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "./ui/select";
import {
  PeriodoTraccion,
  ReglaTraccionOrigen,
  VentanaOrigen,
  guardarReglasTraccion,
} from "../services/contenedorService";
import { mensajeError } from "../services/api";

type Editable<T> = T & { clave: number };

const PERIODOS: { value: PeriodoTraccion; label: string }[] = [
  { value: "DIARIO", label: "por día" },
  { value: "SEMANAL", label: "por semana" },
  { value: "MENSUAL", label: "por mes" },
];

interface ReglasTraccionPanelProps {
  reglas: ReglaTraccionOrigen[];
  ventanas: VentanaOrigen[];
  ventanaDefault: number;
  origenes: string[];
  onGuardado: (reglas: ReglaTraccionOrigen[], ventanas: VentanaOrigen[]) => void;
  onCerrar: () => void;
}

export function ReglasTraccionPanel({
  reglas,
  ventanas,
  ventanaDefault,
  origenes,
  onGuardado,
  onCerrar,
}: ReglasTraccionPanelProps) {
  const siguienteClave = useRef<number>(0);
  const conClave = <T,>(item: T): Editable<T> => ({ ...item, clave: siguienteClave.current++ });
  const [borrador, setBorrador] = useState<Editable<ReglaTraccionOrigen>[]>(() => reglas.map(conClave));
  const [borradorVentanas, setBorradorVentanas] = useState<Editable<VentanaOrigen>[]>(() => ventanas.map(conClave));
  const [guardando, setGuardando] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const actualizar = (idx: number, cambios: Partial<ReglaTraccionOrigen>) => {
    setBorrador((prev) => prev.map((r, i) => (i === idx ? { ...r, ...cambios } : r)));
  };

  const actualizarVentana = (idx: number, cambios: Partial<VentanaOrigen>) => {
    setBorradorVentanas((prev) => prev.map((v, i) => (i === idx ? { ...v, ...cambios } : v)));
  };

  const origenLibre = (): string =>
    origenes.find((o) => !borradorVentanas.some((v) => v.origen === o)) ?? "";

  const guardar = async () => {
    setError(null);
    const limpias: ReglaTraccionOrigen[] = borrador.map((r) => ({
      origen: r.origen.trim().toUpperCase(),
      periodo: r.periodo,
      cantidad_max: r.cantidad_max,
      cantidad_min: r.periodo === "DIARIO" && r.cantidad_min ? r.cantidad_min : null,
    }));
    const ventanasLimpias: VentanaOrigen[] = borradorVentanas.map((v) => ({
      origen: v.origen.trim().toUpperCase(),
      ventana_dias: v.ventana_dias,
    }));
    if (limpias.some((r) => !r.origen || !Number.isInteger(r.cantidad_max) || r.cantidad_max < 1)) {
      setError("Cada regla necesita un origen y una cantidad entera mayor a 0.");
      return;
    }
    if (limpias.some((r) => r.cantidad_min != null && (!Number.isInteger(r.cantidad_min) || r.cantidad_min < 0 || r.cantidad_min > r.cantidad_max))) {
      setError("El mínimo diario tiene que ser un entero entre 0 y el máximo diario.");
      return;
    }
    if (ventanasLimpias.some((v) => !v.origen || !Number.isInteger(v.ventana_dias) || v.ventana_dias < 1 || v.ventana_dias > 3650)) {
      setError("Cada ventana necesita un origen y una cantidad de días entre 1 y 3650.");
      return;
    }
    setGuardando(true);
    try {
      const res = await guardarReglasTraccion(limpias, ventanasLimpias);
      onGuardado(res.reglas, res.ventanas);
      toast.success("Reglas y ventanas por origen guardadas.");
    } catch (err) {
      setError(mensajeError(err, "Error al guardar reglas"));
    } finally {
      setGuardando(false);
    }
  };

  const claseCampo = "h-8 text-xs";

  return (
    <Card className="shadow-xs border-slate-200">
      <CardContent className="p-5 space-y-5">
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <div className="p-2 rounded-lg bg-indigo-50 text-indigo-600">
              <Settings2 className="w-5 h-5" />
            </div>
            <div>
              <h3 className="text-sm font-semibold text-slate-900">Reglas por origen</h3>
              <p className="text-[11px] text-slate-500">Topes de tracción y antigüedad máxima de los contenedores activos.</p>
            </div>
          </div>
          <Button variant="ghost" size="sm" className="h-7 w-7 p-0" onClick={onCerrar} title="Cerrar">
            <X className="w-4 h-4" />
          </Button>
        </div>

        {error && <div className="bg-red-50 border border-red-200 text-red-800 px-3 py-2 rounded-lg text-xs">{error}</div>}

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          <section className="space-y-2">
            <div>
              <p className="text-xs font-semibold text-slate-800">Topes de tracción</p>
              <p className="text-[11px] text-slate-500">
                Máximo de contenedores a traer. Sin regla no hay tope. El tope mensual suma los planes confirmados de otras semanas.
                En la regla diaria podés fijar un mínimo: la sugerencia trae ese mínimo cada día hábil y solo suma uno más si hay piezas
                en quiebre o alerta, siempre sin pasar los topes.
              </p>
            </div>
            {borrador.length === 0 && <p className="text-xs text-slate-400 py-1">Ningún origen tiene tope.</p>}
            {borrador.map((item, idx) => (
              <div key={item.clave} className="flex flex-wrap items-center gap-2">
                <Input
                  list="reglas-origenes"
                  value={item.origen}
                  onChange={(e) => actualizar(idx, { origen: e.target.value.toUpperCase() })}
                  placeholder="Origen"
                  className={`${claseCampo} w-20 font-semibold uppercase`}
                />
                <Input
                  type="number"
                  min={1}
                  step={1}
                  value={item.cantidad_max}
                  onChange={(e) => actualizar(idx, { cantidad_max: Number(e.target.value) })}
                  className={`${claseCampo} w-20 text-right font-mono`}
                />
                <span className="text-xs text-slate-500">contenedores</span>
                <Select value={item.periodo} onValueChange={(v) => actualizar(idx, { periodo: v as PeriodoTraccion })}>
                  <SelectTrigger className="h-8 w-32 text-xs bg-white">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    {PERIODOS.map((p) => (
                      <SelectItem key={p.value} value={p.value} className="text-xs">
                        {p.label}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                {item.periodo === "DIARIO" && (
                  <>
                    <span className="text-xs text-slate-500">mín.</span>
                    <Input
                      type="number"
                      min={0}
                      max={item.cantidad_max}
                      step={1}
                      value={item.cantidad_min ?? ""}
                      placeholder="—"
                      onChange={(e) => actualizar(idx, { cantidad_min: e.target.value === "" ? null : Number(e.target.value) })}
                      className={`${claseCampo} w-16 text-right font-mono`}
                      title="Mínimo de contenedores a traer cada día hábil"
                    />
                  </>
                )}
                <Button variant="ghost" size="sm" className="h-7 w-7 p-0 text-slate-400 hover:text-red-600" onClick={() => setBorrador((prev) => prev.filter((_, i) => i !== idx))}>
                  <Trash2 className="w-3.5 h-3.5" />
                </Button>
              </div>
            ))}
            <Button
              variant="outline"
              size="sm"
              className="h-8 text-xs"
              onClick={() => setBorrador((prev) => [...prev, conClave<ReglaTraccionOrigen>({ origen: origenes[0] ?? "", periodo: "DIARIO", cantidad_max: 1 })])}
            >
              <Plus className="w-3.5 h-3.5" />
              Agregar tope
            </Button>
          </section>

          <section className="space-y-2">
            <div>
              <p className="text-xs font-semibold text-slate-800 flex items-center gap-1.5">
                <CalendarClock className="w-3.5 h-3.5 text-slate-500" />
                Ventana de contenedores activos
              </p>
              <p className="text-[11px] text-slate-500">
                Un contenedor con ETA más vieja que estos días se da por usado y deja de mostrarse. Los orígenes sin ventana usan{" "}
                {ventanaDefault} días.
              </p>
            </div>
            {borradorVentanas.length === 0 && (
              <p className="text-xs text-slate-400 py-1">Todos los orígenes usan {ventanaDefault} días.</p>
            )}
            {borradorVentanas.map((item, idx) => (
              <div key={item.clave} className="flex flex-wrap items-center gap-2">
                <Input
                  list="reglas-origenes"
                  value={item.origen}
                  onChange={(e) => actualizarVentana(idx, { origen: e.target.value.toUpperCase() })}
                  placeholder="Origen"
                  className={`${claseCampo} w-20 font-semibold uppercase`}
                />
                <span className="text-xs text-slate-500">activos hasta</span>
                <Input
                  type="number"
                  min={1}
                  max={3650}
                  step={1}
                  value={item.ventana_dias}
                  onChange={(e) => actualizarVentana(idx, { ventana_dias: Number(e.target.value) })}
                  className={`${claseCampo} w-20 text-right font-mono`}
                />
                <span className="text-xs text-slate-500">días después de la ETA</span>
                <Button
                  variant="ghost"
                  size="sm"
                  className="h-7 w-7 p-0 text-slate-400 hover:text-red-600"
                  onClick={() => setBorradorVentanas((prev) => prev.filter((_, i) => i !== idx))}
                >
                  <Trash2 className="w-3.5 h-3.5" />
                </Button>
              </div>
            ))}
            <Button
              variant="outline"
              size="sm"
              className="h-8 text-xs"
              onClick={() => setBorradorVentanas((prev) => [...prev, conClave<VentanaOrigen>({ origen: origenLibre(), ventana_dias: ventanaDefault })])}
            >
              <Plus className="w-3.5 h-3.5" />
              Agregar ventana
            </Button>
          </section>
        </div>

        <datalist id="reglas-origenes">
          {origenes.map((o) => (
            <option key={o} value={o} />
          ))}
        </datalist>

        <div className="flex justify-end">
          <Button size="sm" className="h-8 text-xs bg-slate-900 hover:bg-slate-800" onClick={guardar} disabled={guardando}>
            {guardando ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
            Guardar reglas
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
