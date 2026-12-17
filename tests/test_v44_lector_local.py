"""Pruebas del lector de facturas SIN IA (v4.4, `webbot/facturas/lector_local.py`): del texto que da el OCR a los datos
de la factura, el código QR de la e-CF, el XML de e-CF y dos fotos leídas de verdad con el OCR (las del «MIG de prueba»,
inventadas).  Nada sale de esta PC.
"""

import importlib.util
import os
import sys
import unittest

RAIZ = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if RAIZ not in sys.path:
    sys.path.insert(0, RAIZ)

from webbot.facturas import lector_local as L  # noqa: E402
from webbot.facturas.validaciones import validar  # noqa: E402

PROPIOS = {"131999999": "EMPRESA DEMO SRL"}
FOTOS = os.path.join(RAIZ, "instalador", "MIG de prueba", "Facturas de prueba")
HAY_OCR = importlib.util.find_spec("rapidocr_onnxruntime") is not None

FACTURA = """FERRETERIA DEMO SRL
C/ Principal No. 5, Santiago
RNC: 401000008
FACTURA DE CREDITO FISCAL
NCF: B0100000123
Fecha: 30/11/2026
Factura No.: 002422
Cliente: EMPRESA DEMO SRL
RNC Cliente: 131999999
CEMENTO GRIS 10 1,000.00
SUBTOTAL 1,000.00
ITBIS 18% 180.00
TOTAL RD$ 1,180.00"""


def leer_texto(texto, qr=None):
    return L.interpretar(texto.splitlines(), qr, PROPIOS.keys(), PROPIOS)


class TestTexto(unittest.TestCase):
    def test_factura_de_credito_fiscal(self):
        d = leer_texto(FACTURA)
        self.assertTrue(d.es_factura)
        self.assertEqual((d.suplidor_rnc, d.cliente_rnc, d.cliente_nombre), ("401000008", "131999999", "EMPRESA DEMO SRL"))
        self.assertEqual((d.ncf, d.fecha_factura, d.numero_factura), ("B0100000123", "2026-11-30", "002422"))
        self.assertEqual((d.subtotal, d.itbis, d.total, d.porcentaje_itbis), (1000.0, 180.0, 1180.0, 18.0))
        self.assertEqual(d.moneda, "DOP")
        self.assertEqual(d.confianza, "media", "sin QR y con el NCF una sola vez: hay que compararla con el papel")
        self.assertEqual(validar(d).estado, "REVISAR")

    def test_si_el_encabezado_es_nuestro_es_una_venta(self):
        d = leer_texto(FACTURA.replace("RNC: 401000008", "RNC: 131999999").replace("RNC Cliente: 131999999", "RNC Cliente: 401000008"))
        self.assertEqual((d.suplidor_rnc, d.cliente_rnc), ("131999999", "401000008"))
        self.assertEqual(d.suplidor_nombre_comercial, "EMPRESA DEMO SRL")

    def test_cotizacion_no_es_factura(self):
        d = leer_texto(FACTURA.replace("FACTURA DE CREDITO FISCAL", "COTIZACION").replace("NCF: B0100000123\n", ""))
        self.assertFalse(d.es_factura)
        self.assertEqual(d.tipo_documento, "cotizacion")

    def test_en_dolares(self):
        self.assertEqual(leer_texto(FACTURA.replace("TOTAL RD$", "TOTAL US$")).moneda, "USD")

    def test_montos_que_no_cuadran_se_avisan(self):
        d = leer_texto(FACTURA.replace("TOTAL RD$ 1,180.00", "TOTAL RD$ 1,990.00").replace("ITBIS 18% 180.00", "ITBIS 18% 150.00"))
        self.assertTrue(any("no cuadren" in o or "revisar los montos" in o for o in d.observaciones), d.observaciones)

    def test_el_qr_de_la_ecf_manda(self):
        url = ("https://ecf.dgii.gov.do/ecf/ConsultaTimbre?RncEmisor=401000008&RncComprador=131999999&ENCF=E310000000777"
               "&FechaEmision=30-11-2026&MontoTotal=1180.00&FechaFirma=30-11-2026%2010:00:00&CodigoSeguridad=AbC123")
        qr = L._datos_qr(url)
        self.assertEqual(qr["encf"], "E310000000777")
        self.assertEqual(qr["total"], 1180.0)
        d = leer_texto(FACTURA, qr)
        self.assertEqual(d.ncf, "E310000000777")
        self.assertEqual(d.confianza, "alta")
        self.assertTrue(any("no coincide con el del código QR" in o for o in d.observaciones))
        en_texto = L._datos_qr("RNC Emisor: 401-00000-8\nENCF: E310000000777\nMonto Total: 1,180.00")
        self.assertEqual((en_texto["rnc_emisor"], en_texto["encf"], en_texto["total"]), ("401000008", "E310000000777", 1180.0))
        self.assertIsNone(L._datos_qr("https://ejemplo.com/otra-cosa"))


class TestXml(unittest.TestCase):
    XML = b"""<?xml version="1.0" encoding="utf-8"?><ECF><Encabezado>
      <IdDoc><eNCF>E310000000123</eNCF><TipoPago>2</TipoPago></IdDoc>
      <Emisor><RNCEmisor>401000008</RNCEmisor><RazonSocialEmisor>FERRETERIA DEMO SRL</RazonSocialEmisor>
        <FechaEmision>30-11-2026</FechaEmision></Emisor>
      <Comprador><RNCComprador>131999999</RNCComprador><RazonSocialComprador>EMPRESA DEMO SRL</RazonSocialComprador></Comprador>
      <Totales><MontoGravadoTotal>1000.00</MontoGravadoTotal><TotalITBIS>180.00</TotalITBIS><MontoTotal>1180.00</MontoTotal></Totales>
    </Encabezado></ECF>"""

    def test_xml_exacto(self):
        d = L.leer_xml(self.XML)
        self.assertEqual((d.ncf, d.suplidor_rnc, d.cliente_rnc, d.fecha_factura), ("E310000000123", "401000008", "131999999", "2026-11-30"))
        self.assertEqual((d.subtotal, d.itbis, d.total, d.porcentaje_itbis), (1000.0, 180.0, 1180.0, 18.0))
        self.assertEqual((d.confianza, d.condicion_pago), ("alta", "credito"))
        self.assertEqual(validar(d).estado, "OK")

    def test_xml_que_no_es_ecf(self):
        with self.assertRaises(L.ErrorLectura):
            L.leer_xml(b"<otra><cosa>1</cosa></otra>")


@unittest.skipUnless(HAY_OCR and os.path.isdir(FOTOS), "sin el OCR (rapidocr) o sin las fotos de prueba")
class TestFotosDeVerdad(unittest.TestCase):
    """El OCR de verdad sobre dos fotos inventadas del «MIG de prueba» (tarda unos segundos cada una)."""

    def leer(self, prefijo):
        nombre = next(n for n in sorted(os.listdir(FOTOS)) if n.startswith(prefijo))
        return L.leer(os.path.join(FOTOS, nombre), PROPIOS.keys(), PROPIOS)

    def test_ecf_con_qr(self):
        d = self.leer("03_")
        self.assertEqual((d.ncf, d.cliente_rnc, d.fecha_factura), ("E310000001349", "131999999", "2026-11-21"))
        self.assertEqual((d.subtotal, d.itbis, d.total), (13300.0, 2394.0, 15694.0))
        self.assertEqual(d.confianza, "alta")
        self.assertEqual(validar(d).estado, "OK")

    def test_venta_de_nuestra_empresa(self):
        d = self.leer("18_")
        self.assertEqual((d.suplidor_rnc, d.ncf, d.total), ("131999999", "B0100002385", 17700.0))


if __name__ == "__main__":
    unittest.main()
