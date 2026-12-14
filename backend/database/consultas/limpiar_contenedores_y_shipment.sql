-- Vacia facturas, contenedores y planes de traccion en Borrador del modulo de contenedores.
-- Conserva: conversiones de PN, reglas, ventanas y los planes Confirmados con sus contenedores y facturas
-- (alimentan el tope mensual). Para borrar tambien los Confirmados, poner @incluir_confirmados = 1.
-- Antes de borrar copia todo a tablas bk_<tabla>_<yyyymmdd_hhmmss>. Si la copia falla, no borra nada.

SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @incluir_confirmados BIT = 0;
DECLARE @sufijo NVARCHAR(20) = FORMAT(CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2), 'yyyyMMdd_HHmmss');
DECLARE @tablas TABLE (nombre SYSNAME);
INSERT INTO @tablas VALUES (N'contenedor_factura'), (N'contenedor'), (N'contenedor_detalle'),
                           (N'plan_traccion_semanal'), (N'plan_traccion_detalle');

IF EXISTS (SELECT 1 FROM @tablas t WHERE OBJECT_ID(N'dbo.bk_' + t.nombre + N'_' + @sufijo, N'U') IS NOT NULL)
BEGIN
    RAISERROR(N'Ya existe un respaldo con el sufijo %s. No se borró nada.', 16, 1, @sufijo);
    RETURN;
END;

BEGIN TRAN;

DECLARE @sql NVARCHAR(MAX) = N'';
SELECT @sql = @sql + N'SELECT * INTO ' + QUOTENAME(N'bk_' + nombre + N'_' + @sufijo) + N' FROM dbo.' + QUOTENAME(nombre) + N';'
FROM @tablas;
EXEC sp_executesql @sql;

DECLARE @conservar TABLE (id_contenedor INT PRIMARY KEY);
IF @incluir_confirmados = 0
    INSERT INTO @conservar (id_contenedor)
    SELECT DISTINCT pd.id_contenedor
    FROM dbo.plan_traccion_detalle pd
    INNER JOIN dbo.plan_traccion_semanal ps ON ps.id_plan = pd.id_plan
    WHERE ps.estado = 'Confirmado';

DELETE pd FROM dbo.plan_traccion_detalle pd
INNER JOIN dbo.plan_traccion_semanal ps ON ps.id_plan = pd.id_plan
WHERE @incluir_confirmados = 1 OR ps.estado <> 'Confirmado';

DELETE FROM dbo.plan_traccion_semanal WHERE @incluir_confirmados = 1 OR estado <> 'Confirmado';
DELETE FROM dbo.contenedor_detalle WHERE id_contenedor NOT IN (SELECT id_contenedor FROM @conservar);
DELETE FROM dbo.contenedor WHERE id_contenedor NOT IN (SELECT id_contenedor FROM @conservar);
DELETE f FROM dbo.contenedor_factura f
WHERE NOT EXISTS (SELECT 1 FROM dbo.contenedor c WHERE c.id_factura = f.id_factura);

COMMIT TRAN;

PRINT N'Respaldo creado con sufijo ' + @sufijo;
SELECT 'contenedor_factura' AS tabla, COUNT(*) AS filas FROM dbo.contenedor_factura
UNION ALL SELECT 'contenedor', COUNT(*) FROM dbo.contenedor
UNION ALL SELECT 'contenedor_detalle', COUNT(*) FROM dbo.contenedor_detalle
UNION ALL SELECT 'plan_traccion_semanal', COUNT(*) FROM dbo.plan_traccion_semanal
UNION ALL SELECT 'plan_traccion_detalle', COUNT(*) FROM dbo.plan_traccion_detalle
UNION ALL SELECT 'contenedor_pn_conversion (se conserva)', COUNT(*) FROM dbo.contenedor_pn_conversion;
