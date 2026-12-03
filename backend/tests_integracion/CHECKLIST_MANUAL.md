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
