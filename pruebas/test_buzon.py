"""Pruebas de la escucha automática de avisos bancarios (solo lectura).

Ejecutar:  python3 pruebas/test_buzon.py
Usa base de datos, recibos y configuración temporales; no toca datos reales ni
ningún buzón real (el IMAP es simulado y el servidor se levanta en un puerto libre).
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from email.message import EmailMessage
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

TMP = Path(tempfile.mkdtemp(prefix="cobro-buzon-pruebas-"))
os.environ["COBRO_DB"] = str(TMP / "cobros.db")
os.environ["COBRO_RECIBOS"] = str(TMP / "recibos")
os.environ["COBRO_CONFIG"] = str(TMP / "config.json")
shutil.copy(RAIZ / "config.ejemplo.json", TMP / "config.json")
for k in list(os.environ):
    if k.startswith("BUZON_"):
        del os.environ[k]
os.environ["BUZON_ENV"] = str(TMP / "no-existe.env")

import nucleo  # noqa: E402
import buzon_escucha as buzon  # noqa: E402

EJ = RAIZ / "ejemplos"
TOKEN = "TOKEN_PRUEBA_EJEMPLO_123"


def banorte_cuerpo(monto: str, clave: str) -> str:
    return (f"Notificacion Correo Electronico\nSPEI Recibido\nEstimado(a)\nTITULAR EJEMPLO :\nSe\n"
            f"realizo un ABONO SPEI de $               {monto} MN el\n19/DIC/2026 a\nlas 18:39:10\n"
            f"horas a la cuenta ************0000 Clave de Rastreo\n{clave}\n\nNota:\n"
            f"consulta el CEP en 'https://www.banxico.org.mx/cep/'\n")


def mime(asunto, cuerpo, remitente="Notificaciones EJEMPLO <avisos@banco-ejemplo.invalid>",
         mid="<EJEMPLO-1@banco-ejemplo.invalid>", html=False, charset="utf-8", cte=None, codificar_asunto=False) -> bytes:
    m = EmailMessage()
    m["From"] = remitente
    if codificar_asunto:
        m["Subject"] = "=?ISO-8859-1?Q?" + asunto.replace("ó", "=F3").replace(" ", "_") + "?="
    else:
        m["Subject"] = asunto
    if mid:
        m["Message-ID"] = mid
    if html:
        m.set_content(cuerpo, subtype="html", charset=charset)
    else:
        m.set_content(cuerpo, charset=charset)
    if cte:
        m.set_param  # no-op
        del m["Content-Transfer-Encoding"]
        m["Content-Transfer-Encoding"] = cte
        if cte == "base64":
            m.set_payload(base64.encodebytes(cuerpo.encode(charset)).decode())
    return m.as_bytes()


class Mensajes(unittest.TestCase):
    def test_01_texto_plano_banorte_confirma(self):
        c = nucleo.crear_cobro("250.00", "Venta EJEMPLO")
        raw = mime("Notificacion SPEI RECIBIDO", banorte_cuerpo("250.00", "MBANEJEMPLOBUZON0001"),
                   mid="<EJEMPLO-PLANO-1@banco-ejemplo.invalid>")
        r = buzon.procesar_mensaje_raw(raw, fuente="prueba")
        self.assertEqual(r["resultado"], "confirmado", r)
        self.assertEqual(r["cobro"]["referencia"], c["referencia"])
        self.assertEqual(r["aviso"]["banco"], "Banorte")
        self.assertTrue((TMP / "recibos" / f"recibo-{c['referencia']}.txt").exists())
        self.assertTrue((TMP / "recibos" / f"recibo-{c['referencia']}.json").exists())

    def test_02_html_banorte_quoted_printable_latin1(self):
        c = nucleo.crear_cobro("1480.00")
        html = (EJ / "banorte_spei_recibido_EJEMPLO.html").read_text(encoding="utf-8")
        raw = mime("Notificación SPEI RECIBIDO", html, html=True, charset="iso-8859-1",
                   mid="<EJEMPLO-HTML-1@banco-ejemplo.invalid>", codificar_asunto=True)
        self.assertIn(b"quoted-printable", raw.lower())
        d = buzon.decodificar_mensaje(raw)
        self.assertEqual(d["asunto"], "Notificación SPEI RECIBIDO")
        self.assertIn("1,480.00", d["texto"])
        r = buzon.procesar_mensaje_raw(raw)
        self.assertEqual(r["resultado"], "confirmado", r)
        self.assertEqual(r["cobro"]["referencia"], c["referencia"])
        self.assertEqual(r["aviso"]["clave_rastreo"], "CPOEJEMPLO00001")

    def test_03_base64_utf8_y_multipart(self):
        c = nucleo.crear_cobro("320.00")
        bbva = (EJ / "bbva_deposito_EJEMPLO.txt").read_text(encoding="utf-8").replace("V-107", c["referencia"])
        raw = mime("Depósito recibido EJEMPLO", bbva, remitente="BBVA EJEMPLO <avisos@bbva-ejemplo.invalid>",
                   cte="base64", mid="<EJEMPLO-B64-1@bbva-ejemplo.invalid>")
        self.assertIn(b"base64", raw.lower())
        r = buzon.procesar_mensaje_raw(raw)
        self.assertEqual(r["resultado"], "confirmado", r)
        self.assertEqual(r["cobro"]["referencia"], c["referencia"])
        self.assertEqual(r["cobro"]["metodo_cruce"], "referencia")

        c2 = nucleo.crear_cobro("150.00")
        m = EmailMessage()
        m["From"] = "Nu EJEMPLO <avisos@nu-ejemplo.invalid>"
        m["Subject"] = "¡Recibiste una transferencia! EJEMPLO"
        m["Message-ID"] = "<EJEMPLO-MULTI-1@nu-ejemplo.invalid>"
        m.set_content((EJ / "nu_deposito_EJEMPLO.txt").read_text(encoding="utf-8"))
        m.add_alternative("<p>Te enviaron $150.00 de CLIENTE EJEMPLO</p>", subtype="html")
        r = buzon.procesar_mensaje_raw(m.as_bytes())
        self.assertEqual(r["resultado"], "confirmado", r)
        self.assertEqual(r["cobro"]["referencia"], c2["referencia"])

    def test_04_correo_personal_ignorado(self):
        nucleo.crear_cobro("77.00")
        raw = mime("Cena del sábado", "Hola, ¿nos vemos a las 8? Te deposito luego lo del regalo de $77.00. EJEMPLO",
                   remitente="Amiga EJEMPLO <amiga@correo-ejemplo.invalid>", mid="<EJEMPLO-PERSONAL-1@correo-ejemplo.invalid>")
        # Menciona «deposito» y un monto, pero no es un aviso bancario: se ignora y no confirma.
        r = buzon.procesar_mensaje_raw(raw)
        self.assertEqual(r["resultado"], "ignorado", r)
        pendientes = [x for x in nucleo.listar_cobros() if x["monto"] == "77.00"]
        self.assertTrue(pendientes and all(x["estado"] == "pendiente" for x in pendientes))
        raw2 = mime("Fotos de la fiesta", "Aquí van las fotos. EJEMPLO", mid="<EJEMPLO-PERSONAL-2@correo-ejemplo.invalid>",
                    remitente="Amiga EJEMPLO <amiga@correo-ejemplo.invalid>")
        r2 = buzon.procesar_mensaje_raw(raw2)
        self.assertEqual(r2["resultado"], "ignorado")

    def test_05_spei_enviado_ignorado(self):
        nucleo.crear_cobro("250.00")
        cuerpo = (EJ / "spei_enviado_EJEMPLO.txt").read_text(encoding="utf-8")
        r = buzon.procesar_mensaje_raw(mime("Notificacion SPEI ENVIADO", cuerpo, mid="<EJEMPLO-SALE-1@banco-ejemplo.invalid>"))
        self.assertEqual(r["resultado"], "ignorado")
        self.assertIn("saliente", r["motivo"])

    def test_06_duplicado_por_message_id(self):
        c = nucleo.crear_cobro("511.11")
        raw = mime("Notificacion SPEI RECIBIDO", banorte_cuerpo("511.11", "MBANEJEMPLOBUZON0006"),
                   mid="<EJEMPLO-DUP-6@banco-ejemplo.invalid>")
        self.assertEqual(buzon.procesar_mensaje_raw(raw)["resultado"], "confirmado")
        r = buzon.procesar_mensaje_raw(raw)
        self.assertEqual(r["resultado"], "duplicado")
        # Mismo Message-ID aunque cambie el contenido (p. ej. reenviado con otra clave): tampoco se procesa.
        otro = mime("Notificacion SPEI RECIBIDO", banorte_cuerpo("511.11", "MBANEJEMPLOBUZON0006B"),
                    mid="<EJEMPLO-DUP-6@banco-ejemplo.invalid>")
        self.assertEqual(buzon.procesar_mensaje_raw(otro)["resultado"], "duplicado")
        # Sin Message-ID: se deduplica por huella del contenido.
        sin = mime("Notificacion SPEI RECIBIDO", banorte_cuerpo("999.99", "MBANEJEMPLOBUZON0006C"), mid=None)
        buzon.procesar_mensaje_raw(sin)
        self.assertEqual(buzon.procesar_mensaje_raw(sin)["resultado"], "duplicado")
        self.assertEqual(nucleo.estado_cobro(c["referencia"])["estado"], "confirmado")

    def test_07_filtro_remitentes_permitidos(self):
        nucleo.crear_cobro("612.00")
        raw = mime("Notificacion SPEI RECIBIDO", banorte_cuerpo("612.00", "MBANEJEMPLOBUZON0007"),
                   remitente="Falso EJEMPLO <avisos@otro-ejemplo.invalid>", mid="<EJEMPLO-REM-7@otro-ejemplo.invalid>")
        r = buzon.procesar_mensaje_raw(raw, remitentes_permitidos=["banco-ejemplo.invalid"])
        self.assertEqual(r["resultado"], "ignorado")
        self.assertIn("Remitente", r["motivo"])
        ok = mime("Notificacion SPEI RECIBIDO", banorte_cuerpo("612.00", "MBANEJEMPLOBUZON0007B"),
                  remitente="Banco EJEMPLO <avisos@avisos.banco-ejemplo.invalid>", mid="<EJEMPLO-REM-7B@banco-ejemplo.invalid>")
        r = buzon.procesar_mensaje_raw(ok, remitentes_permitidos=["banco-ejemplo.invalid"])
        self.assertEqual(r["resultado"], "confirmado", r)
        self.assertTrue(buzon.remitente_permitido("X <a@banco-ejemplo.invalid>", ["avisos@banco-ejemplo.invalid"]) is False)
        self.assertTrue(buzon.remitente_permitido("X <a@bancoejemplo.invalid>", ["banco-ejemplo.invalid"]) is False)

    def test_08_ambiguo_en_revision(self):
        a = nucleo.crear_cobro("733.00")
        b = nucleo.crear_cobro("733.00")
        raw = mime("Notificacion SPEI RECIBIDO", banorte_cuerpo("733.00", "MBANEJEMPLOBUZON0008"),
                   mid="<EJEMPLO-AMB-8@banco-ejemplo.invalid>")
        r = buzon.procesar_mensaje_raw(raw)
        self.assertEqual(r["resultado"], "en_revision", r)
        self.assertEqual(sorted(r["candidatos"]), sorted([a["referencia"], b["referencia"]]))


class IMAPFalso:
    """Cliente IMAP simulado: registra las llamadas y nunca debe recibir escrituras."""

    def __init__(self, mensajes):
        self.mensajes = list(mensajes)
        self.llamadas = []
        self.select_readonly = None

    def select(self, carpeta, readonly=False):
        self.llamadas.append(("select", carpeta, readonly))
        self.select_readonly = readonly
        return "OK", [str(len(self.mensajes)).encode()]

    def uid(self, comando, *args):
        self.llamadas.append(("uid", comando) + tuple(args))
        if comando.upper() == "SEARCH":
            return "OK", [b" ".join(str(i + 1).encode() for i in range(len(self.mensajes)))]
        if comando.upper() == "FETCH":
            assert "BODY.PEEK[]" in args[-1], "Debe usar BODY.PEEK[] para no marcar como leído"
            i = int(args[0]) - 1
            raw = self.mensajes[i]
            return "OK", [(f"{i+1} (UID {i+1} BODY[] {{{len(raw)}}}".encode(), raw), b")"]
        raise AssertionError(comando)

    def store(self, *a):
        raise AssertionError("No se permite modificar correos")

    def expunge(self, *a):
        raise AssertionError("No se permite borrar correos")

    def logout(self):
        self.llamadas.append(("logout",))
        return "BYE", [b""]


class IMAP(unittest.TestCase):
    def test_imap_solo_lectura_confirma_y_genera_recibo(self):
        c = nucleo.crear_cobro("845.25", "Cobro IMAP EJEMPLO")
        falso = IMAPFalso([
            mime("Fotos", "Nada que ver. EJEMPLO", mid="<EJEMPLO-IMAP-P@correo-ejemplo.invalid>"),
            mime("Notificacion SPEI ENVIADO", (EJ / "spei_enviado_EJEMPLO.txt").read_text(encoding="utf-8"),
                 mid="<EJEMPLO-IMAP-S@banco-ejemplo.invalid>"),
            mime("Notificacion SPEI RECIBIDO", banorte_cuerpo("845.25", "MBANEJEMPLOBUZONIMAP1"),
                 mid="<EJEMPLO-IMAP-1@banco-ejemplo.invalid>"),
        ])
        cfg = buzon.config_imap()
        r = buzon.revisar_buzon(cliente=falso, cfg=cfg)
        self.assertIsNone(r["error"], r)
        self.assertTrue(falso.select_readonly is True)
        self.assertIn(("select", "INBOX", True), falso.llamadas)
        self.assertEqual(r["revisados"], 3)
        self.assertEqual(r["confirmados"], 1)
        self.assertEqual(r["ignorados"], 2)
        self.assertEqual(nucleo.estado_cobro(c["referencia"])["estado"], "confirmado")
        self.assertTrue((TMP / "recibos" / f"recibo-{c['referencia']}.txt").exists())
        datos = json.loads((TMP / "recibos" / f"recibo-{c['referencia']}.json").read_text(encoding="utf-8"))
        self.assertEqual(datos["estado"], "PAGADO")
        # Segunda revisión: todo duplicado, nada se confirma dos veces.
        r2 = buzon.revisar_buzon(cliente=IMAPFalso(falso.mensajes), cfg=cfg)
        self.assertEqual(r2["duplicados"], 3)
        self.assertEqual(r2["nuevos"], 0)
        e = buzon.estado_buzon()
        self.assertIsNotNone(e["imap"]["ultima_revision"])
        self.assertGreaterEqual(e["imap"]["correos_revisados"], 6)

    def test_cli_sin_configuracion(self):
        env = dict(os.environ)
        p = subprocess.run([sys.executable, str(RAIZ / "buzon_escucha.py"), "--una-vez"], capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 2)
        p = subprocess.run([sys.executable, str(RAIZ / "buzon_escucha.py"), "--estado"], capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0)
        self.assertIn("escucha", json.loads(p.stdout))


def puerto_libre() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


class HTTP(unittest.TestCase):
    proc = None
    base = ""

    @classmethod
    def setUpClass(cls):
        cls.puerto = puerto_libre()
        cls.base = f"http://127.0.0.1:{cls.puerto}"
        env = dict(os.environ, BUZON_WEBHOOK_TOKEN=TOKEN, BUZON_IMAP_PASS="CLAVE_IMAP_EJEMPLO_NO_REAL")
        cls.proc = subprocess.Popen([sys.executable, str(RAIZ / "servidor.py"), "--puerto", str(cls.puerto)],
                                    cwd=str(RAIZ), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            try:
                urllib.request.urlopen(cls.base + "/api/salud", timeout=1).read()
                return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("El servidor de prueba no arrancó")

    @classmethod
    def tearDownClass(cls):
        if cls.proc:
            cls.proc.terminate()
            cls.proc.wait(timeout=10)

    def pedir(self, ruta, datos=None, headers=None, crudo=None, tipo="application/json"):
        h = dict(headers or {})
        cuerpo = None
        metodo = "GET"
        if datos is not None or crudo is not None:
            metodo = "POST"
            cuerpo = crudo if crudo is not None else json.dumps(datos).encode()
            h["Content-Type"] = tipo
        req = urllib.request.Request(self.base + ruta, data=cuerpo, headers=h, method=metodo)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode()
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode()

    def test_webhook_y_estado(self):
        st, cuerpo = self.pedir("/api/cobros", {"monto": "412.30", "concepto": "Webhook EJEMPLO"})
        self.assertEqual(st, 201)
        ref = json.loads(cuerpo)["referencia"]
        aviso = {"message_id": "<EJEMPLO-WH-1@banco-ejemplo.invalid>", "from": "Banorte EJEMPLO <avisos@banco-ejemplo.invalid>",
                 "subject": "Notificacion SPEI RECIBIDO", "body": banorte_cuerpo("412.30", "MBANEJEMPLOBUZONWH01")}

        # sin token -> 401
        st, _ = self.pedir("/api/buzon/webhook", aviso)
        self.assertEqual(st, 401)
        st, _ = self.pedir("/api/buzon/webhook", aviso, {"X-Buzon-Token": "otro"})
        self.assertEqual(st, 401)
        st, cuerpo = self.pedir(f"/api/cobros/{ref}")
        self.assertEqual(json.loads(cuerpo)["estado"], "pendiente")

        # token válido por X-Buzon-Token -> 200 y confirma + recibo
        st, cuerpo = self.pedir("/api/buzon/webhook", aviso, {"X-Buzon-Token": TOKEN})
        self.assertEqual(st, 200, cuerpo)
        r = json.loads(cuerpo)
        self.assertEqual(r["resultado"], "confirmado", r)
        self.assertEqual(r["cobro"]["referencia"], ref)
        for ext in ("txt", "json"):
            st, cuerpo = self.pedir(f"/recibos/{ref}.{ext}")
            self.assertEqual(st, 200)
            self.assertIn("PAGADO", cuerpo)

        # reenvío duplicado (Authorization Bearer) -> no duplica
        st, cuerpo = self.pedir("/api/buzon/webhook", aviso, {"Authorization": f"Bearer {TOKEN}"})
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(cuerpo)["resultado"], "duplicado")

        # MIME crudo por webhook
        st, cuerpo = self.pedir("/api/cobros", {"monto": "88.40"})
        ref2 = json.loads(cuerpo)["referencia"]
        raw = mime("Notificacion SPEI RECIBIDO", banorte_cuerpo("88.40", "MBANEJEMPLOBUZONWH02"),
                   mid="<EJEMPLO-WH-2@banco-ejemplo.invalid>")
        st, cuerpo = self.pedir("/api/buzon/webhook", crudo=raw, tipo="message/rfc822", headers={"X-Buzon-Token": TOKEN})
        self.assertEqual(st, 200, cuerpo)
        self.assertEqual(json.loads(cuerpo)["resultado"], "confirmado")
        st, cuerpo = self.pedir(f"/api/cobros/{ref2}")
        self.assertEqual(json.loads(cuerpo)["estado"], "confirmado")

        # SPEI enviado por webhook -> ignorado
        raw = mime("Notificacion SPEI ENVIADO", (EJ / "spei_enviado_EJEMPLO.txt").read_text(encoding="utf-8"),
                   mid="<EJEMPLO-WH-3@banco-ejemplo.invalid>")
        st, cuerpo = self.pedir("/api/buzon/webhook", crudo=raw, tipo="text/plain", headers={"X-Buzon-Token": TOKEN})
        self.assertEqual(json.loads(cuerpo)["resultado"], "ignorado")

        # estado -> 200 sin secretos
        st, cuerpo = self.pedir("/api/buzon/estado")
        self.assertEqual(st, 200)
        e = json.loads(cuerpo)
        self.assertIn(e["escucha"], ("activa", "en espera"))
        self.assertEqual(e["escucha"], "activa")
        self.assertTrue(e["webhook"]["protegido_con_token"])
        self.assertGreaterEqual(e["webhook"]["mensajes_recibidos"], 3)
        self.assertNotIn(TOKEN, cuerpo)
        self.assertNotIn("CLAVE_IMAP_EJEMPLO_NO_REAL", cuerpo)
        self.assertNotIn("/work" + "space", cuerpo)

        # la interfaz incluye el indicador
        st, cuerpo = self.pedir("/")
        self.assertEqual(st, 200)
        self.assertIn("Escucha automática", cuerpo)
        self.assertIn("Cobrar con CoDi es gratis. Pagar con CoDi es gratis.", cuerpo)


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
