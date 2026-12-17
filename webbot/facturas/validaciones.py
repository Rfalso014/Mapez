"""Validaciones locales (sin IA) según las reglas de la DGII de República Dominicana."""

import re
import unicodedata
from dataclasses import dataclass, field
from typing import List, Optional

from .esquema import DocumentoFiscal

TOLERANCIA = 0.05  # RD$ de diferencia aceptada por redondeos

TIPOS_NCF = {
    "01": "FACTURA DE CREDITO FISCAL",
    "02": "FACTURA DE CONSUMO",
    "03": "NOTA DE DEBITO",
    "04": "NOTA DE CREDITO",
    "11": "COMPROBANTE DE COMPRAS",
    "12": "REGISTRO UNICO DE INGRESOS",
    "13": "COMPROBANTE PARA GASTOS MENORES",
    "14": "COMPROBANTE PARA REGIMENES ESPECIALES",
    "15": "COMPROBANTE GUBERNAMENTAL",
    "16": "COMPROBANTE PARA EXPORTACIONES",
    "17": "COMPROBANTE PARA PAGOS AL EXTERIOR",
}
TIPOS_ECF = {
    "31": "FACTURA DE CREDITO FISCAL ELECTRONICA",
    "32": "FACTURA DE CONSUMO ELECTRONICA",
    "33": "NOTA DE DEBITO ELECTRONICA",
    "34": "NOTA DE CREDITO ELECTRONICA",
    "41": "COMPRAS ELECTRONICO",
    "43": "GASTOS MENORES ELECTRONICO",
    "44": "REGIMENES ESPECIALES ELECTRONICO",
    "45": "GUBERNAMENTAL ELECTRONICO",
    "46": "COMPROBANTE PARA EXPORTACIONES ELECTRONICO",
    "47": "COMPROBANTE PARA PAGOS AL EXTERIOR ELECTRONICO",
}
# Comprobantes que NO dan derecho a crédito fiscal del ITBIS
SIN_CREDITO_FISCAL = {"B02", "E32"}

TIPOS_GASTO_606 = {
    "01": "GASTOS DE PERSONAL",
    "02": "GASTOS POR TRABAJOS, SUMINISTROS Y SERVICIOS",
    "03": "ARRENDAMIENTOS",
    "04": "GASTOS DE ACTIVOS FIJOS",
    "05": "GASTOS DE REPRESENTACION",
    "06": "OTRAS DEDUCCIONES ADMITIDAS",
    "07": "GASTOS FINANCIEROS",
    "08": "GASTOS EXTRAORDINARIOS",
    "09": "COMPRAS Y GASTOS QUE FORMARAN PARTE DEL COSTO DE VENTA",
    "10": "ADQUISICIONES DE ACTIVOS",
    "11": "GASTOS DE SEGUROS",
}


def solo_digitos(valor: Optional[str]) -> str:
    return re.sub(r"\D", "", valor or "")


def mayusculas_sin_acentos(texto) -> str:
    """«Compañía Ñ» → «COMPANIA N».  Conserva la longitud de casi todo el texto (solo quita las tildes), así que las
    posiciones de una búsqueda en el texto original valen en este (el lector local depende de eso)."""
    return unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().upper()


def rnc_valido(rnc: str) -> bool:
    """Dígito verificador del RNC de 9 dígitos (módulo 11)."""
    if not re.fullmatch(r"\d{9}", rnc):
        return False
    pesos = [7, 9, 8, 6, 5, 4, 3, 2]
    resto = sum(int(d) * p for d, p in zip(rnc[:8], pesos)) % 11
    verificador = 2 if resto == 0 else 1 if resto == 1 else 11 - resto
    return verificador == int(rnc[8])


def cedula_valida(cedula: str) -> bool:
    """Dígito verificador de la cédula de 11 dígitos (Luhn)."""
    if not re.fullmatch(r"\d{11}", cedula):
        return False
    suma = 0
    for i, d in enumerate(cedula[:10]):
        n = int(d) * (1 if i % 2 == 0 else 2)
        suma += n - 9 if n > 9 else n
    return (10 - suma % 10) % 10 == int(cedula[10])


def identificacion_valida(numero: str) -> bool:
    return rnc_valido(numero) if len(numero) == 9 else cedula_valida(numero)


@dataclass
class InfoNCF:
    ncf: str
    valido: bool
    electronico: bool = False
    prefijo: str = ""  # B01, E31...
    secuencia: str = ""  # parte numérica (10 dígitos, como la pide MIG)
    descripcion: str = ""


def analizar_ncf(ncf: Optional[str]) -> InfoNCF:
    limpio = re.sub(r"[\s\-]", "", (ncf or "")).upper()
    m = re.fullmatch(r"B(\d{2})(\d{8})", limpio)
    if m and m.group(1) in TIPOS_NCF:
        return InfoNCF(limpio, True, False, "B" + m.group(1), m.group(2).zfill(10), TIPOS_NCF[m.group(1)])
    m = re.fullmatch(r"E(\d{2})(\d{10})", limpio)
    if m and m.group(1) in TIPOS_ECF:
        return InfoNCF(limpio, True, True, "E" + m.group(1), m.group(2), TIPOS_ECF[m.group(1)])
    return InfoNCF(limpio, False)


def _n(valor: Optional[float]) -> float:
    return round(valor or 0.0, 2)


@dataclass
class ResultadoValidacion:
    errores: List[str] = field(default_factory=list)  # bloquean el registro
    alertas: List[str] = field(default_factory=list)  # revisar, pero se puede registrar
    ncf: Optional[InfoNCF] = None
    itbis_deducible: bool = True
    neto: float = 0.0

    @property
    def estado(self) -> str:
        if self.errores:
            return "ERROR"
        return "REVISAR" if self.alertas else "OK"


def validar(doc: DocumentoFiscal) -> ResultadoValidacion:
    r = ResultadoValidacion()
    if not doc.es_factura:
        return r

    # --- RNC / cédula del suplidor ---
    rnc = solo_digitos(doc.suplidor_rnc)
    if not rnc:
        r.errores.append("Falta el RNC o cédula del suplidor")
    elif len(rnc) not in (9, 11):
        r.errores.append(f"RNC/cédula con longitud inválida: {rnc}")
    elif not identificacion_valida(rnc):
        r.errores.append(f"RNC/cédula con dígito verificador incorrecto: {rnc} (posible error de lectura)")
    elif len(rnc) == 11:
        r.alertas.append("Suplidor es persona física (cédula): verificar si aplican retenciones de ITBIS/ISR")

    # --- NCF ---
    info = analizar_ncf(doc.ncf)
    r.ncf = info
    if not info.ncf:
        r.errores.append("La factura no tiene NCF: no sirve para crédito fiscal ni para el 606")
    elif not info.valido:
        r.errores.append(f"NCF con formato inválido: {info.ncf}")
    else:
        if info.prefijo in SIN_CREDITO_FISCAL:
            r.itbis_deducible = False
            r.alertas.append("Factura de consumo: el ITBIS no da crédito fiscal (se lleva al costo)")
        if doc.cliente_rnc is None and info.prefijo in ("B01", "E31"):
            r.alertas.append("Crédito fiscal sin RNC del cliente visible: confirmar que está a nombre de la empresa")

    # --- Fechas ---
    if not doc.fecha_factura:
        r.errores.append("Falta la fecha de la factura")
    elif doc.ncf_vencimiento and doc.ncf_vencimiento < doc.fecha_factura:
        r.alertas.append(f"NCF vencido ({doc.ncf_vencimiento}) a la fecha de la factura")

    # --- Cuadre de montos ---
    if doc.total is None:
        r.errores.append("No se encontró el total")
    else:
        base = doc.subtotal
        if base is None and (doc.monto_bienes is not None or doc.monto_servicios is not None):
            base = _n(doc.monto_bienes) + _n(doc.monto_servicios) - _n(doc.descuento)
        if base is not None:
            esperado = (
                _n(base) + _n(doc.itbis) + _n(doc.impuesto_selectivo) + _n(doc.propina_legal) + _n(doc.otros_impuestos)
            )
            dif = round(_n(doc.total) - esperado, 2)
            if abs(dif) > TOLERANCIA:
                r.errores.append(f"Los montos no cuadran: subtotal+impuestos = {esperado:,.2f} vs total {doc.total:,.2f}")
            if doc.itbis and doc.porcentaje_itbis:
                itbis_calc = round(_n(base) * doc.porcentaje_itbis / 100, 2)
                if abs(itbis_calc - _n(doc.itbis)) > max(TOLERANCIA, _n(base) * 0.001):
                    r.alertas.append(
                        f"ITBIS {doc.itbis:,.2f} no coincide con {doc.porcentaje_itbis:g}% de {base:,.2f} "
                        f"({itbis_calc:,.2f}); puede haber partidas exentas"
                    )
        if doc.lineas and base is not None:
            # Las líneas pueden venir sin ITBIS (suman el subtotal, con o sin el descuento) o CON el ITBIS incluido,
            # como en los recibos de caja de las ferreterías (suman el total).
            suma = round(sum(_n(l.importe) for l in doc.lineas), 2)
            margen = max(1.0, _n(base) * 0.01)
            if all(abs(suma - x) > margen for x in (_n(base), _n(base) + _n(doc.descuento), _n(doc.total))):
                r.alertas.append(f"La suma de las líneas ({suma:,.2f}) no coincide con el subtotal ({base:,.2f}) "
                                 f"ni con el total ({_n(doc.total):,.2f})")

    r.neto = round(_n(doc.total) - _n(doc.itbis_retenido) - _n(doc.isr_retenido), 2)

    if doc.moneda != "DOP" and not doc.tasa_cambio:
        r.alertas.append(f"Factura en {doc.moneda} sin tasa de cambio")
    if doc.confianza != "alta":
        r.alertas.append(f"Confianza de lectura {doc.confianza}: revisar contra el original")
    r.alertas.extend(doc.observaciones)
    return r
