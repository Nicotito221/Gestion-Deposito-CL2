-- Migracion 26: todos los valores por defecto de fecha y hora pasan a hora argentina (UTC-3).
-- Reemplaza SYSUTCDATETIME(), GETUTCDATE(), GETDATE() y SYSDATETIME() en los DEFAULT de dbo.
-- Motor: SQL Server. Es idempotente: se puede ejecutar mas de una vez.

SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

IF OBJECT_ID(N'dbo.schema_migration', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.schema_migration (
        version VARCHAR(20) NOT NULL PRIMARY KEY,
        descripcion VARCHAR(200) NOT NULL,
        aplicado_en DATETIME2(0) NOT NULL DEFAULT (CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2))
    );
END
GO

SET XACT_ABORT ON;
BEGIN TRAN;

DECLARE @ahora_ar NVARCHAR(100) = N'CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), ''-03:00'') AS DATETIME2)';
DECLARE @sql NVARCHAR(MAX) = N'';

SELECT @sql = @sql
    + N'ALTER TABLE ' + QUOTENAME(s.name) + N'.' + QUOTENAME(t.name) + N' DROP CONSTRAINT ' + QUOTENAME(dc.name) + N';'
    + N'ALTER TABLE ' + QUOTENAME(s.name) + N'.' + QUOTENAME(t.name) + N' ADD CONSTRAINT ' + QUOTENAME(dc.name)
    + N' DEFAULT ' + REPLACE(REPLACE(REPLACE(REPLACE(LOWER(dc.definition),
          N'sysutcdatetime()', @ahora_ar),
          N'getutcdate()', @ahora_ar),
          N'getdate()', @ahora_ar),
          N'sysdatetime()', @ahora_ar)
    + N' FOR ' + QUOTENAME(c.name) + N';'
FROM sys.default_constraints dc
JOIN sys.tables t ON t.object_id = dc.parent_object_id
JOIN sys.schemas s ON s.schema_id = t.schema_id
JOIN sys.columns c ON c.object_id = dc.parent_object_id AND c.column_id = dc.parent_column_id
WHERE s.name = N'dbo'
  AND (
      LOWER(dc.definition) LIKE N'%sysutcdatetime()%'
      OR LOWER(dc.definition) LIKE N'%getutcdate()%'
      OR LOWER(dc.definition) LIKE N'%getdate()%'
      OR LOWER(dc.definition) LIKE N'%sysdatetime()%'
  );

EXEC sp_executesql @sql;

IF NOT EXISTS (SELECT 1 FROM dbo.schema_migration WHERE version = '26')
    INSERT INTO dbo.schema_migration (version, descripcion) VALUES ('26', 'Valores por defecto de fecha en hora argentina');

COMMIT TRAN;
GO
