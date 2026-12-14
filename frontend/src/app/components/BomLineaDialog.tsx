import { useEffect, useState } from "react";
import { RotateCcw, Save, Trash2 } from "lucide-react";
import { toast } from "sonner";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "./ui/dialog";
import { Button } from "./ui/button";
import { Input } from "./ui/input";
import { Label } from "./ui/label";
import {
  darDeBajaBomComponente,
  eliminarBomExtension,
  guardarBomExtension,
  reemplazarBomComponente,
  type BomEstructuraItem,
  type BomExtensionResult,
} from "../services/api";

interface BomLineaDialogProps {
  linea: BomEstructuraItem | null;
  onClose: () => void;
  onGuardado: () => void;
}

interface FormularioLinea {
  idHijo: string;
  nombreHijo: string;
  cantidad: string;
  unidad: string;
  observacion: string;
}

function formularioDesde(linea: BomEstructuraItem): FormularioLinea {
  return {
    idHijo: linea.id_hijo,
    nombreHijo: "",
    cantidad: String(linea.cantidad_corregida ?? linea.cantidad),
    unidad: linea.unidad_corregida ?? linea.unidad,
    observacion: linea.observacion_correccion ?? "",
  };
}

export function BomLineaDialog({ linea, onClose, onGuardado }: BomLineaDialogProps) {
  const [form, setForm] = useState<FormularioLinea | null>(null);
  const [trabajando, setTrabajando] = useState<boolean>(false);

  useEffect(() => {
    setForm(linea ? formularioDesde(linea) : null);
  }, [linea]);

  if (!linea || !form) return null;

  const actualizar = (campo: keyof FormularioLinea, valor: string) => {
    setForm((prev) => (prev ? { ...prev, [campo]: valor } : prev));
  };

  const pnNuevo = form.idHijo.trim().toUpperCase();
  const cambiaPn = pnNuevo !== "" && pnNuevo !== linea.id_hijo.toUpperCase();
  const observacion = form.observacion.trim() || null;

  const ejecutar = async (accion: () => Promise<BomExtensionResult>, mensaje: string) => {
    setTrabajando(true);
    try {
      const res = await accion();
      toast.success(`${mensaje} Explosión recalculada (${res.filas_explosion.toLocaleString("es-AR")} filas).`);
      onGuardado();
      onClose();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : "Error al guardar la corrección");
    } finally {
      setTrabajando(false);
    }
  };

  const darDeBaja = () =>
    ejecutar(
      () => darDeBajaBomComponente({ id_padre: linea.id_padre, id_hijo: linea.id_hijo, observacion }),
      `${linea.id_hijo} dado de baja en ${linea.id_padre}.`
    );

  const guardar = () => {
    const cantidad = parseFloat(form.cantidad.replace(",", "."));
    if (!pnNuevo || !Number.isFinite(cantidad) || cantidad < 0) {
      toast.error("Completá el PN y una cantidad (0 para sacarlo de la BOM).");
      return;
    }
    if (cantidad === 0 && cambiaPn) {
      toast.error("Para reemplazar el PN la cantidad tiene que ser mayor a 0.");
      return;
    }
    if (cantidad === 0) {
      darDeBaja();
      return;
    }
    const unidad = form.unidad.trim() || "UN";
    if (cambiaPn) {
      ejecutar(
        () =>
          reemplazarBomComponente({
            id_padre: linea.id_padre,
            id_hijo_actual: linea.id_hijo,
            id_hijo_nuevo: pnNuevo,
            nombre_hijo_nuevo: form.nombreHijo.trim() || null,
            cantidad,
            unidad,
            observacion,
          }),
        `${linea.id_hijo} reemplazado por ${pnNuevo} en ${linea.id_padre}.`
      );
      return;
    }
    ejecutar(
      () =>
        guardarBomExtension({
          id_padre: linea.id_padre,
          id_hijo: linea.id_hijo,
          cantidad,
          unidad,
          observacion,
        }),
      `Uso de ${linea.id_hijo} en ${linea.id_padre} corregido.`
    );
  };

  const restaurar = () => {
    if (linea.id_extension === null) return;
    const id = linea.id_extension;
    ejecutar(() => eliminarBomExtension(id), `${linea.id_hijo} vuelve al valor de SAP.`);
  };

  return (
    <Dialog open onOpenChange={(abierto) => !abierto && !trabajando && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Corregir componente de BOM</DialogTitle>
          <DialogDescription>
            <span className="font-mono font-semibold">{linea.id_padre}</span> →{" "}
            <span className="font-mono font-semibold">{linea.id_hijo}</span>. SAP:{" "}
            {linea.cantidad.toLocaleString("es-AR", { maximumFractionDigits: 6 })} {linea.unidad}. La corrección se aplica
            en todos los productos que usan {linea.id_padre} y se mantiene al reimportar la BOM.
          </DialogDescription>
        </DialogHeader>

        <div className="grid grid-cols-2 gap-3">
          <div className="col-span-2 sm:col-span-1">
            <Label className="text-xs">PN componente</Label>
            <Input value={form.idHijo} onChange={(e) => actualizar("idHijo", e.target.value)} className="h-9 font-mono text-sm" />
          </div>
          <div className="col-span-2 sm:col-span-1">
            <Label className="text-xs">Descripción (si el PN es nuevo)</Label>
            <Input
              value={form.nombreHijo}
              onChange={(e) => actualizar("nombreHijo", e.target.value)}
              disabled={!cambiaPn}
              className="h-9 text-sm"
            />
          </div>
          <div>
            <Label className="text-xs">Cantidad / uso (0 = sacar de la BOM)</Label>
            <Input
              inputMode="decimal"
              value={form.cantidad}
              onChange={(e) => actualizar("cantidad", e.target.value)}
              className="h-9 text-right text-sm"
            />
          </div>
          <div>
            <Label className="text-xs">Unidad</Label>
            <Input value={form.unidad} onChange={(e) => actualizar("unidad", e.target.value)} className="h-9 text-sm" />
          </div>
          <div className="col-span-2">
            <Label className="text-xs">Motivo</Label>
            <Input
              value={form.observacion}
              onChange={(e) => actualizar("observacion", e.target.value)}
              placeholder="Ej.: cambio de ingeniería aún no cargado en SAP"
              className="h-9 text-sm"
            />
          </div>
        </div>

        {cambiaPn && (
          <p className="text-xs text-amber-700 bg-amber-50 border border-amber-200 rounded-md px-3 py-2">
            Se da de baja {linea.id_hijo} y se agrega {pnNuevo} en {linea.id_padre}.
          </p>
        )}

        <DialogFooter className="flex-col-reverse sm:flex-row sm:justify-between gap-2">
          <div className="flex gap-2">
            {!linea.dado_de_baja && (
              <Button variant="outline" size="sm" disabled={trabajando} onClick={darDeBaja} className="gap-1.5 text-red-600">
                <Trash2 className="w-4 h-4" />
                Dar de baja
              </Button>
            )}
            {linea.id_extension !== null && (
              <Button variant="outline" size="sm" disabled={trabajando} onClick={restaurar} className="gap-1.5">
                <RotateCcw className="w-4 h-4" />
                Volver a SAP
              </Button>
            )}
          </div>
          <Button size="sm" disabled={trabajando} onClick={guardar} className="gap-1.5">
            <Save className="w-4 h-4" />
            {cambiaPn ? "Reemplazar PN" : linea.dado_de_baja ? "Reactivar con este uso" : "Guardar"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
