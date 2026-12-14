IF COL_LENGTH('dbo.plan_traccion_semanal', 'origen') IS NULL
BEGIN
    ALTER TABLE dbo.plan_traccion_semanal ADD origen VARCHAR(50) NULL;
END;
GO

IF EXISTS (
    SELECT 1 FROM sys.key_constraints
    WHERE name = 'UQ_plan_semanal_anio_semana' AND parent_object_id = OBJECT_ID('dbo.plan_traccion_semanal')
)
BEGIN
    ALTER TABLE dbo.plan_traccion_semanal DROP CONSTRAINT UQ_plan_semanal_anio_semana;
END;
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE name = 'UX_plan_semanal_anio_semana_origen' AND object_id = OBJECT_ID('dbo.plan_traccion_semanal')
)
BEGIN
    CREATE UNIQUE INDEX UX_plan_semanal_anio_semana_origen
        ON dbo.plan_traccion_semanal (anio, semana, origen);
END;
GO

IF EXISTS (
    SELECT 1 FROM sys.check_constraints
    WHERE name = 'CK_plan_detalle_orden' AND parent_object_id = OBJECT_ID('dbo.plan_traccion_detalle')
)
BEGIN
    ALTER TABLE dbo.plan_traccion_detalle DROP CONSTRAINT CK_plan_detalle_orden;
    ALTER TABLE dbo.plan_traccion_detalle ADD CONSTRAINT CK_plan_detalle_orden CHECK (orden_dia >= 1);
END;
GO
