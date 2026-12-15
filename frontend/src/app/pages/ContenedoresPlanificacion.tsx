import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Calendar, CheckCircle2, FileSpreadsheet, ListChecks, Loader2, Pencil, RefreshCw, Save, Settings2, Ship, Sparkles, Upload, X } from "lucide-react";
import { toast } from "sonner";
import { ReglasTraccionPanel } from "../components/ReglasTraccionPanel";
import { SelectorSemana } from "../components/SelectorSemana";
import { GestionContenedoresDialog } from "../components/contenedores/GestionContenedoresDialog";
import { ImportacionesPanel } from "../components/contenedores/ImportacionesPanel";
import { RundownContenedores } from "../components/contenedores/RundownContenedores";
import { ORIGENES_BASE, ORIGENES_EXCLUIDOS, SelectorOrigen } from "../components/contenedores/SelectorOrigen";
import { AsignacionSemana, TableroSemanal } from "../components/contenedores/TableroSemanal";
import {
  DIAS_NOMBRES,
  DIAS_SEMANA,
  formatoFechaCorta,
  hoyIso,
  lunesActualOSiguiente,
  semanaIso,
  sumarDias,
} from "../components/contenedores/fechas";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "../components/ui/alert-dialog";
import { Badge } from "../components/ui/badge";
import { Button } from "../components/ui/button";
import { Card, CardContent } from "../components/ui/card";
import { Label } from "../components/ui/label";
import { Switch } from "../components/ui/switch";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "../components/ui/tabs";
import { mensajeError } from "../services/api";
import {
  ContenedorItem,
  PlanTraccionDetalleItem,
  PlanTraccionSemanalInput,
  PlanTraccionSemanalOut,
  ReglaTraccionOrigen,
  SimulacionRundownOut,
  UsoMensualOrigen,
  VentanaOrigen,
  confirmarPlanSemanal,
  exportarPlanExcel,
  getContenedoresDisponibles,
  getPlanesSemana,
  getReglasTraccion,
  guardarPlanSemanal,
  modificarPlanConfirmado,
  simularPlanSemanal,
  sugerirPlanSemanal,
} from "../services/contenedorService";

const ETIQUETA_PERIODO: Record<ReglaTraccionOrigen["periodo"], string> = {
  DIARIO: "por día",
  SEMANAL: "por semana",
  MENSUAL: "por mes",
};

function asignacionVacia(): AsignacionSemana {
  return { 1: [], 2: [], 3: [], 4: [], 5: [] };
}

function asignacionDe(detalles: PlanTraccionDetalleItem[]): AsignacionSemana {
  const nueva = asignacionVacia();
  [...detalles]
    .sort((a, b) => a.dia_semana - b.dia_semana || a.orden_dia - b.orden_dia)
    .forEach((d) => nueva[d.dia_semana]?.push(d.id_contenedor));
  return nueva;
}

function mismaAsignacion(a: AsignacionSemana, b: AsignacionSemana): boolean {
  return DIAS_SEMANA.every((d) => (a[d] ?? []).join(",") === (b[d] ?? []).join(","));
}

interface Conteo {
  porDia: Record<number, number>;
  semana: number;
  porMes: Record<string, number>;
}

export function ContenedoresPlanificacion() {
  const [pestana, setPestana] = useState<string>("plan");
  const [fechaLunes, setFechaLunes] = useState<string>(() => lunesActualOSiguiente());
  const [origenFiltro, setOrigenFiltro] = useState<string>("");
  const [gestionAbierta, setGestionAbierta] = useState<boolean>(false);
  const [incluirTransito, setIncluirTransito] = useState<boolean>(false);

  const [contenedores, setContenedores] = useState<ContenedorItem[]>([]);
  const [asignacion, setAsignacion] = useState<AsignacionSemana>(asignacionVacia);
  const [planGuardado, setPlanGuardado] = useState<PlanTraccionSemanalOut | null>(null);
  const [planesSemana, setPlanesSemana] = useState<PlanTraccionSemanalOut[]>([]);
  const [simulacion, setSimulacion] = useState<SimulacionRundownOut | null>(null);
  const [errorSimulacion, setErrorSimulacion] = useState<string | null>(null);
  const [reglas, setReglas] = useState<ReglaTraccionOrigen[]>([]);
  const [ventanas, setVentanas] = useState<VentanaOrigen[]>([]);
  const [ventanaDefault, setVentanaDefault] = useState<number>(365);
  const [usoMensualExterno, setUsoMensualExterno] = useState<UsoMensualOrigen[]>([]);
  const [origenesVistos, setOrigenesVistos] = useState<string[]>([]);
  const [mostrarReglas, setMostrarReglas] = useState<boolean>(false);
  const [cambioPendiente, setCambioPendiente] = useState<(() => void) | null>(null);

  const [cargandoPlan, setCargandoPlan] = useState<boolean>(false);
  const [cargandoPool, setCargandoPool] = useState<boolean>(false);
  const [simulando, setSimulando] = useState<boolean>(false);
  const [accion, setAccion] = useState<boolean>(false);
  const [editandoConfirmado, setEditandoConfirmado] = useState<boolean>(false);
  const turnoSimulacion = useRef<number>(0);
  const turnoPlan = useRef<number>(0);
  const turnoPool = useRef<number>(0);

  const hoy = useMemo(() => hoyIso(), []);
  const { anio, semana } = useMemo(() => semanaIso(fechaLunes), [fechaLunes]);
  const modoTodos = !origenFiltro;
  const esConfirmado = planGuardado?.estado === "Confirmado";
  const bloqueado = modoTodos || (esConfirmado && !editandoConfirmado);
  const cargando = cargandoPlan || cargandoPool;

  const asignacionGuardada = useMemo(
    () => (modoTodos ? asignacion : asignacionDe(planGuardado?.detalles ?? [])),
    [modoTodos, asignacion, planGuardado]
  );
  const sucio = !bloqueado && !mismaAsignacion(asignacion, asignacionGuardada);

  const origenes = useMemo(() => {
    const set = new Set<string>([...ORIGENES_BASE, ...origenesVistos]);
    reglas.forEach((r) => set.add(r.origen));
    ventanas.forEach((v) => set.add(v.origen));
    return Array.from(set).filter((o) => !ORIGENES_EXCLUIDOS.has(o)).sort();
  }, [origenesVistos, reglas, ventanas]);

  const diasNoLaborables = useMemo(() => new Set(simulacion?.dias_no_laborables ?? []), [simulacion]);

  const temporizadorSimulacion = useRef<number | null>(null);
  const cancelarSimulacionPendiente = () => {
    if (temporizadorSimulacion.current !== null) {
      window.clearTimeout(temporizadorSimulacion.current);
      temporizadorSimulacion.current = null;
    }
  };

  const simular = useCallback(
    async (asig: AsignacionSemana) => {
      cancelarSimulacionPendiente();
      const turno = ++turnoSimulacion.current;
      setSimulando(true);
      try {
        const res = await simularPlanSemanal({ fecha_lunes: fechaLunes, asignacion: asig, origen: origenFiltro || undefined });
        if (turno === turnoSimulacion.current) {
          setSimulacion(res);
          setErrorSimulacion(null);
        }
      } catch (err) {
        if (turno === turnoSimulacion.current) {
          const mensaje = mensajeError(err, "Error al simular el plan");
          setErrorSimulacion(mensaje);
          toast.error(mensaje);
        }
      } finally {
        if (turno === turnoSimulacion.current) setSimulando(false);
      }
    },
    [fechaLunes, origenFiltro]
  );

  const simularDiferido = useCallback(
    (asig: AsignacionSemana) => {
      cancelarSimulacionPendiente();
      setSimulando(true);
      temporizadorSimulacion.current = window.setTimeout(() => {
        temporizadorSimulacion.current = null;
        simular(asig);
      }, 300);
    },
    [simular]
  );

  useEffect(
    () => cancelarSimulacionPendiente,
    []
  );

  const cargarPool = useCallback(async () => {
    const turno = ++turnoPool.current;
    setCargandoPool(true);
    try {
      const lista = await getContenedoresDisponibles(!incluirTransito, origenFiltro || undefined, anio, semana);
      if (turno !== turnoPool.current) return;
      setContenedores(lista);
      setOrigenesVistos((previos) => {
        const nuevos = lista.map((c) => c.origen).filter((o): o is string => Boolean(o) && !previos.includes(o as string));
        return nuevos.length > 0 ? [...previos, ...new Set(nuevos)] : previos;
      });
    } catch (err) {
      if (turno === turnoPool.current) {
        setContenedores([]);
        toast.error(mensajeError(err, "Error al cargar los contenedores"));
      }
    } finally {
      if (turno === turnoPool.current) setCargandoPool(false);
    }
  }, [incluirTransito, origenFiltro, anio, semana]);

  const cargarPlan = useCallback(async () => {
    const turno = ++turnoPlan.current;
    setCargandoPlan(true);
    setEditandoConfirmado(false);
    setSimulacion(null);
    setErrorSimulacion(null);
    try {
      const [planes, reglasRes] = await Promise.all([getPlanesSemana(anio, semana), getReglasTraccion(fechaLunes)]);
      if (turno !== turnoPlan.current) return;
      setPlanesSemana(planes);
      setReglas(reglasRes.reglas);
      setVentanas(reglasRes.ventanas);
      setVentanaDefault(reglasRes.ventana_dias_default);
      setUsoMensualExterno(reglasRes.uso_mensual_externo);
      const origenSel = origenFiltro.toUpperCase();
      const plan = origenSel ? planes.find((p) => p.origen === origenSel) ?? null : null;
      setPlanGuardado(plan);
      const yaConfirmados = (origenSel ? (plan ? [plan] : []) : planes).flatMap((p) => p.contenedores_ya_confirmados ?? []);
      if (yaConfirmados.length > 0) {
        toast.warning(
          `${yaConfirmados.length} contenedor(es) de este borrador ya están confirmados en otra semana y se sacaron del tablero: ${yaConfirmados
            .slice(0, 8)
            .join(", ")}${yaConfirmados.length > 8 ? "…" : ""}. Confirmá el plan para actualizarlo.`,
          { duration: 10000 }
        );
      }
      const nueva = asignacionDe(origenSel ? plan?.detalles ?? [] : planes.flatMap((p) => p.detalles));
      setAsignacion(nueva);
      await simular(nueva);
    } catch (err) {
      if (turno === turnoPlan.current) {
        setPlanesSemana([]);
        setPlanGuardado(null);
        setAsignacion(asignacionVacia());
        setErrorSimulacion(mensajeError(err, "Error al cargar la planificación"));
        toast.error(mensajeError(err, "Error al cargar la planificación"));
      }
    } finally {
      if (turno === turnoPlan.current) setCargandoPlan(false);
    }
  }, [anio, semana, fechaLunes, origenFiltro, simular]);

  useEffect(() => {
    cargarPlan();
  }, [cargarPlan]);

  useEffect(() => {
    cargarPool();
  }, [cargarPool]);

  const pedirCambio = (cambio: () => void) => {
    if (accion) {
      toast.info("Esperá a que termine la acción en curso antes de cambiar de semana u origen.");
      return;
    }
    if (sucio) setCambioPendiente(() => cambio);
    else cambio();
  };

  const contenedoresPorId = useMemo(() => {
    const mapa = new Map<number, ContenedorItem>();
    contenedores.forEach((c) => mapa.set(c.id_contenedor, c));
    if (simulacion) {
      Object.values(simulacion.asignacion_por_dia).forEach((lista) =>
        lista.forEach((c) => {
          if (!mapa.has(c.id_contenedor)) mapa.set(c.id_contenedor, c);
        })
      );
    }
    return mapa;
  }, [contenedores, simulacion]);

  const origenPorId = useMemo(() => {
    const mapa = new Map<number, string>();
    planesSemana.forEach((p) => p.detalles.forEach((d) => d.origen && mapa.set(d.id_contenedor, d.origen.toUpperCase())));
    contenedoresPorId.forEach((c, id) => {
      if (c.origen) mapa.set(id, c.origen.toUpperCase());
    });
    return mapa;
  }, [planesSemana, contenedoresPorId]);

  const topesPorOrigen = useMemo(() => {
    const mapa = new Map<string, Partial<Record<ReglaTraccionOrigen["periodo"], number>>>();
    reglas.forEach((r) => mapa.set(r.origen, { ...(mapa.get(r.origen) ?? {}), [r.periodo]: r.cantidad_max }));
    return mapa;
  }, [reglas]);

  const mesPorDia = useMemo(
    () => Object.fromEntries(DIAS_SEMANA.map((d) => [d, sumarDias(fechaLunes, d - 1).slice(0, 7)])) as Record<number, string>,
    [fechaLunes]
  );

  const conteoPorOrigen = useMemo(() => {
    const mapa = new Map<string, Conteo>();
    DIAS_SEMANA.forEach((d) => {
      (asignacion[d] ?? []).forEach((id) => {
        const origen = origenPorId.get(id);
        if (!origen) return;
        const conteo = mapa.get(origen) ?? { porDia: {}, semana: 0, porMes: {} };
        conteo.porDia[d] = (conteo.porDia[d] ?? 0) + 1;
        conteo.semana += 1;
        conteo.porMes[mesPorDia[d]] = (conteo.porMes[mesPorDia[d]] ?? 0) + 1;
        mapa.set(origen, conteo);
      });
    });
    return mapa;
  }, [asignacion, origenPorId, mesPorDia]);

  const diaDe = useMemo(() => {
    const mapa = new Map<number, number>();
    DIAS_SEMANA.forEach((d) => (asignacion[d] ?? []).forEach((id) => mapa.set(id, d)));
    return mapa;
  }, [asignacion]);

  const motivoRechazo = useCallback(
    (idContenedor: number, dia: number): string | null => {
      const fechaDia = sumarDias(fechaLunes, dia - 1);
      const nombreDia = `${DIAS_NOMBRES[dia].toLowerCase()} ${formatoFechaCorta(fechaDia)}`;
      if (diasNoLaborables.has(fechaDia)) return `El ${nombreDia} no es día laborable.`;
      const cont = contenedoresPorId.get(idContenedor);
      if (cont?.sin_eta) return `${cont.numero_contenedor} no tiene ETA en el V-T Shipment.`;
      if (cont?.disponible_desde && cont.disponible_desde > fechaDia) {
        return `${cont.numero_contenedor} llega el ${formatoFechaCorta(cont.disponible_desde)}: no se puede traccionar el ${nombreDia}.`;
      }
      const origen = origenPorId.get(idContenedor);
      const topes = origen ? topesPorOrigen.get(origen) : undefined;
      if (!origen || !topes) return null;

      const conteo = conteoPorOrigen.get(origen) ?? { porDia: {}, semana: 0, porMes: {} };
      const diaActual = diaDe.get(idContenedor);
      const propio = diaActual !== undefined ? 1 : 0;
      const enDia = (conteo.porDia[dia] ?? 0) - (diaActual === dia ? 1 : 0);
      const enSemana = conteo.semana - propio;
      const mes = mesPorDia[dia];
      const [anioMes, numMes] = mes.split("-").map(Number);
      const enMes =
        (conteo.porMes[mes] ?? 0) -
        (diaActual !== undefined && mesPorDia[diaActual] === mes ? 1 : 0) +
        (usoMensualExterno.find((u) => u.origen === origen && u.anio === anioMes && u.mes === numMes)?.cantidad ?? 0);

      if (topes.DIARIO !== undefined && enDia >= topes.DIARIO) {
        return `${origen}: el ${nombreDia} ya tiene el tope diario de ${topes.DIARIO} contenedores.`;
      }
      if (topes.SEMANAL !== undefined && enSemana >= topes.SEMANAL) {
        return `${origen}: ya se alcanzó el tope semanal de ${topes.SEMANAL} contenedores.`;
      }
      if (topes.MENSUAL !== undefined && enMes >= topes.MENSUAL) {
        return `${origen}: ya se alcanzó el tope mensual de ${topes.MENSUAL} contenedores (incluye otras semanas confirmadas).`;
      }
      return null;
    },
    [fechaLunes, diasNoLaborables, contenedoresPorId, origenPorId, topesPorOrigen, conteoPorOrigen, diaDe, mesPorDia, usoMensualExterno]
  );

  const mover = useCallback(
    (idContenedor: number, desde: number | null, hacia: number | null) => {
      if (bloqueado) return;
      if (hacia !== null) {
        const motivo = motivoRechazo(idContenedor, hacia);
        if (motivo) {
          toast.error(motivo);
          return;
        }
      }
      const nueva: AsignacionSemana = { ...asignacion };
      if (desde !== null) nueva[desde] = (nueva[desde] ?? []).filter((id) => id !== idContenedor);
      if (hacia !== null) {
        if (Object.values(nueva).some((lista) => lista.includes(idContenedor))) return;
        nueva[hacia] = [...(nueva[hacia] ?? []), idContenedor];
      }
      setAsignacion(nueva);
      simularDiferido(nueva);
    },
    [bloqueado, motivoRechazo, asignacion, simularDiferido]
  );

  const totalAsignados = useMemo(() => Object.values(asignacion).reduce((acc, l) => acc + l.length, 0), [asignacion]);

  const resumenReglas = useMemo(
    () =>
      reglas.length === 0
        ? "sin topes por origen"
        : reglas.map((r) => `${r.origen} ${r.cantidad_max} ${ETIQUETA_PERIODO[r.periodo]}`).join(" · "),
    [reglas]
  );

  const ejecutar = async (tarea: () => Promise<void>) => {
    setAccion(true);
    try {
      await tarea();
    } finally {
      setAccion(false);
    }
  };

  const sugerir = () =>
    ejecutar(async () => {
      const turno = turnoPlan.current;
      try {
        const sim = await sugerirPlanSemanal({
          fecha_lunes: fechaLunes,
          origen: origenFiltro || undefined,
          arribados_only: !incluirTransito,
        });
        if (turno !== turnoPlan.current) return;
        cancelarSimulacionPendiente();
        turnoSimulacion.current += 1;
        setSimulando(false);
        setSimulacion(sim);
        setErrorSimulacion(null);
        const nueva = asignacionVacia();
        DIAS_SEMANA.forEach((d) => {
          nueva[d] = (sim.asignacion_por_dia[String(d)] ?? []).map((c) => c.id_contenedor);
        });
        setAsignacion(nueva);
        if (sim.total_contenedores_asignados === 0) {
          toast.warning("No hay contenedores que cubran piezas en riesgo esta semana.");
        } else {
          toast.success(
            `Sugerencia: ${sim.total_contenedores_asignados} contenedores, priorizando piezas en riesgo y los que llegaron primero.`
          );
        }
      } catch (err) {
        toast.error(mensajeError(err, "Error al generar la sugerencia"));
      }
    });

  const persistir = async (
    enviar: (plan: PlanTraccionSemanalInput) => Promise<PlanTraccionSemanalOut> = guardarPlanSemanal
  ): Promise<PlanTraccionSemanalOut> => {
    const detalles: PlanTraccionDetalleItem[] = DIAS_SEMANA.flatMap((d) =>
      (asignacion[d] ?? []).map((id, idx) => ({
        id_contenedor: id,
        numero_contenedor: contenedoresPorId.get(id)?.numero_contenedor ?? null,
        fecha_asignada: sumarDias(fechaLunes, d - 1),
        dia_semana: d,
        orden_dia: idx + 1,
      }))
    );
    const guardado = await enviar({
      anio,
      semana,
      origen: origenFiltro.toUpperCase(),
      fecha_inicio_semana: fechaLunes,
      fecha_fin_semana: sumarDias(fechaLunes, 4),
      detalles,
    });
    setPlanGuardado(guardado);
    setPlanesSemana((planes) => [...planes.filter((p) => p.id_plan !== guardado.id_plan), guardado]);
    return guardado;
  };

  const guardarCambiosConfirmado = () =>
    ejecutar(async () => {
      try {
        await persistir(modificarPlanConfirmado);
        setEditandoConfirmado(false);
        toast.success(`Plan confirmado ${origenFiltro} semana ${semana}/${anio} modificado.`);
        cargarPool();
      } catch (err) {
        toast.error(mensajeError(err, "Error al modificar el plan confirmado"));
      }
    });

  const cancelarEdicionConfirmado = () => {
    const original = asignacionDe(planGuardado?.detalles ?? []);
    setEditandoConfirmado(false);
    setAsignacion(original);
    simular(original);
  };

  const confirmar = () =>
    ejecutar(async () => {
      try {
        const guardado = await persistir();
        const res = await confirmarPlanSemanal(guardado.id_plan);
        toast.success(res.mensaje);
        await Promise.all([cargarPlan(), cargarPool()]);
      } catch (err) {
        toast.error(mensajeError(err, "Error al confirmar el plan"));
      }
    });

  const exportar = () =>
    ejecutar(async () => {
      try {
        await exportarPlanExcel(anio, semana, origenFiltro || undefined);
        toast.success(`Plan ${origenFiltro || "de todos los orígenes"} semana ${semana}/${anio} exportado.`);
      } catch (err) {
        toast.error(mensajeError(err, "Error al exportar a Excel"));
      }
    });

  const alImportar = useCallback(() => {
    cargarPool();
    simular(asignacion);
  }, [cargarPool, simular, asignacion]);

  const alCambiarActivacion = useCallback(
    (desactivados: number[]) => {
      if (!sucio) {
        cargarPlan();
        cargarPool();
        return;
      }
      const quitar = new Set(desactivados);
      const nueva: AsignacionSemana = {};
      for (const [dia, ids] of Object.entries(asignacion)) nueva[Number(dia)] = ids.filter((id) => !quitar.has(id));
      setAsignacion(nueva);
      cargarPool();
      simular(nueva);
    },
    [sucio, asignacion, cargarPlan, cargarPool, simular]
  );

  const puedeExportar = modoTodos ? planesSemana.length > 0 : planGuardado !== null;
  const ocupado = cargando || accion;

  return (
    <div className="p-4 sm:p-6 max-w-[1680px] mx-auto space-y-6">
      <div className="flex flex-col lg:flex-row lg:items-center lg:justify-between gap-4">
        <div className="flex items-center gap-2.5">
          <div className="p-2 bg-blue-100 text-blue-700 rounded-lg">
            <Ship className="w-6 h-6" />
          </div>
          <div>
            <div className="flex flex-wrap items-center gap-2">
              <h1 className="text-2xl font-bold tracking-tight text-slate-900">Planificación de Contenedores</h1>
              {modoTodos ? (
                <Badge variant="outline" className="text-[11px] font-medium">
                  {planesSemana.length > 0
                    ? planesSemana.map((p) => `${p.origen ?? "S/O"}: ${p.estado}`).join(" · ")
                    : "Sin planes guardados"}
                </Badge>
              ) : planGuardado ? (
                <Badge
                  className={
                    planGuardado.estado === "Confirmado"
                      ? "bg-emerald-100 text-emerald-800 border-emerald-300 text-[11px]"
                      : "bg-amber-100 text-amber-800 border-amber-300 text-[11px]"
                  }
                >
                  {planGuardado.estado}
                  {esConfirmado && editandoConfirmado ? " · modificando" : ""}
                </Badge>
              ) : (
                <Badge variant="outline" className="text-[11px] font-medium">
                  Sin guardar
                </Badge>
              )}
              {sucio && (
                <Badge className="bg-orange-100 text-orange-800 border-orange-300 text-[11px]">Cambios sin guardar</Badge>
              )}
            </div>
            <p className="text-xs sm:text-sm text-slate-500">
              Tracción semanal de contenedores a planta ({resumenReglas}) y su efecto en la cobertura de cada pieza
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <Button
            variant="outline"
            size="sm"
            className="text-xs h-9 gap-1.5 border-slate-300"
            onClick={() =>
              pedirCambio(() => {
                cargarPlan();
                cargarPool();
              })
            }
            disabled={cargando}
          >
            <RefreshCw className={`w-3.5 h-3.5 ${cargando ? "animate-spin" : ""}`} />
            Actualizar
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="text-xs h-9 gap-1.5 border-emerald-200 text-emerald-700 hover:bg-emerald-50"
            onClick={exportar}
            disabled={!puedeExportar || ocupado}
            title={
              sucio
                ? "Se exporta el plan guardado: guardá los cambios antes de exportar"
                : puedeExportar
                  ? `Exportar plan semana ${semana}/${anio}`
                  : "Guardá un plan para exportarlo"
            }
          >
            <FileSpreadsheet className="w-3.5 h-3.5" />
            Exportar Excel
          </Button>
        </div>
      </div>

      <GestionContenedoresDialog
        origen={origenFiltro.toUpperCase()}
        abierto={gestionAbierta}
        onCambiarAbierto={setGestionAbierta}
        onCambio={alCambiarActivacion}
      />

      <Tabs value={pestana} onValueChange={setPestana} className="space-y-4">
        <TabsList className="bg-slate-100 p-1 border border-slate-200">
          <TabsTrigger value="plan" className="text-xs gap-1.5">
            <Calendar className="w-3.5 h-3.5" />
            Plan semanal
          </TabsTrigger>
          <TabsTrigger value="importar" className="text-xs gap-1.5">
            <Upload className="w-3.5 h-3.5" />
            Importar archivos
          </TabsTrigger>
        </TabsList>

        <TabsContent value="importar" forceMount className="data-[state=inactive]:hidden">
          <ImportacionesPanel origenes={origenes} onImportado={alImportar} />
        </TabsContent>

        <TabsContent value="plan" forceMount className="space-y-4 data-[state=inactive]:hidden">
          <Card className="shadow-xs border-slate-200">
            <CardContent className="p-3 flex flex-wrap items-center justify-between gap-3">
              <div className="flex flex-wrap items-center gap-3">
                <SelectorSemana lunes={fechaLunes} onCambio={(lunes) => pedirCambio(() => setFechaLunes(lunes))} />
                <SelectorOrigen
                  valor={origenFiltro}
                  origenes={origenes}
                  vacio="Todos los orígenes (solo lectura)"
                  prefijo="Origen "
                  className="w-60"
                  onCambio={(origen) => pedirCambio(() => setOrigenFiltro(origen))}
                />
                <div className="flex items-center gap-2">
                  <Switch id="incluir-transito" checked={incluirTransito} onCheckedChange={setIncluirTransito} />
                  <Label htmlFor="incluir-transito" className="text-xs text-slate-700 cursor-pointer">
                    Ver también los que llegan después del viernes
                  </Label>
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline" className="text-xs h-8 px-3">
                  {totalAsignados} asignados
                </Badge>
                <Button variant="outline" size="sm" className="h-8 text-xs" onClick={() => setGestionAbierta(true)}>
                  <ListChecks className="w-3.5 h-3.5" />
                  Contenedores
                </Button>
                <Button variant="outline" size="sm" className="h-8 text-xs" onClick={() => setMostrarReglas((v) => !v)}>
                  <Settings2 className="w-3.5 h-3.5" />
                  Reglas por origen
                </Button>
                <Button
                  size="sm"
                  className="h-8 text-xs bg-indigo-600 hover:bg-indigo-700"
                  onClick={sugerir}
                  disabled={bloqueado || ocupado || simulando}
                >
                  <Sparkles className="w-3.5 h-3.5" />
                  Sugerir
                </Button>
                {esConfirmado && !modoTodos ? (
                  editandoConfirmado ? (
                    <>
                      <Button variant="outline" size="sm" className="h-8 text-xs" onClick={cancelarEdicionConfirmado} disabled={ocupado}>
                        <X className="w-3.5 h-3.5" />
                        Cancelar
                      </Button>
                      <Button
                        size="sm"
                        className="h-8 text-xs bg-emerald-600 hover:bg-emerald-700"
                        onClick={guardarCambiosConfirmado}
                        disabled={ocupado || !sucio}
                        title={sucio ? "Guardar los cambios y mantener el plan confirmado" : "No hay cambios para guardar"}
                      >
                        {accion ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Save className="w-3.5 h-3.5" />}
                        Guardar cambios
                      </Button>
                    </>
                  ) : (
                    <Button
                      variant="outline"
                      size="sm"
                      className="h-8 text-xs border-amber-300 text-amber-800 hover:bg-amber-50"
                      onClick={() => setEditandoConfirmado(true)}
                      disabled={ocupado}
                      title="Cambiar los contenedores de un plan ya confirmado. Se vuelven a validar ETA, días laborables y topes."
                    >
                      <Pencil className="w-3.5 h-3.5" />
                      Modificar plan
                    </Button>
                  )
                ) : (
                  <Button
                    size="sm"
                    className="h-8 text-xs bg-emerald-600 hover:bg-emerald-700"
                    onClick={confirmar}
                    disabled={bloqueado || ocupado || totalAsignados === 0}
                    title={totalAsignados === 0 ? "Asigná al menos un contenedor para confirmar" : "Guardar y confirmar el plan. Después se puede modificar."}
                  >
                    {accion ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <CheckCircle2 className="w-3.5 h-3.5" />}
                    Confirmar plan
                  </Button>
                )}
              </div>
            </CardContent>
          </Card>

          {modoTodos && (
            <div className="px-4 py-2.5 rounded-lg bg-amber-50 border border-amber-200 text-amber-800 text-xs">
              Estás viendo todos los orígenes. Elegí un origen para armar, guardar o confirmar su plan.
            </div>
          )}

          {mostrarReglas && (
            <ReglasTraccionPanel
              reglas={reglas}
              ventanas={ventanas}
              ventanaDefault={ventanaDefault}
              origenes={origenes}
              onGuardado={(nuevasReglas, nuevasVentanas) => {
                setReglas(nuevasReglas);
                setVentanas(nuevasVentanas);
                setMostrarReglas(false);
                cargarPool();
              }}
              onCerrar={() => setMostrarReglas(false)}
            />
          )}

          <TableroSemanal
            contenedores={contenedores}
            contenedoresPorId={contenedoresPorId}
            asignacion={asignacion}
            fechaLunes={fechaLunes}
            hoy={hoy}
            bloqueado={bloqueado}
            diasNoLaborables={diasNoLaborables}
            motivoRechazo={motivoRechazo}
            onMover={mover}
          />

          <RundownContenedores fechaLunes={fechaLunes} origen={origenFiltro || undefined} simulacion={simulacion} cargando={simulando || cargandoPlan} error={errorSimulacion} />
        </TabsContent>
      </Tabs>

      <AlertDialog open={cambioPendiente !== null} onOpenChange={(abierto) => !abierto && setCambioPendiente(null)}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Hay cambios sin guardar</AlertDialogTitle>
            <AlertDialogDescription>
              El plan de {origenFiltro || "la semana"} tiene asignaciones que no guardaste. Si seguís, se pierden.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Volver</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                cambioPendiente?.();
                setCambioPendiente(null);
              }}
            >
              Descartar y seguir
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </div>
  );
}
