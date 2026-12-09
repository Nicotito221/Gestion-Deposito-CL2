IF OBJECT_ID('dbo.regla_traccion_origen', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.regla_traccion_origen (
        id_regla INT IDENTITY(1,1) PRIMARY KEY,
        origen VARCHAR(50) NOT NULL,
        periodo VARCHAR(10) NOT NULL,
        cantidad_max INT NOT NULL,
        fecha_actualizacion DATETIME2 NOT NULL DEFAULT (CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)),
        CONSTRAINT UQ_regla_traccion_origen UNIQUE (origen, periodo),
        CONSTRAINT CK_regla_traccion_periodo CHECK (periodo IN ('DIARIO', 'SEMANAL', 'MENSUAL')),
        CONSTRAINT CK_regla_traccion_cantidad CHECK (cantidad_max > 0)
    );

    INSERT INTO dbo.regla_traccion_origen (origen, periodo, cantidad_max)
    VALUES ('TH', 'DIARIO', 3), ('TH', 'SEMANAL', 12);
END;
GO
