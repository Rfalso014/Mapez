"""Analizar facturas con Claude: ajustes, una corrida en segundo plano y el historial (para no pagar dos veces).

Todo lo de este módulo vive en `datos/facturas/` (la carpeta `datos` se conserva al actualizar Bot Web):
    ajustes.json      carpetas, modelo, cuentas y empresas
    historial.json    huella (sha256) de cada documento ya analizado
    suplidores.csv    catálogo: código en MIG, RNC, cuenta de gasto, tipo de gasto
    ultimo.json       el resumen de la última corrida (para enseñarlo al volver a la pantalla)

Las carpetas de entrada SOLO se leen: nunca se mueve, renombra ni borra nada en ellas.
`anthropic`, `pydantic` y `PIL` se importan solo al analizar: si faltan, el resto del bot sigue igual.
"""

import base64
import copy
import datetime
import functools
import hashlib
import importlib.util
import io
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

EXT_IMAGEN = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}
# Fotos que Claude no acepta tal cual: se convierten (HEIC/HEIF = fotos de iPhone; TIFF = escáneres, a veces varias páginas)
EXT_CONVERTIR = {".heic", ".heif", ".tif", ".tiff", ".bmp"}
EXT_TEXTO = {".xml"}                  # XML de e-CF (un .txt suelto en la carpeta NO se manda a leer)
EXTENSIONES = {".pdf", *EXT_IMAGEN, *EXT_CONVERTIR, *EXT_TEXTO}
MAX_LADO_IMAGEN = 2400
MAX_BYTES_IMAGEN = 3_500_000
MAX_BYTES_PDF = 30_000_000
SEGUNDOS_ESTABLE = 30          # un archivo modificado hace menos puede estar a medio descargar
MODELOS = {
    "claude-opus-5-5": "Claude Opus 5.5 (recomendado: el más preciso)",
    "claude-sonnet-5-5": "Claude Sonnet 5.5 (más barato)",
    "claude-haiku-5-5": "Claude Haiku 5.5 (el más barato; peor con fotos difíciles)",
}

AJUSTES_DEFECTO = {
    "carpetas_entrada": [],
    "carpeta_salida": "",
    "modelo": "claude-opus-5-5",
    # local = en esta PC, sin IA ni cuenta (OCR + QR + reglas de la DGII); claude = con la API (necesita clave)
    "lector": "local",
    "cuentas": {
        "proveedores": "2120201", "proveedores_desc": "PROVEEDORES LOCALES",
        "itbis_compras": "1150203", "itbis_compras_desc": "ITBIS EN COMPRAS",
        "gasto_por_defecto": "", "itbis_retenido": "", "isr_retenido": "",
    },
    # Las empresas de cada equipo se escriben en la pantalla (el repositorio es público: aquí no va ninguna).
    "empresas": [],
    # Imprimir el comprobante al salvar en MIG, por empresa: {código de la empresa: sí/no}.  La que no esté aquí
    # (o la factura sin empresa identificada) usa «mig.imprimir».
    "imprimir_empresas": {},
    # Registrar en MIG: auto = al terminar de leer; salvar = False → solo llenar (una, para revisarla a mano)
    "mig": {"auto": False, "salvar": True, "imprimir": False, "incluir_revisar": False},
    # Entrar solo a MIG: si MIG está cerrado o en su pantalla de entrada, el bot lo abre («programa») y entra con este
    # usuario.  La contraseña NO va aquí: está cifrada en el Administrador de credenciales (clave.guardar_mig).
    "mig_entrar": {"activo": False, "usuario": "", "programa": ""},
    # Empezar sola: una tarea de Windows (BotWeb\Facturas) lee las facturas nuevas a esta hora, esos días (y registra en
    # MIG si «mig.auto» está puesto).  Sin «activo» no hay tarea: solo se analiza al pulsar el botón.
    "programa": {"activo": False, "hora": "08:00", "dias": ["lun", "mar", "mie", "jue", "vie"]},
}
DIAS = ("lun", "mar", "mie", "jue", "vie", "sab", "dom")
SUPLIDORES_EJEMPLO = "codigo,rnc,nombre_comercial,cuenta_gasto,descripcion_cuenta,tipo_gasto\n"

SISTEMA = """Eres un asistente contable experto en la normativa fiscal de República Dominicana (DGII).
Recibes documentos (PDF, fotos o XML de e-CF) que llegan al departamento de cuentas por pagar.

Tu trabajo:
1. Decidir si el documento es una factura o comprobante fiscal que respalda una compra o gasto
   (es_factura = true) o si es otra cosa: cotización, conduce, orden de compra, recibo de pago,
   estado de cuenta, reporte, publicidad, etc. (es_factura = false). Una factura de servicios
   (electricidad, teléfono, internet, agua, etc.) sí es factura.
2. Extraer los datos exactamente como aparecen. Nunca inventes: si un dato no está o no se lee, pon null.

Reglas:
- NCF: B + 2 dígitos de tipo + 8 de secuencia (ej. B0100004521). e-NCF: E + 2 dígitos + 10 de secuencia
  (ej. E310000001234). Cópialo sin espacios ni guiones. Cuidado con confundir O/0, I/1, S/5, B/8.
- RNC: 9 dígitos; cédula: 11 dígitos. Devuelve solo dígitos.
- El suplidor es quien EMITE (vende) la factura: el comercio del encabezado o el que firma como vendedor.
  El cliente es a quien se le factura (en recibos: «Cliente», «Nombre o Razón Social», «RNC cliente»).
- Fechas en formato AAAA-MM-DD. En RD las fechas impresas suelen ser DD/MM/AAAA.
- Montos como números sin separador de miles (1,234.50 -> 1234.50). Si la factura usa coma
  decimal, conviértela.
- subtotal = base imponible antes de ITBIS, después de descuentos. total = lo que figura como total a pagar.
- Separa monto_bienes y monto_servicios cuando sea posible (servicios: mano de obra, honorarios,
  electricidad, telecomunicaciones, alquiler; bienes: mercancía, materiales).
- propina_legal es el 10% de ley en restaurantes.
- condicion_pago: "contado" si dice CONTADO, EFECTIVO o tiene devuelta; "credito" si dice CRÉDITO o plazo.
- porcentaje_itbis: el que dice la factura (18, o 16 en productos como café, yogur o azúcar).
- Los importes de las líneas cópialos como aparecen; en recibos de caja suelen incluir el ITBIS.
- tipo_gasto_606: sugiere la categoría del formato 606 de la DGII según lo comprado.
- concepto: resumen breve en MAYÚSCULAS de lo comprado (máx. 80 caracteres).
- En una factura de servicio público con varios meses de deuda, usa el total del período facturado y
  anota la deuda anterior en observaciones.
- confianza: "alta" si todo se lee bien; "media" si algún dato clave es dudoso; "baja" si el documento
  está borroso, cortado o escrito a mano.
- En observaciones anota cualquier cosa que el contador deba revisar."""


class ErrorFacturas(Exception):
    """Algo que se le explica tal cual a la persona."""


# ------------------------------------------------------------------ archivos de datos
def _leer_json(ruta, defecto):
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return copy.deepcopy(defecto)


def _escribir_json(ruta, datos):
    os.makedirs(os.path.dirname(ruta), exist_ok=True)
    tmp = ruta + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(datos, f, ensure_ascii=False, indent=2)
    os.replace(tmp, ruta)


def leer_ajustes(carpeta_datos):
    a = copy.deepcopy(AJUSTES_DEFECTO)
    guardados = _leer_json(os.path.join(carpeta_datos, "ajustes.json"), {})
    if isinstance(guardados, dict):
        for k, v in guardados.items():
            if k == "cuentas" and isinstance(v, dict):
                a["cuentas"].update({str(x): str(y) for x, y in v.items()})
            elif k == "mig" and isinstance(v, dict):
                a["mig"].update({x: bool(y) for x, y in v.items() if x in a["mig"]})
            elif k == "mig_entrar" and isinstance(v, dict):
                a["mig_entrar"].update({x: (bool(y) if x == "activo" else str(y or "")) for x, y in v.items() if x in a["mig_entrar"]})
            elif k == "programa" and isinstance(v, dict):
                try:
                    a["programa"] = _programa(v)
                except ErrorFacturas:
                    pass
            elif k in a:
                a[k] = v
    return a


def guardar_ajustes(carpeta_datos, nuevos):
    a = leer_ajustes(carpeta_datos)
    if "carpetas_entrada" in nuevos:
        carpetas = [str(c).strip() for c in (nuevos.get("carpetas_entrada") or []) if str(c).strip()]
        a["carpetas_entrada"] = list(dict.fromkeys(carpetas))
    if "carpeta_salida" in nuevos:
        a["carpeta_salida"] = str(nuevos.get("carpeta_salida") or "").strip()
    if "lector" in nuevos:
        if nuevos["lector"] not in ("local", "claude"):
            raise ErrorFacturas("Lector no válido: %s" % nuevos["lector"])
        a["lector"] = nuevos["lector"]
    if "modelo" in nuevos:
        if nuevos["modelo"] not in MODELOS:
            raise ErrorFacturas("Modelo no válido: %s" % nuevos["modelo"])
        a["modelo"] = nuevos["modelo"]
    if isinstance(nuevos.get("cuentas"), dict):
        a["cuentas"].update({k: str(v or "").strip() for k, v in nuevos["cuentas"].items() if k in a["cuentas"]})
    if isinstance(nuevos.get("mig"), dict):
        a["mig"].update({k: bool(v) for k, v in nuevos["mig"].items() if k in a["mig"]})
    if isinstance(nuevos.get("mig_entrar"), dict):
        n = nuevos["mig_entrar"]
        if "activo" in n:
            a["mig_entrar"]["activo"] = bool(n["activo"])
        for k in ("usuario", "programa"):
            if k in n:
                a["mig_entrar"][k] = str(n.get(k) or "").strip().strip('"')
    if isinstance(nuevos.get("programa"), dict):
        a["programa"] = _programa(dict(a["programa"], **nuevos["programa"]))
    if isinstance(nuevos.get("imprimir_empresas"), dict):
        a["imprimir_empresas"] = {str(k).strip(): bool(v) for k, v in nuevos["imprimir_empresas"].items() if str(k).strip()}
    if isinstance(nuevos.get("empresas"), list):
        a["empresas"] = [{"codigo": str(e.get("codigo") or "").strip(), "nombre": str(e.get("nombre") or "").strip(),
                          "rnc": str(e.get("rnc") or "").strip()} for e in nuevos["empresas"]
                         if isinstance(e, dict) and str(e.get("nombre") or "").strip()]
    _escribir_json(os.path.join(carpeta_datos, "ajustes.json"), a)
    return a


def _programa(p):
    """{activo, hora "HH:MM", dias [lun…]} comprobado (error en español si la hora o los días no valen)."""
    m = re.fullmatch(r"\s*([01]?\d|2[0-3])[:.]([0-5]\d)\s*", str(p.get("hora") or ""))
    if not m:
        raise ErrorFacturas("La hora de empezar debe ser HH:MM (24 horas), por ejemplo 08:00")
    dias = [d for d in DIAS if d in set(p.get("dias") or [])]
    if p.get("activo") and not dias:
        raise ErrorFacturas("Elige al menos un día para empezar sola")
    return {"activo": bool(p.get("activo")), "hora": "%02d:%s" % (int(m.group(1)), m.group(2)), "dias": dias}


class Candado:
    """Un solo trabajo de facturas a la vez en este equipo, aunque uno lo lance la pantalla y otro la tarea programada
    (otro proceso).  Windows suelta el candado solo si el proceso termina o se cae."""

    def __init__(self, carpeta_datos):
        os.makedirs(carpeta_datos, exist_ok=True)
        self.f = open(os.path.join(carpeta_datos, "trabajando.lock"), "a+")
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            self.f.close()
            raise ErrorFacturas("Ya hay un trabajo de facturas en marcha (puede ser el que empieza solo a su hora): "
                                "espera a que termine")

    def soltar(self):
        try:
            if os.name == "nt":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        self.f.close()


def ruta_suplidores(carpeta_datos):
    """El catálogo de suplidores (se crea con un ejemplo la primera vez, para que se vea el formato)."""
    ruta = os.path.join(carpeta_datos, "suplidores.csv")
    if not os.path.exists(ruta):
        os.makedirs(carpeta_datos, exist_ok=True)
        with open(ruta, "w", encoding="utf-8-sig", newline="") as f:
            f.write(SUPLIDORES_EJEMPLO)
    return ruta


def resolver_carpeta(texto, base):
    """%USERPROFILE%, ~ y rutas relativas (relativas a `base`: la carpeta de descargas del bot)."""
    p = os.path.expandvars(os.path.expanduser(str(texto or "").strip()))
    return os.path.normpath(p if os.path.isabs(p) else os.path.join(base, p))


# ------------------------------------------------------------------ documentos
def listar_documentos(carpetas, ahora=None):
    """(archivos listos, cuántos se están descargando, carpetas que no existen).  SOLO lee."""
    limite = (ahora or time.time()) - SEGUNDOS_ESTABLE
    vistos, listos, bajando, faltan = set(), [], 0, []
    for carpeta in carpetas:
        if not os.path.isdir(carpeta):
            faltan.append(carpeta)
            continue
        for raiz, _dirs, nombres in os.walk(carpeta):
            for n in sorted(nombres):
                ruta = os.path.join(raiz, n)
                if os.path.splitext(n)[1].lower() not in EXTENSIONES:
                    continue
                clave = os.path.normcase(os.path.abspath(ruta))
                if clave in vistos:
                    continue
                vistos.add(clave)
                try:
                    if os.path.getmtime(ruta) > limite:
                        bajando += 1
                        continue
                except OSError:
                    continue
                listos.append(ruta)
    return listos, bajando, faltan


def huella(ruta):
    h = hashlib.sha256()
    with open(ruta, "rb") as f:
        for trozo in iter(lambda: f.read(1 << 20), b""):
            h.update(trozo)
    return h.hexdigest()


def bloque_documento(ruta):
    ext = os.path.splitext(ruta)[1].lower()
    with open(ruta, "rb") as f:
        datos = f.read()
    if ext == ".pdf":
        if len(datos) > MAX_BYTES_PDF:
            raise ErrorFacturas("PDF demasiado grande (%.1f MB)" % (len(datos) / 1e6))
        return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                "data": base64.standard_b64encode(datos).decode()}}
    if ext in EXT_IMAGEN or ext in EXT_CONVERTIR:
        return _bloque_imagen(datos, ext)
    texto = datos.decode("utf-8", errors="replace")
    return {"type": "text", "text": "<documento nombre=\"%s\">\n%s\n</documento>" % (os.path.basename(ruta), texto)}


def _abrir_imagen(datos, ext):
    from PIL import Image
    if ext in (".heic", ".heif"):
        try:
            import pillow_heif
            pillow_heif.register_heif_opener()
        except ImportError:
            raise ErrorFacturas("Para leer fotos HEIC (iPhone) falta el paquete «pillow-heif»: vuelve a abrir el "
                                "instalador de Bot Web")
    try:
        img = Image.open(io.BytesIO(datos))
        img.load()
    except Exception as e:  # noqa: BLE001
        raise ErrorFacturas("No se pudo abrir la imagen (¿archivo dañado?): %s" % e)
    return img


def _preparar(img):
    """Una página: la gira como la vio quien hizo la foto (EXIF), la achica y la pasa a RGB."""
    from PIL import ImageOps
    img = ImageOps.exif_transpose(img)
    img.thumbnail((MAX_LADO_IMAGEN, MAX_LADO_IMAGEN))
    return img.convert("RGB")


def _bloque_imagen(datos, ext):
    """Fotos y escaneos → lo que acepta Claude.

    - Varias páginas (TIFF de escáner): un PDF con todas, en orden.
    - Una foto girada (celular), HEIC, TIFF, BMP o demasiado grande: JPEG derecho y a un tamaño razonable.
    - Un JPG/PNG/WEBP/GIF normal y pequeño: tal cual.
    """
    img = _abrir_imagen(datos, ext)
    paginas = getattr(img, "n_frames", 1) if ext in (".tif", ".tiff") else 1
    if paginas > 1:
        hojas = []
        for i in range(min(paginas, 50)):
            img.seek(i)
            hojas.append(_preparar(img.copy()))
        buf = io.BytesIO()
        hojas[0].save(buf, "PDF", save_all=True, append_images=hojas[1:], resolution=150)
        return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf",
                                                "data": base64.standard_b64encode(buf.getvalue()).decode()}}
    girada = False
    try:
        girada = img.getexif().get(0x0112, 1) not in (1, None)      # 0x0112 = Orientation
    except Exception:  # noqa: BLE001
        pass
    if ext in EXT_IMAGEN and not girada and max(img.size) <= MAX_LADO_IMAGEN and len(datos) <= MAX_BYTES_IMAGEN:
        return {"type": "image", "source": {"type": "base64", "media_type": EXT_IMAGEN[ext],
                                             "data": base64.standard_b64encode(datos).decode()}}
    buf = io.BytesIO()
    _preparar(img).save(buf, "JPEG", quality=90)
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                         "data": base64.standard_b64encode(buf.getvalue()).decode()}}


def contexto_empresas(empresas):
    """Le dice a Claude cuáles son nuestras empresas, para que no confunda quién vende y quién compra."""
    lista = ["%s%s" % (e["nombre"], " (RNC %s)" % e["rnc"] if e.get("rnc") else "") for e in empresas if e.get("nombre")]
    if not lista:
        return ""
    return ("Nuestras empresas (normalmente son el CLIENTE que compra): " + "; ".join(lista) + ". "
            "Si una de ellas aparece como quien EMITE o VENDE (encabezado del comercio, vendedor), ponla igual como "
            "suplidor: entonces es una venta nuestra, no un gasto.")


def analizar(client, ruta, modelo, lector="local", contexto="", propios=None):
    """Un documento → DocumentoFiscal.  Sin IA (lector local) o con Claude (salida estructurada validada con pydantic).

    `contexto`: «estas son nuestras empresas» para Claude; `propios`: {RNC de nuestras empresas: nombre} para el lector
    local (así sabe quién vende y quién compra)."""
    if lector == "local":
        from . import lector_local
        propios = propios or {}
        try:
            return lector_local.leer(ruta, propios.keys(), propios)
        except lector_local.ErrorLectura as e:
            raise ErrorFacturas(str(e))
    from .esquema import DocumentoFiscal
    respuesta = client.beta.messages.parse(
        model=modelo,
        max_tokens=16000,
        # Si el modelo declina por un falso positivo de seguridad, la API reintenta sola con otro modelo.
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        output_config={"effort": "medium"},
        system=SISTEMA,
        messages=[{"role": "user", "content": [
            bloque_documento(ruta),
            {"type": "text", "text": ("Analiza este documento (archivo: %s)." % os.path.basename(ruta))
                                     + ("\n" + contexto if contexto else "")},
        ]}],
        output_format=DocumentoFiscal,
    )
    if respuesta.stop_reason == "refusal":
        raise ErrorFacturas("El modelo no quiso analizar el documento")
    if respuesta.stop_reason == "max_tokens":
        raise ErrorFacturas("Respuesta cortada (documento demasiado largo)")
    if respuesta.parsed_output is None:
        raise ErrorFacturas("No se pudo interpretar la respuesta")
    return respuesta.parsed_output


def _hay(modulo):
    """¿Está instalado ese paquete?  Sin cargarlo (la pantalla abre al instante)."""
    try:
        return importlib.util.find_spec(modulo) is not None
    except (ImportError, ValueError):
        return False


def _anthropic_funciona():
    """«anthropic» instalado Y que carga: si la instalación quedó a medias (rutas demasiado largas de Windows), find_spec
    lo ve pero importarlo falla.  Solo se mira en el modo «Con Claude»."""
    if not _hay("anthropic"):
        return False
    try:
        import anthropic  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def faltan_piezas(lector="local"):
    """Los paquetes de Python que faltan para leer con ese lector (lista vacía = todo bien)."""
    piezas = [("pydantic", "pydantic"), ("PIL", "pillow"), ("openpyxl", "openpyxl")]
    piezas += [("rapidocr_onnxruntime", "rapidocr-onnxruntime")] if lector == "local" else []
    faltan = [paquete for modulo, paquete in piezas if not _hay(modulo)]
    if lector == "claude" and not _anthropic_funciona():
        faltan.append("anthropic")
    return faltan


def crear_cliente(api_key):
    import anthropic
    return anthropic.Anthropic(api_key=api_key, max_retries=4)


def probar_clave(api_key):
    """Comprueba la clave con una consulta gratuita (la ficha del modelo).  Devuelve un texto o lanza ErrorFacturas."""
    import anthropic
    try:
        crear_cliente(api_key).models.retrieve("claude-opus-5-5")
    except anthropic.AuthenticationError:
        raise ErrorFacturas("Claude rechazó la clave: revisa que esté bien copiada y activa")
    except anthropic.PermissionDeniedError:
        raise ErrorFacturas("La clave no tiene permiso para usar la API")
    except anthropic.APIConnectionError:
        raise ErrorFacturas("No hay conexión con la API de Claude (revisa Internet)")
    except anthropic.APIStatusError as e:
        raise ErrorFacturas("La API respondió con un error %s" % e.status_code)
    return "La clave funciona"


# ------------------------------------------------------------------ la corrida
class Corrida:
    """Una corrida en segundo plano.  La pantalla consulta `estado()` cada segundo."""

    def __init__(self):
        self.cerrojo = threading.Lock()
        self.en_curso = False
        self.parar = threading.Event()
        self.hechos = 0
        self.total = 0
        self.mensaje = ""
        self.lineas = []
        self.resultado = None
        self.hilo = None
        self.candado = None

    def estado(self):
        with self.cerrojo:
            return {"en_curso": self.en_curso, "hechos": self.hechos, "total": self.total,
                    "mensaje": self.mensaje, "lineas": self.lineas[-200:]}

    def _anotar(self, texto, mensaje=None):
        with self.cerrojo:
            self.lineas.append(texto)
            if mensaje is not None:
                self.mensaje = mensaje

    def lanzar(self, funcion=None, **kw):
        """Corre `funcion` (por defecto: analizar) en segundo plano.  Solo una cosa a la vez."""
        with self.cerrojo:
            if self.en_curso:
                raise ErrorFacturas("Ya hay un trabajo de facturas en marcha: espera a que termine")
            if kw.get("carpeta_datos"):
                self.candado = Candado(kw["carpeta_datos"])         # (si hay otro trabajo, aquí se para con su error)
            self.en_curso, self.hechos, self.total, self.lineas, self.mensaje = True, 0, 0, [], "Empezando…"
            self.parar.clear()
        self.hilo = threading.Thread(target=self._correr, args=(funcion or procesar,), kwargs=kw, name="facturas", daemon=True)
        self.hilo.start()

    def _correr(self, funcion, **kw):
        com = False
        try:
            try:                                   # la automatización de MIG (COM) necesita COM en ESTE hilo
                import comtypes
                comtypes.CoInitialize()
                com = True
            except Exception:  # noqa: BLE001  (sin comtypes: solo se analiza)
                pass
            self.resultado = funcion(corrida=self, **kw)
        except Exception as e:  # noqa: BLE001  (se enseña en la pantalla)
            self.resultado = {"error": str(e) or type(e).__name__}
            self._anotar("Error: %s" % self.resultado["error"], "Falló: %s" % self.resultado["error"])
        finally:
            if com:
                try:
                    import comtypes
                    comtypes.CoUninitialize()
                except Exception:  # noqa: BLE001
                    pass
            with self.cerrojo:
                if self.candado is not None:
                    self.candado.soltar()
                    self.candado = None
                self.en_curso = False


def procesar(carpeta_datos, carpetas, salida, modelo, api_key, forzar=False, hilos=4, corrida=None, cliente=None,
             analizar_fn=None, registrar_mig=False, registrador=None):
    """Lee lo nuevo de `carpetas` y deja el Excel en `salida`; con `registrar_mig`, después registra en MIG las que
    salieron bien.  Devuelve el resumen (también en ultimo.json)."""
    resumen = _leer_y_validar(carpeta_datos, carpetas, salida, modelo, api_key, forzar, hilos, corrida, cliente, analizar_fn)
    if registrar_mig and resumen.get("json"):
        resumen = registrar_en_mig(carpeta_datos, corrida=corrida, registrador=registrador)
    return resumen


def _leer_y_validar(carpeta_datos, carpetas, salida, modelo, api_key, forzar=False, hilos=4, corrida=None, cliente=None,
                    analizar_fn=None):
    from .contabilidad import asiento_sugerido, cargar_suplidores, detectar_empresa, empresa_emisora
    from .exportar import exportar_excel
    from .validaciones import solo_digitos, validar
    from pathlib import Path

    corrida = corrida or Corrida()
    ajustes = leer_ajustes(carpeta_datos)
    local = ajustes["lector"] == "local"
    analizar_fn = analizar_fn or functools.partial(
        analizar, lector=ajustes["lector"], contexto=contexto_empresas(ajustes["empresas"]),
        propios={solo_digitos(e["rnc"]): e["nombre"] for e in ajustes["empresas"] if solo_digitos(e.get("rnc"))})
    if local:
        hilos = 1                                       # el OCR ya usa todos los núcleos: de una en una
    ruta_hist = os.path.join(carpeta_datos, "historial.json")
    historial = _leer_json(ruta_hist, {})

    if not carpetas:
        raise ErrorFacturas("Elige al menos una carpeta de facturas")
    archivos, bajando, faltan = listar_documentos(carpetas)
    for c in faltan:
        corrida._anotar("No existe la carpeta: %s" % c)
    if bajando:
        corrida._anotar("%d archivo(s) se están descargando: se analizarán la próxima vez" % bajando)
    pendientes, repetidos = [], 0
    for ruta in archivos:
        h = huella(ruta)
        if h in historial and not forzar:
            repetidos += 1
        else:
            pendientes.append((ruta, h))
    if repetidos:
        corrida._anotar("%d documento(s) ya analizados antes (no se vuelven a pagar)" % repetidos)
    if not pendientes:
        resumen = {"cuando": _ahora(), "conteo": {}, "filas": [], "excel": None, "mensaje": "No hay facturas nuevas"}
        corrida._anotar(resumen["mensaje"], resumen["mensaje"])
        return resumen
    if not api_key and not local:
        raise ErrorFacturas("Falta la clave de Claude: escríbela arriba y pulsa «Guardar clave» (o elige leer en esta PC, sin IA)")

    with corrida.cerrojo:
        corrida.total = len(pendientes)
    corrida._anotar("Leyendo %d documento(s) %s…" % (len(pendientes), "en esta PC, sin IA" if local else "con " + modelo), "Leyendo…")
    if cliente is None and not local:
        cliente = crear_cliente(api_key)

    def tarea(ruta, h):
        base = {"archivo": os.path.basename(ruta), "ruta": ruta, "huella": h}
        if corrida.parar.is_set():
            return dict(base, estado="DETENIDO", error="Detenido")
        try:
            return dict(base, doc=analizar_fn(cliente, Path(ruta), modelo))
        except Exception as e:  # noqa: BLE001  (archivo dañado, API caída…: se sigue con los demás)
            return dict(base, estado="ERROR", error=_texto_error(e))

    resultados = []
    with ThreadPoolExecutor(max_workers=max(1, int(hilos))) as pool:
        futuros = [pool.submit(tarea, r, h) for r, h in pendientes]
        for f in as_completed(futuros):
            r = f.result()
            resultados.append(r)
            with corrida.cerrojo:
                corrida.hechos += 1
                corrida.mensaje = "Leídas %d de %d" % (corrida.hechos, corrida.total)
            if "doc" not in r and r.get("estado") != "DETENIDO":
                corrida._anotar("✗ %s: %s" % (r["archivo"], r["error"]))

    # validar, duplicados, asiento
    suplidores = cargar_suplidores(Path(ruta_suplidores(carpeta_datos)))
    resultados.sort(key=lambda r: r["archivo"].lower())
    # las de antes, menos las que se están volviendo a leer (si no, al «volver a analizar» cada una sería duplicada de sí misma)
    releidas = {h for _ruta, h in pendientes}
    vistos = {(v.get("rnc"), v.get("ncf")): v["archivo"] for h, v in historial.items() if v.get("ncf") and h not in releidas}
    for r in resultados:
        d = r.get("doc")
        if d is None:
            continue
        v = validar(d)
        r["validacion"] = v
        r["rnc"] = solo_digitos(d.suplidor_rnc)
        r["suplidor"] = suplidores.get(r["rnc"])
        r["empresa"] = detectar_empresa(d, ajustes["empresas"])
        r["estado"] = v.estado if d.es_factura else "NO ES FACTURA"
        emisora = empresa_emisora(d, ajustes["empresas"]) if d.es_factura else ""
        if emisora:                                     # la emitimos NOSOTROS: es una venta, no un gasto
            r["estado"] = "VENTA PROPIA"
            v.errores.insert(0, "La emitió %s: es una venta nuestra, no un gasto. No va a Cuentas por pagar." % emisora)
        elif d.es_factura:
            if r["suplidor"] is None and r["rnc"]:
                v.alertas.append("Suplidor no está en el catálogo de Bot Web (solo afecta al Excel: en MIG se busca por RNC)")
            if ajustes["empresas"] and not r["empresa"]:
                v.alertas.append("No se identificó a qué empresa va dirigida la factura")
            clave = (r["rnc"], v.ncf.ncf if v.ncf else "")
            if clave[1] and clave in vistos:
                r["estado"] = "DUPLICADA"
                v.errores.insert(0, "Duplicada: mismo RNC y NCF que %s" % vistos[clave])
            elif clave[1]:
                vistos[clave] = r["archivo"]
            r["asiento"] = asiento_sugerido(d, v, r["suplidor"], ajustes["cuentas"])
        corrida._anotar("%s %s: %s" % ({"OK": "✓", "NO ES FACTURA": "–"}.get(r["estado"], "!"), r["archivo"], r["estado"]))

    marca = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    os.makedirs(salida, exist_ok=True)
    ruta_xlsx = os.path.join(salida, "facturas_%s.xlsx" % marca)
    exportar_excel(resultados, Path(ruta_xlsx))
    ruta_json = os.path.join(salida, "facturas_%s.json" % marca)
    with open(ruta_json, "w", encoding="utf-8") as f:
        json.dump([{"archivo": r["archivo"], "ruta": r["ruta"], "estado": r["estado"], "empresa": r.get("empresa"),
                    "error": r.get("error"), "datos": r["doc"].model_dump() if r.get("doc") else None,
                    "errores": r["validacion"].errores if r.get("validacion") else [],
                    "alertas": r["validacion"].alertas if r.get("validacion") else []} for r in resultados],
                  f, ensure_ascii=False, indent=2)

    for r in resultados:
        if r.get("doc"):  # los que fallaron (API caída, detenidos) se reintentan la próxima vez
            historial[r["huella"]] = {"archivo": r["archivo"], "fecha": marca, "rnc": r.get("rnc"),
                                      "ncf": r["validacion"].ncf.ncf if r["validacion"].ncf else None}
    _escribir_json(ruta_hist, historial)

    conteo = {}
    for r in resultados:
        conteo[r["estado"]] = conteo.get(r["estado"], 0) + 1
    resumen = {
        "cuando": _ahora(), "conteo": conteo, "excel": ruta_xlsx, "json": ruta_json, "carpeta": salida,
        "mensaje": ", ".join("%s: %d" % (k, n) for k, n in sorted(conteo.items())),
        "filas": [_fila(r) for r in resultados],
    }
    _escribir_json(os.path.join(carpeta_datos, "ultimo.json"), resumen)
    corrida._anotar("Listo. " + resumen["mensaje"], "Listo: " + resumen["mensaje"])
    return resumen


# ------------------------------------------------------------------ registrar en MIG lo ya leído
def falta_pywinauto():
    return not _hay("pywinauto")


def imprimir_para(ajustes, empresa):
    """¿Imprimir el comprobante de esta factura al salvar en MIG?  Según su empresa («código - nombre»), si tiene ajuste propio."""
    por_empresa = ajustes.get("imprimir_empresas") or {}
    for e in ajustes.get("empresas") or []:
        clave = e.get("codigo") or e.get("nombre")
        if empresa and empresa == "%s - %s" % (e.get("codigo"), e.get("nombre")) and clave in por_empresa:
            return bool(por_empresa[clave])
    return bool(ajustes["mig"].get("imprimir"))


def acceso_mig(ajustes):
    """Usuario, contraseña y programa para que el bot entre solo a MIG, o None si no está puesto (o falta algo)."""
    from . import clave as mod_clave
    e = ajustes.get("mig_entrar") or {}
    if not e.get("activo") or not e.get("usuario"):
        return None
    contrasena = mod_clave.obtener_mig()
    if not contrasena:
        return None
    return {"usuario": e["usuario"], "clave": contrasena, "programa": e.get("programa") or ""}


def registrar_en_mig(carpeta_datos, corrida=None, registrador=None):
    """Registra en MIG las facturas del último análisis que salieron OK (y REVISAR si el ajuste lo dice).

    - Nunca dos veces la misma factura (RNC + NCF, en datos/facturas/mig_registradas.json).
    - «Solo llenar» deja UNA factura llenada en la pantalla para revisarla y salvarla a mano, y para.
    - El resultado de cada una queda en la fila del último análisis («mig»)."""
    from . import mig as mod_mig
    from .esquema import DocumentoFiscal
    from .validaciones import solo_digitos, validar

    corrida = corrida or Corrida()
    ajustes = leer_ajustes(carpeta_datos)
    op = ajustes["mig"]
    ultimo = leer_ultimo(carpeta_datos)
    if not ultimo or not ultimo.get("json") or not os.path.isfile(ultimo["json"]):
        raise ErrorFacturas("Primero analiza las facturas")
    with open(ultimo["json"], encoding="utf-8") as f:
        leidas = json.load(f)
    ruta_reg = os.path.join(carpeta_datos, "mig_registradas.json")
    registradas = _leer_json(ruta_reg, {})
    estados = {"OK", "REVISAR"} if op.get("incluir_revisar") else {"OK"}
    pendientes = []
    for x in leidas:
        if x.get("estado") not in estados or not x.get("datos"):
            continue
        doc = DocumentoFiscal(**x["datos"])
        val = validar(doc)
        clave = "%s|%s" % (solo_digitos(doc.suplidor_rnc), val.ncf.ncf if val.ncf else "")
        pendientes.append((x, doc, val, clave))
    filas = {f["archivo"]: f for f in ultimo.get("filas") or []}
    a_registrar = [p for p in pendientes if p[3] not in registradas]
    for x, _d, _v, clave in pendientes:
        if clave in registradas:
            filas.get(x["archivo"], {})["mig"] = {"estado": "registrada", "motivo": "Ya se registró el %s" % registradas[clave]["fecha"]}
    if not a_registrar:
        corrida._anotar("No hay facturas nuevas para registrar en MIG", "Nada que registrar en MIG")
        _escribir_json(os.path.join(carpeta_datos, "ultimo.json"), ultimo)
        return ultimo
    with corrida.cerrojo:
        corrida.hechos, corrida.total = 0, len(a_registrar)
    salvar = op.get("salvar", True)
    corrida._anotar("Registrando %d factura(s) en MIG%s…" % (len(a_registrar), "" if salvar else " (solo llenar)"), "Registrando en MIG…")
    reg = registrador or mod_mig.RegistradorMIG(imprimir=op.get("imprimir", False), salvar=salvar)
    reg.acceso = acceso_mig(ajustes)                              # None = hay que entrar a MIG a mano
    reg.programa = (ajustes.get("mig_entrar") or {}).get("programa") or ""   # vacío = su acceso directo del Escritorio
    conteo = {}
    for x, doc, val, clave in a_registrar:
        if corrida.parar.is_set():
            corrida._anotar("Detenido")
            break
        reg.imprimir = imprimir_para(ajustes, x.get("empresa"))
        reg.empresa, reg.empresas = x.get("empresa") or None, ajustes.get("empresas") or []   # MIG tiene que estar en esa
        r = reg.registrar(x["archivo"], doc, val)
        filas.get(x["archivo"], {})["mig"] = {"estado": r.estado, "motivo": r.motivo, "pasos": list(r.pasos),
                                              "paso": r.paso}
        conteo[r.estado] = conteo.get(r.estado, 0) + 1
        icono = {"registrada": "✓", "llenada": "✎", "omitida": "–"}.get(r.estado, "✗")
        corrida._anotar("%s MIG %s: %s — %s" % (icono, x["archivo"], r.estado, r.motivo))
        if r.estado == "error":                                    # lo que hizo, paso a paso, hasta donde falló
            for p in r.pasos:
                corrida._anotar("      " + p)
        if r.estado == "registrada":
            registradas[clave] = {"archivo": x["archivo"], "fecha": _ahora()}
            _escribir_json(ruta_reg, registradas)                  # en cada una: si se corta, no se repite
        with corrida.cerrojo:
            corrida.hechos += 1
            corrida.mensaje = "En MIG: %d de %d" % (corrida.hechos, corrida.total)
        if r.estado == "llenada":                                  # solo llenar: una y a revisar
            corrida._anotar("Quedó llenada en MIG: revísala y pulsa SALVAR; luego vuelve a pulsar «Registrar en MIG»")
            break
    ultimo["mig"] = {"cuando": _ahora(), "conteo": conteo}
    ultimo["mensaje"] = (ultimo.get("mensaje") or "") + " · MIG: " + ", ".join("%s %d" % (k, n) for k, n in sorted(conteo.items()))
    _escribir_json(os.path.join(carpeta_datos, "ultimo.json"), ultimo)
    corrida._anotar("MIG listo: " + ", ".join("%s %d" % (k, n) for k, n in sorted(conteo.items())),
                    "Listo: " + ultimo["mensaje"])
    return ultimo


def _fila(r):
    d, v = r.get("doc"), r.get("validacion")
    return {"archivo": r["archivo"], "ruta": r["ruta"], "estado": r["estado"],
            "suplidor": (d.suplidor_nombre_comercial or d.suplidor_razon_social or "") if d else "",
            "ncf": (v.ncf.ncf if v and v.ncf else (d.ncf if d else "")) or "",
            "fecha": (d.fecha_factura if d else "") or "", "total": d.total if d else None,
            "moneda": d.moneda if d else "", "empresa": r.get("empresa") or "",
            "detalle": r.get("error") or (" | ".join((v.errores + v.alertas)[:3]) if v else "")
            or (d.motivo_clasificacion if d and not d.es_factura else "")}


def _texto_error(e):
    try:
        import anthropic
        if isinstance(e, anthropic.AuthenticationError):
            return "Claude rechazó la clave"
        if isinstance(e, anthropic.RateLimitError):
            return "Demasiadas peticiones a la vez (límite de la API): vuelve a intentarlo en un rato"
        if isinstance(e, anthropic.APIStatusError):
            return "API %s: %s" % (e.status_code, e.message)
        if isinstance(e, anthropic.APIConnectionError):
            return "Sin conexión con la API de Claude"
    except ImportError:
        pass
    return str(e) or type(e).__name__


def _ahora():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def leer_ultimo(carpeta_datos):
    return _leer_json(os.path.join(carpeta_datos, "ultimo.json"), None)

