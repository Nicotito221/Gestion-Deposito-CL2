-- ============================================================================
-- 09_planificacion_contenedores.sql
-- Módulo de Planificación de Tracción de Contenedores e Importaciones
-- Motor: Microsoft SQL Server (T-SQL)
-- ============================================================================

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
SET NOCOUNT ON;
GO

-- 1. TABLA: contenedor_pn_conversion
-- Mapeo de Part Numbers de factura al catálogo interno de materiales BOM
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'contenedor_pn_conversion')
BEGIN
    CREATE TABLE dbo.contenedor_pn_conversion (
        id_conversion INT IDENTITY(1,1) PRIMARY KEY,
        pn_factura VARCHAR(100) NOT NULL,
        id_material VARCHAR(100) NULL,
        sd VARCHAR(50) NULL,
        origen VARCHAR(50) NULL,
        activo BIT NOT NULL DEFAULT 1,
        fecha_creacion DATETIME2 NOT NULL DEFAULT (CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)),
        fecha_actualizacion DATETIME2 NULL,
        CONSTRAINT UQ_contenedor_pn_factura UNIQUE (pn_factura)
    );
    CREATE NONCLUSTERED INDEX IX_contenedor_pn_material ON dbo.contenedor_pn_conversion(id_material);
END;
GO

-- 2. TABLA: contenedor_factura
-- Cabecera de facturas de comercio exterior y estado documental/arribo
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'contenedor_factura')
BEGIN
    CREATE TABLE dbo.contenedor_factura (
        id_factura INT IDENTITY(1,1) PRIMARY KEY,
        numero_factura VARCHAR(100) NOT NULL UNIQUE,
        origen VARCHAR(50) NULL,
        fecha_arribo_pais DATE NULL,
        arribada BIT NOT NULL DEFAULT 0,
        estado_tracking VARCHAR(255) NULL DEFAULT 'PENDIENTE',
        vessel VARCHAR(150) NULL,
        orden_compra VARCHAR(100) NULL,
        observaciones VARCHAR(255) NULL,
        fecha_creacion DATETIME2 NOT NULL DEFAULT (CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)),
        fecha_actualizacion DATETIME2 NULL
    );
    CREATE NONCLUSTERED INDEX IX_contenedor_factura_arribada ON dbo.contenedor_factura(arribada, fecha_arribo_pais);
END;
GO

-- 3. TABLA: contenedor
-- Registro unitario de contenedores asociados a facturas
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'contenedor')
BEGIN
    CREATE TABLE dbo.contenedor (
        id_contenedor INT IDENTITY(1,1) PRIMARY KEY,
        numero_contenedor VARCHAR(100) NOT NULL,
        codigo_secundario VARCHAR(100) NULL,
        id_factura INT NOT NULL FOREIGN KEY REFERENCES dbo.contenedor_factura(id_factura),
        origen VARCHAR(50) NULL,
        estado_operativo VARCHAR(50) NOT NULL DEFAULT 'DISPONIBLE',
        fecha_creacion DATETIME2 NOT NULL DEFAULT (CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)),
        fecha_actualizacion DATETIME2 NULL,
        CONSTRAINT UQ_contenedor_numero UNIQUE (numero_contenedor),
        CONSTRAINT CK_contenedor_estado CHECK (estado_operativo IN ('DISPONIBLE', 'PLANIFICADO', 'RECIBIDO', 'CANCELADO'))
    );
    CREATE NONCLUSTERED INDEX IX_contenedor_factura ON dbo.contenedor(id_factura);
END;
GO

-- 4. TABLA: contenedor_detalle
-- Packing list multi-referencia por contenedor
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'contenedor_detalle')
BEGIN
    CREATE TABLE dbo.contenedor_detalle (
        id_detalle INT IDENTITY(1,1) PRIMARY KEY,
        id_contenedor INT NOT NULL FOREIGN KEY REFERENCES dbo.contenedor(id_contenedor) ON DELETE CASCADE,
        pn_factura VARCHAR(100) NOT NULL,
        id_material VARCHAR(100) NULL,
        cantidad DECIMAL(18,4) NOT NULL,
        fecha_creacion DATETIME2 NOT NULL DEFAULT (CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)),
        CONSTRAINT CK_contenedor_detalle_cantidad CHECK (cantidad >= 0)
    );
    CREATE NONCLUSTERED INDEX IX_contenedor_detalle_contenedor ON dbo.contenedor_detalle(id_contenedor);
    CREATE NONCLUSTERED INDEX IX_contenedor_detalle_material ON dbo.contenedor_detalle(id_material);
END;
GO

-- 5. TABLAS: plan_traccion_semanal y plan_traccion_detalle
-- Cabecera y detalle de planes semanales de tracción a planta
IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'plan_traccion_semanal')
BEGIN
    CREATE TABLE dbo.plan_traccion_semanal (
        id_plan INT IDENTITY(1,1) PRIMARY KEY,
        anio INT NOT NULL,
        semana INT NOT NULL,
        fecha_inicio_semana DATE NOT NULL,
        fecha_fin_semana DATE NOT NULL,
        estado VARCHAR(20) NOT NULL DEFAULT 'Borrador',
        id_usuario_creacion INT NULL FOREIGN KEY REFERENCES dbo.usuario(id_usuario),
        id_usuario_confirmacion INT NULL FOREIGN KEY REFERENCES dbo.usuario(id_usuario),
        fecha_creacion DATETIME2 NOT NULL DEFAULT (CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)),
        fecha_confirmacion DATETIME2 NULL,
        CONSTRAINT UQ_plan_semanal_anio_semana UNIQUE (anio, semana),
        CONSTRAINT CK_plan_semanal_estado CHECK (estado IN ('Borrador', 'Confirmado'))
    );
END;
GO

IF NOT EXISTS (SELECT 1 FROM sys.tables WHERE name = 'plan_traccion_detalle')
BEGIN
    CREATE TABLE dbo.plan_traccion_detalle (
        id_plan_detalle INT IDENTITY(1,1) PRIMARY KEY,
        id_plan INT NOT NULL FOREIGN KEY REFERENCES dbo.plan_traccion_semanal(id_plan) ON DELETE CASCADE,
        id_contenedor INT NOT NULL FOREIGN KEY REFERENCES dbo.contenedor(id_contenedor),
        fecha_asignada DATE NOT NULL,
        dia_semana INT NOT NULL,
        orden_dia INT NOT NULL DEFAULT 1,
        observaciones VARCHAR(255) NULL,
        CONSTRAINT CK_plan_detalle_dia CHECK (dia_semana BETWEEN 1 AND 5),
        CONSTRAINT CK_plan_detalle_orden CHECK (orden_dia BETWEEN 1 AND 3),
        CONSTRAINT UQ_plan_contenedor_semana UNIQUE (id_plan, id_contenedor)
    );
    CREATE NONCLUSTERED INDEX IX_plan_detalle_fecha ON dbo.plan_traccion_detalle(fecha_asignada);
END;
GO
