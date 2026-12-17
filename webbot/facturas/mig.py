"""Registrar facturas en MIG 5.0 (Cuentas por pagar → Transacciones → Registro de créditos), como lo hace la contadora.

Sigue los pasos que ella explicó:
  1. Abrir «SCP- Creditos» (si no está abierta: MENU PRINCIPAL → Cuentas por pagar → Transacciones → Registro de Creditos).
  2. El suplidor TIENE que existir en MIG: se busca por RNC con la lupa («SCP Consulta Suplidores» → RNC → ELEGIR) y se
     comprueba que el RNC que carga MIG es el de la factura.  Si no existe, NO se crea: la factura queda sin registrar.
     Tiene que traer su cuenta contable de gasto: si no la tiene, la factura queda sin registrar (la cuenta la pone la
     contadora a mano).
  3. Número de factura (o el NCF si no tiene), tipo de comprobante según la letra del NCF (E = electrónica, B = normal),
     número NCF sin los ceros de la izquierda y fecha.
  4. Retención: MIG pone sola la del suplidor, pero estas facturas no la llevan → «00».  (Si la factura SÍ trae
     retención, no se registra sola: hay que hacerlo a mano.)
  5. Montos; después el ITBIS QUE DICE LA FACTURA (MIG calcula uno solo al salir de los montos y puede no ser el bueno).
  6. Antes de salvar se LEE lo que calculó MIG (subtotal, ITBIS, neto) y se compara con la factura: si no cuadra, se
     cancela y se avisa.
  7. SALVAR → «¿Desea salvar…?» Sí → «¿Desea imprimir…?» (según el ajuste de la empresa de la factura) → comprobar
     que quedó registrada.

Las facturas pagadas AL CONTADO se registran igual, en esta misma pantalla (lo confirmó la contabilidad).

Entrar solo (si está puesto en los ajustes): si MIG está cerrado o en su pantalla de entrada, se abre el programa, se
escriben el usuario y la contraseña (guardada cifrada en Windows: nunca se anota en los pasos ni en los registros) y, si
el login pide la empresa, se elige la de la factura.  Si MIG no deja entrar, NO se vuelve a intentar en esa tanda (para
no bloquear el usuario).

Las pantallas se encuentran por el RÓTULO que se ve (como una persona), no por posiciones: el «mapa» de abajo se puede
cambiar sin tocar el código si el MIG de verdad usa otros textos.  `pywinauto` se importa solo al registrar.
"""

import copy
import os
import re
import time
from dataclasses import dataclass, field
from typing import Dict, List

from .validaciones import mayusculas_sin_acentos

MAPA_DEFECTO = {
    "ventana_creditos": "SCP- Creditos",
    "ventana_modulo": r".*Cuentas por Pagar.*",
    "ventana_menu": "MENU PRINCIPAL",
    # Dónde muestra MIG la empresa abierta (el MENU PRINCIPAL la pone arriba: «03   NOMBRE») y qué palabras dicen
    # que es una empresa de prueba: ahí no se registra nada.
    "ventana_empresa": "MENU PRINCIPAL",
    "empresa_prueba": r"\b(PRUEBAS?|TEST|TESTING)\b",
    # Entrar solo: la pantalla de entrada de MIG (título; tiene que tener un campo de contraseña), los rótulos de sus
    # campos (vale cualquiera de la lista) y cuánto se espera a que aparezca después de abrir el programa.
    "ventana_login": r".*(INGRESO|ACCESO|LOGIN|ENTRADA|INICIO DE SESION|IDENTIFICACION|CONTRASENA|USUARIO).*",
    "login_usuario": ["Usuario", "Nombre de usuario", "Codigo de usuario", "User"],
    "login_clave": ["Contraseña", "Clave", "Password"],
    "login_empresa": ["Empresa", "Compañia", "Compania"],
    "login_entrar": ["Aceptar", "Entrar", "Ingresar", "OK"],
    "espera_programa": 90,
    "boton_modulo": "Cuentas por pagar",
    "menu_creditos": ["Transacciones", "Registro de Creditos"],
    "ventana_consulta": "SCP Consulta Suplidores",
    "consulta_modo_rnc": "RNC",
    "consulta_elegir": "ELEGIR",
    "campos": {
        "cod_suplidor": "Cod. Suplidor", "rnc": "R.N.C", "cuenta": "Cuenta Contable", "numero": "Numero", "tipo_comprobante": "Tipo Comprobante",
        "ncf": "Numero ncf", "fecha": "Fecha Factura", "cod_retencion": "Cod. Retencion",
        "bienes": "MONTO BIENES", "servicios": "MONTO SERVICIOS", "subtotal": "SUB. TOTAL", "descuento": "DESCUENTO",
        "isc": "IMP. SELECTIVO", "propina": "PROPINA", "otros": "OTROS IMPUESTOS", "pct_itbis": "% ITBIS",
        "itbis": "ITBIS", "itbis_retenido": "ITBIS RETENIDO", "neto": "NETO", "concepto": "CONCEPTO",
    },
    "casilla_itbis_costo": "ITBIS LLEVADO AL COSTO",
    "boton_salvar": "SALVAR",
    "boton_cancelar": "CANCELAR",
    "sin_retencion": "00",
    # Texto de la lista «Tipo Comprobante» para cada tipo de NCF
    "tipos_comprobante": {
        "E31": "FACTURA DE CREDITO FISCAL ELECTRONICA", "B01": "FACTURA DE CREDITO FISCAL",
        "E32": "FACTURA DE CONSUMO ELECTRONICA", "B02": "FACTURA DE CONSUMO",
        "E41": "COMPROBANTE DE COMPRAS ELECTRONICO", "B11": "COMPROBANTE DE COMPRAS",
        "E43": "GASTOS MENORES ELECTRONICO", "B13": "GASTOS MENORES",
        "E34": "NOTA DE CREDITO ELECTRONICA", "B04": "NOTA DE CREDITO",
        "E45": "GUBERNAMENTAL ELECTRONICO", "B15": "COMPROBANTE GUBERNAMENTAL",
        "E44": "REGIMENES ESPECIALES ELECTRONICO", "B14": "REGIMENES ESPECIALES",
    },
    # Preguntas de MIG al salvar: qué contestar.  «imprimir» = según el ajuste de imprimir.
    "dialogos": [
        {"contiene": "desea salvar", "responder": "si"},
        {"contiene": "imprimir", "responder": "imprimir"},
    ],
}
TOLERANCIA = 0.05
NAVEGADORES = {"chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe", "iexplore.exe", "msedgewebview2.exe"}


def _norm(t):
    return re.sub(r"\s+", " ", mayusculas_sin_acentos(t)).strip()


def _num(t):
    try:
        return round(float(str(t or "0").replace(",", "").strip() or 0), 2)
    except ValueError:
        return None


def _f2(v):
    return "%.2f" % (v or 0.0)


def _lista(x):
    return list(x) if isinstance(x, (list, tuple)) else [x]


def _nombre_proceso(pid):
    """El .exe de un proceso («chrome.exe»…), o '' si no se puede saber."""
    try:
        import ctypes
        from ctypes import wintypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))                 # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ""
        try:
            buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
            if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                return os.path.basename(buf.value).lower()
        finally:
            k.CloseHandle(h)
    except Exception:  # noqa: BLE001
        pass
    return ""


def _es_contrasena(c):
    try:
        return bool(c.element_info.element.CurrentIsPassword)
    except Exception:  # noqa: BLE001
        return False


def _teclas(texto):
    """Texto para pywinauto.keyboard.send_keys tal cual (sin que + ^ % ~ ( ) { } [ ] sean teclas especiales)."""
    return "".join("{%s}" % ch if ch in "+^%~(){}[]" else ch for ch in texto)


@dataclass
class Resultado:
    archivo: str
    estado: str                    # registrada | llenada (sin salvar) | omitida | error
    motivo: str = ""
    mig: Dict[str, object] = field(default_factory=dict)       # lo que MIG calculó (subtotal, itbis, neto…)
    pasos: List[str] = field(default_factory=list)


class ErrorMIG(Exception):
    """Algo que impide registrar ESTA factura (se cancela y se sigue con la siguiente)."""


# ------------------------------------------------------------------ qué se va a escribir (sin tocar MIG)
def preparar(doc, val, mapa=None, numero_desde="factura"):
    """De la factura extraída a los valores de la pantalla de MIG.  Lanza ErrorMIG si no se debe registrar sola."""
    mapa = mapa or MAPA_DEFECTO
    if not doc.es_factura:
        raise ErrorMIG("No es una factura")
    if val.errores:
        raise ErrorMIG("Tiene errores: " + "; ".join(val.errores))
    if not val.ncf or not val.ncf.valido:
        raise ErrorMIG("NCF no válido")
    if (doc.itbis_retenido or 0) > 0 or (doc.isr_retenido or 0) > 0:
        raise ErrorMIG("La factura trae retenciones: regístrala a mano (el código de retención depende del caso)")
    if doc.moneda != "DOP":
        raise ErrorMIG("Factura en %s: regístrala a mano (tasa de cambio)" % doc.moneda)
    tipo = mapa["tipos_comprobante"].get(val.ncf.prefijo)
    if not tipo:
        raise ErrorMIG("Tipo de comprobante %s sin equivalente en MIG (ajusta el mapa)" % val.ncf.prefijo)
    rnc = re.sub(r"\D", "", doc.suplidor_rnc or "")
    y, m, d = (doc.fecha_factura or "").split("-")
    sub = round(doc.subtotal if doc.subtotal is not None else (doc.monto_bienes or 0) + (doc.monto_servicios or 0) - (doc.descuento or 0), 2)
    bienes, servicios, descuento = doc.monto_bienes, doc.monto_servicios, doc.descuento or 0.0
    if bienes is not None or servicios is not None:
        suma = (bienes or 0.0) + (servicios or 0.0)
        if abs(suma - descuento - sub) <= TOLERANCIA:
            pass                                             # bienes + servicios − descuento = subtotal
        elif abs(suma - sub) <= TOLERANCIA:
            descuento = 0.0                                  # los montos ya venían con el descuento restado
        else:
            bienes, servicios, descuento = None, None, 0.0
    if bienes is None and servicios is None:                 # todo a lo que más hay en las líneas
        n_serv = sum(1 for l in doc.lineas if l.es_servicio)
        if n_serv > len(doc.lineas) - n_serv:
            servicios, bienes = sub, 0.0
        else:
            bienes, servicios = sub, 0.0
    numero = (doc.numero_factura or "").strip() if numero_desde == "factura" else ""
    if not numero:
        numero = val.ncf.ncf
    return {
        "rnc": rnc,
        "numero": numero[:20],
        "tipo_comprobante": tipo,
        "ncf": val.ncf.secuencia.lstrip("0") or "0",          # «los dígitos después de los ceros»
        "ncf_completo": val.ncf.ncf,
        "fecha": "%s/%s/%s" % (d, m, y),
        "bienes": round(bienes or 0.0, 2), "servicios": round(servicios or 0.0, 2), "descuento": round(descuento, 2),
        "isc": round(doc.impuesto_selectivo or 0.0, 2), "propina": round(doc.propina_legal or 0.0, 2),
        "otros": round(doc.otros_impuestos or 0.0, 2),
        "pct_itbis": doc.porcentaje_itbis, "itbis": round(doc.itbis or 0.0, 2),
        "itbis_costo": not val.itbis_deducible,
        "subtotal": sub, "neto": round(doc.total, 2),
        "concepto": (doc.concepto or "")[:200],
    }


# ------------------------------------------------------------------ manejar MIG
class RegistradorMIG:
    """Registra en la ventana de MIG abierta en este equipo.  `salvar=False` = solo llenar (para revisar a mano)."""

    def __init__(self, mapa=None, imprimir=False, salvar=True, espera=10.0, pausa=0.15):
        self.mapa = copy.deepcopy(mapa or MAPA_DEFECTO)
        self.imprimir = imprimir
        self.salvar = salvar
        self.espera = espera
        self.pausa = pausa
        # Las pone el motor antes de cada factura: la empresa de la factura («código - nombre») y las de los ajustes.
        self.empresa = None
        self.empresas = []
        # Lo pone el motor si está puesto «Entrar solo a MIG»: {"usuario", "clave", "programa"}.  None = entrar a mano.
        self.acceso = None
        self._login_fallido = None
        self._ventana = None
        self._cache = None

    # --- ventanas
    def _escritorio(self):
        from pywinauto import Desktop
        return Desktop(backend="uia")

    def _ventanas(self, w, nivel=0):
        """Una ventana y las que cuelgan de ella (MIG abre cada pantalla «dentro» de la anterior: menú → módulo → …)."""
        yield w
        if nivel < 5:
            for h in self._hijas(w):
                yield from self._ventanas(h, nivel + 1)

    def _buscar_ventana(self, titulo, espera=None, regex=False):
        fin = time.time() + (self.espera if espera is None else espera)
        while True:
            for raiz in self._escritorio().windows():
                for w in self._ventanas(raiz):
                    try:
                        t = w.window_text()
                    except Exception:  # noqa: BLE001
                        continue
                    if ((re.fullmatch(titulo, t, re.I) or re.fullmatch(titulo, _norm(t), re.I)) if regex
                            else _norm(t) == _norm(titulo)):
                        return w
            if time.time() >= fin:
                return None
            time.sleep(0.2)

    def _hijas(self, w):
        try:
            return [c for c in w.children() if c.element_info.control_type == "Window"]
        except Exception:  # noqa: BLE001
            return []

    def abrir_creditos(self):
        """La ventana «SCP- Creditos», abriéndola desde el menú si hace falta."""
        w = self._buscar_ventana(self.mapa["ventana_creditos"], espera=0.5)
        if w is None:
            modulo = self._buscar_ventana(self.mapa["ventana_modulo"], espera=0.5, regex=True)
            if modulo is None:
                menu = self._buscar_ventana(self.mapa["ventana_menu"], espera=0.5)
                if menu is None:
                    raise ErrorMIG("MIG no está abierto (o no se ve el MENU PRINCIPAL): ábrelo y entra con tu usuario")
                self._boton(menu, self.mapa["boton_modulo"]).click()
                modulo = self._buscar_ventana(self.mapa["ventana_modulo"], regex=True)
                if modulo is None:
                    raise ErrorMIG("No se abrió Cuentas por pagar")
            ruta = "->".join(self.mapa["menu_creditos"])
            modulo.set_focus()
            modulo.menu_select(ruta)
            w = self._buscar_ventana(self.mapa["ventana_creditos"])
            if w is None:
                raise ErrorMIG("No se abrió la pantalla «%s»" % self.mapa["ventana_creditos"])
        self._ventana, self._cache = w, None
        return w

    # --- controles por rótulo
    def _controles(self, w=None):
        w = w or self._ventana
        if w is self._ventana and self._cache is not None:
            return self._cache
        lista = [c for c in w.descendants() if c.element_info.control_type in ("Edit", "ComboBox", "CheckBox", "Button", "Text", "Document")]
        if w is self._ventana:
            self._cache = lista
        return lista

    def _campo(self, clave, w=None):
        spec = self.mapa["campos"].get(clave, clave)
        tipos = ("Edit", "ComboBox", "Document")
        ctls = self._controles(w)
        if isinstance(spec, dict) and spec.get("id"):
            for c in ctls:
                if c.element_info.automation_id == spec["id"]:
                    return c
            raise ErrorMIG("No encuentro el campo «%s» (id %s)" % (clave, spec["id"]))
        rotulo = _norm(spec["rotulo"] if isinstance(spec, dict) else spec)
        for c in ctls:                                       # 1) el campo que Windows asocia a ese rótulo
            if c.element_info.control_type in tipos and _norm(c.element_info.name) == rotulo:
                return c
        for t in ctls:                                       # 2) el campo justo debajo del rótulo
            if t.element_info.control_type == "Text" and _norm(t.element_info.name) == rotulo:
                rt = t.rectangle()
                debajo = [c for c in ctls if c.element_info.control_type in tipos and 0 <= c.rectangle().top - rt.bottom <= 30
                          and abs(c.rectangle().left - rt.left) <= 40]
                if debajo:
                    return min(debajo, key=lambda c: (c.rectangle().top, abs(c.rectangle().left - rt.left)))
        raise ErrorMIG("No encuentro el campo «%s» en la pantalla" % (spec if isinstance(spec, str) else clave))

    def _boton(self, w, texto):
        for c in self._controles(w) if w is self._ventana else w.descendants(control_type="Button"):
            if c.element_info.control_type == "Button" and _norm(c.element_info.name) == _norm(texto):
                return c
        raise ErrorMIG("No encuentro el botón «%s»" % texto)

    def _lupa_de(self, campo):
        """El botón de búsqueda («...») que está a la derecha de un campo."""
        r = campo.rectangle()
        cand = [c for c in self._controles() if c.element_info.control_type == "Button"
                and abs(c.rectangle().mid_point().y - r.mid_point().y) <= 8 and 0 <= c.rectangle().left - r.right <= 30]
        if not cand:
            raise ErrorMIG("No encuentro la lupa del suplidor")
        return cand[0]

    def _leer(self, clave):
        c = self._campo(clave)
        try:
            return c.get_value() if hasattr(c, "get_value") else c.window_text()
        except Exception:  # noqa: BLE001
            return c.window_text()

    def _escribir(self, clave, texto):
        c = self._campo(clave)
        c.set_focus()
        time.sleep(self.pausa / 3)
        c.set_edit_text(str(texto))
        time.sleep(self.pausa / 3)

    def _elegir_en_lista(self, clave, texto):
        """Elige una opción EXACTA de una lista desplegable (las de «solo elegir» no se abren por automatización).

        Mensajes estándar de Windows: lee las opciones, elige la que coincide y avisa a la ventana del cambio
        (CBN_SELCHANGE), igual que cuando la elige una persona."""
        from pywinauto.controls.win32_controls import ComboBoxWrapper
        combo = self._campo(clave)
        w32 = ComboBoxWrapper(combo.handle)
        opciones = w32.item_texts()
        idx = next((i for i, o in enumerate(opciones) if _norm(o) == _norm(texto)), None)
        if idx is None:
            raise ErrorMIG("«%s» no está en la lista %s de MIG (opciones: %s)" % (texto, clave, " | ".join(opciones)))
        combo.set_focus()
        w32.select(idx)
        time.sleep(self.pausa)
        if _norm(w32.selected_text()) != _norm(texto):
            raise ErrorMIG("No pude elegir «%s» en %s" % (texto, clave))

    def _salir_de(self, clave):
        """Pasa el foco a otro campo (MIG calcula al salir de un campo)."""
        self._campo(clave).set_focus()
        time.sleep(self.pausa)

    # --- diálogos («¿Desea salvar?», errores…)
    def _dialogos(self, pid=None):
        """Los cuadros de mensaje de MIG que están abiertos (sueltos o colgando de cualquier pantalla de MIG)."""
        res = []
        pid = pid or self._ventana.process_id()
        for raiz in self._escritorio().windows(process=pid):
            for w in self._ventanas(raiz):
                if w.element_info.class_name == "#32770" and w not in res:
                    res.append(w)
        return res

    @staticmethod
    def _texto_dialogo(d):
        partes = [c.window_text() for c in d.descendants(control_type="Text")]
        return " ".join(p for p in partes if p).strip() or d.window_text()

    def _activar(self, boton):
        """Pulsa un botón con el teclado (foco + barra espaciadora), como una persona.

        Los botones que abren una ventana modal (la lupa, SALVAR, los «Sí/No» que encadenan otra pregunta) no se pueden
        pulsar con la API de automatización: Windows espera a que se cierre la ventana nueva y la llamada falla."""
        from pywinauto import keyboard
        boton.set_focus()
        time.sleep(self.pausa / 3)
        keyboard.send_keys("{SPACE}")
        time.sleep(self.pausa)

    def _pulsar(self, d, opciones):
        for b in d.descendants(control_type="Button"):
            if _norm(b.window_text()).replace("&", "") in [_norm(o) for o in opciones]:
                self._activar(b)
                return True
        return False

    def _atender_dialogos(self, r, espera=None):
        """Contesta las preguntas de MIG según el mapa.  Devuelve el texto de un ERROR (si lo hubo) o None."""
        fin = time.time() + (espera if espera is not None else self.espera)
        tranquilo = None
        while time.time() < fin:
            ds = self._dialogos()
            if not ds:
                if tranquilo is None:
                    tranquilo = time.time()
                elif time.time() - tranquilo > 0.8:               # un rato sin preguntas: terminó
                    return None
                time.sleep(0.15)
                continue
            tranquilo = None
            d = ds[0]
            texto = self._texto_dialogo(d)
            t = _norm(texto)
            regla = next((x for x in self.mapa["dialogos"] if _norm(x["contiene"]) in t), None)
            if regla:
                si = regla["responder"] == "si" or (regla["responder"] == "imprimir" and self.imprimir)
                r.pasos.append("MIG preguntó «%s» → %s" % (texto, "Sí" if si else "No"))
                if not self._pulsar(d, ["Sí", "Si", "Yes"] if si else ["No"]):
                    raise ErrorMIG("No pude contestar la pregunta «%s»" % texto)
            else:
                r.pasos.append("MIG dijo «%s»" % texto)
                if self._pulsar(d, ["Aceptar", "OK"]):
                    return texto                                    # un aviso / error: no se guardó
                self._pulsar(d, ["No", "Cancelar", "Cancel"])       # una pregunta que no conocemos: NO
                return "Pregunta desconocida de MIG: «%s»" % texto
            time.sleep(0.3)
        return None

    def _cancelar(self, r):
        try:
            self._activar(self._boton(self._ventana, self.mapa["boton_cancelar"]))
            self._atender_dialogos(Resultado("", ""), espera=2)
            r.pasos.append("Cancelado: la pantalla quedó vacía")
        except Exception as e:  # noqa: BLE001
            r.pasos.append("No se pudo cancelar: %s" % e)

    # --- una factura
    def registrar(self, archivo, doc, val, numero_desde="factura"):
        r = Resultado(archivo, "error")
        try:
            v = preparar(doc, val, self.mapa, numero_desde)
        except ErrorMIG as e:
            r.estado, r.motivo = "omitida", str(e)
            return r
        try:
            self.entrar(r)
            self.abrir_creditos()
            self._exigir_empresa(r)
            self._ventana.set_focus()
            self._elegir_suplidor(v["rnc"], r)
            self._exigir_cuenta(r)
            self._escribir("numero", v["numero"])
            self._elegir_en_lista("tipo_comprobante", v["tipo_comprobante"])
            r.pasos.append("Tipo de comprobante: %s (%s)" % (v["tipo_comprobante"], v["ncf_completo"][:3]))
            self._escribir("ncf", v["ncf"])
            self._escribir("fecha", v["fecha"])
            self._escribir("cod_retencion", self.mapa["sin_retencion"])
            r.pasos.append("Retención puesta en %s (MIG traía la del suplidor)" % self.mapa["sin_retencion"])
            if v["pct_itbis"] is not None and abs(float(v["pct_itbis"]) - (_num(self._leer("pct_itbis")) or 0)) > 0.001:
                self._escribir("pct_itbis", _f2(v["pct_itbis"]))
            for k in ("bienes", "servicios", "descuento", "isc", "propina", "otros"):
                self._escribir(k, _f2(v[k]))
            self._salir_de("itbis")                                 # aquí MIG calcula su ITBIS…
            calculado = _num(self._leer("itbis"))
            self._escribir("itbis", _f2(v["itbis"]))                # …y se pone el de la factura
            if calculado is not None and abs(calculado - v["itbis"]) > TOLERANCIA:
                r.pasos.append("MIG calculó ITBIS %s; se puso el de la factura: %s" % (_f2(calculado), _f2(v["itbis"])))
            self._marcar_costo(v["itbis_costo"])
            self._escribir("concepto", v["concepto"])
            self._salir_de("numero")
            self._atender_dialogos(r, espera=0.6)
            self._comprobar(v, r)
            if not self.salvar:
                r.estado, r.motivo = "llenada", "Lista para revisar: falta pulsar SALVAR"
                return r
            self._activar(self._boton(self._ventana, self.mapa["boton_salvar"]))
            error = self._atender_dialogos(r)
            if error:
                raise ErrorMIG("MIG no la guardó: %s" % error)
            if _norm(self._leer("numero")) not in ("",) and _norm(self._leer("numero")) == _norm(v["numero"]):
                raise ErrorMIG("Después de salvar la pantalla sigue llena: no sé si se guardó")
            r.estado, r.motivo = "registrada", "Registrada en MIG"
            return r
        except ErrorMIG as e:
            r.estado, r.motivo = "error", str(e)
        except Exception as e:  # noqa: BLE001  (pywinauto: ventana cerrada, control que no responde…)
            r.estado, r.motivo = "error", "%s: %s" % (type(e).__name__, e)
        if self._ventana is not None:
            self._atender_dialogos(r, espera=1)
            self._cancelar(r)
        return r

    # --- entrar solo a MIG
    def _hay_sesion(self):
        """Ya se entró a MIG: se ve el MENU PRINCIPAL, Cuentas por pagar o el Registro de créditos."""
        return any(self._buscar_ventana(self.mapa[k], espera=0.2, regex=rx) is not None
                   for k, rx in (("ventana_menu", False), ("ventana_modulo", True), ("ventana_creditos", False)))

    def _ventana_login(self, espera=0.5):
        """La pantalla de entrada de MIG: título de entrada + un campo de contraseña (y que no sea un navegador)."""
        fin = time.time() + espera
        while True:
            for raiz in self._escritorio().windows():
                try:
                    if _nombre_proceso(raiz.process_id()) in NAVEGADORES:
                        continue
                except Exception:  # noqa: BLE001
                    continue
                for w in self._ventanas(raiz):
                    try:
                        t = w.window_text()
                    except Exception:  # noqa: BLE001
                        continue
                    rx = self.mapa["ventana_login"]
                    if (re.fullmatch(rx, t, re.I) or re.fullmatch(rx, _norm(t), re.I)) and \
                            any(_es_contrasena(c) for c in w.descendants(control_type="Edit")):
                        return w
            if time.time() >= fin:
                return None
            time.sleep(0.3)

    def _abrir_programa(self, ruta):
        ruta = os.path.expandvars(str(ruta or "").strip().strip('"'))
        if not ruta or not os.path.isfile(ruta):
            raise ErrorMIG("No encuentro el programa de MIG en «%s»: revisa «Programa de MIG» en «Entrar solo a MIG»" % ruta)
        os.startfile(ruta, cwd=os.path.dirname(ruta) or None)       # .exe o acceso directo, en su propia carpeta

    def _campo_por_rotulos(self, w, rotulos, tipos=("Edit", "ComboBox")):
        """El campo de una ventana por su rótulo: el que Windows asocia al rótulo, o el que está a su derecha o debajo."""
        ctls = [c for c in w.descendants() if c.element_info.control_type in tipos + ("Text",)]
        nombres = [_norm(x) for x in _lista(rotulos)]
        for c in ctls:
            if c.element_info.control_type in tipos and _norm(c.element_info.name).rstrip(":") in nombres:
                return c
        for t in ctls:
            if t.element_info.control_type == "Text" and _norm(t.element_info.name).rstrip(":") in nombres:
                rt = t.rectangle()
                cand = [c for c in ctls if c.element_info.control_type in tipos and (
                        (abs(c.rectangle().mid_point().y - rt.mid_point().y) <= 12 and 0 <= c.rectangle().left - rt.right <= 250)
                        or (0 <= c.rectangle().top - rt.bottom <= 30 and abs(c.rectangle().left - rt.left) <= 40))]
                if cand:
                    return min(cand, key=lambda c: (abs(c.rectangle().mid_point().y - rt.mid_point().y), c.rectangle().left))
        return None

    def _escribir_secreto(self, c, texto):
        c.set_focus()
        time.sleep(self.pausa / 3)
        try:
            c.set_edit_text(texto)
        except Exception:  # noqa: BLE001  (algunos campos de contraseña no dejan ponerlo directo: se teclea)
            from pywinauto import keyboard
            keyboard.send_keys("^a{DEL}")
            keyboard.send_keys(_teclas(texto), with_spaces=True, pause=0.02)
        time.sleep(self.pausa / 3)

    def _elegir_empresa_login(self, w, r):
        """Si la entrada de MIG pide la empresa, se elige la de la factura."""
        combo = self._campo_por_rotulos(w, self.mapa["login_empresa"], tipos=("ComboBox",))
        if combo is None:
            return
        if not self.empresa or not self.empresas:
            r.pasos.append("La entrada de MIG pide la empresa: se deja la que trae (no se sabe la de la factura)")
            return
        from pywinauto.controls.win32_controls import ComboBoxWrapper
        w32 = ComboBoxWrapper(combo.handle)
        opciones = w32.item_texts()
        idx = next((i for i, o in enumerate(opciones) if _norm(self.empresa_abierta([o])) == _norm(self.empresa)), None)
        if idx is None:
            raise ErrorMIG("La empresa de la factura («%s») no está en la lista de empresas de la entrada de MIG" % self.empresa)
        combo.set_focus()
        w32.select(idx)
        time.sleep(self.pausa)
        r.pasos.append("Empresa elegida al entrar: %s" % opciones[idx])

    def entrar(self, r):
        """Si MIG está cerrado o en su pantalla de entrada y está puesto «Entrar solo», lo abre y entra.

        Sin acceso guardado no hace nada (abrir_creditos avisa que hay que abrir MIG).  Si MIG rechaza la entrada, no
        se vuelve a intentar en esta tanda: las demás facturas dicen lo mismo sin tocar MIG."""
        if self._login_fallido:
            raise ErrorMIG(self._login_fallido)
        if not self.acceso or self._hay_sesion():
            return
        login = self._ventana_login()
        if login is None:
            self._abrir_programa(self.acceso.get("programa"))
            r.pasos.append("MIG estaba cerrado: se abrió el programa")
            fin = time.time() + float(self.mapa.get("espera_programa") or 90)
            while login is None and time.time() < fin:
                if self._hay_sesion():
                    return
                login = self._ventana_login(espera=1.0)
            if login is None:
                raise ErrorMIG("Se abrió MIG pero no apareció su pantalla de entrada (con usuario y contraseña)")
        usuario = self.acceso["usuario"]
        try:
            login.set_focus()
            c_usuario = self._campo_por_rotulos(login, self.mapa["login_usuario"], tipos=("Edit", "ComboBox"))
            c_clave = self._campo_por_rotulos(login, self.mapa["login_clave"], tipos=("Edit",))
            if c_clave is None or not _es_contrasena(c_clave):
                c_clave = next((c for c in login.descendants(control_type="Edit") if _es_contrasena(c)), None)
            if c_usuario is None or c_clave is None:
                raise ErrorMIG("No encuentro los campos de usuario y contraseña en la entrada de MIG")
            c_usuario.set_focus()
            c_usuario.set_edit_text(usuario)
            self._escribir_secreto(c_clave, self.acceso["clave"])
            self._elegir_empresa_login(login, r)
            boton = next((b for b in login.descendants(control_type="Button")
                          if _norm(b.window_text()).replace("&", "") in [_norm(x) for x in _lista(self.mapa["login_entrar"])]), None)
            if boton is None:
                raise ErrorMIG("No encuentro el botón para entrar en la pantalla de entrada de MIG")
            pid = login.process_id()
            self._activar(boton)
        except ErrorMIG:
            raise
        except Exception as e:  # noqa: BLE001  (sin el mensaje: podría llevar lo escrito)
            raise ErrorMIG("No se pudo llenar la entrada de MIG (%s)" % type(e).__name__) from None
        avisos, fin, tras_aviso = [], time.time() + max(self.espera, 15), None
        while time.time() < fin:
            if self._hay_sesion():
                r.pasos.append("Entró a MIG con el usuario %s" % usuario + (" (MIG dijo: «%s»)" % " · ".join(avisos) if avisos else ""))
                return
            ds = self._dialogos(pid)
            if ds:
                texto = self._texto_dialogo(ds[0])
                avisos.append(texto)
                if not self._pulsar(ds[0], ["Aceptar", "OK"]):
                    self._pulsar(ds[0], ["No", "Cancelar", "Cancel"])
                tras_aviso = time.time()
            elif tras_aviso and time.time() - tras_aviso > 2.5 and self._ventana_login(espera=0) is not None:
                break                                               # avisó y sigue en la entrada: no lo dejó entrar
            time.sleep(0.3)
        self._login_fallido = ("MIG no dejó entrar con el usuario «%s»%s: revisa el usuario y la contraseña en «Entrar "
                               "solo a MIG». No se vuelve a intentar hasta la próxima vez, para no bloquear tu usuario"
                               % (usuario, " (dijo: «%s»)" % " · ".join(avisos) if avisos else ""))
        raise ErrorMIG(self._login_fallido)

    # --- la empresa abierta en MIG
    def textos_empresa(self):
        """Lo que se lee en la ventana donde MIG muestra la empresa (su título y sus rótulos, sin las pantallas que
        cuelgan de ella ni los botones)."""
        w = self._buscar_ventana(self.mapa["ventana_empresa"], espera=0.5)
        if w is None:
            raise ErrorMIG("No se ve el %s de MIG: no se puede saber en qué empresa está abierto" % self.mapa["ventana_empresa"])
        textos = [w.window_text()]

        def recorrer(c, nivel):
            try:
                hijos = c.children()
            except Exception:  # noqa: BLE001
                return
            for h in hijos:
                tipo = h.element_info.control_type
                if tipo == "Window":
                    continue
                if tipo not in ("Button", "MenuItem", "MenuBar", "Menu"):
                    try:
                        textos.append(h.window_text())
                    except Exception:  # noqa: BLE001
                        pass
                if nivel < 4:
                    recorrer(h, nivel + 1)
        recorrer(w, 0)
        return [t for t in (str(x or "").strip() for x in textos) if t]

    def empresa_abierta(self, textos=None):
        """La empresa de los ajustes que está abierta en MIG («código - nombre»), o '' si no se reconoce ninguna."""
        textos = [_norm(t) for t in (self.textos_empresa() if textos is None else textos)]
        mejor, puntos = "", 0
        for e in self.empresas or []:
            nombre, codigo = _norm(e.get("nombre")), _norm(e.get("codigo"))
            rnc = re.sub(r"\D", "", str(e.get("rnc") or ""))
            for t in textos:
                p = 0
                if nombre and re.search(r"(?<![A-Z0-9])%s(?![A-Z0-9])" % re.escape(nombre), t):
                    p = len(nombre) + (5 if codigo and re.search(r"(?<![A-Z0-9])0*%s(?![A-Z0-9])" % re.escape(codigo.lstrip("0") or "0"), t) else 0)
                elif rnc and len(rnc) >= 9 and rnc in re.sub(r"\D", "", t):
                    p = 1000
                if p > puntos:
                    mejor, puntos = "%s - %s" % (e.get("codigo"), e.get("nombre")), p
        return mejor

    def _exigir_empresa(self, r):
        """MIG tiene que estar abierto en la empresa de la factura, y nunca en una de prueba."""
        textos = self.textos_empresa()
        prueba = [t for t in textos if re.search(self.mapa["empresa_prueba"], _norm(t))]
        if prueba:
            raise ErrorMIG("MIG está abierto en una empresa de prueba («%s»): ábrelo en la empresa de verdad" % prueba[0])
        if not self.empresas:
            r.pasos.append("Empresa en MIG: no se comprobó (no hay empresas en los ajustes)")
            return
        if not self.empresa:
            raise ErrorMIG("No se sabe de qué empresa es la factura: regístrala a mano en la empresa que corresponda")
        abierta = self.empresa_abierta(textos)
        if not abierta:
            raise ErrorMIG("No se reconoce en qué empresa está abierto MIG (en el %s dice: «%s»): tiene que ser una de "
                           "las empresas de los ajustes" % (self.mapa["ventana_empresa"], " · ".join(textos[:4])))
        if _norm(abierta) != _norm(self.empresa):
            raise ErrorMIG("MIG está abierto en «%s» y la factura es de «%s»: cambia de empresa en MIG y vuelve a "
                           "pulsar «Registrar en MIG»" % (abierta, self.empresa))
        r.pasos.append("Empresa en MIG: %s (la de la factura)" % abierta)

    def _elegir_suplidor(self, rnc, r):
        if not rnc:
            raise ErrorMIG("La factura no tiene RNC")
        self._activar(self._lupa_de(self._campo("cod_suplidor")))
        consulta = self._buscar_ventana(self.mapa["ventana_consulta"])
        if consulta is None:
            raise ErrorMIG("No se abrió la búsqueda de suplidores")
        self._boton(consulta, self.mapa["consulta_modo_rnc"]).click()
        buscar = consulta.descendants(control_type="Edit")[0]
        buscar.set_focus()
        buscar.set_edit_text(rnc)
        time.sleep(self.pausa * 2)
        self._activar(self._boton(consulta, self.mapa["consulta_elegir"]))
        time.sleep(self.pausa * 2)
        # Al elegir, la búsqueda se cierra; a veces tarda un poco (más después de otra factura): se espera hasta 2 s
        # antes de decidir que no había ninguno con ese RNC.
        fin = time.time() + 2.0
        sigue = self._buscar_ventana(self.mapa["ventana_consulta"], espera=0)
        while sigue is not None and time.time() < fin:
            time.sleep(0.25)
            sigue = self._buscar_ventana(self.mapa["ventana_consulta"], espera=0)
        if sigue is not None:                                       # no había ninguno con ese RNC
            for d in self._dialogos():
                self._pulsar(d, ["Aceptar", "OK"])
            time.sleep(self.pausa)
            sigue.close()
            raise ErrorMIG("El suplidor con RNC %s no existe en MIG: créalo primero (con su tipo de gasto y cuenta)" % rnc)
        self._cache = None
        cargado = re.sub(r"\D", "", self._leer("rnc") or "")
        if cargado != rnc:
            raise ErrorMIG("MIG cargó otro suplidor (RNC %s, la factura dice %s)" % (cargado or "vacío", rnc))
        r.pasos.append("Suplidor %s elegido por RNC %s" % (self._leer("cod_suplidor"), rnc))

    def _exigir_cuenta(self, r):
        """El suplidor tiene que traer su cuenta contable de gasto.  Si no la tiene, la contadora la pone a mano al
        registrar (qué cuenta es lo decide ella): esa factura no se registra sola."""
        cuenta = (self._leer("cuenta") or "").strip()
        if not cuenta.strip("0 -."):
            raise ErrorMIG("El suplidor no tiene cuenta contable asignada en MIG: asígnasela al suplidor (o registra esta factura a mano con su cuenta)")
        r.pasos.append("Cuenta contable del suplidor: %s" % cuenta)

    def _marcar_costo(self, marcar):
        try:
            casilla = next(c for c in self._controles() if c.element_info.control_type == "CheckBox"
                           and _norm(c.element_info.name) == _norm(self.mapa["casilla_itbis_costo"]))
        except StopIteration:
            if marcar:
                raise ErrorMIG("No encuentro la casilla «%s»" % self.mapa["casilla_itbis_costo"])
            return
        if bool(casilla.get_toggle_state()) != bool(marcar):
            casilla.toggle()

    def _comprobar(self, v, r):
        """Lee lo que calculó MIG y lo compara con la factura ANTES de salvar."""
        mig = {k: _num(self._leer(k)) for k in ("subtotal", "itbis", "neto", "itbis_retenido")}
        mig["cod_retencion"] = (self._leer("cod_retencion") or "").strip()
        r.mig = mig
        dif = []
        for k, esperado in (("subtotal", v["subtotal"]), ("itbis", v["itbis"]), ("neto", v["neto"]), ("itbis_retenido", 0.0)):
            if mig[k] is None or abs(mig[k] - esperado) > TOLERANCIA:
                dif.append("%s: MIG %s, factura %s" % (k, mig[k], _f2(esperado)))
        if mig["cod_retencion"] != self.mapa["sin_retencion"]:
            dif.append("retención %s" % mig["cod_retencion"])
        if dif:
            raise ErrorMIG("Lo que calculó MIG no cuadra con la factura (" + "; ".join(dif) + ")")
        r.pasos.append("Comprobado antes de salvar: subtotal %s, ITBIS %s, neto %s" % (_f2(mig["subtotal"]), _f2(mig["itbis"]), _f2(mig["neto"])))
