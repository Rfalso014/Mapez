"""Pruebas de «Facturas» que empieza sola a una hora y de cómo se abre MIG (v4.4, segunda entrega).

1. El horario (`motor._programa`) y la tarea de Windows «BotWeb\\Facturas» por la API, con un Programador de tareas
   FALSO (nunca se crea una tarea de verdad): crearla, quitarla, y que si Windows falla no se guarde nada.
2. `correr_sin_ventana` (lo que hace la tarea) y `bot.py --facturas`.
3. El candado: la tarea y el botón nunca trabajan a la vez.
4. El acceso directo de MIG en el Escritorio (`mig.buscar_acceso_mig`), en una carpeta temporal.

Todo con datos inventados y en carpetas temporales.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for ruta in (RAIZ, os.path.join(RAIZ, "tests")):
    if ruta not in sys.path:
        sys.path.insert(0, ruta)

from test_v44_facturas import EMPRESAS, BaseFacturasApi, doc_ejemplo, envejecer  # noqa: E402
from webbot.facturas import api as facturas_api  # noqa: E402
from webbot.facturas import mig, motor  # noqa: E402


class ProgramadorFalso:
    """Hace de `schtasks`: anota lo que se le pide y recuerda si la tarea existe."""

    def __init__(self, falla=False):
        self.cmds, self.existe, self.falla = [], False, falla

    def __call__(self, cmd):
        self.cmds.append(list(cmd))
        if self.falla:
            return 1, "ERROR: Acceso denegado."
        if "/Create" in cmd:
            self.existe = True
        elif "/Delete" in cmd:
            self.existe = False
        elif "/Query" in cmd:
            return 0, ('"\\BotWeb\\Facturas","18/12/2026 8:00:00","Listo"\r\n' if self.existe else "")
        return 0, "Correcto"

    def xml(self):
        """El XML que se mandó al crear la tarea (se lee del archivo antes de que se borre)."""
        return self.ultimo_xml


def _con_xml(falso):
    """Envuelve el falso para guardar el XML (el archivo temporal se borra después de llamar)."""
    def ejecutor(cmd):
        if "/XML" in cmd:
            with open(cmd[cmd.index("/XML") + 1], encoding="utf-16") as f:
                falso.ultimo_xml = f.read()
        return falso(cmd)
    return ejecutor


# ======================================================================== 1. el horario
class TestHorario(unittest.TestCase):
    def test_se_comprueba(self):
        self.assertEqual(motor._programa({"activo": True, "hora": "7.05", "dias": ["vie", "lun", "xx"]}),
                         {"activo": True, "hora": "07:05", "dias": ["lun", "vie"]})
        with self.assertRaises(motor.ErrorFacturas):
            motor._programa({"activo": True, "hora": "25:00", "dias": ["lun"]})
        with self.assertRaises(motor.ErrorFacturas) as e:
            motor._programa({"activo": True, "hora": "08:00", "dias": []})
        self.assertIn("al menos un día", str(e.exception))
        self.assertFalse(motor._programa({"activo": False, "hora": "08:00", "dias": []})["activo"], "apagado puede ir sin días")

    def test_por_defecto_no_empieza_sola(self):
        with tempfile.TemporaryDirectory() as cd:
            self.assertEqual(motor.leer_ajustes(cd)["programa"],
                             {"activo": False, "hora": "08:00", "dias": ["lun", "mar", "mie", "jue", "vie"]})


class TestTareaPorLaApi(BaseFacturasApi):
    def setUp(self):
        super().setUp()
        self.falso = ProgramadorFalso()
        facturas_api._ejecutor = _con_xml(self.falso)
        self.addCleanup(setattr, facturas_api, "_ejecutor", None)
        self.entrada = os.path.join(self.tmp, "entrada")
        os.makedirs(self.entrada)

    def test_crear_y_quitar_la_tarea(self):
        codigo, r = self.llamar("PUT", "api/facturas/programa", {"activo": True, "hora": "08:00", "dias": ["lun"]})
        self.assertEqual(codigo, 400)
        self.assertIn("Primero elige la carpeta", r["error"])
        self.assertEqual(self.falso.cmds, [], "sin carpeta no se toca Windows")

        self.api("PUT", "facturas/ajustes", {"carpetas_entrada": [self.entrada]})
        r = self.api("PUT", "facturas/programa", {"activo": True, "hora": "6:30", "dias": ["mar", "jue"]})
        self.assertEqual(r["ajustes"]["programa"], {"activo": True, "hora": "06:30", "dias": ["mar", "jue"]})
        self.assertEqual(r["tarea"], {"existe": True, "proxima": "18/12/2026 8:00:00", "estado": "Listo"})
        crear = next(c for c in self.falso.cmds if "/Create" in c)
        self.assertEqual(crear[crear.index("/TN") + 1], "BotWeb\\Facturas")
        xml = self.falso.xml()
        self.assertIn("--facturas", xml)
        self.assertIn("bot.py", xml)
        self.assertIn("--db", xml, "la base de datos de la prueba no es la de siempre: va en el comando")
        self.assertIn("T06:30:00", xml)
        self.assertIn("<Tuesday />", xml)
        self.assertIn("<Thursday />", xml)
        self.assertNotIn("<Monday />", xml)

        r = self.api("PUT", "facturas/programa", {"activo": False})
        self.assertFalse(r["ajustes"]["programa"]["activo"])
        self.assertTrue(any("/Delete" in c for c in self.falso.cmds))
        self.assertIsNone(r["tarea"], "apagado: no se pregunta a Windows")
        self.assertFalse(self.falso.existe)

    def test_si_windows_falla_no_se_guarda(self):
        self.api("PUT", "facturas/ajustes", {"carpetas_entrada": [self.entrada]})
        facturas_api._ejecutor = _con_xml(ProgramadorFalso(falla=True))
        codigo, r = self.llamar("PUT", "api/facturas/programa", {"activo": True, "hora": "08:00", "dias": ["lun"]})
        self.assertEqual(codigo, 400)
        self.assertIn("No se pudo programar en Windows", r["error"])
        self.assertFalse(self.api("GET", "facturas")["ajustes"]["programa"]["activo"])

    def test_hora_mala(self):
        self.api("PUT", "facturas/ajustes", {"carpetas_entrada": [self.entrada]})
        codigo, r = self.llamar("PUT", "api/facturas/programa", {"activo": True, "hora": "8", "dias": ["lun"]})
        self.assertEqual(codigo, 400)
        self.assertIn("HH:MM", r["error"])
        self.assertEqual(self.falso.cmds, [])


# ======================================================================== 2. lo que hace la tarea
class TestSinVentana(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="botweb_fsola_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cd = os.path.join(self.tmp, "datos", "facturas")
        self.entrada = os.path.join(self.tmp, "entrada")
        os.makedirs(self.entrada)
        self.lineas = []

    def correr(self):
        with mock.patch.object(motor, "faltan_piezas", lambda lector="local": []):
            return facturas_api.correr_sin_ventana(self.cd, self.tmp, log=self.lineas.append)

    def test_sin_carpeta(self):
        self.assertEqual(self.correr(), 1)
        self.assertIn("No hay ninguna carpeta de facturas en los ajustes.", self.lineas)

    def test_sin_piezas(self):
        motor.guardar_ajustes(self.cd, {"carpetas_entrada": [self.entrada]})
        with mock.patch.object(motor, "faltan_piezas", lambda lector="local": ["rapidocr-onnxruntime"]):
            self.assertEqual(facturas_api.correr_sin_ventana(self.cd, self.tmp, log=self.lineas.append), 1)
        self.assertIn("Instalar Bot Web", self.lineas[0])

    def test_lee_lo_nuevo(self):
        ruta = os.path.join(self.entrada, "f1.jpg")
        with open(ruta, "wb") as f:
            f.write(b"x")
        envejecer(ruta)
        motor.guardar_ajustes(self.cd, {"carpetas_entrada": [self.entrada], "carpeta_salida": "Salida", "empresas": EMPRESAS})
        with mock.patch.object(motor, "analizar", lambda client, ruta, modelo, **kw: doc_ejemplo()):
            self.assertEqual(self.correr(), 0, "\n".join(self.lineas))
        self.assertEqual(motor.leer_ultimo(self.cd)["conteo"], {"OK": 1})
        self.assertTrue(os.path.isdir(os.path.join(self.tmp, "Salida")), "la salida relativa va dentro de las descargas")
        self.assertFalse(os.path.exists(os.path.join(self.cd, "trabajando.lock")) and self._bloqueado(), "suelta el candado")

    def _bloqueado(self):
        try:
            motor.Candado(self.cd).soltar()
            return False
        except motor.ErrorFacturas:
            return True

    def test_bot_py_facturas(self):
        db = os.path.join(self.tmp, "datos", "bot.db")
        r = subprocess.run([sys.executable, os.path.join(RAIZ, "bot.py"), "--facturas", "--db", db],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", cwd=RAIZ,
                           env=dict(os.environ, PYTHONIOENCODING="utf-8"), timeout=120)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("Facturas: empieza a su hora", r.stdout)
        self.assertTrue("No hay ninguna carpeta" in r.stdout or "Faltan piezas" in r.stdout, r.stdout)


# ======================================================================== 3. el candado
class TestCandado(unittest.TestCase):
    def test_uno_a_la_vez(self):
        with tempfile.TemporaryDirectory() as cd:
            c = motor.Candado(cd)
            with self.assertRaises(motor.ErrorFacturas) as e:
                motor.Candado(cd)
            self.assertIn("Ya hay un trabajo de facturas en marcha", str(e.exception))
            c.soltar()
            motor.Candado(cd).soltar()                              # suelto: otro ya puede

    def test_la_corrida_no_empieza_si_la_tarea_trabaja(self):
        with tempfile.TemporaryDirectory() as cd:
            c = motor.Candado(cd)
            try:
                with self.assertRaises(motor.ErrorFacturas):
                    motor.Corrida().lanzar(lambda **kw: {}, carpeta_datos=cd)
            finally:
                c.soltar()


# ======================================================================== 4. el acceso directo de MIG
class TestAccesoDirecto(unittest.TestCase):
    def escritorio(self, *nombres):
        d = tempfile.mkdtemp(prefix="botweb_esc_")
        self.addCleanup(shutil.rmtree, d, True)
        for n in nombres:
            with open(os.path.join(d, n), "wb"):
                pass
        return d

    def test_el_que_se_llama_mig(self):
        d = self.escritorio("Bot Web.lnk", "MIG de prueba.lnk", "Abrir MIG de prueba.cmd", "Migración.lnk", "MIG 5.0.lnk")
        self.assertEqual(os.path.basename(mig.buscar_acceso_mig([d])), "MIG 5.0.lnk")

    def test_nunca_uno_de_prueba(self):
        d = self.escritorio("MIG de prueba.lnk", "Inspeccionar MIG.lnk", "MIG demo.exe", "Bot Web.lnk")
        with mock.patch.object(mig, "_destino_acceso", lambda ruta: ""):
            self.assertIsNone(mig.buscar_acceso_mig([d]))

    def test_por_su_destino(self):
        d = self.escritorio("Contabilidad.lnk", "Bot Web.lnk")
        destinos = {"Contabilidad.lnk": r"C:\Sistemas\MIG\MIG50.exe", "Bot Web.lnk": r"C:\BotWeb\iniciar.bat"}
        with mock.patch.object(mig, "_destino_acceso", lambda ruta: destinos[os.path.basename(ruta)]):
            self.assertEqual(os.path.basename(mig.buscar_acceso_mig([d])), "Contabilidad.lnk")

    def test_carpeta_que_no_existe(self):
        self.assertIsNone(mig.buscar_acceso_mig([os.path.join(tempfile.gettempdir(), "no_existe_botweb_123")]))


if __name__ == "__main__":
    unittest.main()
