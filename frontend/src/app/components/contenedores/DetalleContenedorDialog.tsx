import { useMemo, useState } from "react";
import { Search } from "lucide-react";
import { Badge } from "../ui/badge";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "../ui/dialog";
import { Input } from "../ui/input";
import { ContenedorItem } from "../../services/contenedorService";
import { formatoFechaCorta, formatoNumero } from "./fechas";

interface DetalleContenedorDialogProps {
  contenedor: ContenedorItem;
  estado: { texto: string; clase: string; titulo: string };
  abierto: boolean;
  onCambiarAbierto: (abierto: boolean) => void;
}

export function DetalleContenedorDialog({ contenedor, estado, abierto, onCambiarAbierto }: DetalleContenedorDialogProps) {
  const [busqueda, setBusqueda] = useState<string>("");

  const piezas = useMemo(() => {
    const term = busqueda.trim().toLowerCase();
    if (!term) return contenedor.detalles;
    return contenedor.detalles.filter(
      (d) => d.pn_factura.toLowerCase().includes(term) || (d.id_material ?? "").toLowerCase().includes(term)
    );
  }, [contenedor.detalles, busqueda]);

  const totalPiezas = useMemo(
    () => contenedor.detalles.reduce((acc, d) => acc + Number(d.cantidad), 0),
    [contenedor.detalles]
  );

  const cambiarAbierto = (valor: boolean) => {
    if (!valor) setBusqueda("");
    onCambiarAbierto(valor);
  };

  return (
    <Dialog open={abierto} onOpenChange={cambiarAbierto}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2 font-mono">
            {contenedor.numero_contenedor}
            {contenedor.origen && (
              <Badge variant="secondary" className="text-[10px] px-1.5 py-0 font-bold font-sans">
                {contenedor.origen}
              </Badge>
            )}
            <span
              className={`inline-flex items-center px-1.5 py-0.5 rounded border text-[10px] font-semibold font-sans ${estado.clase}`}
              title={estado.titulo}
            >
              {estado.texto}
            </span>
          </DialogTitle>
          <DialogDescription className="text-xs">
            Factura {contenedor.numero_factura ?? "sin factura V-T"}
            {contenedor.fecha_arribo_pais && ` · ETA ${formatoFechaCorta(contenedor.fecha_arribo_pais)}`}
            {` · ${contenedor.detalles.length} PN · ${formatoNumero(totalPiezas)} u.`}
          </DialogDescription>
        </DialogHeader>

        <div className="relative">
          <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
          <Input
            autoFocus
            value={busqueda}
            onChange={(e) => setBusqueda(e.target.value)}
            placeholder="Buscar pieza por código BOM o PN de factura..."
            className="h-8 pl-8 text-xs"
          />
        </div>

        <div className="max-h-[55vh] overflow-y-auto border rounded-lg">
          <table className="w-full text-xs">
            <thead className="sticky top-0 bg-slate-50 border-b">
              <tr className="text-left text-slate-600">
                <th className="px-3 py-2 font-semibold">Material BOM</th>
                <th className="px-3 py-2 font-semibold">PN factura</th>
                <th className="px-3 py-2 font-semibold text-right">Cantidad</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {piezas.length === 0 ? (
                <tr>
                  <td colSpan={3} className="px-3 py-6 text-center text-slate-500">
                    Ninguna pieza coincide con la búsqueda.
                  </td>
                </tr>
              ) : (
                piezas.map((d) => (
                  <tr key={d.id_detalle} className="hover:bg-slate-50">
                    <td className={`px-3 py-1.5 font-mono ${d.id_material ? "text-slate-800" : "text-amber-700"}`}>
                      {d.id_material ?? "Sin BOM"}
                    </td>
                    <td className="px-3 py-1.5 font-mono text-slate-500">{d.pn_factura}</td>
                    <td className="px-3 py-1.5 text-right font-semibold text-slate-900">{formatoNumero(Number(d.cantidad), 2)}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
        {busqueda.trim() && (
          <p className="text-[11px] text-slate-500">
            {piezas.length} de {contenedor.detalles.length} piezas
          </p>
        )}
      </DialogContent>
    </Dialog>
  );
}
