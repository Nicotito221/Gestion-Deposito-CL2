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
