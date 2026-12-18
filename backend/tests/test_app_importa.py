def test_la_aplicacion_se_importa_completa():
    import app.main

    assert app.main.app.routes
