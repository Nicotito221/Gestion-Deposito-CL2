import React, { memo, useState } from "react";
import { GripVertical, Trash2 } from "lucide-react";
import { Badge } from "../ui/badge";
import { ContenedorItem } from "../../services/contenedorService";
import { DetalleContenedorDialog } from "./DetalleContenedorDialog";
import { diasEntre, formatoFechaCorta, formatoNumero } from "./fechas";

const DIAS_ALERTA_PUERTO = 30;
const DIAS_CRITICO_PUERTO = 90;

interface EstadoArribo {
  texto: string;
  clase: string;
  titulo: string;
}

export function estadoArribo(cont: ContenedorItem, hoy: string): EstadoArribo {
  const fecha = cont.fecha_arribo_pais;
  const titulo = cont.estado_tracking ?? "";
  if (cont.disponible_desde && cont.disponible_desde > hoy) {
    return {
      texto: `Llega ${formatoFechaCorta(cont.disponible_desde)}`,
      clase: "bg-sky-50 text-sky-700 border-sky-200",
      titulo,
    };
  }
  if (cont.sin_eta) {
    return { texto: "Sin ETA", clase: "bg-slate-100 text-slate-600 border-slate-300", titulo: titulo || "El V-T Shipment no informa ETA" };
  }
  if (!fecha) {
    return { texto: "Arribado", clase: "bg-emerald-50 text-emerald-700 border-emerald-200", titulo };
  }
  const dias = Math.max(0, diasEntre(fecha, hoy));
  const clase =
    dias >= DIAS_CRITICO_PUERTO
      ? "bg-red-50 text-red-700 border-red-200"
      : dias >= DIAS_ALERTA_PUERTO
        ? "bg-amber-50 text-amber-800 border-amber-200"
        : "bg-emerald-50 text-emerald-700 border-emerald-200";
  return {
    texto: dias === 0 ? "Llega hoy" : `${dias} d en puerto`,
    clase,
    titulo: `${titulo}${titulo ? " · " : ""}ETA ${formatoFechaCorta(fecha)}`,
  };
}

interface TarjetaContenedorProps {
  contenedor: ContenedorItem;
  hoy: string;
  arrastrable: boolean;
  asignado?: boolean;
  variante?: "pool" | "dia";
  cupo?: number;
  onDragStart: (e: React.DragEvent, idContenedor: number) => void;
  onDragEnd: () => void;
  onQuitar?: (idContenedor: number) => void;
}

function TarjetaContenedorBase({
  contenedor,
  hoy,
  arrastrable,
  asignado = false,
  variante = "pool",
  cupo,
  onDragStart,
  onDragEnd,
  onQuitar,
}: TarjetaContenedorProps) {
  const [abierta, setAbierta] = useState<boolean>(false);
  const estado = estadoArribo(contenedor, hoy);
  const totalPiezas = contenedor.detalles.reduce((acc, d) => acc + Number(d.cantidad), 0);

  return (
    <div
      draggable={arrastrable}
      onDragStart={(e) => onDragStart(e, contenedor.id_contenedor)}
      onDragEnd={onDragEnd}
      className={`rounded-lg border bg-white p-2.5 text-xs transition-all ${
        asignado
          ? "opacity-45 border-slate-200"
          : arrastrable
            ? "border-slate-200 hover:border-blue-300 hover:shadow-xs cursor-grab active:cursor-grabbing"
            : "border-slate-200"
      } ${variante === "dia" ? "border-l-4 border-l-blue-500" : ""}`}
    >
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 min-w-0">
          {arrastrable && <GripVertical className="w-3.5 h-3.5 text-slate-300 shrink-0" />}
          <button
            type="button"
            onClick={() => setAbierta(true)}
            className="font-mono font-bold text-slate-900 truncate hover:text-blue-700 hover:underline underline-offset-2"
            title="Ver piezas del contenedor"
          >
            {contenedor.numero_contenedor}
          </button>
          {contenedor.origen && (
            <Badge variant="secondary" className="text-[10px] px-1.5 py-0 font-bold">
              {contenedor.origen}
            </Badge>
          )}
        </div>
        {cupo !== undefined && <span className="text-[10px] font-semibold text-slate-400">#{cupo}</span>}
        {onQuitar && (
          <button
            type="button"
            onClick={() => onQuitar(contenedor.id_contenedor)}
            className="text-slate-300 hover:text-red-600 transition-colors"
            title="Quitar del día"
          >
            <Trash2 className="w-3.5 h-3.5" />
          </button>
        )}
      </div>

      <div className="flex items-center justify-between gap-2 mt-1.5 pl-1">
        <span
          className={`inline-flex items-center px-1.5 py-0.5 rounded border text-[10px] font-semibold ${estado.clase}`}
          title={estado.titulo}
        >
          {estado.texto}
        </span>
        <span className="text-[11px] text-slate-500 truncate">
          {contenedor.detalles.length} PN · {formatoNumero(totalPiezas)} u.
        </span>
      </div>

      {variante === "pool" && (
        <div className="mt-1 pl-1 text-[11px] text-slate-500 truncate">
          Factura: {contenedor.numero_factura ?? "Sin factura V-T"}
        </div>
      )}

      {abierta && (
        <DetalleContenedorDialog contenedor={contenedor} estado={estado} abierto={abierta} onCambiarAbierto={setAbierta} />
      )}
    </div>
  );
}

export const TarjetaContenedor = memo(TarjetaContenedorBase);
