"""Enviar a InvScan (v4.1): cada archivo que baja un reporte marcado se manda solo al «buzón» de InvScan.

Bot Web se instala en otra computadora («PC de la oficina») para bajar los reportes del ERP; lo que bajan los reportes
marcados con «Enviar a InvScan» tiene que llegar al servidor de InvScan por la red privada (Tailscale).  Si InvScan no
contesta, NO se pierde nada: el archivo espera en la cola y se vuelve a intentar.  Es el mismo patrón que el puente de
errores (`webbot/puente.py`): una cola en la base de datos, un único enchufe en `Almacen.registrar_ejecucion` y un hilo
que reintenta.

La conexión viene PUESTA (regla del usuario: las integraciones las configura quien instala, no hay pantallas para
escribir direcciones ni claves): el archivo `invscan_conexion.json` junto a `bot.py`

    {"url": "https://invscan-oficina.<red>.ts.net", "token": "…", "equipo": "PC de la oficina"}

(o el que diga la variable de entorno `BOTWEB_INVSCAN_CONEXION`, que usan las pruebas).  Sin ese archivo TODO esto está
apagado y no se ve: la computadora del usuario usa Bot Web sin él.  El archivo NO va al repositorio (`.gitignore`); el
paquete para compartir lo lleva si existe y el instalador lo conserva al actualizar.

Cómo funciona:

- `enganchar(almacen)`: cuando una ejecución de un reporte (o una Página) marcado acaba BIEN, cada archivo que guardó se
  COPIA a `datos/invscan_salida/` (el usuario puede mover o renombrar lo descargado) y se apunta en la tabla
  `invscan_salida` con un `uuid` nuevo.  Después se intenta mandar enseguida, en otro hilo (`mandar_pronto`): la
  ejecución nunca espera por InvScan.  Las tareas programadas son procesos cortos: antes de salir, `bot.py` espera un
  poco a que ese hilo acabe (`esperar_envios`), con un límite.
- `vaciar(almacen)`: manda lo pendiente (multipart, con `Authorization: Bearer <token>`).  Respuestas:
  200 «ok»/«igual» = entregado (la copia se borra); 200 «error» = InvScan lo recibió pero no pudo cargarlo (archivo
  equivocado): se apunta el mensaje, NO se reintenta y la copia se guarda para mirarla; 401 (token), 403 (no llega por
  la red privada), 429 (demasiados intentos): se queda en la cola, en pausa un rato, con el motivo claro; 413 (más de
  25 MB): en pausa largo; sin conexión / 5xx: se queda y se reintenta.  Reenviar el mismo `uuid` es seguro.
- `latido(almacen)`: «sigo aquí»: la versión, cuántos quedan y qué reportes tienen el envío encendido.
- `python bot.py --invscan` (lo que ejecuta la tarea de Windows «\\BotWeb\\Enviar a InvScan» cada 15 minutos): vacía la
  cola, manda el latido y sale.  `asegurar_tarea()` crea esa tarea (y la actualiza si cambió el comando).
- `Reenviador`: mientras la interfaz está abierta, cada pocos minutos vacía la cola y manda el latido.

Qué se manda: el archivo descargado (tal cual), el nombre del reporte y un identificador (`uuid`).  En el latido: la
versión, cuántos archivos esperan y los NOMBRES de los reportes con el envío encendido.  Nunca: contraseñas, usuarios,
cookies, el perfil del navegador, el registro ni ningún otro archivo.  El token va SOLO en la cabecera y no se escribe
nunca en ningún registro ni en la base de datos (`_sin_token` lo tacha de cualquier texto por si acaso).

No importa playwright ni tkinter.
"""

import datetime
import json
import mimetypes
import os
import shutil
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid as mod_uuid

from . import RAIZ, VERSION

ARCHIVO_CONEXION = "invscan_conexion.json"
VARIABLE_CONEXION = "BOTWEB_INVSCAN_CONEXION"
RUTA_LATIDO = "/api/buzon/latido"
RUTA_ARCHIVOS = "/api/buzon/archivos"
OPCION = "enviar_invscan"            # flujo.opciones[OPCION] = True  (Páginas: data["opciones"][OPCION])
CARPETA_COLA = "invscan_salida"      # dentro de la carpeta de la base de datos (datos/)
MAX_ARCHIVO = 25 * 1024 * 1024       # lo que admite el buzón
MAX_REPORTES_LATIDO = 50
ESPERA_ARCHIVO = 30.0                # segundos sin respuesta (por operación de red) al mandar un archivo
ESPERA_LATIDO = 10.0
ESPERA_AL_SALIR = 60.0               # lo que una tarea programada espera, como mucho, a que se manden sus archivos
CADA = 180.0                         # cada cuánto vacía la cola el hilo de la interfaz
NOMBRE_TAREA = "Enviar a InvScan"
CADA_TAREA_MIN = 15
PAUSA_CLAVE = datetime.timedelta(minutes=30)      # 401 / 403: no insistir cada vez
PAUSA_LIMITE = datetime.timedelta(minutes=10)     # 429: demasiados intentos
PAUSA_GRANDE = datetime.timedelta(hours=6)        # 413: el archivo es demasiado grande

_HOSTS_LOCALES = ("127.0.0.1", "localhost", "::1")


def _apuntar_defecto(texto):
    print(texto, flush=True)


# ============================================================== la conexión (puesta por quien instala)
def ruta_conexion():
    """Dónde está (o estaría) `invscan_conexion.json`."""
    return os.path.abspath(os.environ.get(VARIABLE_CONEXION) or os.path.join(RAIZ, ARCHIVO_CONEXION))


def leer_conexion():
    """(conexión, problema): la conexión {url, token, equipo} o None, y por qué no vale («» si no hay archivo)."""
    if not os.environ.get(VARIABLE_CONEXION) and "unittest" in sys.modules:
        return None, ""          # (pruebas: nunca la conexión de verdad, aunque exista el archivo junto a bot.py)
    ruta = ruta_conexion()
    if not os.path.isfile(ruta):
        return None, ""
    try:
        with open(ruta, encoding="utf-8-sig") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        return None, "«%s» no se puede leer (%s)." % (ARCHIVO_CONEXION, type(e).__name__)
    if not isinstance(d, dict):
        return None, "«%s» no tiene el formato esperado." % ARCHIVO_CONEXION
    url = str(d.get("url") or "").strip().rstrip("/")
    token = str(d.get("token") or "").strip()
    equipo = " ".join(str(d.get("equipo") or "").split())[:60]
    if not url or not token:
        return None, "A «%s» le falta la dirección o el token." % ARCHIVO_CONEXION
    p = urllib.parse.urlsplit(url)
    if p.query or p.fragment or p.username or p.password or not p.hostname:
        return None, "La dirección de «%s» no es válida." % ARCHIVO_CONEXION
    if p.scheme == "https":
        pass
    elif p.scheme == "http" and p.hostname in _HOSTS_LOCALES:
        pass                     # (solo este mismo equipo: las pruebas)
    else:
        return None, "La dirección de «%s» tiene que empezar por https://." % ARCHIVO_CONEXION
    if not equipo:
        from .puente import nombre_de_este_equipo
        equipo = nombre_de_este_equipo() or "Bot Web"
    return {"url": url, "token": token, "equipo": equipo}, ""


def conexion():
    """La conexión con InvScan, o None si en este equipo no está puesta (entonces todo esto está apagado)."""
    return leer_conexion()[0]


def activo():
    return conexion() is not None


def servidor_de(con):
    """Solo el nombre del servidor (sin el token, que nunca va en la dirección), para enseñarlo."""
    return urllib.parse.urlsplit((con or {}).get("url") or "").hostname or ""


def _sin_token(texto, con=None):
    """Por si acaso: el token no aparece nunca en un texto que se apunta o se guarda."""
    t = str(texto or "")
    token = (con or {}).get("token") if isinstance(con, dict) else None
    if token and token in t:
        t = t.replace(token, "(token)")
    return t


# ============================================================== qué reportes mandan
def marcado(opciones):
    """¿Tienen estas opciones (de un reporte o de una Página) «Enviar a InvScan» encendido?"""
    return isinstance(opciones, dict) and opciones.get(OPCION) is True


def opciones_de(almacen, tabla, clave):
    """Las opciones guardadas de un reporte («reportes») o de una Página («paginas»), o {}."""
    try:
        if tabla == "reportes":
            r = almacen.obtener(int(clave))
            return (json.loads(r["flujo"] or "{}").get("opciones") or {}) if r is not None else {}
        if tabla == "paginas":
            p = almacen.obtener_pagina(int(clave))
            return ((p or {}).get("data") or {}).get("opciones") or {}
    except (ValueError, TypeError, AttributeError):
        return {}
    return {}


def nombres_marcados(almacen):
    """Los nombres de los reportes y Páginas con «Enviar a InvScan» encendido (para el latido)."""
    res = []
    try:
        for r in almacen.listar():
            if marcado(opciones_de(almacen, "reportes", r["id"])):
                res.append(r["nombre"])
        for p in almacen.listar_paginas():
            if marcado((p.get("data") or {}).get("opciones")):
                res.append(p["nombre"])
    except Exception:          # noqa: BLE001
        pass
    return [str(n)[:200] for n in res][:MAX_REPORTES_LATIDO]


# ============================================================== la cola
def carpeta_cola(almacen):
    return os.path.join(os.path.dirname(os.path.abspath(almacen.ruta)), CARPETA_COLA)


def _borrar(ruta):
    if not ruta:
        return
    try:
        os.remove(ruta)
    except OSError:
        pass


def encolar(almacen, reporte, archivos):
    """Copia cada archivo a la cola y lo apunta para mandarlo.  Devuelve los ids de las filas nuevas.  Los que pesan
    más de lo que admite InvScan se apuntan como problema (no se copian ni se mandan)."""
    carpeta = carpeta_cola(almacen)
    ids = []
    for ruta in dict.fromkeys(str(a or "") for a in (archivos or [])):      # (sin repetir el mismo archivo)
        if not ruta or not os.path.isabs(ruta) or not os.path.isfile(ruta):
            continue
        nombre = os.path.basename(ruta)
        try:
            tam = os.path.getsize(ruta)
        except OSError:
            continue
        uid = mod_uuid.uuid4().hex
        if tam > MAX_ARCHIVO:
            fid = almacen.encolar_invscan(uid, reporte, nombre, "", tam, estado="local",
                                          mensaje="Pesa %.1f MB y InvScan admite como mucho %d MB: no se manda."
                                          % (tam / 1024.0 / 1024.0, MAX_ARCHIVO // (1024 * 1024)))
            if fid:
                ids.append(fid)
            continue
        os.makedirs(carpeta, exist_ok=True)
        destino = os.path.join(carpeta, uid + os.path.splitext(nombre)[1][:12])
        try:
            shutil.copy2(ruta, destino)
        except OSError as e:
            fid = almacen.encolar_invscan(uid, reporte, nombre, "", tam, estado="local",
                                          mensaje="No se pudo copiar el archivo para mandarlo (%s)." % (
                                              getattr(e, "strerror", None) or type(e).__name__))
            if fid:
                ids.append(fid)
            continue
        fid = almacen.encolar_invscan(uid, reporte, nombre, destino, tam)
        if fid:
            ids.append(fid)
        else:
            _borrar(destino)
    for r in almacen.invscan_podar():
        _borrar(r)
    return ids


# ============================================================== mandar
def _multipart(campos, nombre_archivo, datos):
    """El cuerpo multipart/form-data hecho a mano (solo la biblioteca estándar): (bytes, tipo de contenido)."""
    limite = "----BotWebInvScan" + mod_uuid.uuid4().hex
    b = limite.encode("ascii")
    trozos = []
    for nombre, valor in campos:
        trozos += [b"--" + b + b"\r\n",
                   ('Content-Disposition: form-data; name="%s"\r\n\r\n' % nombre).encode("utf-8"),
                   str(valor).encode("utf-8"), b"\r\n"]
    limpio = "".join(c for c in str(nombre_archivo or "archivo") if c not in '"\r\n\\') or "archivo"
    tipo = mimetypes.guess_type(limpio)[0] or "application/octet-stream"
    trozos += [b"--" + b + b"\r\n",
               ('Content-Disposition: form-data; name="archivo"; filename="%s"\r\n' % limpio).encode("utf-8"),
               ("Content-Type: %s\r\n\r\n" % tipo).encode("ascii"), datos, b"\r\n",
               b"--" + b + b"--\r\n"]
    return b"".join(trozos), "multipart/form-data; boundary=" + limite


def _pedir(url, cuerpo, tipo, token, espera, abrir=None):
    """POST.  El token va SOLO en la cabecera (nunca en la dirección, que sí puede acabar en un registro)."""
    pet = urllib.request.Request(url, data=cuerpo, method="POST", headers={
        "Content-Type": tipo, "Authorization": "Bearer " + token, "Accept": "application/json",
        "User-Agent": "BotWeb/%s" % VERSION})
    return (abrir or urllib.request.urlopen)(pet, timeout=espera)      # noqa: S310 (https de la red privada)


def _leer_json(r):
    try:
        d = json.loads((r.read(256 * 1024) or b"{}").decode("utf-8", errors="replace"))
    except (ValueError, OSError):
        return {}
    return d if isinstance(d, dict) else {}


def _detalle(e):
    """El «detail» que manda InvScan con un 4xx («Token no válido…»), si se puede leer."""
    try:
        d = json.loads((e.read(16 * 1024) or b"{}").decode("utf-8", errors="replace"))
        if isinstance(d, dict) and isinstance(d.get("detail"), str):
            return d["detail"][:300]
    except (ValueError, OSError, AttributeError):
        pass
    return ""


def _motivo_http(codigo, detalle=""):
    """(clase, texto para el usuario) de un código HTTP que no es 200."""
    if codigo == 401:
        return "clave", "InvScan no acepta el token de esta computadora (401). Hay que revisar «%s»." % ARCHIVO_CONEXION
    if codigo == 403:
        return "red_privada", ("InvScan dice que el envío no llega por la red privada (403). ¿Está Tailscale encendido y "
                       "conectado en esta computadora?")
    if codigo == 413:
        return "grande", "InvScan dice que el archivo es demasiado grande (413; máximo 25 MB)."
    if codigo == 429:
        return "limite", "InvScan pide esperar: demasiados intentos seguidos (429)."
    texto = "InvScan contestó %s%s." % (codigo, (": " + detalle) if detalle else "")
    return "red", texto + " Se queda en la cola y se reintenta."


def enviar_archivo(con, fila, abrir=None, espera=ESPERA_ARCHIVO):
    """Manda UN archivo de la cola.  Devuelve (clase, datos):
    «ok» (llegó: datos = la respuesta), «problema» (llegó pero InvScan no pudo cargarlo: datos = la respuesta),
    «falta» (el archivo ya no está), «clave» (401) / «red_privada» (403) / «limite» (429) / «grande» (413) / «red» (sin
    conexión, 5xx…): no llegó (datos = {"motivo": …})."""
    ruta = fila.get("ruta") or ""
    try:
        with open(ruta, "rb") as f:
            datos = f.read(MAX_ARCHIVO + 1)
    except OSError:
        return "falta", {"motivo": "El archivo ya no está en la cola: no se puede mandar."}
    if len(datos) > MAX_ARCHIVO:
        return "grande", {"motivo": "El archivo pesa más de 25 MB: InvScan no lo admite."}
    cuerpo, tipo = _multipart([("reporte", fila.get("reporte") or ""), ("id", fila.get("uuid") or "")],
                              fila.get("nombre") or os.path.basename(ruta), datos)
    try:
        with _pedir(con["url"] + RUTA_ARCHIVOS, cuerpo, tipo, con["token"], espera, abrir=abrir) as r:
            codigo = int(getattr(r, "status", None) or r.getcode())
            resp = _leer_json(r)
    except urllib.error.HTTPError as e:
        clase, texto = _motivo_http(e.code, _detalle(e))
        return clase, {"motivo": _sin_token(texto, con)}
    except urllib.error.URLError as e:
        return "red", {"motivo": _sin_token("No se pudo conectar con InvScan (%s). Se queda en la cola y se reintenta."
                                            % (getattr(e, "reason", None) or e), con)}
    except (OSError, ValueError) as e:
        return "red", {"motivo": _sin_token("No se pudo mandar (%s). Se queda en la cola y se reintenta." % e, con)}
    if codigo != 200:
        clase, texto = _motivo_http(codigo)
        return clase, {"motivo": texto}
    estado = str(resp.get("estado") or "").lower()
    if estado in ("ok", "igual"):
        return "ok", resp
    if estado == "error":
        return "problema", resp
    return "red", {"motivo": "InvScan contestó algo que no se entiende (estado «%s"
                             "»). Se queda en la cola y se reintenta." % estado[:40]}


def _avisar(almacen, titulo, texto):
    try:
        from . import avisos as mod_avisos
        mod_avisos.avisar(almacen, "invscan", titulo, texto[:300], {})
    except Exception:          # noqa: BLE001
        pass


def _anotar_meta(almacen, clave, datos):
    try:
        almacen.poner_meta(clave, json.dumps(datos, ensure_ascii=False))
    except Exception:          # noqa: BLE001
        pass


def _meta(almacen, clave):
    try:
        d = json.loads(almacen.meta(clave) or "{}")
    except (ValueError, TypeError):
        return {}
    return d if isinstance(d, dict) else {}


def _avisar_bloqueo(almacen, clase, motivo):
    """Avisa UNA vez (no cada 15 minutos) cuando InvScan rechaza el token o la red; se rearma cuando vuelve a ir."""
    if clase not in ("clave", "red_privada"):
        return
    previo = _meta(almacen, "invscan_bloqueo")
    if previo.get("clase") == clase:
        return
    _anotar_meta(almacen, "invscan_bloqueo", {"clase": clase, "cuando": datetime.datetime.now().strftime(
        "%Y-%m-%d %H:%M:%S")})
    _avisar(almacen, "InvScan no acepta los envíos", motivo)


def vaciar(almacen, con=None, forzar=False, limite=50, plazo=None, abrir=None, apuntar=None, ahora=None):
    """Manda lo pendiente.  Para en cuanto InvScan no está o rechaza el token (lo demás se intentará más tarde); un
    archivo demasiado grande se pone en pausa y se sigue con los demás.  `forzar` = también los que están en pausa
    («Enviar ahora»).  `plazo` = time.monotonic() a partir del cual no se empieza otro archivo.
    Devuelve {enviados, problemas, pendientes, motivo}."""
    apuntar = apuntar or _apuntar_defecto
    con = con or conexion()
    res = {"enviados": 0, "problemas": 0, "pendientes": 0, "motivo": ""}
    if con is None:
        res["motivo"] = "InvScan no está configurado en esta computadora."
        return res
    for fila in almacen.invscan_pendientes(limite=limite, forzar=forzar, ahora=ahora):
        if plazo is not None and time.monotonic() > plazo:
            break
        if not almacen.invscan_tomar(fila["id"]):
            continue                           # lo está mandando otro proceso (la tarea o la interfaz)
        clase, datos = enviar_archivo(con, fila, abrir=abrir)
        nombre = fila.get("nombre") or ""
        if clase == "ok":
            almacen.invscan_entregado(fila["id"], datos.get("estado") or "ok",
                                      _sin_token(datos.get("mensaje") or "", con), ruta="")
            _borrar(fila.get("ruta"))
            res["enviados"] += 1
            _anotar_meta(almacen, "invscan_bloqueo", {})
            apuntar("[invscan] entregado «%s» (reporte «%s»): %s" % (nombre, fila.get("reporte") or "",
                                                                   datos.get("estado") or "ok"))
            continue
        if clase == "problema":
            mensaje = _sin_token(datos.get("mensaje") or "InvScan no pudo cargar el archivo.", con)
            almacen.invscan_entregado(fila["id"], "error", mensaje)
            res["problemas"] += 1
            apuntar("[invscan] InvScan recibió «%s» pero no lo pudo cargar: %s" % (nombre, mensaje))
            _avisar(almacen, "InvScan no pudo cargar «%s»" % nombre, mensaje)
            continue
        if clase == "falta":
            almacen.invscan_entregado(fila["id"], "local", datos["motivo"], ruta="")
            res["problemas"] += 1
            continue
        motivo = datos.get("motivo") or "No se pudo mandar."
        ahora_dt = ahora or datetime.datetime.now()
        pausa = {"clave": PAUSA_CLAVE, "red_privada": PAUSA_CLAVE, "limite": PAUSA_LIMITE,
                 "grande": PAUSA_GRANDE}.get(clase)
        almacen.invscan_fallo(fila["id"], motivo, proximo=(ahora_dt + pausa) if pausa else None)
        res["motivo"] = motivo
        if clase == "grande":
            apuntar("[invscan] «%s» no se pudo mandar: %s" % (nombre, motivo))
            continue                           # los demás archivos sí pueden caber
        apuntar("[invscan] no se pudo mandar «%s»: %s" % (nombre, motivo))
        _avisar_bloqueo(almacen, clase, motivo)
        break
    res["pendientes"] = almacen.invscan_contar_pendientes()
    if res["enviados"] or res["problemas"] or res["motivo"]:
        _anotar_meta(almacen, "invscan_ultimo", dict(res, cuando=datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    for r in almacen.invscan_podar():
        _borrar(r)
    return res


def latido(almacen, con=None, abrir=None, espera=ESPERA_LATIDO):
    """«Sigo aquí»: la versión, cuántos esperan y qué reportes mandan.  Devuelve (ok, texto) y lo apunta (para la
    tarjeta de estado: «conectado como …»)."""
    con = con or conexion()
    if con is None:
        return False, "InvScan no está configurado en esta computadora."
    cuerpo = json.dumps({"version": VERSION, "pendientes": int(almacen.invscan_contar_pendientes()),
                         "reportes": nombres_marcados(almacen)}, ensure_ascii=False).encode("utf-8")
    cuando = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        with _pedir(con["url"] + RUTA_LATIDO, cuerpo, "application/json; charset=utf-8", con["token"], espera,
                    abrir=abrir) as r:
            codigo = int(getattr(r, "status", None) or r.getcode())
            resp = _leer_json(r)
    except urllib.error.HTTPError as e:
        clase, texto = _motivo_http(e.code, _detalle(e))
        texto = _sin_token(texto, con)
        _anotar_meta(almacen, "invscan_latido", {"cuando": cuando, "ok": False, "motivo": texto})
        _avisar_bloqueo(almacen, clase, texto)
        return False, texto
    except (urllib.error.URLError, OSError, ValueError) as e:
        texto = _sin_token("No se pudo conectar con InvScan (%s)." % (getattr(e, "reason", None) or e), con)
        _anotar_meta(almacen, "invscan_latido", {"cuando": cuando, "ok": False, "motivo": texto})
        return False, texto
    if codigo != 200 or resp.get("ok") is not True:
        texto = "InvScan contestó %s al latido." % codigo
        _anotar_meta(almacen, "invscan_latido", {"cuando": cuando, "ok": False, "motivo": texto})
        return False, texto
    equipo = str(resp.get("equipo") or con["equipo"])[:60]
    _anotar_meta(almacen, "invscan_latido", {"cuando": cuando, "ok": True, "equipo": equipo,
                                             "hora": str(resp.get("hora") or "")[:40]})
    _anotar_meta(almacen, "invscan_bloqueo", {})
    return True, "Conectado como %s." % equipo


def ciclo(almacen, forzar=False, abrir=None, apuntar=None, plazo=None):
    """Vaciar la cola + latido (lo que hacen `--invscan`, el hilo de la interfaz y «Enviar ahora»)."""
    res = vaciar(almacen, forzar=forzar, abrir=abrir, apuntar=apuntar, plazo=plazo)
    # (de 50 en 50: si quedan más y va bien, otra tanda mientras haya tiempo)
    while res["pendientes"] and not res["motivo"] and (res["enviados"] or res["problemas"]) and (
            plazo is None or time.monotonic() < plazo):
        otra = vaciar(almacen, forzar=forzar, abrir=abrir, apuntar=apuntar, plazo=plazo)
        if not (otra["enviados"] or otra["problemas"] or otra["motivo"]):
            res["pendientes"] = otra["pendientes"]
            break
        for k in ("enviados", "problemas"):
            res[k] += otra[k]
        res["pendientes"], res["motivo"] = otra["pendientes"], otra["motivo"]
    ok, texto = latido(almacen, abrir=abrir)
    res["latido_ok"], res["latido"] = ok, texto
    return res


# ============================================================== el estado (tarjeta de la interfaz)
def estado(almacen):
    """Lo que enseña la tarjeta «InvScan» (solo lectura).  Sin conexión: {"activo": False}."""
    con, problema = leer_conexion()
    if con is None:
        return {"activo": False, "problema_conexion": problema}
    lat = _meta(almacen, "invscan_latido")
    ultimo = almacen.invscan_ultimo_envio()
    pendientes = int(almacen.invscan_contar_pendientes())
    candidatos = []
    prob = almacen.invscan_ultimo_problema()
    if prob is not None:                        # un archivo que llegó con problema (o que no se puede mandar)
        candidatos.append({"archivo": prob.get("nombre") or "", "reporte": prob.get("reporte") or "",
                           "cuando": prob.get("enviado_en") or prob.get("creado") or "",
                           "texto": prob.get("mensaje_servidor") or "", "pendiente": False})
    ult = _meta(almacen, "invscan_ultimo")
    if ult.get("motivo") and pendientes:        # lo que impide mandar lo que espera (InvScan apagado, token…)
        candidatos.append({"archivo": "", "reporte": "", "cuando": ult.get("cuando") or "", "texto": ult["motivo"],
                           "pendiente": True})
    if lat.get("ok") is False and lat.get("motivo"):
        candidatos.append({"archivo": "", "reporte": "", "cuando": lat.get("cuando") or "", "texto": lat["motivo"],
                           "pendiente": True})
    problema_txt = max(candidatos, key=lambda x: x["cuando"]) if candidatos else None
    return {
        "activo": True,
        "equipo": (lat.get("equipo") if lat.get("ok") else "") or con["equipo"],
        "conectado": bool(lat.get("ok")),
        "ultimo_latido": lat.get("cuando") or "",
        "ultimo_envio": (ultimo or {}).get("enviado_en") or "",
        "ultimo_archivo": (ultimo or {}).get("nombre") or "",
        "pendientes": pendientes,
        "problema": problema_txt,
        "reportes": nombres_marcados(almacen),
        "servidor": servidor_de(con),
    }


# ============================================================== el enchufe y los hilos
_cerrojo = threading.Lock()
_hilo_envio = None
_otra_vez = threading.Event()


def mandar_pronto(ruta_db, apuntar=None, abrir=None):
    """Intenta mandar lo pendiente YA, en otro hilo (la ejecución no espera).  Si ya hay uno mandando, ese hilo da
    otra vuelta al terminar.  Usa su propia conexión a la base de datos (quien lo llama puede cerrar la suya)."""
    global _hilo_envio
    with _cerrojo:
        _otra_vez.set()
        if _hilo_envio is not None:
            return _hilo_envio
        _hilo_envio = threading.Thread(target=_bucle_envio, args=(ruta_db, apuntar, abrir), name="invscan-envio",
                                       daemon=True)
        _hilo_envio.start()
        return _hilo_envio


def _bucle_envio(ruta_db, apuntar, abrir):
    global _hilo_envio
    from .almacen import Almacen
    while True:
        with _cerrojo:
            if not _otra_vez.is_set():
                _hilo_envio = None
                return
            _otra_vez.clear()
        alm = None
        try:
            alm = Almacen(ruta_db)
            vaciar(alm, apuntar=apuntar, abrir=abrir, plazo=time.monotonic() + ESPERA_AL_SALIR)
        except Exception:          # noqa: BLE001 (lo que no se mande se queda en la cola)
            pass
        finally:
            if alm is not None:
                alm.cerrar()


def esperar_envios(segundos=ESPERA_AL_SALIR):
    """(Procesos cortos: tareas programadas.)  Espera, como mucho `segundos`, a que acabe el envío en curso."""
    h = _hilo_envio
    if h is not None:
        h.join(max(0.0, float(segundos)))
    return _hilo_envio is None


def enganchar(almacen, mandar=True, apuntar=None, abrir=None):
    """Hace que cada archivo de una ejecución BUENA de un reporte (o Página) marcado vaya a la cola de InvScan (un solo
    punto: `Almacen.registrar_ejecucion`).  Sin conexión no engancha nada (y devuelve None)."""
    if conexion() is None:
        return None

    def al_terminar_bien(datos):
        try:
            if conexion() is None or not marcado(opciones_de(almacen, datos.get("tabla"), datos.get("id"))):
                return
            ids = encolar(almacen, datos.get("nombre") or "", datos.get("archivos") or [])
            if ids:
                (apuntar or _apuntar_defecto)("[invscan] %d archivo(s) de «%s» en la cola para InvScan" % (
                    len(ids), datos.get("nombre") or ""))
            if ids and mandar:
                mandar_pronto(almacen.ruta, apuntar=apuntar, abrir=abrir)
        except Exception:          # noqa: BLE001 (nunca estropea la ejecución)
            pass
    almacen.al_terminar_bien = al_terminar_bien
    return al_terminar_bien


class Reenviador:
    """Hilo que, mientras la interfaz está abierta, cada `CADA` segundos vacía la cola y manda el latido."""

    def __init__(self, almacen, cada=CADA, abrir=None, apuntar=None):
        self.almacen = almacen
        self.cada = float(cada)
        self.abrir = abrir
        self.apuntar = apuntar
        self.parar_ya = threading.Event()
        self._hilo = None

    def arrancar(self):
        if self._hilo is not None:
            return self
        self._hilo = threading.Thread(target=self._bucle, name="invscan-reenvio", daemon=True)
        self._hilo.start()
        return self

    def _bucle(self):
        while not self.parar_ya.is_set():
            try:
                if conexion() is not None:
                    ciclo(self.almacen, abrir=self.abrir, apuntar=self.apuntar)
            except Exception:          # noqa: BLE001
                pass
            finally:
                try:
                    self.almacen.liberar_hilo()
                except Exception:      # noqa: BLE001
                    pass
            self.parar_ya.wait(self.cada)

    def parar(self):
        self.parar_ya.set()


# ============================================================== la tarea de Windows (cada 15 minutos)
def programacion_tarea():
    from . import horario
    return {"reglas": [{"tipo": "intervalo", "dias": list(horario.DIAS), "cada_min": CADA_TAREA_MIN,
                        "desde": "00:00", "hasta": "23:59"}]}


def comando_tarea(ruta_bot=None, db=None, python=None):
    """`"…\\pythonw.exe" "…\\bot.py" [--db "…"] --invscan` (el Python del entorno de la instalación, sin ventana)."""
    from . import programador
    python = python or programador.ejecutable_python()
    partes = ['"%s"' % python, '"%s"' % os.path.abspath(ruta_bot or os.path.join(RAIZ, "bot.py"))]
    if db:
        partes += ["--db", '"%s"' % os.path.abspath(db)]
    return " ".join(partes + ["--invscan"])


def asegurar_tarea(almacen, ejecutor=None, ruta_bot=None, db=None, python=None, apuntar=None):
    """Crea (o actualiza) la tarea «\\BotWeb\\Enviar a InvScan» si la conexión está puesta; si ya no lo está y la
    había creado Bot Web, la quita.  No pregunta: la integración viene configurada (la conexión la pone quien instala).
    Devuelve «creada», «ya estaba», «quitada» o «».  `ejecutor` = el de `programador` (las pruebas lo cambian)."""
    from . import programador
    apuntar = apuntar or _apuntar_defecto
    hecha = almacen.meta("invscan_tarea") or ""
    if conexion() is None:
        if not hecha:
            return ""
        try:
            programador.borrar(NOMBRE_TAREA, confirmado=True, ejecutor=ejecutor)
        except (programador.ErrorProgramador, OSError):
            pass
        almacen.poner_meta("invscan_tarea", "")
        apuntar("[invscan] sin conexión con InvScan: se quita la tarea «%s»" % NOMBRE_TAREA)
        return "quitada"
    cmd = comando_tarea(ruta_bot, db=db, python=python)
    try:
        existe, _salida = programador.consultar(NOMBRE_TAREA, ejecutor=ejecutor)
    except OSError:
        existe = False
    if existe and hecha == cmd:
        return "ya estaba"
    xml = programador.construir_xml_tarea(
        programacion_tarea(), cmd, nombre=NOMBRE_TAREA, adelanto=0,
        descripcion="Bot Web: manda a InvScan los reportes descargados que estén esperando (cada %d minutos)."
                    % CADA_TAREA_MIN)
    programador.crear_con_xml(NOMBRE_TAREA, xml, confirmado=True, ejecutor=ejecutor)
    almacen.poner_meta("invscan_tarea", cmd)
    apuntar("[invscan] tarea de Windows «%s» %s (cada %d minutos)" % (NOMBRE_TAREA, "actualizada" if existe else
                                                                     "creada", CADA_TAREA_MIN))
    return "creada"


# ============================================================== línea de comandos: --invscan
def principal_cli(almacen, abrir=None, apuntar=None):
    """`python bot.py --invscan`: vacía la cola, manda el latido y sale.
    Código: 0 = bien (nada pendiente por un fallo), 1 = InvScan no contestó o quedan archivos sin poder mandar,
    2 = InvScan no está configurado en esta computadora."""
    apuntar = apuntar or _apuntar_defecto
    con, problema = leer_conexion()
    if con is None:
        apuntar(problema or "InvScan no está configurado en esta computadora (falta «%s» junto a bot.py)."
                % ARCHIVO_CONEXION)
        return 2
    res = ciclo(almacen, abrir=abrir, apuntar=apuntar, plazo=time.monotonic() + 10 * 60)
    apuntar("[invscan] %d entregado(s), %d con problema, %d esperando. %s" % (
        res["enviados"], res["problemas"], res["pendientes"], res["latido"]))
    return 0 if (res["latido_ok"] and not res["motivo"]) else 1
