-- Migracion 35: un contenedor no puede estar en dos planes de traccion Confirmados.
-- Motor: SQL Server. Es idempotente: se puede ejecutar mas de una vez.
-- Antes de aplicarla, revisar si ya hay duplicados (si los hay, el trigger rechaza cualquier cambio sobre esos contenedores):
--   SELECT pd.id_contenedor FROM dbo.plan_traccion_detalle pd
--   JOIN dbo.plan_traccion_semanal ps ON ps.id_plan = pd.id_plan AND ps.estado = 'Confirmado'
--   GROUP BY pd.id_contenedor HAVING COUNT(DISTINCT pd.id_plan) > 1;

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

CREATE OR ALTER TRIGGER dbo.TR_plan_traccion_detalle_confirmado_unico
ON dbo.plan_traccion_detalle
AFTER INSERT, UPDATE
AS
BEGIN
    SET NOCOUNT ON;
    IF EXISTS (
        SELECT 1
        FROM dbo.plan_traccion_detalle pd
        INNER JOIN dbo.plan_traccion_semanal ps ON ps.id_plan = pd.id_plan AND ps.estado = 'Confirmado'
        WHERE pd.id_contenedor IN (SELECT id_contenedor FROM inserted)
        GROUP BY pd.id_contenedor
        HAVING COUNT(DISTINCT pd.id_plan) > 1
    )
        THROW 51035, N'Un contenedor no puede quedar confirmado en dos planes de traccion.', 1;
END;
GO

CREATE OR ALTER TRIGGER dbo.TR_plan_traccion_semanal_confirmado_unico
ON dbo.plan_traccion_semanal
AFTER UPDATE
AS
BEGIN
    SET NOCOUNT ON;
    IF NOT UPDATE(estado)
        RETURN;
    IF EXISTS (
        SELECT 1
        FROM dbo.plan_traccion_detalle pd
        INNER JOIN dbo.plan_traccion_semanal ps ON ps.id_plan = pd.id_plan AND ps.estado = 'Confirmado'
        WHERE pd.id_contenedor IN (
            SELECT d.id_contenedor
            FROM dbo.plan_traccion_detalle d
            INNER JOIN inserted i ON i.id_plan = d.id_plan
            WHERE i.estado = 'Confirmado'
        )
        GROUP BY pd.id_contenedor
        HAVING COUNT(DISTINCT pd.id_plan) > 1
    )
        THROW 51035, N'Un contenedor no puede quedar confirmado en dos planes de traccion.', 1;
END;
GO

IF OBJECT_ID(N'dbo.schema_migration', N'U') IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM dbo.schema_migration WHERE version = '35')
    INSERT INTO dbo.schema_migration (version, descripcion) VALUES ('35', 'Contenedor confirmado en un solo plan');
GO
