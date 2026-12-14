import React, { useCallback, useMemo, useState } from "react";
import { Plus, Search } from "lucide-react";
import { Card } from "../ui/card";
import { Input } from "../ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "../ui/select";
import { ContenedorItem } from "../../services/contenedorService";
import { DIAS_NOMBRES, DIAS_SEMANA, formatoFechaCorta, sumarDias } from "./fechas";
import { TarjetaContenedor } from "./TarjetaContenedor";

export type AsignacionSemana = Record<number, number[]>;

interface TableroSemanalProps {
  contenedores: ContenedorItem[];
  contenedoresPorId: Map<number, ContenedorItem>;
  asignacion: AsignacionSemana;
  fechaLunes: string;
  hoy: string;
  bloqueado: boolean;
  diasNoLaborables: Set<string>;
  motivoRechazo: (idContenedor: number, dia: number) => string | null;
  onMover: (idContenedor: number, desde: number | null, hacia: number | null) => void;
}

interface Arrastre {
  idContenedor: number;
  desde: number | null;
}

export function TableroSemanal({
  contenedores,
  contenedoresPorId,
  asignacion,
  fechaLunes,
  hoy,
  bloqueado,
  diasNoLaborables,
  motivoRechazo,
  onMover,
}: TableroSemanalProps) {
  const [busqueda, setBusqueda] = useState<string>("");
  const [arrastre, setArrastre] = useState<Arrastre | null>(null);
  const [destino, setDestino] = useState<number | "pool" | null>(null);

  const asignados = useMemo(() => {
    const ids = new Set<number>();
    Object.values(asignacion).forEach((lista) => lista.forEach((id) => ids.add(id)));
    return ids;
  }, [asignacion]);

  const filtrados = useMemo(() => {
    const term = busqueda.trim().toLowerCase();
    if (!term) return contenedores;
    return contenedores.filter(
      (c) =>
        c.numero_contenedor.toLowerCase().includes(term) ||
        (c.numero_factura ?? "").toLowerCase().includes(term) ||
        c.detalles.some(
          (d) => d.pn_factura.toLowerCase().includes(term) || (d.id_material ?? "").toLowerCase().includes(term)
        )
    );
  }, [contenedores, busqueda]);

  const pendientes = useMemo(() => filtrados.filter((c) => !asignados.has(c.id_contenedor)).length, [filtrados, asignados]);

  const iniciarArrastre = useCallback(
    (e: React.DragEvent, idContenedor: number, desde: number | null) => {
      if (bloqueado) {
        e.preventDefault();
        return;
      }
      setArrastre({ idContenedor, desde });
      e.dataTransfer.effectAllowed = "move";
      e.dataTransfer.setData("text/plain", String(idContenedor));
    },
    [bloqueado]
  );

  const iniciarDesdePool = useCallback(
    (e: React.DragEvent, idContenedor: number) => iniciarArrastre(e, idContenedor, null),
    [iniciarArrastre]
  );

  const handlersPorDia = useMemo(
    () =>
      Object.fromEntries(
        DIAS_SEMANA.map((dia) => [
          dia,
          {
            iniciar: (e: React.DragEvent, idContenedor: number) => iniciarArrastre(e, idContenedor, dia),
            quitar: (idContenedor: number) => onMover(idContenedor, dia, null),
          },
        ])
      ) as Record<number, { iniciar: (e: React.DragEvent, id: number) => void; quitar: (id: number) => void }>,
    [iniciarArrastre, onMover]
  );

  const opcionesPorDia = useMemo(() => {
    const resultado: Record<number, ContenedorItem[]> = {};
    DIAS_SEMANA.forEach((dia) => {
      resultado[dia] =
        bloqueado || diasNoLaborables.has(sumarDias(fechaLunes, dia - 1))
          ? []
          : contenedores.filter((c) => !asignados.has(c.id_contenedor) && motivoRechazo(c.id_contenedor, dia) === null);
    });
    return resultado;
  }, [bloqueado, diasNoLaborables, fechaLunes, contenedores, asignados, motivoRechazo]);

  const terminar = useCallback(() => {
    setArrastre(null);
    setDestino(null);
  }, []);

  const soltarEnDia = (e: React.DragEvent, dia: number) => {
    e.preventDefault();
    setDestino(null);
    if (bloqueado || !arrastre) return;
    const { idContenedor, desde } = arrastre;
    setArrastre(null);
    if (desde === dia) return;
    onMover(idContenedor, desde, dia);
  };

  const soltarEnPool = (e: React.DragEvent) => {
    e.preventDefault();
    setDestino(null);
    if (bloqueado || !arrastre) return;
    const { idContenedor, desde } = arrastre;
    setArrastre(null);
    if (desde !== null) onMover(idContenedor, desde, null);
  };

  return (
    <div className="grid grid-cols-1 xl:grid-cols-12 gap-4">
      <Card
        onDragOver={(e) => {
          if (!bloqueado && arrastre?.desde !== null && arrastre) {
            e.preventDefault();
            setDestino("pool");
          }
        }}
        onDragLeave={() => destino === "pool" && setDestino(null)}
        onDrop={soltarEnPool}
        className={`xl:col-span-4 gap-0 shadow-xs flex flex-col max-h-[460px] transition-colors ${
          destino === "pool" ? "border-red-300 ring-2 ring-red-100" : "border-slate-200"
        }`}
      >
        <div className="p-3 border-b border-slate-200 space-y-2">
          <div className="flex items-center justify-between">
            <div>
              <p className="text-sm font-semibold text-slate-900">Contenedores activos</p>
              <p className="text-[11px] text-slate-500">
                {pendientes} sin asignar · arrastrá a un día para traccionar
              </p>
            </div>
          </div>
          <div className="relative">
            <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
            <Input
              value={busqueda}
              onChange={(e) => setBusqueda(e.target.value)}
              placeholder="Contenedor, factura o PN..."
              className="h-8 pl-8 text-xs"
            />
          </div>
        </div>
        <div className="flex-1 overflow-y-auto p-2.5 space-y-2">
          {filtrados.length === 0 ? (
            <p className="py-10 text-center text-xs text-slate-400">No hay contenedores activos con este filtro.</p>
          ) : (
            filtrados.map((c) => {
              const yaAsignado = asignados.has(c.id_contenedor);
              return (
                <TarjetaContenedor
                  key={c.id_contenedor}
                  contenedor={c}
                  hoy={hoy}
                  asignado={yaAsignado}
                  arrastrable={!bloqueado && !yaAsignado}
                  onDragStart={iniciarDesdePool}
                  onDragEnd={terminar}
                />
              );
            })
          )}
        </div>
      </Card>

      <div className="xl:col-span-8 grid grid-cols-1 sm:grid-cols-5 gap-3">
        {DIAS_SEMANA.map((dia) => {
          const fecha = sumarDias(fechaLunes, dia - 1);
          const ids = asignacion[dia] ?? [];
          const activo = destino === dia;
          const noLaborable = diasNoLaborables.has(fecha);
          const opciones = opcionesPorDia[dia];
          return (
            <Card
              key={dia}
              onDragOver={(e) => {
                if (!bloqueado && arrastre) {
                  e.preventDefault();
                  setDestino(dia);
                }
              }}
              onDragLeave={() => destino === dia && setDestino(null)}
              onDrop={(e) => soltarEnDia(e, dia)}
              className={`gap-0 shadow-xs p-2.5 flex flex-col transition-colors ${
                activo ? "border-blue-400 bg-blue-50/40 ring-2 ring-blue-100" : noLaborable ? "border-slate-200 bg-slate-50" : "border-slate-200"
              } ${fecha === hoy ? "border-t-4 border-t-slate-900" : ""}`}
            >
              <div className="flex items-center justify-between border-b border-slate-100 pb-2 mb-2">
                <div>
                  <p className="text-xs font-bold text-slate-900">{DIAS_NOMBRES[dia]}</p>
                  <p className="text-[11px] font-mono text-slate-500">
                    {formatoFechaCorta(fecha)}
                    {noLaborable && <span className="ml-1 font-sans font-semibold text-amber-700">No laborable</span>}
                  </p>
                </div>
                <span className="px-2 py-0.5 rounded-full text-[10px] font-bold bg-slate-100 text-slate-700">
                  {ids.length}
                </span>
              </div>

              <div className="flex-1 space-y-2 min-h-[150px]">
                {ids.length === 0 ? (
                  <div
                    className={`h-28 border border-dashed rounded-lg flex items-center justify-center text-[11px] text-center px-2 ${
                      activo ? "border-blue-400 text-blue-700 font-semibold" : "border-slate-200 text-slate-400"
                    }`}
                  >
                    {activo ? "Soltar acá" : "Sin contenedores"}
                  </div>
                ) : (
                  ids.map((id, idx) => {
                    const c = contenedoresPorId.get(id);
                    if (!c) {
                      return (
                        <div key={id} className="rounded-lg border border-dashed border-slate-300 p-2 text-[11px] text-slate-500">
                          Contenedor #{id} (fuera de los activos)
                        </div>
                      );
                    }
                    return (
                      <TarjetaContenedor
                        key={id}
                        contenedor={c}
                        hoy={hoy}
                        variante="dia"
                        cupo={idx + 1}
                        arrastrable={!bloqueado}
                        onDragStart={handlersPorDia[dia].iniciar}
                        onDragEnd={terminar}
                        onQuitar={bloqueado ? undefined : handlersPorDia[dia].quitar}
                      />
                    );
                  })
                )}
              </div>

              {opciones.length > 0 && (
                <div className="mt-2 pt-2 border-t border-slate-100">
                  <Select value="" onValueChange={(v) => onMover(Number(v), null, dia)}>
                    <SelectTrigger className="h-8 w-full text-[11px] bg-slate-50">
                      <span className="flex items-center gap-1 text-slate-600">
                        <Plus className="w-3.5 h-3.5" />
                        <SelectValue placeholder="Asignar..." />
                      </span>
                    </SelectTrigger>
                    <SelectContent>
                      {opciones.map((op) => (
                        <SelectItem key={op.id_contenedor} value={String(op.id_contenedor)} className="text-xs">
                          {op.numero_contenedor} ({op.detalles.length} PN)
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                </div>
              )}
            </Card>
          );
        })}
      </div>
    </div>
  );
}
