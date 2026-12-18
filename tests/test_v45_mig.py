"""Pruebas del registro en MIG (v4.4, `webbot/facturas/mig.py`).

1. `preparar`: de la factura a lo que se escribe en la pantalla de MIG (sin tocar MIG).
2. Contra el «MIG de prueba» de verdad (`instalador/MIG de prueba/programa/SimuladorMIG.cs`, compilado con el `csc.exe`
   que trae Windows): entra solo, registra, no repite, se niega con suplidores inexistentes o sin cuenta, con la empresa
   equivocada o de prueba, con la contraseña mala (y no insiste) y «solo llenar»; la ventana COMPAÑIAS (que se lee o
   que Windows no deja leer), el aviso «Comprobantes Fiscales» que solo tiene la X, y sin usuario guardado (espera a que
   la persona entre).  Abren ventanas y pulsan teclas: si
   hace falta saltarlas (p. ej. usando la PC a la vez), poner BOTWEB_SIN_MIG=1.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import importlib.util

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for ruta in (RAIZ, os.path.join(RAIZ, "tests")):
    if ruta not in sys.path:
        sys.path.insert(0, ruta)

from test_v44_facturas import doc_ejemplo  # noqa: E402
from webbot.facturas import mig  # noqa: E402
from webbot.facturas.esquema import LineaFactura  # noqa: E402
from webbot.facturas.validaciones import validar  # noqa: E402

FUENTE = os.path.join(RAIZ, "instalador", "MIG de prueba", "programa", "SimuladorMIG.cs")
CSC = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe")
EMPRESAS = [{"codigo": "91", "nombre": "EMPRESA DEMO SRL", "rnc": "131999999"},
            {"codigo": "92", "nombre": "SERVICIOS DEMO DEL CARIBE SA", "rnc": "131900178"}]
EMPRESA_91 = "91 - EMPRESA DEMO SRL"


def preparar(**cambios):
    d = doc_ejemplo(**cambios)
    return mig.preparar(d, validar(d))


# ======================================================================== 1. qué se escribe
class TestPreparar(unittest.TestCase):
    def test_factura_normal(self):
        v = preparar()
        self.assertEqual((v["rnc"], v["numero"], v["tipo_comprobante"]), ("401000008", "A-77", "FACTURA DE CREDITO FISCAL"))
        self.assertEqual((v["ncf"], v["ncf_completo"], v["fecha"]), ("123", "B0100000123", "30/11/2026"))
        self.assertEqual((v["bienes"], v["servicios"], v["descuento"], v["itbis"], v["subtotal"], v["neto"]),
                         (1000.0, 0.0, 0.0, 180.0, 1000.0, 1180.0))
        self.assertFalse(v["itbis_costo"])

    def test_electronica_sin_numero_y_de_consumo(self):
        v = preparar(ncf="E320000000045", numero_factura=None, cliente_rnc=None)
        self.assertEqual(v["tipo_comprobante"], "FACTURA DE CONSUMO ELECTRONICA")
        self.assertEqual((v["numero"], v["ncf"]), ("E320000000045", "45"), "sin número de factura va el NCF")
        self.assertTrue(v["itbis_costo"], "consumo: el ITBIS va al costo")

    def test_descuento(self):
        v = preparar(monto_bienes=1100.0, descuento=100.0)
        self.assertEqual((v["bienes"], v["descuento"]), (1100.0, 100.0))
        v = preparar(monto_bienes=1000.0, descuento=100.0)
        self.assertEqual((v["bienes"], v["descuento"]), (1000.0, 0.0), "los montos ya traían el descuento restado")

    def test_sin_desglose_va_a_lo_que_mas_hay_en_las_lineas(self):
        lineas = [LineaFactura(descripcion=t, cantidad=1, precio_unitario=500, importe=500, es_servicio=True) for t in ("A", "B")]
        v = preparar(monto_bienes=None, monto_servicios=None, lineas=lineas)
        self.assertEqual((v["bienes"], v["servicios"]), (0.0, 1000.0))

    def test_lo_que_no_se_registra_solo(self):
        for cambios, motivo in (({"es_factura": False}, "No es una factura"), ({"total": 2000.0}, "errores"),
                                ({"itbis_retenido": 54.0, "total": 1180.0}, "retenciones"), ({"moneda": "USD", "tasa_cambio": 60.0}, "USD")):
            with self.assertRaises(mig.ErrorMIG) as e:
                preparar(**cambios)
            self.assertIn(motivo, str(e.exception))

    def test_empresa_abierta(self):
        r = mig.RegistradorMIG()
        r.empresas = EMPRESAS
        self.assertEqual(r.empresa_abierta(["MENU PRINCIPAL", "91   EMPRESA DEMO SRL"]), EMPRESA_91)
        self.assertEqual(r.empresa_abierta(["RNC 131-90017-8"]), "92 - SERVICIOS DEMO DEL CARIBE SA")
        self.assertEqual(r.empresa_abierta(["OTRA EMPRESA"]), "")


# ======================================================================== 2. contra el MIG de prueba
def _se_puede():
    if os.environ.get("BOTWEB_SIN_MIG") == "1":
        return False, "BOTWEB_SIN_MIG=1"
    if not os.path.isfile(CSC):
        return False, "sin el compilador de C# de Windows"
    if importlib.util.find_spec("pywinauto") is None:
        return False, "sin pywinauto"
    return True, ""


SE_PUEDE, POR_QUE = _se_puede()


@unittest.skipUnless(SE_PUEDE, POR_QUE)
class TestSimulador(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="botweb_mig_")
        cls.exe = os.path.join(cls.dir, "SimuladorMIG.exe")
        r = subprocess.run([CSC, "/nologo", "/target:winexe", "/out:" + cls.exe, "/r:System.Windows.Forms.dll",
                            "/r:System.Drawing.dll", "/r:System.Web.Extensions.dll", FUENTE], capture_output=True, text=True)
        if r.returncode != 0:
            raise unittest.SkipTest("no compila el simulador: " + r.stdout[-500:])
        import comtypes
        comtypes.CoInitialize()

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, True)

    def setUp(self):
        self.tmp = tempfile.mkdtemp(dir=self.dir)
        self.db = os.path.join(self.tmp, "registrado.json")
        self.log = os.path.join(self.tmp, "entradas.log")

    def abrir(self, empresas="91   EMPRESA DEMO SRL|92   SERVICIOS DEMO DEL CARIBE SA", clave="prueba123", companias="",
              opaca=False, aviso=False, como_mig=False):
        """Prepara el simulador como «Abrir MIG de prueba.cmd» (sin abrirlo: lo abre el bot, que entra solo).
        Con `companias`, la empresa se pide DESPUÉS de entrar (ventana COMPAÑIAS), como el MIG de verdad."""
        prog = os.path.join(self.tmp, "abrir.cmd")
        extra = 'set "SIM_MIG_COMPANIAS=%s"\r\n' % companias if companias else ""
        extra += 'set "SIM_MIG_COMPANIAS_OPACA=1"\r\n' if opaca else ""
        extra += 'set "SIM_MIG_AVISO_NCF=1"\r\n' if aviso else ""
        extra += 'set "SIM_MIG_LOGIN_COMO_MIG=1"\r\n' if como_mig else ""
        with open(prog, "w") as f:
            f.write('@echo off\r\nset "SIM_MIG_DB=%s"\r\nset "SIM_MIG_INICIO=login"\r\nset "SIM_MIG_USUARIO=prueba"\r\n'
                    'set "SIM_MIG_CLAVE=prueba123"\r\nset "SIM_MIG_EMPRESAS=%s"\r\nset "SIM_MIG_LOGIN_LOG=%s"\r\n%s'
                    'start "" "%s"\r\n' % (self.db, empresas, self.log, extra, self.exe))
        self.addCleanup(self.cerrar)
        r = mig.RegistradorMIG(espera=8, pausa=0.15)
        r.acceso = {"usuario": "prueba", "clave": clave, "programa": prog}
        r.empresas, r.empresa = EMPRESAS, EMPRESA_91
        return r

    def cerrar(self):
        """Cierra SOLO los simuladores de esta prueba (los que salen de su carpeta temporal), nunca otro abierto."""
        subprocess.run(["powershell", "-NoProfile", "-Command",
                        "Get-Process SimuladorMIG -ErrorAction SilentlyContinue | Where-Object { $_.Path -like $env:SIM_DIR } "
                        "| Stop-Process -Force"], capture_output=True, env=dict(os.environ, SIM_DIR=self.dir + "*"))
        time.sleep(0.5)

    def registradas(self):
        if not os.path.exists(self.db):
            return []
        with open(self.db, encoding="utf-8-sig") as f:
            return json.load(f)

    def entradas(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8-sig") as f:
            return f.read().splitlines()

    def registrar(self, r, **cambios):
        d = doc_ejemplo(**cambios)
        return r.registrar("f.jpg", d, validar(d))

    def test_entra_solo_registra_y_no_repite(self):
        r = self.abrir()
        res = self.registrar(r)
        self.assertEqual(res.estado, "registrada", "\n".join([res.motivo] + res.pasos + self.entradas()))
        self.assertIn("Entró a MIG con el usuario prueba", res.pasos)
        self.assertEqual(res.mig["neto"], 1180.0)
        (x,) = self.registradas()
        self.assertEqual((x["empresa"], x["rnc"], x["numero"], x["ncf"], x["fecha"]), ("91   EMPRESA DEMO SRL", "401000008", "A-77", "123", "30/11/2026"))
        self.assertEqual((x["subtotal"], x["itbis"], x["neto"], x["cod_retencion"], x["impreso"]), (1000, 180, 1180, "00", False))
        self.assertEqual(len(self.entradas()), 1)
        self.assertTrue(all("prueba123" not in p for p in res.pasos), "la contraseña nunca va a los pasos")
        res = self.registrar(r)
        self.assertEqual(res.estado, "error")
        self.assertIn("ya está registrado", res.motivo)
        self.assertEqual(len(self.registradas()), 1)
        res = self.registrar(r, ncf="B0100000124", numero_factura="A-78", monto_bienes=500.0, subtotal=500.0, itbis=90.0, total=590.0)
        self.assertEqual(res.estado, "registrada", res.motivo)
        self.assertEqual(len(self.entradas()), 1, "ya estaba dentro: no vuelve a entrar")

    def test_suplidor_que_no_existe_o_sin_cuenta(self):
        r = self.abrir()
        res = self.registrar(r, suplidor_rnc="130500012")
        self.assertEqual(res.estado, "error")
        self.assertIn("no existe en MIG", res.motivo)
        self.assertTrue(res.motivo.startswith("Paso 7 de 11 (Buscar el suplidor por su RNC): "), res.motivo)
        self.assertEqual(res.paso, 7)
        self.assertEqual([p for p in res.pasos if p.startswith("Paso ")], ["Paso %d de 11: %s" % (n, e) for n, e in
                                                                          enumerate(mig.ETAPAS[:7], 1)])
        res = self.registrar(r, suplidor_rnc="401000032")
        self.assertEqual(res.estado, "error")
        self.assertNotIn("Paso 2 de 11: Abrir MIG y esperar su pantalla de entrada", res.pasos, "ya estaba dentro: no lo abre")
        self.assertIn("no tiene cuenta contable", res.motivo)
        self.assertEqual(self.registradas(), [])
        self.assertEqual(self.registrar(r).estado, "registrada", "después de cancelar, la pantalla sirve para la siguiente")

    def test_empresa_equivocada_o_de_prueba(self):
        r = self.abrir()
        r.empresa = "92 - SERVICIOS DEMO DEL CARIBE SA"                # entra en la 92 (la de la factura)…
        self.assertEqual(self.registrar(r, cliente_rnc="131900178").estado, "registrada")
        r.empresa = EMPRESA_91                                          # …y la siguiente es de la 91
        res = self.registrar(r, ncf="B0100000500")
        self.assertEqual(res.estado, "error")
        self.assertIn("cambia de empresa", res.motivo)
        self.cerrar()
        r = self.abrir(empresas="01   PRUEBAS DEMO")
        r.empresas, r.empresa = [], None
        res = self.registrar(r)
        self.assertEqual(res.estado, "error")
        self.assertIn("empresa de prueba", res.motivo)

    def test_contrasena_mala_no_insiste(self):
        r = self.abrir(clave="equivocada")
        res = self.registrar(r)
        self.assertEqual(res.estado, "error")
        self.assertIn("no dejó entrar", res.motivo)
        self.assertNotIn("equivocada", res.motivo + " ".join(res.pasos))
        self.assertTrue(res.motivo.startswith("Paso 3 de 11 (Entrar con usuario y contraseña): "), res.motivo)
        res = self.registrar(r)
        self.assertIn("No se vuelve a intentar", res.motivo)
        self.assertTrue(res.motivo.startswith("Paso 3 de 11 "), "las demás dicen el mismo paso: " + res.motivo)
        self.assertEqual(len(self.entradas()), 1, "un solo intento: no bloquea el usuario")
        self.assertIn("ok=False", self.entradas()[0])

    def test_solo_llenar(self):
        r = self.abrir()
        r.salvar = False
        res = self.registrar(r)
        self.assertEqual(res.estado, "llenada", res.motivo)
        self.assertEqual(self.registradas(), [])
        self.assertEqual(r._leer("numero"), "A-77", "queda en la pantalla para revisarla")

    def test_entrada_como_la_de_mig(self):
        """«Login», contraseña con «*» y botón «Entrar», como la pantalla de entrada del MIG de verdad."""
        r = self.abrir(companias=self.COMPANIAS, aviso=True, como_mig=True)
        res = self.registrar(r)
        self.assertEqual(res.estado, "registrada", "\n".join([res.motivo] + res.pasos + self.entradas()))
        self.assertIn("Entró a MIG con el usuario prueba", res.pasos)
        self.assertEqual(res.paso, 11)
        self.assertEqual([p for p in res.pasos if p.startswith("Paso ")], ["Paso %d de 11: %s" % (n, e) for n, e in
                                                                          enumerate(mig.ETAPAS, 1)])
        self.assertEqual(self.registradas()[0]["empresa"], "91   EMPRESA DEMO SRL")

    COMPANIAS = "91   EMPRESA DEMO SRL|92   SERVICIOS DEMO DEL CARIBE SA|105   OTRA DEMO SRL"

    def test_companias_y_aviso_de_comprobantes(self):
        r = self.abrir(companias=self.COMPANIAS, aviso=True)
        r.empresa = "92 - SERVICIOS DEMO DEL CARIBE SA"
        res = self.registrar(r, cliente_rnc="131900178")
        self.assertEqual(res.estado, "registrada", "\n".join([res.motivo] + res.pasos + self.entradas()))
        self.assertIn("MIG pidió la compañía: se eligió 92 - SERVICIOS DEMO DEL CARIBE SA", res.pasos)
        self.assertTrue(any(p.startswith("MIG avisó «") and "AGOTADOS" in p and p.endswith("se cerró el aviso") for p in res.pasos),
                        "\n".join(res.pasos))
        self.assertEqual(self.registradas()[0]["empresa"], "92   SERVICIOS DEMO DEL CARIBE SA")
        self.assertEqual([x for x in self.entradas() if x.startswith("compania=")], ["compania=92"])

    def test_companias_que_windows_no_deja_leer(self):
        r = self.abrir(companias=self.COMPANIAS, opaca=True)
        r.empresas = EMPRESAS + [{"codigo": "105", "nombre": "OTRA DEMO SRL", "rnc": "131900186"}]
        res = self.registrar(r)
        self.assertEqual(res.estado, "registrada", "\n".join([res.motivo] + res.pasos + self.entradas()))
        self.assertIn("MIG pidió la compañía: se eligió 91 - EMPRESA DEMO SRL (por su lugar en la lista)", res.pasos)
        self.assertEqual(self.registradas()[0]["empresa"], "91   EMPRESA DEMO SRL")

    def test_compania_que_no_esta(self):
        r = self.abrir(companias="91   EMPRESA DEMO SRL")
        r.empresa = "92 - SERVICIOS DEMO DEL CARIBE SA"
        res = self.registrar(r, cliente_rnc="131900178")
        self.assertEqual(res.estado, "error")
        self.assertIn("no está en la lista de COMPAÑIAS", res.motivo)
        self.assertEqual(self.registradas(), [])

    def test_sin_usuario_guardado_espera_a_la_persona(self):
        r = self.abrir()
        r.programa, r.acceso = r.acceso["programa"], None             # «Programa de MIG» puesto, sin usuario guardado
        r.mapa = dict(r.mapa, espera_entrada_manual=3)
        res = self.registrar(r)
        self.assertEqual(res.estado, "error")
        self.assertIn("MIG estaba cerrado: se abrió «abrir.cmd»", res.pasos)
        self.assertIn("MIG está en su pantalla de entrada: esperando a que entres con tu usuario", res.pasos)
        self.assertIn("sigue en su pantalla de entrada", res.motivo)
        self.assertEqual(self.entradas(), [], "no escribe nada en la entrada")
        res = self.registrar(r)
        self.assertIn("sigue en su pantalla de entrada", res.motivo, "en la misma tanda no vuelve a esperar")


if __name__ == "__main__":
    unittest.main()
