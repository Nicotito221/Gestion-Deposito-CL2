import { CSSProperties, KeyboardEvent, ReactNode, memo, useCallback, useDeferredValue, useMemo, useState } from "react";
import { AlertOctagon, AlertTriangle, CalendarRange, Eye, Layers, Search, Ship, ShieldCheck, TrendingDown, Truck } from "lucide-react";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { Card, CardContent } from "../ui/card";
import { Input } from "../ui/input";
import { Switch } from "../ui/switch";
import { VistaMensualContenedores } from "./VistaMensualContenedores";
import {
  BadgeCobertura,
  BarraMaterialRundown,
  CLASE_BLOQUE_MATERIAL,
  CLASE_CELDA_CONCEPTO,
  CLASE_CELDA_VALOR,
  ColumnaDia,
  EncabezadoDiasRundown,
  EtiquetaBarra,
  claseStockFinal,
} from "../rundown/RundownBloque";
import { MaterialRundownFilaOut, SimulacionRundownOut } from "../../services/contenedorService";
import { DIAS_CORTOS, formatoFechaCorta, formatoNumero } from "./fechas";
import { coincideBusqueda } from "../../busqueda";

type FiltroCriticidad = "TODOS" | "QUIEBRE" | "ALERTA" | "CRITICA" | "SEGURA" | "RESCATADAS";

const ESTILO_BLOQUE_DIFERIDO: CSSProperties = { contentVisibility: "auto", containIntrinsicSize: "auto 290px" };
const DOH_SIN_CONSUMO = 900;

export interface Umbrales {
  rojo: number;
  amarillo: number;
}

function peorDoh(fila: MaterialRundownFilaOut): number {
  return Math.min(...fila.dias.map((d) => d.doh));
}

function cumpleFiltro(fila: MaterialRundownFilaOut, filtro: FiltroCriticidad, u: Umbrales): boolean {
  if (fila.sin_consumo) return filtro === "TODOS";
  const peor = peorDoh(fila);
  switch (filtro) {
    case "QUIEBRE":
      return peor <= 0;
    case "ALERTA":
      return peor > 0 && peor <= u.rojo;
    case "CRITICA":
      return peor > u.rojo && peor <= u.amarillo;
    case "SEGURA":
      return peor > u.amarillo;
    case "RESCATADAS":
      return fila.rescatada;
    default:
      return true;
  }
}

function celdaMovimiento(valor: number): string {
  const redondeado = Math.round(valor);
  if (redondeado === 0) return "—";
  return redondeado > 0 ? `+${formatoNumero(redondeado)}` : formatoNumero(redondeado);
}

function formatoConsumo(valor: number): string {
  return valor.toLocaleString("es-AR", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
}

interface FilaMaterialProps {
  fila: MaterialRundownFilaOut;
  columnas: ColumnaDia[];
  umbrales: Umbrales;
}

export const FilaMaterial = memo(function FilaMaterial({ fila, columnas, umbrales }: FilaMaterialProps) {
  return (
    <div className={CLASE_BLOQUE_MATERIAL} style={ESTILO_BLOQUE_DIFERIDO}>
      <BarraMaterialRundown idMaterial={fila.id_material}>
        {fila.origen && <EtiquetaBarra>{fila.origen}</EtiquetaBarra>}
        <span className="text-xs text-white/90 max-w-[340px] truncate">{fila.nombre_material}</span>
        <span className="text-xs text-white/90">
          Consumo: <strong className="text-white font-mono">{formatoConsumo(fila.consumo_diario_promedio)}</strong> /día
        </span>
        {!fila.stock_desde_rundown && (
          <span
            className="text-[11px] font-semibold px-2 py-0.5 rounded bg-amber-100 text-amber-900 border border-amber-300"
            title="El material no tiene parámetros en el Rundown Vivo o le faltan días: el stock inicial es el stock total del módulo Stock."
          >
            Stock sin rundown
          </span>
        )}
        {fila.sin_consumo && (
          <span
            className="text-[11px] font-semibold px-2 py-0.5 rounded bg-slate-200 text-slate-700 border border-slate-300"
            title="No tiene consumo en la semana: no cuenta como alerta."
          >
            Sin consumo
          </span>
        )}
        {fila.rescatada && (
          <span className="text-[11px] font-bold px-2 py-0.5 rounded bg-blue-100 text-blue-800 border border-blue-300">
            Rescatada por contenedor
          </span>
        )}
        {fila.quiebre_inevitable && (
          <span className="text-[11px] font-bold px-2 py-0.5 rounded bg-red-600 text-white">Quiebre</span>
        )}
      </BarraMaterialRundown>

      <table className="w-full border-collapse text-xs">
        <EncabezadoDiasRundown dias={columnas} />
        <tbody className="divide-y divide-slate-100">
          <tr className="hover:bg-slate-50/50 bg-slate-50/30">
            <td className={`${CLASE_CELDA_CONCEPTO} bg-slate-50/90 text-slate-900`}>
              <span className="flex items-center gap-1.5">
                <TrendingDown className="w-3.5 h-3.5 text-red-500" />
                Uso Proyectado
              </span>
            </td>
            {fila.dias.map((d) => (
              <td key={d.fecha} className={`${CLASE_CELDA_VALOR} font-semibold text-red-600`}>
                {d.consumo > 0 ? formatoConsumo(d.consumo) : "—"}
              </td>
            ))}
          </tr>
          <tr className="hover:bg-blue-50/30">
            <td className={`${CLASE_CELDA_CONCEPTO} text-blue-700`}>
              <span className="flex items-center gap-1.5">
                <Ship className="w-3.5 h-3.5 text-blue-600" />
                Contenedores
              </span>
            </td>
            {fila.dias.map((d) => (
              <td
                key={d.fecha}
                className={`${CLASE_CELDA_VALOR} ${
                  Math.round(d.ingreso_contenedores) > 0 ? "bg-blue-50 text-blue-800 font-bold" : "text-slate-300"
                }`}
              >
                {celdaMovimiento(d.ingreso_contenedores)}
              </td>
            ))}
          </tr>
          {fila.dias.some((d) => (d.ingreso_previsualizacion ?? 0) > 0) && (
            <tr className="hover:bg-violet-50/30">
              <td className={`${CLASE_CELDA_CONCEPTO} text-violet-700`}>
                <span className="flex items-center gap-1.5" title="Facturas cargadas solo para ver el mes: no están asignadas">
                  <Eye className="w-3.5 h-3.5 text-violet-600" />
                  Previsualización
                </span>
              </td>
              {fila.dias.map((d) => {
                const previo = d.ingreso_previsualizacion ?? 0;
                return (
                  <td
                    key={d.fecha}
                    className={`${CLASE_CELDA_VALOR} ${
                      Math.round(previo) > 0 ? "bg-violet-50 text-violet-800 font-bold" : "text-slate-300"
                    }`}
                  >
                    {celdaMovimiento(previo)}
                  </td>
                );
              })}
            </tr>
          )}
          <tr className="hover:bg-slate-50/50">
            <td className={CLASE_CELDA_CONCEPTO}>
              <span className="flex items-center gap-1.5" title="Arribos, ajustes y scrap del Rundown Vivo que no vienen de contenedores">
                <Truck className="w-3.5 h-3.5 text-slate-500" />
                Otros Movimientos
              </span>
            </td>
            {fila.dias.map((d) => (
              <td
                key={d.fecha}
                className={`${CLASE_CELDA_VALOR} ${
                  Math.round(d.ingreso_rundown) !== 0 ? "text-slate-800 font-semibold" : "text-slate-300"
                }`}
              >
                {celdaMovimiento(d.ingreso_rundown)}
              </td>
            ))}
          </tr>
          <tr className="hover:bg-slate-50/50">
            <td className={CLASE_CELDA_CONCEPTO}>Stock inicial</td>
            {fila.dias.map((d) => (
              <td key={d.fecha} className={`${CLASE_CELDA_VALOR} text-xs text-slate-600`}>
                {formatoNumero(Math.round(d.stock_inicial))}
              </td>
            ))}
          </tr>
          <tr className="bg-slate-100/60 font-semibold border-t border-b border-slate-200">
            <td className="sticky left-0 z-10 bg-slate-100 font-bold text-slate-900 px-3 py-2 border-r border-slate-200">
              Stock final
            </td>
            {fila.dias.map((d) => (
              <td
                key={d.fecha}
                className={`px-2 py-2 text-center font-mono text-xs border-r border-slate-200 ${claseStockFinal(d.stock_cierre)}`}
              >
                {formatoNumero(Math.round(d.stock_cierre))}
              </td>
            ))}
          </tr>
          <tr className="hover:bg-slate-50/50">
            <td className="sticky left-0 z-10 bg-white font-semibold text-slate-800 px-3 py-2 border-r border-slate-200">
              Días de Cobertura
            </td>
            {fila.dias.map((d) => (
              <td key={d.fecha} className="px-2 py-1.5 text-center border-r border-slate-100">
                <BadgeCobertura
                  cobertura={d.doh >= DOH_SIN_CONSUMO ? null : d.doh}
                  stock={d.stock_cierre}
                  diasRojo={umbrales.rojo}
                  diasAmarillo={umbrales.amarillo}
                />
              </td>
            ))}
          </tr>
        </tbody>
      </table>
    </div>
  );
}, mismasPropsFila);

function mismosValores(a: object, b: object): boolean {
  const ra = a as Record<string, unknown>;
  const rb = b as Record<string, unknown>;
  const claves = Object.keys(ra);
  return claves.length === Object.keys(rb).length && claves.every((k) => ra[k] === rb[k]);
}

function mismaFila(a: MaterialRundownFilaOut, b: MaterialRundownFilaOut): boolean {
  if (a === b) return true;
  const { dias: diasA, ...restoA } = a;
  const { dias: diasB, ...restoB } = b;
  return (
    mismosValores(restoA, restoB) &&
    diasA.length === diasB.length &&
    diasA.every((d, i) => mismosValores(d, diasB[i]))
  );
}

function mismasPropsFila(a: FilaMaterialProps, b: FilaMaterialProps): boolean {
  return a.columnas === b.columnas && a.umbrales === b.umbrales && mismaFila(a.fila, b.fila);
}

const TONOS: Record<string, { caja: string; texto: string }> = {
  red: { caja: "bg-red-100 text-red-700", texto: "text-red-700" },
  orange: { caja: "bg-orange-100 text-orange-700", texto: "text-orange-700" },
  amber: { caja: "bg-amber-100 text-amber-700", texto: "text-amber-700" },
  emerald: { caja: "bg-emerald-100 text-emerald-700", texto: "text-emerald-700" },
};

function activarConTeclado(e: KeyboardEvent<HTMLElement>, accion: () => void) {
  if (e.key === "Enter" || e.key === " ") {
    e.preventDefault();
    accion();
  }
}

interface RundownContenedoresProps {
  fechaLunes: string;
  origen?: string;
  simulacion: SimulacionRundownOut | null;
  cargando: boolean;
  error: string | null;
}

export function RundownContenedores({ fechaLunes, origen, simulacion: simulacionActual, cargando, error }: RundownContenedoresProps) {
  const [mostrarSinConsumo, setMostrarSinConsumo] = useState<boolean>(false);
  const [vistaMensual, setVistaMensual] = useState<boolean>(false);
  const cerrarVistaMensual = useCallback(() => setVistaMensual(false), []);
  const [busquedaActual, setBusqueda] = useState<string>("");
  const [filtro, setFiltro] = useState<FiltroCriticidad>("TODOS");
  const simulacion = useDeferredValue(simulacionActual);
  const busqueda = useDeferredValue(busquedaActual);

  const umbralRojo = simulacion?.umbral_alerta ?? 2;
  const umbralAmarillo = simulacion?.umbral_critico ?? 4;
  const umbrales = useMemo<Umbrales>(() => ({ rojo: umbralRojo, amarillo: umbralAmarillo }), [umbralRojo, umbralAmarillo]);

  const firmaColumnas = useMemo(() => {
    if (!simulacion || simulacion.filas.length === 0) return "";
    const noLaborables = new Set(simulacion.dias_no_laborables);
    return simulacion.filas[0].dias
      .map((d) => `${d.fecha}|${d.dia_semana}|${noLaborables.has(d.fecha) ? 1 : 0}`)
      .join(",");
  }, [simulacion]);

  const columnas = useMemo<ColumnaDia[]>(() => {
    if (!firmaColumnas) return [];
    return firmaColumnas.split(",").map((parte) => {
      const [fecha, dia, apagada] = parte.split("|");
      const diaSemana = Number(dia);
      return {
        clave: fecha,
        titulo: formatoFechaCorta(fecha),
        subtitulo: apagada === "1" ? `${DIAS_CORTOS[diaSemana]} · no laborable` : DIAS_CORTOS[diaSemana],
        apagada: apagada === "1",
      };
    });
  }, [firmaColumnas]);

  const filas = useMemo(() => {
    if (!simulacion) return [];
    return simulacion.filas.filter(
      (f) =>
        (mostrarSinConsumo || !f.sin_consumo) &&
        cumpleFiltro(f, filtro, umbrales) &&
        coincideBusqueda(busqueda, { codigos: [f.id_material], textos: [f.nombre_material] })
    );
  }, [simulacion, busqueda, filtro, umbrales, mostrarSinConsumo]);

  const sinRundown = useMemo(
    () => (simulacion ? simulacion.filas.filter((f) => !f.stock_desde_rundown).length : 0),
    [simulacion]
  );

  const tarjetas = useMemo<{ clave: FiltroCriticidad; titulo: string; valor: number; icono: ReactNode; tono: string }[]>(
    () =>
      simulacion
        ? [
            { clave: "QUIEBRE", titulo: "Quiebre (sin stock)", valor: simulacion.resumen.quiebre_count, icono: <AlertOctagon className="w-5 h-5" />, tono: "red" },
            { clave: "ALERTA", titulo: `Alerta (≤ ${umbrales.rojo} d)`, valor: simulacion.resumen.alerta_count, icono: <AlertTriangle className="w-5 h-5" />, tono: "orange" },
            { clave: "CRITICA", titulo: `Crítica (≤ ${umbrales.amarillo} d)`, valor: simulacion.resumen.critica_count, icono: <Layers className="w-5 h-5" />, tono: "amber" },
            { clave: "SEGURA", titulo: "Cobertura segura", valor: simulacion.resumen.segura_count, icono: <ShieldCheck className="w-5 h-5" />, tono: "emerald" },
          ]
        : [],
    [simulacion, umbrales]
  );

  const elegirFiltro = (clave: FiltroCriticidad) => {
    setFiltro((actual) => (actual === clave ? "TODOS" : clave));
  };

  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        {tarjetas.map((t) => (
          <Card
            key={t.clave}
            role="button"
            tabIndex={0}
            aria-pressed={filtro === t.clave}
            onClick={() => elegirFiltro(t.clave)}
            onKeyDown={(e) => activarConTeclado(e, () => elegirFiltro(t.clave))}
            className={`shadow-xs cursor-pointer transition-all hover:shadow-sm ${
              filtro === t.clave ? "border-slate-900 ring-1 ring-slate-900" : "border-slate-200"
            }`}
          >
            <CardContent className="p-4 flex items-center gap-3">
              <div className={`p-2.5 rounded-lg ${TONOS[t.tono].caja}`}>{t.icono}</div>
              <div>
                <p className="text-xs text-slate-500 font-medium">{t.titulo}</p>
                <p className={`text-xl font-bold ${TONOS[t.tono].texto}`}>{t.valor}</p>
              </div>
            </CardContent>
          </Card>
        ))}
      </div>

      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
        <div>
          <h2 className="text-base font-semibold text-slate-900">Rundown de piezas en contenedores</h2>
          <p className="text-xs text-slate-500">
            El stock inicial es el cierre total del Rundown Vivo del día anterior al lunes. Ordenado por menor cobertura.
            {sinRundown > 0 && (
              <span className="text-amber-700 font-medium"> {sinRundown} pieza(s) sin rundown usan el stock total del módulo Stock.</span>
            )}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <label className="flex items-center gap-2 text-xs text-slate-600 mr-1">
            <Switch checked={mostrarSinConsumo} onCheckedChange={setMostrarSinConsumo} />
            Sin consumo ({simulacion?.resumen.sin_consumo_count ?? 0})
          </label>
          <Button variant="outline" size="sm" className="h-8 text-xs" onClick={() => setVistaMensual(true)}>
            <CalendarRange className="w-3.5 h-3.5" />
            Vista mensual
          </Button>
          {filtro !== "TODOS" && (
            <Badge
              variant="outline"
              role="button"
              tabIndex={0}
              className="cursor-pointer"
              onClick={() => elegirFiltro(filtro)}
              onKeyDown={(e) => activarConTeclado(e, () => elegirFiltro(filtro))}
            >
              Filtro: {filtro.toLowerCase()} ✕
            </Badge>
          )}
          <Button
            variant={filtro === "RESCATADAS" ? "default" : "outline"}
            size="sm"
            className="h-8 text-xs"
            onClick={() => elegirFiltro("RESCATADAS")}
          >
            Rescatadas
          </Button>
          <div className="relative w-60">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <Input
              value={busquedaActual}
              onChange={(e) => setBusqueda(e.target.value)}
              placeholder="Buscar código o descripción (varios códigos: separá con coma)"
              className="h-8 pl-8 text-xs"
            />
          </div>
        </div>
      </div>

      <div className={`overflow-x-auto border rounded-xl shadow-sm bg-white ${cargando ? "opacity-60" : ""}`}>
        <div className="min-w-max">
          {error && !simulacion ? (
            <div className="p-12 text-center text-sm text-red-700 min-w-[600px]">{error}</div>
          ) : filas.length === 0 ? (
            <div className="p-12 text-center text-sm text-slate-500 min-w-[600px]">
              {simulacion ? "No hay piezas para mostrar con este filtro." : cargando ? "Calculando rundown..." : "Sin datos de rundown."}
            </div>
          ) : (
            filas.map((f) => (
              <FilaMaterial key={f.id_material} fila={f} columnas={columnas} umbrales={umbrales} />
            ))
          )}
        </div>
      </div>
      {vistaMensual && <VistaMensualContenedores fechaReferencia={fechaLunes} origen={origen} onCerrar={cerrarVistaMensual} />}
    </div>
  );
}
