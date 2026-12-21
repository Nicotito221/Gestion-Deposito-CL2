SET NOCOUNT ON;
SET XACT_ABORT ON;

DECLARE @activar TABLE (id_parametro INT PRIMARY KEY, id_material VARCHAR(50) NOT NULL);

INSERT INTO @activar (id_parametro, id_material)
SELECT rpm.id_parametro, rpm.id_material
FROM dbo.rundown_parametro_material rpm
JOIN dbo.proveedor p ON p.id_proveedor = rpm.id_proveedor
JOIN dbo.material m ON m.id_material = rpm.id_material
WHERE rpm.activo = 1
  AND ISNULL(p.deposito_en_planta, 0) = 0
  AND COALESCE(rpm.en_cl2, m.en_cl2, 0) = 0;

SELECT COUNT(*) AS materiales_a_activar FROM @activar;

BEGIN TRAN;

UPDATE rpm SET en_cl2 = 1
FROM dbo.rundown_parametro_material rpm
JOIN @activar a ON a.id_parametro = rpm.id_parametro;

UPDATE m SET en_cl2 = 1
FROM dbo.material m
WHERE m.id_material IN (SELECT id_material FROM @activar);

SELECT COUNT(*) AS quedan_sin_cl2
FROM dbo.rundown_parametro_material rpm
JOIN dbo.proveedor p ON p.id_proveedor = rpm.id_proveedor
JOIN dbo.material m ON m.id_material = rpm.id_material
WHERE rpm.activo = 1
  AND ISNULL(p.deposito_en_planta, 0) = 0
  AND COALESCE(rpm.en_cl2, m.en_cl2, 0) = 0;

COMMIT;
