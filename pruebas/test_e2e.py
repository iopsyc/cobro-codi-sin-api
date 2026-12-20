"""Pruebas end-to-end del cobro directo CoDi/SPEI sin API.

Ejecutar:  python3 pruebas/test_e2e.py
Usa una base de datos, recibos y configuración temporales; no toca los datos reales.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

TMP = Path(tempfile.mkdtemp(prefix="cobro-pruebas-"))
os.environ["COBRO_DB"] = str(TMP / "cobros.db")
os.environ["COBRO_RECIBOS"] = str(TMP / "recibos")
os.environ["COBRO_CONFIG"] = str(TMP / "config.json")
shutil.copy(RAIZ / "config.ejemplo.json", TMP / "config.json")

import nucleo  # noqa: E402
import servidor  # noqa: E402
import ai_checkout_tool as ia  # noqa: E402
from parsers.bank_email_parser import parsear_aviso  # noqa: E402
from verifiers import cep_banxico  # noqa: E402

EJ = RAIZ / "ejemplos"


def ejemplo(nombre: str) -> str:
    return (EJ / nombre).read_text(encoding="utf-8")


def aviso_banorte(monto: str, clave: str) -> str:
    return (f"Notificacion Correo Electronico\nSPEI Recibido\nEstimado(a)\nTITULAR EJEMPLO :\nSe\n"
            f"realizo un ABONO SPEI de $               {monto} MN el\n19/DIC/2026 a\nlas 18:39:10\n"
            f"horas a la cuenta ************0000 Clave de Rastreo\n{clave}\n")


class Parser(unittest.TestCase):
    def test_banorte_texto_estructura_real(self):
        a = parsear_aviso(ejemplo("banorte_spei_recibido_EJEMPLO.txt"))
        self.assertEqual(a["banco"], "Banorte")
        self.assertEqual(a["tipo"], "SPEI")
        self.assertEqual(a["monto"], "250.00")
        self.assertEqual(a["fecha"], "2026-12-19")
        self.assertEqual(a["hora"], "18:39:10")
        self.assertEqual(a["clave_rastreo"], "MBANEJEMPLO000000000001")
        self.assertEqual(a["cuenta_destino"], "************0000")
        self.assertIsNone(a["concepto"])
        self.assertTrue(a["es_deposito"])

    def test_banorte_html_miles_y_tags_partidos(self):
        a = parsear_aviso(ejemplo("banorte_spei_recibido_EJEMPLO.html"))
        self.assertEqual(a["banco"], "Banorte")
        self.assertEqual(a["monto"], "1480.00")
        self.assertEqual(a["hora"], "09:05:44")
        self.assertEqual(a["clave_rastreo"], "CPOEJEMPLO00001")

    def test_banorte_clave_con_guiones(self):
        a = parsear_aviso(aviso_banorte("1,234.56", "ABC-19/12/2026/12-000EJEMPLO"))
        self.assertEqual(a["monto"], "1234.56")
        self.assertEqual(a["clave_rastreo"], "ABC-19/12/2026/12-000EJEMPLO")

    def test_bbva(self):
        a = parsear_aviso(ejemplo("bbva_deposito_EJEMPLO.txt"))
        self.assertEqual((a["banco"], a["monto"], a["referencia"]), ("BBVA", "320.00", "1234567"))
        self.assertEqual(a["referencias_cobro"], ["V-107"])
        self.assertEqual(a["banco_ordenante"], "BBVA")

    def test_nu(self):
        a = parsear_aviso(ejemplo("nu_deposito_EJEMPLO.txt"))
        self.assertEqual((a["banco"], a["monto"], a["fecha"], a["hora"]), ("Nu", "150.00", "2026-12-19", "13:05:00"))
        self.assertEqual(a["concepto"], "Propina EJEMPLO")

    def test_mercado_pago(self):
        a = parsear_aviso(ejemplo("mercado_pago_deposito_EJEMPLO.txt"))
        self.assertEqual((a["banco"], a["monto"], a["hora"]), ("Mercado Pago", "99.50", "13:22:10"))
        self.assertEqual(a["referencias_cobro"], ["V-109"])

    def test_generico(self):
        a = parsear_aviso(ejemplo("generico_deposito_EJEMPLO.txt"))
        self.assertEqual(a["monto"], "75.00")
        self.assertEqual(a["referencias_cobro"], ["V-110"])

    def test_spei_enviado_no_es_deposito(self):
        a = parsear_aviso(ejemplo("spei_enviado_EJEMPLO.txt"))
        self.assertFalse(a["es_deposito"])


class Flujo(unittest.TestCase):
    def test_01_crear_cobro(self):
        c = nucleo.crear_cobro("250", "Corte EJEMPLO")
        self.assertRegex(c["referencia"], r"^V-\d+$")
        self.assertEqual(c["estado"], "pendiente")
        Flujo.ref = c["referencia"]

    def test_02_aviso_banorte_cruce_por_monto_y_recibo(self):
        r = nucleo.procesar_aviso_bancario(ejemplo("banorte_spei_recibido_EJEMPLO.txt"))
        self.assertEqual(r["resultado"], "confirmado", r)
        self.assertEqual(r["cobro"]["referencia"], Flujo.ref)
        self.assertEqual(r["cobro"]["metodo_cruce"], "monto")
        self.assertEqual(nucleo.estado_cobro(Flujo.ref)["estado"], "confirmado")
        txt = nucleo.leer_recibo(Flujo.ref, "txt")
        js = nucleo.leer_recibo(Flujo.ref, "json")
        self.assertIsNotNone(txt)
        self.assertIsNotNone(js)
        self.assertIn("PAGADO", txt)
        self.assertIn("MBANEJEMPLO000000000001", txt)
        self.assertIn("COMPROBANTE ELECTRÓNICO DE PAGO (CEP)", txt)
        self.assertIn(nucleo.FRASE_CODI, txt)
        self.assertIn(nucleo.CREDITO, txt)
        self.assertEqual(json.loads(js)["estado"], "PAGADO")
        self.assertTrue((Path(os.environ["COBRO_RECIBOS"]) / f"recibo-{Flujo.ref}.txt").exists())

    def test_03_aviso_duplicado_no_confirma_otro(self):
        otro = nucleo.crear_cobro("250", "Otro EJEMPLO")
        r = nucleo.procesar_aviso_bancario(ejemplo("banorte_spei_recibido_EJEMPLO.txt"))
        self.assertEqual(r["resultado"], "duplicado")
        self.assertEqual(nucleo.estado_cobro(otro["referencia"])["estado"], "pendiente")
        nucleo.cancelar_cobro(otro["referencia"])

    def test_04_cruce_por_referencia(self):
        c = nucleo.crear_cobro(320, "Pedido EJEMPLO")
        texto = ejemplo("bbva_deposito_EJEMPLO.txt").replace("V-107", c["referencia"])
        r = nucleo.procesar_aviso_bancario(texto)
        self.assertEqual(r["resultado"], "confirmado", r)
        self.assertEqual(r["cobro"]["referencia"], c["referencia"])
        self.assertEqual(r["cobro"]["metodo_cruce"], "referencia")

    def test_05_referencia_con_monto_distinto(self):
        c = nucleo.crear_cobro(500, "Monto distinto EJEMPLO")
        texto = ejemplo("bbva_deposito_EJEMPLO.txt").replace("V-107", c["referencia"]).replace("BBVAEJEMPLO000000000002", "BBVAEJEMPLO000000000099")
        r = nucleo.procesar_aviso_bancario(texto)
        self.assertEqual(r["resultado"], "monto_distinto", r)
        self.assertEqual(nucleo.estado_cobro(c["referencia"])["estado"], "revision")
        nucleo.cancelar_cobro(c["referencia"])

    def test_06_ambiguo_por_monto(self):
        a = nucleo.crear_cobro("77.00")
        b = nucleo.crear_cobro("77.00")
        r = nucleo.procesar_aviso_bancario(aviso_banorte("77.00", "MBANEJEMPLO000000000077"))
        self.assertEqual(r["resultado"], "ambiguo", r)
        self.assertEqual(nucleo.estado_cobro(a["referencia"])["estado"], "revision")
        m = nucleo.confirmar_manual(a["referencia"])
        self.assertEqual(m["estado"], "confirmado")
        self.assertIsNotNone(nucleo.leer_recibo(a["referencia"], "txt"))
        nucleo.cancelar_cobro(b["referencia"])

    def test_07_sin_cobro_y_saliente(self):
        r = nucleo.procesar_aviso_bancario(aviso_banorte("9999.00", "MBANEJEMPLO000000009999"))
        self.assertEqual(r["resultado"], "sin_cobro")
        r = nucleo.procesar_aviso_bancario(ejemplo("spei_enviado_EJEMPLO.txt"))
        self.assertEqual(r["resultado"], "ignorado")

    def test_08_cep(self):
        q = nucleo.verificar_cep(Flujo.ref)
        self.assertTrue(q["ok"])
        c = q["consulta"]
        self.assertEqual(c["portal"], "https://www.banxico.org.mx/cep/")
        self.assertEqual(c["campos"]["fecha"], "19-12-2026")
        self.assertEqual(c["campos"]["criterio"], "MBANEJEMPLO000000000001")
        self.assertEqual(c["campos"]["receptor"], "40072")
        self.assertEqual(c["campos"]["monto"], "250.00")
        # Falta el banco emisor en el aviso de Banorte: se indica como faltante.
        self.assertIn("institución emisora del pago", c["faltantes"])
        q2 = nucleo.verificar_cep(Flujo.ref, ejemplo("cep_EJEMPLO.xml"), emisor="BBVA")
        self.assertTrue(q2["consulta"]["listo_para_consultar"], q2["consulta"])
        self.assertTrue(q2["cep"]["valido"])
        self.assertTrue(q2["cotejo"]["coincide"], q2["cotejo"])
        self.assertIn("CEP registrado:   leído", nucleo.leer_recibo(Flujo.ref, "txt"))
        self.assertTrue(cep_banxico.validar_clabe("072000000000000009")["valida"])
        self.assertFalse(cep_banxico.validar_clabe("072000000000000001")["valida"])
        malo = cep_banxico.preparar_consulta_cep(fecha="ayer", clave_rastreo="X", monto="-1")
        self.assertFalse(malo["listo_para_consultar"])

    def test_09_capa_ia(self):
        r = ia.crear_cobro(150, "Propina EJEMPLO")
        self.assertTrue(r["ok"])
        self.assertIn("pesos", r["voz"])
        e = ia.estado_cobro(r["referencia"])
        self.assertEqual(e["estado"], "pendiente")
        p = ia.procesar_aviso_bancario(ejemplo("nu_deposito_EJEMPLO.txt"))
        self.assertTrue(p["ok"], p)
        self.assertIn("Pago confirmado", p["voz"])
        rec = ia.emitir_recibo(r["referencia"])
        self.assertTrue(rec["ok"])
        self.assertIn("RECIBO DE PAGO", rec["recibo_texto"])
        self.assertTrue(ia.verificar_cep(r["referencia"])["ok"])


class HTTP(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), servidor.Manejador)
        cls.puerto = cls.srv.server_address[1]
        cls.hilo = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.hilo.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def pedir(self, ruta, datos=None, metodo=None):
        url = f"http://127.0.0.1:{self.puerto}{ruta}"
        cuerpo = None
        cab = {}
        if datos is not None:
            cuerpo = json.dumps(datos).encode()
            cab["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=cuerpo, headers=cab, method=metodo or ("POST" if datos is not None else "GET"))
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode("utf-8"), r.headers.get("Content-Type")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8"), e.headers.get("Content-Type")

    def test_paginas_y_estaticos(self):
        for ruta in ("/", "/demo", "/static/app.js", "/static/estilos.css", "/static/qr-codi-ejemplo.svg",
                     "/api/salud", "/api/config", "/api/cobros", "/api/avisos", "/api/ejemplos", "/api/herramientas"):
            st, cuerpo, _ = self.pedir(ruta)
            self.assertEqual(st, 200, ruta)
        st, html, _ = self.pedir("/")
        self.assertIn("Cobrar con CoDi es gratis. Pagar con CoDi es gratis.", html)
        self.assertIn("Jazmín Calderón · Human Aurora AI Lab en colaboración con RYA", html)
        for prohibido in ("JAZZ" + "MINIA", "/work" + "space", "Gr" + "ok", "compo" + "sitora"):
            self.assertNotIn(prohibido, html)

    def test_flujo_http_completo(self):
        st, cuerpo, _ = self.pedir("/api/cobros", {"monto": "412.30", "concepto": "HTTP EJEMPLO"})
        self.assertEqual(st, 201)
        ref = json.loads(cuerpo)["referencia"]
        st, cuerpo, _ = self.pedir(f"/cobro/{ref}")
        self.assertEqual(st, 200)
        st, cuerpo, _ = self.pedir(f"/api/cobros/{ref}")
        self.assertEqual(json.loads(cuerpo)["estado"], "pendiente")
        st, cuerpo, _ = self.pedir(f"/recibos/{ref}.txt")
        self.assertEqual(st, 404)
        st, cuerpo, _ = self.pedir("/api/avisos", {"texto": aviso_banorte("412.30", "MBANEJEMPLO000000000412")})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(cuerpo)["resultado"], "confirmado")
        st, cuerpo, _ = self.pedir(f"/api/cobros/{ref}")
        self.assertEqual(json.loads(cuerpo)["estado"], "confirmado")
        for ruta, frag in ((f"/recibos/{ref}.txt", "PAGADO"), (f"/recibos/{ref}.json", "\"PAGADO\""), (f"/recibo/{ref}", "Recibo")):
            st, cuerpo, _ = self.pedir(ruta)
            self.assertEqual(st, 200, ruta)
            self.assertIn(frag, cuerpo)
        st, cuerpo, _ = self.pedir(f"/api/cep/{ref}")
        self.assertEqual(st, 200)
        st, cuerpo, _ = self.pedir(f"/api/cep/{ref}", {"contenido": ejemplo("cep_EJEMPLO.xml").replace("250.00", "412.30"), "emisor": "BBVA"})
        self.assertEqual(st, 200)
        self.assertTrue(json.loads(cuerpo)["cep"]["valido"])
        st, _, _ = self.pedir("/api/cobros", {"monto": "abc"})
        self.assertEqual(st, 400)
        st, _, _ = self.pedir("/no-existe")
        self.assertEqual(st, 404)
        st, _, _ = self.pedir("/static/../nucleo.py")
        self.assertEqual(st, 404)


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)

