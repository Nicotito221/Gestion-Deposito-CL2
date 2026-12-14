-- Migracion 29: ventana de contenedores activos por origen.
-- Un contenedor cuya ETA es anterior a (hoy - ventana_dias) se considera ya utilizado y deja de mostrarse.
-- Los origenes sin fila usan 365 dias. Motor: SQL Server. Idempotente.

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID(N'dbo.contenedor_origen_ventana', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.contenedor_origen_ventana (
        origen VARCHAR(50) NOT NULL PRIMARY KEY,
        ventana_dias INT NOT NULL,
        fecha_actualizacion DATETIME2 NOT NULL DEFAULT (CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)),
        CONSTRAINT CK_contenedor_origen_ventana_dias CHECK (ventana_dias BETWEEN 1 AND 3650)
    );
END;
GO

IF NOT EXISTS (SELECT 1 FROM dbo.schema_migration WHERE version = '29')
    INSERT INTO dbo.schema_migration (version, descripcion) VALUES ('29', 'Ventana de contenedores activos por origen');
GO
