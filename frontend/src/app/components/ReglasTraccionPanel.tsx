import React, { useEffect, useState } from "react";
import { Plus, Save, Settings2, Trash2, X } from "lucide-react";
import {
  PeriodoTraccion,
  ReglaTraccionOrigen,
  guardarReglasTraccion,
} from "../services/contenedorService";

const PERIODOS: { value: PeriodoTraccion; label: string }[] = [
  { value: "DIARIO", label: "Por día" },
  { value: "SEMANAL", label: "Por semana" },
  { value: "MENSUAL", label: "Por mes" },
];

interface ReglasTraccionPanelProps {
  reglas: ReglaTraccionOrigen[];
  origenes: string[];
  onGuardado: (reglas: ReglaTraccionOrigen[]) => void;
  onCerrar: () => void;
}

export function ReglasTraccionPanel({ reglas, origenes, onGuardado, onCerrar }: ReglasTraccionPanelProps) {
  const [borrador, setBorrador] = useState<ReglaTraccionOrigen[]>(reglas);
  const [guardando, setGuardando] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setBorrador(reglas);
  }, [reglas]);

  const actualizar = (idx: number, cambios: Partial<ReglaTraccionOrigen>) => {
    setBorrador((prev) => prev.map((r, i) => (i === idx ? { ...r, ...cambios } : r)));
  };

  const agregar = () => {
    setBorrador((prev) => [...prev, { origen: origenes[0] || "", periodo: "DIARIO", cantidad_max: 1 }]);
  };

  const quitar = (idx: number) => {
    setBorrador((prev) => prev.filter((_, i) => i !== idx));
  };

  const guardar = async () => {
    setError(null);
    const limpias = borrador.map((r) => ({ ...r, origen: r.origen.trim().toUpperCase() }));
    if (limpias.some((r) => !r.origen || !Number.isInteger(r.cantidad_max) || r.cantidad_max < 1)) {
      setError("Cada regla necesita un origen y una cantidad entera mayor a 0.");
      return;
    }
    setGuardando(true);
    try {
      const res = await guardarReglasTraccion(limpias);
      onGuardado(res.reglas);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Error al guardar reglas");
    } finally {
      setGuardando(false);
    }
  };

  return (
    <div className="bg-white p-5 rounded-xl border border-slate-200 shadow-sm space-y-4">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-2.5">
          <div className="p-2 rounded-lg bg-indigo-50 text-indigo-600">
            <Settings2 className="w-5 h-5" />
          </div>
          <div>
            <h3 className="text-sm font-bold text-slate-900">Reglas de tracción por origen</h3>
            <p className="text-[11px] text-slate-500">
              Máximo de contenedores a traer por día, semana o mes. Los orígenes sin regla no tienen tope. El tope
              mensual cuenta también los planes confirmados de otras semanas.
            </p>
          </div>
        </div>
        <button type="button" onClick={onCerrar} className="text-slate-400 hover:text-slate-700" title="Cerrar">
          <X className="w-4 h-4" />
        </button>
      </div>

      {error && (
        <div className="bg-rose-50 border border-rose-200 text-rose-800 px-3 py-2 rounded-lg text-xs">{error}</div>
      )}

      <div className="space-y-2">
        {borrador.length === 0 && (
          <p className="text-xs text-slate-400 py-2">Sin reglas: ningún origen tiene tope.</p>
        )}
        {borrador.map((regla, idx) => (
          <div key={idx} className="flex flex-wrap items-center gap-2">
            <input
              list="reglas-traccion-origenes"
              value={regla.origen}
              onChange={(e) => actualizar(idx, { origen: e.target.value.toUpperCase() })}
              placeholder="Origen"
              className="w-24 px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs font-semibold uppercase"
            />
            <input
              type="number"
              min={1}
              step={1}
              value={regla.cantidad_max}
              onChange={(e) => actualizar(idx, { cantidad_max: Number(e.target.value) })}
              className="w-20 px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs text-right font-mono"
            />
            <span className="text-xs text-slate-500">contenedores</span>
            <select
              value={regla.periodo}
              onChange={(e) => actualizar(idx, { periodo: e.target.value as PeriodoTraccion })}
              className="px-2.5 py-1.5 border border-slate-300 rounded-lg text-xs bg-white"
            >
              {PERIODOS.map((p) => (
                <option key={p.value} value={p.value}>
                  {p.label}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={() => quitar(idx)}
              className="p-1.5 text-slate-400 hover:text-rose-600"
              title="Quitar regla"
            >
              <Trash2 className="w-3.5 h-3.5" />
            </button>
          </div>
        ))}
        <datalist id="reglas-traccion-origenes">
          {origenes.map((o) => (
            <option key={o} value={o} />
          ))}
        </datalist>
      </div>

      <div className="flex items-center justify-between">
        <button
          type="button"
          onClick={agregar}
          className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-slate-300 text-xs font-semibold text-slate-700 hover:bg-slate-50"
        >
          <Plus className="w-3.5 h-3.5" />
          Agregar regla
        </button>
        <button
          type="button"
          onClick={guardar}
          disabled={guardando}
          className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-slate-900 text-white text-xs font-semibold hover:bg-slate-800 disabled:opacity-50"
        >
          <Save className="w-3.5 h-3.5" />
          Guardar reglas
        </button>
      </div>
    </div>
  );
}
