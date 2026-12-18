SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @reparar TABLE (id_material VARCHAR(50) PRIMARY KEY, id_vacia INT NOT NULL, id_buena INT NOT NULL);

INSERT INTO @reparar (id_material, id_vacia, id_buena)
SELECT v.id_material, v.id_parametro, b.id_parametro
FROM dbo.rundown_parametro_material v
CROSS APPLY (
    SELECT TOP 1 x.id_parametro
    FROM dbo.rundown_parametro_material x
    WHERE x.id_material = v.id_material AND x.activo = 0
      AND EXISTS (SELECT 1 FROM dbo.rundown_parametro_producto p WHERE p.id_parametro = x.id_parametro)
    ORDER BY x.id_parametro DESC
) b
WHERE v.activo = 1
  AND NOT EXISTS (SELECT 1 FROM dbo.rundown_parametro_producto p WHERE p.id_parametro = v.id_parametro)
  AND NOT EXISTS (SELECT 1 FROM dbo.rundown_stock_ajuste a WHERE a.id_parametro = v.id_parametro);

SELECT r.id_material, v.id_proveedor AS proveedor_actual, b.id_proveedor AS proveedor_con_productos
FROM @reparar r
JOIN dbo.rundown_parametro_material v ON v.id_parametro = r.id_vacia
JOIN dbo.rundown_parametro_material b ON b.id_parametro = r.id_buena;

BEGIN TRAN;

UPDATE b
SET tipo_empaque = v.tipo_empaque,
    lote_mts = v.lote_mts,
    unidad_por_bulto = v.unidad_por_bulto,
    bultos_por_pallet = v.bultos_por_pallet,
    doh_sugerido_planta = v.doh_sugerido_planta,
    unidad = v.unidad,
    en_cl2 = v.en_cl2
FROM @reparar r
JOIN dbo.rundown_parametro_material v ON v.id_parametro = r.id_vacia
JOIN dbo.rundown_parametro_material b ON b.id_parametro = r.id_buena;

UPDATE m SET activo = 0
FROM dbo.rundown_parametro_material m JOIN @reparar r ON r.id_vacia = m.id_parametro;

UPDATE m
SET id_proveedor = o.id_proveedor
FROM dbo.rundown_parametro_material m
JOIN @reparar r ON m.id_parametro IN (r.id_vacia, r.id_buena)
JOIN dbo.rundown_parametro_material o
  ON o.id_parametro = CASE WHEN m.id_parametro = r.id_vacia THEN r.id_buena ELSE r.id_vacia END;

UPDATE m SET activo = 1
FROM dbo.rundown_parametro_material m JOIN @reparar r ON r.id_buena = m.id_parametro;

COMMIT TRAN;

DECLARE @cantidad INT = (SELECT COUNT(*) FROM @reparar);
PRINT CONCAT('Materiales reparados: ', @cantidad);
