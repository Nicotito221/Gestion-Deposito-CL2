IF COL_LENGTH('dbo.regla_traccion_origen', 'cantidad_min') IS NULL
BEGIN
    ALTER TABLE dbo.regla_traccion_origen ADD cantidad_min INT NULL;
END;
GO

IF NOT EXISTS (SELECT 1 FROM sys.check_constraints WHERE name = 'CK_regla_traccion_minimo')
BEGIN
    ALTER TABLE dbo.regla_traccion_origen
        ADD CONSTRAINT CK_regla_traccion_minimo
        CHECK (cantidad_min IS NULL OR (periodo = 'DIARIO' AND cantidad_min >= 0 AND cantidad_min <= cantidad_max));
END;
GO
