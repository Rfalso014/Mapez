"""Leer facturas EN ESTA PC, sin IA, sin cuenta y sin internet: OCR (RapidOCR) + QR de la e-CF + reglas de la DGII.

Devuelve el mismo `DocumentoFiscal` que la lectura con Claude, así que lo demás (validación, Excel, MIG) no cambia.

Cómo decide cada dato:
  - QR de la e-CF (si se puede leer): RNC del emisor y del comprador, e-NCF, fecha y monto total OFICIALES.
  - RNC: los números junto a «RNC», «RNC/CED»… con su dígito verificador.  Si uno es de NUESTRAS empresas, el otro es la
    otra parte; si el primero (el del encabezado) es nuestro, la factura la emitimos nosotros (venta).
  - NCF: B + 10 dígitos o E + 12 (con las confusiones típicas del OCR: O→0, I/L→1…).
  - Fecha: la de la línea «Fecha…» (no «Válido hasta», ni la de firma o impresión).
  - Montos: la combinación que CUADRA: gravado + ITBIS (+ exento + propina + otros impuestos) = total, con ITBIS
    = 18 % o 16 % de lo gravado (o entre los dos si la factura mezcla tasas y lo dice con sus etiquetas).
    Es muy difícil que eso cuadre por casualidad con números mal leídos.  El total tiene que ser de los montos grandes.
    La propina solo cuenta si la factura la trae impresa con su etiqueta, y se toma el monto que dice (no se calcula).
  - Confianza «alta» solo si están RNC válido, NCF, fecha y montos que cuadran; si falta algo, «media» o «baja» (→ REVISAR).

`rapidocr_onnxruntime`, `zxingcpp` y `pypdfium2` se importan solo al leer.
"""

import io
import math
import re
import xml.etree.ElementTree as ET
from itertools import product
from urllib.parse import parse_qs, urlparse

from .esquema import DocumentoFiscal
from .validaciones import analizar_ncf, identificacion_valida
from .validaciones import mayusculas_sin_acentos as _norm

_OCR = None
PALABRAS_SERVICIO = ("ALQUILER", "SERVICIO", "HONORARIO", "ENERGIA", "ELECTRICA", "MANO DE OBRA", "MANTENIMIENTO",
                     "REPARACION", "INTERNET", "TELEFON", "TRANSPORTE", "FLETE", "ASESORIA", "PUBLICIDAD", "SEGURIDAD")
TIPO_POR_PREFIJO = {"01": "factura_credito_fiscal", "31": "factura_credito_fiscal", "02": "factura_consumo",
                    "32": "factura_consumo", "03": "nota_debito", "33": "nota_debito", "04": "nota_credito",
                    "34": "nota_credito", "11": "comprobante_compras", "41": "comprobante_compras", "13": "gastos_menores",
                    "43": "gastos_menores", "14": "regimen_especial", "44": "regimen_especial", "15": "gubernamental",
                    "45": "gubernamental"}


class ErrorLectura(Exception):
    pass


# ------------------------------------------------------------------ imagen → texto
def _motor_ocr():
    global _OCR
    if _OCR is None:
        try:
            from rapidocr_onnxruntime import RapidOCR
        except ImportError:
            raise ErrorLectura("Falta la pieza «rapidocr-onnxruntime» para leer fotos sin IA: vuelve a abrir el instalador de Bot Web")
        _OCR = RapidOCR()
    return _OCR


def lineas_de_imagen(img):
    """Texto de la imagen en renglones (de arriba abajo, de izquierda a derecha)."""
    import numpy as np
    res, _ = _motor_ocr()(np.array(img.convert("RGB")))
    res = res or []
    # Inclinación del papel (foto torcida): mediana de la pendiente de los textos largos.  Sin corregirla,
    # en un recibo girado el monto de la derecha cae en el renglón de la etiqueta de al lado.
    pendientes = []
    for caja, _t, _c in res:
        (x0, y0), (x1, y1) = caja[0][:2], caja[1][:2]
        alto = math.hypot(caja[3][0] - x0, caja[3][1] - y0)
        if x1 - x0 > 2 * max(alto, 1):
            pendientes.append((y1 - y0) / (x1 - x0))
    s = sorted(pendientes)[len(pendientes) // 2] if pendientes else 0.0
    cajas = []
    for caja, texto, _conf in res:
        cx = sum(p[0] for p in caja) / 4
        cy = sum(p[1] for p in caja) / 4 - s * cx                      # «enderezado»
        alto = max(math.hypot(caja[3][0] - caja[0][0], caja[3][1] - caja[0][1]), 1)
        cajas.append((cy, alto, min(p[0] for p in caja), texto))
    cajas.sort(key=lambda c: (c[0], c[2]))
    renglones = []
    for c in cajas:
        if renglones:
            r = renglones[-1]
            if abs(c[0] - r["centro"]) <= max(r["alto"], c[1]) * 0.5:
                r["trozos"].append(c)
                continue
        renglones.append({"centro": c[0], "alto": c[1], "trozos": [c]})
    return ["  ".join(t[3] for t in sorted(r["trozos"], key=lambda t: t[2])) for r in renglones]


def qr_de_imagen(img):
    """Datos del QR de la e-CF (dict) o None."""
    try:
        import zxingcpp
        from PIL import Image, ImageOps
    except ImportError:
        return None
    gris = img.convert("L")
    # El binarizador global saca los QR de fotos con sombra o poco contraste que el normal no ve
    binarizadores = [{}] + ([{"binarizer": zxingcpp.Binarizer.GlobalHistogram}] if hasattr(zxingcpp, "Binarizer") else [])
    for esc in (1, 2, 3):
        im = gris.resize((gris.width * esc, gris.height * esc), Image.LANCZOS) if esc > 1 else gris
        for opciones in binarizadores:
            for v in (im, ImageOps.autocontrast(im)):
                try:
                    leidos = zxingcpp.read_barcodes(v, **opciones)
                except TypeError:
                    continue
                for r in leidos:
                    datos = _datos_qr(r.text)
                    if datos:
                        return datos
    return None


def _datos_qr(texto):
    if "ENCF" not in (texto or "").upper():
        return None
    q = {k.lower(): v[0] for k, v in parse_qs(urlparse(texto).query).items()}
    if not q.get("encf"):
        # Algunos sistemas ponen el QR como texto, un dato por renglón: «RNC Emisor: 1-32-27418-2», «ENCF: E31…»
        for renglon in re.split(r"[\r\n]+", texto):
            k, _, v = renglon.partition(":")
            k = re.sub(r"[^a-z]", "", _norm(k).lower())
            if k and v.strip():
                q.setdefault(k, v.strip())
    if not q.get("encf"):
        return None
    return {"rnc_emisor": re.sub(r"\D", "", q.get("rncemisor", "")), "rnc_comprador": re.sub(r"\D", "", q.get("rnccomprador", "")),
            "encf": q["encf"].strip().upper(), "fecha": q.get("fechaemision", ""), "total": _monto(q.get("montototal", ""))}


# ------------------------------------------------------------------ texto → datos
# Montos: 1,293.12 · 1293.12 · .00 · y también 9.375.12 o 8.082,00 (el OCR confunde el punto y la coma de miles)
_RE_MONTO = re.compile(r"(?<![\d.,])(\d{1,3}(?:[.,]\d{3})+[.,]\d{2}|\d+[.,]\d{2}|\.\d{2})(?![\d])")
# Fechas: 02/12/2026, 02-12-2026 y 02/1212026 (la segunda barra leída como «1»)
_RE_FECHA = re.compile(r"(\d{1,2})\s*[/-]\s*(\d{1,2})\s*(?:[/-]|[1lI|](?=20\d{2}))\s*(20\d{2})")
# Año de dos cifras, solo con barras: 05/12/26 y 03/12/2612:11 (la hora pegada)
_RE_FECHA_CORTA = re.compile(r"(?<![\d/-])(\d{1,2})\s*/\s*(\d{1,2})\s*/\s*(\d{2})(?=\d{1,2}:\d{2}|[^\d/]|$)")


def _monto(t):
    """'9.375.12' / '1,293.12' / '8.082,00' → número (el ÚLTIMO separador es el decimal)."""
    s = str(t).strip()
    m = re.match(r"^(.*?)[.,](\d{2})$", s)
    if not m:
        try:
            return round(float(s.replace(",", "")), 2)
        except ValueError:
            return None
    entero = re.sub(r"[.,]", "", m.group(1)) or "0"
    try:
        return round(float(entero + "." + m.group(2)), 2)
    except ValueError:
        return None


# Un monto leído de la foto que pasa de esto no es de verdad: el OCR juntó varios números («8,367,606,119,890,000,…»).
# Se toma como no leído (la factura queda en ERROR/REVISAR por falta de total, no con una cifra absurda).
MONTO_MAXIMO = 1_000_000_000.0


def _montos(linea):
    """Los montos de una línea del OCR (None = uno que no se pudo leer o que es imposible)."""
    return [v if v is None or v < MONTO_MAXIMO else None for v in _montos_sin_tope(linea)]


def _montos_sin_tope(linea):
    res = []
    for tok in _RE_MONTO.findall(linea):
        if len(set(re.findall(r"[.,]", tok[:-3]))) > 1:          # «1,293.129,375.12»: dos montos pegados
            res += [_monto(x) for x in re.findall(r"\d{1,3}(?:,\d{3})*\.\d{2}", tok)]
        else:
            res.append(_monto(tok))
    if not res:                                                   # «38.14211.86»: ITBIS e importe pegados
        res = [_monto(x) for x in re.findall(r"\d+\.\d{2}", linea)]
    return res


def _arreglar_digitos(t):
    return t.translate(str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "I": "1", "l": "1", "L": "1", "|": "1",
                                      "S": "5", "s": "5", "B": "8", "Z": "2", "G": "6"}))


def _rncs(lineas):
    """[(rnc, es_cliente)] en orden de aparición."""
    res, vistos, region_cliente = [], set(), False
    for i, l in enumerate(lineas):
        n = _norm(l)
        if re.search(r"FACTURADO\s*A|CLIENTE|COMPRADOR|NOMBRE\s*O\s*RAZ", n):
            region_cliente = True
        for m in re.finditer(r"(R\.?\s?N\.?\s?C\.?|C[EÉ]D(?:ULA)?)(?:\s*[/.]?\s*CED)?\.?\s*(C?[A-Z0-9|]{0,3}IENTE|COMPRADOR)?\s*[:.#]?\s*([0-9OIl][0-9OIl\- ]{8,15})", l, re.I):
            num = re.sub(r"\D", "", _arreglar_digitos(m.group(3)))
            for largo in (11, 9):
                if len(num) >= largo and identificacion_valida(num[:largo]):
                    num = num[:largo]
                    break
            if len(num) not in (9, 11) or num in vistos:
                continue
            vistos.add(num)
            antes = _norm(l[:m.start()]) + " " + (_norm(lineas[i - 1]) if i else "")
            cliente = bool(m.group(2)) or region_cliente or bool(re.search(r"CLIENTE|CLLENTE|COMPRADOR|RAZ.N SOCIAL", antes))
            res.append((num, cliente))
        if i < 12 and not region_cliente:
            m = re.fullmatch(r"\s*(\d-?\d{2}-?\d{5}-?\d)\s*", _arreglar_digitos(l))
            num = re.sub(r"\D", "", m.group(1)) if m and "-" in m.group(1) else ""
            if num and num not in vistos and identificacion_valida(num):
                vistos.add(num)
                res.append((num, False))
    return res


def _ncfs(lineas):
    texto = _norm(" ".join(l for l in lineas if not re.search(r"MODIFIC|AFECTAD|REFERENCIA", _norm(l))))
    cands = []
    # Impresora fiscal: el NCF de 11 caracteres relleno con ceros hasta 19.  Una «E» ahí es la «B» mal leída
    # (los e-NCF tienen 13 caracteres); cuenta como una sola lectura, así que la factura queda para revisar.
    for m in re.finditer(r"NCF\s*[:#.]?\s*0{6,10}([EB8])([0-9OILSDB]{10})(?![0-9A-Z])", texto):
        info = analizar_ncf("B" + _arreglar_digitos(m.group(2)))
        if info.valido:
            cands.append(info.ncf)
    texto = re.sub(r"NCF\s*[:#.]?\s*(?=[EB]\s*[0-9O])", "NCF: ", texto)
    for m in re.finditer(r"(?<![A-Z0-9])([EB])\s*([0-9OILSD]{2})\s*([0-9OILSD\s]{8,14})", texto):
        cuerpo = _arreglar_digitos(re.sub(r"\s", "", m.group(2) + m.group(3)))
        for largo in ((12,) if m.group(1) == "E" else (10,)):
            info = analizar_ncf(m.group(1) + cuerpo[:largo])
            if info.valido:
                cands.append(info.ncf)
    if not cands:
        return None, 0
    mejor = max(set(cands), key=cands.count)
    return mejor, cands.count(mejor)


def _ncf_modificado(lineas):
    for l in lineas:
        n = _norm(l)
        if re.search(r"MODIFIC|AFECTAD", n):
            m = re.search(r"([EB])\s*([0-9OILSD\s]{10,14})", n[re.search(r"MODIFIC|AFECTAD", n).end():])
            if m:
                info = analizar_ncf(m.group(1) + _arreglar_digitos(re.sub(r"\s", "", m.group(2)))[:12 if m.group(1) == "E" else 10])
                if info.valido:
                    return info.ncf
    return None


MESES = {"ENE": 1, "FEB": 2, "MAR": 3, "ABR": 4, "MAY": 5, "JUN": 6, "JUL": 7, "AGO": 8, "SEP": 9, "SET": 9, "OCT": 10,
         "NOV": 11, "DIC": 12}
_RE_FECHA_LETRAS = re.compile(r"(\d{1,2})\s*(?:DE\s*)?(ENE|FEB|MAR|ABR|MAY|JUN|JUL|AGO|SEP|SET|OCT|NOV|DIC)[A-Z]*\.?\s*(?:DE(?:L)?\s*)?(20\d{2})")


def _fecha(lineas, qr):
    if qr and qr.get("fecha"):
        m = _RE_FECHA.search(qr["fecha"])
        if m:
            return "%s-%02d-%02d" % (m.group(3), int(m.group(2)), int(m.group(1)))
    preferidas, otras = [], []
    for l in lineas:
        n = _norm(l)
        encontradas = [(m.start(), m.group(1), m.group(2), m.group(3)) for m in _RE_FECHA.finditer(l)]
        largas = [e[0] for e in encontradas]
        encontradas += [(m.start(), m.group(1), m.group(2), "20" + m.group(3)) for m in _RE_FECHA_CORTA.finditer(l)
                        if m.start() not in largas]
        encontradas += [(m.start(), m.group(1), str(MESES[m.group(2)]), m.group(3)) for m in _RE_FECHA_LETRAS.finditer(n)]
        for ini, dd, mm, aa in encontradas:
            f = "%s-%02d-%02d" % (aa, int(mm), int(dd))
            if not (1 <= int(mm) <= 12 and 1 <= int(dd) <= 31):
                continue
            if re.search(r"HASTA|VALID|FIRMA|FIMA|IMPRES|ENTREGA|RECOGIDA|EVENTO|VENCE|VENCIM|VTO|NCF|\bRES\b|RES\s*D|RESOLUC", n[:ini + 3]):
                continue
            m_ini = ini
            (preferidas if re.search(r"FECHA|EMISI", n[:m_ini + 1]) else otras).append(f)
    return (preferidas or otras or [None])[0]


def _etiquetados(lineas):
    """{rol: [montos]} según la etiqueta del renglón (o del renglón anterior, en recibos de una columna)."""
    roles = {"total": [], "sub": [], "itbis": [], "exento": [], "propina": [], "isc": [], "otros": [], "todos": []}
    anterior = ""
    for l in lineas:
        n = _norm(l)
        valores = [v for v in _montos(l) if v is not None]
        etiqueta = n if re.search(r"[A-Z]{3}", n) else anterior
        if re.search(r"SON\s*GRAVAD|GRAVAD\w*\s*CON", n):
            n = etiqueta = ""          # leyenda «ITEMS * SON GRAVADOS CON 18% DE ITBIS»: no es la etiqueta de un monto
        if valores:
            roles["todos"] += valores
            e = re.sub(r"\s", "", etiqueta)
            if re.search(r"EXENTO", e):
                roles["exento"] += valores
            elif re.search(r"PROPINA|SERVICIO10|LEY10|10%LEY", e):
                roles["propina"] += valores
            elif re.search(r"ISC|SELECTIVO", e.replace("FISCAL", "")) and not re.search(r"ITBIS", e):   # «FISCAL» no es ISC
                roles["isc"] += valores
            elif re.search(r"CDT|OTROSIMP|IMPUESTOSOTROS|CONTRIBUCI", e):
                roles["otros"] += valores
            elif re.search(r"ITBIS|ITB15|1TBIS|IMPUESTO", e) and not re.search(r"SUB|GRAVAD|BRUTO|RETEN", e):
                roles["itbis"] += valores
            if re.search(r"SUB.?TOTAL|GRAVAD|BRUTO|NETO(?!APAGAR)|BASE", e):
                roles["sub"] += valores
            if re.search(r"TOTAL|PAGAR|NETO", e) and not re.search(r"SUB.?TOTAL|BRUTO|PROPINA|ITBIS|RETEN", e):
                roles["total"] += valores
        anterior = n if re.search(r"[A-Z]{3}", n) and not valores else (anterior if not valores else "")
    return roles


def _cuadre(roles, total_qr=None):
    """Montos que cuadran: dict(sub=gravado, itbis, total, exento, pct, propina, isc, otros) o None.

    pct es None cuando hay exento o tasas mezcladas (18 % y 16 %): el ITBIS es el de la factura, no un % del subtotal.
    """
    todos = sorted(set(v for v in roles["todos"] if v and v > 0), reverse=True)
    etiquetados = sorted(set(v for v in roles["total"] if v and v > 0), reverse=True)
    # El total es de los montos grandes: así un «No. 12» leído como «.12» nunca pasa por total
    # (y si la factura dice TOTAL, otro monto solo puede ser el total si es mayor; nunca uno que dice SUBTOTAL)
    minimo = max(etiquetados) - 0.01 if etiquetados else 0.5 * max(todos or [0])
    totales = [total_qr] if total_qr else etiquetados + [v for v in todos if v not in etiquetados and v >= minimo
                                                         and v not in roles["sub"]]
    subs = sorted(set(roles["sub"])) + [v for v in todos if v not in roles["sub"]]
    itbis = sorted(set(roles["itbis"])) + [v for v in todos if v not in roles["itbis"]] + [0.0]
    exentos = sorted(set(v for v in roles["exento"] if v)) + [0.0]
    propinas = sorted(set(v for v in roles["propina"] if v)) + [0.0]   # solo si la factura la trae impresa, tal cual
    isc = round(sum(set(v for v in roles["isc"] if v)), 2)
    otros = round(sum(set(v for v in roles["otros"] if v)), 2)
    hay_itbis = any(v and v > 0 for v in roles["itbis"])          # si la factura dice ITBIS > 0, no puede ser exenta
    for total in totales:
        for mezcla in (False, True):
            for sub, it, ex, prop in product(subs, itbis, exentos, propinas):
                if sub <= 0 or sub >= total + 0.01:
                    continue
                if abs(sub + it + ex + prop + isc + otros - total) > 0.02:
                    continue
                pct = None
                if not mezcla:
                    for p in ((18, 16) if hay_itbis else (18, 16, 0)):
                        if p == 0 and roles["sub"] and sub not in roles["sub"]:
                            continue        # «sin ITBIS» no puede contradecir un SUBTOTAL que la factura sí dice
                        if abs(round(sub * p / 100, 2) - it) <= max(0.02, sub * 0.0005):
                            pct = float(p)
                            break
                    if pct is None:
                        continue
                else:
                    # tasas mezcladas: solo con subtotal e ITBIS que la factura ETIQUETA como tales
                    if sub not in roles["sub"] or it not in roles["itbis"] or not (sub * 0.16 - 0.02 <= it <= sub * 0.18 + 0.02):
                        continue
                return dict(sub=sub, itbis=it, total=total, exento=ex, pct=None if ex else pct, propina=prop, isc=isc, otros=otros)
    if not roles["sub"] and not total_qr:
        for total in etiquetados:
            for it in sorted(set(v for v in roles["itbis"] if v and v > 0), reverse=True):
                sub = round(total - it - isc - otros, 2)
                for p in (18, 16):
                    if sub > 0 and abs(round(sub * p / 100, 2) - it) <= 0.01:
                        return dict(sub=sub, itbis=it, total=total, exento=0.0, pct=float(p), propina=0.0, isc=isc, otros=otros)
    return None


def _numero_factura(lineas):
    for l in lineas:
        n = _norm(l)
        m = (re.search(r"FACTURA\s*(?:NO\.?|N[O0]\.?|#|NUM(?:ERO)?\.?|[A-Z#]{1,2}\s*[:.])\s*[:.]?\s*([A-Z0-9][A-Z0-9\-/]{2,24})", n)
             or re.search(r"DOCUMENTO\s*[:.#]?\s*([0-9]{4,20})", n))
        if m and not re.match(r"^[EB]\d{2}", m.group(1)):
            return m.group(1).strip("-")
    return None


def _nombre_emisor(lineas, hasta):
    for l in lineas[:hasta or 8]:
        n = _norm(l).strip()
        if re.search(r"S\.?\s?R\.?\s?L|S\.?\s?A\.?\s?S|\bS\.?\s?A\b|EIRL|C\.? POR A|INDUSTRIA|FERRETER|COMERCIAL|GRUPO|DISTRIBUIDORA", n):
            return re.sub(r"\s{2,}.*", "", l).strip(" ,.")
    for l in lineas[:hasta or 8]:
        n = _norm(l)
        if len(re.findall(r"[A-Z]", n)) >= 6 and not re.search(r"TEL|RNC|AV\.|C/|CALLE|HTTP|WWW|@|\d{3}-\d{3}", n):
            return l.strip(" ,.")
    return None


def _concepto(lineas, ncf):
    texto = " ".join(_norm(l) for l in lineas)
    inicio = next((i for i, l in enumerate(lineas) if re.search(r"DESCRIP", _norm(l))), None)
    if inicio is not None:
        items = []
        for l in lineas[inicio + 1:]:
            n = _norm(l)
            if re.search(r"SUB.?TOTAL|TOTALES|GRAVAD|BRUTO|ITBIS\s*RD", n):
                break
            limpio = re.sub(r"[\d.,*×x#\[\]()]+", " ", n)
            limpio = re.sub(r"\b(CANT|UND|UN|UD|ALMACEN|ALM|PRECIO|IMPORTE|ITBIS|VALOR|CODIGO|CANTIDAD|TOTAL|DESCRIPCION)\b", " ", limpio)
            limpio = re.sub(r"\s+", " ", limpio).strip(" -/:")
            if len(re.findall(r"[A-Z]", limpio)) >= 5:
                items.append(limpio)
            if len(items) == 2:
                break
        if items:
            return " / ".join(items)[:80]
    return ("COMPRA SEGUN FACTURA %s" % (ncf or "")).strip()[:80] if "FACTURA" in texto or ncf else "DOCUMENTO"


def interpretar(lineas, qr=None, rnc_propios=(), nombres_propios=None):
    """Del texto (y el QR) a un DocumentoFiscal."""
    propios = set(rnc_propios or ())
    texto = _norm("\n".join(lineas))
    obs = []

    rncs = _rncs(lineas)
    emisor = cliente = None
    if qr and qr.get("rnc_emisor"):
        emisor, cliente = qr["rnc_emisor"], qr.get("rnc_comprador") or None
    elif rncs:
        if rncs[0][0] in propios and not rncs[0][1]:
            emisor = rncs[0][0]                                     # el encabezado es nuestro: es una venta
            cliente = next((r for r, _c in rncs[1:]), None)
        else:
            cliente = next((r for r, c in rncs if r in propios), None) or next((r for r, c in rncs if c), None)
            emisor = next((r for r, c in rncs if r != cliente and r not in propios and not c), None) \
                or next((r for r, c in rncs if r != cliente), None)
    ncf, veces = _ncfs(lineas)
    if qr and qr.get("encf") and analizar_ncf(qr["encf"]).valido:
        if ncf and ncf != qr["encf"]:
            obs.append("El NCF leído (%s) no coincide con el del código QR (%s): se usa el del QR" % (ncf, qr["encf"]))
        ncf, veces = qr["encf"], 9
    fecha = _fecha(lineas, qr)
    cuadre = _cuadre(_etiquetados(lineas), (qr or {}).get("total"))

    # ¿Es una factura?
    if not ncf and re.search(r"COTIZACI|PRESUPUESTO|PROFORMA", texto):
        tipo, es_factura = "cotizacion", False
    elif not ncf and re.search(r"CONDUCE", texto) and "FACTURA" not in texto:
        tipo, es_factura = "conduce", False
    elif ncf:
        tipo, es_factura = TIPO_POR_PREFIJO.get(ncf[1:3], "otro"), True
    else:
        tipo, es_factura = ("factura_sin_ncf", True) if "FACTURA" in texto else ("otro", False)

    sub = it = total = pct = None
    ex = prop = isc = otros = 0.0
    if cuadre:
        sub, it, total, ex, pct = cuadre["sub"], cuadre["itbis"], cuadre["total"], cuadre["exento"], cuadre["pct"]
        prop, isc, otros = cuadre["propina"], cuadre["isc"], cuadre["otros"]
        sub = round(sub + ex, 2)                                    # lo exento también es compra (base sin ITBIS)
    else:
        obs.append("No se encontraron subtotal, ITBIS y total que cuadren: revisar los montos")
        candidatos = sorted(set(_etiquetados(lineas)["total"]), reverse=True)
        total = (qr or {}).get("total") or (candidatos[0] if candidatos else None)
    if not emisor:
        obs.append("No se pudo leer el RNC del suplidor")
    elif not identificacion_valida(emisor):
        obs.append("El RNC del suplidor no pasa la prueba del dígito verificador")
    if not fecha:
        obs.append("No se encontró la fecha de la factura")
    if ncf and veces == 1 and not qr:
        obs.append("El NCF se leyó una sola vez: compruébalo con el papel")

    servicios = bool(re.search("|".join(PALABRAS_SERVICIO), texto))
    hasta = next((i for i, l in enumerate(lineas) if re.search(r"RNC", _norm(l))), None)
    nombre = (nombres_propios or {}).get(emisor) or _nombre_emisor(lineas, hasta)
    completo = bool(emisor and identificacion_valida(emisor) and ncf and fecha and cuadre)
    confianza = "alta" if completo and (qr or veces > 1) else ("media" if completo else "baja")
    if confianza == "media":
        obs = [o for o in obs if "una sola vez" not in o]          # ya lo dice la confianza
        obs.append("Leída sin IA: compara NCF y montos con el papel antes de salvar")

    return DocumentoFiscal(
        es_factura=es_factura, tipo_documento=tipo, confianza=confianza,
        motivo_clasificacion=("Leída en esta PC (OCR%s): %s" % (" + código QR" if qr else "", "NCF " + ncf if ncf else "sin NCF")),
        suplidor_nombre_comercial=nombre, suplidor_razon_social=nombre, suplidor_rnc=emisor, suplidor_direccion=None,
        suplidor_telefono=None, cliente_nombre=(nombres_propios or {}).get(cliente), cliente_rnc=cliente,
        numero_factura=_numero_factura(lineas), ncf=ncf, ncf_vencimiento=None, ncf_modificado=_ncf_modificado(lineas),
        fecha_factura=fecha, fecha_vencimiento_pago=None,
        condicion_pago="contado" if re.search(r"CONTAD|EFECTIV|DEVUELTA", texto) else ("credito" if re.search(r"CREDITO\s*\d|A\s*CREDITO|PLAZO", texto) else "desconocido"),
        moneda="USD" if re.search(r"US\$|USD|DOLAR", re.sub(r"TOTAL\s*EN\s*DOLAR\w*", "", texto)) else "DOP", tasa_cambio=None,
        monto_bienes=0.0 if servicios else sub, monto_servicios=sub if servicios else 0.0, descuento=0.0, subtotal=sub,
        impuesto_selectivo=isc or None, propina_legal=prop or None, otros_impuestos=otros or None,
        porcentaje_itbis=pct, itbis=it, itbis_retenido=None, isr_retenido=None, total=total,
        tipo_gasto_606=None, concepto=_concepto(lineas, ncf), lineas=[], observaciones=obs)


# ------------------------------------------------------------------ XML de e-CF (exacto, sin OCR)
def leer_xml(datos):
    raiz = ET.fromstring(datos)

    def v(*nombres):
        for nodo in raiz.iter():
            if nodo.tag.split("}")[-1] in nombres and (nodo.text or "").strip():
                return nodo.text.strip()
        return None
    ncf = (v("eNCF", "ENCF") or "").upper()
    if not ncf:
        raise ErrorLectura("El XML no es un e-CF (no tiene eNCF)")
    fecha = v("FechaEmision") or ""
    m = _RE_FECHA.search(fecha)
    sub = _monto(v("MontoGravadoTotal") or "0") or 0.0
    exento = _monto(v("MontoExento") or "0") or 0.0
    itbis = _monto(v("TotalITBIS") or "0") or 0.0
    total = _monto(v("MontoTotal") or "0")
    return DocumentoFiscal(
        es_factura=True, tipo_documento=TIPO_POR_PREFIJO.get(ncf[1:3], "otro"), confianza="alta",
        motivo_clasificacion="XML de e-CF (datos exactos, sin OCR)", suplidor_nombre_comercial=v("NombreComercial", "RazonSocialEmisor"),
        suplidor_razon_social=v("RazonSocialEmisor"), suplidor_rnc=v("RNCEmisor"), suplidor_direccion=v("DireccionEmisor"),
        suplidor_telefono=None, cliente_nombre=v("RazonSocialComprador"), cliente_rnc=v("RNCComprador"),
        numero_factura=v("NumeroFacturaInterna") or ncf, ncf=ncf, ncf_vencimiento=None, ncf_modificado=v("NCFModificado"),
        fecha_factura="%s-%02d-%02d" % (m.group(3), int(m.group(2)), int(m.group(1))) if m else None, fecha_vencimiento_pago=None,
        condicion_pago="contado" if v("TipoPago") == "1" else ("credito" if v("TipoPago") == "2" else "desconocido"),
        moneda="DOP", tasa_cambio=None, monto_bienes=sub + exento, monto_servicios=0.0, descuento=0.0, subtotal=sub + exento,
        impuesto_selectivo=None, propina_legal=None, otros_impuestos=None,
        porcentaje_itbis=18.0 if sub and abs(round(sub * 0.18, 2) - itbis) <= 0.02 else (16.0 if sub and abs(round(sub * 0.16, 2) - itbis) <= 0.02 else None),
        itbis=itbis, itbis_retenido=_monto(v("TotalITBISRetenido") or "") or None, isr_retenido=_monto(v("TotalISRRetencion") or "") or None,
        total=total, tipo_gasto_606=None, concepto=("COMPRA SEGUN E-CF %s" % ncf)[:80], lineas=[], observaciones=[])


# ------------------------------------------------------------------ un archivo
def leer(ruta, rnc_propios=(), nombres_propios=None):
    """Lee un archivo (foto, PDF escaneado o XML de e-CF) y devuelve un DocumentoFiscal."""
    from PIL import Image, ImageOps
    ruta = str(ruta)
    ext = ruta.lower().rsplit(".", 1)[-1]
    with open(ruta, "rb") as f:
        datos = f.read()
    if ext == "xml":
        return leer_xml(datos)
    imagenes = []
    if ext == "pdf":
        try:
            import pypdfium2
        except ImportError:
            raise ErrorLectura("Falta la pieza «pypdfium2» para leer PDF sin IA: vuelve a abrir el instalador de Bot Web")
        pdf = pypdfium2.PdfDocument(datos)
        for i in range(min(len(pdf), 3)):
            imagenes.append(pdf[i].render(scale=2.5).to_pil())
    else:
        if ext in ("heic", "heif"):
            try:
                import pillow_heif
                pillow_heif.register_heif_opener()
            except ImportError:
                raise ErrorLectura("Para fotos HEIC falta «pillow-heif»")
        img = Image.open(io.BytesIO(datos))
        n = getattr(img, "n_frames", 1)
        for i in range(min(n, 3)):
            img.seek(i)
            imagenes.append(ImageOps.exif_transpose(img.copy()))
    lineas, qr = [], None
    for im in imagenes:
        if max(im.size) > 2600:
            im.thumbnail((2600, 2600))
        lineas += lineas_de_imagen(im)
        qr = qr or qr_de_imagen(im)
    if not lineas:
        raise ErrorLectura("No se pudo leer texto en la imagen (¿está en blanco o muy oscura?)")
    return interpretar(lineas, qr, rnc_propios, nombres_propios)
