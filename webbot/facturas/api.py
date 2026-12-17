"""/api/facturas/* — la sección «Facturas» de la interfaz.

    GET    facturas                 ajustes, estado de la clave, piezas que faltan, corrida y último resultado
    GET    facturas/estado          solo la corrida (la pantalla lo consulta cada segundo mientras analiza)
    PUT    facturas/ajustes         {carpetas_entrada, carpeta_salida, modelo, cuentas, empresas}
    PUT    facturas/clave           {clave}  → se guarda cifrada; NUNCA se devuelve
    DELETE facturas/clave
    POST   facturas/clave/probar
    PUT    facturas/mig_clave       {clave}  → contraseña de MIG, cifrada; NUNCA se devuelve
    DELETE facturas/mig_clave
    POST   facturas/analizar        {forzar}   (y registra en MIG al terminar si el ajuste mig.auto está puesto)
    POST   facturas/registrar       registra en MIG lo del último análisis que salió OK
    POST   facturas/detener
    POST   facturas/abrir           {que: excel | carpeta | suplidores | documento, ruta}
    PUT    facturas/programa        {activo, hora, dias}  → crea (o quita) la tarea de Windows «BotWeb\\Facturas»

La tarea ejecuta `bot.py --facturas` (`correr_sin_ventana`): lo mismo que el botón «Analizar», sin ventana.
"""

import os

from . import clave as mod_clave
from . import motor

_corrida = motor.Corrida()
TAREA = "Facturas"
_ejecutor = None          # las pruebas ponen uno falso: nunca crean tareas de Windows de verdad


class ErrorFacturasApi(Exception):
    def __init__(self, texto, codigo=400):
        super().__init__(texto)
        self.codigo = codigo


def carpeta_datos(app):
    """`datos/facturas` junto a la base de datos del bot (se conserva al actualizar; en las pruebas es temporal)."""
    return os.path.join(os.path.dirname(os.path.abspath(app.almacen.ruta)), "facturas")


def _base_descargas(app):
    try:
        return app._carpeta_descargas()
    except Exception:  # noqa: BLE001
        return os.path.join(os.path.dirname(carpeta_datos(app)), "..", "descargas")


def carpeta_salida(app, ajustes):
    return motor.resolver_carpeta(ajustes.get("carpeta_salida") or "Facturas analizadas", _base_descargas(app))


def _todo(app):
    cd = carpeta_datos(app)
    a = motor.leer_ajustes(cd)
    return {
        "ajustes": a,
        "salida_defecto": carpeta_salida(app, dict(a, carpeta_salida="")),
        "salida": carpeta_salida(app, a),
        "modelos": [{"id": k, "nombre": v} for k, v in motor.MODELOS.items()],
        "clave": mod_clave.estado(),
        "mig_clave": mod_clave.estado_mig(),
        "faltan_piezas": motor.faltan_piezas(a["lector"]),
        "puede_mig": not motor.falta_pywinauto(),
        "corrida": _corrida.estado(),
        "ultimo": motor.leer_ultimo(cd),
        "tarea": estado_tarea() if a["programa"]["activo"] else None,
    }


# ------------------------------------------------------------------ empezar sola a una hora
def comando_tarea(app):
    """`"…pythonw.exe" "…bot.py" --facturas` (con `--db` si la base de datos no es la de siempre)."""
    from .. import RAIZ, programador
    from ..almacen import ruta_por_defecto
    linea = '"%s" "%s" --facturas' % (programador.ejecutable_python(), os.path.join(RAIZ, "bot.py"))
    ruta = os.path.abspath(app.almacen.ruta)
    if os.path.normcase(ruta) != os.path.normcase(ruta_por_defecto()):
        linea += ' --db "%s"' % ruta
    return linea


def estado_tarea():
    """{existe, proxima}: lo que dice el Programador de tareas de Windows (solo lee)."""
    from .. import programador
    for t in programador.listar_tareas(ejecutor=_ejecutor):
        if t["nombre"] == TAREA:
            return {"existe": True, "proxima": t["proxima"], "estado": t["estado"]}
    return {"existe": False, "proxima": "", "estado": ""}


def poner_tarea(app, programa):
    """Crea o sustituye la tarea (o la quita si no está activo).  La persona lo pidió al pulsar «Guardar horario»."""
    from .. import programador
    try:
        if programa["activo"]:
            prog = {"reglas": [{"tipo": "semanal", "dias": programa["dias"], "horas": [programa["hora"]]}]}
            xml = programador.construir_xml_tarea(prog, comando_tarea(app), nombre=TAREA,
                                                  descripcion="Bot Web: leer las facturas nuevas (y registrarlas en MIG)")
            programador.crear_con_xml(TAREA, xml, confirmado=True, ejecutor=_ejecutor)
        elif estado_tarea()["existe"]:
            programador.borrar(TAREA, confirmado=True, ejecutor=_ejecutor)
    except programador.ErrorProgramador as e:
        raise ErrorFacturasApi("No se pudo programar en Windows: %s" % e)


def correr_sin_ventana(carpeta_datos_, base_descargas, log=print):
    """Lo que hace la tarea programada: leer lo nuevo (y registrar en MIG si está puesto), sin ventana.
    0 = bien, 1 = no se pudo (el motivo va al registro)."""
    a = motor.leer_ajustes(carpeta_datos_)
    faltan = motor.faltan_piezas(a["lector"])
    if faltan:
        log("Faltan piezas para leer facturas (%s): vuelve a abrir «Instalar Bot Web»." % ", ".join(faltan))
        return 1
    if not a["carpetas_entrada"]:
        log("No hay ninguna carpeta de facturas en los ajustes.")
        return 1
    c = motor.Corrida()
    try:
        c.lanzar(carpeta_datos=carpeta_datos_, carpetas=[motor.resolver_carpeta(x, base_descargas) for x in a["carpetas_entrada"]],
                 salida=motor.resolver_carpeta(a["carpeta_salida"] or "Facturas analizadas", base_descargas),
                 modelo=a["modelo"], api_key=mod_clave.obtener(), forzar=False,
                 registrar_mig=bool(a["mig"]["auto"]) and not motor.falta_pywinauto())
    except motor.ErrorFacturas as e:
        log(str(e))
        return 1
    c.hilo.join()
    for linea in c.lineas:
        log(linea)
    return 1 if isinstance(c.resultado, dict) and c.resultado.get("error") else 0


def atender(app, metodo, partes, datos, q):
    try:
        return _atender(app, metodo, partes, datos)
    except motor.ErrorFacturas as e:
        raise ErrorFacturasApi(str(e))


def _atender(app, metodo, partes, datos):
    cd = carpeta_datos(app)
    accion = partes[0] if partes else ""
    if not accion and metodo == "GET":
        return _todo(app)
    if accion == "estado" and metodo == "GET":
        return {"corrida": _corrida.estado(), "ultimo": motor.leer_ultimo(cd) if not _corrida.en_curso else None}
    if accion == "ajustes" and metodo == "PUT":
        motor.guardar_ajustes(cd, datos)
        return _todo(app)
    if accion == "clave":
        sub = partes[1] if len(partes) > 1 else ""
        if metodo == "PUT" and not sub:
            mod_clave.guardar(datos.get("clave"))
            return {"clave": mod_clave.estado()}
        if metodo == "DELETE" and not sub:
            mod_clave.borrar()
            return {"clave": mod_clave.estado()}
        if metodo == "POST" and sub == "probar":
            k = mod_clave.obtener()
            if not k:
                raise ErrorFacturasApi("Primero guarda la clave")
            if "anthropic" in motor.faltan_piezas("claude"):
                raise ErrorFacturasApi("Falta instalar el paquete «anthropic» (vuelve a abrir el instalador de Bot Web)")
            return {"mensaje": motor.probar_clave(k)}
    if accion == "mig_clave" and len(partes) == 1:
        if metodo == "PUT":
            mod_clave.guardar_mig(datos.get("clave"))
            return {"mig_clave": mod_clave.estado_mig()}
        if metodo == "DELETE":
            mod_clave.borrar_mig()
            return {"mig_clave": mod_clave.estado_mig()}
    if accion == "analizar" and metodo == "POST":
        faltan = motor.faltan_piezas(motor.leer_ajustes(cd)["lector"])
        if faltan:
            raise ErrorFacturasApi("Faltan piezas para analizar facturas (%s). Vuelve a abrir el instalador de Bot Web "
                                   "para que las instale." % ", ".join(faltan))
        a = motor.leer_ajustes(cd)
        base = _base_descargas(app)
        carpetas = [motor.resolver_carpeta(c, base) for c in a["carpetas_entrada"]]
        registrar = bool(a["mig"]["auto"]) and not motor.falta_pywinauto()
        _corrida.lanzar(carpeta_datos=cd, carpetas=carpetas, salida=carpeta_salida(app, a), modelo=a["modelo"],
                        api_key=mod_clave.obtener(), forzar=bool(datos.get("forzar")), registrar_mig=registrar)
        return {"corrida": _corrida.estado()}
    if accion == "registrar" and metodo == "POST":
        if motor.falta_pywinauto():
            raise ErrorFacturasApi("Falta la pieza «pywinauto» para manejar MIG: vuelve a abrir el instalador de Bot Web")
        _corrida.lanzar(funcion=motor.registrar_en_mig, carpeta_datos=cd)
        return {"corrida": _corrida.estado()}
    if accion == "programa" and metodo == "PUT":
        a = motor.leer_ajustes(cd)
        nuevo = motor._programa(dict(a["programa"], **(datos or {})))
        if nuevo["activo"] and not a["carpetas_entrada"]:
            raise ErrorFacturasApi("Primero elige la carpeta de las facturas y pulsa «Guardar ajustes»")
        poner_tarea(app, nuevo)                                 # primero Windows: si falla, no se guarda nada
        motor.guardar_ajustes(cd, {"programa": nuevo})
        return _todo(app)
    if accion == "detener" and metodo == "POST":
        _corrida.parar.set()
        return {"corrida": _corrida.estado()}
    if accion == "abrir" and metodo == "POST":
        return _abrir(app, cd, datos)
    raise ErrorFacturasApi("No existe /api/facturas/%s" % "/".join(partes), 404)


def _abrir(app, cd, datos):
    """Solo abre lo que es de este módulo: el Excel/carpeta de resultados, el catálogo o un documento analizado."""
    que = datos.get("que")
    a = motor.leer_ajustes(cd)
    ultimo = motor.leer_ultimo(cd) or {}
    if que == "suplidores":
        app.abrir_en_sistema(motor.ruta_suplidores(cd), carpeta=False)
    elif que == "carpeta":
        salida = carpeta_salida(app, a)
        os.makedirs(salida, exist_ok=True)
        app.abrir_en_sistema(salida, carpeta=True)
    elif que == "excel":
        if not ultimo.get("excel") or not os.path.isfile(ultimo["excel"]):
            raise ErrorFacturasApi("Todavía no hay un Excel de resultados")
        app.abrir_en_sistema(ultimo["excel"], carpeta=False)
    elif que == "documento":
        rutas = {f.get("ruta") for f in ultimo.get("filas") or []}
        ruta = datos.get("ruta")
        if ruta not in rutas or not os.path.isfile(ruta):
            raise ErrorFacturasApi("Ese documento no está en el último análisis")
        app.abrir_en_sistema(ruta, carpeta=False)
    else:
        raise ErrorFacturasApi("¿Qué hay que abrir?")
    return {"ok": True}
