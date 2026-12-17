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
"""

import os

from . import clave as mod_clave
from . import motor

_corrida = motor.Corrida()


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
    }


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
