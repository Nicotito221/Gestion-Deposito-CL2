import { useEffect, useState } from "react";
import { Ban, Loader2 } from "lucide-react";
import { Button } from "../ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "../ui/dialog";
import { Label } from "../ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "../ui/select";
import { Textarea } from "../ui/textarea";
import { DesactivarContenedoresIn, MOTIVOS_DESACTIVACION, MotivoDesactivacion } from "../../services/contenedorService";

interface DesactivarContenedorDialogProps {
  titulo: string;
  abierto: boolean;
  onCambiarAbierto: (abierto: boolean) => void;
  onConfirmar: (datos: DesactivarContenedoresIn) => Promise<void>;
}

const MOTIVOS = Object.keys(MOTIVOS_DESACTIVACION) as MotivoDesactivacion[];

export function DesactivarContenedorDialog({ titulo, abierto, onCambiarAbierto, onConfirmar }: DesactivarContenedorDialogProps) {
  const [motivo, setMotivo] = useState<MotivoDesactivacion>("YA_TRACCIONADO");
  const [detalle, setDetalle] = useState<string>("");
  const [enviando, setEnviando] = useState<boolean>(false);

  useEffect(() => {
    if (!abierto) return;
    setMotivo("YA_TRACCIONADO");
    setDetalle("");
  }, [abierto]);

  const faltaDetalle = motivo === "OTRO" && detalle.trim() === "";

  const confirmar = async () => {
    setEnviando(true);
    try {
      await onConfirmar({ motivo, detalle: detalle.trim() || null });
    } finally {
      setEnviando(false);
    }
  };

  return (
    <Dialog open={abierto} onOpenChange={(valor) => !enviando && onCambiarAbierto(valor)}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            <Ban className="w-5 h-5 text-red-600" />
            {titulo}
          </DialogTitle>
          <DialogDescription className="text-xs">
            No va a aparecer como disponible, ni en Sugerir, ni sumar arribos en el rundown. Las importaciones no lo reactivan.
          </DialogDescription>
        </DialogHeader>

        <div className="space-y-3">
          <div className="space-y-1.5">
            <Label className="text-xs">Motivo</Label>
            <Select value={motivo} onValueChange={(v) => setMotivo(v as MotivoDesactivacion)}>
              <SelectTrigger className="h-9 text-sm">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {MOTIVOS.map((m) => (
                  <SelectItem key={m} value={m}>
                    {MOTIVOS_DESACTIVACION[m]}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <div className="space-y-1.5">
            <Label className="text-xs">Detalle {motivo === "OTRO" ? "(obligatorio)" : "(opcional)"}</Label>
            <Textarea
              value={detalle}
              onChange={(e) => setDetalle(e.target.value.slice(0, 255))}
              rows={3}
              className="text-sm"
              placeholder="Ej.: se traccionó el 12/12 con la planilla"
            />
          </div>
        </div>

        <DialogFooter>
          <Button variant="outline" size="sm" onClick={() => onCambiarAbierto(false)} disabled={enviando}>
            Cancelar
          </Button>
          <Button size="sm" className="bg-red-600 hover:bg-red-700" onClick={confirmar} disabled={enviando || faltaDetalle}>
            {enviando ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Ban className="w-3.5 h-3.5" />}
            Desactivar
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
