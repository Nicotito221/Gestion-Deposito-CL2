import { ReactNode } from "react";

export const CLASE_BLOQUE_MATERIAL = "p-0 transition-opacity border-t-4 border-[oklch(0.59_0_0)] first:border-t-0";
export const CLASE_CELDA_CONCEPTO = "sticky left-0 z-10 bg-white font-medium text-slate-600 px-3 py-1.5 border-r border-slate-200";
export const CLASE_CELDA_VALOR = "px-2 py-1.5 text-center font-mono border-r border-slate-100";

export function esCeldaCritica(stock: number, cobertura: number | null, diasRojo: number): boolean {
  return stock <= 0 || (cobertura !== null && cobertura < diasRojo);
}

export function claseStockFinal(stock: number): string {
  if (stock <= 0) return "bg-red-200 text-red-900 font-black";
  if (stock < 500) return "text-amber-800 font-bold";
  return "text-slate-900 font-bold";
}

interface BarraMaterialRundownProps {
  idMaterial: string;
  children?: ReactNode;
}

export function BarraMaterialRundown({ idMaterial, children }: BarraMaterialRundownProps) {
  return (
    <div className="bg-[oklch(0.59_0_0)] border-b border-[oklch(0.50_0_0)]">
      <div className="sticky left-0 z-20 px-4 py-2 flex items-center gap-3 w-fit bg-[oklch(0.59_0_0)] border-r border-[oklch(0.50_0_0)] shadow-xs">
        <span className="font-mono text-base font-bold text-white tracking-wide">{idMaterial}</span>
        {children}
      </div>
    </div>
  );
}

export function EtiquetaBarra({ children, title }: { children: ReactNode; title?: string }) {
  return (
    <span
      title={title}
      className="text-[11px] font-semibold px-2 py-0.5 rounded bg-black/30 text-white/95 border border-white/20 tracking-wide uppercase shadow-xs"
    >
      {children}
    </span>
  );
}

export interface ColumnaDia {
  clave: string;
  titulo: string;
  subtitulo: string;
  apagada?: boolean;
}

export function EncabezadoDiasRundown({ dias }: { dias: ColumnaDia[] }) {
  return (
    <thead>
      <tr className="bg-[oklch(0.93_0_0)] border-b-2 border-[oklch(0.59_0_0)]">
        <th className="sticky left-0 z-10 bg-[oklch(0.93_0_0)] text-left font-bold text-slate-800 px-3 py-2 w-48 border-r border-[oklch(0.80_0_0)]">
          Concepto / Fecha
        </th>
        {dias.map((d) => (
          <th
            key={d.clave}
            className={`px-2 py-1.5 text-center font-bold min-w-[90px] border-r border-[oklch(0.85_0_0)] bg-[oklch(0.93_0_0)] ${
              d.apagada ? "text-slate-400" : "text-slate-800"
            }`}
          >
            <div className={`text-[11px] font-mono font-bold ${d.apagada ? "text-slate-400" : "text-slate-900"}`}>{d.titulo}</div>
            <div className="text-[10px] text-slate-600 font-semibold">{d.subtitulo}</div>
          </th>
        ))}
      </tr>
    </thead>
  );
}

interface BadgeCoberturaProps {
  cobertura: number | null;
  stock: number;
  diasRojo: number;
  diasAmarillo: number;
}

export function BadgeCobertura({ cobertura, stock, diasRojo, diasAmarillo }: BadgeCoberturaProps) {
  let clase = "bg-emerald-100 text-emerald-800 border-emerald-300";
  if (esCeldaCritica(stock, cobertura, diasRojo)) {
    clase = "bg-red-600 text-white font-bold animate-pulse";
  } else if (cobertura !== null && cobertura <= diasAmarillo) {
    clase = "bg-amber-100 text-amber-800 border-amber-300 font-semibold";
  }
  return (
    <span className={`inline-block px-1.5 py-0.5 rounded text-[11px] font-mono border ${clase}`}>
      {cobertura === null || cobertura >= 900 ? "—" : `${cobertura.toFixed(1)}d`}
    </span>
  );
}
