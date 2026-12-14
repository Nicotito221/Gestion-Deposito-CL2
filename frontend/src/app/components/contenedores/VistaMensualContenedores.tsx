import { CSSProperties, memo, useCallback, useDeferredValue, useEffect, useMemo, useState } from "react";
import { ChevronLeft, ChevronRight, Eye, Loader2, Search, Trash2, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "../ui/button";
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from "../ui/sheet";
import { DateInputAR } from "../DateInputAR";
import { Input } from "../ui/input";
import { Switch } from "../ui/switch";
import { ColumnaDia } from "../rundown/RundownBloque";
import {
  FacturaPrevisualizable,
  MaterialRundownFilaOut,
  ProyeccionMensualFila,
  ProyeccionMensualOut,
  getProyeccionMensual,
  guardarPrevisualizacion,
  quitarPrevisualizacion,
} from "../../services/contenedorService";
import { mensajeError } from "../../services/api";
import { FilaMaterial, Umbrales } from "./RundownContenedores";
import { PrevisualizarFacturaDialog } from "./PrevisualizarFacturaDialog";
import { formatoFechaCorta, formatoNumero, hoyIso } from "./fechas";

type Nivel = "QUIEBRE" | "ALERTA" | "CRITICA" | "SEGURA" | "SIN_CONSUMO";
type Modo = "resumen" | "detalle";

const MESES = [
  "Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio",
  "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre",
];
const DIA_CORTO = ["Dom", "Lun", "Mar", "Mié", "Jue", "Vie", "Sáb"];
const ANCHO_PIEZA = 250;
const ANCHO_DIA = 64;
const ALTO_FILA = 58;
const LOTE_RENDER = 30;
const DOH_SIN_CONSUMO = 999;
const ORDEN_NIVEL: Nivel[] = ["QUIEBRE", "ALERTA", "CRITICA", "SEGURA"];

const CLASE_CELDA: Record<Nivel, string> = {
  QUIEBRE: "bg-red-100 ring-red-300 text-red-800 font-bold",
  ALERTA: "bg-orange-50 ring-orange-200 text-orange-800 font-semibold",
  CRITICA: "bg-amber-50 ring-amber-200 text-amber-800",
  SEGURA: "bg-white ring-slate-200 text-slate-800",
  SIN_CONSUMO: "bg-slate-50 ring-slate-100 text-slate-400",
};

const BARRA_NIVEL: Record<Nivel, string> = {
  QUIEBRE: "bg-red-500",
  ALERTA: "bg-orange-400",
  CRITICA: "bg-amber-300",
  SEGURA: "bg-emerald-400",
  SIN_CONSUMO: "bg-slate-200",
};

const FONDO_NO_LABORABLE: CSSProperties = {
  backgroundImage: "repeating-linear-gradient(135deg, transparent 0 5px, rgb(148 163 184 / 0.14) 5px 6px)",
};

const ESTADOS: { nivel: Nivel; titulo: string; punto: string }[] = [
  { nivel: "QUIEBRE", titulo: "Quiebre", punto: "bg-red-500" },
  { nivel: "ALERTA", titulo: "Alerta", punto: "bg-orange-400" },
  { nivel: "CRITICA", titulo: "Crítica", punto: "bg-amber-300" },
  { nivel: "SEGURA", titulo: "Segura", punto: "bg-emerald-500" },
  { nivel: "SIN_CONSUMO", titulo: "Sin consumo", punto: "bg-slate-300" },
];

interface ColumnaMes extends ColumnaDia {
  hoy: boolean;
  lunes: boolean;
}

function nivelCelda(stock: number, doh: number | null, sinConsumo: boolean, u: Umbrales): Nivel {
  if (sinConsumo) return "SIN_CONSUMO";
  if (stock <= 0 || (doh !== null && doh <= 0)) return "QUIEBRE";
  if (doh === null) return "SEGURA";
  if (doh <= u.rojo) return "ALERTA";
  if (doh <= u.amarillo) return "CRITICA";
  return "SEGURA";
}

function peorNivel(fila: ProyeccionMensualFila, u: Umbrales): Nivel {
  if (fila.sin_consumo) return "SIN_CONSUMO";
  let peor = ORDEN_NIVEL.length - 1;
  fila.stock_cierre.forEach((s, i) => {
    peor = Math.min(peor, ORDEN_NIVEL.indexOf(nivelCelda(s, fila.doh[i], false, u)));
  });
  return ORDEN_NIVEL[peor];
}

function aFilaRundown(fila: ProyeccionMensualFila, fechas: string[]): MaterialRundownFilaOut {
  return {
    id_material: fila.id_material,
    nombre_material: fila.nombre_material,
    unidad: "UN",
    origen: fila.origen,
    stock_actual: fila.stock_cierre[0] - fila.contenedores[0] - fila.otros_ingresos[0] - fila.previsualizacion[0] + fila.consumo[0],
    stock_desde_rundown: fila.stock_desde_rundown,
    consumo_diario_promedio: fila.consumo_diario_promedio,
    rescatada: false,
    quiebre_inevitable: false,
    sin_consumo: fila.sin_consumo,
    dias: fechas.map((f, i) => {
      const cierre = fila.stock_cierre[i];
      return {
        fecha: f,
        dia_semana: new Date(`${f}T12:00:00`).getDay(),
        stock_inicial: cierre - fila.contenedores[i] - fila.otros_ingresos[i] - fila.previsualizacion[i] + fila.consumo[i],
        ingreso_contenedores: fila.contenedores[i],
        ingreso_rundown: fila.otros_ingresos[i],
        ingreso_previsualizacion: fila.previsualizacion[i],
        consumo: fila.consumo[i],
        stock_cierre: cierre,
        doh: fila.doh[i] ?? DOH_SIN_CONSUMO,
        criticidad: fila.sin_consumo ? "SIN_CONSUMO" : "SEGURA",
      };
    }),
  };
}

function textoIngreso(valor: number): string {
  const abs = Math.abs(valor);
  const texto = abs >= 10000 ? `${Math.round(abs / 1000)}k` : abs >= 1000 ? `${(abs / 1000).toFixed(1)}k` : String(Math.round(abs));
  return `${valor > 0 ? "+" : "−"}${texto}`;
}

interface FilaResumenProps {
  fila: ProyeccionMensualFila;
  columnas: ColumnaMes[];
  umbrales: Umbrales;
  estilo: CSSProperties;
}

const FilaResumen = memo(function FilaResumen({ fila, columnas, umbrales, estilo }: FilaResumenProps) {
  const peor = peorNivel(fila, umbrales);
  return (
    <div className="group grid odd:bg-white even:bg-slate-50/50 border-b border-slate-100" style={estilo}>
      <div className="sticky left-0 z-10 flex bg-white group-even:bg-slate-50 group-hover:bg-blue-50 border-r border-slate-200 min-w-0">
        <span className={`w-1 shrink-0 ${BARRA_NIVEL[peor]}`} />
        <div className="flex flex-col justify-center gap-0.5 px-3 min-w-0">
          <span className="flex items-center gap-1.5 min-w-0">
            <span className="font-mono text-[13px] font-bold text-slate-900 truncate">{fila.id_material}</span>
            {fila.origen && (
              <span className="px-1.5 rounded bg-slate-200 text-[10px] font-bold text-slate-600">{fila.origen}</span>
            )}
          </span>
          <span className="text-[11px] text-slate-500 truncate" title={fila.nombre_material}>
            {fila.nombre_material}
          </span>
          <span className="text-[10px] text-slate-400">
            Consumo <span className="font-mono font-semibold text-red-600">{formatoNumero(fila.consumo_diario_promedio, 1)}</span> por día
          </span>
        </div>
      </div>
      {columnas.map((c, i) => {
        const stock = fila.stock_cierre[i];
        const doh = fila.doh[i];
        const consumo = fila.consumo[i];
        const contenedor = fila.contenedores[i];
        const otros = Math.round(fila.otros_ingresos[i]);
        const previo = fila.previsualizacion[i] ?? 0;
        const nivel = nivelCelda(stock, doh, fila.sin_consumo, umbrales);
        return (
          <div
            key={c.clave}
            className={`p-[3px] ${c.lunes ? "pl-[7px]" : ""} group-hover:bg-blue-50/40`}
            style={c.apagada ? FONDO_NO_LABORABLE : undefined}
          >
            <div
              className={`h-full rounded-md ring-1 ring-inset flex flex-col items-center justify-between py-[3px] ${CLASE_CELDA[nivel]} ${
                c.hoy ? "outline outline-2 outline-slate-900 outline-offset-0" : ""
              } ${c.apagada && nivel === "SEGURA" ? "bg-transparent" : ""} ${
                previo > 0 ? "outline-2 outline-dashed outline-violet-500 -outline-offset-2" : ""
              }`}
              title={[
                `${c.subtitulo.split(" · ")[0]} ${formatoFechaCorta(c.clave)}`,
                `Stock final: ${formatoNumero(stock)}`,
                `Consumo: ${formatoNumero(consumo, 1)}`,
                contenedor > 0 ? `Contenedores: +${formatoNumero(contenedor)}` : null,
                previo > 0 ? `Previsualización: +${formatoNumero(previo)} (no asignado)` : null,
                otros !== 0 ? `Otros arribos: ${otros > 0 ? "+" : ""}${formatoNumero(otros)}` : null,
                fila.sin_consumo ? "Sin consumo" : doh === null ? null : `Cobertura: ${doh.toFixed(1)} días`,
              ]
                .filter(Boolean)
                .join("\n")}
            >
              <span className="h-3.5 flex items-center">
                {previo > 0 ? (
                  <span className="px-1 rounded-sm bg-violet-600 text-white text-[9px] font-bold leading-[14px]">
                    {textoIngreso(previo + contenedor)}
                  </span>
                ) : contenedor > 0 ? (
                  <span className="px-1 rounded-sm bg-blue-600 text-white text-[9px] font-bold leading-[14px]">
                    {textoIngreso(contenedor)}
                  </span>
                ) : otros !== 0 ? (
                  <span className="px-1 rounded-sm bg-slate-200 text-slate-700 text-[9px] font-semibold leading-[14px]">
                    {textoIngreso(otros)}
                  </span>
                ) : null}
              </span>
              <span className="font-mono text-[12px] leading-none">{formatoNumero(Math.round(stock))}</span>
              <span className="h-3 text-[9px] leading-3 font-mono text-red-500/90">
                {consumo > 0 ? `−${formatoNumero(consumo, consumo < 10 ? 1 : 0)}` : ""}
              </span>
            </div>
          </div>
        );
      })}
    </div>
  );
});

interface VistaMensualContenedoresProps {
  fechaReferencia: string;
  origen?: string;
  onCerrar: () => void;
}

export function VistaMensualContenedores({ fechaReferencia, origen, onCerrar }: VistaMensualContenedoresProps) {
  const [periodo, setPeriodo] = useState<{ anio: number; mes: number }>(() => {
    const [y, m] = fechaReferencia.split("-").map(Number);
    return { anio: y, mes: m };
  });
  const [modo, setModo] = useState<Modo>("resumen");
  const [datos, setDatos] = useState<ProyeccionMensualOut | null>(null);
  const [cargando, setCargando] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [busquedaActual, setBusqueda] = useState<string>("");
  const [mostrarSinConsumo, setMostrarSinConsumo] = useState<boolean>(false);
  const [filtroNivel, setFiltroNivel] = useState<Nivel | null>(null);
  const [limite, setLimite] = useState<number>(LOTE_RENDER);
  const [incluirPrevisualizacion, setIncluirPrevisualizacion] = useState<boolean>(true);
  const [diaPrevisualizar, setDiaPrevisualizar] = useState<string | null>(null);
  const [panelPrevisualizacion, setPanelPrevisualizacion] = useState<boolean>(false);
  const [procesando, setProcesando] = useState<number | null>(null);
  const [recarga, setRecarga] = useState<number>(0);
  const busqueda = useDeferredValue(busquedaActual);
  const recargar = useCallback(() => setRecarga((r) => r + 1), []);

  useEffect(() => {
    let vigente = true;
    setCargando(true);
    setError(null);
    getProyeccionMensual(periodo.anio, periodo.mes, origen, incluirPrevisualizacion)
      .then((res) => vigente && setDatos(res))
      .catch((err) => vigente && setError(mensajeError(err, "Error al calcular la proyección mensual")))
      .finally(() => vigente && setCargando(false));
    return () => {
      vigente = false;
    };
  }, [periodo, origen, incluirPrevisualizacion, recarga]);

  useEffect(() => {
    const anterior = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const alPresionar = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !document.querySelector("[role='dialog'][data-state='open']")) onCerrar();
    };
    window.addEventListener("keydown", alPresionar);
    return () => {
      document.body.style.overflow = anterior;
      window.removeEventListener("keydown", alPresionar);
    };
  }, [onCerrar]);

  const moverMes = useCallback((delta: number) => {
    setPeriodo(({ anio, mes }) => {
      const total = anio * 12 + (mes - 1) + delta;
      return { anio: Math.floor(total / 12), mes: (total % 12) + 1 };
    });
  }, []);

  const umbrales = useMemo<Umbrales>(
    () => ({ rojo: datos?.umbral_alerta ?? 2, amarillo: datos?.umbral_critico ?? 4 }),
    [datos]
  );

  const columnas = useMemo<ColumnaMes[]>(() => {
    if (!datos) return [];
    const noLaborables = new Set(datos.dias_no_laborables);
    const hoy = hoyIso();
    return datos.fechas.map((f) => {
      const dia = new Date(`${f}T12:00:00`).getDay();
      const apagada = noLaborables.has(f);
      return {
        clave: f,
        titulo: formatoFechaCorta(f),
        subtitulo: apagada ? `${DIA_CORTO[dia]} · no lab.` : DIA_CORTO[dia],
        apagada,
        hoy: f === hoy,
        lunes: dia === 1,
      };
    });
  }, [datos]);

  const estiloFila = useMemo<CSSProperties>(
    () => ({
      gridTemplateColumns: `${ANCHO_PIEZA}px repeat(${columnas.length}, ${ANCHO_DIA}px)`,
      height: ALTO_FILA,
      contentVisibility: "auto",
      containIntrinsicSize: `auto ${ALTO_FILA}px`,
    }),
    [columnas.length]
  );

  const niveles = useMemo(() => {
    const mapa = new Map<string, Nivel>();
    datos?.filas.forEach((f) => mapa.set(f.id_material, peorNivel(f, umbrales)));
    return mapa;
  }, [datos, umbrales]);

  const conteo = useMemo(() => {
    const c: Record<Nivel, number> = { QUIEBRE: 0, ALERTA: 0, CRITICA: 0, SEGURA: 0, SIN_CONSUMO: 0 };
    niveles.forEach((n) => (c[n] += 1));
    return c;
  }, [niveles]);

  const filas = useMemo(() => {
    if (!datos) return [];
    const term = busqueda.trim().toLowerCase();
    return datos.filas.filter((f) => {
      const nivel = niveles.get(f.id_material);
      if (filtroNivel ? nivel !== filtroNivel : nivel === "SIN_CONSUMO" && !mostrarSinConsumo) return false;
      return !term || f.id_material.toLowerCase().includes(term) || f.nombre_material.toLowerCase().includes(term);
    });
  }, [datos, busqueda, niveles, filtroNivel, mostrarSinConsumo]);

  const previasPorDia = useMemo(() => {
    const mapa = new Map<string, FacturaPrevisualizable[]>();
    datos?.previsualizaciones.forEach((p) => {
      if (!p.fecha_previsualizada) return;
      mapa.set(p.fecha_previsualizada, [...(mapa.get(p.fecha_previsualizada) ?? []), p]);
    });
    return mapa;
  }, [datos]);

  const moverPrevisualizacion = async (p: FacturaPrevisualizable, fecha: string) => {
    if (!fecha || fecha === p.fecha_previsualizada || procesando !== null) return;
    setProcesando(p.id_factura);
    try {
      await guardarPrevisualizacion(p.id_factura, fecha);
      toast.success(`Factura ${p.numero_factura} movida al ${formatoFechaCorta(fecha)}.`);
      recargar();
    } catch (err) {
      toast.error(mensajeError(err, "Error al mover la previsualización"));
    } finally {
      setProcesando(null);
    }
  };

  const quitar = async (p: FacturaPrevisualizable) => {
    if (procesando !== null) return;
    setProcesando(p.id_factura);
    try {
      await quitarPrevisualizacion(p.id_factura);
      toast.success(`Factura ${p.numero_factura} quitada de la previsualización.`);
      recargar();
    } catch (err) {
      toast.error(mensajeError(err, "Error al quitar la previsualización"));
    } finally {
      setProcesando(null);
    }
  };

  const filasDetalle = useMemo(
    () => (modo === "detalle" && datos ? filas.map((f) => aFilaRundown(f, datos.fechas)) : []),
    [modo, datos, filas]
  );

  useEffect(() => {
    setLimite(LOTE_RENDER);
  }, [filas, modo]);

  useEffect(() => {
    if (limite >= filas.length) return;
    const id = window.requestAnimationFrame(() => setLimite((l) => l + LOTE_RENDER));
    return () => window.cancelAnimationFrame(id);
  }, [limite, filas.length]);

  return (
    <div className="fixed inset-0 z-50 bg-white flex flex-col" role="dialog" aria-modal="true" aria-label="Rundown mensual de piezas">
      <div className="flex flex-wrap items-center gap-3 px-4 py-2.5 border-b border-slate-200 bg-slate-50/80">
        <div className="flex items-center gap-1">
          <Button variant="outline" size="sm" className="h-8 w-8 p-0 bg-white" onClick={() => moverMes(-1)} title="Mes anterior">
            <ChevronLeft className="w-4 h-4" />
          </Button>
          <span className="w-36 text-center text-sm font-semibold text-slate-900">
            {MESES[periodo.mes - 1]} {periodo.anio}
          </span>
          <Button variant="outline" size="sm" className="h-8 w-8 p-0 bg-white" onClick={() => moverMes(1)} title="Mes siguiente">
            <ChevronRight className="w-4 h-4" />
          </Button>
        </div>
        <span className="text-xs text-slate-500">{origen ? `Origen ${origen}` : "Todos los orígenes"}</span>
        {cargando && <Loader2 className="w-4 h-4 animate-spin text-slate-400" />}
        <span className="h-6 w-px bg-slate-200" />

        <div className="inline-flex rounded-md border border-slate-200 bg-white p-0.5">
          {(["resumen", "detalle"] as Modo[]).map((m) => (
            <button
              key={m}
              type="button"
              onClick={() => setModo(m)}
              className={`px-3 h-7 rounded text-xs font-medium transition-colors ${
                modo === m ? "bg-slate-900 text-white" : "text-slate-600 hover:text-slate-900"
              }`}
            >
              {m === "resumen" ? "Resumen" : "Detalle"}
            </button>
          ))}
        </div>

        <span className="h-6 w-px bg-slate-200" />
        <div className="flex flex-wrap items-center gap-1.5">
          {ESTADOS.map((e) => (
            <button
              key={e.nivel}
              type="button"
              aria-pressed={filtroNivel === e.nivel}
              onClick={() => setFiltroNivel((actual) => (actual === e.nivel ? null : e.nivel))}
              className={`inline-flex items-center gap-1.5 h-7 px-2.5 rounded-md border text-xs bg-white transition-colors ${
                filtroNivel === e.nivel ? "border-slate-900 ring-1 ring-slate-900 text-slate-900" : "border-slate-200 text-slate-600 hover:border-slate-300"
              }`}
            >
              <span className={`w-2 h-2 rounded-full ${e.punto}`} />
              {e.titulo}
              <span className="font-bold text-slate-900">{conteo[e.nivel]}</span>
            </button>
          ))}
        </div>

        <span className="h-6 w-px bg-slate-200" />
        <div className="flex items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            className="h-8 text-xs bg-white border-violet-200 text-violet-800 hover:bg-violet-50"
            onClick={() => setPanelPrevisualizacion(true)}
            title="Facturas cargadas de forma visual en este mes"
          >
            <Eye className="w-3.5 h-3.5" />
            Previsualización ({datos?.previsualizaciones.length ?? 0})
          </Button>
          <label className="flex items-center gap-2 text-xs text-slate-600" title="Sumar las facturas previsualizadas al stock de esta vista">
            <Switch checked={incluirPrevisualizacion} onCheckedChange={setIncluirPrevisualizacion} />
            Sumar al stock
          </label>
        </div>

        <div className="flex items-center gap-3 ml-auto">
          <label className="flex items-center gap-2 text-xs text-slate-600">
            <Switch checked={mostrarSinConsumo} onCheckedChange={setMostrarSinConsumo} />
            Sin consumo
          </label>
          <div className="relative w-56">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <Input
              value={busquedaActual}
              onChange={(e) => setBusqueda(e.target.value)}
              placeholder="Buscar código o descripción..."
              className="h-8 pl-8 text-xs bg-white"
            />
          </div>
          <Button variant="ghost" size="sm" className="h-8 w-8 p-0" onClick={onCerrar} title="Cerrar (Esc)">
            <X className="w-5 h-5" />
          </Button>
        </div>
      </div>

      <div className={`flex-1 overflow-auto ${cargando ? "opacity-60" : ""}`}>
        {error ? (
          <div className="p-12 text-center text-sm text-red-700">{error}</div>
        ) : !datos ? (
          <div className="p-12 text-center text-sm text-slate-500">Calculando rundown del mes...</div>
        ) : filas.length === 0 ? (
          <div className="p-12 text-center text-sm text-slate-500">No hay piezas para mostrar con este filtro.</div>
        ) : modo === "detalle" ? (
          <div className="min-w-max">
            {filasDetalle.slice(0, limite).map((f) => (
              <FilaMaterial key={f.id_material} fila={f} columnas={columnas} umbrales={umbrales} />
            ))}
          </div>
        ) : (
          <div className="min-w-max">
            <div
              className="grid sticky top-0 z-20 bg-white/95 backdrop-blur border-b border-slate-300 shadow-[0_1px_0_0_rgb(15_23_42/0.04)]"
              style={{ gridTemplateColumns: estiloFila.gridTemplateColumns }}
            >
              <div className="sticky left-0 z-10 bg-white border-r border-slate-200 px-4 py-2 flex flex-col justify-center gap-1">
                <span className="text-xs font-semibold text-slate-800">{filas.length} piezas</span>
                <span className="flex items-center gap-1.5 text-[10px] text-slate-500">
                  <span className="px-1 rounded-sm bg-blue-600 text-white font-bold">+ingreso</span>
                  <span className="px-1 rounded-sm bg-violet-600 text-white font-bold">+previsto</span>
                  <span className="font-mono text-slate-700">stock</span>
                  <span className="font-mono text-red-500">−consumo</span>
                </span>
              </div>
              {columnas.map((c) => {
                const previas = previasPorDia.get(c.clave) ?? [];
                return (
                  <button
                    key={c.clave}
                    type="button"
                    onClick={() => setDiaPrevisualizar(c.clave)}
                    title={[
                      `Previsualizar una factura el ${formatoFechaCorta(c.clave)}`,
                      ...previas.map((p) => `· ${p.numero_factura} (${p.contenedores} cont.)`),
                    ].join("\n")}
                    className={`group/dia flex flex-col items-center justify-center py-1.5 hover:bg-violet-50 focus-visible:outline-2 focus-visible:outline-violet-500 ${
                      c.lunes ? "pl-1" : ""
                    }`}
                    style={c.apagada ? FONDO_NO_LABORABLE : undefined}
                  >
                    <span
                      className={`text-[10px] font-medium ${c.hoy ? "text-slate-900" : c.apagada ? "text-slate-400" : "text-slate-500"}`}
                    >
                      {c.subtitulo.split(" · ")[0]}
                    </span>
                    <span
                      className={`mt-0.5 w-7 h-7 flex items-center justify-center rounded-full text-[13px] font-semibold ${
                        c.hoy ? "bg-slate-900 text-white" : c.apagada ? "text-slate-400" : "text-slate-900 group-hover/dia:bg-violet-100"
                      }`}
                    >
                      {Number(c.clave.slice(8, 10))}
                    </span>
                    <span className="h-3.5 mt-0.5 flex items-center">
                      {previas.length > 0 ? (
                        <span className="px-1.5 rounded-full bg-violet-600 text-white text-[9px] font-bold leading-[14px]">
                          {previas.length} fact.
                        </span>
                      ) : (
                        <span className="text-[9px] font-bold text-violet-600 opacity-0 group-hover/dia:opacity-100">+ factura</span>
                      )}
                    </span>
                  </button>
                );
              })}
            </div>
            {filas.slice(0, limite).map((f) => (
              <FilaResumen key={f.id_material} fila={f} columnas={columnas} umbrales={umbrales} estilo={estiloFila} />
            ))}
          </div>
        )}
      </div>

      <PrevisualizarFacturaDialog
        fecha={diaPrevisualizar}
        origen={origen}
        onCerrar={() => setDiaPrevisualizar(null)}
        onGuardado={recargar}
      />

      <Sheet open={panelPrevisualizacion} onOpenChange={setPanelPrevisualizacion}>
        <SheetContent className="sm:max-w-md">
          <SheetHeader>
            <SheetTitle className="flex items-center gap-2">
              <Eye className="w-5 h-5 text-violet-600" />
              Previsualización de {MESES[periodo.mes - 1].toLowerCase()}
            </SheetTitle>
            <SheetDescription className="text-xs">
              Facturas cargadas solo para ver cómo quedaría el mes. No asignan contenedores ni cambian el stock: la asignación se
              hace desde el plan semanal. Para agregar una, hacé click en un día de la cabecera.
            </SheetDescription>
          </SheetHeader>
          <div className="px-4 pb-4 space-y-2 overflow-y-auto">
            {(datos?.previsualizaciones ?? []).length === 0 ? (
              <p className="py-8 text-center text-sm text-slate-500">No hay facturas previsualizadas en este mes.</p>
            ) : (
              datos?.previsualizaciones.map((p) => (
                <div key={p.id_factura} className="rounded-lg border border-violet-200 bg-violet-50/50 p-3 space-y-2">
                  <div className="flex items-start justify-between gap-2">
                    <div className="min-w-0">
                      <div className="flex items-center gap-2">
                        <span className="font-mono text-sm font-bold text-slate-900 truncate">{p.numero_factura}</span>
                        {p.origen && <span className="px-1.5 rounded bg-slate-200 text-[10px] font-bold text-slate-600">{p.origen}</span>}
                      </div>
                      {p.contenedores === 0 ? (
                        <p className="text-[11px] text-amber-700 font-medium">
                          Sus contenedores ya están asignados en planes, no suma nada. Podés quitarla.
                        </p>
                      ) : (
                        <p className="text-[11px] text-slate-500">
                          {p.contenedores} contenedor{p.contenedores === 1 ? "" : "es"} · {p.piezas} piezas · {formatoNumero(p.unidades)} u.
                          {p.eta && ` · ETA ${formatoFechaCorta(p.eta)}`}
                        </p>
                      )}
                    </div>
                    <Button
                      variant="ghost"
                      size="sm"
                      className="h-7 w-7 p-0 text-slate-400 hover:text-red-600"
                      onClick={() => quitar(p)}
                      disabled={procesando !== null}
                      title="Quitar de la previsualización"
                    >
                      {procesando === p.id_factura ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Trash2 className="w-3.5 h-3.5" />}
                    </Button>
                  </div>
                  <div className="flex items-center gap-2 text-xs text-slate-600">
                    <span>Día</span>
                    <DateInputAR
                      value={p.fecha_previsualizada ?? ""}
                      onChange={(e) => moverPrevisualizacion(p, e.target.value)}
                      disabled={procesando !== null || p.contenedores === 0}
                      className="h-8 w-36 text-xs"
                    />
                  </div>
                </div>
              ))
            )}
          </div>
        </SheetContent>
      </Sheet>
    </div>
  );
}
