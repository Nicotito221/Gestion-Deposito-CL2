-- Migracion 23: correccion del rundown. Estructura que antes se creaba en tiempo de ejecucion,
-- tipos DECIMAL(9,2), fecha_stock_inicial como cierre, integridad, indices y unicidades.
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

-- Estructura: proveedor
IF COL_LENGTH('dbo.proveedor', 'dias_alerta_rojo') IS NULL
    ALTER TABLE dbo.proveedor ADD dias_alerta_rojo DECIMAL(9,2) NULL DEFAULT 5.0;
IF COL_LENGTH('dbo.proveedor', 'dias_alerta_amarillo') IS NULL
    ALTER TABLE dbo.proveedor ADD dias_alerta_amarillo DECIMAL(9,2) NULL DEFAULT 15.0;
IF COL_LENGTH('dbo.proveedor', 'deposito_en_planta') IS NULL
    ALTER TABLE dbo.proveedor ADD deposito_en_planta BIT NOT NULL DEFAULT 0;
IF COL_LENGTH('dbo.proveedor', 'doh_sugerido_planta') IS NULL
    ALTER TABLE dbo.proveedor ADD doh_sugerido_planta DECIMAL(9,2) NOT NULL DEFAULT 1.0;
GO

-- Estructura: rundown_parametro_material
IF COL_LENGTH('dbo.rundown_parametro_material', 'stock_inicial_planta') IS NULL
    ALTER TABLE dbo.rundown_parametro_material ADD stock_inicial_planta DECIMAL(18,4) NOT NULL DEFAULT 0.0000;
IF COL_LENGTH('dbo.rundown_parametro_material', 'stock_inicial_total') IS NULL
    ALTER TABLE dbo.rundown_parametro_material ADD stock_inicial_total DECIMAL(18,4) NOT NULL DEFAULT 0.0000;
IF COL_LENGTH('dbo.rundown_parametro_material', 'doh_sugerido_planta') IS NULL
    ALTER TABLE dbo.rundown_parametro_material ADD doh_sugerido_planta DECIMAL(9,2) NULL;
IF COL_LENGTH('dbo.rundown_parametro_material', 'tipo_empaque') IS NULL
    ALTER TABLE dbo.rundown_parametro_material ADD tipo_empaque VARCHAR(50) NOT NULL DEFAULT 'pallet';
IF COL_LENGTH('dbo.rundown_parametro_material', 'unidad_por_bulto') IS NULL
    ALTER TABLE dbo.rundown_parametro_material ADD unidad_por_bulto DECIMAL(18,4) NULL;
IF COL_LENGTH('dbo.rundown_parametro_material', 'bultos_por_pallet') IS NULL
    ALTER TABLE dbo.rundown_parametro_material ADD bultos_por_pallet INT NULL;
IF COL_LENGTH('dbo.rundown_parametro_material', 'en_cl2') IS NULL
    ALTER TABLE dbo.rundown_parametro_material ADD en_cl2 BIT NULL;
IF COL_LENGTH('dbo.rundown_parametro_material', 'id_seccion') IS NULL
    ALTER TABLE dbo.rundown_parametro_material ADD id_seccion INT NULL;
GO

IF NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = N'FK_rpm_seccion')
    ALTER TABLE dbo.rundown_parametro_material
        ADD CONSTRAINT FK_rpm_seccion FOREIGN KEY (id_seccion) REFERENCES dbo.rundown_seccion (id_seccion);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_rpm_seccion' AND object_id = OBJECT_ID(N'dbo.rundown_parametro_material'))
    CREATE INDEX IX_rpm_seccion ON dbo.rundown_parametro_material (id_seccion) WHERE id_seccion IS NOT NULL;
GO

-- Estructura: rundown_transito_arribo
IF COL_LENGTH('dbo.rundown_transito_arribo', 'estado') IS NULL
    ALTER TABLE dbo.rundown_transito_arribo
        ADD estado VARCHAR(30) NOT NULL
            CONSTRAINT DF_rundown_transito_arribo_estado DEFAULT 'planificado'
            CONSTRAINT CK_rundown_transito_arribo_estado CHECK (estado IN ('planificado', 'confirmado'));
IF COL_LENGTH('dbo.rundown_transito_arribo', 'destino') IS NULL
    ALTER TABLE dbo.rundown_transito_arribo
        ADD destino VARCHAR(10) NOT NULL
            CONSTRAINT DF_rundown_transito_arribo_destino DEFAULT 'total'
            CONSTRAINT CK_rundown_transito_arribo_destino CHECK (destino IN ('total', 'planta'));
GO

-- Estructura: rundown_diario
IF OBJECT_ID(N'dbo.rundown_diario', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.rundown_diario (
        id_material VARCHAR(50) NOT NULL FOREIGN KEY REFERENCES dbo.material(id_material),
        fecha DATE NOT NULL,
        stock_teorico_inicio DECIMAL(18,4) NOT NULL,
        conteo_real DECIMAL(18,4) NULL,
        desvio DECIMAL(18,4) NULL,
        consumo_estimado DECIMAL(18,4) NULL DEFAULT 0,
        consumo_real DECIMAL(18,4) NULL,
        entregas_recibidas DECIMAL(18,4) NULL DEFAULT 0,
        produccion_dia_siguiente DECIMAL(18,4) NULL DEFAULT 0,
        cantidad_sugerida_pedir DECIMAL(18,4) NULL DEFAULT 0,
        cantidad_editada_pedir DECIMAL(18,4) NULL,
        id_conteo INT NULL FOREIGN KEY REFERENCES dbo.conteo(id_conteo),
        id_pedido_generado INT NULL FOREIGN KEY REFERENCES dbo.pedido(id_pedido),
        semana_produccion_cargada DATE NULL,
        fecha_actualizacion DATETIME2 NULL DEFAULT SYSDATETIME(),
        id_usuario_actualizacion INT NOT NULL FOREIGN KEY REFERENCES dbo.usuario(id_usuario),
        CONSTRAINT PK_rundown_diario PRIMARY KEY (id_material, fecha)
    );
END
GO

IF OBJECT_ID(N'dbo.rundown_diario', N'U') IS NOT NULL
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM sys.foreign_key_columns fkc
        WHERE fkc.parent_object_id = OBJECT_ID(N'dbo.rundown_diario')
          AND fkc.referenced_object_id = OBJECT_ID(N'dbo.conteo')
    )
    BEGIN
        IF EXISTS (SELECT 1 FROM dbo.rundown_diario d WHERE d.id_conteo IS NOT NULL AND NOT EXISTS (SELECT 1 FROM dbo.conteo c WHERE c.id_conteo = d.id_conteo))
            PRINT 'AVISO: rundown_diario tiene id_conteo huerfanos. No se creo FK_rundown_diario_conteo; depurar y volver a ejecutar.';
        ELSE
            ALTER TABLE dbo.rundown_diario ADD CONSTRAINT FK_rundown_diario_conteo FOREIGN KEY (id_conteo) REFERENCES dbo.conteo (id_conteo);
    END

    IF NOT EXISTS (
        SELECT 1 FROM sys.foreign_key_columns fkc
        WHERE fkc.parent_object_id = OBJECT_ID(N'dbo.rundown_diario')
          AND fkc.referenced_object_id = OBJECT_ID(N'dbo.pedido')
    )
    BEGIN
        IF EXISTS (SELECT 1 FROM dbo.rundown_diario d WHERE d.id_pedido_generado IS NOT NULL AND NOT EXISTS (SELECT 1 FROM dbo.pedido p WHERE p.id_pedido = d.id_pedido_generado))
            PRINT 'AVISO: rundown_diario tiene id_pedido_generado huerfanos. No se creo FK_rundown_diario_pedido; depurar y volver a ejecutar.';
        ELSE
            ALTER TABLE dbo.rundown_diario ADD CONSTRAINT FK_rundown_diario_pedido FOREIGN KEY (id_pedido_generado) REFERENCES dbo.pedido (id_pedido);
    END

    IF NOT EXISTS (
        SELECT 1 FROM sys.foreign_key_columns fkc
        WHERE fkc.parent_object_id = OBJECT_ID(N'dbo.rundown_diario')
          AND fkc.referenced_object_id = OBJECT_ID(N'dbo.usuario')
    )
    BEGIN
        IF EXISTS (SELECT 1 FROM dbo.rundown_diario d WHERE NOT EXISTS (SELECT 1 FROM dbo.usuario u WHERE u.id_usuario = d.id_usuario_actualizacion))
            PRINT 'AVISO: rundown_diario tiene id_usuario_actualizacion huerfanos. No se creo FK_rundown_diario_usuario; depurar y volver a ejecutar.';
        ELSE
            ALTER TABLE dbo.rundown_diario ADD CONSTRAINT FK_rundown_diario_usuario FOREIGN KEY (id_usuario_actualizacion) REFERENCES dbo.usuario (id_usuario);
    END
END
GO

-- Estructura: proveedor_seccion
IF OBJECT_ID(N'dbo.proveedor_seccion', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.proveedor_seccion (
        id_proveedor INT NOT NULL,
        id_seccion INT NOT NULL,
        CONSTRAINT PK_proveedor_seccion PRIMARY KEY (id_proveedor, id_seccion),
        CONSTRAINT FK_proveedor_seccion_proveedor FOREIGN KEY (id_proveedor) REFERENCES dbo.proveedor (id_proveedor),
        CONSTRAINT FK_proveedor_seccion_seccion FOREIGN KEY (id_seccion) REFERENCES dbo.rundown_seccion (id_seccion)
    );

    CREATE INDEX IX_proveedor_seccion_seccion ON dbo.proveedor_seccion (id_seccion);
END
GO

-- Tipos: FLOAT pasa a DECIMAL(9,2) conservando nulabilidad y el default (se recrea con el mismo nombre y valor)
SET XACT_ABORT ON;
DECLARE @cols TABLE (n INT IDENTITY(1,1), tabla SYSNAME, columna SYSNAME);
INSERT INTO @cols (tabla, columna) VALUES
    ('proveedor', 'dias_alerta_rojo'),
    ('proveedor', 'dias_alerta_amarillo'),
    ('proveedor', 'doh_sugerido_planta'),
    ('rundown_parametro_material', 'doh_sugerido_planta');

DECLARE @i INT = 1, @max INT = (SELECT COUNT(*) FROM @cols);
DECLARE @tabla SYSNAME, @col SYSNAME, @df SYSNAME, @def NVARCHAR(MAX), @nulo BIT, @sql NVARCHAR(MAX);

WHILE @i <= @max
BEGIN
    SELECT @tabla = tabla, @col = columna FROM @cols WHERE n = @i;
    SET @df = NULL; SET @def = NULL; SET @nulo = NULL;

    SELECT @nulo = c.is_nullable, @df = d.name, @def = d.definition
    FROM sys.columns c
    LEFT JOIN sys.default_constraints d ON d.parent_object_id = c.object_id AND d.parent_column_id = c.column_id
    WHERE c.object_id = OBJECT_ID('dbo.' + QUOTENAME(@tabla))
      AND c.name = @col
      AND TYPE_NAME(c.user_type_id) = 'float';

    IF @nulo IS NOT NULL
    BEGIN
        BEGIN TRAN;
        IF @df IS NOT NULL
        BEGIN
            SET @sql = N'ALTER TABLE dbo.' + QUOTENAME(@tabla) + N' DROP CONSTRAINT ' + QUOTENAME(@df);
            EXEC (@sql);
        END

        SET @sql = N'ALTER TABLE dbo.' + QUOTENAME(@tabla) + N' ALTER COLUMN ' + QUOTENAME(@col)
                 + N' DECIMAL(9,2) ' + CASE WHEN @nulo = 1 THEN N'NULL' ELSE N'NOT NULL' END;
        EXEC (@sql);

        IF @df IS NOT NULL
        BEGIN
            SET @sql = N'ALTER TABLE dbo.' + QUOTENAME(@tabla) + N' ADD CONSTRAINT ' + QUOTENAME(@df)
                     + N' DEFAULT ' + @def + N' FOR ' + QUOTENAME(@col);
            EXEC (@sql);
        END
        COMMIT TRAN;
    END

    SET @i += 1;
END
GO

-- Datos que solo pueden correr una vez
SET XACT_ABORT ON;
IF NOT EXISTS (SELECT 1 FROM dbo.schema_migration WHERE version = '23')
BEGIN
    BEGIN TRAN;

    -- fecha_stock_inicial era una apertura y pasa a ser un cierre
    UPDATE dbo.rundown_parametro_material
    SET fecha_stock_inicial = DATEADD(day, -1, fecha_stock_inicial)
    WHERE fecha_stock_inicial IS NOT NULL;

    UPDATE dbo.rundown_parametro_material
    SET fecha_stock_inicial = DATEADD(day, -1, DATEFROMPARTS(YEAR(GETDATE()), MONTH(GETDATE()), 1))
    WHERE fecha_stock_inicial IS NULL;

    -- Meses con detalle diario que no quedaron registrados en plan_mes_diario
    IF OBJECT_ID(N'dbo.plan_mes_diario', N'U') IS NOT NULL
        INSERT INTO dbo.plan_mes_diario (anio, mes, id_importacion)
        SELECT m.anio, m.mes, m.id_importacion
        FROM (
            SELECT YEAR(pp.fecha) AS anio, MONTH(pp.fecha) AS mes, MAX(pp.id_importacion) AS id_importacion
            FROM dbo.produccion_planificada pp
            INNER JOIN dbo.importacion_archivo ia ON ia.id_importacion = pp.id_importacion
            WHERE ia.nombre_archivo NOT LIKE 'Plan Semanal%'
            GROUP BY YEAR(pp.fecha), MONTH(pp.fecha)
            HAVING COUNT(DISTINCT pp.fecha) >= 2
        ) m
        WHERE NOT EXISTS (SELECT 1 FROM dbo.plan_mes_diario pmd WHERE pmd.anio = m.anio AND pmd.mes = m.mes);

    INSERT INTO dbo.schema_migration (version, descripcion)
    VALUES ('23', 'Rundown: estructura, DECIMAL(9,2), fecha_stock_inicial como cierre y backfill de plan_mes_diario');

    COMMIT TRAN;
END
GO

-- Integridad de rundown_stock_ajuste
IF NOT EXISTS (SELECT 1 FROM sys.foreign_keys WHERE name = N'FK_rsa_parametro')
BEGIN
    IF EXISTS (
        SELECT 1 FROM dbo.rundown_stock_ajuste a
        WHERE NOT EXISTS (SELECT 1 FROM dbo.rundown_parametro_material p WHERE p.id_parametro = a.id_parametro)
    )
        PRINT 'AVISO: hay ajustes de stock huerfanos en rundown_stock_ajuste. No se creo FK_rsa_parametro; depurar y volver a ejecutar.';
    ELSE
        ALTER TABLE dbo.rundown_stock_ajuste
            ADD CONSTRAINT FK_rsa_parametro FOREIGN KEY (id_parametro) REFERENCES dbo.rundown_parametro_material (id_parametro);
END
GO

IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_rsa_tipo_stock' AND parent_object_id = OBJECT_ID(N'dbo.rundown_stock_ajuste'))
BEGIN
    IF EXISTS (SELECT 1 FROM dbo.rundown_stock_ajuste WHERE tipo_stock NOT IN ('total', 'planta'))
        PRINT 'AVISO: hay tipo_stock invalidos en rundown_stock_ajuste. No se creo CK_rsa_tipo_stock; depurar y volver a ejecutar.';
    ELSE
        ALTER TABLE dbo.rundown_stock_ajuste
            ADD CONSTRAINT CK_rsa_tipo_stock CHECK (tipo_stock IN ('total', 'planta'));
END
GO

-- Indices
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_rsa_prov_fecha' AND object_id = OBJECT_ID(N'dbo.rundown_stock_ajuste'))
    CREATE INDEX IX_rsa_prov_fecha ON dbo.rundown_stock_ajuste (id_proveedor, fecha)
        INCLUDE (id_parametro, tipo_stock, stock_ajustado);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_rsa_mat_tipo_fecha' AND object_id = OBJECT_ID(N'dbo.rundown_stock_ajuste'))
    CREATE INDEX IX_rsa_mat_tipo_fecha ON dbo.rundown_stock_ajuste (id_material, tipo_stock, fecha DESC);
GO

-- Unicidades (solo si los datos actuales las cumplen)
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_rta_clave' AND object_id = OBJECT_ID(N'dbo.rundown_transito_arribo'))
   AND NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_rta_clave_factura' AND object_id = OBJECT_ID(N'dbo.rundown_transito_arribo'))
BEGIN
    IF EXISTS (
        SELECT 1 FROM dbo.rundown_transito_arribo
        GROUP BY id_proveedor, id_material, fecha_eta, tipo_via, destino HAVING COUNT(*) > 1
    )
        PRINT 'AVISO: hay arribos en transito duplicados en rundown_transito_arribo. No se creo UX_rta_clave; depurar (consultas/duplicados_rundown.sql) y volver a ejecutar.';
    ELSE
        CREATE UNIQUE INDEX UX_rta_clave ON dbo.rundown_transito_arribo (id_proveedor, id_material, fecha_eta, tipo_via, destino);
END
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'UX_rpsl_clave' AND object_id = OBJECT_ID(N'dbo.rundown_plan_semanal_linea'))
BEGIN
    IF EXISTS (
        SELECT 1 FROM dbo.rundown_plan_semanal_linea
        GROUP BY id_seccion, sd, fecha HAVING COUNT(*) > 1
    )
        PRINT 'AVISO: hay filas duplicadas en rundown_plan_semanal_linea. No se creo UX_rpsl_clave; depurar (consultas/duplicados_rundown.sql) y volver a ejecutar.';
    ELSE
        CREATE UNIQUE INDEX UX_rpsl_clave ON dbo.rundown_plan_semanal_linea (id_seccion, sd, fecha);
END
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_rpm_material_activo' AND object_id = OBJECT_ID('dbo.rundown_parametro_material'))
BEGIN
    IF EXISTS (
        SELECT id_material FROM dbo.rundown_parametro_material WHERE activo = 1
        GROUP BY id_material HAVING COUNT(*) > 1
    )
        PRINT 'AVISO: hay materiales con mas de un parametro activo en rundown_parametro_material. No se creo UX_rpm_material_activo; depurar (consultas/duplicados_rundown.sql) y volver a ejecutar.';
    ELSE
        CREATE UNIQUE INDEX UX_rpm_material_activo ON dbo.rundown_parametro_material (id_material) WHERE activo = 1;
END
GO
