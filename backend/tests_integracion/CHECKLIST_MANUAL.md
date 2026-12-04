# Checklist manual (navegador, contra GestionDeposito_prueba)

## Tarea 6: una sola simulación

- [ ] Levantar `dev.py` contra `GestionDeposito_prueba` y abrir `/rundown`.
- [ ] Elegir un proveedor y recorrer tres meses consecutivos (actual, siguiente y el otro).
- [ ] En vista TBAR (total): el stock inicial de cada mes coincide con el stock final del último día del mes anterior.
- [ ] En vista Planta: el stock inicial de planta de cada mes coincide con el stock de planta del último día del mes anterior.
- [ ] En modo TODOS, la respuesta de `/api/rundown/proveedor/TODOS` trae `deposito_en_planta` por material.
- [ ] `/api/rundown/proveedor/X?periodo=abc` responde 422, no 500.

## Tarea 9A: ingresos pendientes en el rundown

- [ ] En `/remitos`, "Nueva factura": Fecha estimada de llegada y Vía arrancan vacías y Guardar queda deshabilitado hasta completarlas (con "Ingresar al stock de inmediato" los campos se ocultan).
- [ ] Cargar una factura `TEST-9A` pendiente de 100 u. con fecha estimada a 5 días y vía Marítimo: en el rundown del proveedor (vista Total/TBAR) aparecen 100 en Marítimo ese día, con la factura en el tooltip, y el stock proyectado sube 100.
- [ ] El listado muestra fecha estimada y vía; el detalle muestra Facturada / Recibida / Faltante.
- [ ] Recibir 98 de 100: el modal aclara que la recepción cierra el ingreso; el estado queda "Recibido incompleto", faltante 2 y el rundown muestra 98 confirmados en la fecha de llegada, sin planificado.
- [ ] Eliminar el ingreso: desaparecen los arribos de `TEST-9A` y el stock vuelve al valor inicial.

## Tarea 11: grilla, stock y semaforo

- [ ] Un mes sin volumen muestra "—" en Días de Cobertura y ninguna alerta ni pulso rojo.
- [ ] En vista Planta, un DOH de 2 no sale rojo; solo stock final <= 0 o DOH < 1.
- [ ] Entrar y salir de la celda de consumo sin cambiar el valor no genera un PUT (pestaña Network); Escape tampoco.
- [ ] La celda de consumo se precarga con el uso del día; cambiar el valor y salir guarda; vaciar una celda manual la restaura.
- [ ] "Editar Stock" propone la fecha del día anterior al primer día del mes, con título "Stock al cierre del dd/mm/aaaa" y el stock inicial del mes.
- [ ] Editar el stock de un día mantiene esa fecha y el mismo título; la fila "Stock inicial" del día siguiente muestra el stock final cargado.
- [ ] La fila "Stock inicial" muestra en el día 1 el stock inicial del mes y luego el stock final del día anterior.
- [ ] En modo TODOS, un material con depósito en planta no muestra desglose CL2 y otro sin esa marca sí.
- [ ] Mover un pedido arrastrando mantiene la misma vía en origen y destino, y el material queda atenuado hasta que llega el recálculo del servidor.
- [ ] Con un período inexistente en la URL/estado, se selecciona el mes firme (o el primero) en lugar del mes calendario.

## Tarea 12: arrastre por via y correcciones menores

- [ ] En Planta con deposito en planta, un dia con Maritimo 100 y Local 50 muestra dos sub-celdas; arrastrar Maritimo 100 a otro dia deja el origen en Local 50 y el destino en Maritimo 100.
- [ ] Editar una sub-celda (clic) abre el modal con su propia via y cantidad y guarda sin tocar la otra via ni arribos de otra factura.
- [ ] El boton Actualizar muestra el spinner al refrescar.
- [ ] El KPI dice "celdas en riesgo" y el selector de periodo sigue visible si falla la consulta del rundown.
- [ ] Al abrir el calendario laboral sin mes inicial se muestra el mes actual y los factores parciales no se arrastran al cambiar de mes ni tras guardar.
- [ ] Agregar una proyeccion de horizonte dispara una sola consulta de rundown (pestana Network).
- [ ] Alternar "solo riesgo" refresca con el filtro actual; el modal de stock del dia de apertura (sin celda) en TBAR propone CL2 = stock inicial total - stock inicial planta.
- [ ] Una celda con dos facturas el mismo dia y via no se arrastra (sin cursor de arrastre), el clic informa "Varias facturas: mover desde el ingreso" y no abre el modal.
- [ ] Cambiar la factura de un arribo planificado desde el modal deja una sola fila con la factura nueva; si la factura nueva ya existia ese dia y via, las cantidades se suman.
- [ ] Arrastrar un arribo "✓ Conf" a otro dia lo deja confirmado en el destino y el stock real (pantalla Stock) no cambia; arrastrar un planificado a un dia con un confirmado de la misma factura deja las dos filas.

## Tarea 12A: trazabilidad

- [ ] En /trazabilidad, la pestana "Movimientos" lista eventos paginados y filtra por entidad, ID y rango de fechas; la pestana de pedidos no cambia.
- [ ] En el detalle de un ingreso (Remitos) aparece la seccion "Trazabilidad" con alta, recepcion (con faltantes si corresponde) y, tras eliminar, el evento queda en Movimientos con entidad ingreso.
- [ ] Un ajuste de stock desde el rundown, un arrastre de arribo y un cambio de calendario laboral generan su evento con el usuario que opero.
- [ ] Despliegue: las migraciones 23, 24, 25, 26 y 27 deben correrse en ese orden antes de desplegar el backend; sin la 25 las escrituras fallan por el CHECK de auditoria y la 26 deja los valores por defecto de fecha en hora argentina.
