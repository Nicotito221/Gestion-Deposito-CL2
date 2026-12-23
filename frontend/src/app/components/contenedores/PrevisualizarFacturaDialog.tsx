import { useEffect, useMemo, useState } from "react";
import { Eye, Loader2, Search, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "../ui/dialog";
import { Input } from "../ui/input";
import {
  FacturaPrevisualizable,
  getFacturasPrevisualizables,
  guardarPrevisualizacion,
  quitarPrevisualizacion,
} from "../../services/contenedorService";
import { mensajeError } from "../../services/api";
import { formatoFecha, formatoFechaCorta, formatoNumero } from "./fechas";
import { coincideBusqueda } from "../../busqueda";

interface PrevisualizarFacturaDialogProps {
  fecha: string | null;
  origen?: string;
  onCerrar: () => void;
  onGuardado: () => void;
}

export function PrevisualizarFacturaDialog({ fecha, origen, onCerrar, onGuardado }: PrevisualizarFacturaDialogProps) {
  const [facturas, setFacturas] = useState<FacturaPrevisualizable[]>([]);
  const [cargando, setCargando] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [busqueda, setBusqueda] = useState<string>("");
  const [guardando, setGuardando] = useState<number | null>(null);

  useEffect(() => {
    if (!fecha) return;
    let vigente = true;
    setCargando(true);
    setError(null);
    setBusqueda("");
    getFacturasPrevisualizables(origen)
      .then((res) => vigente && setFacturas(res))
      .catch((err) => vigente && setError(mensajeError(err, "Error al consultar las facturas")))
      .finally(() => vigente && setCargando(false));
    return () => {
      vigente = false;
    };
  }, [fecha, origen]);

  const visibles = useMemo(() => {
    const filtradas = facturas.filter((f) => coincideBusqueda(busqueda, { codigos: [f.numero_factura] }));
    const rango = (f: FacturaPrevisualizable): number => (f.fecha_previsualizada === fecha ? 0 : f.fecha_previsualizada ? 1 : 2);
    return [...filtradas].sort((a, b) => rango(a) - rango(b));
  }, [facturas, busqueda, fecha]);

  const quitar = async (factura: FacturaPrevisualizable) => {
    setGuardando(factura.id_factura);
    try {
      await quitarPrevisualizacion(factura.id_factura);
      toast.success(`Factura ${factura.numero_factura} quitada de la previsualización.`);
      setFacturas((lista) => lista.map((f) => (f.id_factura === factura.id_factura ? { ...f, fecha_previsualizada: null } : f)));
      onGuardado();
    } catch (err) {
      toast.error(mensajeError(err, "Error al quitar la previsualización"));
    } finally {
      setGuardando(null);
    }
  };

  const cargar = async (factura: FacturaPrevisualizable) => {
    if (!fecha) return;
    setGuardando(factura.id_factura);
    try {
      await guardarPrevisualizacion(factura.id_factura, fecha);
      toast.success(`Factura ${factura.numero_factura} previsualizada el ${formatoFechaCorta(fecha)}.`);
      onGuardado();
      onCerrar();
    } catch (err) {
      toast.error(mensajeError(err, "Error al guardar la previsualización"));
    } finally {
      setGuardando(null);
    }
  };

  return (
    <Dialog open={fecha !== null} onOpenChange={(abierto) => !abierto && onCerrar()}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Eye className="w-5 h-5 text-violet-600" />
            Previsualizar factura el {fecha ? formatoFecha(fecha) : ""}
          </DialogTitle>
          <DialogDescription className="text-xs">
            Suma todos los contenedores de la factura que no están en un plan. Solo se ve en esta vista: no asigna contenedores ni
            cambia el stock. Las facturas de este día aparecen primero y se pueden quitar; las de otro día se pueden mover acá.
          </DialogDescription>
        </DialogHeader>

        <div className="relative">
          <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
          <Input
            autoFocus
            value={busqueda}
            onChange={(e) => setBusqueda(e.target.value)}
            placeholder="Buscar factura (varias: separá con coma o espacio)"
            className="h-8 pl-8 text-xs"
          />
        </div>

        <div className="max-h-[55vh] overflow-y-auto -mx-1 px-1 space-y-1.5">
          {cargando ? (
            <div className="py-10 flex justify-center">
              <Loader2 className="w-5 h-5 animate-spin text-slate-400" />
            </div>
          ) : error ? (
            <p className="py-6 text-center text-sm text-red-700">{error}</p>
          ) : visibles.length === 0 ? (
            <p className="py-6 text-center text-sm text-slate-500">
              {facturas.length === 0 ? "No hay facturas con contenedores fuera de un plan." : "Ninguna factura coincide con la búsqueda."}
            </p>
          ) : (
            visibles.map((f) => {
              const mismoDia = f.fecha_previsualizada === fecha;
              const llegaDespues = Boolean(fecha && f.eta && f.eta > fecha);
              return (
                <div
                  key={f.id_factura}
                  className={`flex items-center gap-3 rounded-lg border px-3 py-2 ${
                    mismoDia ? "border-violet-300 bg-violet-50" : "border-slate-200 hover:border-slate-300"
                  }`}
                >
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-2">
                      <span className="font-mono text-sm font-bold text-slate-900 truncate">{f.numero_factura}</span>
                      {f.origen && (
                        <Badge variant="secondary" className="text-[10px] px-1.5 py-0 font-bold">
                          {f.origen}
                        </Badge>
                      )}
                      {f.fecha_previsualizada && !mismoDia && (
                        <span className="text-[11px] text-violet-700">Previsualizada el {formatoFechaCorta(f.fecha_previsualizada)}</span>
                      )}
                    </div>
                    <div className="text-[11px] text-slate-500">
                      {f.contenedores === 0 ? (
                        <span className="text-amber-700 font-medium">Sus contenedores ya están asignados en planes: quitala de la previsualización.</span>
                      ) : (
                        <>
                          {f.contenedores} contenedor{f.contenedores === 1 ? "" : "es"} · {f.piezas} piezas · {formatoNumero(f.unidades)} u.
                        </>
                      )}
                      {f.eta && (
                        <span className={llegaDespues ? "text-amber-700 font-medium" : ""}>
                          {" "}
                          · {llegaDespues ? "llega el" : "ETA"} {formatoFechaCorta(f.eta)}
                        </span>
                      )}
                    </div>
                  </div>
                  {mismoDia || f.contenedores === 0 ? (
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-8 text-xs border-red-200 text-red-700 hover:bg-red-50"
                      disabled={guardando !== null}
                      onClick={() => quitar(f)}
                    >
                      {guardando === f.id_factura ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Trash2 className="w-3.5 h-3.5" />}
                      Quitar
                    </Button>
                  ) : (
                    <Button
                      size="sm"
                      className="h-8 text-xs bg-violet-600 hover:bg-violet-700"
                      disabled={guardando !== null}
                      onClick={() => cargar(f)}
                    >
                      {guardando === f.id_factura && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                      {f.fecha_previsualizada ? "Mover a este día" : "Previsualizar"}
                    </Button>
                  )}
                </div>
              );
            })
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
