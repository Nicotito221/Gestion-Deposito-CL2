-- Duplicados que impiden crear las unicidades de las migraciones 23 y 24.

-- UX_rta_clave_factura: arribos en transito repetidos
SELECT id_proveedor, id_material, fecha_eta, tipo_via, destino, estado, factura_numero,
       COUNT(*) AS cantidad_filas, MIN(id_transito) AS primer_id, MAX(id_transito) AS ultimo_id
FROM dbo.rundown_transito_arribo
GROUP BY id_proveedor, id_material, fecha_eta, tipo_via, destino, estado, factura_numero
HAVING COUNT(*) > 1
ORDER BY cantidad_filas DESC, id_proveedor, id_material, fecha_eta;

-- UX_rpsl_clave: plan semanal por linea repetido
SELECT id_seccion, sd, fecha, COUNT(*) AS cantidad_filas,
       MIN(id_plan_linea) AS primer_id, MAX(id_plan_linea) AS ultimo_id
FROM dbo.rundown_plan_semanal_linea
GROUP BY id_seccion, sd, fecha
HAVING COUNT(*) > 1
ORDER BY cantidad_filas DESC, id_seccion, sd, fecha;

-- UX_rpm_material_activo: materiales con mas de un parametro activo
SELECT id_material, COUNT(*) AS cantidad_parametros,
       MIN(id_parametro) AS primer_id, MAX(id_parametro) AS ultimo_id
FROM dbo.rundown_parametro_material
WHERE activo = 1
GROUP BY id_material
HAVING COUNT(*) > 1
ORDER BY cantidad_parametros DESC, id_material;
