import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { FileSpreadsheet, Loader2, Package, Search, Ship, Upload } from "lucide-react";
import { toast } from "sonner";
import { Badge } from "../ui/badge";
import { Button } from "../ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "../ui/card";
import { Input } from "../ui/input";
import {
  ContenedorPnConversionItem,
  getConversionesPn,
  guardarConversionPn,
  importarConversion,
  importarPackingList,
  importarShipment,
  inspectExcelSheets,
} from "../../services/contenedorService";
import { mensajeError } from "../../services/api";
import { ORIGENES_EXCLUIDOS, SelectorOrigen } from "./SelectorOrigen";

const MAX_CONVERSIONES_VISIBLES = 100;

type Carga = "conversion" | "packing" | "shipment" | "manual" | null;

type TipoImportacion = "conversion" | "packing" | "shipment" | "manual";

interface ImportacionesPanelProps {
  origenes: string[];
  onImportado: (tipo: TipoImportacion) => void;
}

interface TarjetaArchivoProps {
  paso: number;
  titulo: string;
  descripcion: string;
  icono: React.ReactNode;
  colorIcono: string;
  archivo: File | null;
  cargando: boolean;
  deshabilitado: boolean;
  textoBoton: string;
  onArchivo: (archivo: File | null) => void;
  onImportar: () => void;
  children?: React.ReactNode;
}

function TarjetaArchivo({
  paso,
  titulo,
  descripcion,
  icono,
  colorIcono,
  archivo,
  cargando,
  deshabilitado,
  textoBoton,
  onArchivo,
  onImportar,
  children,
}: TarjetaArchivoProps) {
  return (
    <Card className="shadow-xs border-slate-200 gap-4">
      <CardHeader className="pb-0">
        <div className="flex items-center gap-2.5">
          <div className={`p-2 rounded-lg ${colorIcono}`}>{icono}</div>
          <div>
            <CardTitle className="text-sm">
              {paso}. {titulo}
            </CardTitle>
            <CardDescription className="text-[11px]">{descripcion}</CardDescription>
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-3 flex flex-col flex-1">
        {children}
        <label className="flex flex-col items-center justify-center gap-1 border border-dashed border-slate-300 rounded-lg px-3 py-4 cursor-pointer hover:bg-slate-50 transition-colors text-center">
          <Upload className="w-4 h-4 text-slate-400" />
          <span className="text-xs font-medium text-slate-700 truncate max-w-full">
            {archivo ? archivo.name : "Elegir archivo .xlsx o .csv"}
          </span>
          <input
            type="file"
            accept=".csv,.xlsx,.xlsm"
            className="hidden"
            onChange={(e) => {
              onArchivo(e.target.files?.[0] ?? null);
              e.target.value = "";
            }}
          />
        </label>
        <Button
          size="sm"
          className="w-full mt-auto bg-slate-900 hover:bg-slate-800 text-xs"
          disabled={!archivo || deshabilitado}
          onClick={onImportar}
        >
          {cargando && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
          {cargando ? "Importando..." : textoBoton}
        </Button>
      </CardContent>
    </Card>
  );
}

export function ImportacionesPanel({ origenes, onImportado }: ImportacionesPanelProps) {
  const [carga, setCarga] = useState<Carga>(null);
  const [convArchivo, setConvArchivo] = useState<File | null>(null);
  const [convOrigen, setConvOrigen] = useState<string>("");
  const [packingArchivo, setPackingArchivo] = useState<File | null>(null);
  const [packingOrigen, setPackingOrigen] = useState<string>("");
  const [shipmentArchivo, setShipmentArchivo] = useState<File | null>(null);
  const [shipmentHojas, setShipmentHojas] = useState<string[]>([]);
  const [shipmentOrigen, setShipmentOrigen] = useState<string>("");

  const archivoShipmentRef = useRef<File | null>(null);
  const [conversiones, setConversiones] = useState<ContenedorPnConversionItem[]>([]);
  const [busqueda, setBusqueda] = useState<string>("");
  const [manual, setManual] = useState({ pn: "", material: "", sd: "", origen: "" });

  const cargarConversiones = useCallback(async () => {
    try {
      setConversiones(await getConversionesPn());
    } catch (err) {
      toast.error(mensajeError(err, "No se pudieron cargar las conversiones"));
    }
  }, []);

  useEffect(() => {
    cargarConversiones();
  }, [cargarConversiones]);

  const hojasImportables = useMemo(
    () => shipmentHojas.filter((h) => !ORIGENES_EXCLUIDOS.has(h.trim().toUpperCase())),
    [shipmentHojas]
  );

  const conversionesFiltradas = useMemo(() => {
    const term = busqueda.trim().toLowerCase();
    const lista = term
      ? conversiones.filter(
          (c) =>
            c.pn_factura.toLowerCase().includes(term) ||
            (c.id_material ?? "").toLowerCase().includes(term) ||
            (c.origen ?? "").toLowerCase().includes(term) ||
            (c.sd ?? "").toLowerCase().includes(term)
        )
      : conversiones;
    return lista.slice(0, MAX_CONVERSIONES_VISIBLES);
  }, [conversiones, busqueda]);

  const ejecutar = async (tipo: Exclude<Carga, null>, accion: () => Promise<string>) => {
    setCarga(tipo);
    try {
      toast.success(await accion());
      onImportado(tipo);
    } catch (err) {
      toast.error(mensajeError(err, "Error al importar"));
    } finally {
      setCarga(null);
    }
  };

  const elegirShipment = async (archivo: File | null) => {
    archivoShipmentRef.current = archivo;
    setShipmentArchivo(archivo);
    setShipmentHojas([]);
    setShipmentOrigen("");
    if (!archivo || !/\.(xlsx|xlsm)$/i.test(archivo.name)) return;
    try {
      const hojas = await inspectExcelSheets(archivo);
      if (archivoShipmentRef.current === archivo) setShipmentHojas(hojas);
    } catch (err) {
      toast.error(mensajeError(err, "No se pudieron leer las hojas del Excel"));
    }
  };

  const guardarManual = async (e: React.FormEvent) => {
    e.preventDefault();
    const pn = manual.pn.trim();
    if (!pn) return;
    await ejecutar("manual", async () => {
      await guardarConversionPn({
        pn_factura: pn,
        id_material: manual.material.trim() || null,
        sd: manual.sd.trim() || null,
        origen: manual.origen || null,
        activo: true,
      });
      setManual({ pn: "", material: "", sd: "", origen: "" });
      await cargarConversiones();
      return `Relación de ${pn} guardada.`;
    });
  };

  const ocupado = carga !== null;

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        <TarjetaArchivo
          paso={1}
          titulo="Conversión de PN"
          descripcion="PN de factura → material BOM, SD y origen"
          icono={<FileSpreadsheet className="w-5 h-5" />}
          colorIcono="bg-indigo-50 text-indigo-600"
          archivo={convArchivo}
          cargando={carga === "conversion"}
          deshabilitado={ocupado}
          textoBoton="Importar conversiones"
          onArchivo={setConvArchivo}
          onImportar={() =>
            convArchivo &&
            ejecutar("conversion", async () => {
              const res = await importarConversion(convArchivo, convOrigen || undefined);
              setConvArchivo(null);
              await cargarConversiones();
              return res.mensaje;
            })
          }
        >
          <SelectorOrigen valor={convOrigen} origenes={origenes} vacio="Origen (si no viene en el archivo)" onCambio={setConvOrigen} />
        </TarjetaArchivo>

        <TarjetaArchivo
          paso={2}
          titulo="Inbound Plan / Packing List"
          descripcion="Contenido de cada contenedor (PN y cantidades)"
          icono={<Package className="w-5 h-5" />}
          colorIcono="bg-amber-50 text-amber-600"
          archivo={packingArchivo}
          cargando={carga === "packing"}
          deshabilitado={ocupado}
          textoBoton="Importar contenido"
          onArchivo={setPackingArchivo}
          onImportar={() =>
            packingArchivo &&
            ejecutar("packing", async () => {
              const res = await importarPackingList(packingArchivo, packingOrigen || undefined);
              setPackingArchivo(null);
              return res.mensaje;
            })
          }
        >
          <SelectorOrigen valor={packingOrigen} origenes={origenes} vacio="Origen (detectar automáticamente)" onCambio={setPackingOrigen} />
        </TarjetaArchivo>

        <TarjetaArchivo
          paso={3}
          titulo="V-T Shipment"
          descripcion="Estado, ETA y facturas. Solo se cargan los contenedores dentro de la ventana de su origen"
          icono={<Ship className="w-5 h-5" />}
          colorIcono="bg-emerald-50 text-emerald-600"
          archivo={shipmentArchivo}
          cargando={carga === "shipment"}
          deshabilitado={ocupado || (hojasImportables.length === 0 && !shipmentOrigen)}
          textoBoton="Importar shipment"
          onArchivo={elegirShipment}
          onImportar={() =>
            shipmentArchivo &&
            ejecutar("shipment", async () => {
              const res =
                hojasImportables.length > 0
                  ? await importarShipment(shipmentArchivo, undefined, undefined, hojasImportables)
                  : await importarShipment(shipmentArchivo, undefined, shipmentOrigen);
              setShipmentArchivo(null);
              setShipmentHojas([]);
              setShipmentOrigen("");
              return res.mensaje;
            })
          }
        >
          {hojasImportables.length > 0 ? (
            <div className="flex flex-wrap items-center gap-1.5 text-[11px] text-slate-600">
              <span>Hojas a importar:</span>
              {hojasImportables.map((h) => (
                <Badge key={h} variant="secondary" className="text-[10px] font-bold">
                  {h}
                </Badge>
              ))}
            </div>
          ) : (
            <SelectorOrigen valor={shipmentOrigen} origenes={origenes} vacio="Origen del archivo" onCambio={setShipmentOrigen} />
          )}
        </TarjetaArchivo>
      </div>

      <Card className="shadow-xs border-slate-200 gap-4">
        <CardHeader className="pb-0">
          <div className="flex flex-col md:flex-row md:items-center md:justify-between gap-2">
            <div>
              <CardTitle className="text-sm">Relaciones PN de factura ↔ material BOM</CardTitle>
              <CardDescription className="text-xs">
                Cargá o corregí a mano el material, SD y origen de un PN. {conversiones.length} relaciones activas.
              </CardDescription>
            </div>
            <div className="relative w-full md:w-64">
              <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
              <Input
                value={busqueda}
                onChange={(e) => setBusqueda(e.target.value)}
                placeholder="Buscar PN, material u origen..."
                className="h-8 pl-8 text-xs"
              />
            </div>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          <form onSubmit={guardarManual} className="grid grid-cols-1 sm:grid-cols-5 gap-2 bg-slate-50 p-3 rounded-lg border border-slate-200">
            <Input
              required
              value={manual.pn}
              onChange={(e) => setManual((m) => ({ ...m, pn: e.target.value }))}
              placeholder="PN en factura *"
              className="h-8 text-xs bg-white"
            />
            <Input
              value={manual.material}
              onChange={(e) => setManual((m) => ({ ...m, material: e.target.value }))}
              placeholder="Material BOM"
              className="h-8 text-xs bg-white"
            />
            <Input
              value={manual.sd}
              onChange={(e) => setManual((m) => ({ ...m, sd: e.target.value }))}
              placeholder="SD"
              className="h-8 text-xs bg-white"
            />
            <SelectorOrigen valor={manual.origen} origenes={origenes} vacio="Origen..." onCambio={(origen) => setManual((m) => ({ ...m, origen }))} />
            <Button type="submit" size="sm" className="h-8 text-xs bg-slate-900 hover:bg-slate-800" disabled={ocupado || !manual.pn.trim()}>
              {carga === "manual" && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
              Guardar relación
            </Button>
          </form>

          <div className="overflow-auto max-h-80 border border-slate-200 rounded-lg">
            <table className="w-full text-xs">
              <thead className="bg-slate-100 text-slate-700 border-b sticky top-0">
                <tr>
                  <th className="py-2 px-3 text-left font-semibold">PN factura</th>
                  <th className="py-2 px-3 text-left font-semibold">Material BOM</th>
                  <th className="py-2 px-3 text-left font-semibold">SD</th>
                  <th className="py-2 px-3 text-left font-semibold">Origen</th>
                  <th className="py-2 px-3 text-right font-semibold" />
                </tr>
              </thead>
              <tbody className="divide-y">
                {conversionesFiltradas.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-6 text-center text-slate-400">
                      Sin conversiones cargadas
                    </td>
                  </tr>
                ) : (
                  conversionesFiltradas.map((c) => (
                    <tr key={c.id_conversion} className="hover:bg-slate-50">
                      <td className="py-1.5 px-3 font-mono font-medium text-slate-900">{c.pn_factura}</td>
                      <td className="py-1.5 px-3 font-mono text-slate-700">{c.id_material ?? "—"}</td>
                      <td className="py-1.5 px-3 text-slate-600">{c.sd ?? "—"}</td>
                      <td className="py-1.5 px-3">
                        {c.origen ? (
                          <Badge variant="secondary" className="text-[10px] font-bold">
                            {c.origen}
                          </Badge>
                        ) : (
                          <span className="text-slate-400 italic">Sin asignar</span>
                        )}
                      </td>
                      <td className="py-1.5 px-3 text-right">
                        <Button
                          type="button"
                          variant="ghost"
                          size="sm"
                          className="h-7 text-xs text-blue-700"
                          onClick={() =>
                            setManual({ pn: c.pn_factura, material: c.id_material ?? "", sd: c.sd ?? "", origen: c.origen ?? "" })
                          }
                        >
                          Editar
                        </Button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}
