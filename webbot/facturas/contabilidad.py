"""Catálogo de suplidores, empresa destino y asiento contable sugerido (formato MIG)."""

import csv
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from .esquema import DocumentoFiscal
from .validaciones import ResultadoValidacion, mayusculas_sin_acentos, solo_digitos


def normalizar(texto: Optional[str]) -> str:
    """Nombre de empresa comparable: sin tildes ni signos, en mayúsculas y sin «SRL», «SA»…"""
    texto = re.sub(r"[^A-Z0-9 ]", " ", mayusculas_sin_acentos(texto))
    texto = re.sub(r"\b(S ?A ?S|S ?R ?L|S ?A|EIRL|C POR A)\b", " ", texto)
    return re.sub(r"\s+", " ", texto).strip()


@dataclass
class Suplidor:
    codigo: str
    rnc: str
    nombre_comercial: str
    cuenta_gasto: str
    descripcion_cuenta: str
    tipo_gasto: str


def cargar_suplidores(ruta: Path) -> Dict[str, Suplidor]:
    """Lee suplidores.csv (exportado de MIG o llenado a mano). Clave: RNC."""
    if not ruta.exists():
        return {}
    catalogo = {}
    with ruta.open(encoding="utf-8-sig", newline="") as f:
        for fila in csv.DictReader(f):
            rnc = solo_digitos(fila.get("rnc"))
            if rnc:
                catalogo[rnc] = Suplidor(
                    codigo=(fila.get("codigo") or "").strip(),
                    rnc=rnc,
                    nombre_comercial=(fila.get("nombre_comercial") or "").strip(),
                    cuenta_gasto=(fila.get("cuenta_gasto") or "").strip(),
                    descripcion_cuenta=(fila.get("descripcion_cuenta") or "").strip(),
                    tipo_gasto=(fila.get("tipo_gasto") or "").strip().zfill(2) if fila.get("tipo_gasto") else "",
                )
    return catalogo


def detectar_empresa(doc: DocumentoFiscal, empresas: List[dict]) -> str:
    """Devuelve 'código - nombre' de la empresa a la que va dirigida la factura, o ''."""
    rnc = solo_digitos(doc.cliente_rnc)
    nombre = normalizar(doc.cliente_nombre)
    for e in empresas:
        if rnc and solo_digitos(e.get("rnc")) == rnc:
            return f"{e['codigo']} - {e['nombre']}"
    for e in empresas:
        n = normalizar(e["nombre"])
        if nombre and n and (n in nombre or nombre in n):
            return f"{e['codigo']} - {e['nombre']}"
    return ""


def empresa_emisora(doc: DocumentoFiscal, empresas: List[dict]) -> str:
    """Si la factura la EMITIÓ una de nuestras empresas (es una venta nuestra, no un gasto): 'código - nombre'; si no, ''."""
    rnc = solo_digitos(doc.suplidor_rnc)
    nombres = [normalizar(doc.suplidor_nombre_comercial), normalizar(doc.suplidor_razon_social)]
    for e in empresas:
        if rnc and solo_digitos(e.get("rnc")) == rnc:
            return f"{e['codigo']} - {e['nombre']}"
    for e in empresas:
        n = normalizar(e["nombre"])
        if n and any(x and (n == x or (len(n) >= 8 and (n in x or x in n))) for x in nombres):
            return f"{e['codigo']} - {e['nombre']}"
    return ""


@dataclass
class LineaAsiento:
    cuenta: str
    descripcion: str
    debito: float
    credito: float


def asiento_sugerido(
    doc: DocumentoFiscal,
    val: ResultadoValidacion,
    suplidor: Optional[Suplidor],
    cuentas: dict,
) -> List[LineaAsiento]:
    """Asiento de compra a crédito como en SCG - Registro Entradas.

    Débito gasto + Débito ITBIS en compras = Crédito proveedores (+ retenciones).
    En notas de crédito se invierte.
    """
    if not doc.es_factura or doc.total is None:
        return []
    tasa = doc.tasa_cambio if doc.moneda != "DOP" and doc.tasa_cambio else 1.0
    r2 = lambda v: round((v or 0.0) * tasa, 2)  # noqa: E731

    itbis = r2(doc.itbis)
    itbis_credito = itbis if val.itbis_deducible else 0.0
    total = r2(doc.total)
    gasto = round(total - itbis_credito, 2)
    ret_itbis, ret_isr = r2(doc.itbis_retenido), r2(doc.isr_retenido)
    proveedores = round(total - ret_itbis - ret_isr, 2)

    cuenta_gasto = (suplidor and suplidor.cuenta_gasto) or cuentas.get("gasto_por_defecto") or "PENDIENTE"
    desc_gasto = (suplidor and suplidor.descripcion_cuenta) or doc.concepto

    lineas = [
        LineaAsiento(cuentas["proveedores"], cuentas.get("proveedores_desc", "PROVEEDORES LOCALES"), 0.0, proveedores),
    ]
    if itbis_credito:
        lineas.append(LineaAsiento(cuentas["itbis_compras"], cuentas.get("itbis_compras_desc", "ITBIS EN COMPRAS"), itbis_credito, 0.0))
    lineas.append(LineaAsiento(cuenta_gasto, desc_gasto, gasto, 0.0))
    if ret_itbis:
        lineas.append(LineaAsiento(cuentas.get("itbis_retenido") or "PENDIENTE", "ITBIS RETENIDO A TERCEROS", 0.0, ret_itbis))
    if ret_isr:
        lineas.append(LineaAsiento(cuentas.get("isr_retenido") or "PENDIENTE", "ISR RETENIDO A TERCEROS", 0.0, ret_isr))

    if doc.tipo_documento == "nota_credito":
        lineas = [LineaAsiento(l.cuenta, l.descripcion, l.credito, l.debito) for l in lineas]
    return lineas
