"""Parser de avisos de depósito SPEI/CoDi por correo de bancos mexicanos.

Sin dependencias externas (solo biblioteca estándar). Recibe el texto del correo
(texto plano o HTML, o el correo completo con encabezados) y devuelve un
diccionario con: banco, tipo, monto, referencia/concepto, fecha, hora,
clave de rastreo, cuenta destino enmascarada y banco ordenante (si vienen).

Calibración:
- Banorte «Notificacion SPEI RECIBIDO»: calibrado con la ESTRUCTURA real de esos
  avisos (frases, orden de campos, formatos). Ningún dato real se guarda aquí.
  Estructura observada:
    «Se realizo un ABONO SPEI de $ <monto> MN el <DD/MES/AAAA> a las <HH:MM:SS>
     horas a la cuenta ************<4 dígitos> Clave de Rastreo <clave>»
  El monto puede traer separador de miles («1,234.56») y espacios de relleno;
  el mes viene abreviado en español (ENE…DIC); la clave de rastreo es
  alfanumérica (a veces con «-» o «/»). Ese aviso NO trae concepto, referencia
  ni nombre del ordenante, así que el cruce se hace por monto.
- BBVA, Nu, Mercado Pago y formato genérico: patrones por etiquetas
  («Monto:», «Concepto:», «Referencia:», «Clave de rastreo:»…), basados en
  formatos habituales; conviene recalibrarlos con un aviso real de cada banco.
"""
from __future__ import annotations

import html
import re
import unicodedata
from datetime import datetime
from decimal import Decimal, InvalidOperation
from email import policy
from email.parser import Parser as EmailParser

MESES = {
    "ENE": 1, "ENERO": 1, "FEB": 2, "FEBRERO": 2, "MAR": 3, "MARZO": 3,
    "ABR": 4, "ABRIL": 4, "MAY": 5, "MAYO": 5, "JUN": 6, "JUNIO": 6,
    "JUL": 7, "JULIO": 7, "AGO": 8, "AGOSTO": 8, "SEP": 9, "SEPT": 9,
    "SET": 9, "SEPTIEMBRE": 9, "OCT": 10, "OCTUBRE": 10, "NOV": 11,
    "NOVIEMBRE": 11, "DIC": 12, "DICIEMBRE": 12,
}

# Palabras que nunca forman parte de una clave de rastreo.
_NO_CLAVE = {"NOTA", "HORAS", "CUENTA", "FECHA", "MONTO", "CONCEPTO"}

BANCOS = [
    ("Banorte", [r"banorte", r"\bMBAN\d"]),
    ("BBVA", [r"\bbbva\b", r"bancomer"]),
    ("Nu", [r"\bnu mexico\b", r"\bnu méxico\b", r"nu\.com\.mx", r"@nu\.", r"\bbanco nu\b"]),
    ("Mercado Pago", [r"mercado ?pago", r"mercadopago"]),
    ("Santander", [r"santander"]),
    ("Banamex", [r"banamex", r"citibanamex"]),
    ("HSBC", [r"\bhsbc\b"]),
    ("Scotiabank", [r"scotiabank"]),
    ("Banco Azteca", [r"banco azteca"]),
    ("Spin by OXXO", [r"spin by oxxo"]),
    ("STP", [r"\bstp\b"]),
]

_SALIENTES = re.compile(
    r"SPEI\s+ENVIADO|transferencia\s+(?:fue\s+)?enviada|enviaste|has\s+enviado|"
    r"realizaste\s+una\s+transferencia|cargo\s+SPEI|transferencia\s+exitosa\s+enviada",
    re.I,
)
_ENTRANTES = re.compile(
    r"SPEI\s+RECIBID|ABONO\s+SPEI|recibiste|recibido|recibimos|te\s+(?:enviaron|depositaron|"
    r"transfirieron|mandaron)|dep[oó]sito|abono|te\s+lleg[oó]|cobro\s+CoDi|pago\s+CoDi",
    re.I,
)


def normalizar_texto(texto: str) -> str:
    """Convierte HTML o correo crudo a texto plano en una forma estable.

    - Si parece un correo completo (encabezados MIME), extrae el cuerpo.
    - Quita etiquetas HTML SIN meter espacios (el HTML real de algunos bancos
      parte palabras con <span>), decodifica entidades y junta espacios.
    """
    if not texto:
        return ""
    t = texto
    if re.search(r"^(?:From|Subject|De|Asunto|Content-Type|MIME-Version):", t, re.M | re.I) and "\n\n" in t.replace("\r\n", "\n"):
        try:
            msg = EmailParser(policy=policy.default).parsestr(t)
            partes = []
            for h in ("From", "Subject"):
                if msg.get(h):
                    partes.append(f"{h}: {msg.get(h)}")
            cuerpo = msg.get_body(preferencelist=("plain", "html"))
            if cuerpo is not None:
                partes.append(cuerpo.get_content())
            t = "\n".join(partes)
        except Exception:
            pass
    t = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", t)
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</td>|</li>|</h\d>", " \n", t)
    t = re.sub(r"<[^>]+>", "", t)
    t = html.unescape(t)
    t = t.replace("\xa0", " ").replace("\u200b", "")
    t = unicodedata.normalize("NFC", t)
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    t = re.sub(r"\s*\n\s*", "\n", t)
    t = re.sub(r"\n+", "\n", t)
    return t.replace("\n", " ").strip()


def _sin_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def _monto_a_decimal(bruto: str) -> Decimal | None:
    s = bruto.strip().replace(" ", "").replace("$", "")
    if not s:
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):  # formato 1.234,56
            s = s.replace(".", "").replace(",", ".")
        else:  # formato 1,234.56
            s = s.replace(",", "")
    elif "," in s:
        partes = s.split(",")
        if len(partes[-1]) == 2:
            s = s.replace(",", ".")
        else:
            s = s.replace(",", "")
    try:
        d = Decimal(s).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None
    return d if d > 0 else None


_NUM = r"(\d{1,3}(?:[ ,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)"
_PATRONES_MONTO = [
    re.compile(r"ABONO\s+SPEI\s+de\s*\$?\s*" + _NUM, re.I),
    re.compile(r"(?:monto|importe|cantidad|total)\s*(?:recibido|del\s+(?:pago|dep[oó]sito|abono))?\s*[:\-]?\s*(?:MXN|MN)?\s*\$\s*" + _NUM, re.I),
    re.compile(r"(?:monto|importe|cantidad|total)\s*(?:recibido|del\s+(?:pago|dep[oó]sito|abono))?\s*[:\-]\s*(?:MXN|MN)?\s*" + _NUM, re.I),
    re.compile(r"(?:recibiste|te\s+(?:enviaron|depositaron|transfirieron|mandaron)|recibimos|dep[oó]sito\s+de|abono\s+de|pago\s+de|transferencia\s+de)\s*(?:un\s+(?:pago|dep[oó]sito)\s+de\s*)?\$\s*" + _NUM, re.I),
    re.compile(r"\$\s*" + _NUM + r"\s*(?:MXN|MN|pesos)", re.I),
    re.compile(r"\$\s*" + _NUM, re.I),
    re.compile(_NUM + r"\s*(?:MXN)\b", re.I),
]


def extraer_monto(t: str) -> Decimal | None:
    for p in _PATRONES_MONTO:
        m = p.search(t)
        if m:
            d = _monto_a_decimal(m.group(1))
            if d is not None:
                return d
    return None


def _fecha_iso(d: int, m: int, y: int) -> str | None:
    if y < 100:
        y += 2000
    try:
        return datetime(y, m, d).strftime("%Y-%m-%d")
    except ValueError:
        return None


def extraer_fecha(t: str) -> str | None:
    # DD/MES/AAAA (Banorte: 19/DIC/2026)
    m = re.search(r"\b(\d{1,2})[/\-\s]([A-Za-zÁÉÍÓÚáéíóú]{3,10})\.?[/\-\s](\d{2,4})\b", t)
    if m and _sin_acentos(m.group(2)).upper() in MESES:
        f = _fecha_iso(int(m.group(1)), MESES[_sin_acentos(m.group(2)).upper()], int(m.group(3)))
        if f:
            return f
    # «19 de diciembre de 2026»
    m = re.search(r"\b(\d{1,2})\s+de\s+([A-Za-zÁÉÍÓÚáéíóú]{3,10})\s+(?:de(?:l)?\s+)?(\d{4})\b", t, re.I)
    if m and _sin_acentos(m.group(2)).upper() in MESES:
        f = _fecha_iso(int(m.group(1)), MESES[_sin_acentos(m.group(2)).upper()], int(m.group(3)))
        if f:
            return f
    # DD/MM/AAAA o DD-MM-AAAA
    m = re.search(r"\b(\d{1,2})[/\-](\d{1,2})[/\-](\d{2,4})\b", t)
    if m:
        f = _fecha_iso(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        if f:
            return f
    # AAAA-MM-DD
    m = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
    if m:
        return _fecha_iso(int(m.group(3)), int(m.group(2)), int(m.group(1)))
    return None


def extraer_hora(t: str) -> str | None:
    m = re.search(r"\b(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(a\.?\s?m\.?|p\.?\s?m\.?|hrs?\.?|horas)?", t, re.I)
    if not m:
        return None
    h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3) or 0)
    ap = (m.group(4) or "").lower().replace(".", "").replace(" ", "")
    if ap == "pm" and h < 12:
        h += 12
    if ap == "am" and h == 12:
        h = 0
    if h > 23 or mi > 59 or s > 59:
        return None
    return f"{h:02d}:{mi:02d}:{s:02d}"


def extraer_clave_rastreo(t: str) -> str | None:
    m = re.search(
        r"clave\s+de\s+rastreo\s*(?:SPEI)?\s*[:\-#]?\s*([A-Za-z0-9][A-Za-z0-9\-/.]{3,39})",
        t, re.I,
    )
    if not m:
        return None
    clave = m.group(1).rstrip(".-/")
    if clave.upper() in _NO_CLAVE:
        return None
    return clave


_ETIQUETAS_CORTE = (
    r"clave\s+de\s+rastreo|referencia|fecha|hora|monto|importe|cuenta|folio|"
    r"banco|instituci[oó]n|ordenante|nota|gracias|tipo|estatus|estado|nombre|"
    r"desde|para|beneficiario|categor[ií]a|descripci[oó]n|detalle"
)


def _campo_etiquetado(t: str, etiquetas: str) -> str | None:
    p = re.compile(
        r"(?:" + etiquetas + r")\s*(?:de\s+pago|del\s+pago|num[eé]rica)?\s*[:\-]\s*(.+?)"
        r"(?=\s+(?:" + _ETIQUETAS_CORTE + r")\b|\s*[|•]|$)",
        re.I,
    )
    m = p.search(t)
    if not m:
        return None
    v = m.group(1).strip(" .,;")
    return v or None


def extraer_concepto(t: str) -> str | None:
    return _campo_etiquetado(t, r"concepto|motivo|mensaje|descripci[oó]n")


def extraer_referencia(t: str) -> str | None:
    v = _campo_etiquetado(t, r"(?:n[uú]mero\s+de\s+)?referencia(?:\s+num[eé]rica)?")
    if v:
        m = re.match(r"[A-Za-z0-9\-]+", v)
        return m.group(0) if m else v
    return None


def extraer_referencias_cobro(t: str) -> list[str]:
    """Busca referencias propias del sistema (formato V-104) en cualquier parte."""
    return sorted({r.upper() for r in re.findall(r"\bV-\d{1,6}\b", t, re.I)})


def extraer_cuenta_destino(t: str) -> str | None:
    m = re.search(r"cuenta\s+(?:destino\s+|beneficiaria\s+)?[:\-]?\s*([*xX•]{2,}\s*\d{2,4})", t, re.I)
    if m:
        return m.group(1).replace(" ", "")
    m = re.search(r"terminaci[oó]n\s+(\d{3,4})", t, re.I)
    if m:
        return "****" + m.group(1)
    return None


def extraer_ordenante(t: str) -> tuple[str | None, str | None]:
    nombre = _campo_etiquetado(t, r"ordenante|remitente|de\s+parte\s+de|enviado\s+por")
    if not nombre:
        m = re.search(r"(?:recibiste|te\s+enviaron|transferencia)\s+de\s+([A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ. ]{2,60}?)\s+(?:un|una|la|el|por|\$)", t)
        if m:
            nombre = m.group(1).strip()
    banco = _campo_etiquetado(t, r"banco\s+(?:ordenante|emisor|origen)|instituci[oó]n\s+(?:ordenante|emisora)")
    return nombre, banco


def detectar_banco(t: str) -> str:
    # Prioriza el remitente/encabezado si viene.
    cab = " ".join(re.findall(r"(?:From|De):\s*[^|]+?(?=\s(?:Subject|Asunto|To|Para):|$)", t, re.I))
    for fuente in (cab, t):
        if not fuente:
            continue
        for nombre, pats in BANCOS:
            if any(re.search(p, fuente, re.I) for p in pats):
                return nombre
    # El cuerpo del aviso de Banorte «SPEI Recibido» no nombra al banco, pero su
    # redacción es distintiva: «Se realizo un ABONO SPEI de $ ... MN el ...».
    if re.search(r"ABONO\s+SPEI\s+de\s*\$", t, re.I) and re.search(r"SPEI\s+Recibido", t, re.I):
        return "Banorte"
    return "Desconocido"


def detectar_tipo(t: str) -> str:
    if re.search(r"CoDi", t, re.I):
        return "CoDi"
    if re.search(r"SPEI", t, re.I):
        return "SPEI"
    if re.search(r"transferencia|dep[oó]sito|abono", t, re.I):
        return "transferencia"
    return "desconocido"


def parsear_aviso(texto: str) -> dict:
    """Parsea un aviso bancario y devuelve los campos extraídos.

    es_deposito=False cuando el correo parece una transferencia ENVIADA o no
    trae monto, para no confirmar cobros por error.
    """
    t = normalizar_texto(texto)
    banco = detectar_banco(t)
    monto = extraer_monto(t)
    concepto = extraer_concepto(t)
    referencia = extraer_referencia(t)
    refs_cobro = extraer_referencias_cobro(" ".join(x for x in (t,) if x))
    ordenante, banco_ordenante = extraer_ordenante(t)
    saliente = bool(_SALIENTES.search(t)) and not re.search(r"RECIBID|ABONO|recibiste", t, re.I)
    entrante = bool(_ENTRANTES.search(t))
    advertencias = []
    if saliente:
        advertencias.append("Parece una transferencia ENVIADA, no un depósito recibido.")
    if monto is None:
        advertencias.append("No se encontró el monto.")
    if banco == "Banorte" and not concepto and not referencia:
        advertencias.append("El aviso de Banorte no trae concepto ni referencia: el cruce se hace por monto.")
    return {
        "banco": banco,
        "tipo": detectar_tipo(t),
        "monto": f"{monto:.2f}" if monto is not None else None,
        "moneda": "MXN",
        "concepto": concepto,
        "referencia": referencia,
        "referencias_cobro": refs_cobro,
        "fecha": extraer_fecha(t),
        "hora": extraer_hora(t),
        "clave_rastreo": extraer_clave_rastreo(t),
        "cuenta_destino": extraer_cuenta_destino(t),
        "ordenante": ordenante,
        "banco_ordenante": banco_ordenante,
        "es_deposito": bool(monto is not None and not saliente),
        "senal_entrante": entrante,
        "advertencias": advertencias,
    }


if __name__ == "__main__":
    import json
    import sys
    entrada = sys.stdin.read() if len(sys.argv) < 2 else open(sys.argv[1], encoding="utf-8").read()
    print(json.dumps(parsear_aviso(entrada), ensure_ascii=False, indent=2))
