"""Pruebas de la v4.3: el portal de pagos ya trae la lista «Localidad» sin mapear (26/11/2026).

El usuario vio que en otras computadoras, en «📅 Programar…», no salía «Todas las opciones de «Localidad»»: al grabar
el reporte nunca se toca esa lista (la página ya trae una localidad), así que el reporte no tenía el paso, y mapear la
página no siempre la detectaba bien.  Ahora el bot reconoce el portal y añade el paso solo.

La página de imitación del portal (`sitio_prueba/pagos_consulta.html`, en 127.0.0.1) tiene los mismos campos; para
estas pruebas se añade la huella de 127.0.0.1 a las del portal.  La dirección real del portal no se escribe en ninguna
parte (el repositorio es público): solo su huella.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for ruta in (RAIZ, os.path.join(RAIZ, "tests")):
    if ruta not in sys.path:
        sys.path.insert(0, ruta)

import bot  # noqa: E402
from test_integracion import BaseIntegracion  # noqa: E402
from test_servidor_ui import BaseApi  # noqa: E402
from webbot import sitios  # noqa: E402
from webbot.almacen import Almacen  # noqa: E402
from webbot.flujo import Flujo, Paso  # noqa: E402

COMERCIOS = ["TIENDA CENTRO 10000000001", "TIENDA NORTE 10000000002", "TIENDA SUR II 10000000003",
             "TIENDA PLAYA 10000000004", "TIENDA AEROPUERTO 10000000005"]
CON_PRUEBA = mock.patch.object(sitios, "HUELLAS_PORTAL_PAGOS", sitios.HUELLAS_PORTAL_PAGOS | {sitios.huella("127.0.0.1")})


def grabado(base="http://127.0.0.1:1/", con_fechas=True, clics_lista=()):
    """Un reporte como los que se graban en el portal: entrar, menú, fechas (con los clics del calendario
    desactivados) y PDF / Excel.  Sin la lista «Localidad» (no se toca al grabar)."""
    url = base + "pagos_consulta.html"
    pasos = [Paso("abrir_url", url=url),
             Paso("clic", selectores=['a:text-is("Consultas")'], objetivo="Consultas"),
             Paso("clic", selectores=["#Statements_NCF"], objetivo="Comprobante Fiscal")]
    pasos += [Paso(**c) for c in clics_lista]
    if con_fechas:
        pasos += [Paso("clic", selectores=['.datepicker-days td:text-is("1")'], objetivo="1", desactivado=True),
                  Paso("escribir", selectores=["#DateFrom"], objetivo="DateFrom", valor="01/10/2026", fecha_directa=True),
                  Paso("escribir", selectores=["#DateTo"], objetivo="DateTo", valor="31/10/2026", fecha_directa=True)]
    pasos += [Paso("descargar", selectores=["#PDFButton"], objetivo="PDF"),
              Paso("descargar", selectores=["#ExcelButton"], objetivo="Excel", nombre="{reporte}{ext}")]
    return Flujo(nombre="Pagina de pagos", url=url, pasos=pasos)


class TestCompletar(unittest.TestCase):
    def setUp(self):
        CON_PRUEBA.start()
        self.addCleanup(CON_PRUEBA.stop)

    def test_la_huella_y_no_la_direccion(self):
        self.assertEqual(len(sitios.HUELLAS_PORTAL_PAGOS - {sitios.huella("127.0.0.1")}), 1)
        self.assertEqual(sitios.huella("EJEMPLO.test "), sitios.huella("ejemplo.test"))
        import re
        with open(sitios.__file__, encoding="utf-8") as f:
            palabras = set(re.findall(r"[A-Za-z0-9.-]+\.[A-Za-z]{2,}", f.read()))
        self.assertFalse([p for p in palabras if sitios.huella(p) in sitios.HUELLAS_PORTAL_PAGOS],
                         "la dirección del portal no va escrita en el código (solo su huella)")

    def test_anade_la_lista_antes_de_las_fechas(self):
        f = grabado()
        texto = sitios.completar(f)
        self.assertEqual(texto, "se añadió la lista «Localidad» (paso 5)")    # (detrás del clic del calendario)
        p = f.pasos[4]
        self.assertEqual((p.tipo, p.selectores, p.objetivo, p.filtro, p.estrategia, p.valor),
                         ("elegir_opcion", ["#LocationIdlabel"], "Localidad", "Localidad", "fija", ""))
        self.assertTrue(p.sin_valor(), "sin elegir nada se salta: la página deja la que trae, como al grabar")
        self.assertEqual(f.pasos[5].selectores, ["#DateFrom"])
        self.assertEqual(f.problemas(), [])
        self.assertEqual(sitios.completar(f), "", "una sola vez")

    def test_sin_fechas_va_antes_de_los_botones(self):
        f = grabado(con_fechas=False)
        sitios.completar(f)
        self.assertEqual([p.tipo for p in f.pasos[3:5]], ["elegir_opcion", "descargar"])

    def test_los_clics_grabados_en_la_lista_se_desactivan_y_se_queda_la_elegida(self):
        f = grabado(clics_lista=[
            {"tipo": "clic", "selectores": ["#LocationIdlabel"], "objetivo": COMERCIOS[0]},
            {"tipo": "clic", "selectores": ['#LocationIddropdown label:text-is("%s")' % COMERCIOS[1]],
             "objetivo": COMERCIOS[1]}])
        texto = sitios.completar(f)
        self.assertIn("se desactivaron 2 clic", texto)
        p = f.pasos[3]
        self.assertEqual((p.tipo, p.valor), ("elegir_opcion", COMERCIOS[1]))
        self.assertTrue(f.pasos[4].desactivado and f.pasos[5].desactivado)

    def test_otras_paginas_no_se_tocan(self):
        f = grabado(base="http://otra.ejemplo.test/")
        self.assertEqual(sitios.completar(f), "")
        self.assertFalse(any(p.tipo == "elegir_opcion" for p in f.pasos))
        g = Flujo(nombre="Solo entrar", url="http://127.0.0.1:1/pagos_consulta.html",
                  pasos=[Paso("abrir_url", url="http://127.0.0.1:1/pagos_consulta.html")])
        self.assertEqual(sitios.completar(g), "", "si no llega a la consulta, no es el reporte de la lista")

    def test_si_ya_la_tiene_aunque_desactivada_no_se_anade_otra(self):
        f = grabado()
        f.pasos.insert(3, Paso("elegir_opcion", selectores=["#LocationIdlabel"], objetivo="Localidad",
                               estrategia="cada_una", desactivado=True))
        self.assertEqual(sitios.completar(f), "")


class TestAlGuardar(unittest.TestCase):
    def setUp(self):
        CON_PRUEBA.start()
        self.addCleanup(CON_PRUEBA.stop)
        self.tmp = tempfile.mkdtemp(prefix="botweb_v43_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.alm = Almacen(os.path.join(self.tmp, "b.db"))
        self.addCleanup(self.alm.cerrar)

    def tiene_lista(self, rid):
        return any(p.tipo == "elegir_opcion" for p in self.alm.cargar_flujo(rid).pasos)

    def test_al_grabar_o_importar_ya_la_trae(self):
        self.assertTrue(self.tiene_lista(self.alm.guardar(grabado())))
        ruta = os.path.join(self.tmp, "r.json")
        g = grabado()
        g.nombre = "Importado"
        g.guardar(ruta)
        self.assertTrue(self.tiene_lista(self.alm.importar_archivo(ruta)))

    def test_los_ya_guardados_la_ganan_una_vez_con_copia(self):
        rid = self.alm.guardar(Flujo(nombre="Pagina de pagos", url="http://x/"))
        # un reporte guardado con una versión anterior (sin la lista), escrito tal cual en la base de datos
        with self.alm._transaccion() as c:
            c.execute("UPDATE reportes SET flujo = ? WHERE id = ?", (grabado().a_json(), rid))
        self.assertFalse(self.tiene_lista(rid))
        mensajes = bot.migrar_reportes(self.alm)
        self.assertTrue(any("se añadió la lista «Localidad»" in m and "Programar" in m for m in mensajes), mensajes)
        self.assertTrue(self.tiene_lista(rid))
        versiones = self.alm.versiones(rid)
        self.assertTrue(any("página conocida" in (v.get("motivo") or "") for v in versiones), versiones)
        self.assertFalse(any("Localidad" in m for m in bot.migrar_reportes(self.alm)), "solo una vez")


class TestProgramarYaLaEnsena(BaseApi):
    def test_programar_ensena_todas_las_opciones_sin_mapear(self):
        with CON_PRUEBA:
            rid = self.alm.guardar(grabado())
            v = self.api("GET", "reportes/%d/cada_mes" % rid)
        self.assertIsNotNone(v["lista"])
        self.assertEqual(v["lista"]["nombre"], "Localidad")
        self.assertFalse(v["lista"]["activo"], "de entrada, como se grabó (una localidad)")


class TestDeVerdad(BaseIntegracion):
    """Con la página de imitación: el reporte grabado (sin la lista) baja una; con «Todas» marcado, las cinco."""

    def setUp(self):
        super().setUp()
        CON_PRUEBA.start()
        self.addCleanup(CON_PRUEBA.stop)

    def preparar(self):
        f = grabado(base=self.base)
        f.pasos = [p for p in f.pasos if p.tipo != "clic"]          # (la imitación no tiene el menú de la izquierda)
        f.pasos = [p for p in f.pasos if "#PDFButton" not in p.selectores]
        f.opciones.update(timeout_paso=15, timeout_descarga=30, pausa_entre_pasos=0)
        self.assertTrue(sitios.completar(f))
        return f

    def test_como_se_grabo_baja_la_que_trae_la_pagina(self):
        r = self.ejecutar(self.preparar())
        self.assertTrue(r.ok, self.leer_log(r))
        self.assertEqual([os.path.basename(a) for a in r.archivos], ["Pagina de pagos.xls"])

    def test_con_todas_marcado_baja_las_cinco(self):
        f = self.preparar()
        lista = next(p for p in f.pasos if p.tipo == "elegir_opcion")
        lista.estrategia = "cada_una"                               # lo que hace la casilla de «Programar…»
        r = self.ejecutar(f)
        self.assertTrue(r.ok, self.leer_log(r))
        self.assertEqual(sorted(os.path.basename(a) for a in r.archivos),
                         sorted("Pagina de pagos - %s.xls" % c for c in COMERCIOS))


if __name__ == "__main__":
    unittest.main()
