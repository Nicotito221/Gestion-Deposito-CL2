DECLARE @pieza VARCHAR(30) = '67781-0K100-C0';
DECLARE @desde DATE = '2026-12-01';
DECLARE @hasta DATE = '2026-12-31';
DECLARE @clave VARCHAR(30) = REPLACE(REPLACE(@pieza, '-', ''), ' ', '');

IF OBJECT_ID('tempdb..#uso') IS NOT NULL DROP TABLE #uso;

WITH v AS (
    SELECT TOP 1 id_version
    FROM dbo.bom_version
    ORDER BY es_vigente DESC, id_version DESC
),
camino AS (
    SELECT
        e.id_version,
        e.id_producto_raiz,
        e.id_hijo AS pieza,
        e.id_padre AS padre_directo,
        e.nivel AS nivel_pieza,
        e.id_hijo AS actual,
        e.id_padre AS padre_actual,
        e.nivel AS nivel_actual,
        e.cantidad AS cantidad_en_padre,
        CAST(e.cantidad AS DECIMAL(38, 6)) AS factor
    FROM dbo.bom_estructura e
    JOIN v ON v.id_version = e.id_version
    WHERE REPLACE(REPLACE(e.id_hijo, '-', ''), ' ', '') = @clave

    UNION ALL

    SELECT
        c.id_version,
        c.id_producto_raiz,
        c.pieza,
        c.padre_directo,
        c.nivel_pieza,
        e.id_hijo,
        e.id_padre,
        e.nivel,
        c.cantidad_en_padre,
        CAST(c.factor * e.cantidad AS DECIMAL(38, 6))
    FROM camino c
    JOIN dbo.bom_estructura e
        ON e.id_version = c.id_version
       AND e.id_producto_raiz = c.id_producto_raiz
       AND e.id_hijo = c.padre_actual
       AND e.nivel = c.nivel_actual - 1
    WHERE c.nivel_actual > 1
),
pedido AS (
    SELECT
        p.id_producto,
        SUM(p.cantidad_planificada) AS cantidad_pedida
    FROM dbo.produccion_planificada p
    WHERE p.fecha >= @desde
      AND p.fecha < @hasta
    GROUP BY p.id_producto
)
SELECT
    c.id_producto_raiz AS columna_b,
    c.actual AS columna_c,
    c.padre_directo,
    c.nivel_pieza,
    c.cantidad_en_padre,
    c.factor AS factor_por_set,
    COALESCE(pe.cantidad_pedida, 0) AS pedido_set,
    COALESCE(pe.cantidad_pedida, 0) * c.factor AS consumo
INTO #uso
FROM camino c
LEFT JOIN pedido pe ON pe.id_producto = c.id_producto_raiz
WHERE c.nivel_actual = 1
OPTION (MAXRECURSION 20);

SELECT
    sd.lista_sd AS columna_a_sd,
    u.columna_b,
    COALESCE(mb.nombre, '') AS descripcion_b,
    u.columna_c,
    COALESCE(mc.nombre, '') AS descripcion_c,
    u.padre_directo,
    COALESCE(mp.nombre, '') AS descripcion_padre_directo,
    u.nivel_pieza,
    u.cantidad_en_padre,
    u.factor_por_set,
    u.pedido_set,
    u.consumo
FROM #uso u
LEFT JOIN dbo.material mb ON mb.id_material = u.columna_b
LEFT JOIN dbo.material mc ON mc.id_material = u.columna_c
LEFT JOIN dbo.material mp ON mp.id_material = u.padre_directo
OUTER APPLY (
    SELECT STRING_AGG(s.codigo_sd, ', ') AS lista_sd
    FROM dbo.bom_sd_set s
    WHERE s.id_set = u.columna_b
) sd
ORDER BY u.consumo DESC, u.columna_b, u.columna_c;

SELECT
    SUM(u.consumo) AS consumo_total_pieza,
    COUNT(DISTINCT u.columna_b) AS sets_donde_aparece,
    COUNT(DISTINCT CASE WHEN u.pedido_set > 0
        THEN u.columna_b END) AS sets_con_pedido
FROM #uso u;

DROP TABLE #uso;
