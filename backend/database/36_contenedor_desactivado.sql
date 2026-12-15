-- Migracion 36: contenedores desactivados a mano (no cuentan para la planificacion).
-- Motor: SQL Server. Es idempotente: se puede ejecutar mas de una vez.
-- Las importaciones (V-T Shipment, Inbound Plan, Packing List) no tocan estas columnas.

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF COL_LENGTH(N'dbo.contenedor', N'desactivado') IS NULL
    ALTER TABLE dbo.contenedor ADD desactivado BIT NOT NULL CONSTRAINT DF_contenedor_desactivado DEFAULT 0;
GO
IF COL_LENGTH(N'dbo.contenedor', N'motivo_desactivado') IS NULL
    ALTER TABLE dbo.contenedor ADD motivo_desactivado VARCHAR(30) NULL;
GO
IF COL_LENGTH(N'dbo.contenedor', N'detalle_desactivado') IS NULL
    ALTER TABLE dbo.contenedor ADD detalle_desactivado VARCHAR(255) NULL;
GO
IF COL_LENGTH(N'dbo.contenedor', N'id_usuario_desactivo') IS NULL
    ALTER TABLE dbo.contenedor ADD id_usuario_desactivo INT NULL;
GO
IF COL_LENGTH(N'dbo.contenedor', N'fecha_desactivado') IS NULL
    ALTER TABLE dbo.contenedor ADD fecha_desactivado DATETIME2 NULL;
GO

IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_contenedor_motivo_desactivado')
    ALTER TABLE dbo.contenedor ADD CONSTRAINT CK_contenedor_motivo_desactivado
        CHECK (motivo_desactivado IS NULL OR motivo_desactivado IN ('YA_TRACCIONADO', 'RETENIDO', 'OTRO'));
GO

IF OBJECT_ID(N'dbo.schema_migration', N'U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM dbo.schema_migration WHERE version = '36')
    INSERT INTO dbo.schema_migration (version, descripcion) VALUES ('36', 'Contenedores desactivados a mano');
GO
