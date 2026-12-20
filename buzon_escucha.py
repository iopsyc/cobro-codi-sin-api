"""Escucha automática de avisos bancarios de depósito (SOLO LECTURA).

Lee el buzón dedicado donde llegan los avisos SPEI/CoDi del banco y confirma
los cobros abiertos en automático, sin APIs de pago y sin tocar el banco.
El dinero nunca pasa por aquí: solo se leen los correos de aviso.

Solo biblioteca estándar (imaplib + email).

Uso:
  python3 buzon_escucha.py --una-vez     revisa una vez y sale (cron o pruebas)
  python3 buzon_escucha.py              modo continuo en segundo plano
  python3 buzon_escucha.py --estado     muestra el estado del buzón

Configuración por variables de entorno (ver buzon.env.ejemplo):
  BUZON_IMAP_HOST, BUZON_IMAP_PORT (993), BUZON_IMAP_USER, BUZON_IMAP_PASS,
  BUZON_CARPETA (INBOX), BUZON_REMITENTES_PERMITIDOS (lista por comas, opcional),
  BUZON_INTERVALO_SEG (15), BUZON_DIAS_ATRAS (3), BUZON_ENV (archivo .env opcional).

Seguridad:
  - La carpeta se abre en modo SOLO LECTURA (select(..., readonly=True)) y los
    correos se descargan con BODY.PEEK[], así que nunca se marcan como leídos,
    ni se mueven, ni se borran.
  - Filtro estricto: solo pasan avisos de depósito recibido; se ignoran correos
    personales y transferencias salientes (SPEI ENVIADO, CARGO SPEI).
  - Deduplicación por Message-ID (tabla correos_procesados) y, además, por
    clave de rastreo dentro del núcleo.
"""
from __future__ import annotations

import argparse
import hashlib
import html as _html
import imaplib
import json
import os
import re
import signal
import sys
import time
import unicodedata
from datetime import timedelta
from email import policy
from email.header import decode_header, make_header
from email.parser import BytesParser
from email.utils import getaddresses, parseaddr
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))

import nucleo  # noqa: E402

_MESES_IMAP = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

# Palabras que identifican un aviso de depósito RECIBIDO.
_DEPOSITO = re.compile(
    r"SPEI\s+RECIBID|ABONO\s+SPEI|DEPOSITO|TRANSFERENCIA\s+RECIBIDA|RECIBISTE|"
    r"TE\s+(?:ENVIARON|DEPOSITARON|TRANSFIRIERON|MANDARON)|RECIBIMOS\s+(?:UN|TU)\s+(?:PAGO|DEPOSITO|TRANSFERENCIA)|"
    r"PAGO\s+RECIBIDO|COBRO\s+CODI|PAGO\s+CODI|CODI\s+RECIBID|ACREDIT|ABONO\s+A\s+TU\s+CUENTA",
    re.I,
)
# Transferencias SALIENTES: nunca confirman un cobro.
_SALIENTE = re.compile(
    r"SPEI\s+ENVIAD|CARGO\s+SPEI|TRANSFERENCIA\s+(?:FUE\s+)?ENVIADA|ENVIASTE|HAS\s+ENVIADO|"
    r"REALIZASTE\s+UNA\s+TRANSFERENCIA|TRANSFERENCIA\s+EXITOSA\s+ENVIADA|PAGO\s+ENVIADO",
    re.I,
)
# Si la única señal es la palabra genérica «depósito», se exige además una señal bancaria.
_DEPOSITO_GENERICO = re.compile(r"DEPOSITO", re.I)
_DEPOSITO_ESPECIFICO = re.compile(
    r"SPEI\s+RECIBID|ABONO\s+SPEI|TRANSFERENCIA\s+RECIBIDA|RECIBISTE|"
    r"TE\s+(?:ENVIARON|DEPOSITARON|TRANSFIRIERON|MANDARON)|RECIBIMOS\s+(?:UN|TU)\s+(?:PAGO|DEPOSITO|TRANSFERENCIA)|"
    r"PAGO\s+RECIBIDO|COBRO\s+CODI|PAGO\s+CODI|CODI\s+RECIBID|ACREDIT|ABONO\s+A\s+TU\s+CUENTA",
    re.I,
)
_SENAL_BANCARIA = re.compile(
    r"SPEI|CODI|CLAVE\s+DE\s+RASTREO|CUENTA\s+[*X]{2,}|\bBANCO\b|NOTIFICACION|AVISO\s+DE\s+(?:DEPOSITO|ABONO)|"
    r"BANORTE|BBVA|SANTANDER|BANAMEX|HSBC|SCOTIABANK|AZTECA|MERCADO\s?PAGO|\bNU\b|STP",
    re.I,
)
_ENTRANTE_FUERTE = re.compile(r"RECIBID|ABONO|RECIBISTE|TE\s+(?:ENVIARON|DEPOSITARON|TRANSFIRIERON)", re.I)


# ------------------------------------------------------------------ configuración
def cargar_env_archivo(ruta: str | Path | None = None) -> None:
    """Carga variables desde un archivo tipo .env (si existe) sin pisar las ya definidas."""
    p = Path(ruta or os.environ.get("BUZON_ENV") or (BASE / "buzon.env"))
    if not p.is_file():
        return
    for linea in p.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#") or "=" not in linea:
            continue
        k, v = linea.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


def _entero(nombre: str, defecto: int) -> int:
    try:
        return int(os.environ.get(nombre, "") or defecto)
    except ValueError:
        return defecto


def remitentes_permitidos_env() -> list[str]:
    bruto = os.environ.get("BUZON_REMITENTES_PERMITIDOS", "")
    return [x.strip().lower() for x in bruto.split(",") if x.strip()]


def config_imap() -> dict:
    cargar_env_archivo()
    return {
        "host": os.environ.get("BUZON_IMAP_HOST", "").strip(),
        "puerto": _entero("BUZON_IMAP_PORT", 993),
        "usuario": os.environ.get("BUZON_IMAP_USER", "").strip(),
        "password": os.environ.get("BUZON_IMAP_PASS", ""),
        "carpeta": os.environ.get("BUZON_CARPETA", "INBOX").strip() or "INBOX",
        "remitentes": remitentes_permitidos_env(),
        "intervalo": max(5, _entero("BUZON_INTERVALO_SEG", 15)),
        "dias_atras": max(1, _entero("BUZON_DIAS_ATRAS", 3)),
    }


def imap_configurado(cfg: dict | None = None) -> bool:
    cfg = cfg or config_imap()
    return bool(cfg["host"] and cfg["usuario"] and cfg["password"])


# ------------------------------------------------------------------ decodificación MIME
def _decodificar_cabecera(valor) -> str:
    if valor is None:
        return ""
    try:
        return str(make_header(decode_header(str(valor)))).strip()
    except Exception:
        return str(valor).strip()


def _decodificar_bytes(datos: bytes, charset: str | None) -> str:
    for cs in (charset, "utf-8", "latin-1"):
        if not cs:
            continue
        try:
            return datos.decode(cs)
        except (LookupError, UnicodeDecodeError):
            continue
    return datos.decode("utf-8", errors="replace")


def _html_a_texto(h: str) -> str:
    h = re.sub(r"(?is)<(script|style|head)[^>]*>.*?</\1>", " ", h)
    h = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h\d>", "\n", h)
    h = re.sub(r"<[^>]+>", "", h)          # sin meter espacios: algunos bancos parten palabras con <span>
    return _html.unescape(h)


def decodificar_mensaje(raw: bytes | str) -> dict:
    """Convierte un correo MIME crudo en {message_id, remitente, asunto, texto}."""
    if isinstance(raw, str):
        try:
            raw = raw.encode("utf-8", errors="surrogateescape")
        except UnicodeEncodeError:
            raw = raw.encode("utf-8", errors="replace")
    msg = BytesParser(policy=policy.compat32).parsebytes(raw)
    remitente = _decodificar_cabecera(msg.get("From") or msg.get("De"))
    asunto = _decodificar_cabecera(msg.get("Subject") or msg.get("Asunto"))
    message_id = (msg.get("Message-ID") or msg.get("Message-Id") or "").strip()
    planos, htmls = [], []
    partes = msg.walk() if msg.is_multipart() else [msg]
    for parte in partes:
        if parte.is_multipart():
            continue
        disp = str(parte.get("Content-Disposition") or "").lower()
        if "attachment" in disp:
            continue
        tipo = parte.get_content_type()
        if tipo not in ("text/plain", "text/html"):
            continue
        try:
            datos = parte.get_payload(decode=True)
        except Exception:
            datos = None
        if datos is None:
            carga = parte.get_payload()
            datos = carga.encode("utf-8", errors="replace") if isinstance(carga, str) else b""
        texto = _decodificar_bytes(datos, parte.get_content_charset())
        (planos if tipo == "text/plain" else htmls).append(texto)
    cuerpo = "\n".join(planos).strip()
    if not cuerpo and htmls:
        cuerpo = "\n".join(_html_a_texto(h) for h in htmls).strip()
    elif htmls and not planos:
        cuerpo = "\n".join(_html_a_texto(h) for h in htmls).strip()
    return {"message_id": message_id, "remitente": remitente, "asunto": asunto, "texto": cuerpo}


def _sin_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn")


def _direccion(remitente: str) -> str:
    return (parseaddr(remitente or "")[1] or remitente or "").strip().lower()


def remitente_permitido(remitente: str, permitidos: list[str] | None) -> bool:
    if not permitidos:
        return True
    direccion = _direccion(remitente)
    dominio = direccion.split("@")[-1] if "@" in direccion else direccion
    for p in permitidos:
        p = p.strip().lower().lstrip("@")
        if not p:
            continue
        if "@" in p:
            if direccion == p:
                return True
        elif dominio == p or dominio.endswith("." + p):
            return True
    return False


# ------------------------------------------------------------------ procesamiento
def _resultado_publico(r: str | None) -> str:
    return {"ambiguo": "en_revision", "monto_distinto": "en_revision"}.get(r or "", r or "ignorado")


def procesar_mensaje_raw(raw_bytes_o_str, fuente: str = "imap", remitentes_permitidos: list[str] | None = None,
                         message_id: str | None = None, registrar: bool = True) -> dict:
    """Filtra, deduplica y procesa un correo (MIME crudo, bytes o texto).

    Devuelve {"resultado": confirmado | en_revision | sin_cobro | ignorado | duplicado, ...}.
    Reutilizable por IMAP, por el webhook y por las pruebas.
    """
    if isinstance(raw_bytes_o_str, str):
        crudo = raw_bytes_o_str.encode("utf-8")
    else:
        crudo = bytes(raw_bytes_o_str or b"")
    try:
        m = decodificar_mensaje(crudo)
    except Exception as e:  # correo malformado: no se procesa
        return {"resultado": "ignorado", "motivo": f"No se pudo leer el correo ({type(e).__name__}).", "fuente": fuente}

    mid = (message_id or m["message_id"] or "").strip()
    huella = hashlib.sha256(crudo).hexdigest()
    clave = mid or ("SHA:" + huella[:32])
    salida = {"message_id": mid or None, "fuente": fuente, "remitente": m["remitente"], "asunto": m["asunto"]}

    previo = nucleo.correo_procesado(clave, huella)
    if previo:
        salida.update(resultado="duplicado", motivo="Este correo ya se había procesado antes.",
                      resultado_original=previo.get("resultado"),
                      cobro=nucleo.estado_cobro(previo["cobro"]) if previo.get("cobro") else None)
        return salida

    def terminar(resultado, motivo=None, extra=None, cobro_ref=None):
        if registrar:
            nucleo.registrar_correo(clave, fuente, m["remitente"], m["asunto"], resultado, cobro_ref, huella)
        salida["resultado"] = resultado
        if motivo:
            salida["motivo"] = motivo
        if extra:
            salida.update(extra)
        return salida

    if remitentes_permitidos is None:
        remitentes_permitidos = remitentes_permitidos_env()
    if not remitente_permitido(m["remitente"], remitentes_permitidos):
        return terminar("ignorado", "Remitente fuera de la lista permitida.")

    contenido = _sin_acentos(f"{m['asunto']}\n{m['texto']}")
    if _SALIENTE.search(contenido) and not _ENTRANTE_FUERTE.search(contenido):
        return terminar("ignorado", "Es una transferencia enviada (saliente), no un depósito.")
    if not _DEPOSITO.search(contenido):
        return terminar("ignorado", "No parece un aviso de depósito bancario.")
    contexto = _sin_acentos(f"{m['remitente']}\n{contenido}")
    if (not _DEPOSITO_ESPECIFICO.search(contenido) and _DEPOSITO_GENERICO.search(contenido)
            and not _SENAL_BANCARIA.search(contexto)):
        return terminar("ignorado", "Menciona un depósito, pero no parece un aviso bancario (correo personal).")

    texto_parser = f"From: {m['remitente']}\nSubject: {m['asunto']}\n\n{m['texto']}"
    r = nucleo.procesar_aviso(texto_parser, origen=fuente)
    resultado = _resultado_publico(r.get("resultado"))
    cobro = r.get("cobro")
    cobro_ref = cobro.get("referencia") if isinstance(cobro, dict) else None
    extra = {"mensaje": r.get("mensaje"), "cobro": cobro, "aviso": r.get("aviso")}
    if r.get("recibo"):
        extra["recibo"] = r["recibo"]
    if r.get("candidatos"):
        extra["candidatos"] = r["candidatos"]
    return terminar(resultado, None, extra, cobro_ref)


def construir_raw_desde_json(datos: dict) -> tuple[bytes, str | None]:
    """Arma un correo MIME sencillo a partir de {"message_id","from","subject","body"}."""
    from email.message import EmailMessage
    msg = EmailMessage()
    if datos.get("from"):
        msg["From"] = str(datos["from"])
    if datos.get("subject"):
        msg["Subject"] = str(datos["subject"])
    mid = str(datos.get("message_id") or "").strip() or None
    if mid:
        msg["Message-ID"] = mid
    msg.set_content(str(datos.get("body") or datos.get("texto") or ""), charset="utf-8")
    return msg.as_bytes(), mid


# ------------------------------------------------------------------ IMAP solo lectura
def conectar_imap(cfg: dict):
    cliente = imaplib.IMAP4_SSL(cfg["host"], cfg["puerto"], timeout=30)
    cliente.login(cfg["usuario"], cfg["password"])
    return cliente


def _extraer_crudos(datos) -> list[bytes]:
    crudos = []
    for item in datos or []:
        if isinstance(item, tuple) and len(item) >= 2 and isinstance(item[1], (bytes, bytearray)):
            crudos.append(bytes(item[1]))
    return crudos


def revisar_buzon(cliente=None, cfg: dict | None = None) -> dict:
    """Revisa el buzón UNA vez en modo solo lectura y procesa los avisos nuevos."""
    cfg = cfg or config_imap()
    resumen = {"revisados": 0, "nuevos": 0, "confirmados": 0, "en_revision": 0, "ignorados": 0,
               "duplicados": 0, "resultados": [], "error": None}
    propio = cliente is None
    try:
        if propio:
            if not imap_configurado(cfg):
                raise RuntimeError("Faltan BUZON_IMAP_HOST, BUZON_IMAP_USER o BUZON_IMAP_PASS.")
            cliente = conectar_imap(cfg)
        tipo, _ = cliente.select(cfg["carpeta"], readonly=True)   # SOLO LECTURA
        if tipo != "OK":
            raise RuntimeError(f"No se pudo abrir la carpeta {cfg['carpeta']} en solo lectura.")
        desde = (nucleo.ahora() - timedelta(days=cfg.get("dias_atras", 3)))
        fecha = f"{desde.day:02d}-{_MESES_IMAP[desde.month - 1]}-{desde.year}"
        tipo, datos = cliente.uid("SEARCH", None, "SINCE", fecha)
        if tipo != "OK":
            raise RuntimeError("La búsqueda IMAP falló.")
        uids = (datos[0] or b"").split() if datos else []
        for uid in uids:
            tipo, datos = cliente.uid("FETCH", uid, "(BODY.PEEK[])")   # PEEK: no marca como leído
            if tipo != "OK":
                continue
            for crudo in _extraer_crudos(datos):
                resumen["revisados"] += 1
                r = procesar_mensaje_raw(crudo, fuente="imap", remitentes_permitidos=cfg.get("remitentes"))
                res = r["resultado"]
                if res == "duplicado":
                    resumen["duplicados"] += 1
                    continue
                resumen["nuevos"] += 1
                if res == "confirmado":
                    resumen["confirmados"] += 1
                elif res == "en_revision":
                    resumen["en_revision"] += 1
                elif res == "ignorado":
                    resumen["ignorados"] += 1
                cobro = r.get("cobro")
                resumen["resultados"].append({"resultado": res, "asunto": r.get("asunto"),
                                              "cobro": cobro.get("referencia") if isinstance(cobro, dict) else None})
    except Exception as e:
        resumen["error"] = _error_seguro(e, cfg)
    finally:
        if propio and cliente is not None:
            try:
                cliente.logout()
            except Exception:
                pass
    nucleo.guardar_estado_buzon(
        {"imap_ultima_revision": nucleo.ahora().isoformat(timespec="seconds"),
         "imap_ultimo_error": resumen["error"] or "",
         "imap_configurado": "1" if imap_configurado(cfg) else "0"},
        {"imap_correos_revisados": resumen["revisados"], "imap_pagos_confirmados": resumen["confirmados"]},
    )
    return resumen


def _error_seguro(e: Exception, cfg: dict) -> str:
    texto = f"{type(e).__name__}: {e}"
    if cfg.get("password"):
        texto = texto.replace(cfg["password"], "***")
    return texto[:300]


# ------------------------------------------------------------------ estado público
def _segundos_desde(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        from datetime import datetime
        return (nucleo.ahora() - datetime.fromisoformat(iso)).total_seconds()
    except Exception:
        return None


def estado_buzon() -> dict:
    """Estado del buzón automático para la interfaz. Nunca incluye contraseñas ni tokens."""
    cfg = config_imap()
    e = nucleo.leer_estado_buzon()
    imap_ok = imap_configurado(cfg)
    webhook_protegido = bool(os.environ.get("BUZON_WEBHOOK_TOKEN"))
    modos = []
    if imap_ok:
        modos.append("imap")
    if e.get("webhook_ultimo_mensaje") or webhook_protegido:
        modos.append("webhook")
    imap_edad = _segundos_desde(e.get("imap_ultima_revision"))
    imap_activo = bool(imap_ok and imap_edad is not None and imap_edad <= max(90, 3 * cfg["intervalo"])
                       and not e.get("imap_ultimo_error"))
    wh_edad = _segundos_desde(e.get("webhook_ultimo_mensaje"))
    webhook_activo = bool(wh_edad is not None and wh_edad <= 7 * 24 * 3600)
    activa = imap_activo or webhook_activo

    def num(k):
        try:
            return int(e.get(k) or 0)
        except ValueError:
            return 0

    revisiones = [x for x in (e.get("imap_ultima_revision"), e.get("webhook_ultimo_mensaje")) if x]
    return {
        "escucha": "activa" if activa else "en_espera",
        "modos": modos or ["manual"],
        "imap": {
            "configurado": imap_ok,
            "activo": imap_activo,
            "carpeta": cfg["carpeta"] if imap_ok else None,
            "intervalo_seg": cfg["intervalo"],
            "filtro_remitentes": len(cfg["remitentes"]),
            "solo_lectura": True,
            "ultima_revision": e.get("imap_ultima_revision"),
            "correos_revisados": num("imap_correos_revisados"),
            "pagos_confirmados": num("imap_pagos_confirmados"),
            "ultimo_error": e.get("imap_ultimo_error") or None,
        },
        "webhook": {
            "disponible": True,
            "protegido_con_token": webhook_protegido,
            "ultimo_mensaje": e.get("webhook_ultimo_mensaje"),
            "mensajes_recibidos": num("webhook_mensajes_recibidos"),
            "pagos_confirmados": num("webhook_pagos_confirmados"),
        },
        "ultima_revision": max(revisiones) if revisiones else None,
        "correos_procesados": e.get("correos_registrados", 0),
        "pagos_confirmados": num("imap_pagos_confirmados") + num("webhook_pagos_confirmados"),
    }


def registrar_webhook(resultado: str) -> None:
    nucleo.guardar_estado_buzon(
        {"webhook_ultimo_mensaje": nucleo.ahora().isoformat(timespec="seconds")},
        {"webhook_mensajes_recibidos": 1, "webhook_pagos_confirmados": 1 if resultado == "confirmado" else 0},
    )


# ------------------------------------------------------------------ CLI
_parar = False


def _senal(*_):
    global _parar
    _parar = True


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Escucha automática de avisos bancarios (IMAP solo lectura)")
    ap.add_argument("--una-vez", action="store_true", help="revisa una vez y sale")
    ap.add_argument("--estado", action="store_true", help="muestra el estado del buzón y sale")
    a = ap.parse_args(argv)
    cargar_env_archivo()
    if a.estado:
        print(json.dumps(estado_buzon(), ensure_ascii=False, indent=2))
        return 0
    cfg = config_imap()
    if not imap_configurado(cfg):
        print("Falta configurar el buzón: define BUZON_IMAP_HOST, BUZON_IMAP_USER y BUZON_IMAP_PASS "
              "(ver buzon.env.ejemplo).", file=sys.stderr)
        return 2
    if a.una_vez:
        r = revisar_buzon(cfg=cfg)
        print(json.dumps(r, ensure_ascii=False, indent=2))
        return 1 if r["error"] else 0
    signal.signal(signal.SIGTERM, _senal)
    signal.signal(signal.SIGINT, _senal)
    print(f"Escucha automática activa (solo lectura), cada {cfg['intervalo']} s. Ctrl+C para detener.", flush=True)
    while not _parar:
        r = revisar_buzon(cfg=cfg)
        if r["error"]:
            print(f"[{nucleo.ahora():%H:%M:%S}] Error: {r['error']}", flush=True)
        elif r["nuevos"]:
            print(f"[{nucleo.ahora():%H:%M:%S}] {r['nuevos']} correo(s) nuevo(s), "
                  f"{r['confirmados']} pago(s) confirmado(s).", flush=True)
        for _ in range(cfg["intervalo"]):
            if _parar:
                break
            time.sleep(1)
    print("Escucha detenida.", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
