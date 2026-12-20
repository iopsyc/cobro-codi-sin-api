// Comprobante Electrónico de Pago (CEP) de Banxico: estructura, validación y lectura.
// Port fiel a JavaScript de verifiers/cep_banxico.py. No consulta a Banxico por su cuenta.
import { htmlUnescape, sinAcentos, centavos, centavosATexto } from "./parser.js";

export const CEP_URL = "https://www.banxico.org.mx/cep/";
export const CEP_VALIDA_URL = "https://www.banxico.org.mx/cep/valida.do";

export const INSTITUCIONES = {
  BANXICO: "2001", BANAMEX: "40002", BBVA: "40012", SANTANDER: "40014",
  HSBC: "40021", BAJIO: "40030", INBURSA: "40036", MIFEL: "40042",
  SCOTIABANK: "40044", BANREGIO: "40058", INVEX: "40059", BANSI: "40060",
  AFIRME: "40062", BANORTE: "40072", BANKAOOL: "40147", AZTECA: "40127",
  COMPARTAMOS: "40130", STP: "90646", "MERCADO PAGO": "90722",
  NU: "90638", "NU MEXICO": "90638", SPIN: "90728", KLAR: "90661",
  "HEY BANCO": "40167", BANCOPPEL: "40137", UALA: "40138",
};

const PESOS_CLABE = [3, 7, 1];

export function claveInstitucion(nombreOClave) {
  if (nombreOClave === null || nombreOClave === undefined) return null;
  const s = String(nombreOClave).trim();
  if (/^\d+$/.test(s)) return s;
  const k = sinAcentos(s).toUpperCase().replace("BANCO ", "").trim();
  if (k in INSTITUCIONES) return INSTITUCIONES[k];
  for (const [nombre, clave] of Object.entries(INSTITUCIONES)) if (k.includes(nombre)) return clave;
  return null;
}

export function validarClabe(clabe) {
  const c = String(clabe || "").replace(/\s|-/g, "");
  if (!/^\d{18}$/.test(c)) return { valida: false, motivo: "La CLABE debe tener 18 dígitos." };
  let suma = 0;
  for (let i = 0; i < 17; i++) suma += (+c[i] * PESOS_CLABE[i % 3]) % 10;
  const dv = (10 - (suma % 10)) % 10;
  if (dv !== +c[17]) return { valida: false, motivo: "El dígito verificador de la CLABE no coincide." };
  return { valida: true, motivo: "CLABE válida.", banco_codigo: c.slice(0, 3) };
}

function partesFecha(y, m, d) {
  const dt = new Date(Date.UTC(y, m - 1, d));
  if (y < 1 || m < 1 || m > 12 || d < 1 || dt.getUTCFullYear() !== y || dt.getUTCMonth() !== m - 1 || dt.getUTCDate() !== d) return null;
  return `${String(d).padStart(2, "0")}-${String(m).padStart(2, "0")}-${String(y).padStart(4, "0")}`;
}

export function fechaDdmmaaaa(f) {
  if (f === null || f === undefined || f === "") return null;
  const s = String(f).trim();
  let m;
  // Igual que strptime: acepta espacios alrededor y dígitos sin cero a la izquierda.
  if ((m = /^\s*(\d{4})-(\d{1,2})-(\d{1,2})\s*$/.exec(s))) return partesFecha(+m[1], +m[2], +m[3]);
  if ((m = /^\s*(\d{1,2})-(\d{1,2})-(\d{4})\s*$/.exec(s))) return partesFecha(+m[3], +m[2], +m[1]);
  if ((m = /^\s*(\d{1,2})\/(\d{1,2})\/(\d{4})\s*$/.exec(s))) return partesFecha(+m[3], +m[2], +m[1]);
  if ((m = /^\s*(\d{1,2})\/(\d{1,2})\/(\d{2})\s*$/.exec(s))) return partesFecha(2000 + +m[3], +m[2], +m[1]);
  m = /^(\d{1,2})\/([A-Za-z]{3})\/(\d{4})/.exec(s);
  if (m) {
    const meses = ["ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC"];
    const mes = sinAcentos(m[2]).toUpperCase();
    if (meses.includes(mes)) return `${String(+m[1]).padStart(2, "0")}-${String(meses.indexOf(mes) + 1).padStart(2, "0")}-${m[3]}`;
  }
  return null;
}

function monto(m) {
  if (m === null || m === undefined || m === "") return null;
  const s = String(m).replace(/\$/g, "").replace(/,/g, "").trim();
  if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(s)) return null;
  if (/[eE]/.test(s)) {
    const n = Number(s);
    return n > 0 ? n.toFixed(2) : null;
  }
  const c = centavos(s);
  if (!c || c.neg || c.n <= 0n) return null;
  return centavosATexto(c);
}

// Codificación application/x-www-form-urlencoded igual que urllib.parse.urlencode (quote_plus).
function quotePlus(s) {
  return encodeURIComponent(String(s))
    .replace(/[!'()*]/g, (c) => "%" + c.charCodeAt(0).toString(16).toUpperCase())
    .replace(/%20/g, "+");
}

export function prepararConsultaCep({ fecha = null, clave_rastreo = null, referencia = null, emisor = null,
  receptor = null, cuenta_beneficiaria = null, monto: montoPago = null } = {}) {
  const errores = [];
  const faltantes = [];
  const f = fechaDdmmaaaa(fecha);
  if (!f) (fecha ? errores : faltantes).push("fecha del pago (dd-mm-aaaa)");
  let tipo, criterio;
  if (clave_rastreo) {
    tipo = "T"; criterio = String(clave_rastreo).trim();
    if (!/^[A-Za-z0-9\-\/.]{4,30}$/.test(criterio)) errores.push("La clave de rastreo debe ser alfanumérica de hasta 30 posiciones.");
  } else if (referencia) {
    tipo = "R"; criterio = String(referencia).trim();
    if (!/^\d{1,7}$/.test(criterio)) errores.push("El número de referencia SPEI es numérico (hasta 7 dígitos).");
  } else {
    tipo = "T"; criterio = "";
    faltantes.push("clave de rastreo o número de referencia");
  }
  const ce = claveInstitucion(emisor);
  const cr = claveInstitucion(receptor);
  if (!ce) (emisor ? errores : faltantes).push("institución emisora del pago");
  if (!cr) (receptor ? errores : faltantes).push("institución receptora del pago");
  const cuenta = String(cuenta_beneficiaria || "").replace(/\s|-/g, "");
  if (!cuenta) faltantes.push("cuenta beneficiaria");
  else if (!/^(?:\d{10}|\d{16}|\d{18})$/.test(cuenta)) errores.push("La cuenta beneficiaria debe ser CLABE (18), tarjeta (16) o celular (10 dígitos).");
  else if (cuenta.length === 18 && !validarClabe(cuenta).valida) errores.push(validarClabe(cuenta).motivo);
  const mt = monto(montoPago);
  if (!mt) ((montoPago === null || montoPago === undefined || montoPago === "") ? faltantes : errores).push("monto del pago");

  const campos = {
    fecha: f || "", tipoCriterio: tipo, criterio, emisor: ce || "", receptor: cr || "",
    cuenta, receptorParticipante: "0", monto: mt || "", tipoConsulta: "1",
  };
  const pasos = [
    `Abre el portal oficial del CEP: ${CEP_URL}`,
    `Fecha: ${f || "(pendiente)"}`,
    `Criterio: ${tipo === "T" ? "Clave de rastreo" : "Número de referencia"} = ${criterio || "(pendiente)"}`,
    `Institución emisora: ${emisor || "(pendiente)"}${ce ? ` [${ce}]` : ""}`,
    `Institución receptora: ${receptor || "(pendiente)"}${cr ? ` [${cr}]` : ""}`,
    `Cuenta beneficiaria: ${cuenta || "(pendiente)"}`,
    `Monto: ${mt || "(pendiente)"}`,
    "Pulsa «Descargar CEP» y guarda el XML para validarlo aquí.",
  ];
  return {
    listo_para_consultar: !errores.length && !faltantes.length,
    portal: CEP_URL, accion_formulario: CEP_VALIDA_URL, metodo: "POST",
    campos,
    campos_urlencoded: Object.entries(campos).map(([k, v]) => `${quotePlus(k)}=${quotePlus(v)}`).join("&"),
    errores, faltantes, pasos,
    nota: "La consulta se hace en el portal oficial de Banxico; este sistema no usa APIs de pago.",
  };
}

// ---------------------------------------------------------------- lectura de CEP XML
function decodificarEntidadesXml(v) {
  return v.replace(/&(#x[0-9a-fA-F]+|#\d+|amp|lt|gt|quot|apos);/g, (m, e) => {
    if (e === "amp") return "&"; if (e === "lt") return "<"; if (e === "gt") return ">";
    if (e === "quot") return '"'; if (e === "apos") return "'";
    const n = e[1] === "x" ? parseInt(e.slice(2), 16) : parseInt(e.slice(1), 10);
    return String.fromCodePoint(n);
  });
}

const local = (tag) => tag.split(":").pop();

// Analizador XML mínimo (suficiente para el CEP): devuelve {tag, attrib, hijos} o lanza error.
export function parsearXml(s) {
  let i = 0;
  const pila = [];
  let raiz = null;
  const err = (msg) => { throw new Error(msg); };
  while (i < s.length) {
    const lt = s.indexOf("<", i);
    if (lt < 0) break;
    if (!pila.length && raiz && s.slice(i, lt).trim()) err("junk after document element");
    i = lt;
    if (s.startsWith("<!--", i)) { const j = s.indexOf("-->", i + 4); if (j < 0) err("unclosed comment"); i = j + 3; continue; }
    if (s.startsWith("<?", i)) { const j = s.indexOf("?>", i + 2); if (j < 0) err("unclosed processing instruction"); i = j + 2; continue; }
    if (s.startsWith("<!DOCTYPE", i) || s.startsWith("<!doctype", i)) {
      let j = i, prof = 0;
      for (; j < s.length; j++) { if (s[j] === "[") prof++; else if (s[j] === "]") prof--; else if (s[j] === ">" && prof <= 0) break; }
      if (j >= s.length) err("unclosed doctype");
      i = j + 1; continue;
    }
    if (s.startsWith("<![CDATA[", i)) {
      const j = s.indexOf("]]>", i + 9); if (j < 0) err("unclosed CDATA");
      i = j + 3; continue;
    }
    if (s.startsWith("</", i)) {
      const j = s.indexOf(">", i); if (j < 0) err("unclosed token");
      const nombre = s.slice(i + 2, j).trim();
      const arriba = pila.pop();
      if (!arriba) err(`mismatched tag: unexpected </${nombre}>`);
      if (arriba.tag !== nombre) err(`mismatched tag: expected </${arriba.tag}>, got </${nombre}>`);
      i = j + 1; continue;
    }
    const m = /^<([^\s/>]+)([\s\S]*?)(\/?)>/.exec(s.slice(i));
    if (!m) err("not well-formed (invalid token)");
    const nodo = { tag: m[1], attrib: {}, hijos: [] };
    const attrs = m[2];
    const re = /([^\s=]+)\s*=\s*("([^"]*)"|'([^']*)')/g;
    let a;
    while ((a = re.exec(attrs))) nodo.attrib[a[1]] = decodificarEntidadesXml(a[3] !== undefined ? a[3] : a[4]);
    if (pila.length) pila[pila.length - 1].hijos.push(nodo);
    else if (raiz) err("junk after document element");
    else raiz = nodo;
    if (!m[3]) pila.push(nodo);
    i += m[0].length;
  }
  if (pila.length) err(`no element found: unclosed <${pila[pila.length - 1].tag}>`);
  if (!raiz) err("no element found");
  return raiz;
}

export function parsearCep(contenido) {
  const s = String(contenido || "").trim();
  const datos = { formato: null };
  if (s.startsWith("<")) {
    datos.formato = "xml";
    let raiz;
    try { raiz = parsearXml(s); }
    catch (e) { return { formato: "xml", valido: false, errores: [`XML inválido: ${e.message}`] }; }
    const attrs = {};
    for (const [k, v] of Object.entries(raiz.attrib)) attrs[local(k)] = v;
    const g = (o, k) => (k in o ? o[k] : null);
    datos.fecha_operacion = g(attrs, "FechaOperacion");
    datos.hora = g(attrs, "Hora");
    datos.clave_rastreo = attrs.claveRastreo || attrs.ClaveRastreo || null;
    datos.numero_certificado = g(attrs, "numeroCertificado");
    datos.sello = g(attrs, "sello");
    datos.cadena_cda = g(attrs, "cadenaCDA");
    for (const hijo of raiz.hijos) {
      const nombre = local(hijo.tag);
      const a = {};
      for (const [k, v] of Object.entries(hijo.attrib)) a[local(k)] = v;
      if (nombre === "Beneficiario") {
        datos.beneficiario = g(a, "Nombre");
        datos.cuenta_beneficiaria = g(a, "Cuenta");
        datos.banco_receptor = g(a, "BancoReceptor");
        datos.concepto = g(a, "Concepto");
        datos.monto = monto(g(a, "MontoPago"));
        datos.referencia_numerica = a.ReferenciaNumerica || a.Referencia || null;
      } else if (nombre === "Ordenante") {
        datos.ordenante = g(a, "Nombre");
        datos.banco_emisor = g(a, "BancoEmisor");
        datos.cuenta_ordenante = g(a, "Cuenta");
      }
    }
  } else {
    datos.formato = "texto";
    let t = htmlUnescape(s.replace(/<[^>]+>/g, " "));
    t = t.replace(/\s+/g, " ");
    let m = /clave\s+de\s+rastreo\s*[:\-]?\s*([A-Za-z0-9\-\/.]{4,40})/i.exec(t);
    datos.clave_rastreo = m ? m[1] : null;
    m = /monto\s*[:\-]?\s*\$?\s*([\d,]+\.\d{2})/i.exec(t);
    datos.monto = m ? monto(m[1]) : null;
    m = /(\d{1,2}\s+de\s+[a-záéíóú]+\s+de\s+\d{4}|\d{2}[/\-]\d{2}[/\-]\d{4}|\d{4}-\d{2}-\d{2})/i.exec(t);
    datos.fecha_operacion = m ? m[1] : null;
    m = /concepto(?:\s+del\s+pago)?\s*[:\-]?\s*(.+?)(?=\s+(?:Clave|Referencia|IVA|Monto|Cuenta|Banco)\b|$)/i.exec(t);
    datos.concepto = m ? m[1].trim() : null;
    m = /referencia(?:\s+num[eé]rica)?\s*[:\-]?\s*(\d+)/i.exec(t);
    datos.referencia_numerica = m ? m[1] : null;
    m = /cuenta(?:\s+beneficiaria)?\s*[:\-]?\s*\**(\d{4,18})/i.exec(t);
    datos.cuenta_beneficiaria = m ? m[1] : null;
  }
  const faltan = ["clave_rastreo", "monto"].filter((k) => !datos[k]);
  datos.valido = !faltan.length;
  datos.errores = faltan.map((k) => `Falta ${k} en el CEP.`);
  return datos;
}

const soloDigitos = (s) => String(s).replace(/\D/g, "");

export function cotejarCep(cep, cobro, claveAviso = null, cuentaNegocio = null) {
  const revisiones = [];
  let ok = true;
  const igualMonto = (a, b) => {
    const ca = centavos(String(a).replace(/,/g, "")), cb = centavos(String(b).replace(/,/g, ""));
    return ca && cb && ca.n === cb.n && ca.neg === cb.neg;
  };
  if (cep.monto !== null && cep.monto !== undefined) {
    const coincide = igualMonto(cep.monto, cobro.monto);
    revisiones.push({ campo: "monto", coincide });
    ok = ok && coincide;
  }
  if (claveAviso && cep.clave_rastreo) {
    const coincide = cep.clave_rastreo.trim().toUpperCase() === claveAviso.trim().toUpperCase();
    revisiones.push({ campo: "clave_rastreo", coincide });
    ok = ok && coincide;
  }
  if (cuentaNegocio && cep.cuenta_beneficiaria) {
    const cb = soloDigitos(cep.cuenta_beneficiaria);
    const coincide = Boolean(cb) && soloDigitos(cuentaNegocio).endsWith(cb.slice(-4));
    revisiones.push({ campo: "cuenta_beneficiaria", coincide });
    ok = ok && coincide;
  }
  const concepto = ["concepto", "referencia_numerica"].map((k) => String(cep[k] || "")).join(" ");
  if (cobro.referencia && concepto.toUpperCase().includes(String(cobro.referencia).toUpperCase()))
    revisiones.push({ campo: "referencia_cobro", coincide: true });
  return { coincide: Boolean(ok && revisiones.length), revisiones };
}
