"""Crea el paquete para compartir Bot Web: «paquete/Bot Web para compartir.zip».

Solo lleva lo GUARDADO en git (`git archive HEAD`): nunca los datos de este equipo (datos/, perfiles/, registros/,
descargas/ no están en git) ni las pruebas.  Dentro del .zip:

    Bot Web/
        Instalar Bot Web.cmd      ← doble clic en la otra PC
        Desinstalar Bot Web.cmd
        LEEME.txt
        programa/                 ← el código del bot (con actualizacion.json: la versión que lleva)

v4.1: si hay una conexión con InvScan (`invscan_conexion.json` junto a bot.py o en esta carpeta `instalador/`), el
paquete la lleva en `programa/` (NO está en git: lleva el token).  Así la otra PC queda mandando sola a InvScan.  Ponerla
en `instalador/` sirve para que ESTA computadora no empiece a mandar (Bot Web solo lee la de junto a bot.py).

v4.4: además crea «paquete/Bot Web Facturas - para enviar.zip», el paquete completo para probar Facturas en otra PC:

    LEEME PRIMERO.txt
    0 - Borrar todo antes de instalar/        ← «Borrar todo (Bot Web y las pruebas).cmd» + el desinstalador
    1 - Bot Web con Facturas.zip              ← el mismo .zip de arriba
    2 - MIG de prueba (para probar sin MIG).zip   ← simulador de MIG (se compila solo la primera vez) y 30 facturas inventadas
    3 - Inspeccionar MIG (en la PC que tiene MIG)/

Uso: doble clic en «Crear paquete para compartir.cmd» (o `python instalador/crear_paquete.py`).
"""

import io
import json
import os
import subprocess
import sys
import zipfile

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SALIDA = os.path.join(RAIZ, "paquete", "Bot Web para compartir.zip")
SUELTOS = ("Instalar Bot Web.cmd", "Desinstalar Bot Web.cmd", "LEEME.txt")
NO_LLEVAR = ("tests/", "datos/", "perfiles/", "registros/", "descargas/", "paquete/")
CONEXION_INVSCAN = "invscan_conexion.json"          # v4.1 (no está en git: lleva el token)
SALIDA_ENVIAR = os.path.join(RAIZ, "paquete", "Bot Web Facturas - para enviar.zip")     # v4.4
KIT_MIG = "instalador/MIG de prueba/"
ENVIAR = (                                          # v4.4: (dentro del .zip, de git)
    ("LEEME PRIMERO.txt", "instalador/LEEME PRIMERO (paquete con Facturas).txt"),
    ("0 - Borrar todo antes de instalar/Borrar todo (Bot Web y las pruebas).cmd", "instalador/Borrar todo (Bot Web y las pruebas).cmd"),
    ("0 - Borrar todo antes de instalar/Desinstalar Bot Web.cmd", "instalador/Desinstalar Bot Web.cmd"),
    ("3 - Inspeccionar MIG (en la PC que tiene MIG)/Inspeccionar MIG.cmd", "instalador/Inspeccionar MIG.cmd"),
    ("3 - Inspeccionar MIG (en la PC que tiene MIG)/LEEME - Inspeccionar MIG.txt", "instalador/LEEME - Inspeccionar MIG.txt"),
)


def conexion_invscan():
    """v4.1: (ruta, bytes) de la conexión con InvScan que debe llevar el paquete, o (None, None).  Se busca junto a
    bot.py y en `instalador/` (la de `instalador/` gana: es la que se prepara a propósito para la otra PC)."""
    for ruta in (os.path.join(RAIZ, "instalador", CONEXION_INVSCAN), os.path.join(RAIZ, CONEXION_INVSCAN)):
        if os.path.isfile(ruta):
            with open(ruta, "rb") as f:
                datos = f.read()
            try:
                d = json.loads(datos.decode("utf-8-sig"))
            except ValueError:
                sys.exit("«%s» no es un JSON válido: corrígelo o quítalo y vuelve a crear el paquete." % ruta)
            if not isinstance(d, dict) or not d.get("url") or not d.get("token"):
                sys.exit("A «%s» le falta la dirección (url) o el token." % ruta)
            return ruta, datos
    return None, None


def archivos_de_git(todo=False):
    """{ruta: bytes} de lo guardado en git (HEAD), sin pruebas ni datos (`todo`: también el kit «MIG de prueba», que
    no va dentro del programa)."""
    zip_git = subprocess.run(["git", "archive", "--format=zip", "HEAD"], cwd=RAIZ, capture_output=True, check=True).stdout
    res = {}
    with zipfile.ZipFile(io.BytesIO(zip_git)) as z:
        for info in z.infolist():
            if info.is_dir() or info.filename.startswith(NO_LLEVAR) or "__pycache__/" in info.filename:
                continue
            if info.filename.startswith("flujos/") and info.filename.endswith(".json"):
                continue
            if info.filename.startswith(KIT_MIG) and not todo:
                continue
            res[info.filename] = z.read(info)
    return res


def _zip_en_memoria(archivos):
    """{ruta dentro del .zip: bytes} → bytes de un .zip."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for ruta, datos in sorted(archivos.items()):
            z.writestr(ruta, datos)
    return buf.getvalue()


def crear_para_enviar(zip_programa, git=None):
    """v4.4: «Bot Web Facturas - para enviar.zip» (ver arriba).  `zip_programa`: los bytes de «Bot Web para compartir.zip»."""
    git = git if git is not None else archivos_de_git(todo=True)
    kit = {"MIG de prueba/" + r[len(KIT_MIG):]: d for r, d in git.items() if r.startswith(KIT_MIG)}
    if not kit:
        sys.exit("Falta «%s» en git: guarda los cambios (commit) y vuelve a crear el paquete." % KIT_MIG)
    contenido = {"1 - Bot Web con Facturas.zip": zip_programa, "2 - MIG de prueba (para probar sin MIG).zip": _zip_en_memoria(kit)}
    for dentro, de in ENVIAR:
        if de not in git:
            sys.exit("Falta «%s» en git: guarda los cambios (commit) y vuelve a crear el paquete." % de)
        contenido[dentro] = git[de]
    with zipfile.ZipFile(SALIDA_ENVIAR, "w", zipfile.ZIP_STORED) as z:     # dentro ya van .zip: no se recomprime
        for ruta, datos in sorted(contenido.items()):
            z.writestr(ruta, datos)
    return SALIDA_ENVIAR


def version_de_git():
    """v3.9: «actualizacion.json» del paquete (la versión que lleva: el commit HEAD y su fecha), para que el bot instalado
    sepa si en GitHub hay una más nueva.  None si git no la da."""
    r = subprocess.run(["git", "show", "-s", "--format=%H%n%cI%n%s", "HEAD"], cwd=RAIZ, capture_output=True, text=True,
                       encoding="utf-8", errors="replace")
    lineas = (r.stdout or "").splitlines()
    if r.returncode != 0 or len(lineas) < 2 or len(lineas[0].strip()) != 40:
        return None
    datos = {"sha": lineas[0].strip().lower(), "fecha": lineas[1].strip(), "mensaje": (lineas[2] if len(lineas) > 2 else "")[:200],
             "rama": "New-tool", "origen": "paquete"}
    return json.dumps(datos, ensure_ascii=False, indent=1).encode("utf-8")


def crear():
    sucio = subprocess.run(["git", "status", "--porcelain"], cwd=RAIZ, capture_output=True, text=True).stdout.strip()
    if sucio:
        print("Aviso: hay cambios sin guardar en git; el paquete lleva lo último GUARDADO (git), no esos cambios.")
    git = archivos_de_git(todo=True)
    archivos = {r: d for r, d in git.items() if not r.startswith(KIT_MIG)}
    version = version_de_git()
    if version is not None:
        archivos["actualizacion.json"] = version
    ruta_inv, conexion = conexion_invscan()
    if conexion is not None:
        archivos[CONEXION_INVSCAN] = conexion
    for n in SUELTOS:
        if "instalador/" + n not in archivos:
            sys.exit("Falta «instalador/%s» en git: guarda los cambios (commit) y vuelve a crear el paquete." % n)
    os.makedirs(os.path.dirname(SALIDA), exist_ok=True)
    with zipfile.ZipFile(SALIDA, "w", zipfile.ZIP_DEFLATED) as z:
        for n in SUELTOS:
            z.writestr("Bot Web/" + n, archivos["instalador/" + n])
        for ruta, datos in sorted(archivos.items()):
            z.writestr("Bot Web/programa/" + ruta, datos)
    mb = os.path.getsize(SALIDA) / 1024 / 1024
    print("Paquete creado: %s (%.1f MB, %d archivos del programa)." % (SALIDA, mb, len(archivos)))
    if conexion is not None:
        print("Lleva la conexión con InvScan (%s, de %s): la PC donde se instale mandará sola a InvScan lo que bajen "
              "los reportes marcados. Pásalo SOLO a esa PC (lleva el token)." % (CONEXION_INVSCAN, ruta_inv))
    else:
        print("No lleva conexión con InvScan (no hay %s): la otra PC no mandará nada a InvScan." % CONEXION_INVSCAN)
    print("Compártelo; en la otra PC: descomprimir y doble clic en «Instalar Bot Web.cmd».")
    with open(SALIDA, "rb") as f:
        enviar = crear_para_enviar(f.read(), git)
    print("Paquete completo para probar Facturas: %s (%.1f MB: borrar todo, el programa, el MIG de prueba y la "
          "inspección de MIG; empezar por «LEEME PRIMERO.txt»)." % (enviar, os.path.getsize(enviar) / 1024 / 1024))
    return SALIDA


if __name__ == "__main__":
    crear()
