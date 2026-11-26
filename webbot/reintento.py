"""Reintentar solo lo que faltó (v4.2).

Cuando una ejecución no termina bien, el ejecutor apunta QUÉ quedó sin hacer (`ResultadoEjecucion.reintento`):

    [{"periodo": ["2026-10-01", "2026-10-31"] | None,     # el mes / quincena / día de ese pase (None = sin repetir)
      "modo": "meses" | "quincenas" | "dias" | None,
      "paso": 6 | None,                                    # índice del «Elegir opción» con «todas» / «las que marque»
      "lista": "Localidad",
      "opciones": ["A", "B"] | None}]                      # las opciones que fallaron o a las que no se llegó
                                                           # (None = ese pase entero)

- Una opción de «para cada opción» que falla, o las que quedaban cuando se paró (botón «Detener», ventana del navegador
  cerrada, el programa se cayó…), van en `opciones`.  Si dentro de una opción falló una lista interior (cada sucursal ×
  cada tabla), se repite esa opción entera.
- Un mes (o quincena, o día) que falló antes de llegar a la lista, o al que no se llegó, se repite entero.

`flujos(flujo, plan)` convierte el plan en las ejecuciones que hay que hacer: una copia del reporte (el guardado no
cambia) con la lista puesta en «las que marque» con esas opciones y el periodo fijado (el «mes anterior» de una tarea
programada se queda en ESE mes aunque el reintento sea otro día).

`es_reintentable(res)` dice si tiene sentido volver a intentarlo SOLO (tareas programadas): no cuando el usuario lo paró
ni cuando falta o se rechazó una contraseña (se volvería a rechazar y se podría bloquear la cuenta).

No importa playwright.
"""

import datetime
import json
import re

MAX_OPCIONES_TEXTO = 3

# Fallos que no se arreglan solos: volver a intentarlo no sirve (y con contraseñas podría bloquear la cuenta)
_RX_NO_REINTENTABLE = re.compile(
    r"contraseña|Faltan datos para iniciar sesión|Inicio de sesión en .* cancelado|El flujo tiene errores|"
    r"Faltan variables|dato obligatorio|Son los mismos datos|Ya se intentó iniciar sesión|rechaz|visor de PDF|"
    r"No se pudo abrir el flujo", re.IGNORECASE)


class ErrorReintento(ValueError):
    """No se puede reintentar (el reporte cambió desde entonces, no queda nada…)."""


def construir(pases, estados, restantes, modo):
    """El plan a partir de lo que vio el ejecutor.

    `pases`: [(desde, hasta) | None] en orden; `estados`: {índice del pase: True (bien) / False (falló)} (sin entrada =
    no se llegó); `restantes`: {índice: {paso, lista, opciones}} de la lista «para cada opción» de fuera; `modo`: el de
    «Repetir…» («meses», «quincenas», «dias») o None."""
    plan = []
    for i, periodo in enumerate(pases or [None]):
        estado = estados.get(i)
        quedan = restantes.get(i) or {}
        opciones = [t for t in (quedan.get("opciones") or []) if t]
        if estado is True and not opciones:
            continue
        e = {"periodo": [periodo[0].isoformat(), periodo[1].isoformat()] if periodo else None,
             "modo": modo if periodo else None, "paso": None, "lista": "", "opciones": None}
        if opciones:
            e.update(paso=int(quedan["paso"]), lista=quedan.get("lista") or "", opciones=list(opciones))
        plan.append(e)
    return plan


def a_texto(plan):
    return json.dumps(plan or [], ensure_ascii=False) if plan else ""


def de_texto(texto):
    """El plan guardado en la base de datos ([] si no hay o está dañado)."""
    if not texto:
        return []
    try:
        plan = json.loads(texto)
    except (TypeError, ValueError):
        return []
    if not isinstance(plan, list):
        return []
    return [e for e in plan if isinstance(e, dict)]


def cuantos(plan):
    """Cuántas cosas faltan: cada opción cuenta una; un pase entero, uno."""
    return sum(len(e.get("opciones") or []) or 1 for e in plan or [])


def _fecha(texto):
    return datetime.date.fromisoformat(texto)


def _periodo_de(e):
    p = e.get("periodo")
    if not p:
        return None
    return _fecha(p[0]), _fecha(p[1])


def describir(plan):
    """«3 opciones de «Localidad» (octubre 2026)», «octubre 2026 y noviembre 2026», «el reporte entero»…"""
    from .flujo import describir_periodo
    if not plan:
        return ""
    trozos = []
    for e in plan:
        periodo = _periodo_de(e)
        cuando = describir_periodo(*periodo) if periodo else ""
        ops = e.get("opciones") or []
        if ops:
            nombres = ", ".join("«%s»" % t[:40] for t in ops[:MAX_OPCIONES_TEXTO]) + (" …" if len(ops) > MAX_OPCIONES_TEXTO
                                                                                       else "")
            txt = "%s de «%s»: %s" % ("1 opción" if len(ops) == 1 else "%d opciones" % len(ops),
                                      e.get("lista") or "la lista", nombres)
            trozos.append("%s (%s)" % (txt, cuando) if cuando else txt)
        else:
            trozos.append(cuando or "el reporte entero")
    if len(trozos) == 1:
        return trozos[0]
    return "; ".join(trozos[:-1]) + " y " + trozos[-1]


def flujos(flujo, plan):
    """Las ejecuciones que hay que hacer para reintentar: [{flujo, dias, texto}].  Cada `flujo` es una COPIA (el reporte
    guardado no cambia); `dias` = [fecha] para «Repetir por días» (el ejecutor la recibe aparte) o None."""
    if not plan:
        raise ErrorReintento("No queda nada por reintentar")
    res = []
    for e in plan:
        f = flujo.copia()
        dias = None
        periodo = _periodo_de(e)
        if periodo is not None:
            if e.get("modo") in ("meses", "quincenas"):
                conf = dict(f.opciones.get("repetir_dias") or {})
                conf.update(modo=e["modo"], rango="fijo", desde=periodo[0].isoformat(), hasta=periodo[1].isoformat())
                if e["modo"] == "quincenas":
                    conf["mitades"] = "ambas"          # (las fechas ya dicen qué quincena es)
                f.opciones["repetir_dias"] = conf
            else:
                dias = [periodo[0]]
        ops = e.get("opciones") or []
        if ops:
            k = e.get("paso")
            if not isinstance(k, int) or not (0 <= k < len(f.pasos)) or f.pasos[k].tipo != "elegir_opcion":
                raise ErrorReintento("El reporte ha cambiado desde esa ejecución: ejecútalo entero")
            p = f.pasos[k]
            p.estrategia, p.valor, p.valores, p.desactivado = "marcadas", "", list(ops), False
        res.append({"flujo": f, "dias": dias, "texto": describir([e])})
    return res


def es_reintentable(res):
    """¿Vale la pena volver a intentarlo solo (tareas programadas)?  No si salió bien, si lo paró el usuario (botón
    «Detener» o cerrando la ventana) ni si el fallo es de contraseñas o del propio reporte."""
    if res is None or getattr(res, "ok", False) or getattr(res, "detenido", False):
        return False
    if not getattr(res, "reintento", None):
        return False
    return not _RX_NO_REINTENTABLE.search(getattr(res, "error", "") or "")
