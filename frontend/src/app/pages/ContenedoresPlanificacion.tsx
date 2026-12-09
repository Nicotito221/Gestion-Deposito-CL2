import React, { useState, useEffect, useMemo, useCallback } from "react";
import {
  Ship,
  Upload,
  Sparkles,
  Save,
  CheckCircle2,
  AlertTriangle,
  AlertOctagon,
  ShieldCheck,
  Calendar,
  Plus,
  Trash2,
  Search,
  Package,
  FileSpreadsheet,
  RefreshCw,
  ChevronDown,
  ChevronRight,
  Layers,
  Filter,
  GripVertical,
  Settings2,
} from "lucide-react";
import { ReglasTraccionPanel } from "../components/ReglasTraccionPanel";
import {
  ContenedorItem,
  ContenedorPnConversionItem,
  MaterialRundownFilaOut,
  PlanTraccionDetalleItem,
  PlanTraccionSemanalOut,
  ReglaTraccionOrigen,
  SimulacionRundownOut,
  UsoMensualOrigen,
  confirmarPlanSemanal,
  getContenedoresDisponibles,
  getConversionesPn,
  getPlanesSemana,
  getReglasTraccion,
  guardarConversionPn,
  guardarPlanSemanal,
  importarConversion,
  importarPackingList,
  importarShipment,
  inspectExcelSheets,
  simularPlanSemanal,
  sugerirPlanSemanal,
  exportarPlanExcel,
} from "../services/contenedorService";

const DIAS_NOMBRES: Record<number, string> = {
  1: "Lunes",
  2: "Martes",
  3: "Miércoles",
  4: "Jueves",
  5: "Viernes",
};

const ORIGENES_BASE = ["TH", "JP", "ID", "IN", "CN", "VN", "US"];
const ORIGENES_EXCLUIDOS = new Set(["AR", "ZA", "BR"]);

function getMondayOfCurrentOrNextWeek(): string {
  const now = new Date();
  const day = now.getDay();
  const diff = day === 0 ? 1 : day === 1 ? 0 : 8 - day;
  const monday = new Date(now);
  monday.setDate(now.getDate() + diff);
  const yyyy = monday.getFullYear();
  const mm = String(monday.getMonth() + 1).padStart(2, "0");
  const dd = String(monday.getDate()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}`;
}

function normalizeToMonday(dateStr: string): string {
  const parts = dateStr.split("-").map(Number);
  if (parts.length !== 3) return dateStr;
  const dt = new Date(parts[0], parts[1] - 1, parts[2]);
  const day = dt.getDay();
  const diff = day === 0 ? -6 : 1 - day;
  dt.setDate(dt.getDate() + diff);
  const yyyy = dt.getFullYear();
  const mm = String(dt.getMonth() + 1).padStart(2, "0");
  const dd = String(dt.getDate()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}`;
}

function getIsoWeekAndYear(dateStr: string): { anio: number; semana: number } {
  const parts = dateStr.split("-").map(Number);
  const dt = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
  const dayNum = dt.getUTCDay() || 7;
  dt.setUTCDate(dt.getUTCDate() + 4 - dayNum);
  const yearStart = new Date(Date.UTC(dt.getUTCFullYear(), 0, 1));
  const weekNo = Math.ceil(((dt.getTime() - yearStart.getTime()) / 86400000 + 1) / 7);
  return { anio: dt.getUTCFullYear(), semana: weekNo };
}

function addDaysToDateStr(dateStr: string, days: number): string {
  const parts = dateStr.split("-").map(Number);
  const dt = new Date(parts[0], parts[1] - 1, parts[2]);
  dt.setDate(dt.getDate() + days);
  const yyyy = dt.getFullYear();
  const mm = String(dt.getMonth() + 1).padStart(2, "0");
  const dd = String(dt.getDate()).padStart(2, "0");
  return `${yyyy}-${mm}-${dd}`;
}

function formatDateDdMmYyyy(dateStr: string | null | undefined): string {
  if (!dateStr) return "";
  const clean = dateStr.split("T")[0].trim();
  const parts = clean.split("-");
  if (parts.length === 3 && parts[0].length === 4) {
    return `${parts[2]}-${parts[1]}-${parts[0]}`;
  }
  return clean;
}

export function ContenedoresPlanificacion() {
  const [activeTab, setActiveTab] = useState<"planificacion" | "ingesta">("planificacion");
  const [fechaLunes, setFechaLunes] = useState<string>(() => getMondayOfCurrentOrNextWeek());
  const [origenFiltro, setOrigenFiltro] = useState<string>("");
  const [incluirTransitoPreview, setIncluirTransitoPreview] = useState<boolean>(false);
  const [vistaRundown, setVistaRundown] = useState<"desglosada" | "compacta">("desglosada");

  const [contenedores, setContenedores] = useState<ContenedorItem[]>([]);
  const [asignacion, setAsignacion] = useState<Record<number, number[]>>({
    1: [],
    2: [],
    3: [],
    4: [],
    5: [],
  });
  const [planGuardado, setPlanGuardado] = useState<PlanTraccionSemanalOut | null>(null);
  const [planesSemana, setPlanesSemana] = useState<PlanTraccionSemanalOut[]>([]);
  const [simulacion, setSimulacion] = useState<SimulacionRundownOut | null>(null);
  const [reglasTraccion, setReglasTraccion] = useState<ReglaTraccionOrigen[]>([]);
  const [usoMensualExterno, setUsoMensualExterno] = useState<UsoMensualOrigen[]>([]);
  const [mostrarReglas, setMostrarReglas] = useState<boolean>(false);

  const [loading, setLoading] = useState<boolean>(false);
  const [actionLoading, setActionLoading] = useState<boolean>(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const [searchMaterial, setSearchMaterial] = useState<string>("");
  const [filtroCriticidad, setFiltroCriticidad] = useState<string>("TODOS");
  const [searchContenedor, setSearchContenedor] = useState<string>("");
  const [expandedContainerId, setExpandedContainerId] = useState<number | null>(null);
  const [draggedContainer, setDraggedContainer] = useState<{
    idContenedor: number;
    fromDia: number | null;
  } | null>(null);
  const [dragOverTarget, setDragOverTarget] = useState<number | "pool" | null>(null);

  const [convFile, setConvFile] = useState<File | null>(null);
  const [convOrigenSelect, setConvOrigenSelect] = useState<string>("");
  const [packingFile, setPackingFile] = useState<File | null>(null);
  const [packingOrigenSelect, setPackingOrigenSelect] = useState<string>("");
  const [shipmentFile, setShipmentFile] = useState<File | null>(null);
  const [shipmentSheets, setShipmentSheets] = useState<string[]>([]);
  const [shipmentOrigenSelect, setShipmentOrigenSelect] = useState<string>("");

  const [conversionesList, setConversionesList] = useState<ContenedorPnConversionItem[]>([]);
  const [manualPn, setManualPn] = useState<string>("");
  const [manualMat, setManualMat] = useState<string>("");
  const [manualSd, setManualSd] = useState<string>("");
  const [manualOrigen, setManualOrigen] = useState<string>("");
  const [searchConversion, setSearchConversion] = useState<string>("");

  const { anio, semana } = useMemo(() => getIsoWeekAndYear(fechaLunes), [fechaLunes]);

  const origenesDisponibles = useMemo(() => {
    const set = new Set<string>(ORIGENES_BASE);
    for (const c of contenedores) {
      if (c.origen && !ORIGENES_EXCLUIDOS.has(c.origen)) set.add(c.origen);
    }
    for (const conv of conversionesList) {
      if (conv.origen && !ORIGENES_EXCLUIDOS.has(conv.origen)) set.add(conv.origen);
    }
    for (const sh of shipmentSheets) {
      if (sh && !ORIGENES_EXCLUIDOS.has(sh)) set.add(sh);
    }
    return Array.from(set);
  }, [contenedores, conversionesList, shipmentSheets]);

  const hojasShipmentImportables = useMemo(
    () => shipmentSheets.filter((s) => !ORIGENES_EXCLUIDOS.has(s.trim().toUpperCase())),
    [shipmentSheets]
  );

  const opcionesOrigenShipment = useMemo(() => {
    if (shipmentSheets.length > 0) {
      return shipmentSheets.filter((s) => !ORIGENES_EXCLUIDOS.has(s));
    }
    return origenesDisponibles;
  }, [shipmentSheets, origenesDisponibles]);

  const cargarDatosBase = useCallback(async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const [contList, planes, reglasRes] = await Promise.all([
        getContenedoresDisponibles(!incluirTransitoPreview, origenFiltro || undefined, anio, semana),
        getPlanesSemana(anio, semana),
        getReglasTraccion(fechaLunes),
      ]);
      setContenedores(contList);
      setReglasTraccion(reglasRes.reglas);
      setUsoMensualExterno(reglasRes.uso_mensual_externo);
      setPlanesSemana(planes);

      const origenSel = origenFiltro.toUpperCase();
      const planExistente = origenSel ? planes.find((p) => p.origen === origenSel) ?? null : null;
      setPlanGuardado(planExistente);

      const detallesVista = origenSel ? planExistente?.detalles ?? [] : planes.flatMap((p) => p.detalles);
      const nuevaAsignacion: Record<number, number[]> = { 1: [], 2: [], 3: [], 4: [], 5: [] };
      for (const det of detallesVista) {
        if (nuevaAsignacion[det.dia_semana]) {
          nuevaAsignacion[det.dia_semana].push(det.id_contenedor);
        }
      }
      setAsignacion(nuevaAsignacion);

      const simResult = await simularPlanSemanal({
        fecha_lunes: fechaLunes,
        asignacion: nuevaAsignacion,
        origen: origenFiltro || undefined,
      });
      setSimulacion(simResult);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error al cargar datos de planificación");
    } finally {
      setLoading(false);
    }
  }, [anio, semana, fechaLunes, incluirTransitoPreview, origenFiltro]);

  useEffect(() => {
    cargarDatosBase();
  }, [cargarDatosBase]);

  const cargarConversiones = useCallback(async () => {
    try {
      const list = await getConversionesPn();
      setConversionesList(list);
    } catch {
      // Silencioso en carga secundaria
    }
  }, []);

  useEffect(() => {
    if (activeTab === "ingesta") {
      cargarConversiones();
    }
  }, [activeTab, cargarConversiones]);

  const ejecutarSimulacion = useCallback(
    async (asignacionActual: Record<number, number[]>) => {
      setActionLoading(true);
      setErrorMsg(null);
      try {
        const res = await simularPlanSemanal({
          fecha_lunes: fechaLunes,
          asignacion: asignacionActual,
          origen: origenFiltro || undefined,
        });
        setSimulacion(res);
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "Error al simular el plan");
      } finally {
        setActionLoading(false);
      }
    },
    [fechaLunes, origenFiltro]
  );

  const totalAsignadosSemana = useMemo(() => {
    return Object.values(asignacion).reduce((acc, list) => acc + list.length, 0);
  }, [asignacion]);

  const idsAsignadosSet = useMemo(() => {
    const s = new Set<number>();
    Object.values(asignacion).forEach((arr) => arr.forEach((id) => s.add(id)));
    return s;
  }, [asignacion]);

  const contenedoresPorId = useMemo(() => {
    const map = new Map<number, ContenedorItem>();
    for (const c of contenedores) {
      map.set(c.id_contenedor, c);
    }
    if (simulacion) {
      Object.values(simulacion.asignacion_por_dia).forEach((arr) => {
        arr.forEach((c) => map.set(c.id_contenedor, c));
      });
    }
    return map;
  }, [contenedores, simulacion]);

  const origenPorId = useMemo(() => {
    const map = new Map<number, string>();
    for (const plan of planesSemana) {
      for (const det of plan.detalles) {
        if (det.origen) map.set(det.id_contenedor, det.origen.toUpperCase());
      }
    }
    contenedoresPorId.forEach((c, id) => {
      if (c.origen) map.set(id, c.origen.toUpperCase());
    });
    return map;
  }, [planesSemana, contenedoresPorId]);

  const topesPorOrigen = useMemo(() => {
    const map = new Map<string, Partial<Record<ReglaTraccionOrigen["periodo"], number>>>();
    for (const r of reglasTraccion) {
      const actual = map.get(r.origen) || {};
      actual[r.periodo] = r.cantidad_max;
      map.set(r.origen, actual);
    }
    return map;
  }, [reglasTraccion]);

  const validarCupo = useCallback(
    (idContenedor: number, dia: number, base: Record<number, number[]>): string | null => {
      const origen = origenPorId.get(idContenedor);
      if (!origen) return null;
      const topes = topesPorOrigen.get(origen);
      if (!topes) return null;

      const mesDe = (d: number) => addDaysToDateStr(fechaLunes, d - 1).slice(0, 7);
      const mesObjetivo = mesDe(dia);
      let enDia = 0;
      let enSemana = 0;
      let enMes = 0;
      for (let d = 1; d <= 5; d++) {
        for (const id of base[d] || []) {
          if (id === idContenedor) continue;
          if (origenPorId.get(id) !== origen) continue;
          enSemana += 1;
          if (d === dia) enDia += 1;
          if (mesDe(d) === mesObjetivo) enMes += 1;
        }
      }
      const [anioMes, numMes] = mesObjetivo.split("-").map(Number);
      enMes +=
        usoMensualExterno.find((u) => u.origen === origen && u.anio === anioMes && u.mes === numMes)?.cantidad ?? 0;

      if (topes.DIARIO !== undefined && enDia >= topes.DIARIO) {
        return `${origen}: el ${DIAS_NOMBRES[dia]} ya tiene el tope diario de ${topes.DIARIO} contenedores.`;
      }
      if (topes.SEMANAL !== undefined && enSemana >= topes.SEMANAL) {
        return `${origen}: ya se alcanzó el tope semanal de ${topes.SEMANAL} contenedores.`;
      }
      if (topes.MENSUAL !== undefined && enMes >= topes.MENSUAL) {
        return `${origen}: ya se alcanzó el tope mensual de ${topes.MENSUAL} contenedores (incluye otras semanas confirmadas).`;
      }
      return null;
    },
    [origenPorId, topesPorOrigen, usoMensualExterno, fechaLunes]
  );

  const resumenReglas = useMemo(() => {
    if (reglasTraccion.length === 0) return "sin topes por origen";
    const etiqueta: Record<ReglaTraccionOrigen["periodo"], string> = {
      DIARIO: "por día",
      SEMANAL: "por semana",
      MENSUAL: "por mes",
    };
    return reglasTraccion.map((r) => `${r.origen} ${r.cantidad_max} ${etiqueta[r.periodo]}`).join(" · ");
  }, [reglasTraccion]);

  const modoTodos = !origenFiltro;
  const isConfirmado = modoTodos || planGuardado?.estado === "Confirmado";

  const handleAgregarContenedorDia = async (dia: number, idContenedor: number) => {
    if (isConfirmado) return;
    const actualDia = asignacion[dia] || [];
    if (idsAsignadosSet.has(idContenedor)) {
      return;
    }
    const motivo = validarCupo(idContenedor, dia, asignacion);
    if (motivo) {
      setErrorMsg(motivo);
      return;
    }

    const nueva = {
      ...asignacion,
      [dia]: [...actualDia, idContenedor],
    };
    setAsignacion(nueva);
    await ejecutarSimulacion(nueva);
  };

  const handleQuitarContenedorDia = async (dia: number, idContenedor: number) => {
    if (isConfirmado) return;
    const nueva = {
      ...asignacion,
      [dia]: (asignacion[dia] || []).filter((id) => id !== idContenedor),
    };
    setAsignacion(nueva);
    await ejecutarSimulacion(nueva);
  };

  const handleDragStartContenedor = (
    e: React.DragEvent,
    idContenedor: number,
    fromDia: number | null
  ) => {
    if (isConfirmado) {
      e.preventDefault();
      return;
    }
    setDraggedContainer({ idContenedor, fromDia });
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", String(idContenedor));
  };

  const handleDragEndContenedor = () => {
    setDraggedContainer(null);
    setDragOverTarget(null);
  };

  const handleDropOnDia = async (e: React.DragEvent, targetDia: number) => {
    e.preventDefault();
    setDragOverTarget(null);
    if (isConfirmado || !draggedContainer) return;

    const { idContenedor, fromDia } = draggedContainer;
    setDraggedContainer(null);

    if (fromDia === targetDia) return;

    const actualTarget = asignacion[targetDia] || [];
    if (actualTarget.includes(idContenedor)) return;

    const motivo = validarCupo(idContenedor, targetDia, asignacion);
    if (motivo) {
      setErrorMsg(motivo);
      return;
    }

    const nueva: Record<number, number[]> = { ...asignacion };
    if (fromDia !== null) {
      nueva[fromDia] = (nueva[fromDia] || []).filter((id) => id !== idContenedor);
    }
    nueva[targetDia] = [...(nueva[targetDia] || []), idContenedor];

    setAsignacion(nueva);
    await ejecutarSimulacion(nueva);
  };

  const handleDropOnPool = async (e: React.DragEvent) => {
    e.preventDefault();
    setDragOverTarget(null);
    if (isConfirmado || !draggedContainer) return;

    const { idContenedor, fromDia } = draggedContainer;
    setDraggedContainer(null);

    if (fromDia === null) return;
    await handleQuitarContenedorDia(fromDia, idContenedor);
  };

  const handleSugerenciaAutomatica = async () => {
    if (isConfirmado) return;
    setActionLoading(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const sim = await sugerirPlanSemanal({
        fecha_lunes: fechaLunes,
        origen: origenFiltro || undefined,
        arribados_only: !incluirTransitoPreview,
      });
      setSimulacion(sim);

      const nuevaAsignacion: Record<number, number[]> = { 1: [], 2: [], 3: [], 4: [], 5: [] };
      for (let d = 1; d <= 5; d++) {
        const contsDia = sim.asignacion_por_dia[String(d)] || [];
        nuevaAsignacion[d] = contsDia.map((c) => c.id_contenedor);
      }
      setAsignacion(nuevaAsignacion);
      if (sim.total_contenedores_asignados === 0 && !incluirTransitoPreview) {
        setErrorMsg(
          "No hay contenedores arribados con packing list para sugerir. Activá el Modo Preview para incluir los que están en tránsito."
        );
      } else {
        setSuccessMsg(
          `Sugerencia calculada: ${sim.total_contenedores_asignados} contenedores asignados priorizando piezas en Alerta/Crítica.`
        );
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error al generar sugerencia");
    } finally {
      setActionLoading(false);
    }
  };

  const persistirBorrador = async (): Promise<PlanTraccionSemanalOut> => {
    const detalles: PlanTraccionDetalleItem[] = [];
    for (let d = 1; d <= 5; d++) {
      const ids = asignacion[d] || [];
      const fechaDia = addDaysToDateStr(fechaLunes, d - 1);
      ids.forEach((idCont, idx) => {
        detalles.push({
          id_contenedor: idCont,
          fecha_asignada: fechaDia,
          dia_semana: d,
          orden_dia: idx + 1,
        });
      });
    }

    const guardado = await guardarPlanSemanal({
      anio,
      semana,
      origen: origenFiltro.toUpperCase(),
      fecha_inicio_semana: fechaLunes,
      fecha_fin_semana: addDaysToDateStr(fechaLunes, 4),
      detalles,
    });
    setPlanGuardado(guardado);
    return guardado;
  };

  const handleGuardarBorrador = async () => {
    if (isConfirmado) return;
    setActionLoading(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      await persistirBorrador();
      setSuccessMsg(`Plan semanal ${semana}/${anio} guardado en estado Borrador.`);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error al guardar el borrador");
    } finally {
      setActionLoading(false);
    }
  };

  const handleConfirmarPlan = async () => {
    if (!planGuardado || planGuardado.estado === "Confirmado") return;
    setActionLoading(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const guardado = await persistirBorrador();
      const res = await confirmarPlanSemanal(guardado.id_plan);
      setSuccessMsg(res.mensaje);
      await cargarDatosBase();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error al confirmar el plan");
    } finally {
      setActionLoading(false);
    }
  };

  const handleShipmentFileChange = async (file: File | null) => {
    setShipmentFile(file);
    setShipmentSheets([]);
    setShipmentOrigenSelect("");
    if (!file) return;
    if (file.name.toLowerCase().endsWith(".xlsx")) {
      try {
        const sheets = await inspectExcelSheets(file);
        setShipmentSheets(sheets);
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : "No se pudieron leer las hojas del Excel");
      }
    }
  };

  const handleUploadConversion = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!convFile) return;
    setActionLoading(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const res = await importarConversion(convFile, convOrigenSelect || undefined);
      setSuccessMsg(res.mensaje);
      setConvFile(null);
      await cargarConversiones();
      await cargarDatosBase();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error al importar conversión");
    } finally {
      setActionLoading(false);
    }
  };

  const handleExportarExcel = async () => {
    if (modoTodos ? planesSemana.length === 0 : !planGuardado) return;
    setActionLoading(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      await exportarPlanExcel(anio, semana, origenFiltro || undefined);
      setSuccessMsg(
        `Plan ${origenFiltro || "de todos los orígenes"} semana ${semana}/${anio} exportado a Excel.`
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error al exportar a Excel");
    } finally {
      setActionLoading(false);
    }
  };

  const handleUploadPacking = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!packingFile) return;
    setActionLoading(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const res = await importarPackingList(packingFile, packingOrigenSelect || undefined);
      setSuccessMsg(res.mensaje);
      setPackingFile(null);
      await cargarDatosBase();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error al importar Packing List");
    } finally {
      setActionLoading(false);
    }
  };

  const handleUploadShipment = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!shipmentFile) return;
    if (hojasShipmentImportables.length === 0 && !shipmentOrigenSelect) {
      setErrorMsg("Por favor selecciona el origen antes de importar el archivo V-T Shipment.");
      return;
    }
    setActionLoading(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const res =
        hojasShipmentImportables.length > 0
          ? await importarShipment(shipmentFile, undefined, undefined, hojasShipmentImportables)
          : await importarShipment(shipmentFile, undefined, shipmentOrigenSelect);
      setSuccessMsg(res.mensaje);
      setShipmentFile(null);
      setShipmentSheets([]);
      setShipmentOrigenSelect("");
      await cargarDatosBase();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error al importar V-T Shipment");
    } finally {
      setActionLoading(false);
    }
  };

  const handleGuardarRelacionManual = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!manualPn.trim()) return;
    setActionLoading(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      await guardarConversionPn({
        pn_factura: manualPn.trim(),
        id_material: manualMat.trim() || null,
        sd: manualSd.trim() || null,
        origen: manualOrigen.trim() || null,
        activo: true,
      });
      setSuccessMsg(`Relación para ${manualPn.trim()} guardada correctamente.`);
      setManualPn("");
      setManualMat("");
      setManualSd("");
      setManualOrigen("");
      await cargarConversiones();
      await cargarDatosBase();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Error al guardar relación manual");
    } finally {
      setActionLoading(false);
    }
  };

  const filasFiltradas = useMemo(() => {
    if (!simulacion) return [];
    const term = searchMaterial.trim().toLowerCase();
    return simulacion.filas.filter((f: MaterialRundownFilaOut) => {
      if (
        term &&
        !f.id_material.toLowerCase().includes(term) &&
        !f.nombre_material.toLowerCase().includes(term)
      ) {
        return false;
      }
      if (filtroCriticidad === "QUIEBRE") {
        return f.quiebre_inevitable || f.dias.some((d) => d.criticidad === "QUIEBRE");
      }
      if (filtroCriticidad === "ALERTA") {
        return f.dias.some((d) => d.criticidad === "ALERTA" || d.criticidad === "QUIEBRE");
      }
      if (filtroCriticidad === "CRITICA") {
        return f.dias.some((d) => d.criticidad === "CRITICA");
      }
      if (filtroCriticidad === "RESCATADAS") {
        return f.rescatada;
      }
      return true;
    });
  }, [simulacion, searchMaterial, filtroCriticidad]);

  const contenedoresDisponiblesFiltrados = useMemo(() => {
    const term = searchContenedor.trim().toLowerCase();
    return contenedores.filter((c) => {
      if (!term) return true;
      const matchCont = c.numero_contenedor.toLowerCase().includes(term);
      const matchFac = (c.numero_factura || "").toLowerCase().includes(term);
      const matchMat = c.detalles.some(
        (d) =>
          d.pn_factura.toLowerCase().includes(term) ||
          (d.id_material || "").toLowerCase().includes(term)
      );
      return matchCont || matchFac || matchMat;
    });
  }, [contenedores, searchContenedor]);

  const conversionesFiltradas = useMemo(() => {
    const term = searchConversion.trim().toLowerCase();
    if (!term) return conversionesList.slice(0, 100);
    return conversionesList
      .filter(
        (c) =>
          c.pn_factura.toLowerCase().includes(term) ||
          (c.id_material || "").toLowerCase().includes(term) ||
          (c.origen || "").toLowerCase().includes(term) ||
          (c.sd || "").toLowerCase().includes(term)
      )
      .slice(0, 100);
  }, [conversionesList, searchConversion]);

  return (
    <div className="p-4 lg:p-6 max-w-[1680px] mx-auto space-y-6">
      <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-4 bg-white p-5 rounded-xl border border-slate-200 shadow-sm">
        <div className="flex items-center gap-3.5">
          <div className="w-11 h-11 rounded-xl bg-slate-900 text-white flex items-center justify-center flex-shrink-0">
            <Ship className="w-6 h-6" />
          </div>
          <div>
            <div className="flex items-center gap-2.5">
              <h1 className="text-xl font-bold text-slate-900">Contenedores en Planificación</h1>
              {modoTodos ? (
                <span className="px-2.5 py-0.5 text-xs font-medium rounded-full bg-slate-100 text-slate-600">
                  {planesSemana.length > 0
                    ? planesSemana.map((p) => `${p.origen ?? "S/O"}: ${p.estado}`).join(" · ")
                    : "Sin planes guardados"}
                </span>
              ) : planGuardado ? (
                <span
                  className={`px-2.5 py-0.5 text-xs font-semibold rounded-full ${
                    planGuardado.estado === "Confirmado"
                      ? "bg-emerald-100 text-emerald-800 border border-emerald-300"
                      : "bg-amber-100 text-amber-800 border border-amber-300"
                  }`}
                >
                  {planGuardado.estado}
                </span>
              ) : (
                <span className="px-2.5 py-0.5 text-xs font-medium rounded-full bg-slate-100 text-slate-600">
                  Simulación activa
                </span>
              )}
            </div>
            <p className="text-xs text-slate-500 mt-0.5">
              Secuenciamiento semanal de tracción a planta ({resumenReglas}) y proyección viva de DOH
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2.5">
          <div className="flex bg-slate-100 p-1 rounded-lg border border-slate-200">
            <button
              type="button"
              onClick={() => setActiveTab("planificacion")}
              className={`px-3.5 py-1.5 rounded-md text-xs font-semibold transition-colors ${
                activeTab === "planificacion"
                  ? "bg-white text-slate-900 shadow-sm"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              Matriz &amp; Rundown
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("ingesta")}
              className={`px-3.5 py-1.5 rounded-md text-xs font-semibold transition-colors flex items-center gap-1.5 ${
                activeTab === "ingesta"
                  ? "bg-white text-slate-900 shadow-sm"
                  : "text-slate-600 hover:text-slate-900"
              }`}
            >
              <Upload className="w-3.5 h-3.5" />
              Importar Archivos &amp; Relaciones
            </button>
          </div>

          <button
            type="button"
            disabled={(modoTodos ? planesSemana.length === 0 : !planGuardado) || actionLoading || loading}
            onClick={handleExportarExcel}
            className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg border border-slate-300 bg-white text-slate-700 text-xs font-semibold hover:bg-slate-50 disabled:opacity-40 disabled:cursor-not-allowed transition-colors shadow-sm"
            title={
              planGuardado
                ? `Descargar Plan de Tracción a Excel (Semana ${semana}/${anio})`
                : "Se requiere un plan semanal guardado para exportar"
            }
          >
            <FileSpreadsheet className="w-3.5 h-3.5 text-emerald-600" />
            Exportar Excel
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="bg-rose-50 border border-rose-200 text-rose-800 px-4 py-3 rounded-xl text-xs font-medium flex items-center justify-between">
          <div className="flex items-center gap-2">
            <AlertOctagon className="w-4 h-4 text-rose-600 flex-shrink-0" />
            <span>{errorMsg}</span>
          </div>
          <button
            type="button"
            onClick={() => setErrorMsg(null)}
            className="text-rose-500 hover:text-rose-800 font-bold ml-4"
          >
            ✕
          </button>
        </div>
      )}

      {successMsg && (
        <div className="bg-emerald-50 border border-emerald-200 text-emerald-800 px-4 py-3 rounded-xl text-xs font-medium flex items-center justify-between">
          <div className="flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-emerald-600 flex-shrink-0" />
            <span>{successMsg}</span>
          </div>
          <button
            type="button"
            onClick={() => setSuccessMsg(null)}
            className="text-emerald-500 hover:text-emerald-800 font-bold ml-4"
          >
            ✕
          </button>
        </div>
      )}

      {mostrarReglas && (
        <ReglasTraccionPanel
          reglas={reglasTraccion}
          origenes={origenesDisponibles}
          onGuardado={(nuevas) => {
            setReglasTraccion(nuevas);
            setMostrarReglas(false);
            setSuccessMsg("Reglas de tracción por origen guardadas.");
          }}
          onCerrar={() => setMostrarReglas(false)}
        />
      )}

      {activeTab === "ingesta" ? (
        <div className="space-y-6">
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
            <form
              onSubmit={handleUploadConversion}
              className="bg-white p-5 rounded-xl border border-slate-200 shadow-sm flex flex-col justify-between space-y-4"
            >
              <div className="space-y-3.5">
                <div className="flex items-center gap-2.5">
                  <div className="p-2 rounded-lg bg-indigo-50 text-indigo-600">
                    <FileSpreadsheet className="w-5 h-5" />
                  </div>
                  <div>
                    <h3 className="text-sm font-bold text-slate-900">1. Wise Part Number</h3>
                    <p className="text-[11px] text-slate-500">Tabla de conversión PN Factura → 12 dígitos BOM y SD</p>
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Origen
                  </label>
                  <select
                    value={convOrigenSelect}
                    onChange={(e) => setConvOrigenSelect(e.target.value)}
                    className="w-full px-3 py-2 text-xs border border-slate-200 rounded-lg bg-white focus:outline-none focus:ring-2 focus:ring-slate-900"
                  >
                    <option value="">Seleccionar origen...</option>
                    {origenesDisponibles.map((orig) => (
                      <option key={orig} value={orig}>
                        {orig}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">Archivo CSV / Excel</label>
                  <input
                    type="file"
                    accept=".csv,.xlsx"
                    onChange={(e) => setConvFile(e.target.files?.[0] || null)}
                    className="w-full text-xs text-slate-600 file:mr-3 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:text-xs file:font-semibold file:bg-slate-100 file:text-slate-800 hover:file:bg-slate-200"
                  />
                </div>
              </div>

              <button
                type="submit"
                disabled={!convFile || actionLoading}
                className="w-full py-2 px-4 rounded-lg bg-slate-900 text-white text-xs font-semibold hover:bg-slate-800 disabled:opacity-50 transition-colors"
              >
                Importar Tabla de Conversión
              </button>
            </form>

            <form
              onSubmit={handleUploadPacking}
              className="bg-white p-5 rounded-xl border border-slate-200 shadow-sm flex flex-col justify-between space-y-4"
            >
              <div className="space-y-3.5">
                <div className="flex items-center gap-2.5">
                  <div className="p-2 rounded-lg bg-amber-50 text-amber-600">
                    <Package className="w-5 h-5" />
                  </div>
                  <div>
                    <h3 className="text-sm font-bold text-slate-900">2. Contenedores Factura / Inbound Plan</h3>
                    <p className="text-[11px] text-slate-500">IMPORT INBOUND PLAN DATA o Matriz de Contenedores × PN</p>
                  </div>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Origen (opcional si viene en el archivo)
                  </label>
                  <select
                    value={packingOrigenSelect}
                    onChange={(e) => setPackingOrigenSelect(e.target.value)}
                    className="w-full px-3 py-2 text-xs border border-slate-200 rounded-lg bg-white focus:outline-none focus:ring-2 focus:ring-slate-900"
                  >
                    <option value="">Detectar automáticamente o seleccionar...</option>
                    {origenesDisponibles.map((orig) => (
                      <option key={orig} value={orig}>
                        {orig}
                      </option>
                    ))}
                  </select>
                </div>

                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">Archivo CSV / Excel</label>
                  <input
                    type="file"
                    accept=".csv,.xlsx"
                    onChange={(e) => setPackingFile(e.target.files?.[0] || null)}
                    className="w-full text-xs text-slate-600 file:mr-3 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:text-xs file:font-semibold file:bg-slate-100 file:text-slate-800 hover:file:bg-slate-200"
                  />
                </div>
              </div>

              <button
                type="submit"
                disabled={!packingFile || actionLoading}
                className="w-full py-2 px-4 rounded-lg bg-slate-900 text-white text-xs font-semibold hover:bg-slate-800 disabled:opacity-50 transition-colors"
              >
                Importar Contenido de Contenedores
              </button>
            </form>

            <form
              onSubmit={handleUploadShipment}
              className="bg-white p-5 rounded-xl border border-slate-200 shadow-sm flex flex-col justify-between space-y-4"
            >
              <div className="space-y-3.5">
                <div className="flex items-center gap-2.5">
                  <div className="p-2 rounded-lg bg-emerald-50 text-emerald-600">
                    <Ship className="w-5 h-5" />
                  </div>
                  <div>
                    <h3 className="text-sm font-bold text-slate-900">3. V-T Shipment</h3>
                    <p className="text-[11px] text-slate-500">Disponibilidad (ARRIVED), ETA BSAS y Facturas</p>
                  </div>
                </div>

                {hojasShipmentImportables.length > 0 ? (
                  <div className="text-[11px] text-slate-600 bg-emerald-50/60 border border-emerald-100 rounded-lg px-3 py-2">
                    Se importarán todas las hojas, cada una como su origen:{" "}
                    <span className="font-semibold text-slate-900">{hojasShipmentImportables.join(", ")}</span>
                  </div>
                ) : shipmentFile && !/\.xlsx?$/i.test(shipmentFile.name) ? (
                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">
                    Origen
                  </label>
                  <select
                    value={shipmentOrigenSelect}
                    onChange={(e) => setShipmentOrigenSelect(e.target.value)}
                    className="w-full px-3 py-2 text-xs border border-slate-200 rounded-lg bg-white focus:outline-none focus:ring-2 focus:ring-slate-900"
                  >
                    <option value="">Seleccionar origen...</option>
                    {opcionesOrigenShipment.map((orig) => (
                      <option key={orig} value={orig}>
                        {orig}
                      </option>
                    ))}
                  </select>
                </div>
                ) : null}

                <div>
                  <label className="block text-xs font-semibold text-slate-700 mb-1">Archivo CSV / Excel</label>
                  <input
                    type="file"
                    accept=".csv,.xlsx"
                    onChange={(e) => handleShipmentFileChange(e.target.files?.[0] || null)}
                    className="w-full text-xs text-slate-600 file:mr-3 file:py-1.5 file:px-3 file:rounded-lg file:border-0 file:text-xs file:font-semibold file:bg-slate-100 file:text-slate-800 hover:file:bg-slate-200"
                  />
                </div>
              </div>

              <button
                type="submit"
                disabled={!shipmentFile || (hojasShipmentImportables.length === 0 && !shipmentOrigenSelect) || actionLoading}
                className="w-full py-2 px-4 rounded-lg bg-slate-900 text-white text-xs font-semibold hover:bg-slate-800 disabled:opacity-50 transition-colors"
              >
                Importar Estado Shipment
              </button>
            </form>
          </div>

          <div className="bg-white p-5 rounded-xl border border-slate-200 shadow-sm space-y-4">
            <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-2">
              <div>
                <h3 className="text-sm font-bold text-slate-900">
                  Asignación Manual de Relaciones y Origen (PN Factura ↔ Material BOM)
                </h3>
                <p className="text-xs text-slate-500">
                  Agrega o actualiza manualmente el código BOM de 12 dígitos, SD y el origen de cualquier Part Number
                </p>
              </div>
              <div className="relative w-full md:w-64">
                <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
                <input
                  type="text"
                  placeholder="Buscar PN, BOM u origen..."
                  value={searchConversion}
                  onChange={(e) => setSearchConversion(e.target.value)}
                  className="w-full pl-8 pr-3 py-1.5 text-xs border border-slate-200 rounded-lg focus:outline-none focus:ring-2 focus:ring-slate-900"
                />
              </div>
            </div>

            <form
              onSubmit={handleGuardarRelacionManual}
              className="grid grid-cols-1 sm:grid-cols-5 gap-3 bg-slate-50 p-3.5 rounded-lg border border-slate-200"
            >
              <input
                type="text"
                required
                placeholder="PN en Factura *"
                value={manualPn}
                onChange={(e) => setManualPn(e.target.value)}
                className="px-3 py-1.5 text-xs bg-white border border-slate-200 rounded-lg"
              />
              <input
                type="text"
                placeholder="Material BOM (12 dígitos)"
                value={manualMat}
                onChange={(e) => setManualMat(e.target.value)}
                className="px-3 py-1.5 text-xs bg-white border border-slate-200 rounded-lg"
              />
              <input
                type="text"
                placeholder="SD Asociado"
                value={manualSd}
                onChange={(e) => setManualSd(e.target.value)}
                className="px-3 py-1.5 text-xs bg-white border border-slate-200 rounded-lg"
              />
              <select
                value={manualOrigen}
                onChange={(e) => setManualOrigen(e.target.value)}
                className="px-3 py-1.5 text-xs bg-white border border-slate-200 rounded-lg"
              >
                <option value="">Seleccionar origen...</option>
                {origenesDisponibles.map((orig) => (
                  <option key={orig} value={orig}>
                    {orig}
                  </option>
                ))}
              </select>
              <button
                type="submit"
                disabled={actionLoading || !manualPn.trim()}
                className="px-4 py-1.5 bg-slate-900 text-white text-xs font-semibold rounded-lg hover:bg-slate-800 disabled:opacity-50"
              >
                Guardar Relación
              </button>
            </form>

            <div className="overflow-x-auto max-h-72 border border-slate-200 rounded-lg">
              <table className="w-full text-left border-collapse text-xs">
                <thead className="bg-slate-100 text-slate-600 sticky top-0">
                  <tr>
                    <th className="py-2 px-3 font-semibold">PN Factura</th>
                    <th className="py-2 px-3 font-semibold">Material BOM (12 dígitos)</th>
                    <th className="py-2 px-3 font-semibold">SD</th>
                    <th className="py-2 px-3 font-semibold">Origen</th>
                    <th className="py-2 px-3 font-semibold text-right">Acción</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {conversionesFiltradas.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="py-6 text-center text-slate-400">
                        Sin conversiones cargadas
                      </td>
                    </tr>
                  ) : (
                    conversionesFiltradas.map((c) => (
                      <tr key={c.id_conversion} className="hover:bg-slate-50">
                        <td className="py-2 px-3 font-mono font-medium text-slate-900">{c.pn_factura}</td>
                        <td className="py-2 px-3 font-mono text-slate-700">{c.id_material || "—"}</td>
                        <td className="py-2 px-3 text-slate-600">{c.sd || "—"}</td>
                        <td className="py-2 px-3">
                          {c.origen ? (
                            <span className="px-2 py-0.5 bg-slate-200 text-slate-800 rounded text-[10px] font-bold">
                              {c.origen}
                            </span>
                          ) : (
                            <span className="text-slate-400 italic">Sin asignar</span>
                          )}
                        </td>
                        <td className="py-2 px-3 text-right">
                          <button
                            type="button"
                            onClick={() => {
                              setManualPn(c.pn_factura);
                              setManualMat(c.id_material || "");
                              setManualSd(c.sd || "");
                              setManualOrigen(c.origen || "");
                            }}
                            className="text-indigo-600 hover:underline font-medium"
                          >
                            Editar
                          </button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      ) : (
        <>
          <div className="bg-white p-4 rounded-xl border border-slate-200 shadow-sm flex flex-wrap items-center justify-between gap-4">
            <div className="flex flex-wrap items-center gap-3">
              <div className="flex items-center gap-2">
                <Calendar className="w-4 h-4 text-slate-500" />
                <label className="text-xs font-semibold text-slate-700">Semana (Lunes):</label>
                <div className="flex items-center bg-slate-50 border border-slate-200 rounded-lg p-0.5">
                  <button
                    type="button"
                    onClick={() => setFechaLunes(addDaysToDateStr(fechaLunes, -7))}
                    className="px-2 py-1 text-xs font-bold text-slate-600 hover:text-slate-900 hover:bg-slate-200/60 rounded-md transition-colors"
                    title="Semana anterior"
                  >
                    ◀
                  </button>
                  <label className="relative px-2.5 py-1 text-xs font-mono font-bold text-slate-800 cursor-pointer hover:bg-white rounded-md transition-colors flex items-center gap-1.5">
                    <span>
                      {formatDateDdMmYyyy(fechaLunes)} al {formatDateDdMmYyyy(addDaysToDateStr(fechaLunes, 4))}
                    </span>
                    <input
                      type="date"
                      value={fechaLunes}
                      onChange={(e) => {
                        if (e.target.value) {
                          setFechaLunes(normalizeToMonday(e.target.value));
                        }
                      }}
                      className="absolute inset-0 opacity-0 cursor-pointer w-full h-full"
                    />
                  </label>
                  <button
                    type="button"
                    onClick={() => setFechaLunes(addDaysToDateStr(fechaLunes, 7))}
                    className="px-2 py-1 text-xs font-bold text-slate-600 hover:text-slate-900 hover:bg-slate-200/60 rounded-md transition-colors"
                    title="Semana siguiente"
                  >
                    ▶
                  </button>
                </div>
                <span className="text-xs font-bold text-slate-600 bg-slate-100 px-2.5 py-1 rounded-md">
                  Sem. {semana} / {anio}
                </span>
              </div>

              <div className="flex items-center gap-2">
                <Filter className="w-4 h-4 text-slate-500" />
                <label className="text-xs font-semibold text-slate-700">Origen:</label>
                <select
                  value={origenFiltro}
                  onChange={(e) => setOrigenFiltro(e.target.value)}
                  className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-lg bg-white font-medium"
                >
                  <option value="">Seleccionar origen (Todos)...</option>
                  {origenesDisponibles.map((orig) => (
                    <option key={orig} value={orig}>
                      {orig}
                    </option>
                  ))}
                </select>
              </div>

              <label className="flex items-center gap-2 text-xs font-medium text-slate-700 cursor-pointer select-none bg-slate-50 px-3 py-1.5 rounded-lg border border-slate-200">
                <input
                  type="checkbox"
                  checked={incluirTransitoPreview}
                  onChange={(e) => setIncluirTransitoPreview(e.target.checked)}
                  className="rounded border-slate-300"
                />
                <span>Modo Preview (incluir no arribados)</span>
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <div className="px-3 py-1.5 rounded-lg bg-slate-100 text-slate-800 text-xs font-bold">
                {origenFiltro ? `Asignados ${origenFiltro}: ${totalAsignadosSemana}` : `Asignados (todos): ${totalAsignadosSemana}`}
              </div>

              {modoTodos && (
                <div className="px-3 py-1.5 rounded-lg bg-amber-50 border border-amber-200 text-amber-800 text-xs font-medium">
                  Vista de todos los orígenes (solo lectura). Elegí un origen para armar, guardar o confirmar su plan.
                </div>
              )}

              <button
                type="button"
                onClick={() => setMostrarReglas((v) => !v)}
                className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg border border-slate-300 bg-white text-slate-700 text-xs font-semibold hover:bg-slate-50 transition-colors"
              >
                <Settings2 className="w-3.5 h-3.5" />
                Reglas por origen
              </button>

              <button
                type="button"
                disabled={isConfirmado || actionLoading || loading}
                onClick={handleSugerenciaAutomatica}
                className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-indigo-600 text-white text-xs font-semibold hover:bg-indigo-700 disabled:opacity-50 transition-colors"
              >
                <Sparkles className="w-3.5 h-3.5" />
                Sugerir Asignación (Auto)
              </button>

              <button
                type="button"
                disabled={isConfirmado || actionLoading || loading}
                onClick={handleGuardarBorrador}
                className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-slate-900 text-white text-xs font-semibold hover:bg-slate-800 disabled:opacity-50 transition-colors"
              >
                <Save className="w-3.5 h-3.5" />
                Guardar Borrador
              </button>

              {planGuardado && planGuardado.estado === "Borrador" && (
                <button
                  type="button"
                  disabled={actionLoading || loading}
                  onClick={handleConfirmarPlan}
                  className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-lg bg-emerald-600 text-white text-xs font-semibold hover:bg-emerald-700 disabled:opacity-50 transition-colors"
                >
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  Confirmar Plan
                </button>
              )}

              <button
                type="button"
                onClick={cargarDatosBase}
                disabled={loading}
                className="p-1.5 rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-100"
                title="Recargar datos"
              >
                <RefreshCw className={`w-4 h-4 ${loading ? "animate-spin" : ""}`} />
              </button>
            </div>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-5">
            <div
              onDragOver={(e) => {
                if (!isConfirmado && draggedContainer && draggedContainer.fromDia !== null) {
                  e.preventDefault();
                  setDragOverTarget("pool");
                }
              }}
              onDragLeave={() => {
                if (dragOverTarget === "pool") setDragOverTarget(null);
              }}
              onDrop={handleDropOnPool}
              className={`lg:col-span-4 bg-white rounded-xl border shadow-sm flex flex-col max-h-[380px] transition-colors ${
                dragOverTarget === "pool"
                  ? "border-rose-400 bg-rose-50/30 ring-2 ring-rose-200"
                  : "border-slate-200"
              }`}
            >
              <div className="p-3.5 border-b border-slate-200 flex items-center justify-between gap-2">
                <div>
                  <h2 className="text-xs font-bold uppercase tracking-wider text-slate-700">
                    Contenedores Elegibles ({contenedoresDisponiblesFiltrados.length})
                  </h2>
                  <p className="text-[11px] text-slate-500">
                    Arrastra hacia los días de la semana para asignar
                  </p>
                </div>
                <div className="relative w-40">
                  <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                  <input
                    type="text"
                    placeholder="Filtrar..."
                    value={searchContenedor}
                    onChange={(e) => setSearchContenedor(e.target.value)}
                    className="w-full pl-8 pr-2.5 py-1 text-xs border border-slate-200 rounded-md focus:outline-none"
                  />
                </div>
              </div>

              <div className="flex-1 overflow-y-auto p-3 space-y-2">
                {contenedoresDisponiblesFiltrados.length === 0 ? (
                  <div className="py-12 text-center text-xs text-slate-400">
                    No hay contenedores disponibles con los filtros actuales.
                  </div>
                ) : (
                  contenedoresDisponiblesFiltrados.map((cont) => {
                    const yaAsignado = idsAsignadosSet.has(cont.id_contenedor);
                    const isExpanded = expandedContainerId === cont.id_contenedor;
                    const canDrag = !yaAsignado && !isConfirmado;
                    return (
                      <div
                        key={cont.id_contenedor}
                        draggable={canDrag}
                        onDragStart={(e) =>
                          handleDragStartContenedor(e, cont.id_contenedor, null)
                        }
                        onDragEnd={handleDragEndContenedor}
                        className={`rounded-lg border p-2.5 text-xs transition-all ${
                          yaAsignado
                            ? "bg-slate-50 border-slate-200 opacity-50"
                            : canDrag
                            ? "bg-white border-slate-200 hover:border-indigo-300 hover:shadow-sm cursor-grab active:cursor-grabbing"
                            : "bg-white border-slate-200"
                        }`}
                      >
                        <div className="flex items-center justify-between">
                          <div className="flex items-center gap-1.5 min-w-0">
                            {canDrag && (
                              <GripVertical className="w-3.5 h-3.5 text-slate-400 flex-shrink-0" />
                            )}
                            <button
                              type="button"
                              onClick={() =>
                                setExpandedContainerId(isExpanded ? null : cont.id_contenedor)
                              }
                              className="text-slate-400 hover:text-slate-700"
                            >
                              {isExpanded ? (
                                <ChevronDown className="w-3.5 h-3.5" />
                              ) : (
                                <ChevronRight className="w-3.5 h-3.5" />
                              )}
                            </button>
                            <span className="font-mono font-bold text-slate-900 truncate">
                              {cont.numero_contenedor}
                            </span>
                            {cont.origen && (
                              <span className="px-1.5 py-0.2 bg-slate-200 text-slate-800 rounded text-[10px] font-bold">
                                {cont.origen}
                              </span>
                            )}
                            <span
                              className={`px-1.5 py-0.2 rounded text-[10px] font-semibold ${
                                cont.arribada
                                  ? "bg-emerald-50 text-emerald-700 border border-emerald-200"
                                  : "bg-amber-50 text-amber-700 border border-amber-200"
                              }`}
                            >
                              {cont.arribada ? "ARRIVED" : "EN TRÁNSITO"}
                            </span>
                          </div>
                          <span className="text-[11px] font-semibold text-indigo-700 bg-indigo-50 px-2 py-0.5 rounded">
                            {cont.detalles.length} piezas
                          </span>
                        </div>

                        <div className="flex items-center justify-between mt-1.5 pl-5 text-[11px] text-slate-500">
                          <span>Factura: {cont.numero_factura || "Pendiente V-T"}</span>
                          {cont.fecha_arribo_pais && (
                            <span className="font-mono">ETA: {formatDateDdMmYyyy(cont.fecha_arribo_pais)}</span>
                          )}
                        </div>

                        {isExpanded && (
                          <div className="mt-2 pt-2 border-t border-slate-100 pl-5 space-y-1 max-h-40 overflow-y-auto">
                            {cont.detalles.length === 0 ? (
                              <p className="text-[11px] text-slate-400 italic">Sin packing list asociado</p>
                            ) : (
                              cont.detalles.map((d) => (
                                <div
                                  key={d.id_detalle}
                                  className="flex items-center justify-between text-[11px]"
                                >
                                  <span className="font-mono text-slate-700">
                                    {d.id_material || d.pn_factura}
                                  </span>
                                  <span className="font-semibold text-slate-900">
                                    {Number(d.cantidad).toLocaleString("es-AR", { maximumFractionDigits: 2 })} u.
                                  </span>
                                </div>
                              ))
                            )}
                          </div>
                        )}
                      </div>
                    );
                  })
                )}
              </div>
            </div>

            <div className="lg:col-span-8 grid grid-cols-1 sm:grid-cols-5 gap-3">
              {[1, 2, 3, 4, 5].map((dia) => {
                const fechaDia = addDaysToDateStr(fechaLunes, dia - 1);
                const idsDia = asignacion[dia] || [];
                const opcionesDisponibles = contenedores.filter(
                  (c) => !idsAsignadosSet.has(c.id_contenedor) && validarCupo(c.id_contenedor, dia, asignacion) === null
                );
                const isDragOverThisDay = dragOverTarget === dia;

                return (
                  <div
                    key={dia}
                    onDragOver={(e) => {
                      if (!isConfirmado && draggedContainer) {
                        e.preventDefault();
                        setDragOverTarget(dia);
                      }
                    }}
                    onDragLeave={() => {
                      if (dragOverTarget === dia) setDragOverTarget(null);
                    }}
                    onDrop={(e) => handleDropOnDia(e, dia)}
                    className={`rounded-xl border shadow-sm flex flex-col justify-between p-3 transition-all ${
                      isDragOverThisDay
                        ? "border-indigo-500 bg-indigo-50/40 ring-2 ring-indigo-200"
                        : "bg-white border-slate-200"
                    }`}
                  >
                    <div>
                      <div className="flex items-center justify-between border-b border-slate-100 pb-2 mb-2.5">
                        <div>
                          <p className="text-xs font-bold text-slate-900">{DIAS_NOMBRES[dia]}</p>
                          <p className="text-[11px] font-mono text-slate-500">{formatDateDdMmYyyy(fechaDia)}</p>
                        </div>
                        <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-100 text-slate-700">
                          {idsDia.length} cont.
                        </span>
                      </div>

                      <div className="space-y-2 min-h-[165px]">
                        {idsDia.length === 0 ? (
                          <div
                            className={`h-32 border border-dashed rounded-lg flex items-center justify-center text-[11px] text-center px-2 transition-colors ${
                              isDragOverThisDay
                                ? "border-indigo-400 bg-indigo-50/60 text-indigo-700 font-semibold"
                                : "border-slate-200 text-slate-400"
                            }`}
                          >
                            {isDragOverThisDay
                              ? "Soltar contenedor aquí"
                              : "Arrastra un contenedor aquí"}
                          </div>
                        ) : (
                          idsDia.map((idCont, idx) => {
                            const cObj = contenedoresPorId.get(idCont);
                            return (
                              <div
                                key={idCont}
                                draggable={!isConfirmado}
                                onDragStart={(e) =>
                                  handleDragStartContenedor(e, idCont, dia)
                                }
                                onDragEnd={handleDragEndContenedor}
                                className={`p-2.5 rounded-lg bg-slate-900 text-white text-xs space-y-1 shadow-sm ${
                                  !isConfirmado
                                    ? "cursor-grab active:cursor-grabbing hover:bg-slate-800"
                                    : ""
                                }`}
                              >
                                <div className="flex items-center justify-between">
                                  <div className="flex items-center gap-1">
                                    {!isConfirmado && (
                                      <GripVertical className="w-3 h-3 text-slate-400" />
                                    )}
                                    <span className="text-[10px] font-bold text-slate-400">
                                      Cupo #{idx + 1}
                                    </span>
                                  </div>
                                  {!isConfirmado && (
                                    <button
                                      type="button"
                                      onClick={() => handleQuitarContenedorDia(dia, idCont)}
                                      className="text-slate-400 hover:text-rose-400 transition-colors"
                                      title="Quitar contenedor"
                                    >
                                      <Trash2 className="w-3.5 h-3.5" />
                                    </button>
                                  )}
                                </div>
                                <div className="flex items-center justify-between gap-1">
                                  <p className="font-mono font-bold truncate">
                                    {cObj ? cObj.numero_contenedor : `ID #${idCont}`}
                                  </p>
                                  {cObj?.origen && (
                                    <span className="px-1.5 py-0.2 bg-slate-700 text-slate-200 rounded text-[9px] font-bold">
                                      {cObj.origen}
                                    </span>
                                  )}
                                </div>
                                <div className="flex items-center justify-between text-[10px] text-slate-300">
                                  <span className="truncate">
                                    {cObj?.numero_factura || "Packing List"}
                                  </span>
                                  <span>{cObj ? `${cObj.detalles.length} pzs` : ""}</span>
                                </div>
                              </div>
                            );
                          })
                        )}
                      </div>
                    </div>

                    {!isConfirmado && opcionesDisponibles.length > 0 && (
                      <div className="mt-3 pt-2 border-t border-slate-100">
                        <div className="relative">
                          <Plus className="w-3.5 h-3.5 text-slate-500 absolute left-2 top-1/2 -translate-y-1/2 pointer-events-none" />
                          <select
                            value=""
                            onChange={(e) => {
                              const val = Number(e.target.value);
                              if (val) handleAgregarContenedorDia(dia, val);
                            }}
                            className="w-full pl-6 pr-2 py-1.5 text-[11px] font-medium bg-slate-50 border border-slate-200 rounded-lg text-slate-700 hover:bg-slate-100 focus:outline-none cursor-pointer"
                          >
                            <option value="">Asignar contenedor...</option>
                            {opcionesDisponibles.map((op) => (
                              <option key={op.id_contenedor} value={op.id_contenedor}>
                                {op.numero_contenedor} ({op.detalles.length} pzs)
                              </option>
                            ))}
                          </select>
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>

          {simulacion && (
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
              <div className="bg-white p-3.5 rounded-xl border border-rose-200 flex items-center justify-between">
                <div>
                  <p className="text-[11px] font-semibold text-rose-700 uppercase">
                    Quiebre Inevitable (DOH ≤ 0)
                  </p>
                  <p className="text-2xl font-extrabold text-rose-900 mt-0.5">
                    {simulacion.resumen.quiebre_count}
                  </p>
                </div>
                <div className="w-10 h-10 rounded-lg bg-rose-100 text-rose-700 flex items-center justify-center">
                  <AlertOctagon className="w-5 h-5" />
                </div>
              </div>

              <div className="bg-white p-3.5 rounded-xl border border-red-200 flex items-center justify-between">
                <div>
                  <p className="text-[11px] font-semibold text-red-600 uppercase">
                    En Alerta (DOH ≤ 2 d)
                  </p>
                  <p className="text-2xl font-extrabold text-red-700 mt-0.5">
                    {simulacion.resumen.alerta_count}
                  </p>
                </div>
                <div className="w-10 h-10 rounded-lg bg-red-50 text-red-600 flex items-center justify-center">
                  <AlertTriangle className="w-5 h-5" />
                </div>
              </div>

              <div className="bg-white p-3.5 rounded-xl border border-amber-200 flex items-center justify-between">
                <div>
                  <p className="text-[11px] font-semibold text-amber-700 uppercase">
                    Críticas (2 &lt; DOH ≤ 4 d)
                  </p>
                  <p className="text-2xl font-extrabold text-amber-800 mt-0.5">
                    {simulacion.resumen.critica_count}
                  </p>
                </div>
                <div className="w-10 h-10 rounded-lg bg-amber-50 text-amber-600 flex items-center justify-center">
                  <Layers className="w-5 h-5" />
                </div>
              </div>

              <div className="bg-white p-3.5 rounded-xl border border-emerald-200 flex items-center justify-between">
                <div>
                  <p className="text-[11px] font-semibold text-emerald-700 uppercase">
                    Cobertura Segura (DOH &gt; 4 d)
                  </p>
                  <p className="text-2xl font-extrabold text-emerald-800 mt-0.5">
                    {simulacion.resumen.segura_count}
                  </p>
                </div>
                <div className="w-10 h-10 rounded-lg bg-emerald-50 text-emerald-600 flex items-center justify-center">
                  <ShieldCheck className="w-5 h-5" />
                </div>
              </div>
            </div>
          )}

          <div className="bg-white rounded-xl border border-slate-200 shadow-sm overflow-hidden">
            <div className="p-4 border-b border-slate-200 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-3">
              <div>
                <h2 className="text-sm font-bold text-slate-900">
                  Rundown Proyectado de Piezas en Contenedores
                </h2>
                <p className="text-xs text-slate-500">
                  Ordenado por prioridad de riesgo (menor DOH primero) · Efectividad inmediata al día de arribo
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2.5">
                <div className="flex bg-slate-100 p-0.5 rounded-lg border border-slate-200">
                  <button
                    type="button"
                    onClick={() => setVistaRundown("desglosada")}
                    className={`px-2.5 py-1 rounded-md text-xs font-semibold transition-colors ${
                      vistaRundown === "desglosada"
                        ? "bg-white text-slate-900 shadow-sm"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    Vista Desglosada (Rundown)
                  </button>
                  <button
                    type="button"
                    onClick={() => setVistaRundown("compacta")}
                    className={`px-2.5 py-1 rounded-md text-xs font-semibold transition-colors ${
                      vistaRundown === "compacta"
                        ? "bg-white text-slate-900 shadow-sm"
                        : "text-slate-600 hover:text-slate-900"
                    }`}
                  >
                    Vista Resumen
                  </button>
                </div>

                <div className="relative w-56">
                  <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                  <input
                    type="text"
                    placeholder="Buscar código o descripción..."
                    value={searchMaterial}
                    onChange={(e) => setSearchMaterial(e.target.value)}
                    className="w-full pl-8 pr-3 py-1.5 text-xs border border-slate-200 rounded-lg focus:outline-none"
                  />
                </div>

                <select
                  value={origenFiltro}
                  onChange={(e) => setOrigenFiltro(e.target.value)}
                  className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-lg bg-white font-medium"
                >
                  <option value="">Origen: Todos</option>
                  {origenesDisponibles.map((orig) => (
                    <option key={orig} value={orig}>
                      Origen: {orig}
                    </option>
                  ))}
                </select>

                <select
                  value={filtroCriticidad}
                  onChange={(e) => setFiltroCriticidad(e.target.value)}
                  className="px-2.5 py-1.5 text-xs border border-slate-200 rounded-lg bg-white font-medium"
                >
                  <option value="TODOS">Todas las piezas ({simulacion?.filas.length || 0})</option>
                  <option value="QUIEBRE">Con Quiebre (DOH ≤ 0)</option>
                  <option value="ALERTA">En Alerta (DOH ≤ 2)</option>
                  <option value="CRITICA">Críticas (2 &lt; DOH ≤ 4)</option>
                  <option value="RESCATADAS">Piezas Rescatadas por Contenedor</option>
                </select>
              </div>
            </div>

            <div className="overflow-x-auto max-h-[680px]">
              <table className="w-full text-left border-collapse text-xs">
                <thead className="bg-slate-900 text-white sticky top-0 z-20">
                  <tr>
                    <th className="py-3 px-4 font-semibold border-r border-slate-700 min-w-[250px] sticky left-0 bg-slate-900 z-30">
                      Pieza / Material BOM
                    </th>
                    <th className="py-3 px-3 font-semibold text-right border-r border-slate-700 min-w-[110px]">
                      <div>Stock Inicial</div>
                      <div className="text-[10px] font-normal text-slate-400">Cons. Diario</div>
                    </th>
                    {vistaRundown === "desglosada" && (
                      <th className="py-3 px-3 font-semibold border-r border-slate-700 min-w-[115px] text-slate-300">
                        Concepto
                      </th>
                    )}
                    {[1, 2, 3, 4, 5].map((dia) => {
                      const fDia = addDaysToDateStr(fechaLunes, dia - 1);
                      const cantConts = (asignacion[dia] || []).length;
                      return (
                        <th
                          key={dia}
                          className="py-3 px-4 text-center border-r border-slate-700 min-w-[165px]"
                        >
                          <div className="flex flex-col items-center justify-center font-bold text-sm">
                            <span>{DIAS_NOMBRES[dia]}</span>
                            <span className="text-slate-300 font-mono font-normal text-[11px] mt-0.5">
                              {formatDateDdMmYyyy(fDia)}
                            </span>
                          </div>
                          {cantConts > 0 && (
                            <div className="mt-1">
                              <span className="px-2 py-0.5 rounded-full bg-indigo-500/30 text-indigo-200 text-[10px] font-semibold">
                                {cantConts} cont. asignado{cantConts > 1 ? "s" : ""}
                              </span>
                            </div>
                          )}
                        </th>
                      );
                    })}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200">
                  {filasFiltradas.length === 0 ? (
                    <tr>
                      <td
                        colSpan={vistaRundown === "desglosada" ? 8 : 7}
                        className="py-14 text-center text-slate-400"
                      >
                        No hay piezas para mostrar con los filtros seleccionados.
                      </td>
                    </tr>
                  ) : (
                    filasFiltradas.map((fila) => {
                      if (vistaRundown === "desglosada") {
                        return (
                          <React.Fragment key={fila.id_material}>
                            <tr className="bg-white hover:bg-slate-50/70">
                              <td
                                rowSpan={5}
                                className="py-3 px-4 border-r border-b border-slate-300 align-top sticky left-0 bg-white z-10"
                              >
                                <div className="flex flex-wrap items-center gap-1.5">
                                  <span className="font-mono font-bold text-sm text-slate-900">
                                    {fila.id_material}
                                  </span>
                                  {fila.origen && (
                                    <span className="px-1.5 py-0.5 bg-slate-200 text-slate-800 rounded text-[10px] font-bold">
                                      {fila.origen}
                                    </span>
                                  )}
                                  {fila.rescatada && (
                                    <span className="px-2 py-0.5 bg-indigo-100 text-indigo-800 rounded-md text-[10px] font-bold">
                                      RESCATADA
                                    </span>
                                  )}
                                  {fila.quiebre_inevitable && (
                                    <span className="px-2 py-0.5 bg-rose-100 text-rose-800 rounded-md text-[10px] font-bold">
                                      QUIEBRE
                                    </span>
                                  )}
                                </div>
                                <p className="text-xs text-slate-600 mt-1 leading-snug">
                                  {fila.nombre_material}
                                </p>
                              </td>

                              <td
                                rowSpan={5}
                                className="py-3 px-3 text-right border-r border-b border-slate-300 align-top bg-slate-50/50"
                              >
                                <div className="font-mono font-bold text-sm text-slate-900">
                                  {Math.round(Number(fila.stock_actual)).toLocaleString("es-AR")}
                                </div>
                                <div className="text-[11px] font-mono text-slate-500 mt-1">
                                  {Number(fila.consumo_diario_promedio).toLocaleString("es-AR", { maximumFractionDigits: 2 })} /día
                                </div>
                              </td>

                              <td className="py-1.5 px-3 text-[11px] font-medium text-slate-500 border-r border-slate-200 bg-slate-50/40">
                                - Consumo BOM
                              </td>
                              {fila.dias.map((d) => {
                                const cons = Math.round(Number(d.consumo));
                                return (
                                  <td
                                    key={`cons-${d.dia_semana}`}
                                    className="py-1.5 px-4 text-right font-mono text-xs text-slate-600 border-r border-slate-100"
                                  >
                                    {cons > 0 ? `-${cons.toLocaleString("es-AR")}` : "0"}
                                  </td>
                                );
                              })}
                            </tr>

                            <tr className="bg-white">
                              <td className="py-1.5 px-3 text-[11px] font-semibold text-indigo-700 border-r border-slate-200 bg-indigo-50/30">
                                + Contenedores
                              </td>
                              {fila.dias.map((d) => {
                                const ing = Math.round(Number(d.ingreso_contenedores));
                                return (
                                  <td
                                    key={`ing-${d.dia_semana}`}
                                    className={`py-1.5 px-4 text-right font-mono text-xs border-r border-slate-100 ${
                                      ing > 0
                                        ? "bg-indigo-50/80 text-indigo-700 font-bold"
                                        : "text-slate-300"
                                    }`}
                                  >
                                    {ing > 0 ? `+${ing.toLocaleString("es-AR")}` : "—"}
                                  </td>
                                );
                              })}
                            </tr>

                            <tr className="bg-white">
                              <td className="py-1.5 px-3 text-[11px] font-medium text-slate-500 border-r border-slate-200 bg-slate-50/40">
                                ± Arribos rundown
                              </td>
                              {fila.dias.map((d) => {
                                const arr = Math.round(Number(d.ingreso_rundown));
                                return (
                                  <td
                                    key={`arr-${d.dia_semana}`}
                                    className={`py-1.5 px-4 text-right font-mono text-xs border-r border-slate-100 ${
                                      arr !== 0 ? "text-slate-700 font-semibold" : "text-slate-300"
                                    }`}
                                  >
                                    {arr > 0 ? `+${arr.toLocaleString("es-AR")}` : arr < 0 ? arr.toLocaleString("es-AR") : "—"}
                                  </td>
                                );
                              })}
                            </tr>

                            <tr className="bg-white">
                              <td className="py-1.5 px-3 text-[11px] font-medium text-slate-500 border-r border-slate-200 bg-slate-50/40">
                                Stock Inicial
                              </td>
                              {fila.dias.map((d) => (
                                <td
                                  key={`ini-${d.dia_semana}`}
                                  className="py-1.5 px-4 text-right font-mono text-xs text-slate-600 border-r border-slate-100"
                                >
                                  {Math.round(Number(d.stock_inicial)).toLocaleString("es-AR")}
                                </td>
                              ))}
                            </tr>

                            <tr className="border-b border-slate-300 bg-slate-50/70">
                              <td className="py-2 px-3 text-[11px] font-bold text-slate-900 border-r border-slate-200">
                                Cierre &amp; DOH
                              </td>
                              {fila.dias.map((d) => {
                                const cellBg =
                                  d.criticidad === "QUIEBRE"
                                    ? "bg-rose-50/90"
                                    : d.criticidad === "ALERTA"
                                    ? "bg-red-50/80"
                                    : d.criticidad === "CRITICA"
                                    ? "bg-amber-50/80"
                                    : "bg-emerald-50/50";

                                const badgeStyle =
                                  d.criticidad === "QUIEBRE"
                                    ? "bg-rose-700 text-white"
                                    : d.criticidad === "ALERTA"
                                    ? "bg-red-600 text-white"
                                    : d.criticidad === "CRITICA"
                                    ? "bg-amber-500 text-white"
                                    : "bg-emerald-600 text-white";

                                return (
                                  <td
                                    key={`fin-${d.dia_semana}`}
                                    className={`py-2 px-4 border-r border-slate-200 ${cellBg}`}
                                  >
                                    <div className="flex items-center justify-between gap-2">
                                      <span
                                        className={`px-2 py-0.5 rounded text-[11px] font-bold ${badgeStyle}`}
                                      >
                                        {d.doh >= 900 ? "∞ DOH" : `${d.doh.toLocaleString("es-AR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} d`}
                                      </span>
                                      <span className="font-mono font-extrabold text-xs text-slate-900">
                                        {Math.round(Number(d.stock_cierre)).toLocaleString("es-AR")}
                                      </span>
                                    </div>
                                  </td>
                                );
                              })}
                            </tr>
                          </React.Fragment>
                        );
                      }

                      return (
                        <tr key={fila.id_material} className="hover:bg-slate-50">
                          <td className="py-3 px-4 border-r border-slate-200 sticky left-0 bg-white z-10">
                            <div className="flex items-center gap-1.5">
                              <span className="font-mono font-bold text-slate-900">
                                {fila.id_material}
                              </span>
                              {fila.origen && (
                                <span className="px-1.5 py-0.2 bg-slate-200 text-slate-800 rounded text-[9px] font-bold">
                                  {fila.origen}
                                </span>
                              )}
                              {fila.rescatada && (
                                <span className="px-1.5 py-0.2 bg-indigo-100 text-indigo-800 rounded text-[9px] font-bold">
                                  RESCATADA
                                </span>
                              )}
                            </div>
                            <p className="text-[11px] text-slate-500 truncate max-w-[230px]">
                              {fila.nombre_material}
                            </p>
                          </td>

                          <td className="py-3 px-3 text-right font-mono border-r border-slate-200">
                            <div className="font-bold text-slate-900">
                              {Math.round(Number(fila.stock_actual)).toLocaleString("es-AR")}
                            </div>
                            <div className="text-[10px] text-slate-500">
                              {Number(fila.consumo_diario_promedio).toLocaleString("es-AR", { maximumFractionDigits: 2 })} /día
                            </div>
                          </td>

                          {fila.dias.map((d) => {
                            const ing = Math.round(Number(d.ingreso_contenedores));
                            const badgeStyle =
                              d.criticidad === "QUIEBRE"
                                ? "bg-rose-700 text-white"
                                : d.criticidad === "ALERTA"
                                ? "bg-red-100 text-red-800 border border-red-300"
                                : d.criticidad === "CRITICA"
                                ? "bg-amber-100 text-amber-800 border border-amber-300"
                                : "bg-emerald-50 text-emerald-800 border border-emerald-200";

                            return (
                              <td
                                key={d.dia_semana}
                                className="py-2.5 px-3.5 border-r border-slate-200 align-middle"
                              >
                                <div className="flex items-center justify-between gap-2">
                                  <span
                                    className={`px-2 py-0.5 rounded text-[11px] font-bold ${badgeStyle}`}
                                  >
                                    {d.doh >= 900 ? "∞" : `${d.doh.toLocaleString("es-AR", { minimumFractionDigits: 1, maximumFractionDigits: 1 })} d`}
                                  </span>
                                  <span className="font-mono font-bold text-slate-900 text-xs">
                                    {Math.round(Number(d.stock_cierre)).toLocaleString("es-AR")}
                                  </span>
                                </div>
                                {ing > 0 && (
                                  <div className="mt-1 text-right">
                                    <span className="text-[10px] font-mono font-bold text-indigo-700 bg-indigo-50 px-1.5 py-0.2 rounded">
                                      +{ing.toLocaleString("es-AR")} cont.
                                    </span>
                                  </div>
                                )}
                              </td>
                            );
                          })}
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
