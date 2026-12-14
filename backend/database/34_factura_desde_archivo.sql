IF COL_LENGTH('dbo.contenedor', 'factura_desde_archivo') IS NULL
BEGIN
    ALTER TABLE dbo.contenedor
        ADD factura_desde_archivo BIT NOT NULL
        CONSTRAINT DF_contenedor_factura_desde_archivo DEFAULT (0);
END;
GO

IF COL_LENGTH('dbo.contenedor_detalle', 'numero_factura') IS NULL
BEGIN
    ALTER TABLE dbo.contenedor_detalle ADD numero_factura VARCHAR(100) NULL;
END;
GO
