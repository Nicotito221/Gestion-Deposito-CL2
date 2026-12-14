-- Migracion 25: trazabilidad de stock, arribos, ingresos, planificacion y calendario.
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

IF NOT EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID(N'dbo.auditoria') AND name = N'detalle'
      AND TYPE_NAME(user_type_id) = N'nvarchar' AND max_length = 2000
)
    ALTER TABLE dbo.auditoria ALTER COLUMN detalle NVARCHAR(1000) NULL;
GO

SET XACT_ABORT ON;
BEGIN TRAN;

DECLARE @drop_checks NVARCHAR(MAX) = N'';
SELECT @drop_checks = @drop_checks + N'ALTER TABLE dbo.auditoria DROP CONSTRAINT ' + QUOTENAME(cc.name) + N';'
FROM sys.check_constraints cc
WHERE cc.parent_object_id = OBJECT_ID(N'dbo.auditoria')
  AND (
      COL_NAME(cc.parent_object_id, cc.parent_column_id) IN (N'entidad', N'tipo_evento')
      OR cc.name IN (N'CK_auditoria_entidad', N'CK_auditoria_tipo_evento')
  );
EXEC sp_executesql @drop_checks;

ALTER TABLE dbo.auditoria ADD CONSTRAINT CK_auditoria_entidad CHECK (entidad IN (
    'pedido', 'remito', 'conteo', 'stock', 'material', 'proveedor',
    'producto', 'bom', 'produccion', 'importacion', 'etiqueta_qr', 'sistema',
    'ingreso', 'arribo', 'rundown', 'calendario', 'contenedor'
));
ALTER TABLE dbo.auditoria ADD CONSTRAINT CK_auditoria_tipo_evento CHECK (tipo_evento IN (
    'login', 'solicitud', 'preparacion', 'despacho', 'entrega', 'aprobacion',
    'anulacion', 'modificacion', 'conteo', 'ajuste', 'ingreso_proveedor',
    'escaneo_qr', 'importacion',
    'alta', 'recepcion', 'recepcion_incompleta', 'eliminacion', 'stock_inicial',
    'calendario', 'plan_semanal'
));

COMMIT TRAN;
GO

IF EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_auditoria_ent' AND object_id = OBJECT_ID(N'dbo.auditoria'))
    DROP INDEX IX_auditoria_ent ON dbo.auditoria;
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_auditoria_entidad' AND object_id = OBJECT_ID(N'dbo.auditoria'))
    CREATE INDEX IX_auditoria_entidad ON dbo.auditoria (entidad, id_entidad, fecha DESC);
GO

IF NOT EXISTS (SELECT 1 FROM dbo.schema_migration WHERE version = '25')
    INSERT INTO dbo.schema_migration (version, descripcion) VALUES ('25', 'Trazabilidad: eventos de auditoria ampliados');
GO
