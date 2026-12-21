from typing import List, Optional, Tuple

import pyodbc

from app.core.time import get_argentina_now_naive

SQL_EN_CL2 = """
    SELECT COALESCE(
        (SELECT TOP 1 rpm.en_cl2 FROM dbo.rundown_parametro_material rpm
         WHERE rpm.id_material = m.id_material AND rpm.activo = 1
         ORDER BY CASE WHEN rpm.en_cl2 IS NULL THEN 1 ELSE 0 END, rpm.id_parametro DESC),
        m.en_cl2, 0)
    FROM dbo.material m
    WHERE m.id_material = ?
"""


def material_en_cl2(cursor: pyodbc.Cursor, id_material: str) -> bool:
    cursor.execute(SQL_EN_CL2, (id_material,))
    fila = cursor.fetchone()
    return bool(fila[0]) if fila and fila[0] is not None else False


def va_directo_a_planta(cursor: pyodbc.Cursor, id_material: str, dep_proveedor: bool) -> bool:
    return dep_proveedor or not material_en_cl2(cursor, id_material)


def aplicar_ingreso_confirmado(
    cursor: pyodbc.Cursor,
    id_material: str,
    cantidad: float,
    dep_en_planta: bool,
    id_usuario: int,
    observacion: str,
) -> None:
    dep_en_planta = va_directo_a_planta(cursor, id_material, dep_en_planta)
    columna = "stock_planta" if dep_en_planta else "stock_actual"
    cursor.execute(
        f"SELECT {columna} FROM dbo.stock_deposito WITH (UPDLOCK, HOLDLOCK) WHERE id_material = ?",
        (id_material,),
    )
    fila = cursor.fetchone()
    stock_anterior = float(fila[0] or 0.0) if fila else 0.0
    stock_posterior = max(0.0, round(stock_anterior + cantidad, 2))
    ahora = get_argentina_now_naive()

    if fila:
        cursor.execute(
            f"UPDATE dbo.stock_deposito SET {columna} = ?, fecha_actualizacion = ? WHERE id_material = ?",
            (stock_posterior, ahora, id_material),
        )
    elif dep_en_planta:
        cursor.execute(
            """
            INSERT INTO dbo.stock_deposito (id_material, stock_actual, stock_planta, stock_warehouse, fecha_actualizacion)
            VALUES (?, 0.0, ?, 0.0, ?)
            """,
            (id_material, stock_posterior, ahora),
        )
    else:
        cursor.execute(
            "INSERT INTO dbo.stock_deposito (id_material, stock_actual, fecha_actualizacion) VALUES (?, ?, ?)",
            (id_material, stock_posterior, ahora),
        )

    cursor.execute(
        """
        INSERT INTO dbo.movimiento_stock (
            id_material, tipo, cantidad, stock_anterior, stock_posterior, id_usuario, fecha, observacion
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            id_material,
            "ingreso_proveedor" if cantidad > 0 else "ajuste_manual",
            cantidad,
            stock_anterior,
            stock_posterior,
            id_usuario,
            ahora,
            observacion,
        ),
    )


def signo_stock(tipo_via: str) -> float:
    return -1.0 if tipo_via == "AjusteScrap" else 1.0


def efecto_stock_confirmado(estado: str, cantidad: float, tipo_via: str) -> float:
    return cantidad * signo_stock(tipo_via) if estado == "confirmado" else 0.0


def delta_confirmado(
    borrados: List[Tuple[str, float, str]],
    anterior: Optional[Tuple[str, float, str]],
    nuevo_estado: str,
    nueva_cantidad: float,
    tipo_via: str,
) -> float:
    delta = -sum(efecto_stock_confirmado(e, c, v) for e, c, v in borrados)
    if anterior is not None:
        delta -= efecto_stock_confirmado(*anterior)
    return delta + efecto_stock_confirmado(nuevo_estado, nueva_cantidad, tipo_via)
