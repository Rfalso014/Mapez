"""Avisar ANTES de que una tarea programada falle por una contraseña (v4.2).

Un reporte programado para el día 1 a las 7:00 que no tiene la contraseña guardada (o cuya contraseña ya rechazó la
página) fallará ese día a esa hora, sin nadie delante para escribirla.  Este módulo lo mira por adelantado: mientras
la interfaz está abierta, al poco de abrirla y cada 6 horas, revisa los reportes que tienen tarea programada y, si a
alguno le falta algo, deja un aviso en la campana (y una notificación de Windows, como mucho una vez al día por
problema).  Cuando se arregla, el aviso se marca como leído solo.

Qué se mira (sin abrir el navegador ni la página: solo lo guardado):
- en cada paso «Iniciar sesión» activo: que su contraseña exista en el Administrador de credenciales (la del paso, la
  guardada en Accesos o la que pone el grabador «sitio:campo») y que la página no la haya rechazado ya; y que haya algún
  usuario (en el paso o en Accesos);
- las contraseñas que usan los demás pasos ({secreto:…}).

Nunca se lee ni se enseña el valor de una contraseña: solo si existe.  No importa playwright.
"""

import datetime
import json
import threading

from . import accesos as mod_accesos
from . import secretos

TIPO = "accesos_programados"
PRIMERA_REVISION = 30            # segundos tras abrir la interfaz
CADA = 6 * 3600                  # después, cada 6 horas
CLAVE_META = "avisos_accesos"    # {título del aviso: «AAAA-MM-DD» del último aviso de Windows}


def _existe(nombre):
    try:
        return bool(nombre) and secretos.existe(nombre)
    except Exception:              # noqa: BLE001 (nombre no válido, llavero que no contesta…)
        return False


def _host_de(flujo, paso):
    from .flujo import host_de
    if paso.sitio:
        return paso.sitio.lower()
    url = flujo.url or next((p.url for p in flujo.pasos if p.tipo == "abrir_url"), "")
    return (host_de(url) or "").lower()


def problemas_de(almacen, flujo):
    """Lo que le falta a un reporte para poder iniciar sesión sin nadie delante: [{tipo, host, que, cuando}].
    `tipo`: «falta_clave», «rechazada», «falta_usuario» o «falta_secreto» (un {secreto:…} de otro paso)."""
    res = []
    vistos = set()

    def apuntar(tipo, host, que="", cuando=""):
        if (tipo, host, que) not in vistos:
            vistos.add((tipo, host, que))
            res.append({"tipo": tipo, "host": host, "que": que, "cuando": cuando})

    for p in flujo.pasos:
        if p.tipo != "iniciar_sesion" or p.desactivado:
            continue
        host = _host_de(flujo, p)
        try:
            guardados = list(almacen.accesos_de(host) or [])
        except Exception:          # noqa: BLE001
            guardados = []
        for c in p.campos:
            etiqueta = c.get("etiqueta") or c.get("clave") or "contraseña"
            if c.get("tipo") == "clave":
                if c.get("valor"):
                    continue                                  # contraseña escrita en el propio paso (flujo antiguo)
                candidatos = [c.get("secreto")] + [g.get("secreto") for g in guardados if g.get("tipo") == "clave"] + \
                    [mod_accesos.nombre_secreto(host, c.get("clave") or etiqueta)]
                existentes = [s for s in dict.fromkeys(x for x in candidatos if x) if _existe(s)]
                if not existentes:
                    apuntar("falta_clave", host, etiqueta)
                    continue
                try:
                    estado = almacen.estado_clave(existentes[0]) or {}
                except Exception:      # noqa: BLE001
                    estado = {}
                if estado.get("rechazada"):
                    apuntar("rechazada", host, etiqueta, str(estado.get("rechazada"))[:10])
            elif not c.get("valor") and not any(g.get("tipo") == "texto" and g.get("valor") for g in guardados):
                apuntar("falta_usuario", host, etiqueta)
    try:
        otros = flujo.secretos_necesarios(incluir_inicio_sesion=False)
    except Exception:              # noqa: BLE001
        otros = []
    for s in otros:
        if not _existe(s):
            apuntar("falta_secreto", "", s)
    return res


def _fecha_es(texto):
    try:
        return datetime.date.fromisoformat(texto[:10]).strftime("%d/%m/%Y")
    except (TypeError, ValueError):
        return texto or "antes"


def _textos(problema, reportes):
    """(título, texto) del aviso de un problema que afecta a esos reportes programados."""
    cuales = ", ".join("«%s»" % r for r in reportes[:3]) + (" …" if len(reportes) > 3 else "")
    varios = len(reportes) > 1

    def v(uno, muchos):
        return muchos if varios else uno
    quien = v("El reporte programado %s", "Los reportes programados %s") % cuales
    falla = v("fallará cuando le toque", "fallarán cuando les toque")
    ejecuta = v("Ejecútalo", "Ejecuta uno de ellos")
    host, que, tipo = problema["host"], problema["que"], problema["tipo"]
    if tipo == "rechazada":
        return ("La contraseña de «%s» fue rechazada" % host,
                "La página la rechazó el %s. %s %s y %s, hasta que la cambies en «Accesos»." % (
                    _fecha_es(problema["cuando"]), quien, v("la usa", "la usan"), falla))
    if tipo == "falta_usuario":
        return ("Falta el usuario de «%s»" % host,
                "%s %s («%s») y no está guardado: %s. %s una vez con la ventana para escribirlo (se guarda en "
                "«Accesos»)." % (quien, v("lo necesita", "lo necesitan"), que, falla, ejecuta))
    if tipo == "falta_secreto":
        return ("Falta la contraseña «%s»" % que,
                "%s %s y no está guardada: %s. Guárdala en «Contraseñas»." % (quien, v("la necesita", "la necesitan"),
                                                                             falla))
    return ("Falta la contraseña de «%s»" % host,
            "%s %s y no está guardada: %s. %s una vez con la ventana para escribirla (se guarda en «Accesos»)." % (
                quien, v("la necesita", "la necesitan"), falla, ejecuta))


def revisar(almacen, avisar=None, hoy=None):
    """Revisa los reportes con tarea programada.  Deja (o actualiza) un aviso por problema y marca como leídos los de
    problemas ya arreglados.  `avisar(tipo, título, texto, datos, windows)` (por defecto `avisos.avisar`).  Devuelve la
    lista de avisos [{titulo, texto, reportes, nuevo}]."""
    from . import avisos as mod_avisos
    hoy = (hoy or datetime.date.today()).isoformat()
    if avisar is None:
        def avisar(tipo, titulo, texto, datos, windows):
            return mod_avisos.avisar(almacen, tipo, titulo, texto, datos, windows=windows)
    agrupados = {}
    for prog in almacen.lista_programaciones("reporte:"):
        try:
            rid = int(str(prog["clave"]).split(":", 1)[1])
            fila = almacen.obtener(rid)
            if fila is None:
                continue
            flujo = almacen.cargar_flujo(rid)
        except Exception:          # noqa: BLE001 (un reporte roto no debe parar la revisión de los demás)
            continue
        for pr in problemas_de(almacen, flujo):
            clave = (pr["tipo"], pr["host"], pr["que"])
            agrupados.setdefault(clave, (pr, []))[1].append(fila["nombre"])
    try:
        ultimos = json.loads(almacen.meta(CLAVE_META) or "{}")
    except (ValueError, TypeError):
        ultimos = {}
    if not isinstance(ultimos, dict):
        ultimos = {}
    try:
        sin_leer = {n["titulo"] for n in almacen.notificaciones(limite=300, solo_no_leidas=True) if n["tipo"] == TIPO}
    except Exception:              # noqa: BLE001
        sin_leer = set()
    hechos, titulos = [], set()
    for pr, reportes in agrupados.values():
        titulo, texto = _textos(pr, reportes)
        titulos.add(titulo)
        nuevo = ultimos.get(titulo) != hoy                  # como mucho un aviso nuevo al día por problema
        if nuevo or titulo in sin_leer:                     # (el que sigue sin leer se pone al día, sin repetirlo)
            avisar(TIPO, titulo, texto, {"host": pr["host"], "tipo": pr["tipo"], "reportes": reportes}, nuevo)
        if nuevo:
            ultimos[titulo] = hoy
        hechos.append({"titulo": titulo, "texto": texto, "reportes": reportes, "nuevo": nuevo})
    # lo que ya se arregló: su aviso se marca como leído y se olvida
    try:
        for n in almacen.notificaciones(limite=300, solo_no_leidas=True):
            if n["tipo"] == TIPO and n["titulo"] not in titulos:
                almacen.marcar_notificacion(n["id"])
    except Exception:              # noqa: BLE001
        pass
    ultimos = {t: d for t, d in ultimos.items() if t in titulos}
    almacen.poner_meta(CLAVE_META, json.dumps(ultimos, ensure_ascii=False))
    return hechos


class Revisor:
    """El hilo que revisa al poco de abrir la interfaz y después cada 6 horas."""

    def __init__(self, almacen, registrar=None, primera=PRIMERA_REVISION, cada=CADA):
        self.almacen = almacen
        self.registrar = registrar or (lambda texto: None)
        self.primera = primera
        self.cada = cada
        self._parar = threading.Event()
        self._hilo = None

    def iniciar(self):
        self._hilo = threading.Thread(target=self._correr, name="revisar-accesos", daemon=True)
        self._hilo.start()
        return self

    def parar(self):
        self._parar.set()

    def _correr(self):
        espera = self.primera
        while not self._parar.wait(espera):
            espera = self.cada
            try:
                avisos = revisar(self.almacen)
                for a in avisos:
                    if a["nuevo"]:
                        self.registrar("[accesos] %s" % a["titulo"])
            except Exception as e:     # noqa: BLE001
                self.registrar("[accesos] no se pudo revisar: %s" % type(e).__name__)
            finally:
                try:
                    self.almacen.liberar_hilo()
                except Exception:      # noqa: BLE001
                    pass
