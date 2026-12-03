import pyodbc

from app.core.time import get_argentina_now_naive


def aplicar_ingreso_confirmado(
    cursor: pyodbc.Cursor,
    id_material: str,
    cantidad: float,
    dep_en_planta: bool,
    id_usuario: int,
    observacion: str,
) -> None:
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
