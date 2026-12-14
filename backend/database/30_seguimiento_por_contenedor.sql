-- Migracion 30: el seguimiento del V-T Shipment (ETA, estado, vessel) pasa a guardarse por contenedor.
-- Una factura puede tener contenedores con estados o ETAs distintos (embarques partidos, cancelaciones parciales).
-- Tambien: indices de planes por contenedor, entidad 'contenedor' en auditoria y baja de IX_contenedor_eta.
-- Motor: SQL Server. Idempotente.

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF COL_LENGTH('dbo.contenedor', 'fecha_eta_shipment') IS NULL
    ALTER TABLE dbo.contenedor ADD fecha_eta_shipment DATE NULL;
IF COL_LENGTH('dbo.contenedor', 'estado_tracking') IS NULL
    ALTER TABLE dbo.contenedor ADD estado_tracking VARCHAR(255) NULL;
IF COL_LENGTH('dbo.contenedor', 'vessel') IS NULL
    ALTER TABLE dbo.contenedor ADD vessel VARCHAR(150) NULL;
GO

IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_contenedor_eta' AND object_id = OBJECT_ID(N'dbo.contenedor'))
    DROP INDEX IX_contenedor_eta ON dbo.contenedor;
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_plan_detalle_contenedor' AND object_id = OBJECT_ID(N'dbo.plan_traccion_detalle'))
    CREATE NONCLUSTERED INDEX IX_plan_detalle_contenedor ON dbo.plan_traccion_detalle (id_contenedor) INCLUDE (id_plan, fecha_asignada);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_plan_semanal_estado' AND object_id = OBJECT_ID(N'dbo.plan_traccion_semanal'))
    CREATE NONCLUSTERED INDEX IX_plan_semanal_estado ON dbo.plan_traccion_semanal (estado) INCLUDE (anio, semana, origen);
GO

SET XACT_ABORT ON;
BEGIN TRAN;

DECLARE @drop_checks NVARCHAR(MAX) = N'';
SELECT @drop_checks = @drop_checks + N'ALTER TABLE dbo.auditoria DROP CONSTRAINT ' + QUOTENAME(cc.name) + N';'
FROM sys.check_constraints cc
WHERE cc.parent_object_id = OBJECT_ID(N'dbo.auditoria')
  AND cc.name = N'CK_auditoria_entidad';
EXEC sp_executesql @drop_checks;

ALTER TABLE dbo.auditoria ADD CONSTRAINT CK_auditoria_entidad CHECK (entidad IN (
    'pedido', 'remito', 'conteo', 'stock', 'material', 'proveedor',
    'producto', 'bom', 'produccion', 'importacion', 'etiqueta_qr', 'sistema',
    'ingreso', 'arribo', 'rundown', 'calendario', 'contenedor'
));

IF NOT EXISTS (SELECT 1 FROM dbo.schema_migration WHERE version = '30')
    INSERT INTO dbo.schema_migration (version, descripcion) VALUES ('30', 'Seguimiento V-T Shipment por contenedor');

COMMIT TRAN;
GO
