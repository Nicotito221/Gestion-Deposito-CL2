IF COL_LENGTH('dbo.contenedor', 'fecha_eta') IS NULL
BEGIN
    ALTER TABLE dbo.contenedor ADD fecha_eta DATE NULL;
END;
GO
