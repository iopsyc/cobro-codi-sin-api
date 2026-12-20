"""Servidor web local del cobro directo CoDi/SPEI (solo biblioteca estándar).

Uso:  python3 servidor.py            (http://127.0.0.1:8765)
      python3 servidor.py --puerto 9000 --host 0.0.0.0
"""
from __future__ import annotations

import argparse
import hmac
import html
import os
import json
import mimetypes
import re
import sys
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import nucleo
import buzon_escucha

BASE = Path(__file__).resolve().parent
STATIC = BASE / "static"
EJEMPLOS = BASE / "ejemplos"


def _ejemplos() -> list[dict]:
    nombres = {
        "banorte_spei_recibido_EJEMPLO.txt": "Banorte · SPEI Recibido (texto, $250.00)",
        "banorte_spei_recibido_EJEMPLO.html": "Banorte · SPEI Recibido (HTML, $1,480.00)",
        "bbva_deposito_EJEMPLO.txt": "BBVA · con referencia V-107 ($320.00)",
        "nu_deposito_EJEMPLO.txt": "Nu · transferencia recibida ($150.00)",
        "mercado_pago_deposito_EJEMPLO.txt": "Mercado Pago · con referencia V-109 ($99.50)",
        "generico_deposito_EJEMPLO.txt": "Genérico · con referencia V-110 ($75.00)",
        "spei_enviado_EJEMPLO.txt": "SPEI ENVIADO (no es depósito, se ignora)",
    }
    out = []
    for f in sorted(EJEMPLOS.glob("*EJEMPLO*")):
        if f.suffix == ".xml":
            continue
        out.append({"archivo": f.name, "nombre": nombres.get(f.name, f.name)})
    return out


def _recibo_html(txt: str) -> str:
    """Convierte el recibo .txt en una lista legible en celular (el .txt se conserva tal cual)."""
    out = []
    for linea in txt.splitlines():
        l = linea.rstrip()
        if not l or set(l) <= {"=", "-"}:
            continue
        if ":" in l and not l.startswith("http"):
            k, v = l.split(":", 1)
            if k.strip().startswith("Portal oficial"):
                v = l.split("Portal oficial:", 1)[1]
            out.append(f'<div class="rr"><dt>{html.escape(k.strip())}</dt><dd>{html.escape(v.strip())}</dd></div>')
        elif l.isupper() or l.startswith("RECIBO DE PAGO"):
            out.append(f'<div class="rt">{html.escape(l.strip())}</div>')
        else:
            out.append(f'<div class="rp">{html.escape(l.strip())}</div>')
    return "".join(out)


def _vista_recibo(ref: str) -> str | None:
    txt = nucleo.leer_recibo(ref, "txt")
    if txt is None:
        return None
    js = nucleo.leer_recibo(ref, "json")
    datos = json.loads(js) if js else {}
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Recibo {html.escape(ref)}</title>
<link rel="stylesheet" href="/static/estilos.css"></head>
<body class="recibo-pagina">
<main class="recibo-hoja">
<div class="recibo-sello">PAGADO</div>
<h1>Recibo {html.escape(ref)}</h1>
<p class="muted">{html.escape(str(datos.get('negocio') or ''))}</p>
<dl class="recibo-lista">{_recibo_html(txt)}</dl>
<div class="acciones no-imprimir">
<button onclick="window.print()" class="btn primario">Imprimir / Guardar PDF</button>
<a class="btn" href="/recibos/{html.escape(ref)}.txt" download>Descargar .txt</a>
<a class="btn" href="/recibos/{html.escape(ref)}.json" download>Descargar .json</a>
<a class="btn" href="/cobro/{html.escape(ref)}">Volver al cobro</a>
</div>
</main></body></html>"""


class Manejador(BaseHTTPRequestHandler):
    server_version = "CobroDirecto/0.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.log_date_time_string(), fmt % args))

    # ---------------------------------------------------------- utilidades
    def _enviar(self, codigo: int, cuerpo, tipo="application/json; charset=utf-8", extra=None):
        if isinstance(cuerpo, (dict, list)):
            cuerpo = json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")
        elif isinstance(cuerpo, str):
            cuerpo = cuerpo.encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", tipo)
        self.send_header("Content-Length", str(len(cuerpo)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(cuerpo)

    def _json_entrada(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        if n > 2_000_000:
            raise ValueError("Contenido demasiado grande.")
        crudo = self.rfile.read(n).decode("utf-8", errors="replace")
        if "application/json" in (self.headers.get("Content-Type") or ""):
            return json.loads(crudo or "{}")
        return {"texto": crudo}

    def _archivo(self, ruta: Path):
        if not ruta.is_file():
            return self._enviar(404, {"error": "No encontrado"})
        tipo = mimetypes.guess_type(str(ruta))[0] or "application/octet-stream"
        if tipo.startswith("text/") or tipo in ("application/javascript", "image/svg+xml", "application/json"):
            tipo += "; charset=utf-8"
        self._enviar(200, ruta.read_bytes(), tipo)

    # ---------------------------------------------------------- GET
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        ruta = urlparse(self.path).path
        if ruta in ("/", "/index.html"):
            return self._archivo(STATIC / "index.html")
        if ruta.startswith("/cobro/") or ruta == "/demo":
            return self._archivo(STATIC / "index.html")
        if ruta.startswith("/static/"):
            nombre = ruta[len("/static/"):]
            if "/" in nombre or ".." in nombre:
                return self._enviar(404, {"error": "No encontrado"})
            destino = STATIC / nombre
            return self._archivo(destino)
        if ruta == "/api/buzon/estado":
            return self._enviar(200, buzon_escucha.estado_buzon())
        if ruta == "/api/salud":
            return self._enviar(200, {"ok": True, "hora": datetime.now(nucleo.TZ).isoformat(timespec="seconds")})
        if ruta == "/api/config":
            cfg = dict(nucleo.cargar_config())
            cfg["frase_codi"] = nucleo.FRASE_CODI
            cfg["credito"] = nucleo.CREDITO
            return self._enviar(200, cfg)
        if ruta == "/api/cobros":
            return self._enviar(200, {"cobros": nucleo.listar_cobros()})
        m = re.fullmatch(r"/api/cobros/(V-\d{1,6})", ruta, re.I)
        if m:
            c = nucleo.estado_cobro(m.group(1))
            return self._enviar(200, c) if c else self._enviar(404, {"error": "No existe ese cobro"})
        if ruta == "/api/avisos":
            return self._enviar(200, {"avisos": nucleo.listar_avisos()})
        if ruta == "/api/ejemplos":
            return self._enviar(200, {"ejemplos": _ejemplos()})
        m = re.fullmatch(r"/api/ejemplos/([\w.\-]+)", ruta)
        if m and ".." not in m.group(1):
            f = EJEMPLOS / m.group(1)
            if f.is_file():
                return self._enviar(200, {"archivo": f.name, "texto": f.read_text(encoding="utf-8")})
            return self._enviar(404, {"error": "No existe ese ejemplo"})
        m = re.fullmatch(r"/api/cep/(V-\d{1,6})", ruta, re.I)
        if m:
            r = nucleo.verificar_cep(m.group(1))
            return self._enviar(200 if r.get("ok") else 404, r)
        m = re.fullmatch(r"/recibos/(V-\d{1,6})\.(txt|json)", ruta, re.I)
        if m:
            t = nucleo.leer_recibo(m.group(1), m.group(2).lower())
            if t is None:
                return self._enviar(404, {"error": "Todavía no hay recibo para ese cobro"})
            tipo = "text/plain; charset=utf-8" if m.group(2).lower() == "txt" else "application/json; charset=utf-8"
            return self._enviar(200, t, tipo, {"Content-Disposition": f'attachment; filename="recibo-{m.group(1).upper()}.{m.group(2).lower()}"'})
        m = re.fullmatch(r"/recibo/(V-\d{1,6})", ruta, re.I)
        if m:
            v = _vista_recibo(m.group(1).upper())
            return self._enviar(200, v, "text/html; charset=utf-8") if v else self._enviar(404, "Todavía no hay recibo para ese cobro", "text/plain; charset=utf-8")
        if ruta == "/api/herramientas":
            import ai_checkout_tool
            return self._enviar(200, {"herramientas": ai_checkout_tool.HERRAMIENTAS})
        return self._enviar(404, {"error": "No encontrado"})

    # ---------------------------------------------------------- POST
    def do_POST(self):
        ruta = urlparse(self.path).path
        if ruta == "/api/config/qr":
            return self._subir_qr()
        if ruta == "/api/buzon/webhook":
            return self._webhook_buzon()
        try:
            datos = self._json_entrada()
        except Exception:
            return self._enviar(400, {"error": "JSON inválido"})
        if ruta == "/api/cobros":
            try:
                c = nucleo.crear_cobro(datos.get("monto"), datos.get("concepto"))
            except ValueError as e:
                return self._enviar(400, {"error": str(e)})
            return self._enviar(201, c)
        if ruta == "/api/avisos":
            texto = datos.get("texto") or ""
            if not texto.strip() and datos.get("ejemplo"):
                f = EJEMPLOS / Path(str(datos["ejemplo"])).name
                if f.is_file():
                    texto = f.read_text(encoding="utf-8")
            if not texto.strip():
                return self._enviar(400, {"error": "Pega el texto del correo del banco."})
            return self._enviar(200, nucleo.procesar_aviso_bancario(texto))
        m = re.fullmatch(r"/api/cobros/(V-\d{1,6})/(confirmar|cancelar)", ruta, re.I)
        if m:
            ref = m.group(1)
            c = nucleo.confirmar_manual(ref) if m.group(2) == "confirmar" else nucleo.cancelar_cobro(ref)
            return self._enviar(200, c) if c else self._enviar(404, {"error": "No existe ese cobro"})
        m = re.fullmatch(r"/api/cobros/(V-\d{1,6})/recibo", ruta, re.I)
        if m:
            r = nucleo.emitir_recibo(m.group(1))
            return self._enviar(200 if r.get("ok") else 409, r)
        m = re.fullmatch(r"/api/cep/(V-\d{1,6})", ruta, re.I)
        if m:
            r = nucleo.verificar_cep(m.group(1), datos.get("contenido") or None, datos.get("emisor") or None)
            return self._enviar(200 if r.get("ok") else 404, r)
        if ruta == "/api/config":
            return self._enviar(200, nucleo.guardar_config(datos))
        return self._enviar(404, {"error": "No encontrado"})

    def _token_buzon_valido(self) -> bool:
        esperado = os.environ.get("BUZON_WEBHOOK_TOKEN", "")
        if not esperado:
            return True
        recibido = (self.headers.get("X-Buzon-Token") or "").strip()
        auth = (self.headers.get("Authorization") or "").strip()
        if not recibido and auth.lower().startswith("bearer "):
            recibido = auth[7:].strip()
        return hmac.compare_digest(recibido.encode("utf-8"), esperado.encode("utf-8"))

    def _webhook_buzon(self):
        """Recibe un aviso bancario reenviado (JSON o MIME crudo) y lo procesa con el filtro estricto."""
        if not self._token_buzon_valido():
            return self._enviar(401, {"error": "Token del buzón inválido o ausente."})
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return self._enviar(400, {"error": "Mensaje vacío."})
        if n > 2_000_000:
            return self._enviar(413, {"error": "Mensaje demasiado grande."})
        crudo = self.rfile.read(n)
        tipo = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        message_id = None
        remitentes = None
        if tipo == "application/json" or (not tipo and crudo.lstrip()[:1] == b"{"):
            try:
                datos = json.loads(crudo.decode("utf-8"))
            except Exception:
                return self._enviar(400, {"error": "JSON inválido"})
            if not isinstance(datos, dict):
                return self._enviar(400, {"error": "Se espera un objeto JSON."})
            if datos.get("raw"):
                crudo = str(datos["raw"]).encode("utf-8")
                message_id = str(datos.get("message_id") or "").strip() or None
            else:
                if not any(str(datos.get(k) or "").strip() for k in ("subject", "body", "texto")):
                    return self._enviar(400, {"error": "Falta el asunto o el cuerpo del aviso."})
                crudo, message_id = buzon_escucha.construir_raw_desde_json(datos)
            if isinstance(datos.get("remitentes_permitidos"), list):
                remitentes = [str(x) for x in datos["remitentes_permitidos"]]
        r = buzon_escucha.procesar_mensaje_raw(crudo, fuente="webhook", remitentes_permitidos=remitentes,
                                              message_id=message_id)
        buzon_escucha.registrar_webhook(r.get("resultado"))
        return self._enviar(200, r)

    def _subir_qr(self):
        """Guarda la imagen del QR CoDi del banco del negocio (PNG/JPG/SVG/WEBP)."""
        n = int(self.headers.get("Content-Length") or 0)
        tipo = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/svg+xml": ".svg", "image/webp": ".webp"}.get(tipo)
        if not ext or n <= 0 or n > 5_000_000:
            return self._enviar(400, {"error": "Sube una imagen PNG, JPG, WEBP o SVG de hasta 5 MB."})
        contenido = self.rfile.read(n)
        destino = STATIC / f"qr-negocio{ext}"
        for viejo in STATIC.glob("qr-negocio.*"):
            viejo.unlink()
        destino.write_bytes(contenido)
        cfg = nucleo.guardar_config({"qr_imagen": f"/static/{destino.name}"})
        return self._enviar(200, cfg)


def main():
    ap = argparse.ArgumentParser(description="Cobro directo CoDi/SPEI sin APIs")
    ap.add_argument("--puerto", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    srv = ThreadingHTTPServer((a.host, a.puerto), Manejador)
    print(f"Cobro directo listo en http://{a.host}:{a.puerto}  (Ctrl+C para detener)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        print("Servidor detenido.", flush=True)


if __name__ == "__main__":
    main()

