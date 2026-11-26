"""Pruebas de la versión 4.1: «Enviar a InvScan».

Lo que pidió el usuario: Bot Web se instala en otra computadora («PC de la oficina») para bajar los reportes del ERP, y lo
que bajen los reportes marcados tiene que llegar SOLO al buzón de InvScan.  Si InvScan está apagado, nada se pierde: el
archivo espera en la cola y se manda después.  Aquí se comprueba que:

- sin `invscan_conexion.json` todo está apagado e invisible (la computadora del usuario no tiene ese archivo);
- un reporte marcado mete en la cola UNA COPIA de cada archivo (el original se puede mover) y la manda; si InvScan está
  apagado se queda en la cola y se entrega cuando vuelve; reenviar el mismo id es seguro;
- un 200 con «error» (InvScan no pudo cargar el archivo) NO se reintenta y se enseña el mensaje; 401 / 403 / 413 se
  quedan en la cola, en pausa, con el motivo claro;
- el token no aparece nunca en lo que se apunta ni en la base de datos;
- la casilla se guarda (reportes y Páginas), la API, `--invscan`, `--invscan-tarea` (con un schtasks falso: NUNCA se
  crea una tarea de verdad) y que el cuerpo multipart llega byte a byte.

El «InvScan» de las pruebas es un servidor http en 127.0.0.1: ninguna prueba sale a la red.  Tampoco se tocan la base de
datos real, el llavero ni las tareas de Windows.
"""

import contextlib
import datetime
import io
import json
import os
import re
import shutil
import socket
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for ruta in (RAIZ, os.path.join(RAIZ, "tests")):
    if ruta not in sys.path:
        sys.path.insert(0, ruta)

import bot  # noqa: E402
from test_integracion import HAY_PLAYWRIGHT  # noqa: E402
from test_servidor_ui import BaseApi  # noqa: E402
from test_v32 import pagina_simple  # noqa: E402
from webbot import VERSION, avisos, invscan, programador  # noqa: E402
from webbot.almacen import Almacen  # noqa: E402
from webbot.flujo import Flujo, Paso  # noqa: E402

TOKEN = "tok-SECRETO-0123456789abcdef"


# =========================================================== el «InvScan» de mentira (127.0.0.1)
def partir_multipart(cuerpo, tipo):
    """Un lector multipart independiente (no el del bot): {campo: {datos, filename, cabeceras}}."""
    m = re.search(r'boundary="?([^";]+)"?', tipo)
    assert m, tipo
    limite = m.group(1).encode("ascii")
    trozos = cuerpo.split(b"--" + limite)
    assert trozos[0] == b"", "el cuerpo empieza por el límite"
    assert trozos[-1] == b"--\r\n", "el cuerpo acaba con el límite de cierre"
    res = {}
    for t in trozos[1:-1]:
        assert t.startswith(b"\r\n") and t.endswith(b"\r\n"), t[:40]
        cab, datos = t[2:-2].split(b"\r\n\r\n", 1)
        cabeceras = cab.decode("utf-8").split("\r\n")
        disp = next(c for c in cabeceras if c.lower().startswith("content-disposition:"))
        nombre = re.search(r' name="([^"]*)"', disp).group(1)
        fn = re.search(r'filename="([^"]*)"', disp)
        res[nombre] = {"datos": datos, "filename": fn.group(1) if fn else None, "cabeceras": cabeceras}
    return res


class BuzonFalso:
    """Lo justo del buzón de InvScan: token, latido, archivos (con id repetido = la misma respuesta) y los fallos que
    se le pidan (`modo`: ok | error | 403 | 500; `codigo_por_nombre`: {nombre del archivo: 413})."""

    def __init__(self, puerto=0, token=TOKEN):
        self.token = token
        self.modo = "ok"
        self.codigo_por_nombre = {}
        self.recibidos = {}         # id -> {reporte, nombre, datos, resultado}
        self.peticiones = []        # (ruta, cabeceras)
        self.latidos = []
        dueño = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                return

            def responder(self, codigo, d):
                cuerpo = json.dumps(d, ensure_ascii=False).encode("utf-8")
                self.send_response(codigo)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(cuerpo)))
                self.end_headers()
                self.wfile.write(cuerpo)

            def do_POST(self):
                largo = int(self.headers.get("Content-Length") or 0)
                cuerpo = self.rfile.read(largo)
                dueño.peticiones.append((self.path, dict(self.headers)))
                auth = self.headers.get("Authorization") or ""
                if auth != "Bearer " + dueño.token:
                    # (como algunos servidores: repite lo que le llegó; el bot NO debe apuntarlo)
                    return self.responder(401, {"detail": "Token no válido para el buzón (%s)" % auth})
                if dueño.modo == "403":
                    return self.responder(403, {"detail": "El buzón solo acepta envíos por la red privada."})
                if self.path == invscan.RUTA_LATIDO:
                    dueño.latidos.append(json.loads(cuerpo.decode("utf-8")))
                    return self.responder(200, {"ok": True, "equipo": "PC de la oficina", "hora": "2026-11-24T10:00:00Z"})
                if self.path != invscan.RUTA_ARCHIVOS:
                    return self.responder(404, {"detail": "Not Found"})
                if dueño.modo == "500":
                    return self.responder(500, {"detail": "Internal Server Error"})
                partes = partir_multipart(cuerpo, self.headers.get("Content-Type") or "")
                nombre = partes["archivo"]["filename"]
                if dueño.codigo_por_nombre.get(nombre) == 413:
                    return self.responder(413, {"detail": "«%s» es demasiado grande (máximo 25 MB)." % nombre})
                fid = partes["id"]["datos"].decode("utf-8")
                if fid in dueño.recibidos:
                    return self.responder(200, dueño.recibidos[fid]["resultado"])
                if dueño.modo == "error":
                    resultado = {"estado": "error", "mensaje": "No se reconoce el formato de «%s»." % nombre,
                                 "tipo": None, "archivo": nombre}
                else:
                    resultado = {"estado": "ok", "mensaje": "Cargado: 12 filas.", "tipo": "equipos", "archivo": nombre}
                dueño.recibidos[fid] = {"reporte": partes["reporte"]["datos"].decode("utf-8"), "nombre": nombre,
                                        "datos": partes["archivo"]["datos"], "resultado": resultado,
                                        "cabeceras": partes["archivo"]["cabeceras"]}
                return self.responder(200, resultado)

        ThreadingHTTPServer.allow_reuse_address = False
        self.srv = ThreadingHTTPServer(("127.0.0.1", puerto), H)
        self.srv.daemon_threads = True
        self.puerto = self.srv.server_address[1]
        self._hilo = threading.Thread(target=self.srv.serve_forever, daemon=True)
        self._hilo.start()

    @property
    def url(self):
        return "http://127.0.0.1:%d" % self.puerto

    def archivos_pedidos(self):
        return len([p for p, _c in self.peticiones if p == invscan.RUTA_ARCHIVOS])

    def parar(self):
        self.srv.shutdown()
        self.srv.server_close()


def puerto_libre():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# =========================================================== base
class Base(unittest.TestCase):
    """Una base de datos temporal, una conexión temporal (por la variable de entorno) y unos archivos «descargados»."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="botweb_invscan_")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        avisos.usar_notificador(lambda t, x: None)
        self.addCleanup(avisos.usar_notificador, None)
        self.ruta_conexion = os.path.join(self.tmp, "invscan_conexion.json")
        p = mock.patch.dict(os.environ, {invscan.VARIABLE_CONEXION: self.ruta_conexion})
        p.start()
        self.addCleanup(p.stop)
        self.alm = Almacen(os.path.join(self.tmp, "datos", "bot.db"))
        self.addCleanup(self.alm.cerrar)
        self.descargas = os.path.join(self.tmp, "descargas")
        os.makedirs(self.descargas)
        self.lineas = []
        self.addCleanup(invscan.esperar_envios, 10)

    def conectar(self, url, token=TOKEN, equipo="PC de la oficina"):
        with open(self.ruta_conexion, "w", encoding="utf-8") as f:
            json.dump({"url": url, "token": token, "equipo": equipo}, f)

    def buzon(self, puerto=0):
        b = BuzonFalso(puerto)
        self.addCleanup(b.parar)
        return b

    def reporte(self, nombre="Inventario ERP", enviar=True):
        fl = Flujo(nombre=nombre, url="https://erp.example/", pasos=[Paso("abrir_url", url="https://erp.example/")])
        if enviar:
            fl.opciones[invscan.OPCION] = True
        return self.alm.guardar(fl)

    def descargado(self, nombre="Inventario 2026-11-24.xlsx", datos=None):
        ruta = os.path.join(self.descargas, nombre)
        with open(ruta, "wb") as f:
            f.write(datos if datos is not None else os.urandom(3000) + b"\r\n--x\r\n\r\n" + os.urandom(500))
        return ruta

    def apuntar(self, t):
        self.lineas.append(t)

    def todo_lo_guardado(self):
        """Lo que queda escrito en la base de datos y en la cola (para buscar el token)."""
        texto = "\n".join(self.alm._con().iterdump())
        carpeta = invscan.carpeta_cola(self.alm)
        for n in (os.listdir(carpeta) if os.path.isdir(carpeta) else []):
            with open(os.path.join(carpeta, n), "rb") as f:
                texto += f.read().decode("latin-1")
        return texto + "\n".join(self.lineas)


# =========================================================== 1. sin la conexión, nada
class TestSinConexion(Base):
    def test_sin_archivo_todo_apagado_e_invisible(self):
        self.assertIsNone(invscan.conexion())
        self.assertFalse(invscan.activo())
        self.assertIsNone(invscan.enganchar(self.alm))
        self.assertIsNone(self.alm.al_terminar_bien)
        self.assertEqual(invscan.estado(self.alm), {"activo": False, "problema_conexion": ""})
        rid = self.reporte()
        self.alm.registrar_ejecucion(rid, "ok", archivos=[self.descargado()])
        self.assertEqual(self.alm.invscan_contar_pendientes(), 0)
        self.assertFalse(os.path.isdir(invscan.carpeta_cola(self.alm)), "ni siquiera se crea la carpeta de la cola")
        self.assertEqual(invscan.principal_cli(self.alm, apuntar=self.apuntar), 2)

    def test_en_las_pruebas_nunca_se_usa_la_conexion_de_verdad(self):
        with mock.patch.dict(os.environ, {invscan.VARIABLE_CONEXION: ""}):
            self.assertEqual(invscan.ruta_conexion(), os.path.join(RAIZ, invscan.ARCHIVO_CONEXION))
            self.assertIsNone(invscan.conexion(), "con unittest cargado, sin la variable no se lee junto a bot.py")

    def test_conexiones_que_no_valen(self):
        for d, frase in (({"url": "https://x.ts.net"}, "token"), ({"token": "t"}, "dirección"),
                         ({"url": "http://invscan.ts.net", "token": "t"}, "https://"),
                         ({"url": "https://x.ts.net/?a=1", "token": "t"}, "no es válida")):
            with open(self.ruta_conexion, "w", encoding="utf-8") as f:
                json.dump(d, f)
            con, problema = invscan.leer_conexion()
            self.assertIsNone(con, d)
            self.assertIn(frase, problema)
        with open(self.ruta_conexion, "w", encoding="utf-8") as f:
            f.write("{no es json")
        self.assertIsNone(invscan.conexion())
        self.conectar("https://invscan-oficina.ejemplo.ts.net/", equipo="")
        con = invscan.conexion()
        self.assertEqual(con["url"], "https://invscan-oficina.ejemplo.ts.net")
        self.assertTrue(con["equipo"], "sin nombre, el de Windows")


class TestSinConexionEnLaApi(BaseApi):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {invscan.VARIABLE_CONEXION: os.path.join(self.tmp, "no-existe.json")})
        p.start()
        self.addCleanup(p.stop)

    def test_la_interfaz_no_ensena_nada(self):
        self.assertIs(self.api("GET", "estado")["invscan"], False)
        self.assertEqual(self.api("GET", "invscan")["activo"], False)
        codigo, _r = self.llamar("POST", "api/invscan/enviar", {})
        self.assertEqual(codigo, 404)
        pid = self.alm.guardar_pagina("P", pagina_simple())
        self.assertEqual(self.api("GET", "paginas/%d" % pid)["invscan"], {"visible": False, "activo": False})
        codigo, _r = self.llamar("POST", "api/paginas/%d/invscan" % pid, {"activo": True})
        self.assertEqual(codigo, 404)


# =========================================================== 2. la cola y la entrega
class TestColaYEntrega(Base):
    def test_invscan_apagado_se_queda_en_la_cola_y_se_entrega_al_volver(self):
        puerto = puerto_libre()
        self.conectar("http://127.0.0.1:%d" % puerto)
        invscan.enganchar(self.alm, mandar=False, apuntar=self.apuntar)
        rid = self.reporte()
        original = self.descargado()
        with open(original, "rb") as f:
            bytes_originales = f.read()
        self.alm.registrar_ejecucion(rid, "ok", archivos=[original])
        self.assertEqual(self.alm.invscan_contar_pendientes(), 1)
        fila = self.alm.invscan_filas()[0]
        self.assertEqual(fila["reporte"], "Inventario ERP")
        self.assertEqual(fila["nombre"], "Inventario 2026-11-24.xlsx")
        self.assertTrue(fila["ruta"].startswith(invscan.carpeta_cola(self.alm)))
        os.remove(original)                              # el usuario mueve lo descargado: la copia sigue
        self.assertTrue(os.path.isfile(fila["ruta"]))
        # InvScan apagado
        r = invscan.vaciar(self.alm, apuntar=self.apuntar)
        self.assertEqual((r["enviados"], r["pendientes"]), (0, 1))
        self.assertIn("No se pudo conectar con InvScan", r["motivo"])
        self.assertEqual(self.alm.invscan_filas()[0]["intentos"], 1)
        est = invscan.estado(self.alm)
        self.assertEqual(est["pendientes"], 1)
        self.assertIn("No se pudo conectar", est["problema"]["texto"])
        # vuelve
        b = self.buzon(puerto)
        r = invscan.vaciar(self.alm, apuntar=self.apuntar)
        self.assertEqual((r["enviados"], r["pendientes"], r["motivo"]), (1, 0, ""))
        (fid, llegado), = b.recibidos.items()
        self.assertEqual(fid, fila["uuid"])
        self.assertEqual(llegado["reporte"], "Inventario ERP")
        self.assertEqual(llegado["nombre"], "Inventario 2026-11-24.xlsx")
        self.assertEqual(llegado["datos"], bytes_originales, "llega byte a byte")
        f = self.alm.invscan_fila(fila["id"])
        self.assertEqual(f["estado_servidor"], "ok")
        self.assertTrue(f["enviado_en"])
        self.assertFalse(os.path.exists(fila["ruta"]), "lo entregado se borra de la cola")
        self.assertIsNone(invscan.estado(self.alm)["problema"], "ya no hay nada esperando: no se enseña el fallo viejo")
        _ruta, cab = b.peticiones[-1]
        self.assertEqual(cab.get("Authorization"), "Bearer " + TOKEN)

    def test_solo_los_reportes_marcados_y_solo_si_acaba_bien(self):
        self.conectar("http://127.0.0.1:%d" % puerto_libre())
        invscan.enganchar(self.alm, mandar=False, apuntar=self.apuntar)
        sin = self.reporte("Sin marcar", enviar=False)
        con = self.reporte("Marcado")
        self.alm.registrar_ejecucion(sin, "ok", archivos=[self.descargado("a.xlsx")])
        self.alm.registrar_ejecucion(con, "error", "falló", archivos=[self.descargado("b.xlsx")])
        self.alm.registrar_ejecucion(con, "ok", archivos=["b.xlsx", os.path.join(self.tmp, "no-existe.xlsx")])
        self.assertEqual(self.alm.invscan_contar_pendientes(), 0)
        self.alm.registrar_ejecucion(con, "ok", archivos=[self.descargado("c.xlsx"), self.descargado("d.pdf")])
        self.assertEqual(sorted(f["nombre"] for f in self.alm.invscan_filas()), ["c.xlsx", "d.pdf"])

    def test_tambien_las_paginas(self):
        self.conectar("http://127.0.0.1:%d" % puerto_libre())
        invscan.enganchar(self.alm, mandar=False, apuntar=self.apuntar)
        data = pagina_simple()
        data["opciones"][invscan.OPCION] = True
        pid = self.alm.guardar_pagina("Portal – Reportes", data)
        self.alm.registrar_ejecucion(None, "ok", archivos=[self.descargado("p.xlsx")], pagina_id=pid)
        (f,) = self.alm.invscan_filas()
        self.assertEqual((f["reporte"], f["nombre"]), ("Portal – Reportes", "p.xlsx"))
        self.assertEqual(invscan.nombres_marcados(self.alm), ["Portal – Reportes"])

    def test_se_manda_enseguida_y_la_tarea_espera_antes_de_salir(self):
        b = self.buzon()
        self.conectar(b.url)
        invscan.enganchar(self.alm, apuntar=self.apuntar)          # (mandar=True: en otro hilo)
        rid = self.reporte()
        self.alm.registrar_ejecucion(rid, "ok", archivos=[self.descargado()])
        self.assertTrue(invscan.esperar_envios(20))
        self.assertEqual(len(b.recibidos), 1)
        self.assertEqual(self.alm.invscan_contar_pendientes(), 0)

    def test_el_mismo_id_dos_veces_es_seguro(self):
        b = self.buzon()
        self.conectar(b.url)
        con = invscan.conexion()
        invscan.encolar(self.alm, "Inventario ERP", [self.descargado()])
        fila = self.alm.invscan_pendientes()[0]
        c1, r1 = invscan.enviar_archivo(con, fila)
        c2, r2 = invscan.enviar_archivo(con, fila)        # (como si no hubiera llegado la respuesta)
        self.assertEqual((c1, c2), ("ok", "ok"))
        self.assertEqual(r1, r2)
        self.assertEqual(b.archivos_pedidos(), 2)
        self.assertEqual(len(b.recibidos), 1, "InvScan lo guarda una sola vez")

    def test_dos_procesos_no_mandan_el_mismo_a_la_vez(self):
        invscan.encolar(self.alm, "R", [self.descargado()])
        fid = self.alm.invscan_pendientes()[0]["id"]
        self.assertTrue(self.alm.invscan_tomar(fid))
        self.assertFalse(self.alm.invscan_tomar(fid), "otro proceso lo tiene cogido")
        futuro = datetime.datetime.now() + datetime.timedelta(minutes=10)
        self.assertTrue(self.alm.invscan_tomar(fid, ahora=futuro), "si se quedó colgado, se puede volver a coger")

    def test_un_archivo_demasiado_grande_no_se_copia_ni_se_manda(self):
        self.conectar("http://127.0.0.1:%d" % puerto_libre())
        grande = self.descargado("enorme.csv", b"x")
        with mock.patch.object(invscan, "MAX_ARCHIVO", 0):
            invscan.encolar(self.alm, "R", [grande])
        (f,) = self.alm.invscan_filas()
        self.assertEqual(f["estado_servidor"], "local")
        self.assertIn("MB", f["mensaje_servidor"])
        self.assertEqual(self.alm.invscan_contar_pendientes(), 0)
        self.assertEqual(invscan.estado(self.alm)["problema"]["archivo"], "enorme.csv")

    def test_la_cola_no_crece_sin_fin(self):
        with mock.patch("webbot.almacen.MAX_INVSCAN_PENDIENTES", 3), mock.patch("webbot.almacen.MAX_INVSCAN_PROBLEMAS", 2):
            invscan.encolar(self.alm, "R", [self.descargado("%d.csv" % i, b"%d" % i) for i in range(6)])
        self.assertEqual(self.alm.invscan_contar_pendientes(), 3)
        pendientes = [f["nombre"] for f in self.alm.invscan_pendientes()]
        self.assertEqual(pendientes, ["3.csv", "4.csv", "5.csv"], "se descartan los más viejos")
        descartadas = [f for f in self.alm.invscan_filas(50) if f["estado_servidor"] == "descartado"]
        self.assertEqual(len(descartadas), 2, "de los problemas solo se guardan los últimos")
        self.assertEqual(len(os.listdir(invscan.carpeta_cola(self.alm))), 3, "sus copias se borran")


# =========================================================== 3. lo que contesta InvScan
class TestRespuestas(Base):
    def setUp(self):
        super().setUp()
        self.b = self.buzon()
        self.conectar(self.b.url)
        invscan.encolar(self.alm, "Inventario ERP", [self.descargado()])

    def test_200_con_error_no_se_reintenta_y_se_ensena_el_mensaje(self):
        self.b.modo = "error"
        r = invscan.vaciar(self.alm, apuntar=self.apuntar)
        self.assertEqual((r["enviados"], r["problemas"], r["pendientes"]), (0, 1, 0))
        (f,) = self.alm.invscan_filas()
        self.assertEqual(f["estado_servidor"], "error")
        self.assertIn("No se reconoce el formato", f["mensaje_servidor"])
        self.assertTrue(os.path.isfile(f["ruta"]), "la copia se guarda para mirarla")
        invscan.vaciar(self.alm, forzar=True, apuntar=self.apuntar)
        self.assertEqual(self.b.archivos_pedidos(), 1, "no se vuelve a mandar")
        p = invscan.estado(self.alm)["problema"]
        self.assertIn("No se reconoce el formato", p["texto"])
        self.assertEqual(p["archivo"], "Inventario 2026-11-24.xlsx")
        avisos_ = [n for n in self.alm.notificaciones() if n["tipo"] == "invscan"]
        self.assertTrue(avisos_ and "no pudo cargar" in avisos_[0]["titulo"])

    def test_401_se_queda_en_pausa_con_el_motivo_y_sin_el_token(self):
        self.conectar(self.b.url, token="token-equivocado-XYZ")
        r = invscan.vaciar(self.alm, apuntar=self.apuntar)
        self.assertEqual((r["enviados"], r["pendientes"]), (0, 1))
        self.assertIn("token", r["motivo"])
        self.assertIn("401", r["motivo"])
        f = self.alm.invscan_filas()[0]
        self.assertTrue(f["proximo"], "en pausa: no se insiste cada vez")
        invscan.vaciar(self.alm, apuntar=self.apuntar)
        self.assertEqual(self.b.archivos_pedidos(), 1, "en pausa no se vuelve a intentar")
        invscan.vaciar(self.alm, forzar=True, apuntar=self.apuntar)       # «Enviar ahora» sí
        self.assertEqual(self.b.archivos_pedidos(), 2)
        ok, texto = invscan.latido(self.alm)
        self.assertFalse(ok)
        self.assertIn("401", texto)
        self.assertNotIn("token-equivocado-XYZ", self.todo_lo_guardado())
        self.assertEqual(len([n for n in self.alm.notificaciones() if n["tipo"] == "invscan"]), 1, "se avisa UNA vez")

    def test_403_dice_que_mire_tailscale(self):
        self.b.modo = "403"
        r = invscan.vaciar(self.alm, apuntar=self.apuntar)
        self.assertEqual(r["pendientes"], 1)
        self.assertIn("Tailscale", r["motivo"])
        self.assertTrue(self.alm.invscan_filas()[0]["proximo"])
        self.assertIn("Tailscale", invscan.estado(self.alm)["problema"]["texto"])

    def test_413_pausa_ese_y_sigue_con_los_demas(self):
        invscan.encolar(self.alm, "Inventario ERP", [self.descargado("otro.xlsx")])
        self.b.codigo_por_nombre["Inventario 2026-11-24.xlsx"] = 413
        r = invscan.vaciar(self.alm, apuntar=self.apuntar)
        self.assertEqual((r["enviados"], r["pendientes"]), (1, 1))
        self.assertIn("demasiado grande", r["motivo"])
        espera = [f for f in self.alm.invscan_filas() if not f["estado_servidor"]]
        self.assertEqual(espera[0]["nombre"], "Inventario 2026-11-24.xlsx")
        self.assertTrue(espera[0]["proximo"])

    def test_500_se_queda_y_se_reintenta(self):
        self.b.modo = "500"
        r = invscan.vaciar(self.alm, apuntar=self.apuntar)
        self.assertEqual(r["pendientes"], 1)
        self.assertFalse(self.alm.invscan_filas()[0]["proximo"], "sin pausa: se reintenta la próxima vez")
        self.b.modo = "ok"
        self.assertEqual(invscan.vaciar(self.alm, apuntar=self.apuntar)["enviados"], 1)

    def test_el_latido(self):
        self.reporte("Inventario ERP")
        ok, texto = invscan.latido(self.alm)
        self.assertTrue(ok)
        self.assertEqual(texto, "Conectado como PC de la oficina.")
        self.assertEqual(self.b.latidos, [{"version": VERSION, "pendientes": 1, "reportes": ["Inventario ERP"]}])
        est = invscan.estado(self.alm)
        self.assertTrue(est["conectado"])
        self.assertEqual(est["equipo"], "PC de la oficina")
        self.assertEqual(est["servidor"], "127.0.0.1")
        self.assertNotIn(TOKEN, json.dumps(est))

    def test_el_token_nunca_se_apunta(self):
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida), contextlib.redirect_stderr(salida):
            invscan.ciclo(self.alm)                                  # (apunta con print)
            self.b.modo = "error"
            invscan.encolar(self.alm, "R", [self.descargado("x.csv", b"a;b")])
            invscan.ciclo(self.alm)
        self.lineas.append(salida.getvalue())
        self.assertIn("[invscan]", salida.getvalue())
        self.assertNotIn(TOKEN, self.todo_lo_guardado())


# =========================================================== 4. el multipart
class TestMultipart(unittest.TestCase):
    def test_el_archivo_llega_igual_byte_a_byte(self):
        datos = bytes(range(256)) * 40 + b"\r\n--\r\n\r\n" + "año".encode("utf-8")
        cuerpo, tipo = invscan._multipart([("reporte", "Inventario – año"), ("id", "abc123")], 'Ventas "año".xlsx', datos)
        self.assertTrue(tipo.startswith("multipart/form-data; boundary="))
        partes = partir_multipart(cuerpo, tipo)
        self.assertEqual(set(partes), {"reporte", "id", "archivo"})
        self.assertEqual(partes["archivo"]["datos"], datos)
        self.assertEqual(partes["archivo"]["filename"], "Ventas año.xlsx", "sin comillas que rompan la cabecera")
        self.assertEqual(partes["reporte"]["datos"].decode("utf-8"), "Inventario – año")
        self.assertEqual(partes["id"]["datos"], b"abc123")
        self.assertIn("Content-Type: application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                      partes["archivo"]["cabeceras"])
        self.assertNotIn("tipo", partes, "el tipo no se manda: lo detecta InvScan")

    def test_lo_lee_tambien_el_lector_de_la_biblioteca_estandar(self):
        from email import policy
        from email.parser import BytesParser
        datos = os.urandom(2048)
        cuerpo, tipo = invscan._multipart([("reporte", "R"), ("id", "u1")], "inv.csv", datos)
        msg = BytesParser(policy=policy.HTTP).parsebytes(
            ("Content-Type: %s\r\nMIME-Version: 1.0\r\n\r\n" % tipo).encode("ascii") + cuerpo)
        partes = {p.get_param("name", header="content-disposition"): p for p in msg.iter_parts()}
        self.assertEqual(partes["archivo"].get_filename(), "inv.csv")
        self.assertEqual(partes["archivo"].get_payload(decode=True), datos)


# =========================================================== 5. línea de comandos y tarea de Windows
class SchtasksFalso:
    """Hace de schtasks: apunta lo que le piden y lee el XML de la tarea.  Nunca crea nada."""

    def __init__(self, existe=False):
        self.existe = existe
        self.comandos = []
        self.xml = ""

    def __call__(self, cmd):
        self.comandos.append(list(cmd))
        if "/Query" in cmd:
            return (0, "Nombre de tarea: \\BotWeb\\Enviar a InvScan") if self.existe else (1, "ERROR: no existe")
        if "/XML" in cmd:
            with open(cmd[cmd.index("/XML") + 1], encoding="utf-16") as f:
                self.xml = f.read()
            self.existe = True
            return 0, "Correcto"
        if "/Delete" in cmd:
            self.existe = False
            return 0, "Correcto"
        return 1, "?"


class TestLineaDeComandos(Base):
    def test_invscan_vacia_la_cola_manda_el_latido_y_sale(self):
        b = self.buzon()
        self.conectar(b.url)
        invscan.encolar(self.alm, "Inventario ERP", [self.descargado()])
        salida = io.StringIO()
        with contextlib.redirect_stdout(salida):
            codigo = bot.principal(["--invscan", "--db", self.alm.ruta])
        self.assertEqual(codigo, 0, salida.getvalue())
        self.assertEqual(len(b.recibidos), 1)
        self.assertEqual(len(b.latidos), 1)
        self.assertIn("1 entregado(s)", salida.getvalue())
        self.assertNotIn(TOKEN, salida.getvalue())

    def test_invscan_con_invscan_apagado_sale_con_1_y_sin_conexion_con_2(self):
        self.conectar("http://127.0.0.1:%d" % puerto_libre())
        invscan.encolar(self.alm, "R", [self.descargado()])
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(bot.principal(["--invscan", "--db", self.alm.ruta]), 1)
        self.assertEqual(self.alm.invscan_contar_pendientes(), 1, "sigue en la cola")
        os.remove(self.ruta_conexion)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(bot.principal(["--invscan", "--db", self.alm.ruta]), 2)

    def test_abrir_la_base_de_datos_engancha_el_envio(self):
        self.conectar("http://127.0.0.1:%d" % puerto_libre())
        args = bot.analizar_argumentos(["--db", self.alm.ruta])
        alm = bot.abrir_almacen(args)
        self.addCleanup(alm.cerrar)
        self.assertIsNotNone(alm.al_terminar_bien)
        os.remove(self.ruta_conexion)
        alm2 = bot.abrir_almacen(args)
        self.addCleanup(alm2.cerrar)
        self.assertIsNone(alm2.al_terminar_bien)

    def test_la_tarea_de_windows_cada_15_minutos(self):
        self.conectar("https://invscan.example.ts.net")
        falso = SchtasksFalso()
        with mock.patch.object(programador, "_ejecutar", falso), contextlib.redirect_stdout(io.StringIO()) as salida:
            self.assertEqual(bot.principal(["--invscan-tarea", "--db", self.alm.ruta]), 0)
        self.assertIn("creada", salida.getvalue())
        creadas = [c for c in falso.comandos if "/Create" in c]
        self.assertEqual(len(creadas), 1)
        self.assertEqual(creadas[0][creadas[0].index("/TN") + 1], "BotWeb\\Enviar a InvScan")
        self.assertIn("--invscan</Arguments>", falso.xml)
        self.assertIn("bot.py", falso.xml)
        self.assertIn("<Interval>PT15M</Interval>", falso.xml)
        self.assertIn("<Duration>P1D</Duration>", falso.xml)
        self.assertIn("InteractiveToken", falso.xml)
        self.assertNotIn(TOKEN, falso.xml)
        # otra vez: ya está y no ha cambiado → no se vuelve a crear
        with mock.patch.object(programador, "_ejecutar", falso), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(invscan.asegurar_tarea(self.alm, db=self.alm.ruta, apuntar=self.apuntar), "ya estaba")
        self.assertEqual(len([c for c in falso.comandos if "/Create" in c]), 1)
        # sin conexión: la quita (solo porque la creó Bot Web)
        os.remove(self.ruta_conexion)
        with mock.patch.object(programador, "_ejecutar", falso):
            self.assertEqual(invscan.asegurar_tarea(self.alm, apuntar=self.apuntar), "quitada")
            self.assertEqual(invscan.asegurar_tarea(self.alm, apuntar=self.apuntar), "")
        self.assertEqual(len([c for c in falso.comandos if "/Delete" in c]), 1)

    def test_sin_conexion_no_toca_el_programador(self):
        falso = SchtasksFalso()
        with mock.patch.object(programador, "_ejecutar", falso), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(bot.principal(["--invscan-tarea", "--db", self.alm.ruta]), 2)
        self.assertEqual(falso.comandos, [])

    def test_el_desinstalador_quita_las_tareas_de_la_carpeta_botweb(self):
        self.assertEqual(programador.nombre_tarea(invscan.NOMBRE_TAREA), "BotWeb\\Enviar a InvScan")
        with open(os.path.join(RAIZ, "instalador", "Desinstalar Bot Web.cmd"), encoding="utf-8") as f:
            self.assertIn("-TaskPath '\\BotWeb\\'", f.read())


# =========================================================== 6. la interfaz (API)
class ConInvscanApi(BaseApi):
    """La interfaz con la conexión puesta (hacia el InvScan de mentira)."""

    def setUp(self):
        super().setUp()
        self.b = BuzonFalso()
        self.addCleanup(self.b.parar)
        ruta = os.path.join(self.tmp, "invscan_conexion.json")
        with open(ruta, "w", encoding="utf-8") as f:
            json.dump({"url": self.b.url, "token": TOKEN, "equipo": "PC de la oficina"}, f)
        p = mock.patch.dict(os.environ, {invscan.VARIABLE_CONEXION: ruta})
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(invscan.esperar_envios, 10)


class TestApi(ConInvscanApi):
    def test_la_casilla_del_reporte_se_guarda(self):
        fl = Flujo(nombre="Inventario ERP", url="https://erp.example/", pasos=[Paso("abrir_url", url="https://erp.example/")])
        rid = self.api("POST", "reportes", {"flujo": fl.a_dict()})["id"]
        d = self.api("GET", "reportes/%d" % rid)["flujo"]
        self.assertNotIn(invscan.OPCION, d["opciones"], "apagado de fábrica")
        d["opciones"][invscan.OPCION] = True
        self.api("PUT", "reportes/%d" % rid, {"flujo": d})
        self.assertIs(self.api("GET", "reportes/%d" % rid)["flujo"]["opciones"][invscan.OPCION], True)
        self.assertTrue(invscan.marcado(self.alm.cargar_flujo(rid).opciones))
        fila = next(r for r in self.api("GET", "reportes")["reportes"] if r["id"] == rid)
        self.assertIn("se envía a InvScan", json.dumps(fila, ensure_ascii=False))

    def test_la_casilla_de_la_pagina_se_guarda(self):
        pid = self.alm.guardar_pagina("Portal – Reportes", pagina_simple())
        self.assertEqual(self.api("GET", "paginas/%d" % pid)["invscan"], {"visible": True, "activo": False})
        r = self.api("POST", "paginas/%d/invscan" % pid, {"activo": True})
        self.assertEqual(r["invscan"], {"visible": True, "activo": True})
        self.assertTrue(self.alm.obtener_pagina(pid)["data"]["opciones"][invscan.OPCION])
        self.assertEqual(self.api("GET", "paginas/%d" % pid)["invscan"]["activo"], True)
        self.api("POST", "paginas/%d/invscan" % pid, {"activo": False})
        self.assertNotIn(invscan.OPCION, self.alm.obtener_pagina(pid)["data"]["opciones"])

    def test_estado_y_enviar_ahora(self):
        self.assertIs(self.api("GET", "estado")["invscan"], True)
        e = self.api("GET", "invscan")
        self.assertEqual((e["activo"], e["pendientes"], e["conectado"]), (True, 0, False))
        ruta = os.path.join(self.tmp, "descargas", "inv.csv")
        os.makedirs(os.path.dirname(ruta), exist_ok=True)
        with open(ruta, "wb") as f:
            f.write(b"a;b\n1;2\n")
        invscan.encolar(self.alm, "Inventario ERP", [ruta])
        self.assertEqual(self.api("GET", "invscan")["pendientes"], 1)
        r = self.api("POST", "invscan/enviar", {})
        self.assertTrue(r["ok"], r)
        self.assertIn("1 archivo(s) entregado(s)", r["resultado"])
        self.assertEqual((r["pendientes"], r["conectado"], r["equipo"]), (0, True, "PC de la oficina"))
        self.assertTrue(r["ultimo_envio"])
        self.assertNotIn(TOKEN, json.dumps(r))
        self.assertNotIn("token", json.dumps(self.api("GET", "invscan")).lower())

    def test_al_abrir_crea_la_tarea_y_arranca_el_reenvio(self):
        falso = SchtasksFalso()
        with contextlib.redirect_stdout(io.StringIO()):
            hilo = self.app.arrancar_invscan(ejecutor_tareas=falso)
        self.addCleanup(hilo.parar)
        self.app.invscan_hilo_tarea.join(20)
        self.assertTrue(any("/Create" in c for c in falso.comandos))
        fin = time.monotonic() + 20
        while not self.b.latidos and time.monotonic() < fin:
            time.sleep(0.1)
        self.assertTrue(self.b.latidos, "el hilo de la interfaz manda el latido")


# =========================================================== 7. la pantalla (navegador oculto)
@unittest.skipUnless(HAY_PLAYWRIGHT, "Playwright no está instalado")
class TestPantalla(ConInvscanApi):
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

    def test_historial_ensena_la_tarjeta_y_el_editor_la_casilla(self):
        fl = Flujo(nombre="Inventario ERP", url="https://erp.example/", pasos=[Paso("abrir_url", url="https://erp.example/")])
        rid = self.alm.guardar(fl)
        pg = self.pagina()
        pg.goto(self.srv.url_con_token("historial"), wait_until="load")
        pg.wait_for_selector("[data-invscan-estado]", timeout=20000)
        self.assertIn("todavía no se ha comunicado", pg.inner_text("[data-invscan-linea]"))
        pg.click("[data-invscan-enviar]")
        pg.wait_for_function("() => (document.querySelector('[data-invscan-linea]') || {}).innerText.includes('conectado como PC de la oficina')",
                             timeout=20000)
        pg.evaluate("r => { location.hash = '#/editor/' + r; }", rid)
        pg.wait_for_selector("[data-casilla-invscan]:not(.oculto)", timeout=20000)
        pg.check("[data-enviar-invscan]")
        pg.click("button:text-is('Guardar')")
        fin = time.monotonic() + 20
        while time.monotonic() < fin and not invscan.marcado(self.alm.cargar_flujo(rid).opciones):
            time.sleep(0.2)
        self.assertTrue(invscan.marcado(self.alm.cargar_flujo(rid).opciones))
        self.assertEqual(self.errores_js, [])


@unittest.skipUnless(HAY_PLAYWRIGHT, "Playwright no está instalado")
class TestPantallaSinConexion(BaseApi):
    def test_sin_conexion_no_hay_ni_tarjeta_ni_casilla(self):
        from playwright.sync_api import sync_playwright
        with mock.patch.dict(os.environ, {invscan.VARIABLE_CONEXION: os.path.join(self.tmp, "no.json")}):
            fl = Flujo(nombre="R", url="https://erp.example/", pasos=[Paso("abrir_url", url="https://erp.example/")])
            rid = self.alm.guardar(fl)
            p = sync_playwright().start()
            self.addCleanup(p.stop)
            nav = p.chromium.launch(channel="chrome", headless=True)
            self.addCleanup(nav.close)
            pg = nav.new_page()
            pg.goto(self.srv.url_con_token("historial"), wait_until="load")
            pg.wait_for_selector("[data-invscan]", state="attached", timeout=20000)
            pg.wait_for_timeout(800)
            self.assertEqual(pg.inner_html("[data-invscan]"), "")
            pg.evaluate("r => { location.hash = '#/editor/' + r; }", rid)
            pg.wait_for_selector("[data-casilla-invscan]", state="attached", timeout=20000)
            pg.wait_for_timeout(800)
            self.assertTrue(pg.eval_on_selector("[data-casilla-invscan]", "e => e.classList.contains('oculto')"))


# =========================================================== 8. paquete, instalador y repositorio
class TestPaqueteEInstalador(unittest.TestCase):
    def test_la_conexion_no_va_al_repositorio(self):
        with open(os.path.join(RAIZ, ".gitignore"), encoding="utf-8") as f:
            self.assertIn("invscan_conexion.json", f.read().split())

    def test_el_instalador_la_conserva_al_actualizar_y_crea_la_tarea(self):
        with open(os.path.join(RAIZ, "instalador", "Instalar Bot Web.cmd"), encoding="utf-8") as f:
            texto = f.read()
        conservar = re.search(r"\$Conservar = @\(([^)]*)\)", texto).group(1)
        self.assertIn("'invscan_conexion.json'", conservar)
        self.assertIn("'--invscan-tarea'", texto)

    def test_el_paquete_la_lleva_si_existe(self):
        sys.path.insert(0, os.path.join(RAIZ, "instalador"))
        self.addCleanup(sys.path.remove, os.path.join(RAIZ, "instalador"))
        import crear_paquete
        tmp = tempfile.mkdtemp(prefix="botweb_paquete_")
        self.addCleanup(shutil.rmtree, tmp, True)
        os.makedirs(os.path.join(tmp, "instalador"))
        with mock.patch.object(crear_paquete, "RAIZ", tmp):
            self.assertEqual(crear_paquete.conexion_invscan(), (None, None))
            ruta = os.path.join(tmp, "instalador", "invscan_conexion.json")
            with open(ruta, "w", encoding="utf-8") as f:
                json.dump({"url": "https://x.ts.net", "token": "t", "equipo": "PC de la oficina"}, f)
            r, datos = crear_paquete.conexion_invscan()
            self.assertEqual(r, ruta)
            self.assertEqual(json.loads(datos)["equipo"], "PC de la oficina")


if __name__ == "__main__":
    unittest.main()
