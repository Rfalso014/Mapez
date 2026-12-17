"""Pruebas rápidas (v4.2): la mitad de las pruebas en unos 3 minutos, para comprobar enseguida un cambio pequeño.

    python tests/rapidas.py

Son los archivos de pruebas que tardan menos de ~25 s cada uno (medido el 25/11/2026 con la batería entera: 447 de 876
pruebas en ~3 min, frente a ~29 min de todas).  Las que abren muchas veces el navegador contra el sitio de prueba
(test_integracion*, test_v39_pagos…) se quedan fuera: ANTES DE SUBIR un cambio hay que pasar SIEMPRE todas:

    python -m unittest discover -s tests
"""

import os
import sys
import time
import unittest

RAPIDAS = [
    "test_almacen", "test_flujo", "test_gui", "test_gui_v23", "test_nuevas", "test_plantillas", "test_programador",
    "test_secretos", "test_v23", "test_v30", "test_v31", "test_v32", "test_v33", "test_v34", "test_v34_correo",
    "test_v35_diseno", "test_v361_tareas", "test_v37_archivo", "test_v37_avisos", "test_v37_instalador", "test_v38_erp",
    "test_v39_actualizar", "test_v39_interfaz", "test_v39_menu", "test_v39_periodos", "test_v44_facturas", "test_v44_facturas_sola",
]


def main():
    carpeta = os.path.dirname(os.path.abspath(__file__))
    for ruta in (carpeta, os.path.dirname(carpeta)):
        if ruta not in sys.path:
            sys.path.insert(0, ruta)
    os.chdir(carpeta)
    inicio = time.monotonic()
    suite = unittest.defaultTestLoader.loadTestsFromNames(RAPIDAS)
    res = unittest.TextTestRunner(verbosity=1).run(suite)
    print("Pruebas rápidas: %d en %.0f s. Antes de subir, pasa TODAS: python -m unittest discover -s tests" % (
        res.testsRun, time.monotonic() - inicio))
    return 0 if res.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
