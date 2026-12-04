-- Migracion 27: la demanda a terceros distingue despachos de stock de seguridad.
-- El stock de seguridad suma a la orden de suministro pero no al consumo del rundown ni a los pedidos.
-- Motor: SQL Server. Es idempotente: se puede ejecutar mas de una vez.

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

SET XACT_ABORT ON;
BEGIN TRAN;

IF COL_LENGTH('dbo.demanda_despacho', 'tipo') IS NULL
    ALTER TABLE dbo.demanda_despacho ADD tipo VARCHAR(20) NOT NULL
        CONSTRAINT DF_demanda_despacho_tipo DEFAULT ('despacho') WITH VALUES;

COMMIT TRAN;
GO

SET XACT_ABORT ON;
BEGIN TRAN;

IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = N'CK_demanda_despacho_tipo' AND parent_object_id = OBJECT_ID(N'dbo.demanda_despacho'))
    ALTER TABLE dbo.demanda_despacho ADD CONSTRAINT CK_demanda_despacho_tipo CHECK (tipo IN ('despacho', 'stock_seguridad'));

IF EXISTS (
    SELECT 1 FROM sys.key_constraints kc
    WHERE kc.name = N'UQ_demanda_despacho' AND kc.parent_object_id = OBJECT_ID(N'dbo.demanda_despacho')
      AND NOT EXISTS (
          SELECT 1 FROM sys.index_columns ic
          JOIN sys.columns c ON c.object_id = ic.object_id AND c.column_id = ic.column_id
          WHERE ic.object_id = kc.parent_object_id AND ic.index_id = kc.unique_index_id AND c.name = N'tipo'
      )
)
    ALTER TABLE dbo.demanda_despacho DROP CONSTRAINT UQ_demanda_despacho;

IF NOT EXISTS (SELECT 1 FROM sys.key_constraints WHERE name = N'UQ_demanda_despacho' AND parent_object_id = OBJECT_ID(N'dbo.demanda_despacho'))
    ALTER TABLE dbo.demanda_despacho ADD CONSTRAINT UQ_demanda_despacho UNIQUE (id_producto, empresa_destino, anio, mes, tipo);

IF NOT EXISTS (SELECT 1 FROM dbo.schema_migration WHERE version = '27')
    INSERT INTO dbo.schema_migration (version, descripcion) VALUES ('27', 'Demanda de stock de seguridad');

COMMIT TRAN;
GO
