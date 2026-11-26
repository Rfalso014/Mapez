"""Páginas conocidas (v4.3): lo que el bot ya sabe de ciertos portales, sin tener que mapearlos.

El portal de pagos con la consulta «Comprobante Fiscal» tiene arriba una lista «Localidad» (un comercio por línea).  Al
GRABAR el reporte casi nunca se toca esa lista (la página ya trae una localidad elegida), así que el reporte grabado no
tiene el paso de la lista y en «📅 Programar…» no salía «Todas las opciones de «Localidad»».  Mapear la página para
traerla no siempre la detectaba bien.

Ahora, cuando un reporte de ese portal llega a la consulta (escribe «Fecha Desde» / «Fecha Hasta» o pulsa
«PDF» / «Excel»), se le añade solo el paso «Elegir … en «Localidad»», justo antes de las fechas:

- sin opción elegida (el paso se salta: la página deja la que trae, como al grabar), o la localidad que se eligió al
  grabar, si se grabaron los clics en la lista (esos clics se desactivan: ya los hace el paso nuevo);
- así «Programar…» enseña la casilla «Todas las opciones de «Localidad»» y se pueden bajar todas sin mapear.

Se hace al guardar un reporte (grabado, mapeado, importado o editado) y, una vez, con los reportes que ya estaban
guardados al actualizar (con copia en «Versiones anteriores del reporte»).

El portal se reconoce por la HUELLA (sha256) de su dirección, no por la dirección escrita: este repositorio es público
y no lleva nombres de portales ni de empresas.  No importa playwright.
"""

import hashlib
import re

from . import plantillas
from .flujo import Paso, host_de, texto_de_opcion

# sha256 de la dirección (host) del portal de pagos.  Las pruebas añaden la de 127.0.0.1 (su página de imitación).
HUELLAS_PORTAL_PAGOS = {"161e75802f24f3d97e2bd8fa1e4a3eb15131eda35f0342593a49621aa27ddfa2"}

SELECTOR_LISTA = "#LocationIdlabel"
NOMBRE_LISTA = "Localidad"
# los pasos de la consulta ante los que va la lista (las fechas, o los botones si no hay fechas)
_SELECTORES_CONSULTA = ("#DateFrom", "#DateTo", "#PDFButton", "#ExcelButton", "#SubmitButton")
# clics grabados DENTRO de la lista de localidades (abrirla, buscar, elegir una)
_RX_DE_LA_LISTA = re.compile(r"LocationId|li\.location|\.LocationSelect|\.merchantid", re.IGNORECASE)
NOTA = ("Añadido solo (página conocida): la lista «Localidad». En «📅 Programar…» marca «Todas las opciones de "
        "«Localidad»» para bajar una por una; sin marcar, deja la que trae la página.")


def huella(host):
    return hashlib.sha256((host or "").strip().lower().encode("utf-8")).hexdigest()


def _hosts(flujo):
    urls = [flujo.url] + [p.url for p in flujo.pasos if p.tipo == "abrir_url"]
    return {host_de(u) for u in urls if u}


def es_portal_pagos(flujo):
    """¿Es un reporte del portal de pagos (por la huella de su dirección)?"""
    return any(huella(h) in HUELLAS_PORTAL_PAGOS for h in _hosts(flujo) if h)


def _toca(paso, selectores):
    return any(s in selectores for s in paso.selectores or [])


def _es_de_la_lista(paso):
    return paso.tipo in ("clic", "escribir", "tecla") and any(_RX_DE_LA_LISTA.search(s or "") for s in paso.selectores)


def completar(flujo):
    """Añade (si falta) el paso de la lista «Localidad» a un reporte del portal de pagos.  Cambia `flujo` y devuelve
    el texto del cambio, o «» si no había nada que hacer (otra página, ya la tenía, o el reporte no llega a la
    consulta)."""
    if not es_portal_pagos(flujo):
        return ""
    pasos = flujo.pasos
    if any(p.tipo == "elegir_opcion" and SELECTOR_LISTA in (p.selectores or []) for p in pasos):
        return ""                                   # ya la tiene (mapeada, añadida antes o puesta a mano)
    grabados = [i for i, p in enumerate(pasos) if _es_de_la_lista(p) and not p.desactivado]
    consulta = next((i for i, p in enumerate(pasos) if _toca(p, _SELECTORES_CONSULTA)), None)
    if consulta is None and not grabados:
        return ""                                   # no llega a la consulta: no es el reporte de la lista
    pos = min(grabados + ([consulta] if consulta is not None else []))
    elegida = ""
    for i in grabados:                              # la localidad que se eligió al grabar (la última, si hubo varias)
        p = pasos[i]
        texto = texto_de_opcion(p).strip()
        if p.tipo == "clic" and texto and not _RX_DE_LA_LISTA.search(texto) and \
                not any(s in (SELECTOR_LISTA, "#LocationIdspan") for s in p.selectores):    # (abrir la caja no elige)
            elegida = texto
    ref = pasos[pos]
    nuevo = Paso("elegir_opcion", selectores=[SELECTOR_LISTA], objetivo=NOMBRE_LISTA, filtro=NOMBRE_LISTA,
                 estrategia="fija", valor=plantillas.escapar(elegida) if elegida else "", nota=NOTA)
    nuevo.pagina, nuevo.marco = ref.pagina, list(ref.marco or [])
    for i in grabados:
        pasos[i].desactivado = True
        pasos[i].nota = "Desactivado solo: lo hace el paso «Localidad» (página conocida)."
    pasos.insert(pos, nuevo)
    texto = "se añadió la lista «%s» (paso %d)" % (NOMBRE_LISTA, pos + 1)
    if grabados:
        texto += " y se desactivaron %d clic(s) grabados en ella" % len(grabados)
    return texto


def completar_guardados(almacen):
    """(Una vez por reporte, al arrancar.)  Los reportes guardados del portal de pagos sin la lista la ganan, con copia
    de la versión anterior.  Devuelve los mensajes para el usuario."""
    mensajes = []
    for r in almacen.listar():
        try:
            fl = almacen.cargar_flujo(r["id"])
        except Exception:          # noqa: BLE001 (un reporte dañado no debe parar a los demás)
            continue
        if not es_portal_pagos(fl):
            continue
        cambio = completar(fl)
        if not cambio:
            continue
        try:
            almacen.guardar_version(r["id"], "antes de añadir la lista «%s» (página conocida)" % NOMBRE_LISTA)
            almacen.guardar(fl, r["id"])
        except Exception as e:     # noqa: BLE001
            mensajes.append("No se pudo completar el reporte «%s»: %s" % (r["nombre"], e))
            continue
        mensajes.append("Reporte «%s»: %s. Ya puedes bajar todas las localidades desde «📅 Programar…» (copia de la "
                        "versión anterior en «Versiones anteriores del reporte»)." % (r["nombre"], cambio))
    return mensajes
