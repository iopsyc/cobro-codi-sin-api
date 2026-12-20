// Parser de avisos de depósito SPEI/CoDi por correo de bancos mexicanos.
// Port fiel a JavaScript (Cloudflare Workers / navegador) de parsers/bank_email_parser.py.

const MESES = {
  ENE: 1, ENERO: 1, FEB: 2, FEBRERO: 2, MAR: 3, MARZO: 3,
  ABR: 4, ABRIL: 4, MAY: 5, MAYO: 5, JUN: 6, JUNIO: 6,
  JUL: 7, JULIO: 7, AGO: 8, AGOSTO: 8, SEP: 9, SEPT: 9,
  SET: 9, SEPTIEMBRE: 9, OCT: 10, OCTUBRE: 10, NOV: 11,
  NOVIEMBRE: 11, DIC: 12, DICIEMBRE: 12,
};

const NO_CLAVE = new Set(["NOTA", "HORAS", "CUENTA", "FECHA", "MONTO", "CONCEPTO"]);

const BANCOS = [
  ["Banorte", [/banorte/i, /\bMBAN\d/i]],
  ["BBVA", [/\bbbva\b/i, /bancomer/i]],
  ["Nu", [/\bnu mexico\b/i, /\bnu méxico\b/i, /nu\.com\.mx/i, /@nu\./i, /\bbanco nu\b/i]],
  ["Mercado Pago", [/mercado ?pago/i, /mercadopago/i]],
  ["Santander", [/santander/i]],
  ["Banamex", [/banamex/i, /citibanamex/i]],
  ["HSBC", [/\bhsbc\b/i]],
  ["Scotiabank", [/scotiabank/i]],
  ["Banco Azteca", [/banco azteca/i]],
  ["Spin by OXXO", [/spin by oxxo/i]],
  ["STP", [/\bstp\b/i]],
];

const SALIENTES = /SPEI\s+ENVIADO|transferencia\s+(?:fue\s+)?enviada|enviaste|has\s+enviado|realizaste\s+una\s+transferencia|cargo\s+SPEI|transferencia\s+exitosa\s+enviada/i;
const ENTRANTES = /SPEI\s+RECIBID|ABONO\s+SPEI|recibiste|recibido|recibimos|te\s+(?:enviaron|depositaron|transfirieron|mandaron)|dep[oó]sito|abono|te\s+lleg[oó]|cobro\s+CoDi|pago\s+CoDi/i;

const ENTIDADES = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: "\u00a0", copy: "\u00a9", reg: "\u00ae",
  aacute: "\u00e1", eacute: "\u00e9", iacute: "\u00ed", oacute: "\u00f3", uacute: "\u00fa", ntilde: "\u00f1",
  Aacute: "\u00c1", Eacute: "\u00c9", Iacute: "\u00cd", Oacute: "\u00d3", Uacute: "\u00da", Ntilde: "\u00d1",
  uuml: "\u00fc", Uuml: "\u00dc", iexcl: "\u00a1", iquest: "\u00bf", euro: "\u20ac", middot: "\u00b7", hellip: "\u2026",
  ndash: "\u2013", mdash: "\u2014", lsquo: "\u2018", rsquo: "\u2019", ldquo: "\u201c", rdquo: "\u201d", bull: "\u2022" };

export function htmlUnescape(s) {
  return String(s).replace(/&(#[xX][0-9a-fA-F]+|#\d+|[a-zA-Z][a-zA-Z0-9]*);?/g, (m, e) => {
    if (e[0] === "#") {
      const n = e[1] === "x" || e[1] === "X" ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10);
      if (!Number.isFinite(n) || n <= 0 || n > 0x10ffff) return m;
      try { return String.fromCodePoint(n); } catch { return m; }
    }
    if (e in ENTIDADES) return ENTIDADES[e];
    return m;
  });
}

export function sinAcentos(s) {
  return String(s).normalize("NFD").replace(/\p{M}/gu, "");
}

function b64ToBytes(b64) {
  const bin = atob(b64.replace(/\s+/g, ""));
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function decodeCharset(bytes, charset) {
  try { return new TextDecoder((charset || "utf-8").toLowerCase()).decode(bytes); }
  catch { return new TextDecoder("utf-8").decode(bytes); }
}

function decodeQP(s, charset, header) {
  const bytes = [];
  const t = s.replace(/=\r?\n/g, "");
  for (let i = 0; i < t.length; i++) {
    const c = t[i];
    if (c === "=" && /^[0-9A-Fa-f]{2}$/.test(t.slice(i + 1, i + 3))) {
      bytes.push(parseInt(t.slice(i + 1, i + 3), 16)); i += 2;
    } else if (header && c === "_") bytes.push(0x20);
    else bytes.push(...new TextEncoder().encode(c));
  }
  return decodeCharset(new Uint8Array(bytes), charset);
}

function decodeEncodedWords(s) {
  return String(s).replace(/=\?([^?]+)\?([bBqQ])\?([^?]*)\?=/g, (m, cs, enc, data) => {
    try {
      if (enc.toLowerCase() === "b") return decodeCharset(b64ToBytes(data), cs);
      return decodeQP(data, cs, true);
    } catch { return m; }
  });
}

function decodeTransfer(body, cte, charset) {
  const e = (cte || "").trim().toLowerCase();
  if (e === "quoted-printable") return decodeQP(body, charset, false);
  if (e === "base64") { try { return decodeCharset(b64ToBytes(body), charset); } catch { return body; } }
  return body;
}

function parseHeaders(bloque) {
  const h = {};
  const lineas = bloque.replace(/\r\n/g, "\n").split("\n");
  let actual = null;
  for (const l of lineas) {
    if (/^[ \t]/.test(l) && actual) { h[actual] += " " + l.trim(); continue; }
    const m = l.match(/^([\w-]+):\s?(.*)$/);
    if (m) { actual = m[1].toLowerCase(); h[actual] = m[2]; }
  }
  return h;
}

function charsetDe(ct) {
  const m = /charset\s*=\s*"?([\w-]+)/i.exec(ct || "");
  return m ? m[1] : "utf-8";
}

function cuerpoMime(raw) {
  const t = raw.replace(/\r\n/g, "\n");
  const i = t.indexOf("\n\n");
  if (i < 0) return { headers: {}, cuerpo: t };
  const headers = parseHeaders(t.slice(0, i));
  let cuerpo = t.slice(i + 2);
  const ct = headers["content-type"] || "text/plain";
  const bm = /boundary\s*=\s*"?([^";\s]+)"?/i.exec(ct);
  if (/multipart\//i.test(ct) && bm) {
    const partes = cuerpo.split("--" + bm[1]);
    const lista = [];
    for (const p of partes.slice(1)) {
      if (p.startsWith("--")) break;
      lista.push(cuerpoMime(p.replace(/^\n/, "")));
    }
    const plano = lista.find((x) => /text\/plain/i.test(x.tipo || "text/plain") && !/multipart/i.test(x.tipo || ""));
    const htm = lista.find((x) => /text\/html/i.test(x.tipo || ""));
    const multi = lista.find((x) => /multipart/i.test(x.tipo || ""));
    const elegido = plano || htm || multi || lista[0];
    return { headers, tipo: ct, cuerpo: elegido ? elegido.cuerpo : "" };
  }
  return { headers, tipo: ct, cuerpo: decodeTransfer(cuerpo, headers["content-transfer-encoding"], charsetDe(ct)) };
}

export function normalizarTexto(texto) {
  if (!texto) return "";
  let t = String(texto);
  if (/^(?:From|Subject|De|Asunto|Content-Type|MIME-Version):/im.test(t) && t.replace(/\r\n/g, "\n").includes("\n\n")) {
    try {
      const m = cuerpoMime(t);
      const partes = [];
      for (const h of ["from", "subject"]) {
        if (m.headers[h]) partes.push(`${h === "from" ? "From" : "Subject"}: ${decodeEncodedWords(m.headers[h])}`);
      }
      partes.push(m.cuerpo);
      t = partes.join("\n");
    } catch { /* se usa el texto tal cual */ }
  }
  t = t.replace(/<(script|style)[^>]*>[\s\S]*?<\/\1>/gi, " ");
  t = t.replace(/<br\s*\/?>|<\/p>|<\/div>|<\/tr>|<\/td>|<\/li>|<\/h\d>/gi, " \n");
  t = t.replace(/<[^>]+>/g, "");
  t = htmlUnescape(t);
  t = t.replace(/\u00a0/g, " ").replace(/\u200b/g, "");
  t = t.normalize("NFC");
  t = t.replace(/[ \t\r\f\v]+/g, " ");
  t = t.replace(/\s*\n\s*/g, "\n");
  t = t.replace(/\n+/g, "\n");
  return t.replace(/\n/g, " ").trim();
}

// Redondeo a 2 decimales como Decimal.quantize (ROUND_HALF_EVEN sobre el valor exacto).
export function centavos(bruto) {
  let s = String(bruto).trim();
  if (!/^[+-]?\d*(?:\.\d*)?$/.test(s) || !/\d/.test(s)) return null;
  let neg = false;
  if (s[0] === "+" || s[0] === "-") { neg = s[0] === "-"; s = s.slice(1); }
  let [ent, frac = ""] = s.split(".");
  ent = ent || "0";
  const dos = (frac + "00").slice(0, 2);
  let n = BigInt(ent) * 100n + BigInt(dos);
  const resto = frac.slice(2);
  if (resto) {
    const primero = resto[0];
    const otrosNoCero = /[1-9]/.test(resto.slice(1));
    if (primero > "5" || (primero === "5" && otrosNoCero)) n += 1n;
    else if (primero === "5" && !otrosNoCero && n % 2n === 1n) n += 1n;
  }
  return { neg, n };
}

export function centavosATexto(c) {
  const e = c.n / 100n, f = c.n % 100n;
  return `${c.neg && c.n !== 0n ? "-" : ""}${e}.${String(f).padStart(2, "0")}`;
}

function montoADecimal(bruto) {
  let s = bruto.trim().replace(/ /g, "").replace(/\$/g, "");
  if (!s) return null;
  if (s.includes(",") && s.includes(".")) {
    if (s.lastIndexOf(",") > s.lastIndexOf(".")) s = s.replace(/\./g, "").replace(/,/g, ".");
    else s = s.replace(/,/g, "");
  } else if (s.includes(",")) {
    const partes = s.split(",");
    if (partes[partes.length - 1].length === 2) s = s.replace(/,/g, ".");
    else s = s.replace(/,/g, "");
  }
  const c = centavos(s);
  if (!c) return null;
  return c.n > 0n && !c.neg ? centavosATexto(c) : null;
}

const NUM = String.raw`(\d{1,3}(?:[ ,]\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)`;
const PATRONES_MONTO = [
  new RegExp(String.raw`ABONO\s+SPEI\s+de\s*\$?\s*` + NUM, "i"),
  new RegExp(String.raw`(?:monto|importe|cantidad|total)\s*(?:recibido|del\s+(?:pago|dep[oó]sito|abono))?\s*[:\-]?\s*(?:MXN|MN)?\s*\$\s*` + NUM, "i"),
  new RegExp(String.raw`(?:monto|importe|cantidad|total)\s*(?:recibido|del\s+(?:pago|dep[oó]sito|abono))?\s*[:\-]\s*(?:MXN|MN)?\s*` + NUM, "i"),
  new RegExp(String.raw`(?:recibiste|te\s+(?:enviaron|depositaron|transfirieron|mandaron)|recibimos|dep[oó]sito\s+de|abono\s+de|pago\s+de|transferencia\s+de)\s*(?:un\s+(?:pago|dep[oó]sito)\s+de\s*)?\$\s*` + NUM, "i"),
  new RegExp(String.raw`\$\s*` + NUM + String.raw`\s*(?:MXN|MN|pesos)`, "i"),
  new RegExp(String.raw`\$\s*` + NUM, "i"),
  new RegExp(NUM + String.raw`\s*(?:MXN)\b`, "i"),
];

export function extraerMonto(t) {
  for (const p of PATRONES_MONTO) {
    const m = p.exec(t);
    if (m) { const d = montoADecimal(m[1]); if (d !== null) return d; }
  }
  return null;
}

function fechaIso(d, m, y) {
  if (y < 100) y += 2000;
  if (m < 1 || m > 12 || d < 1 || y < 1 || y > 9999) return null;
  const dt = new Date(Date.UTC(y, m - 1, d));
  if (dt.getUTCFullYear() !== y || dt.getUTCMonth() !== m - 1 || dt.getUTCDate() !== d) return null;
  return `${String(y).padStart(4, "0")}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;
}

const LETRAS = String.raw`[A-Za-zÁÉÍÓÚáéíóú]`;

export function extraerFecha(t) {
  let m = new RegExp(String.raw`\b(\d{1,2})[/\-\s](` + LETRAS + String.raw`{3,10})\.?[/\-\s](\d{2,4})\b`).exec(t);
  if (m && sinAcentos(m[2]).toUpperCase() in MESES) {
    const f = fechaIso(+m[1], MESES[sinAcentos(m[2]).toUpperCase()], +m[3]);
    if (f) return f;
  }
  m = new RegExp(String.raw`\b(\d{1,2})\s+de\s+(` + LETRAS + String.raw`{3,10})\s+(?:de(?:l)?\s+)?(\d{4})\b`, "i").exec(t);
  if (m && sinAcentos(m[2]).toUpperCase() in MESES) {
    const f = fechaIso(+m[1], MESES[sinAcentos(m[2]).toUpperCase()], +m[3]);
    if (f) return f;
  }
  m = /\b(\d{1,2})[/\-](\d{1,2})[/\-](\d{2,4})\b/.exec(t);
  if (m) { const f = fechaIso(+m[1], +m[2], +m[3]); if (f) return f; }
  m = /\b(\d{4})-(\d{2})-(\d{2})\b/.exec(t);
  if (m) return fechaIso(+m[3], +m[2], +m[1]);
  return null;
}

export function extraerHora(t) {
  const m = /\b(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(a\.?\s?m\.?|p\.?\s?m\.?|hrs?\.?|horas)?/i.exec(t);
  if (!m) return null;
  let h = +m[1]; const mi = +m[2], s = +(m[3] || 0);
  const ap = (m[4] || "").toLowerCase().replace(/\./g, "").replace(/ /g, "");
  if (ap === "pm" && h < 12) h += 12;
  if (ap === "am" && h === 12) h = 0;
  if (h > 23 || mi > 59 || s > 59) return null;
  return `${String(h).padStart(2, "0")}:${String(mi).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function extraerClaveRastreo(t) {
  const m = /clave\s+de\s+rastreo\s*(?:SPEI)?\s*[:\-#]?\s*([A-Za-z0-9][A-Za-z0-9\-\/.]{3,39})/i.exec(t);
  if (!m) return null;
  const clave = m[1].replace(/[.\-\/]+$/, "");
  if (NO_CLAVE.has(clave.toUpperCase())) return null;
  return clave;
}

const ETIQUETAS_CORTE = String.raw`clave\s+de\s+rastreo|referencia|fecha|hora|monto|importe|cuenta|folio|` +
  String.raw`banco|instituci[oó]n|ordenante|nota|gracias|tipo|estatus|estado|nombre|` +
  String.raw`desde|para|beneficiario|categor[ií]a|descripci[oó]n|detalle`;

function campoEtiquetado(t, etiquetas) {
  const p = new RegExp(
    "(?:" + etiquetas + String.raw`)\s*(?:de\s+pago|del\s+pago|num[eé]rica)?\s*[:\-]\s*(.+?)` +
    String.raw`(?=\s+(?:` + ETIQUETAS_CORTE + String.raw`)\b|\s*[|•]|$)`, "i");
  const m = p.exec(t);
  if (!m) return null;
  const v = m[1].replace(/^[ .,;]+|[ .,;]+$/g, "");
  return v || null;
}

export function extraerConcepto(t) {
  return campoEtiquetado(t, String.raw`concepto|motivo|mensaje|descripci[oó]n`);
}

export function extraerReferencia(t) {
  const v = campoEtiquetado(t, String.raw`(?:n[uú]mero\s+de\s+)?referencia(?:\s+num[eé]rica)?`);
  if (v) { const m = /^[A-Za-z0-9\-]+/.exec(v); return m ? m[0] : v; }
  return null;
}

export function extraerReferenciasCobro(t) {
  return [...new Set([...t.matchAll(/\bV-\d{1,6}\b/gi)].map((m) => m[0].toUpperCase()))].sort();
}

export function extraerCuentaDestino(t) {
  let m = /cuenta\s+(?:destino\s+|beneficiaria\s+)?[:\-]?\s*([*xX•]{2,}\s*\d{2,4})/i.exec(t);
  if (m) return m[1].replace(/ /g, "");
  m = /terminaci[oó]n\s+(\d{3,4})/i.exec(t);
  if (m) return "****" + m[1];
  return null;
}

export function extraerOrdenante(t) {
  let nombre = campoEtiquetado(t, String.raw`ordenante|remitente|de\s+parte\s+de|enviado\s+por`);
  if (!nombre) {
    const m = /(?:recibiste|te\s+enviaron|transferencia)\s+de\s+([A-ZÁÉÍÓÚÑ][\wÁÉÍÓÚÑáéíóúñ. ]{2,60}?)\s+(?:un|una|la|el|por|\$)/.exec(t);
    if (m) nombre = m[1].trim();
  }
  const banco = campoEtiquetado(t, String.raw`banco\s+(?:ordenante|emisor|origen)|instituci[oó]n\s+(?:ordenante|emisora)`);
  return [nombre, banco];
}

export function detectarBanco(t) {
  const cab = [...t.matchAll(/(?:From|De):\s*[^|]+?(?=\s(?:Subject|Asunto|To|Para):|$)/gi)].map((m) => m[0]).join(" ");
  for (const fuente of [cab, t]) {
    if (!fuente) continue;
    for (const [nombre, pats] of BANCOS) if (pats.some((p) => p.test(fuente))) return nombre;
  }
  if (/ABONO\s+SPEI\s+de\s*\$/i.test(t) && /SPEI\s+Recibido/i.test(t)) return "Banorte";
  return "Desconocido";
}

export function detectarTipo(t) {
  if (/CoDi/i.test(t)) return "CoDi";
  if (/SPEI/i.test(t)) return "SPEI";
  if (/transferencia|dep[oó]sito|abono/i.test(t)) return "transferencia";
  return "desconocido";
}

export function parsearAviso(texto) {
  const t = normalizarTexto(texto);
  const banco = detectarBanco(t);
  const monto = extraerMonto(t);
  const concepto = extraerConcepto(t);
  const referencia = extraerReferencia(t);
  const refsCobro = extraerReferenciasCobro(t);
  const [ordenante, bancoOrdenante] = extraerOrdenante(t);
  const saliente = SALIENTES.test(t) && !/RECIBID|ABONO|recibiste/i.test(t);
  const entrante = ENTRANTES.test(t);
  const advertencias = [];
  if (saliente) advertencias.push("Parece una transferencia ENVIADA, no un depósito recibido.");
  if (monto === null) advertencias.push("No se encontró el monto.");
  if (banco === "Banorte" && !concepto && !referencia)
    advertencias.push("El aviso de Banorte no trae concepto ni referencia: el cruce se hace por monto.");
  return {
    banco, tipo: detectarTipo(t), monto, moneda: "MXN", concepto, referencia,
    referencias_cobro: refsCobro,
    fecha: extraerFecha(t), hora: extraerHora(t),
    clave_rastreo: extraerClaveRastreo(t),
    cuenta_destino: extraerCuentaDestino(t),
    ordenante, banco_ordenante: bancoOrdenante,
    es_deposito: Boolean(monto !== null && !saliente),
    senal_entrante: entrante,
    advertencias,
  };
}
