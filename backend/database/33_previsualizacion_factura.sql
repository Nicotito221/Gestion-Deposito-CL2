IF OBJECT_ID('dbo.contenedor_previsualizacion_factura', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.contenedor_previsualizacion_factura (
        id_previsualizacion INT IDENTITY(1,1) PRIMARY KEY,
        id_factura INT NOT NULL,
        fecha DATE NOT NULL,
        id_usuario INT NULL,
        fecha_actualizacion DATETIME2 NOT NULL DEFAULT (CAST(SWITCHOFFSET(SYSDATETIMEOFFSET(), '-03:00') AS DATETIME2)),
        CONSTRAINT UQ_previsualizacion_factura UNIQUE (id_factura),
        CONSTRAINT FK_previsualizacion_factura FOREIGN KEY (id_factura)
            REFERENCES dbo.contenedor_factura (id_factura) ON DELETE CASCADE
    );
    CREATE INDEX IX_previsualizacion_factura_fecha ON dbo.contenedor_previsualizacion_factura (fecha);
END;
GO
