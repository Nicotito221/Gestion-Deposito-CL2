-- Migracion 28: contenedor_factura.estado_tracking pasa de VARCHAR(50) a VARCHAR(255).
-- El V-T Shipment trae estados con comentarios largos (ej.: "ARRIVED. PASO DEL 29/09 AL 06/10 POR SKIP DEL PUERTO ...").
-- Motor: SQL Server. Es idempotente: se puede ejecutar mas de una vez.

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

SET XACT_ABORT ON;
BEGIN TRAN;

IF EXISTS (
    SELECT 1 FROM sys.columns
    WHERE object_id = OBJECT_ID(N'dbo.contenedor_factura')
      AND name = N'estado_tracking'
      AND max_length < 255
)
    ALTER TABLE dbo.contenedor_factura ALTER COLUMN estado_tracking VARCHAR(255) NULL;

IF NOT EXISTS (SELECT 1 FROM dbo.schema_migration WHERE version = '28')
    INSERT INTO dbo.schema_migration (version, descripcion) VALUES ('28', 'estado_tracking de contenedor_factura a VARCHAR(255)');

COMMIT TRAN;
GO
