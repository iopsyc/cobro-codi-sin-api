"""Comprobante Electrónico de Pago (CEP) de Banxico: estructura, validación y lectura.

Sin dependencias externas. Este módulo NO consulta a Banxico por su cuenta:
- valida y ordena los datos que pide el portal oficial del CEP;
- arma el enlace oficial https://www.banxico.org.mx/cep/ y los campos del
  formulario (POST a valida.do) para que una persona haga la consulta;
- lee un CEP descargado (XML o texto) y lo compara contra el cobro.

Campos del formulario oficial (verificados en la página pública del CEP):
  fecha           dd-mm-aaaa («Fecha en la que realizó el pago»)
  tipoCriterio    T = Clave de rastreo, R = Número de referencia
  criterio        clave de rastreo (hasta 30 posiciones alfanuméricas) o referencia
  emisor          clave de la institución emisora del pago
  receptor        clave de la institución receptora del pago
  cuenta          cuenta beneficiaria (CLABE 18, tarjeta 16 o celular 10 dígitos)
  receptorParticipante  «Pago a Banco»
  monto           monto del pago
"""
from __future__ import annotations

import html
import re
import unicodedata
import xml.etree.ElementTree as ET
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

CEP_URL = "https://www.banxico.org.mx/cep/"
CEP_VALIDA_URL = "https://www.banxico.org.mx/cep/valida.do"

# Claves de institución SPEI (las de 5 dígitos que usa Banxico). Verificar contra
# el catálogo que muestra el portal para la fecha de la operación.
INSTITUCIONES = {
    "BANXICO": "2001", "BANAMEX": "40002", "BBVA": "40012", "SANTANDER": "40014",
    "HSBC": "40021", "BAJIO": "40030", "INBURSA": "40036", "MIFEL": "40042",
    "SCOTIABANK": "40044", "BANREGIO": "40058", "INVEX": "40059", "BANSI": "40060",
    "AFIRME": "40062", "BANORTE": "40072", "BANKAOOL": "40147", "AZTECA": "40127",
    "COMPARTAMOS": "40130", "STP": "90646", "MERCADO PAGO": "90722",
    "NU": "90638", "NU MEXICO": "90638", "SPIN": "90728", "KLAR": "90661",
    "HEY BANCO": "40167", "BANCOPPEL": "40137", "UALA": "40138",
}

_PESOS_CLABE = (3, 7, 1)


def _sin_acentos(s: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def clave_institucion(nombre_o_clave: str | int | None) -> str | None:
    if nombre_o_clave is None:
        return None
    s = str(nombre_o_clave).strip()
    if s.isdigit():
        return s
    k = _sin_acentos(s).upper().replace("BANCO ", "").strip()
    if k in INSTITUCIONES:
        return INSTITUCIONES[k]
    for nombre, clave in INSTITUCIONES.items():
        if nombre in k:
            return clave
    return None


def validar_clabe(clabe: str) -> dict:
    """Valida 18 dígitos y el dígito verificador de una CLABE."""
    c = re.sub(r"\s|-", "", clabe or "")
    if not re.fullmatch(r"\d{18}", c):
        return {"valida": False, "motivo": "La CLABE debe tener 18 dígitos."}
    suma = sum((int(c[i]) * _PESOS_CLABE[i % 3]) % 10 for i in range(17))
    dv = (10 - suma % 10) % 10
    if dv != int(c[17]):
        return {"valida": False, "motivo": "El dígito verificador de la CLABE no coincide."}
    return {"valida": True, "motivo": "CLABE válida.", "banco_codigo": c[:3]}


def _fecha_ddmmaaaa(f: str | date | datetime | None) -> str | None:
    if f is None or f == "":
        return None
    if isinstance(f, (datetime, date)):
        return f.strftime("%d-%m-%Y")
    s = str(f).strip()
    for fmt in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%d/%m/%y"):
        try:
            return datetime.strptime(s, fmt).strftime("%d-%m-%Y")
        except ValueError:
            continue
    m = re.match(r"(\d{1,2})/([A-Za-z]{3})/(\d{4})", s)
    if m:
        meses = ["ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC"]
        mes = _sin_acentos(m.group(2)).upper()
        if mes in meses:
            return f"{int(m.group(1)):02d}-{meses.index(mes) + 1:02d}-{m.group(3)}"
    return None


def _monto(m) -> str | None:
    if m is None or m == "":
        return None
    try:
        d = Decimal(str(m).replace("$", "").replace(",", "").strip()).quantize(Decimal("0.01"))
    except InvalidOperation:
        return None
    return f"{d:.2f}" if d > 0 else None


def preparar_consulta_cep(
    fecha=None,
    clave_rastreo: str | None = None,
    referencia: str | None = None,
    emisor: str | None = None,
    receptor: str | None = None,
    cuenta_beneficiaria: str | None = None,
    monto=None,
) -> dict:
    """Estructura y valida los datos para consultar el CEP en el portal oficial.

    Devuelve los campos listos, la lista de errores o faltantes y un texto corto
    con los pasos para consultarlo a mano.
    """
    errores: list[str] = []
    faltantes: list[str] = []
    f = _fecha_ddmmaaaa(fecha)
    if not f:
        (faltantes if not fecha else errores).append("fecha del pago (dd-mm-aaaa)")
    if clave_rastreo:
        tipo, criterio = "T", clave_rastreo.strip()
        if not re.fullmatch(r"[A-Za-z0-9\-/.]{4,30}", criterio):
            errores.append("La clave de rastreo debe ser alfanumérica de hasta 30 posiciones.")
    elif referencia:
        tipo, criterio = "R", str(referencia).strip()
        if not re.fullmatch(r"\d{1,7}", criterio):
            errores.append("El número de referencia SPEI es numérico (hasta 7 dígitos).")
    else:
        tipo, criterio = "T", ""
        faltantes.append("clave de rastreo o número de referencia")
    ce = clave_institucion(emisor)
    cr = clave_institucion(receptor)
    if not ce:
        (faltantes if not emisor else errores).append("institución emisora del pago")
    if not cr:
        (faltantes if not receptor else errores).append("institución receptora del pago")
    cuenta = re.sub(r"\s|-", "", cuenta_beneficiaria or "")
    if not cuenta:
        faltantes.append("cuenta beneficiaria")
    elif not re.fullmatch(r"\d{10}|\d{16}|\d{18}", cuenta):
        errores.append("La cuenta beneficiaria debe ser CLABE (18), tarjeta (16) o celular (10 dígitos).")
    elif len(cuenta) == 18 and not validar_clabe(cuenta)["valida"]:
        errores.append(validar_clabe(cuenta)["motivo"])
    mt = _monto(monto)
    if not mt:
        (faltantes if monto in (None, "") else errores).append("monto del pago")

    campos = {
        "fecha": f or "",
        "tipoCriterio": tipo,
        "criterio": criterio,
        "emisor": ce or "",
        "receptor": cr or "",
        "cuenta": cuenta,
        "receptorParticipante": "0",
        "monto": mt or "",
        "tipoConsulta": "1",
    }
    listo = not errores and not faltantes
    pasos = [
        f"Abre el portal oficial del CEP: {CEP_URL}",
        f"Fecha: {f or '(pendiente)'}",
        f"Criterio: {'Clave de rastreo' if tipo == 'T' else 'Número de referencia'} = {criterio or '(pendiente)'}",
        f"Institución emisora: {emisor or '(pendiente)'}{f' [{ce}]' if ce else ''}",
        f"Institución receptora: {receptor or '(pendiente)'}{f' [{cr}]' if cr else ''}",
        f"Cuenta beneficiaria: {cuenta or '(pendiente)'}",
        f"Monto: {mt or '(pendiente)'}",
        "Pulsa «Descargar CEP» y guarda el XML para validarlo aquí.",
    ]
    return {
        "listo_para_consultar": listo,
        "portal": CEP_URL,
        "accion_formulario": CEP_VALIDA_URL,
        "metodo": "POST",
        "campos": campos,
        "campos_urlencoded": urlencode(campos),
        "errores": errores,
        "faltantes": faltantes,
        "pasos": pasos,
        "nota": "La consulta se hace en el portal oficial de Banxico; este sistema no usa APIs de pago.",
    }


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parsear_cep(contenido: str) -> dict:
    """Lee un CEP en XML (descargado de Banxico) o en texto y extrae sus datos."""
    s = (contenido or "").strip()
    datos: dict = {"formato": None}
    if s.startswith("<"):
        datos["formato"] = "xml"
        try:
            raiz = ET.fromstring(s.encode("utf-8"))
        except ET.ParseError as e:
            return {"formato": "xml", "valido": False, "errores": [f"XML inválido: {e}"]}
        attrs = {_local(k): v for k, v in raiz.attrib.items()}
        datos["fecha_operacion"] = attrs.get("FechaOperacion")
        datos["hora"] = attrs.get("Hora")
        datos["clave_rastreo"] = attrs.get("claveRastreo") or attrs.get("ClaveRastreo")
        datos["numero_certificado"] = attrs.get("numeroCertificado")
        datos["sello"] = attrs.get("sello")
        datos["cadena_cda"] = attrs.get("cadenaCDA")
        for hijo in raiz:
            nombre = _local(hijo.tag)
            a = {_local(k): v for k, v in hijo.attrib.items()}
            if nombre == "Beneficiario":
                datos["beneficiario"] = a.get("Nombre")
                datos["cuenta_beneficiaria"] = a.get("Cuenta")
                datos["banco_receptor"] = a.get("BancoReceptor")
                datos["concepto"] = a.get("Concepto")
                datos["monto"] = _monto(a.get("MontoPago"))
                datos["referencia_numerica"] = a.get("ReferenciaNumerica") or a.get("Referencia")
            elif nombre == "Ordenante":
                datos["ordenante"] = a.get("Nombre")
                datos["banco_emisor"] = a.get("BancoEmisor")
                datos["cuenta_ordenante"] = a.get("Cuenta")
    else:
        datos["formato"] = "texto"
        t = html.unescape(re.sub(r"<[^>]+>", " ", s))
        t = re.sub(r"\s+", " ", t)

        def campo(etiqueta):
            m = re.search(etiqueta + r"\s*[:\-]?\s*([^\n|:]+?)(?=\s{2,}|$|\s(?:Clave|Fecha|Monto|Concepto|Cuenta|Banco|Referencia|Nombre|Instituci))", t, re.I)
            return m.group(1).strip() if m else None

        m = re.search(r"clave\s+de\s+rastreo\s*[:\-]?\s*([A-Za-z0-9\-/.]{4,40})", t, re.I)
        datos["clave_rastreo"] = m.group(1) if m else None
        m = re.search(r"monto\s*[:\-]?\s*\$?\s*([\d,]+\.\d{2})", t, re.I)
        datos["monto"] = _monto(m.group(1)) if m else None
        m = re.search(r"(\d{1,2}\s+de\s+[a-záéíóú]+\s+de\s+\d{4}|\d{2}[/\-]\d{2}[/\-]\d{4}|\d{4}-\d{2}-\d{2})", t, re.I)
        datos["fecha_operacion"] = m.group(1) if m else None
        m = re.search(r"concepto(?:\s+del\s+pago)?\s*[:\-]?\s*(.+?)(?=\s+(?:Clave|Referencia|IVA|Monto|Cuenta|Banco)\b|$)", t, re.I)
        datos["concepto"] = m.group(1).strip() if m else None
        m = re.search(r"referencia(?:\s+num[eé]rica)?\s*[:\-]?\s*(\d+)", t, re.I)
        datos["referencia_numerica"] = m.group(1) if m else None
        m = re.search(r"cuenta(?:\s+beneficiaria)?\s*[:\-]?\s*\**(\d{4,18})", t, re.I)
        datos["cuenta_beneficiaria"] = m.group(1) if m else None

    faltan = [k for k in ("clave_rastreo", "monto") if not datos.get(k)]
    datos["valido"] = not faltan
    datos["errores"] = [f"Falta {k} en el CEP." for k in faltan]
    return datos


def cotejar_cep(cep: dict, cobro: dict, clave_aviso: str | None = None, cuenta_negocio: str | None = None) -> dict:
    """Compara un CEP leído contra el cobro (monto, clave de rastreo, cuenta)."""
    revisiones = []
    ok = True
    if cep.get("monto") is not None:
        coincide = Decimal(str(cep["monto"])) == Decimal(str(cobro["monto"]))
        revisiones.append({"campo": "monto", "coincide": coincide})
        ok &= coincide
    if clave_aviso and cep.get("clave_rastreo"):
        coincide = cep["clave_rastreo"].strip().upper() == clave_aviso.strip().upper()
        revisiones.append({"campo": "clave_rastreo", "coincide": coincide})
        ok &= coincide
    if cuenta_negocio and cep.get("cuenta_beneficiaria"):
        cb = re.sub(r"\D", "", str(cep["cuenta_beneficiaria"]))
        coincide = bool(cb) and re.sub(r"\D", "", cuenta_negocio).endswith(cb[-4:])
        revisiones.append({"campo": "cuenta_beneficiaria", "coincide": coincide})
        ok &= coincide
    concepto = " ".join(str(cep.get(k) or "") for k in ("concepto", "referencia_numerica"))
    if cobro.get("referencia") and cobro["referencia"].upper() in concepto.upper():
        revisiones.append({"campo": "referencia_cobro", "coincide": True})
    return {"coincide": bool(ok and revisiones), "revisiones": revisiones}


if __name__ == "__main__":
    import json
    import sys
    print(json.dumps(parsear_cep(sys.stdin.read()), ensure_ascii=False, indent=2))
