import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "../ui/select";

export const ORIGENES_BASE = ["TH", "JP", "ID", "IN", "CN", "VN", "US"];
export const ORIGENES_EXCLUIDOS = new Set(["AR", "ZA", "BR"]);

const SIN_VALOR = "__TODOS__";

interface SelectorOrigenProps {
  valor: string;
  origenes: string[];
  vacio: string;
  prefijo?: string;
  className?: string;
  onCambio: (valor: string) => void;
}

export function SelectorOrigen({ valor, origenes, vacio, prefijo = "", className = "", onCambio }: SelectorOrigenProps) {
  return (
    <Select value={valor || SIN_VALOR} onValueChange={(v) => onCambio(v === SIN_VALOR ? "" : v)}>
      <SelectTrigger className={`h-8 text-xs bg-white ${className}`}>
        <SelectValue placeholder={vacio} />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={SIN_VALOR} className="text-xs">
          {vacio}
        </SelectItem>
        {origenes.map((o) => (
          <SelectItem key={o} value={o} className="text-xs">
            {prefijo}
            {o}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
