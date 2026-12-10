IF COL_LENGTH('dbo.bom_extension', 'es_baja') IS NULL
    ALTER TABLE dbo.bom_extension ADD es_baja BIT NOT NULL CONSTRAINT DF_bom_extension_es_baja DEFAULT 0;
GO

IF EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'CK_bom_extension_cantidad')
    ALTER TABLE dbo.bom_extension DROP CONSTRAINT CK_bom_extension_cantidad;
GO

ALTER TABLE dbo.bom_extension WITH CHECK
    ADD CONSTRAINT CK_bom_extension_cantidad CHECK (es_baja = 1 OR cantidad > 0);
GO
