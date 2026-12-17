"""Genera el Excel de resultados: una hoja con los campos de MIG, asientos, líneas y descartes."""

from pathlib import Path
from typing import List

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .validaciones import TIPOS_GASTO_606

COLOR_ESTADO = {"OK": "C6EFCE", "REVISAR": "FFEB9C", "ERROR": "FFC7CE", "DUPLICADA": "FFC7CE"}
FMT_MONTO = "#,##0.00"


def _hoja(wb, titulo, encabezados, filas, montos=()):
    ws = wb.create_sheet(titulo)
    ws.append(encabezados)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="1F4E78")
        c.alignment = Alignment(vertical="center", wrap_text=True)
    for fila in filas:
        ws.append(fila)
    for i, h in enumerate(encabezados, start=1):
        letra = get_column_letter(i)
        ancho = max([len(str(h))] + [len(str(f[i - 1] or "")) for f in filas[:200]])
        ws.column_dimensions[letra].width = min(max(10, ancho + 2), 60)
        if h in montos:
            for c in ws[letra][1:]:
                c.number_format = FMT_MONTO
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    if "Estado" in encabezados:
        col = encabezados.index("Estado")
        for fila in ws.iter_rows(min_row=2):
            color = COLOR_ESTADO.get(str(fila[col].value))
            if color:
                fila[col].fill = PatternFill("solid", fgColor=color)
    return ws


def exportar_excel(resultados: List[dict], ruta: Path) -> None:
    wb = Workbook()
    wb.remove(wb.active)
    es_compra = lambda r: r.get("doc") and r["doc"].es_factura and r.get("estado") != "VENTA PROPIA"  # noqa: E731
    facturas = [r for r in resultados if es_compra(r)]
    otros = [r for r in resultados if not es_compra(r)]

    # --- Hoja 1: campos de la pantalla SCP - Créditos de MIG ---
    enc = [
        "Archivo", "Estado", "Empresa", "Cod. Suplidor", "Representante", "Nombre Comercial", "R.N.C",
        "Moneda", "Tasa", "Numero", "Tipo Comprobante", "Numero NCF", "NCF Completo", "Fecha Factura",
        "Vence NCF", "Condicion", "Tipo Gasto", "Monto Bienes", "Monto Servicios", "Sub. Total",
        "Descuento", "Imp. Selectivo", "Propina", "Otros Impuestos", "% ITBIS", "ITBIS",
        "ITBIS Retenido", "ISR Retenido", "Neto", "ITBIS Llevado al Costo", "Concepto", "Errores", "Alertas",
    ]
    filas = []
    for r in facturas:
        d, v, s = r["doc"], r["validacion"], r.get("suplidor")
        tg = (s and s.tipo_gasto) or d.tipo_gasto_606 or ""
        filas.append([
            r["archivo"], r["estado"], r.get("empresa", ""), s.codigo if s else "NO REGISTRADO",
            d.suplidor_razon_social or d.suplidor_nombre_comercial, d.suplidor_nombre_comercial or d.suplidor_razon_social,
            r["rnc"], d.moneda, d.tasa_cambio or (1.0 if d.moneda == "DOP" else None), d.numero_factura,
            v.ncf.descripcion if v.ncf else "", v.ncf.secuencia if v.ncf else "", v.ncf.ncf if v.ncf else "",
            d.fecha_factura, d.ncf_vencimiento, d.condicion_pago,
            f"{tg} - {TIPOS_GASTO_606.get(tg, '')}" if tg else "",
            d.monto_bienes, d.monto_servicios, d.subtotal, d.descuento, d.impuesto_selectivo, d.propina_legal,
            d.otros_impuestos, d.porcentaje_itbis, d.itbis, d.itbis_retenido, d.isr_retenido, v.neto,
            "SI" if not v.itbis_deducible else "NO", d.concepto, " | ".join(v.errores), " | ".join(v.alertas),
        ])
    _hoja(wb, "MIG Creditos", enc, filas, montos={
        "Monto Bienes", "Monto Servicios", "Sub. Total", "Descuento", "Imp. Selectivo", "Propina",
        "Otros Impuestos", "ITBIS", "ITBIS Retenido", "ISR Retenido", "Neto",
    })

    # --- Hoja 2: asiento sugerido (SCG - Registro Entradas) ---
    filas = []
    for r in facturas:
        nombre = r["doc"].suplidor_nombre_comercial or r["doc"].suplidor_razon_social
        for l in r.get("asiento", []):
            filas.append([r["archivo"], r["estado"], r["validacion"].ncf.ncf if r["validacion"].ncf else "",
                          l.cuenta, l.descripcion, nombre, "00000", l.debito, l.credito])
    _hoja(wb, "Asientos", ["Archivo", "Estado", "NCF", "Cuenta", "Descripcion", "Suplidor", "Centro Costo",
                           "Debito", "Credito"], filas, montos={"Debito", "Credito"})

    # --- Hoja 3: detalle de líneas ---
    filas = []
    for r in facturas:
        for l in r["doc"].lineas:
            filas.append([r["archivo"], l.descripcion, l.cantidad, l.precio_unitario, l.importe,
                          "Servicio" if l.es_servicio else "Bien"])
    _hoja(wb, "Lineas", ["Archivo", "Descripcion", "Cantidad", "Precio Unitario", "Importe", "Tipo"], filas,
          montos={"Precio Unitario", "Importe"})

    # --- Hoja 4: documentos que no son factura o que fallaron ---
    filas = [[r["archivo"], r["estado"], r["doc"].tipo_documento if r.get("doc") else "",
              (r["validacion"].errores[0] if r.get("estado") == "VENTA PROPIA" else r["doc"].motivo_clasificacion)
              if r.get("doc") else r.get("error", "")] for r in otros]
    _hoja(wb, "No Facturas", ["Archivo", "Estado", "Tipo", "Motivo"], filas)

    ruta.parent.mkdir(parents=True, exist_ok=True)
    wb.save(ruta)
