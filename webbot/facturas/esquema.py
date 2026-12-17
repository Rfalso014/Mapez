"""Esquema de datos que Claude devuelve por cada documento analizado.

Todos los campos son obligatorios pero aceptan null: así el modelo siempre
responde con la misma forma y deja en null lo que no aparece en el documento.
"""

from typing import List, Literal, Optional

from pydantic import BaseModel, Field

TipoDocumento = Literal[
    "factura_credito_fiscal",  # B01 / E31
    "factura_consumo",  # B02 / E32
    "nota_credito",  # B04 / E34
    "nota_debito",  # B03 / E33
    "comprobante_compras",  # B11 / E41
    "gastos_menores",  # B13 / E43
    "regimen_especial",  # B14 / E44
    "gubernamental",  # B15 / E45
    "factura_sin_ncf",  # factura sin comprobante fiscal
    "cotizacion",
    "conduce",
    "recibo_pago",
    "estado_cuenta",
    "orden_compra",
    "otro",
]

TipoGasto606 = Literal[
    "01",  # Gastos de personal
    "02",  # Gastos por trabajos, suministros y servicios
    "03",  # Arrendamientos
    "04",  # Gastos de activos fijos
    "05",  # Gastos de representación
    "06",  # Otras deducciones admitidas
    "07",  # Gastos financieros
    "08",  # Gastos extraordinarios
    "09",  # Compras y gastos que formarán parte del costo de venta
    "10",  # Adquisiciones de activos
    "11",  # Gastos de seguros
]


class LineaFactura(BaseModel):
    descripcion: str
    cantidad: Optional[float]
    precio_unitario: Optional[float]
    importe: Optional[float] = Field(description="Importe de la línea tal como aparece (algunos recibos lo dan con el ITBIS incluido)")
    es_servicio: bool = Field(description="true si es un servicio, false si es un bien")


class DocumentoFiscal(BaseModel):
    # --- Clasificación ---
    es_factura: bool = Field(
        description="true solo si es una factura o comprobante fiscal que respalda una compra o gasto"
    )
    tipo_documento: TipoDocumento
    confianza: Literal["alta", "media", "baja"]
    motivo_clasificacion: str = Field(description="Una frase explicando por qué se clasificó así")

    # --- Suplidor (quien emite) ---
    suplidor_nombre_comercial: Optional[str]
    suplidor_razon_social: Optional[str]
    suplidor_rnc: Optional[str] = Field(description="RNC (9 dígitos) o cédula (11 dígitos), solo dígitos")
    suplidor_direccion: Optional[str]
    suplidor_telefono: Optional[str]

    # --- Cliente (a quien se factura) ---
    cliente_nombre: Optional[str]
    cliente_rnc: Optional[str] = Field(description="Solo dígitos")

    # --- Identificación ---
    numero_factura: Optional[str] = Field(description="Número interno de factura del suplidor")
    ncf: Optional[str] = Field(description="NCF o e-NCF completo, ej. B0100001234 o E310000000123")
    ncf_vencimiento: Optional[str] = Field(description="Fecha de vencimiento del NCF, AAAA-MM-DD")
    ncf_modificado: Optional[str] = Field(description="NCF afectado, solo para notas de crédito o débito")
    fecha_factura: Optional[str] = Field(description="AAAA-MM-DD")
    fecha_vencimiento_pago: Optional[str] = Field(description="AAAA-MM-DD")
    condicion_pago: Literal["credito", "contado", "desconocido"]
    moneda: Literal["DOP", "USD", "EUR", "otra"]
    tasa_cambio: Optional[float]

    # --- Montos (en la moneda de la factura) ---
    monto_bienes: Optional[float]
    monto_servicios: Optional[float]
    descuento: Optional[float]
    subtotal: Optional[float] = Field(description="Base imponible antes de ITBIS, ya restado el descuento")
    impuesto_selectivo: Optional[float]
    propina_legal: Optional[float]
    otros_impuestos: Optional[float]
    porcentaje_itbis: Optional[float] = Field(description="18, 16, 0, etc.")
    itbis: Optional[float]
    itbis_retenido: Optional[float]
    isr_retenido: Optional[float]
    total: Optional[float] = Field(description="Total a pagar que figura en el documento")

    # --- Sugerencias para el registro ---
    tipo_gasto_606: Optional[TipoGasto606]
    concepto: str = Field(description="Resumen breve de lo comprado, en mayúsculas, máx. 80 caracteres")
    lineas: List[LineaFactura]
    observaciones: List[str] = Field(
        description="Problemas detectados: ilegible, tachaduras, datos faltantes, sellos de pagado, etc."
    )
