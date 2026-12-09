-- Migracion 24: los ingresos pendientes (facturas de proveedor) se proyectan en el rundown en su fecha estimada.
-- Motor: SQL Server. Es idempotente: se puede ejecutar mas de una vez.

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID(N'dbo.schema_migration', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.schema_migration (
        version VARCHAR(20) NOT NULL PRIMARY KEY,
        descripcion VARCHAR(200) NOT NULL,
        aplicado_en DATETIME2(0) NOT NULL DEFAULT (SYSDATETIME())
    );
END
GO

IF COL_LENGTH('dbo.ingreso_material', 'fecha_estimada_llegada') IS NULL
    ALTER TABLE dbo.ingreso_material ADD fecha_estimada_llegada DATE NULL;
IF COL_LENGTH('dbo.ingreso_material', 'tipo_via') IS NULL
    ALTER TABLE dbo.ingreso_material ADD tipo_via VARCHAR(20) NULL;
GO

IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_rta_clave' AND object_id = OBJECT_ID(N'dbo.rundown_transito_arribo'))
    DROP INDEX UX_rta_clave ON dbo.rundown_transito_arribo;
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_rta_clave_factura' AND object_id = OBJECT_ID(N'dbo.rundown_transito_arribo'))
BEGIN
    IF EXISTS (
        SELECT 1 FROM dbo.rundown_transito_arribo
        GROUP BY id_proveedor, id_material, fecha_eta, tipo_via, destino, estado, factura_numero HAVING COUNT(*) > 1
    )
        PRINT 'AVISO: hay arribos en transito duplicados en rundown_transito_arribo. No se creo UX_rta_clave_factura; depurar (consultas/duplicados_rundown.sql) y volver a ejecutar.';
    ELSE
        CREATE UNIQUE INDEX UX_rta_clave_factura
            ON dbo.rundown_transito_arribo (id_proveedor, id_material, fecha_eta, tipo_via, destino, estado, factura_numero);
END
GO

SET XACT_ABORT ON;
IF NOT EXISTS (SELECT 1 FROM dbo.schema_migration WHERE version = '24')
BEGIN
    BEGIN TRAN;

    DECLARE @pendientes TABLE (
        id_ingreso INT NOT NULL,
        id_proveedor INT NOT NULL,
        id_material VARCHAR(50) NOT NULL,
        fecha_eta DATE NOT NULL,
        tipo_via VARCHAR(30) NOT NULL,
        po_numero VARCHAR(50) NULL,
        factura_numero VARCHAR(50) NULL,
        cantidad DECIMAL(18,4) NOT NULL,
        observacion VARCHAR(255) NULL,
        id_transito INT NULL,
        PRIMARY KEY (id_ingreso, id_material)
    );

    INSERT INTO @pendientes (
        id_ingreso, id_proveedor, id_material, fecha_eta, tipo_via, po_numero, factura_numero, cantidad, observacion
    )
    SELECT
        im.id_ingreso,
        im.id_proveedor,
        imd.id_material,
        COALESCE(im.fecha_estimada_llegada, im.fecha_emision),
        COALESCE(im.tipo_via, 'Local'),
        NULLIF(LTRIM(RTRIM(im.orden_compra)), ''),
        LTRIM(RTRIM(im.numero_factura)),
        SUM(imd.cantidad_facturada - ISNULL(imd.cantidad_recibida, 0)),
        CASE WHEN im.tipo_via IS NULL THEN 'Vía no informada (migración 24)'
             ELSE 'Factura ' + LTRIM(RTRIM(im.numero_factura)) + ' pendiente de recepción' END
    FROM dbo.ingreso_material im
    INNER JOIN dbo.ingreso_material_detalle imd ON imd.id_ingreso = im.id_ingreso
    WHERE im.estado IN ('pendiente', 'parcial')
      AND imd.cantidad_facturada - ISNULL(imd.cantidad_recibida, 0) > 0
      AND COALESCE(im.fecha_estimada_llegada, im.fecha_emision) IS NOT NULL
      AND NOT EXISTS (
          SELECT 1 FROM dbo.rundown_transito_arribo a
          WHERE a.id_proveedor = im.id_proveedor
            AND a.id_material = imd.id_material
            AND a.destino = 'total'
            AND a.estado = 'planificado'
            AND LTRIM(RTRIM(ISNULL(a.factura_numero, ''))) = LTRIM(RTRIM(ISNULL(im.numero_factura, '')))
      )
    GROUP BY im.id_ingreso, im.id_proveedor, imd.id_material, im.fecha_estimada_llegada, im.fecha_emision,
             im.tipo_via, im.orden_compra, im.numero_factura;

    UPDATE p
    SET id_transito = (
        SELECT TOP 1 a.id_transito
        FROM dbo.rundown_transito_arribo a
        WHERE a.id_proveedor = p.id_proveedor
          AND a.id_material = p.id_material
          AND a.destino = 'total'
          AND a.estado = 'planificado'
          AND LTRIM(RTRIM(ISNULL(a.factura_numero, ''))) = ''
          AND LTRIM(RTRIM(ISNULL(a.po_numero, ''))) = p.po_numero
        ORDER BY a.id_transito DESC
    )
    FROM @pendientes p
    WHERE p.po_numero IS NOT NULL;

    WITH repetidos AS (
        SELECT id_transito, ROW_NUMBER() OVER (PARTITION BY id_transito ORDER BY id_ingreso) AS orden
        FROM @pendientes
        WHERE id_transito IS NOT NULL
    )
    UPDATE repetidos SET id_transito = NULL WHERE orden > 1;

    UPDATE a
    SET factura_numero = p.factura_numero,
        po_numero = p.po_numero,
        cantidad = p.cantidad,
        fecha_eta = p.fecha_eta,
        tipo_via = p.tipo_via
    FROM dbo.rundown_transito_arribo a
    INNER JOIN @pendientes p ON p.id_transito = a.id_transito;

    INSERT INTO dbo.rundown_transito_arribo (
        id_proveedor, id_material, fecha_eta, tipo_via, po_numero, factura_numero,
        cantidad, observacion, estado, destino
    )
    SELECT id_proveedor, id_material, fecha_eta, tipo_via, po_numero, factura_numero,
           cantidad, observacion, 'planificado', 'total'
    FROM @pendientes
    WHERE id_transito IS NULL;

    INSERT INTO dbo.schema_migration (version, descripcion)
    VALUES ('24', 'Ingresos pendientes proyectados en el rundown');

    COMMIT TRAN;
END
GO
