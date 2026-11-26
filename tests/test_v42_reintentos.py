"""Pruebas de la v4.2: lo que el usuario vio en su historial (25/11/2026).

1. «Reintentar lo que faltó»: de una descarga grande (todas las localidades, varios meses) en la que fallaron unas
   cuantas o se paró a medias, se repite SOLO lo que faltó, no todo.
2. Si se cierra la ventana del navegador a medias, el bot se para enseguida diciendo eso (antes seguía fallando opción a
   opción: «La pestaña 1 ya está cerrada» tres veces seguidas).
3. Aviso ANTES de que una tarea programada falle por una contraseña que falta o que la página ya rechazó.
4. Una tarea programada que falla vuelve a intentar sola lo que faltó, un rato después.
5. Con varias tarjetas de red, se elige bien en cuál se reciben los errores de otras computadoras (y se puede cambiar).

No se usan la base de datos real, el llavero de Windows, tareas de Windows ni la red: todo en carpetas temporales, con
el sitio de prueba local y dobles.
"""

import datetime
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for ruta in (RAIZ, os.path.join(RAIZ, "tests")):
    if ruta not in sys.path:
        sys.path.insert(0, ruta)

import bot  # noqa: E402
from test_integracion import BaseIntegracion  # noqa: E402
from test_servidor_ui import BaseApi  # noqa: E402
from webbot import avisos, lote, puente, reintento, revisar_accesos, secretos  # noqa: E402
from webbot.almacen import Almacen  # noqa: E402
from webbot.ejecutor import ResultadoEjecucion  # noqa: E402
from webbot.flujo import Flujo, Paso  # noqa: E402

COMERCIOS = ["TIENDA CENTRO 10000000001", "TIENDA NORTE 10000000002", "TIENDA SUR II 10000000003",
             "TIENDA PLAYA 10000000004", "TIENDA AEROPUERTO 10000000005"]
D = datetime.date


def _resultado(ok=False, error="", reintento=None, detenido=False, archivos=()):
    r = ResultadoEjecucion()
    r.ok, r.error, r.detenido = ok, error, detenido
    r.reintento = list(reintento or [])
    r.archivos = list(archivos)
    return r


def _flujo_lista():
    f = Flujo(nombre="Pagos", url="http://127.0.0.1/", pasos=[
        Paso("abrir_url", url="http://127.0.0.1/"),
        Paso("elegir_opcion", selectores=["#LocationIdlabel"], objetivo="Localidad", filtro="Localidad",
             estrategia="cada_una"),
        Paso("descargar", selectores=["#ExcelButton"], objetivo="Excel")])
    f.opciones["repetir_dias"] = {"modo": "meses", "rango": "anterior"}
    return f


# ======================================================================== 1. el plan: qué faltó
class TestPlan(unittest.TestCase):
    def test_solo_las_opciones_que_faltaron(self):
        plan = reintento.construir([None], {0: True}, {0: {"paso": 1, "lista": "Localidad", "opciones": ["B", "D"]}},
                                   None)
        self.assertEqual(plan, [{"periodo": None, "modo": None, "paso": 1, "lista": "Localidad", "opciones": ["B", "D"]}])
        self.assertEqual(reintento.cuantos(plan), 2)
        self.assertEqual(reintento.describir(plan), "2 opciones de «Localidad»: «B», «D»")

    def test_todo_bien_no_deja_nada(self):
        self.assertEqual(reintento.construir([None], {0: True}, {0: {"paso": 1, "lista": "L", "opciones": []}}, None), [])

    def test_meses_que_fallaron_o_a_los_que_no_llego(self):
        pases = [(D(2026, 1, 1), D(2026, 1, 31)), (D(2026, 2, 1), D(2026, 2, 28)), (D(2026, 3, 1), D(2026, 3, 31))]
        # enero bien, febrero falló antes de la lista, a marzo no llegó
        plan = reintento.construir(pases, {0: True, 1: False}, {}, "meses")
        self.assertEqual([e["periodo"] for e in plan], [["2026-02-01", "2026-02-28"], ["2026-03-01", "2026-03-31"]])
        self.assertTrue(all(e["opciones"] is None and e["modo"] == "meses" for e in plan))
        self.assertEqual(reintento.describir(plan), "febrero 2026 y marzo 2026")

    def test_opciones_de_un_mes_y_el_mes_siguiente_entero(self):
        pases = [(D(2026, 1, 1), D(2026, 1, 31)), (D(2026, 2, 1), D(2026, 2, 28))]
        plan = reintento.construir(pases, {0: True}, {0: {"paso": 1, "lista": "Localidad", "opciones": ["A"]}}, "meses")
        self.assertEqual(len(plan), 2)
        self.assertEqual(plan[0]["opciones"], ["A"])
        self.assertIsNone(plan[1]["opciones"])
        self.assertEqual(reintento.describir(plan), "1 opción de «Localidad»: «A» (enero 2026) y febrero 2026")

    def test_sin_repetir_y_sin_lista_es_el_reporte_entero(self):
        plan = reintento.construir([None], {0: False}, {}, None)
        self.assertEqual(reintento.describir(plan), "el reporte entero")

    def test_texto_ida_y_vuelta_y_texto_danado(self):
        plan = reintento.construir([None], {0: False}, {}, None)
        self.assertEqual(reintento.de_texto(reintento.a_texto(plan)), plan)
        self.assertEqual(reintento.de_texto("no es json"), [])
        self.assertEqual(reintento.de_texto('{"x": 1}'), [])
        self.assertEqual(reintento.a_texto([]), "")

    def test_flujos_pone_la_lista_en_las_que_marque_y_fija_el_mes(self):
        f = _flujo_lista()
        plan = [{"periodo": ["2026-10-01", "2026-10-31"], "modo": "meses", "paso": 1, "lista": "Localidad",
                 "opciones": [COMERCIOS[2], COMERCIOS[3]]}]
        tandas = reintento.flujos(f, plan)
        self.assertEqual(len(tandas), 1)
        g = tandas[0]["flujo"]
        self.assertEqual((g.pasos[1].estrategia, g.pasos[1].valores), ("marcadas", [COMERCIOS[2], COMERCIOS[3]]))
        self.assertEqual(g.opciones["repetir_dias"], {"modo": "meses", "rango": "fijo", "desde": "2026-10-01",
                                                      "hasta": "2026-10-31"})
        self.assertIsNone(tandas[0]["dias"])
        # el reporte guardado no cambia
        self.assertEqual(f.pasos[1].estrategia, "cada_una")
        self.assertEqual(f.opciones["repetir_dias"]["rango"], "anterior")
        self.assertEqual(g.problemas(), [])

    def test_flujos_por_dias_pasa_el_dia_aparte(self):
        f = _flujo_lista()
        f.opciones["repetir_dias"] = {"modo": "fijo", "desde": "2026-01-05", "hasta": "2026-01-09"}
        tandas = reintento.flujos(f, [{"periodo": ["2026-01-07", "2026-01-07"], "modo": "dias", "paso": None,
                                       "lista": "", "opciones": None}])
        self.assertEqual(tandas[0]["dias"], [D(2026, 1, 7)])

    def test_si_el_reporte_cambio_no_se_inventa_nada(self):
        f = _flujo_lista()
        with self.assertRaises(reintento.ErrorReintento):
            reintento.flujos(f, [{"periodo": None, "modo": None, "paso": 2, "lista": "L", "opciones": ["A"]}])
        with self.assertRaises(reintento.ErrorReintento):
            reintento.flujos(f, [])

    def test_que_se_puede_reintentar_solo(self):
        plan = [{"periodo": None, "modo": None, "paso": None, "lista": "", "opciones": None}]
        self.assertTrue(reintento.es_reintentable(_resultado(error="No se encontró el elemento", reintento=plan)))
        self.assertFalse(reintento.es_reintentable(_resultado(ok=True, reintento=plan)))
        self.assertFalse(reintento.es_reintentable(_resultado(detenido=True, reintento=plan)), "lo paró el usuario")
        self.assertFalse(reintento.es_reintentable(_resultado(error="algo", reintento=[])), "no queda nada")
        for e in ("Falta la contraseña de «x» (o fue rechazada)", "Faltan datos para iniciar sesión en «x»: Clave",
                  "La página «x» rechazó la contraseña guardada", "El flujo tiene errores: paso 2"):
            self.assertFalse(reintento.es_reintentable(_resultado(error=e, reintento=plan)), e)


# ======================================================================== 1 y 2 de verdad, con el navegador
class TestReintentarDeVerdad(BaseIntegracion):
    """Con la página de pagos de prueba (5 localidades): fallan dos, se reintentan solo esas dos."""

    def flujo(self, fallan=()):
        url = self.base + "pagos_consulta.html"
        bien = [c.rsplit(" ", 1)[0] for c in COMERCIOS if c not in fallan]
        pasos = [Paso("abrir_url", url=url),
                 Paso("elegir_opcion", selectores=["#LocationIdlabel"], objetivo="Localidad", filtro="Localidad",
                      estrategia="cada_una"),
                 # solo «se ve» con las localidades que funcionan: con las demás, el paso falla (como un portal caído)
                 Paso("esperar_elemento", selectores=["#LocationIdspan >> text=/^(%s)/" % "|".join(bien)],
                      objetivo="la localidad", timeout=2),
                 Paso("escribir", selectores=["#DateFrom"], objetivo="Fecha Desde", valor="01/10/2026", fecha_directa=True),
                 Paso("escribir", selectores=["#DateTo"], objetivo="Fecha Hasta", valor="31/10/2026", fecha_directa=True),
                 Paso("descargar", selectores=["#ExcelButton"], objetivo="Excel", nombre="{reporte}{ext}")]
        f = Flujo(nombre="Pagos", url=url, pasos=pasos)
        f.opciones.update(timeout_paso=15, timeout_descarga=30, pausa_entre_pasos=0, recuperacion_automatica=False)
        return f

    def archivos(self):
        return sorted(os.listdir(self.descargas)) if os.path.isdir(self.descargas) else []

    def test_fallan_dos_y_se_reintentan_solo_esas_dos(self):
        f = self.flujo(fallan=(COMERCIOS[2], COMERCIOS[3]))
        r = self.ejecutar(f)
        log = self.leer_log(r)
        self.assertFalse(r.ok, log)
        self.assertEqual(len(self.archivos()), 3, log)
        self.assertEqual(len(r.reintento), 1, r.reintento)
        self.assertEqual(r.reintento[0]["opciones"], [COMERCIOS[2], COMERCIOS[3]])
        self.assertEqual(r.reintento[0]["paso"], 1)
        self.assertIn("Lo que faltó (se puede reintentar solo eso): 2 opciones de «Localidad»", log)
        # el portal «se arregla»: el reintento hace SOLO esas dos
        tandas = reintento.flujos(self.flujo(), r.reintento)
        r2 = self.ejecutar(tandas[0]["flujo"])
        log2 = self.leer_log(r2)
        self.assertTrue(r2.ok, log2)
        self.assertEqual(r2.reintento, [])
        self.assertEqual([os.path.basename(a) for a in r2.archivos],
                         ["Pagos - %s.xls" % COMERCIOS[2], "Pagos - %s.xls" % COMERCIOS[3]])
        self.assertNotIn("TIENDA CENTRO", log2.split("Para cada opción", 1)[1])
        self.assertEqual(len(self.archivos()), 5, "ahora están las cinco")

    def test_todo_bien_no_deja_nada_que_reintentar(self):
        r = self.ejecutar(self.flujo())
        self.assertTrue(r.ok, self.leer_log(r))
        self.assertEqual(r.reintento, [])

    def _cerrar_en_la_opcion(self, n, como_usuario):
        """Ejecuta y, al empezar la opción `n`, cierra todas las pestañas (como quien cierra la ventana)."""
        f = self.flujo()
        cajon = {}

        def progreso(i, estado, texto=""):
            if estado == "dia" and "(%d de 5)" % n in texto:
                ej = cajon["ej"]
                if como_usuario:
                    ej.oculto = False          # (las pruebas van ocultas: así cuenta como «la cerró alguien»)
                for pg in list(ej._ctx.pages):
                    pg.close()
        from webbot.ejecutor import Ejecutor
        ej = Ejecutor(f, carpeta_perfil=os.path.join(self.tmp, "perfil_cerrar"), carpeta_registros=self.registros,
                      carpeta_descargas=self.descargas, oculto=True, pausa_entre_pasos=0, progreso=progreso)
        cajon["ej"] = ej
        return ej.ejecutar()

    def test_si_se_cierra_la_ventana_se_para_enseguida(self):
        r = self._cerrar_en_la_opcion(3, como_usuario=True)
        log = self.leer_log(r)
        self.assertTrue(r.detenido and r.ventana_cerrada, log)
        self.assertIn("se cerró la ventana del navegador", r.resumen())
        self.assertEqual(len(self.archivos()), 2, "las dos primeras sí se bajaron")
        # no sigue probando opción a opción con un navegador que ya no existe
        self.assertNotIn("=== Opción «TIENDA PLAYA", log)
        self.assertNotIn("=== Opción «TIENDA AEROPUERTO", log)
        self.assertNotIn("La pestaña 1 ya está cerrada", log)
        self.assertEqual(r.reintento[0]["opciones"], COMERCIOS[2:], "falta la de ahora y las siguientes")
        self.assertFalse(reintento.es_reintentable(r), "lo paró el usuario: no se reintenta solo")

    def test_si_el_navegador_se_cierra_solo_es_un_fallo_y_se_puede_reintentar(self):
        r = self._cerrar_en_la_opcion(4, como_usuario=False)
        log = self.leer_log(r)
        self.assertFalse(r.ok or r.detenido, log)
        self.assertIn("se cerró de repente", r.error)
        self.assertEqual(r.reintento[0]["opciones"], COMERCIOS[3:])
        self.assertTrue(reintento.es_reintentable(r))


# ======================================================================== el historial guarda lo que faltó
class TestHistorial(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="botweb_v42_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.alm = Almacen(os.path.join(self.tmp, "b.db"))
        self.addCleanup(self.alm.cerrar)
        self.rid = self.alm.guardar(_flujo_lista())

    def test_se_guarda_se_ve_y_se_quita(self):
        plan = reintento.construir([None], {0: True}, {0: {"paso": 1, "lista": "Localidad", "opciones": ["A", "B"]}},
                                   None)
        self.alm.registrar_resultado(self.rid, _resultado(error="En «Localidad» fallaron 2 opciones", reintento=plan))
        e = self.alm.historial(self.rid)[0]
        self.assertEqual(e["reintento"], plan)
        self.assertEqual(e["reintento_texto"], "2 opciones de «Localidad»: «A», «B»")
        self.alm.quitar_reintento(e["id"])
        self.assertEqual(self.alm.historial(self.rid)[0]["reintento"], [])
        self.assertEqual(self.alm.ultima_ejecucion_id(self.rid), e["id"])

    def test_lo_que_salio_bien_no_guarda_nada(self):
        self.alm.registrar_resultado(self.rid, _resultado(ok=True, reintento=[{"periodo": None}]))
        self.assertEqual(self.alm.historial(self.rid)[0]["reintento"], [])

    def test_una_base_de_datos_de_antes_gana_la_columna(self):
        ruta = os.path.join(self.tmp, "vieja.db")
        import sqlite3
        Almacen(ruta).cerrar()
        con = sqlite3.connect(ruta)
        con.execute("ALTER TABLE ejecuciones DROP COLUMN reintento")
        con.commit()
        con.close()
        alm = Almacen(ruta)
        self.addCleanup(alm.cerrar)
        self.assertIn("reintento", {f[1] for f in alm._con().execute("PRAGMA table_info(ejecuciones)")})


# ======================================================================== el botón «Reintentar lo que faltó»
class TestApiReintentar(BaseApi):
    def test_reintenta_solo_lo_que_falto_y_la_fila_vieja_deja_de_ofrecerlo(self):
        rid = self.alm.guardar(_flujo_lista())
        plan = [{"periodo": ["2026-10-01", "2026-10-31"], "modo": "meses", "paso": 1, "lista": "Localidad",
                 "opciones": ["B", "D"]}]
        self.alm.registrar_resultado(rid, _resultado(error="En «Localidad» fallaron 2 opciones", reintento=plan))
        vieja = self.alm.historial(rid)[0]["id"]
        hechos = []

        class Falso:
            def __init__(self, flujo, dias):
                self.flujo, self.dias = flujo, dias

            def ejecutar(self):
                hechos.append(self)
                return _resultado(ok=True)
        self.app.crear_ejecutor = lambda t, flujo, rid_, **kw: Falso(flujo, kw.get("dias"))
        t = self.api("POST", "historial/%d/reintentar" % vieja, {})
        self.esperar_trabajo(t["id"])
        self.assertEqual(len(hechos), 1)
        paso = hechos[0].flujo.pasos[1]
        self.assertEqual((paso.estrategia, paso.valores), ("marcadas", ["B", "D"]))
        self.assertEqual(hechos[0].flujo.opciones["repetir_dias"]["rango"], "fijo")
        h = {e["id"]: e for e in self.api("GET", "historial?reporte=%d" % rid)["historial"]}
        self.assertEqual(h[vieja]["reintento"], [], "la fila vieja ya no ofrece reintentar")
        self.assertEqual(len(h), 2)
        self.assertEqual(self.alm.cargar_flujo(rid).pasos[1].estrategia, "cada_una", "el reporte guardado no cambia")

    def test_sin_nada_pendiente_se_dice(self):
        rid = self.alm.guardar(_flujo_lista())
        self.alm.registrar_resultado(rid, _resultado(error="x"))
        eid = self.alm.historial(rid)[0]["id"]
        codigo, r = self.llamar("POST", "api/historial/%d/reintentar" % eid, {})
        self.assertEqual(codigo, 400)
        self.assertIn("no queda nada", r["error"])
        codigo, _r = self.llamar("GET", "api/historial/%d/reintentar" % eid)
        self.assertEqual(codigo, 405)


# ======================================================================== 2. un lote no sigue tras cerrar la ventana
class TestLoteSePara(unittest.TestCase):
    def test_tras_cerrar_la_ventana_los_demas_no_se_ejecutan(self):
        tmp = tempfile.mkdtemp(prefix="botweb_v42l_")
        self.addCleanup(shutil.rmtree, tmp, True)
        alm = Almacen(os.path.join(tmp, "b.db"))
        self.addCleanup(alm.cerrar)
        ids = []
        for n in ("A", "B", "C"):
            f = _flujo_lista()
            f.nombre = n
            ids.append(alm.guardar(f))
        llamadas = []

        class Falso:
            def __init__(self, flujo, **kw):
                self.flujo = flujo

            def ejecutar(self):
                llamadas.append(self.flujo.nombre)
                r = _resultado(detenido=True)
                r.ventana_cerrada = True
                return r
        res = lote.ejecutar_lote(ids, carpeta_perfiles=tmp, carpeta_registros=tmp, almacen=alm, fabrica_ejecutor=Falso)
        self.assertEqual(llamadas, ["A"])
        self.assertEqual([i.estado for i in res.items], ["detenido", "no_ejecutado", "no_ejecutado"])


# ======================================================================== 4. la tarea programada reintenta sola
class TestReintentoProgramado(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="botweb_v42p_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.alm = Almacen(os.path.join(self.tmp, "b.db"))
        self.addCleanup(self.alm.cerrar)
        self.rid = self.alm.guardar(_flujo_lista())
        self.args = mock.Mock(filtro=None)
        self.esperas = []
        self.detener = threading.Event()

    def programar(self):
        from webbot import horario
        prog = horario.normalizar({"reglas": [{"tipo": "mensual", "dias_mes": [1], "horas": ["07:00"]}]})
        self.alm.guardar_programacion("reporte:%d" % self.rid, prog, "BotWeb\\Pagos")

    def esperar(self, segundos):
        self.esperas.append(segundos)
        return False

    def correr(self, primero, siguientes):
        hechos = []
        cola = list(siguientes)

        class Falso:
            def __init__(self, flujo, dias):
                self.flujo = flujo

            def ejecutar(self):
                hechos.append(self.flujo)
                return cola.pop(0)
        self.alm.registrar_resultado(self.rid, primero)
        res, bien = bot.reintentar_programado(self.args, self.alm, _flujo_lista(), self.rid, primero, self.detener,
                                              lambda flujo, dias: Falso(flujo, dias), esperar=self.esperar)
        return res, bien, hechos

    PLAN = [{"periodo": ["2026-10-01", "2026-10-31"], "modo": "meses", "paso": 1, "lista": "Localidad",
             "opciones": ["B", "D"]}]

    def test_sin_tarea_programada_no_espera_ni_reintenta(self):
        res, bien, hechos = self.correr(_resultado(error="x", reintento=self.PLAN), [])
        self.assertEqual((bien, hechos, self.esperas), (False, [], []))

    def test_reintenta_lo_que_falto_hasta_que_sale(self):
        self.programar()
        falta_una = [dict(self.PLAN[0], opciones=["D"])]
        res, bien, hechos = self.correr(_resultado(error="fallaron 2", reintento=self.PLAN),
                                        [_resultado(error="falló 1", reintento=falta_una), _resultado(ok=True)])
        self.assertTrue(bien)
        self.assertEqual(self.esperas, [15 * 60, 15 * 60])
        self.assertEqual([f.pasos[1].valores for f in hechos], [["B", "D"], ["D"]], "cada vez, solo lo que falta")
        h = self.alm.historial(self.rid)
        self.assertEqual(len(h), 3)
        self.assertTrue(all(not e["reintento"] for e in h[1:]), "las filas viejas ya no ofrecen reintentar")

    def test_como_mucho_las_veces_de_los_ajustes(self):
        self.programar()
        self.alm.guardar_ajustes({"reintentos_programados": 1, "minutos_reintento": 5})
        res, bien, hechos = self.correr(_resultado(error="x", reintento=self.PLAN),
                                        [_resultado(error="x", reintento=self.PLAN)])
        self.assertFalse(bien)
        self.assertEqual(self.esperas, [5 * 60])
        self.assertEqual(len(hechos), 1)
        self.assertEqual(res.reintento, self.PLAN, "lo que sigue faltando se queda para el botón")

    def test_con_cero_no_se_reintenta(self):
        self.programar()
        self.alm.guardar_ajustes({"reintentos_programados": 0})
        _res, bien, hechos = self.correr(_resultado(error="x", reintento=self.PLAN), [])
        self.assertEqual((bien, hechos, self.esperas), (False, [], []))

    def test_no_se_reintenta_una_contrasena(self):
        self.programar()
        _res, _bien, hechos = self.correr(_resultado(error="La página «x» rechazó la contraseña guardada",
                                                     reintento=self.PLAN), [])
        self.assertEqual((hechos, self.esperas), ([], []))

    def test_detener_mientras_espera(self):
        self.programar()
        self.esperar = lambda s: True              # «Detener» durante la espera
        _res, bien, hechos = self.correr(_resultado(error="x", reintento=self.PLAN), [])
        self.assertEqual((bien, hechos), (False, []))


# ======================================================================== 3. aviso de contraseñas
class TestAvisoDeContrasenas(unittest.TestCase):
    HOST = "portal.ejemplo.test"

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="botweb_v42a_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        secretos.usar_almacen(secretos.AlmacenMemoria())
        self.addCleanup(secretos.usar_almacen, None)
        avisos.usar_notificador(lambda t, x: self.windows.append(t))
        self.addCleanup(avisos.usar_notificador, None)
        self.windows = []
        self.alm = Almacen(os.path.join(self.tmp, "b.db"))
        self.addCleanup(self.alm.cerrar)
        f = Flujo(nombre="Pagos", url="https://%s/Login" % self.HOST, pasos=[
            Paso("abrir_url", url="https://%s/Login" % self.HOST),
            Paso("iniciar_sesion", sitio=self.HOST, campos=[
                {"clave": "usuario", "etiqueta": "Usuario", "tipo": "texto", "selectores": ["#u"]},
                {"clave": "clave", "etiqueta": "Contraseña", "tipo": "clave", "selectores": ["#c"]}])])
        self.rid = self.alm.guardar(f)

    def programar(self):
        from webbot import horario
        self.alm.guardar_programacion("reporte:%d" % self.rid, horario.normalizar(
            {"reglas": [{"tipo": "mensual", "dias_mes": [1], "horas": ["07:00"]}]}), "BotWeb\\Pagos")

    def sin_leer(self):
        return [n["titulo"] for n in self.alm.notificaciones(solo_no_leidas=True) if n["tipo"] == revisar_accesos.TIPO]

    def test_sin_tarea_programada_no_se_avisa(self):
        self.assertEqual(revisar_accesos.revisar(self.alm), [])

    def test_avisa_de_lo_que_falta_y_se_quita_al_arreglarlo(self):
        self.programar()
        hechos = revisar_accesos.revisar(self.alm, hoy=D(2026, 11, 25))
        self.assertEqual(sorted(self.sin_leer()), ["Falta el usuario de «%s»" % self.HOST,
                                                   "Falta la contraseña de «%s»" % self.HOST])
        self.assertIn("El reporte programado «Pagos» la necesita y no está guardada: fallará cuando le toque",
                      next(h["texto"] for h in hechos if "contraseña" in h["titulo"]))
        self.assertEqual(len(self.windows), 2)
        # se guarda todo (como al ejecutarlo una vez con la ventana)
        secretos.guardar("%s:clave" % self.HOST, "s3creta")
        self.alm.guardar_acceso(self.HOST, "usuario", "Usuario", "texto", valor="ana")
        self.alm.guardar_acceso(self.HOST, "clave", "Contraseña", "clave", secreto="%s:clave" % self.HOST)
        self.assertEqual(revisar_accesos.revisar(self.alm, hoy=D(2026, 11, 25)), [])
        self.assertEqual(self.sin_leer(), [], "arreglado: el aviso se marca como leído solo")

    def test_contrasena_rechazada(self):
        self.programar()
        secretos.guardar("%s:clave" % self.HOST, "vieja")
        self.alm.guardar_acceso(self.HOST, "usuario", "Usuario", "texto", valor="ana")
        self.alm.marcar_clave_rechazada("%s:clave" % self.HOST, self.HOST, cuando=datetime.datetime(2026, 11, 20, 7))
        hechos = revisar_accesos.revisar(self.alm, hoy=D(2026, 11, 25))
        self.assertEqual([h["titulo"] for h in hechos], ["La contraseña de «%s» fue rechazada" % self.HOST])
        self.assertIn("La página la rechazó el 20/11/2026", hechos[0]["texto"])
        self.assertNotIn("vieja", repr(hechos) + repr(self.alm.notificaciones()), "nunca el valor de la contraseña")

    def test_windows_como_mucho_una_vez_al_dia(self):
        self.programar()
        revisar_accesos.revisar(self.alm, hoy=D(2026, 11, 25))
        revisar_accesos.revisar(self.alm, hoy=D(2026, 11, 25))
        self.assertEqual(len(self.windows), 2, "el mismo día no se repite la notificación de Windows")
        self.assertEqual(len(self.sin_leer()), 2, "ni se duplica en la campana")
        for n in self.alm.notificaciones(solo_no_leidas=True):
            self.alm.marcar_notificacion(n["id"])
        revisar_accesos.revisar(self.alm, hoy=D(2026, 11, 25))
        self.assertEqual(self.sin_leer(), [], "leído hoy: no vuelve a salir hasta mañana")
        revisar_accesos.revisar(self.alm, hoy=D(2026, 11, 26))
        self.assertEqual(len(self.sin_leer()), 2)
        self.assertEqual(len(self.windows), 4)

    def test_las_contrasenas_de_otros_pasos(self):
        f = self.alm.cargar_flujo(self.rid)
        f.pasos[1].campos[1]["valor"] = "en claro"           # (flujo antiguo: no hace falta la guardada)
        f.pasos[1].campos[0]["valor"] = "ana"
        f.pasos.append(Paso("escribir", selectores=["#pin"], valor="{secreto:pin del banco}"))
        self.alm.guardar(f, self.rid)
        self.programar()
        hechos = revisar_accesos.revisar(self.alm, hoy=D(2026, 11, 25))
        self.assertEqual([h["titulo"] for h in hechos], ["Falta la contraseña «pin del banco»"])


# ======================================================================== 5. la dirección de red
class TestDireccion(BaseApi):
    def test_la_recomendada_es_la_de_la_oficina(self):
        self.assertEqual(puente.recomendada(["172.24.16.1", "10.0.0.132"]), "10.0.0.132")
        self.assertEqual(puente.recomendada(["172.24.16.1", "10.0.0.132", "192.168.1.5"]), "192.168.1.5")
        self.assertEqual(puente.recomendada(["172.24.16.1"]), "172.24.16.1")
        self.assertEqual(puente.recomendada([]), "")

    def test_elegirla_a_mano(self):
        with mock.patch.object(puente, "direcciones_de_este_equipo", lambda: ["172.24.16.1", "10.0.0.132"]), \
                mock.patch.object(su_aplicacion(), "encender_receptor", lambda self, avisar=True: ""):
            codigo, r = self.llamar("PUT", "api/errores/recibir", {"activo": False, "puerto": 8765,
                                                                    "direccion": "8.8.8.8"})
            self.assertEqual(codigo, 400)
            self.assertIn("no es una dirección de red de esta computadora", r["error"])
            r = self.api("PUT", "errores/recibir", {"activo": False, "puerto": 8765, "direccion": "172.24.16.1"})
            self.assertEqual(r["recibir"]["elegida"], "172.24.16.1")
            self.assertEqual(r["recibir"]["recomendada"], "10.0.0.132")
            r = self.api("PUT", "errores/recibir", {"activo": False, "puerto": 8765})
            self.assertEqual(r["recibir"]["elegida"], "172.24.16.1", "sin «direccion» no se toca")
            r = self.api("PUT", "errores/recibir", {"activo": False, "puerto": 8765, "direccion": ""})
            self.assertEqual(r["recibir"]["elegida"], "", "vuelve a la automática")

    def test_el_receptor_escucha_en_la_elegida(self):
        usadas = []

        class Receptor:
            def __init__(self, almacen, clave, puerto=None, direccion="", al_llegar=None, apuntar=None):
                usadas.append(direccion)
                self.url = "http://%s:%s" % (direccion or "auto", puerto)
        self.alm.guardar_ajustes({"recibir_errores": True, "recibir_direccion": "10.0.0.132"})
        with mock.patch.object(puente, "Receptor", Receptor), \
                mock.patch.object(puente, "direcciones_de_este_equipo", lambda: ["172.24.16.1", "10.0.0.132"]):
            self.assertEqual(self.app.encender_receptor(avisar=False), "")
            self.alm.guardar_ajustes({"recibir_direccion": "192.168.9.9"})        # ya no es de este equipo
            self.assertEqual(self.app.encender_receptor(avisar=False), "")
        self.app.receptor = None
        self.assertEqual(usadas, ["10.0.0.132", ""], "si cambió de red, la automática")


def su_aplicacion():
    from webbot import servidor_ui
    return servidor_ui.Aplicacion


# ======================================================================== la pantalla (navegador oculto)
class TestPantalla(BaseApi):
    """Que se vea: el botón «Reintentar lo que faltó» en Historial, los ajustes del reintento y el selector de red."""

    def pagina(self):
        from playwright.sync_api import sync_playwright
        self._p = sync_playwright().start()
        self.addCleanup(self._p.stop)
        nav = self._p.chromium.launch(channel="chrome", headless=True)
        self.addCleanup(nav.close)
        pg = nav.new_page(viewport={"width": 1280, "height": 900})
        self.errores_js = []
        pg.on("pageerror", lambda e: self.errores_js.append(str(e)))
        return pg

    def test_historial_ofrece_reintentar_solo_lo_que_falto(self):
        rid = self.alm.guardar(_flujo_lista())
        plan = [{"periodo": None, "modo": None, "paso": 1, "lista": "Localidad", "opciones": [COMERCIOS[2], COMERCIOS[3]]}]
        self.alm.registrar_resultado(rid, _resultado(error="En «Localidad» fallaron 2 opciones", reintento=plan))
        self.alm.registrar_resultado(rid, _resultado(ok=True))
        pg = self.pagina()
        pg.goto(self.srv.url_con_token("historial"), wait_until="load")
        pg.wait_for_selector("[data-reintentar]", timeout=20000)
        self.assertEqual(pg.locator("[data-reintentar]").count(), 1, "solo en la que falló")
        texto = pg.inner_text("#contenido")
        self.assertIn("Faltó: 2 opciones de «Localidad»: «TIENDA SUR II 10000000003», «TIENDA PLAYA 10000000004»", texto)
        self.assertEqual(self.errores_js, [])

    def test_ajustes_del_reintento_y_de_la_red(self):
        self.app.receptor = type("R", (), {"url": "http://10.0.0.132:8765"})()
        self.alm.guardar_ajustes({"recibir_errores": True})
        self.alm.guardar_clave("recibir", "clave-de-prueba-123")
        with mock.patch.object(puente, "direcciones_de_este_equipo", lambda: ["172.24.16.1", "10.0.0.132"]):
            pg = self.pagina()
            pg.goto(self.srv.url_con_token("ajustes"), wait_until="load")
            pg.wait_for_selector("[data-recibir-direccion]", timeout=20000)
            opciones = pg.locator("[data-recibir-direccion] option").all_inner_texts()
        self.assertEqual(opciones, ["Automática (10.0.0.132)", "172.24.16.1", "10.0.0.132"])
        self.assertEqual(pg.input_value("[data-reintentos]"), "2")
        self.assertEqual(pg.input_value("[data-minutos-reintento]"), "15")
        pg.fill("[data-reintentos]", "3")
        pg.fill("[data-minutos-reintento]", "20")
        pg.get_by_role("button", name="Guardar ajustes").click()
        pg.wait_for_function("() => document.body.innerText.includes('Ajustes guardados')", timeout=10000)
        a = self.alm.ajustes()
        self.assertEqual((a["reintentos_programados"], a["minutos_reintento"]), (3, 20))
        self.app.receptor = None
        self.assertEqual(self.errores_js, [])


if __name__ == "__main__":
    unittest.main()
