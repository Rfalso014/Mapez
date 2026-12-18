"""Pruebas de la sección «Facturas» (v4.4): reglas de la DGII, asiento, ajustes, la corrida de análisis (con el lector
simulado: la carpeta de entrada queda idéntica, no se repite lo ya leído, duplicadas, ventas propias), el registro en MIG
con un registrador simulado (nunca dos veces la misma), los secretos (la clave de Claude y la contraseña de MIG nunca
salen por la API ni a un archivo y no se mezclan con Accesos), la API, que si faltan piezas no se rompe nada, y la página.

Todo con datos inventados (empresas «DEMO», RNC de prueba) y en carpetas temporales.
"""

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for ruta in (RAIZ, os.path.join(RAIZ, "tests")):
    if ruta not in sys.path:
        sys.path.insert(0, ruta)

from test_integracion import HAY_PLAYWRIGHT  # noqa: E402
from test_servidor_ui import BaseApi  # noqa: E402
from webbot import secretos  # noqa: E402
from webbot.facturas import api as facturas_api  # noqa: E402
from webbot.facturas import clave, contabilidad, mig, motor, validaciones  # noqa: E402
from webbot.facturas.esquema import DocumentoFiscal  # noqa: E402

RNC_SUPLIDOR = "401000008"          # FERRETERIA DEMO (inventado, con dígito verificador bueno)
RNC_PROPIO = "131999999"            # EMPRESA DEMO SRL (la «nuestra»)
EMPRESAS = [{"codigo": "91", "nombre": "EMPRESA DEMO SRL", "rnc": RNC_PROPIO}]
CLAVE_FALSA = "sk-ant-api03-PRUEBA-" + "x" * 30 + "QWER"


def doc_ejemplo(**cambios):
    """Una factura de crédito fiscal que cuadra (1000 + 18 % = 1180), de un suplidor a nuestra empresa."""
    datos = dict(
        es_factura=True, tipo_documento="factura_credito_fiscal", confianza="alta", motivo_clasificacion="prueba",
        suplidor_nombre_comercial="FERRETERIA DEMO", suplidor_razon_social="FERRETERIA DEMO SRL", suplidor_rnc=RNC_SUPLIDOR,
        suplidor_direccion=None, suplidor_telefono=None, cliente_nombre="EMPRESA DEMO SRL", cliente_rnc=RNC_PROPIO,
        numero_factura="A-77", ncf="B0100000123", ncf_vencimiento=None, ncf_modificado=None, fecha_factura="2026-11-30",
        fecha_vencimiento_pago=None, condicion_pago="credito", moneda="DOP", tasa_cambio=None, monto_bienes=1000.0,
        monto_servicios=0.0, descuento=0.0, subtotal=1000.0, impuesto_selectivo=None, propina_legal=None,
        otros_impuestos=None, porcentaje_itbis=18.0, itbis=180.0, itbis_retenido=None, isr_retenido=None, total=1180.0,
        tipo_gasto_606="02", concepto="CEMENTO GRIS", lineas=[], observaciones=[])
    datos.update(cambios)
    return DocumentoFiscal(**datos)


def envejecer(ruta):
    """Que el archivo parezca «terminado de bajar» (la corrida no toca los de menos de 30 s)."""
    viejo = time.time() - 3600
    os.utime(ruta, (viejo, viejo))


# ======================================================================== 1. reglas de la DGII y asiento
class TestReglas(unittest.TestCase):
    def test_rnc_y_cedula(self):
        self.assertTrue(validaciones.rnc_valido(RNC_SUPLIDOR))
        self.assertFalse(validaciones.rnc_valido("401000009"))
        self.assertTrue(validaciones.cedula_valida("00113918205"))
        self.assertFalse(validaciones.cedula_valida("00113918206"))
        self.assertTrue(validaciones.identificacion_valida(validaciones.solo_digitos("401-00000-8")))

    def test_ncf_normal_y_electronico(self):
        b = validaciones.analizar_ncf("b0100000123")
        self.assertEqual((b.valido, b.electronico, b.prefijo, b.secuencia), (True, False, "B01", "0000000123"))
        e = validaciones.analizar_ncf("E310000000123")
        self.assertEqual((e.valido, e.electronico, e.prefijo), (True, True, "E31"))
        self.assertFalse(validaciones.analizar_ncf("B01123").valido)

    def test_mayusculas_sin_acentos_conserva_las_posiciones(self):
        t = "Compañía Ñandú, Ítbis"
        n = validaciones.mayusculas_sin_acentos(t)
        self.assertEqual(n, "COMPANIA NANDU, ITBIS")
        self.assertEqual(len(n), len(t))
        self.assertEqual(contabilidad.normalizar("Ferretería Demo, S.R.L."), "FERRETERIA DEMO")

    def test_validar(self):
        self.assertEqual(validaciones.validar(doc_ejemplo()).estado, "OK")
        mal = validaciones.validar(doc_ejemplo(total=1200.0))
        self.assertEqual(mal.estado, "ERROR")
        self.assertIn("no cuadran", " ".join(mal.errores))
        self.assertEqual(validaciones.validar(doc_ejemplo(ncf=None)).estado, "ERROR")
        self.assertEqual(validaciones.validar(doc_ejemplo(suplidor_rnc="401000009")).estado, "ERROR")
        consumo = validaciones.validar(doc_ejemplo(ncf="B0200000123"))
        self.assertEqual(consumo.estado, "REVISAR")
        self.assertFalse(consumo.itbis_deducible, "factura de consumo: el ITBIS va al costo")

    def test_asiento_cuadra_y_la_nota_de_credito_se_invierte(self):
        for d in (doc_ejemplo(), doc_ejemplo(ncf="B0400000009", tipo_documento="nota_credito")):
            lineas = contabilidad.asiento_sugerido(d, validaciones.validar(d), None, motor.AJUSTES_DEFECTO["cuentas"])
            self.assertTrue(lineas)
            self.assertAlmostEqual(sum(x.debito for x in lineas), sum(x.credito for x in lineas), places=2)
            self.assertAlmostEqual(sum(x.debito for x in lineas), 1180.0, places=2)

    def test_empresa_destino_y_venta_propia(self):
        d = doc_ejemplo()
        self.assertEqual(contabilidad.detectar_empresa(d, EMPRESAS), "91 - EMPRESA DEMO SRL")
        self.assertEqual(contabilidad.empresa_emisora(d, EMPRESAS), "")
        venta = doc_ejemplo(suplidor_rnc=RNC_PROPIO, suplidor_nombre_comercial="EMPRESA DEMO SRL")
        self.assertEqual(contabilidad.empresa_emisora(venta, EMPRESAS), "91 - EMPRESA DEMO SRL")


# ======================================================================== 2. ajustes
class TestAjustes(unittest.TestCase):
    def setUp(self):
        self.cd = tempfile.mkdtemp(prefix="botweb_fact_")
        self.addCleanup(shutil.rmtree, self.cd, True)

    def test_se_guardan_y_se_limpian(self):
        a = motor.guardar_ajustes(self.cd, {
            "carpetas_entrada": [" C:/a ", "C:/a", "", "C:/b"], "carpeta_salida": " Salida ", "lector": "claude",
            "modelo": "claude-opus-5-5", "cuentas": {"proveedores": " 2120299 ", "inventada": "1"},
            "empresas": [{"codigo": "91", "nombre": " EMPRESA DEMO SRL ", "rnc": RNC_PROPIO}, {"codigo": "x", "nombre": ""}],
            "mig": {"auto": 1, "nada": True}, "mig_entrar": {"activo": True, "usuario": " prueba ", "programa": '"C:/mig.exe"'}})
        self.assertEqual(a["carpetas_entrada"], ["C:/a", "C:/b"])
        self.assertEqual(a["carpeta_salida"], "Salida")
        self.assertEqual(a["cuentas"]["proveedores"], "2120299")
        self.assertNotIn("inventada", a["cuentas"])
        self.assertEqual([e["nombre"] for e in a["empresas"]], ["EMPRESA DEMO SRL"])
        self.assertIs(a["mig"]["auto"], True)
        self.assertNotIn("nada", a["mig"])
        self.assertEqual(a["mig_entrar"]["usuario"], "prueba")
        self.assertEqual(a["mig_entrar"]["programa"], "C:/mig.exe")
        self.assertEqual(motor.leer_ajustes(self.cd), a)
        self.assertNotIn("clave", json.dumps(a), "la contraseña de MIG nunca va en los ajustes")

    def test_valores_no_validos(self):
        with self.assertRaises(motor.ErrorFacturas):
            motor.guardar_ajustes(self.cd, {"lector": "otro"})
        with self.assertRaises(motor.ErrorFacturas):
            motor.guardar_ajustes(self.cd, {"modelo": "gpt"})
        self.assertEqual(motor.leer_ajustes(self.cd)["lector"], "local", "por defecto se lee en esta PC, sin IA")

    def test_imprimir_por_empresa(self):
        a = motor.guardar_ajustes(self.cd, {"empresas": EMPRESAS, "mig": {"imprimir": False}, "imprimir_empresas": {"91": True}})
        self.assertTrue(motor.imprimir_para(a, "91 - EMPRESA DEMO SRL"))
        self.assertFalse(motor.imprimir_para(a, "92 - OTRA"))


# ======================================================================== 3. la corrida (lector simulado)
class RegistradorFalso:
    """Hace de MIG: anota lo que le piden registrar."""

    def __init__(self, estado="registrada"):
        self.estado, self.pedidas = estado, []
        self.imprimir, self.empresa, self.empresas, self.acceso = False, None, [], None

    def registrar(self, archivo, doc, val):
        self.pedidas.append((archivo, self.empresa))
        r = mig.Resultado(archivo, self.estado)
        for n in range(1, 8 if self.estado == "error" else len(mig.ETAPAS) + 1):
            r.etapa(n)
        r.motivo = r.con_paso("El suplidor no existe en MIG") if self.estado == "error" else "simulado"
        return r


class TestCorrida(unittest.TestCase):
    DOCS = {
        "a_buena.jpg": doc_ejemplo(),
        "b_repetida.jpg": doc_ejemplo(numero_factura="A-78"),                    # mismo RNC y NCF que a
        "c_cotizacion.pdf": doc_ejemplo(es_factura=False, tipo_documento="cotizacion", ncf=None),
        "d_venta.png": doc_ejemplo(suplidor_rnc=RNC_PROPIO, suplidor_nombre_comercial="EMPRESA DEMO SRL", ncf="B0100000999"),
        "e_no_cuadra.xml": doc_ejemplo(ncf="B0100000124", total=999.0),
    }

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="botweb_fact_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cd, self.salida = os.path.join(self.tmp, "datos"), os.path.join(self.tmp, "salida")
        self.entrada = os.path.join(self.tmp, "entrada")
        os.makedirs(os.path.join(self.entrada, "sub"))
        for i, n in enumerate(self.DOCS):
            ruta = os.path.join(self.entrada, "sub" if n.startswith("e") else "", n)
            with open(ruta, "wb") as f:
                f.write(b"documento %d" % i)
            envejecer(ruta)
        with open(os.path.join(self.entrada, "notas.txt"), "w") as f:
            f.write("no es un documento")
        motor.guardar_ajustes(self.cd, {"empresas": EMPRESAS})
        self.leidos = []

    def analizar(self, client, ruta, modelo):
        self.leidos.append(ruta.name)
        return self.DOCS[ruta.name]

    def foto(self):
        res = {}
        for raiz, _d, ns in os.walk(self.entrada):
            for n in ns:
                p = os.path.join(raiz, n)
                with open(p, "rb") as f:
                    res[p] = (f.read(), os.path.getmtime(p))
        return res

    def procesar(self, **kw):
        return motor.procesar(self.cd, [self.entrada], self.salida, "claude-opus-5-5", None, analizar_fn=self.analizar, **kw)

    def test_analiza_valida_y_no_toca_la_entrada(self):
        antes = self.foto()
        r = self.procesar()
        self.assertEqual(self.foto(), antes, "la carpeta de entrada queda idéntica byte a byte")
        estados = {f["archivo"]: f["estado"] for f in r["filas"]}
        self.assertEqual(estados, {"a_buena.jpg": "OK", "b_repetida.jpg": "DUPLICADA", "c_cotizacion.pdf": "NO ES FACTURA",
                                   "d_venta.png": "VENTA PROPIA", "e_no_cuadra.xml": "ERROR"})
        self.assertEqual(sorted(self.leidos), sorted(self.DOCS), "el .txt no se lee")
        self.assertTrue(os.path.isfile(r["excel"]))
        from openpyxl import load_workbook
        self.assertIn("MIG Creditos", load_workbook(r["excel"]).sheetnames)
        self.assertEqual(motor.leer_ultimo(self.cd)["conteo"], r["conteo"])
        self.assertEqual({f["empresa"] for f in r["filas"] if f["archivo"] == "a_buena.jpg"}, {"91 - EMPRESA DEMO SRL"})

    def test_no_repite_lo_ya_leido_salvo_que_se_pida(self):
        self.procesar()
        self.leidos.clear()
        r = self.procesar()
        self.assertEqual(self.leidos, [], "lo ya analizado no se vuelve a leer (ni a pagar)")
        self.assertEqual(r["mensaje"], "No hay facturas nuevas")
        r = self.procesar(forzar=True)
        self.assertEqual(len(self.leidos), len(self.DOCS))
        estados = {f["archivo"]: f["estado"] for f in r["filas"]}
        self.assertEqual(estados["a_buena.jpg"], "OK", "al volver a analizar no es duplicada de sí misma")
        self.assertEqual(estados["b_repetida.jpg"], "DUPLICADA")

    def test_lo_que_se_esta_descargando_espera(self):
        nuevo = os.path.join(self.entrada, "z_bajando.jpg")
        with open(nuevo, "wb") as f:
            f.write(b"...")
        corrida = motor.Corrida()
        self.procesar(corrida=corrida)
        self.assertNotIn("z_bajando.jpg", self.leidos)
        self.assertTrue(any("descargando" in x for x in corrida.estado()["lineas"]))

    def test_registrar_en_mig_solo_las_buenas_y_nunca_dos_veces(self):
        self.procesar()
        reg = RegistradorFalso()
        motor.registrar_en_mig(self.cd, registrador=reg)
        self.assertEqual(reg.pedidas, [("a_buena.jpg", "91 - EMPRESA DEMO SRL")])
        u = motor.leer_ultimo(self.cd)
        self.assertEqual(next(f for f in u["filas"] if f["archivo"] == "a_buena.jpg")["mig"]["estado"], "registrada")
        reg2 = RegistradorFalso()
        motor.registrar_en_mig(self.cd, registrador=reg2)
        self.assertEqual(reg2.pedidas, [], "ya registrada: no se repite")

    def test_si_falla_dice_en_que_paso(self):
        self.procesar()
        corrida = motor.Corrida()
        motor.registrar_en_mig(self.cd, registrador=RegistradorFalso("error"), corrida=corrida)
        m = next(f for f in motor.leer_ultimo(self.cd)["filas"] if f["archivo"] == "a_buena.jpg")["mig"]
        self.assertEqual(m["paso"], 7)
        self.assertEqual(m["motivo"], "Paso 7 de 11 (Buscar el suplidor por su RNC): El suplidor no existe en MIG")
        self.assertEqual(m["pasos"][0], "Paso 1 de 11: Ver si MIG está abierto")
        self.assertIn("      Paso 7 de 11: Buscar el suplidor por su RNC", corrida.lineas, "los pasos van al registro")
        self.assertFalse(os.path.exists(os.path.join(self.cd, "mig_registradas.json")))

    def test_solo_llenar_para_en_la_primera(self):
        self.DOCS = dict(self.DOCS, **{"b_repetida.jpg": doc_ejemplo(ncf="B0100000200")})
        motor.guardar_ajustes(self.cd, {"mig": {"salvar": False}})
        self.procesar()
        reg = RegistradorFalso("llenada")
        motor.registrar_en_mig(self.cd, registrador=reg)
        self.assertEqual(len(reg.pedidas), 1, "deja UNA llenada para revisarla")
        self.assertFalse(os.path.exists(os.path.join(self.cd, "mig_registradas.json")), "llenada no es registrada")

    def test_registrar_sin_analizar(self):
        with self.assertRaises(motor.ErrorFacturas):
            motor.registrar_en_mig(self.cd, registrador=RegistradorFalso())

    def test_un_documento_que_falla_no_para_los_demas(self):
        def analizar(client, ruta, modelo):
            if ruta.name == "a_buena.jpg":
                raise motor.ErrorFacturas("No se pudo leer texto en la imagen")
            return self.DOCS[ruta.name]
        r = motor.procesar(self.cd, [self.entrada], self.salida, "claude-opus-5-5", None, analizar_fn=analizar)
        estados = {f["archivo"]: f["estado"] for f in r["filas"]}
        self.assertEqual(estados["a_buena.jpg"], "ERROR")
        self.assertEqual(estados["b_repetida.jpg"], "OK", "sin la primera, la segunda ya no es duplicada")
        with open(os.path.join(self.cd, "historial.json"), encoding="utf-8") as f:
            historial = json.load(f)
        self.assertEqual(len(historial), len(self.DOCS) - 1, "la que falló se reintenta la próxima vez")

    def test_el_lector_local_recibe_nuestras_empresas(self):
        vistos = {}

        def leer(ruta, rnc_propios, nombres):
            vistos.update(nombres)
            return doc_ejemplo()
        with mock.patch("webbot.facturas.lector_local.leer", leer):
            motor.procesar(self.cd, [self.entrada], self.salida, "claude-opus-5-5", None)
        self.assertEqual(vistos, {RNC_PROPIO: "EMPRESA DEMO SRL"})


# ======================================================================== 4. secretos
class TestSecretos(unittest.TestCase):
    def setUp(self):
        self.mem = secretos.AlmacenMemoria()
        clave.usar_almacen(self.mem)
        self.addCleanup(clave.usar_almacen, None)

    def test_clave_de_claude(self):
        for mala in ("", "hola", "sk-ant-corta"):
            with self.assertRaises(ValueError):
                clave.guardar(mala)
        clave.guardar(" " + CLAVE_FALSA[:20] + "\n" + CLAVE_FALSA[20:] + " ")
        self.assertEqual(clave.obtener(), CLAVE_FALSA, "se quitan espacios y saltos de línea pegados")
        self.assertEqual(clave.estado(), {"guardada": True, "final": "QWER"})
        self.assertEqual(list(self.mem.datos), [("BotWeb-Facturas", "anthropic_api_key")], "no se mezcla con Accesos")
        clave.borrar()
        clave.borrar()                                      # dos veces no falla
        self.assertEqual(clave.estado(), {"guardada": False, "final": ""})

    def test_contrasena_de_mig(self):
        with self.assertRaises(ValueError):
            clave.guardar_mig("   ")
        clave.guardar_mig("prueba 123+%")
        self.assertEqual(clave.obtener_mig(), "prueba 123+%")
        self.assertEqual(clave.estado_mig(), {"guardada": True})
        clave.borrar_mig()
        self.assertIsNone(clave.obtener_mig())

    def test_acceso_mig_solo_si_esta_todo(self):
        a = dict(motor.AJUSTES_DEFECTO, mig_entrar={"activo": True, "usuario": "prueba", "programa": "C:/mig.exe"})
        self.assertIsNone(motor.acceso_mig(a), "sin contraseña guardada: se entra a mano")
        clave.guardar_mig("prueba123")
        self.assertEqual(motor.acceso_mig(a), {"usuario": "prueba", "clave": "prueba123", "programa": "C:/mig.exe"})
        a["mig_entrar"] = dict(a["mig_entrar"], activo=False)
        self.assertIsNone(motor.acceso_mig(a))

    def test_si_falla_el_administrador_de_credenciales(self):
        class Roto(secretos.AlmacenMemoria):
            def set_password(self, *a):
                raise RuntimeError("bloqueado")

            def get_password(self, *a):
                raise RuntimeError("bloqueado")
        clave.usar_almacen(Roto())
        with self.assertRaises(secretos.ErrorSecreto):
            clave.guardar(CLAVE_FALSA)
        self.assertEqual(clave.estado(), {"guardada": False, "final": ""})


# ======================================================================== 5. piezas que faltan
class TestPiezas(unittest.TestCase):
    def test_lista_lo_que_falta_sin_romperse(self):
        with mock.patch.object(motor, "_hay", lambda m: m not in ("rapidocr_onnxruntime", "pywinauto")):
            self.assertEqual(motor.faltan_piezas("local"), ["rapidocr-onnxruntime"])
            self.assertTrue(motor.falta_pywinauto())
        with mock.patch.object(motor, "_anthropic_funciona", lambda: False):
            self.assertEqual(motor.faltan_piezas("claude"), ["anthropic"])


# ======================================================================== 6. la API
class BaseFacturasApi(BaseApi):
    def setUp(self):
        super().setUp()
        self.mem = secretos.AlmacenMemoria()
        clave.usar_almacen(self.mem)
        self.addCleanup(clave.usar_almacen, None)
        self.abiertos = []
        self.app.abrir_en_sistema = lambda ruta, carpeta=False: self.abiertos.append(ruta)


class TestApi(BaseFacturasApi):
    def todo_lo_guardado(self):
        textos = []
        for raiz, _d, ns in os.walk(self.tmp):
            for n in ns:
                with open(os.path.join(raiz, n), "rb") as f:
                    textos.append(f.read().decode("utf-8", "replace"))
        return "\n".join(textos)

    def test_la_clave_y_la_contrasena_nunca_salen(self):
        r = self.api("PUT", "facturas/clave", {"clave": CLAVE_FALSA})
        self.assertEqual(r["clave"], {"guardada": True, "final": "QWER"})
        self.api("PUT", "facturas/mig_clave", {"clave": "MiClaveDeMIG-987"})
        todo = json.dumps(self.api("GET", "facturas"))
        for secreto in (CLAVE_FALSA, "MiClaveDeMIG-987"):
            self.assertNotIn(secreto, todo)
            self.assertNotIn(secreto, self.todo_lo_guardado(), "ni en la base de datos ni en ningún archivo")
        self.assertIn('"guardada": true', todo)
        codigo, r = self.llamar("PUT", "api/facturas/clave", {"clave": "no-es-una-clave"})
        self.assertEqual(codigo, 400)
        self.assertIn("sk-ant-", r["error"])
        self.assertEqual(self.api("DELETE", "facturas/clave")["clave"]["guardada"], False)
        self.assertEqual(self.api("DELETE", "facturas/mig_clave")["mig_clave"]["guardada"], False)

    def test_probar_sin_clave(self):
        codigo, r = self.llamar("POST", "api/facturas/clave/probar", {})
        self.assertEqual(codigo, 400)
        self.assertIn("Primero guarda la clave", r["error"])

    def test_ajustes_y_errores(self):
        r = self.api("PUT", "facturas/ajustes", {"carpetas_entrada": ["Facturas"], "empresas": EMPRESAS})
        self.assertEqual(r["ajustes"]["empresas"][0]["codigo"], "91")
        self.assertTrue(r["salida"].endswith("Facturas analizadas"))
        self.assertTrue(os.path.isdir(os.path.dirname(facturas_api.carpeta_datos(self.app))))
        self.assertEqual(self.llamar("PUT", "api/facturas/ajustes", {"lector": "x"})[0], 400)
        self.assertEqual(self.llamar("GET", "api/facturas/inventada")[0], 404)
        self.assertEqual(self.llamar("POST", "api/facturas/abrir", {"que": "nada"})[0], 400)
        codigo, r = self.llamar("POST", "api/facturas/abrir", {"que": "documento", "ruta": os.path.join(self.tmp, "b.db")})
        self.assertEqual(codigo, 400, "solo abre documentos del último análisis")
        self.assertEqual(self.abiertos, [])
        self.api("POST", "facturas/abrir", {"que": "suplidores"})
        self.assertTrue(self.abiertos and self.abiertos[0].endswith("suplidores.csv"))

    def test_analizar_sin_piezas_avisa(self):
        with mock.patch.object(motor, "faltan_piezas", lambda lector="local": ["rapidocr-onnxruntime"]):
            r = self.api("GET", "facturas")
            self.assertEqual(r["faltan_piezas"], ["rapidocr-onnxruntime"])
            codigo, r = self.llamar("POST", "api/facturas/analizar", {})
        self.assertEqual(codigo, 400)
        self.assertIn("rapidocr-onnxruntime", r["error"])

    def test_analizar_por_la_api(self):
        entrada = os.path.join(self.tmp, "entrada")
        os.makedirs(entrada)
        ruta = os.path.join(entrada, "f1.jpg")
        with open(ruta, "wb") as f:
            f.write(b"x")
        envejecer(ruta)
        self.api("PUT", "facturas/ajustes", {"carpetas_entrada": [entrada], "carpeta_salida": os.path.join(self.tmp, "out"),
                                             "empresas": EMPRESAS})
        with mock.patch.object(motor, "analizar", lambda client, ruta, modelo, **kw: doc_ejemplo()), \
                mock.patch.object(motor, "faltan_piezas", lambda lector="local": []):
            self.api("POST", "facturas/analizar", {})
            fin = time.time() + 30
            while self.api("GET", "facturas/estado")["corrida"]["en_curso"] and time.time() < fin:
                time.sleep(0.1)
        r = self.api("GET", "facturas/estado")
        self.assertEqual(r["ultimo"]["conteo"], {"OK": 1})
        self.api("POST", "facturas/abrir", {"que": "documento", "ruta": ruta})
        self.api("POST", "facturas/abrir", {"que": "excel"})
        self.assertEqual(self.abiertos[0], ruta)
        self.assertTrue(self.abiertos[1].endswith(".xlsx"))


# ======================================================================== 7. la página
@unittest.skipUnless(HAY_PLAYWRIGHT, "sin Playwright")
class TestPantalla(BaseFacturasApi):
    def test_la_pagina_de_facturas(self):
        from playwright.sync_api import sync_playwright
        p = sync_playwright().start()
        self.addCleanup(p.stop)
        nav = p.chromium.launch(channel="chrome", headless=True)
        self.addCleanup(nav.close)
        pg = nav.new_page(viewport={"width": 1280, "height": 900})
        errores = []
        pg.on("pageerror", lambda e: errores.append(str(e)))
        self.api("PUT", "facturas/clave", {"clave": CLAVE_FALSA})
        r = mig.Resultado("a_buena.jpg", "error")                   # una que MIG no dejó registrar
        for n in range(1, 8):
            r.etapa(n)
        r.motivo = r.con_paso("El suplidor no existe en MIG")
        cd = facturas_api.carpeta_datos(self.app)
        os.makedirs(cd, exist_ok=True)
        with open(os.path.join(cd, "ultimo.json"), "w", encoding="utf-8") as f:
            json.dump({"cuando": "2026-12-18T10:00:00", "mensaje": "1 factura", "filas": [
                {"archivo": "a_buena.jpg", "estado": "OK", "mig": {"estado": r.estado, "motivo": r.motivo,
                                                                   "pasos": r.pasos, "paso": r.paso}}]}, f)
        pg.goto(self.srv.url_con_token("facturas"), wait_until="load")
        pg.wait_for_selector("text=Carpetas y ajustes", timeout=20000)
        texto = pg.inner_text("#contenido")
        for t in ("Cómo se leen las fotos", "Analizar", "Registrar en MIG", "Empezar sola a una hora", "Guardar horario"):
            self.assertIn(t, texto)
        self.assertIn("MIG: Paso 7 de 11 (Buscar el suplidor por su RNC)", texto)
        pg.click("text=Ver los pasos (falló en el paso 7)")
        pasos = pg.inner_text("[data-mig-pasos]")
        self.assertIn("✓ Paso 6 de 11: Comprobar la empresa abierta en MIG", pasos)
        self.assertIn("✗ Paso 7 de 11: Buscar el suplidor por su RNC", pasos)
        self.assertNotIn(CLAVE_FALSA, pg.content())
        self.assertEqual(pg.locator('nav a[data-ruta="facturas"]').count(), 1)
        self.assertEqual(errores, [])


if __name__ == "__main__":
    unittest.main()
