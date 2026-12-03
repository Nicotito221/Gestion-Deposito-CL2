# Checklist manual (navegador, contra GestionDeposito_prueba)

## Tarea 6: una sola simulación

- [ ] Levantar `dev.py` contra `GestionDeposito_prueba` y abrir `/rundown`.
- [ ] Elegir un proveedor y recorrer tres meses consecutivos (actual, siguiente y el otro).
- [ ] En vista TBAR (total): el stock inicial de cada mes coincide con el stock final del último día del mes anterior.
- [ ] En vista Planta: el stock inicial de planta de cada mes coincide con el stock de planta del último día del mes anterior.
- [ ] En modo TODOS, la respuesta de `/api/rundown/proveedor/TODOS` trae `deposito_en_planta` por material.
- [ ] `/api/rundown/proveedor/X?periodo=abc` responde 422, no 500.
