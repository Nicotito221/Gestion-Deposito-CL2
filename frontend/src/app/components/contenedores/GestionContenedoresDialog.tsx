import { useCallback, useEffect, useMemo, useState } from "react";
import { Ban, ListChecks, Loader2, Lock, RotateCcw, Search } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "../ui/dialog";
import { Input } from "../ui/input";
import {
  CambioActivacionOut,
  ContenedorGestion,
  DesactivarContenedoresIn,
  MOTIVOS_DESACTIVACION,
  desactivarContenedor,
  desactivarFactura,
  getContenedoresGestion,
  reactivarContenedor,
  reactivarFactura,
} from "../../services/contenedorService";
import { mensajeError } from "../../services/api";
import { DesactivarContenedorDialog } from "./DesactivarContenedorDialog";
import { formatoFechaCorta } from "./fechas";

type Filtro = "todos" | "activos" | "desactivados";

const FILTROS: { valor: Filtro; etiqueta: string }[] = [
  { valor: "todos", etiqueta: "Todos" },
  { valor: "activos", etiqueta: "Activos" },
  { valor: "desactivados", etiqueta: "Desactivados" },
];

interface Objetivo {
  tipo: "contenedor" | "factura";
  id: number;
  titulo: string;
}

interface GrupoFactura {
  clave: string;
  idFactura: number | null;
  numeroFactura: string | null;
  contenedores: ContenedorGestion[];
  activos: number;
  total: number;
}

function claveGrupo(c: ContenedorGestion): string {
  return c.numero_factura ? `f${c.id_factura}` : "sin-factura";
}

interface GestionContenedoresDialogProps {
  origen: string;
  abierto: boolean;
  onCambiarAbierto: (abierto: boolean) => void;
  onCambio: (desactivados: number[]) => void;
}

function agrupar(lista: ContenedorGestion[], todos: ContenedorGestion[]): GrupoFactura[] {
  const conteo = new Map<string, { activos: number; total: number }>();
  for (const c of todos) {
    const actual = conteo.get(claveGrupo(c)) ?? { activos: 0, total: 0 };
    actual.total += 1;
    if (!c.desactivado) actual.activos += 1;
    conteo.set(claveGrupo(c), actual);
  }
  const grupos = new Map<string, GrupoFactura>();
  for (const c of lista) {
    const clave = claveGrupo(c);
    let grupo = grupos.get(clave);
    if (!grupo) {
      grupo = {
        clave,
        idFactura: c.numero_factura ? c.id_factura : null,
        numeroFactura: c.numero_factura,
        contenedores: [],
        activos: conteo.get(clave)?.activos ?? 0,
        total: conteo.get(clave)?.total ?? 0,
      };
      grupos.set(clave, grupo);
    }
    grupo.contenedores.push(c);
  }
  return [...grupos.values()];
}

function textoDesactivado(c: ContenedorGestion): string {
  const partes = [c.motivo ? MOTIVOS_DESACTIVACION[c.motivo] : "Desactivado"];
  if (c.detalle) partes.push(c.detalle);
  const quien = [c.usuario, c.fecha ? formatoFechaCorta(c.fecha.slice(0, 10)) : null].filter(Boolean).join(", ");
  if (quien) partes.push(quien);
  return partes.join(" · ");
}

export function GestionContenedoresDialog({ origen, abierto, onCambiarAbierto, onCambio }: GestionContenedoresDialogProps) {
  const [contenedores, setContenedores] = useState<ContenedorGestion[]>([]);
  const [cargando, setCargando] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [busqueda, setBusqueda] = useState<string>("");
  const [filtro, setFiltro] = useState<Filtro>("todos");
  const [procesando, setProcesando] = useState<string | null>(null);
  const [objetivo, setObjetivo] = useState<Objetivo | null>(null);

  const cargar = useCallback(async () => {
    setCargando(true);
    setError(null);
    try {
      setContenedores(await getContenedoresGestion(origen || undefined));
    } catch (err) {
      setError(mensajeError(err, "Error al listar los contenedores"));
    } finally {
      setCargando(false);
    }
  }, [origen]);

  useEffect(() => {
    if (!abierto) return;
    setBusqueda("");
    setFiltro("todos");
    cargar();
  }, [abierto, cargar]);

  const grupos = useMemo(() => {
    const term = busqueda.trim().toLowerCase();
    const filtrados = contenedores.filter((c) => {
      if (filtro === "activos" && c.desactivado) return false;
      if (filtro === "desactivados" && !c.desactivado) return false;
      if (!term) return true;
      return c.numero_contenedor.toLowerCase().includes(term) || (c.numero_factura ?? "").toLowerCase().includes(term);
    });
    return agrupar(filtrados, contenedores);
  }, [contenedores, busqueda, filtro]);

  const totalDesactivados = useMemo(() => contenedores.filter((c) => c.desactivado).length, [contenedores]);

  const ejecutar = async (
    clave: string,
    accion: () => Promise<CambioActivacionOut>,
    error: string,
    desactivados: number[] = []
  ) => {
    setProcesando(clave);
    try {
      const res = await accion();
      toast.success(res.mensaje);
      await cargar();
      if (res.contenedores.length > 0) onCambio(desactivados);
    } catch (err) {
      toast.error(mensajeError(err, error));
    } finally {
      setProcesando(null);
    }
  };

  const confirmarDesactivacion = async (datos: DesactivarContenedoresIn) => {
    if (!objetivo) return;
    const { tipo, id } = objetivo;
    setObjetivo(null);
    const ids = tipo === "factura" ? contenedores.filter((c) => c.id_factura === id).map((c) => c.id_contenedor) : [id];
    await ejecutar(
      `${tipo}-${id}`,
      () => (tipo === "factura" ? desactivarFactura(id, datos) : desactivarContenedor(id, datos)),
      "Error al desactivar",
      ids
    );
  };

  const ocupado = procesando !== null;

  return (
    <>
      <Dialog open={abierto} onOpenChange={(valor) => !ocupado && onCambiarAbierto(valor)}>
        <DialogContent className="sm:max-w-3xl">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <ListChecks className="w-5 h-5 text-blue-700" />
              Contenedores {origen ? `de ${origen}` : "de todos los orígenes"}
            </DialogTitle>
            <DialogDescription className="text-xs">
              Desactivá los que no se van a traccionar con el sistema (por ejemplo, los que ya traccionaste con el Excel). Un contenedor
              desactivado no cuenta para el plan ni para el rundown. Los que están en un plan confirmado se sacan primero con "Modificar plan".
            </DialogDescription>
          </DialogHeader>

          <div className="flex flex-wrap items-center gap-2">
            <div className="relative flex-1 min-w-52">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
              <Input
                autoFocus
                value={busqueda}
                onChange={(e) => setBusqueda(e.target.value)}
                placeholder="Buscar contenedor o factura..."
                className="h-8 pl-8 text-xs"
              />
            </div>
            <div className="flex rounded-md border border-slate-200 p-0.5 bg-slate-50">
              {FILTROS.map((f) => (
                <Button
                  key={f.valor}
                  variant={filtro === f.valor ? "default" : "ghost"}
                  size="sm"
                  className="h-7 text-xs px-2.5"
                  onClick={() => setFiltro(f.valor)}
                >
                  {f.etiqueta}
                  {f.valor === "desactivados" && totalDesactivados > 0 ? ` (${totalDesactivados})` : ""}
                </Button>
              ))}
            </div>
          </div>

          <div className="max-h-[60vh] overflow-y-auto -mx-1 px-1 space-y-3">
            {cargando && contenedores.length === 0 ? (
              <div className="py-10 flex justify-center">
                <Loader2 className="w-5 h-5 animate-spin text-slate-400" />
              </div>
            ) : error ? (
              <p className="py-6 text-center text-sm text-red-700">{error}</p>
            ) : grupos.length === 0 ? (
              <p className="py-6 text-center text-sm text-slate-500">
                {contenedores.length === 0 ? "No hay contenedores para este origen." : "Ningún contenedor coincide con el filtro."}
              </p>
            ) : (
              grupos.map((g) => {
                const claveFactura = g.idFactura !== null ? `factura-${g.idFactura}` : null;
                const todosDesactivados = g.activos === 0;
                return (
                  <div key={g.clave} className="rounded-lg border border-slate-200">
                    <div className="flex items-center gap-2 px-3 py-2 bg-slate-50 border-b border-slate-200 rounded-t-lg">
                      <span className="font-mono text-sm font-bold text-slate-900 truncate">{g.numeroFactura ?? "Sin factura"}</span>
                      <span className="text-[11px] text-slate-500">
                        {g.activos}/{g.total} activos
                      </span>
                      <div className="ml-auto">
                        {g.idFactura !== null && claveFactura && (
                          todosDesactivados ? (
                            <Button
                              variant="outline"
                              size="sm"
                              className="h-7 text-xs"
                              disabled={ocupado}
                              onClick={() => ejecutar(claveFactura, () => reactivarFactura(g.idFactura as number), "Error al reactivar la factura")}
                            >
                              {procesando === claveFactura ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RotateCcw className="w-3.5 h-3.5" />}
                              Reactivar factura
                            </Button>
                          ) : (
                            <Button
                              variant="outline"
                              size="sm"
                              className="h-7 text-xs border-red-200 text-red-700 hover:bg-red-50"
                              disabled={ocupado}
                              onClick={() =>
                                setObjetivo({ tipo: "factura", id: g.idFactura as number, titulo: `Desactivar factura ${g.numeroFactura}` })
                              }
                            >
                              {procesando === claveFactura ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Ban className="w-3.5 h-3.5" />}
                              Desactivar factura
                            </Button>
                          )
                        )}
                      </div>
                    </div>
                    <div className="divide-y divide-slate-100">
                      {g.contenedores.map((c) => {
                        const clave = `contenedor-${c.id_contenedor}`;
                        return (
                          <div
                            key={c.id_contenedor}
                            className={`flex items-center gap-3 px-3 py-1.5 ${c.desactivado ? "bg-slate-50 text-slate-400" : ""}`}
                          >
                            <span className={`font-mono text-xs font-semibold w-32 ${c.desactivado ? "line-through" : "text-slate-800"}`}>
                              {c.numero_contenedor}
                            </span>
                            {!origen && c.origen && (
                              <Badge variant="secondary" className="text-[10px] px-1.5 py-0 font-bold">
                                {c.origen}
                              </Badge>
                            )}
                            <span className="text-[11px] w-24">ETA {c.fecha_arribo ? formatoFechaCorta(c.fecha_arribo) : "—"}</span>
                            <div className="flex-1 min-w-0 text-[11px] truncate">
                              {c.desactivado ? (
                                <Badge variant="outline" className="text-[10px] border-red-200 text-red-700 bg-red-50 max-w-full truncate" title={textoDesactivado(c)}>
                                  {textoDesactivado(c)}
                                </Badge>
                              ) : c.en_plan_confirmado ? (
                                <Badge variant="outline" className="text-[10px] border-emerald-200 text-emerald-700 bg-emerald-50 gap-1">
                                  <Lock className="w-3 h-3" />
                                  En plan confirmado
                                </Badge>
                              ) : (
                                <Badge variant="outline" className="text-[10px] border-blue-200 text-blue-700 bg-blue-50">
                                  Activo
                                </Badge>
                              )}
                            </div>
                            {c.desactivado ? (
                              <Button
                                variant="ghost"
                                size="sm"
                                className="h-7 text-xs text-slate-700"
                                disabled={ocupado}
                                onClick={() => ejecutar(clave, () => reactivarContenedor(c.id_contenedor), "Error al reactivar el contenedor")}
                              >
                                {procesando === clave ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RotateCcw className="w-3.5 h-3.5" />}
                                Reactivar
                              </Button>
                            ) : (
                              <Button
                                variant="ghost"
                                size="sm"
                                className="h-7 text-xs text-red-700 hover:bg-red-50"
                                disabled={ocupado || c.en_plan_confirmado}
                                title={c.en_plan_confirmado ? "Sacalo primero del plan con Modificar plan" : undefined}
                                onClick={() =>
                                  setObjetivo({ tipo: "contenedor", id: c.id_contenedor, titulo: `Desactivar ${c.numero_contenedor}` })
                                }
                              >
                                {procesando === clave ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Ban className="w-3.5 h-3.5" />}
                                Desactivar
                              </Button>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        </DialogContent>
      </Dialog>

      <DesactivarContenedorDialog
        titulo={objetivo?.titulo ?? ""}
        abierto={objetivo !== null}
        onCambiarAbierto={(valor) => !valor && setObjetivo(null)}
        onConfirmar={confirmarDesactivacion}
      />
    </>
  );
}
