// Núcleo del cobro directo CoDi/SPEI a 0 % comisión (sin APIs de pago).
// Port a JavaScript de nucleo.py. A diferencia de la versión local (SQLite), aquí el estado
// viaja con cada petición: el navegador de cada visitante guarda su propio estado, así que
// varias personas pueden probar la demo al mismo tiempo sin pisarse.
import { parsearAviso, centavos, centavosATexto } from "./parser.js";
import * as cepBanxico from "./cep.js";

export const FRASE_CODI = "Cobrar con CoDi es gratis. Pagar con CoDi es gratis.";
export const CREDITO = "Jazmín Calderón · Human Aurora AI Lab en colaboración con RYA";
export const TZ = "America/Mexico_City";

export const CONFIG_DEFECTO = {
  negocio: "Negocio EJEMPLO",
  titular: "Titular EJEMPLO",
  banco: "Banorte",
  clabe: "072000000000000009",
  qr_imagen: "/static/qr-codi-ejemplo.svg",
  referencia_inicial: 101,
  ventana_horas: 24,
  voz_activa: true,
};

export function estadoNuevo() {
  return { version: 1, config: { ...CONFIG_DEFECTO }, cobros: [], avisos: [], cep: {}, siguiente_aviso: 1 };
}

export function normalizarEstado(e) {
  const base = estadoNuevo();
  if (!e || typeof e !== "object") return base;
  const s = {
    version: 1,
    config: { ...base.config, ...(e.config && typeof e.config === "object" ? e.config : {}) },
    cobros: Array.isArray(e.cobros) ? e.cobros.slice(-500) : [],
    avisos: Array.isArray(e.avisos) ? e.avisos.slice(-500) : [],
    cep: e.cep && typeof e.cep === "object" ? e.cep : {},
    siguiente_aviso: Number.isInteger(e.siguiente_aviso) ? e.siguiente_aviso : 1,
  };
  return s;
}

// ---------------------------------------------------------------- tiempo (hora CDMX)
function partesCdmx(d) {
  const f = new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23", timeZoneName: "longOffset" });
  const p = Object.fromEntries(f.formatToParts(d).map((x) => [x.type, x.value]));
  let off = (p.timeZoneName || "GMT-06:00").replace("GMT", "") || "+00:00";
  if (!/^[+-]/.test(off)) off = "+" + off;
  if (off.length === 3) off += ":00";
  return { ...p, off };
}

export function ahoraIso(d = new Date()) {
  const p = partesCdmx(d);
  return `${p.year}-${p.month}-${p.day}T${p.hour}:${p.minute}:${p.second}${p.off}`;
}

function fLocal(iso) {
  try {
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso || "—";
    const p = partesCdmx(d);
    return `${p.day}/${p.month}/${p.year} ${p.hour}:${p.minute}:${p.second}`;
  } catch { return iso || "—"; }
}

// ---------------------------------------------------------------- montos
export function normalizarMonto(valor) {
  let s;
  if (typeof valor === "number") {
    if (!Number.isFinite(valor)) throw new Error("El monto no es válido.");
    s = String(valor);
  } else {
    s = String(valor ?? "").trim().replace(/\$/g, "").replace(/ /g, "");
    if (s.includes(",") && !s.includes(".") && s.split(",").pop().length === 2) s = s.replace(/,/g, ".");
    s = s.replace(/,/g, "");
  }
  const c = s === "" ? null : centavos(s);
  if (!c) throw new Error("El monto no es válido.");
  if (c.neg || c.n <= 0n) throw new Error("El monto debe ser mayor que cero.");
  if (c.n > 999999999n) throw new Error("El monto es demasiado grande.");
  return centavosATexto(c);
}

export function formatoMonto(m) {
  const c = centavos(String(m));
  const ent = (c.n / 100n).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return `$${c.neg ? "-" : ""}${ent}.${String(c.n % 100n).padStart(2, "0")} MXN`;
}

function conFormato(c) {
  return c ? { ...c, monto_formato: formatoMonto(c.monto) } : null;
}

// ---------------------------------------------------------------- config
export function guardarConfig(estado, cambios) {
  for (const k of ["negocio", "titular", "banco", "clabe", "qr_imagen", "voz_activa"]) {
    if (k in cambios && cambios[k] !== null && cambios[k] !== undefined && cambios[k] !== "") {
      let v = cambios[k];
      if (typeof v === "string") v = v.slice(0, k === "qr_imagen" ? 2_000_000 : 120);
      estado.config[k] = v;
    }
  }
  return estado.config;
}

// ---------------------------------------------------------------- cobros
function buscar(estado, ref) {
  return estado.cobros.find((c) => c.referencia === ref) || null;
}

export function crearCobro(estado, monto, concepto = null) {
  const m = normalizarMonto(monto);
  const conc = String(concepto ?? "").trim().slice(0, 120) || null;
  const maxN = estado.cobros.reduce((a, c) => Math.max(a, c.numero || 0), 0);
  const n = (maxN || (Number(estado.config.referencia_inicial ?? 101) - 1)) + 1;
  const ref = `V-${n}`;
  const c = { referencia: ref, numero: n, monto: m, concepto: conc, estado: "pendiente",
    creado: ahoraIso(), confirmado: null, metodo_cruce: null, aviso_id: null };
  estado.cobros.push(c);
  return conFormato(c);
}

export function estadoCobro(estado, referencia) {
  const ref = String(referencia || "").trim().toUpperCase();
  const base = buscar(estado, ref);
  if (!base) return null;
  const c = conFormato(base);
  if (c.aviso_id) {
    const a = estado.avisos.find((x) => x.id === c.aviso_id);
    c.aviso = a ? Object.fromEntries(["banco", "tipo", "monto", "fecha", "hora", "clave_rastreo", "concepto"].map((k) => [k, a[k] ?? null])) : null;
  } else c.aviso = null;
  const cep = estado.cep[ref];
  c.cep = cep ? { datos: cep.datos, cotejo: cep.cotejo ?? null } : null;
  c.recibo_disponible = c.estado === "confirmado";
  return c;
}

export function listarCobros(estado, limite = 50) {
  return [...estado.cobros].sort((a, b) => b.numero - a.numero).slice(0, limite).map(conFormato);
}

export function cancelarCobro(estado, referencia) {
  const ref = String(referencia || "").trim().toUpperCase();
  const c = buscar(estado, ref);
  if (c && ["pendiente", "revision"].includes(c.estado)) c.estado = "cancelado";
  return estadoCobro(estado, ref);
}

// ---------------------------------------------------------------- avisos
async function sha256hex(s) {
  const buf = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(s));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function huella(aviso, texto) {
  if (aviso.clave_rastreo) return "CR:" + aviso.clave_rastreo.toUpperCase();
  // Python usa str(None) == "None" cuando falta un campo; se replica para la misma huella.
  base = ["banco", "monto", "fecha", "hora", "concepto"].map((k) => (aviso[k] === null || aviso[k] === undefined ? "None" : String(aviso[k]))).join("|");
  if (!aviso.fecha) base += "|" + texto.replace(/\s+/g, " ").trim();
  return "H:" + (await sha256hex(base)).slice(0, 24);
}

export async function procesarAvisoBancario(estado, texto) {
  const aviso = parsearAviso(texto);
  const res = { aviso, resultado: null, cobro: null, mensaje: "" };
  let elegido = null, metodo = null;
  const h = await huella(aviso, texto);
  const previo = estado.avisos.find((a) => a.huella === h);
  if (previo) {
    res.resultado = "duplicado"; res.mensaje = "Este aviso ya se había procesado antes.";
    if (previo.cobro) res.cobro = estadoCobro(estado, previo.cobro);
    return res;
  }
  const registrar = (resultado, cobroRef, detalle) => {
    const a = { id: estado.siguiente_aviso++, recibido: ahoraIso(), huella: h, banco: aviso.banco, tipo: aviso.tipo,
      monto: aviso.monto, concepto: aviso.concepto, referencia_banco: aviso.referencia, fecha: aviso.fecha,
      hora: aviso.hora, clave_rastreo: aviso.clave_rastreo, resultado, cobro: cobroRef, detalle,
      texto: String(texto).slice(0, 20000) };
    estado.avisos.push(a);
    return a.id;
  };
  if (!aviso.es_deposito || aviso.monto === null) {
    registrar("ignorado", null, aviso.advertencias.join("; "));
    res.resultado = "ignorado"; res.mensaje = "El correo no parece un depósito recibido con monto. No se confirmó nada.";
    return res;
  }
  const monto = aviso.monto;
  const refs = [...(aviso.referencias_cobro || [])];
  let resultado = null, detalle = "";
  if (refs.length) {
    const encontrados = estado.cobros.filter((c) => refs.includes(c.referencia)).sort((a, b) => a.numero - b.numero);
    const pendientes = encontrados.filter((c) => ["pendiente", "revision"].includes(c.estado));
    if (!encontrados.length) { resultado = "sin_cobro"; detalle = `La referencia ${refs.join(", ")} no existe.`; }
    else if (!pendientes.length) { resultado = "sin_cobro"; detalle = `El cobro ${encontrados[0].referencia} ya estaba ${encontrados[0].estado}.`; }
    else {
      const c = pendientes[0];
      if (c.monto === monto) { elegido = c; metodo = "referencia"; }
      else {
        c.estado = "revision";
        detalle = `El cobro ${c.referencia} es por ${formatoMonto(c.monto)} pero el depósito fue de ${formatoMonto(monto)}. Queda en revisión.`;
        const aid = registrar("monto_distinto", c.referencia, detalle);
        c.aviso_id = aid;
        Object.assign(res, { resultado: "monto_distinto", mensaje: detalle, cobro: estadoCobro(estado, c.referencia) });
        return res;
      }
    }
  } else {
    const horas = Number(estado.config.ventana_horas ?? 24);
    const desde = Date.now() - horas * 3600_000;
    const cands = estado.cobros
      .filter((c) => ["pendiente", "revision"].includes(c.estado) && c.monto === monto && new Date(c.creado).getTime() >= desde)
      .sort((a, b) => a.numero - b.numero);
    if (cands.length === 1) { elegido = cands[0]; metodo = "monto"; }
    else if (cands.length > 1) {
      const c = cands[0];
      c.estado = "revision";
      detalle = `Hay ${cands.length} cobros pendientes por ${formatoMonto(monto)} (${cands.map((x) => x.referencia).join(", ")}). Revisa y confirma a mano.`;
      const aid = registrar("ambiguo", c.referencia, detalle);
      c.aviso_id = aid;
      Object.assign(res, { resultado: "ambiguo", mensaje: detalle, cobro: estadoCobro(estado, c.referencia),
        candidatos: cands.map((x) => x.referencia) });
      return res;
    } else { resultado = "sin_cobro"; detalle = `No hay cobros pendientes por ${formatoMonto(monto)}.`; }
  }
  if (elegido === null) {
    registrar(resultado || "sin_cobro", null, detalle);
    Object.assign(res, { resultado: resultado || "sin_cobro", mensaje: detalle || "No se encontró un cobro que coincida." });
    return res;
  }
  const aid = registrar("confirmado", elegido.referencia, `Cruce por ${metodo}.`);
  Object.assign(elegido, { estado: "confirmado", confirmado: ahoraIso(), metodo_cruce: metodo, aviso_id: aid });
  const recibo = emitirRecibo(estado, elegido.referencia);
  const cobro = estadoCobro(estado, elegido.referencia);
  Object.assign(res, { resultado: "confirmado", cobro, recibo,
    mensaje: `Pago confirmado: ${cobro.referencia} por ${cobro.monto_formato} (cruce por ${metodo}).` });
  return res;
}

export function confirmarManual(estado, referencia) {
  const ref = String(referencia || "").trim().toUpperCase();
  const c = buscar(estado, ref);
  if (!c) return null;
  if (["confirmado", "cancelado"].includes(c.estado)) return estadoCobro(estado, ref);
  Object.assign(c, { estado: "confirmado", confirmado: ahoraIso(), metodo_cruce: "manual" });
  emitirRecibo(estado, ref);
  return estadoCobro(estado, ref);
}

export function listarAvisos(estado, limite = 30) {
  const campos = ["id", "recibido", "banco", "tipo", "monto", "concepto", "referencia_banco", "fecha", "hora", "clave_rastreo", "resultado", "cobro", "detalle"];
  return [...estado.avisos].sort((a, b) => b.id - a.id).slice(0, limite).map((a) => Object.fromEntries(campos.map((k) => [k, a[k] ?? null])));
}

// ---------------------------------------------------------------- CEP
export function verificarCep(estado, referencia, contenidoCep = null, emisor = null) {
  const cobro = estadoCobro(estado, referencia);
  if (!cobro) return { ok: false, mensaje: `No existe el cobro ${referencia}.` };
  const cfg = estado.config;
  const aviso = cobro.aviso || {};
  const consulta = cepBanxico.prepararConsultaCep({
    fecha: aviso.fecha || (cobro.confirmado || cobro.creado).slice(0, 10),
    clave_rastreo: aviso.clave_rastreo,
    emisor: emisor || aviso.banco_ordenante || null,
    receptor: cfg.banco,
    cuenta_beneficiaria: cfg.clabe,
    monto: cobro.monto,
  });
  const salida = { ok: true, referencia: cobro.referencia, consulta, cep: null, cotejo: null };
  if (contenidoCep) {
    const datos = cepBanxico.parsearCep(contenidoCep);
    const cotejo = datos.valido ? cepBanxico.cotejarCep(datos, cobro, aviso.clave_rastreo, cfg.clabe) : null;
    estado.cep[cobro.referencia] = { datos, cotejo, registrado: ahoraIso() };
    salida.cep = datos; salida.cotejo = cotejo;
  }
  return salida;
}

// ---------------------------------------------------------------- recibos
function bloqueCep(cobro, cfg) {
  const aviso = cobro.aviso || {};
  const consulta = cepBanxico.prepararConsultaCep({
    fecha: aviso.fecha || (cobro.confirmado || cobro.creado).slice(0, 10),
    clave_rastreo: aviso.clave_rastreo,
    emisor: aviso.banco_ordenante || null,
    receptor: cfg.banco,
    cuenta_beneficiaria: cfg.clabe,
    monto: cobro.monto,
  });
  const c = consulta.campos;
  const L = ["COMPROBANTE ELECTRÓNICO DE PAGO (CEP)", "-".repeat(44), `Portal oficial:   ${cepBanxico.CEP_URL}`];
  L.push(`Fecha:            ${c.fecha || "—"}`);
  L.push(`Clave de rastreo: ${c.criterio || "—"}`);
  L.push(`Banco receptor:   ${cfg.banco ?? "—"}` + (c.receptor ? ` [${c.receptor}]` : ""));
  L.push(`Banco emisor:     ${aviso.banco_ordenante || "No viene en el aviso (ver CEP)"}`);
  L.push(`Monto:            ${cobro.monto_formato}`);
  const cep = cobro.cep;
  if (cep) {
    const d = cep.datos;
    L.push(`CEP registrado:   ${d.valido ? "leído" : "revisar"}`);
    if (d.sello) L.push(`Sello digital:    ${[...String(d.sello)].slice(0, 32).join("")}…`);
    if (cep.cotejo) L.push(`Cotejo con cobro: ${cep.cotejo.coincide ? "coincide" : "revisar"}`);
  } else L.push("CEP registrado:   pendiente (se valida después en el portal oficial)");
  return L;
}

export function emitirRecibo(estado, referencia) {
  const cobro = estadoCobro(estado, referencia);
  if (!cobro) return { ok: false, mensaje: `No existe el cobro ${referencia}.` };
  if (cobro.estado !== "confirmado") return { ok: false, mensaje: `El cobro ${cobro.referencia} todavía no está confirmado.` };
  const cfg = estado.config;
  const aviso = cobro.aviso || {};
  const ref = cobro.referencia;
  const lineas = [
    "=".repeat(44),
    `RECIBO DE PAGO  ${ref}`,
    "=".repeat(44),
    `Negocio:          ${cfg.negocio ?? "None"}`,
    `Referencia:       ${ref}`,
    `Concepto:         ${cobro.concepto || "—"}`,
    `Monto:            ${cobro.monto_formato}`,
    "Estado:           PAGADO",
    `Cobro creado:     ${fLocal(cobro.creado)}`,
    `Confirmado:       ${fLocal(cobro.confirmado)} (hora CDMX)`,
    `Cruce:            por ${cobro.metodo_cruce || "—"}`,
    `Medio:            ${aviso.tipo || "SPEI"} directo a la cuenta del negocio`,
    "Comisión:         0 %",
    "",
    "AVISO DEL BANCO",
    "-".repeat(44),
    `Banco:            ${aviso.banco || (cobro.metodo_cruce === "manual" ? "Confirmación manual" : "—")}`,
    `Fecha depósito:   ${((aviso.fecha || "—") + " " + (aviso.hora || "")).replace(/\s+$/, "")}`,
    `Clave de rastreo: ${aviso.clave_rastreo || "—"}`,
    `Concepto banco:   ${aviso.concepto || "—"}`,
    "",
  ];
  lineas.push(...bloqueCep(cobro, cfg));
  lineas.push("", "-".repeat(44), FRASE_CODI, CREDITO, "=".repeat(44), "");
  const txt = lineas.join("\n");
  const datos = {
    recibo: ref, negocio: cfg.negocio ?? null, referencia: ref, concepto: cobro.concepto ?? null,
    monto: cobro.monto, moneda: "MXN", estado: "PAGADO", creado: cobro.creado, confirmado: cobro.confirmado,
    metodo_cruce: cobro.metodo_cruce ?? null, comision: "0%", aviso_banco: cobro.aviso ? aviso : null,
    cep: cobro.cep ?? null, cep_portal: cepBanxico.CEP_URL, frase_codi: FRASE_CODI, credito: CREDITO,
  };
  return { ok: true, referencia: ref, txt: `recibo-${ref}.txt`, json: `recibo-${ref}.json`,
    url_txt: `/recibos/${ref}.txt`, url_json: `/recibos/${ref}.json`, url_vista: `/recibo/${ref}`,
    contenido_txt: txt, contenido_json: JSON.stringify(datos, null, 2) };
}

export function leerRecibo(estado, referencia, formato = "txt") {
  const ref = String(referencia || "").trim().toUpperCase();
  if (!/^V-\d{1,6}$/.test(ref) || !["txt", "json"].includes(formato)) return null;
  const r = emitirRecibo(estado, ref);
  if (!r.ok) return null;
  return formato === "txt" ? r.contenido_txt : r.contenido_json;
}

// ---------------------------------------------------------------- capa IA (fase 4)
export const HERRAMIENTAS = [
  { nombre: "crear_cobro", descripcion: "Crea un cobro con monto y concepto opcional; devuelve la referencia corta (V-###).",
    parametros: { monto: "número", concepto: "texto opcional" } },
  { nombre: "procesar_aviso_bancario", descripcion: "Lee el aviso de depósito que mandó el banco, lo cruza con el cobro y lo confirma si coincide.",
    parametros: { texto_correo: "texto del correo del banco" } },
  { nombre: "estado_cobro", descripcion: "Dice si un cobro está esperando pago, en revisión o confirmado.",
    parametros: { referencia: "V-###" } },
  { nombre: "verificar_cep", descripcion: "Prepara la consulta del CEP oficial de Banxico y, si se da el CEP descargado, lo coteja.",
    parametros: { referencia: "V-###", contenido_cep: "XML o texto opcional", emisor: "banco emisor opcional" } },
  { nombre: "emitir_recibo", descripcion: "Genera el recibo .txt y .json de un cobro confirmado.",
    parametros: { referencia: "V-###" } },
];

function pesos(monto) {
  const c = centavos(String(monto));
  const entero = Number(c.n / 100n);
  const cent = Number(c.n % 100n);
  let txt = entero !== 1 ? `${entero.toLocaleString("en-US")} pesos` : "1 peso";
  if (cent) txt += ` con ${cent} centavos`;
  return txt;
}

export const ia = {
  crear_cobro(estado, monto, concepto = null) {
    let c;
    try { c = crearCobro(estado, monto, concepto); }
    catch (e) { return { ok: false, voz: e.message, pantalla: e.message, datos: null }; }
    const voz = `Cobro ${c.referencia} por ${pesos(c.monto)}. Muestra el código QR o la CLABE para pagar.`;
    return { ok: true, voz, pantalla: `Cobro ${c.referencia} · ${c.monto_formato} · Esperando pago…`, referencia: c.referencia, datos: c };
  },
  async procesar_aviso_bancario(estado, texto) {
    const r = await procesarAvisoBancario(estado, texto);
    const c = r.cobro;
    const resultado = r.resultado;
    let voz, pantalla;
    if (resultado === "confirmado") {
      voz = `¡Pago confirmado! Recibimos ${pesos(c.monto)} del cobro ${c.referencia}. Aquí tienes tu recibo.`;
      pantalla = `¡Pago confirmado! ${c.referencia} · ${c.monto_formato}`;
    } else if (resultado === "duplicado") {
      voz = "Ese aviso del banco ya lo habíamos registrado."; pantalla = r.mensaje;
    } else if (["ambiguo", "monto_distinto"].includes(resultado)) {
      voz = "Llegó un depósito, pero necesito que lo revises antes de confirmarlo."; pantalla = r.mensaje;
    } else if (resultado === "ignorado") {
      voz = "Ese correo no parece un depósito recibido."; pantalla = r.mensaje;
    } else {
      voz = "Llegó un depósito, pero no encontré un cobro pendiente que coincida."; pantalla = r.mensaje;
    }
    return { ok: resultado === "confirmado", resultado, voz, pantalla, datos: r };
  },
  estado_cobro(estado, referencia) {
    const c = estadoCobro(estado, referencia);
    if (!c) { const m = `No encuentro el cobro ${referencia}.`; return { ok: false, voz: m, pantalla: m, datos: null }; }
    let voz, pantalla;
    if (c.estado === "confirmado") { voz = `El cobro ${c.referencia} ya está pagado: ${pesos(c.monto)}.`; pantalla = `¡Pago confirmado! ${c.referencia}`; }
    else if (c.estado === "revision") { voz = `El cobro ${c.referencia} está en revisión.`; pantalla = `En revisión · ${c.referencia}`; }
    else if (c.estado === "cancelado") { voz = `El cobro ${c.referencia} fue cancelado.`; pantalla = `Cancelado · ${c.referencia}`; }
    else { voz = `El cobro ${c.referencia} por ${pesos(c.monto)} sigue esperando el pago.`; pantalla = `Esperando pago… ${c.referencia}`; }
    return { ok: true, estado: c.estado, voz, pantalla, datos: c };
  },
  verificar_cep(estado, referencia, contenido = null, emisor = null) {
    const r = verificarCep(estado, referencia, contenido, emisor);
    if (!r.ok) return { ok: false, voz: r.mensaje, pantalla: r.mensaje, datos: r };
    let voz, pantalla;
    if (r.cep) {
      voz = r.cotejo && r.cotejo.coincide
        ? `El comprobante CEP del cobro ${r.referencia} coincide con el pago.`
        : `Revisé el comprobante CEP del cobro ${r.referencia}; conviene revisarlo a mano.`;
      pantalla = voz;
    } else if (r.consulta.listo_para_consultar) {
      voz = "Ya tengo los datos para consultar el comprobante CEP en el portal oficial de Banxico.";
      pantalla = "Consulta CEP lista: " + r.consulta.portal;
    } else {
      const faltan = [...r.consulta.faltantes, ...r.consulta.errores].join(", ") || "datos";
      voz = `Para consultar el CEP falta: ${faltan}.`; pantalla = voz;
    }
    return { ok: true, voz, pantalla, datos: r };
  },
  emitir_recibo(estado, referencia) {
    const r = emitirRecibo(estado, referencia);
    if (!r.ok) return { ok: false, voz: r.mensaje, pantalla: r.mensaje, datos: r };
    return { ok: true, voz: `Aquí está tu recibo del cobro ${r.referencia}.`, pantalla: `Recibo ${r.referencia} listo`,
      recibo_texto: r.contenido_txt, datos: r };
  },
};
