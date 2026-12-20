// Demo web en vivo del cobro directo CoDi/SPEI a 0 % comisión, sin APIs de pago.
// Cloudflare Worker: sirve la interfaz móvil y una API sin estado en el servidor.
// El estado de cada visitante (sus cobros, avisos y CEP) viaja en cada petición desde
// su navegador, así varias personas pueden probar la demo a la vez sin pisarse.
import * as N from "./nucleo.js";
import { parsearAviso } from "./parser.js";
import * as CEP from "./cep.js";
import { ARCHIVOS } from "./assets.js";

const EJEMPLOS_NOMBRES = {
  "banorte_spei_recibido_EJEMPLO.txt": "Banorte · SPEI Recibido (texto, $250.00)",
  "banorte_spei_recibido_EJEMPLO.html": "Banorte · SPEI Recibido (HTML, $1,480.00)",
  "bbva_deposito_EJEMPLO.txt": "BBVA · con referencia V-107 ($320.00)",
  "nu_deposito_EJEMPLO.txt": "Nu · transferencia recibida ($150.00)",
  "mercado_pago_deposito_EJEMPLO.txt": "Mercado Pago · con referencia V-109 ($99.50)",
  "generico_deposito_EJEMPLO.txt": "Genérico · con referencia V-110 ($75.00)",
  "spei_enviado_EJEMPLO.txt": "SPEI ENVIADO (no es depósito, se ignora)",
};

const SEGURIDAD = {
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "strict-origin-when-cross-origin",
};

function json(cuerpo, codigo = 200, extra = {}) {
  return new Response(JSON.stringify(cuerpo), {
    status: codigo,
    headers: { "Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store", ...SEGURIDAD, ...extra },
  });
}
function texto(cuerpo, codigo = 200, tipo = "text/plain; charset=utf-8", extra = {}) {
  return new Response(cuerpo, { status: codigo, headers: { "Content-Type": tipo, "Cache-Control": "no-store", ...SEGURIDAD, ...extra } });
}

async function leerJson(request) {
  const crudo = await request.text();
  if (crudo.length > 4_000_000) throw new Error("Contenido demasiado grande.");
  if (!crudo.trim()) return {};
  if ((request.headers.get("Content-Type") || "").includes("application/json")) return JSON.parse(crudo);
  return { texto: crudo };
}

function escapar(s) {
  return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#x27;");
}

function reciboHtml(txt) {
  const out = [];
  for (const linea of txt.split("\n")) {
    const l = linea.replace(/\s+$/, "");
    if (!l || [...l].every((c) => c === "=" || c === "-")) continue;
    if (l.includes(":") && !l.startsWith("http")) {
      const i = l.indexOf(":");
      let k = l.slice(0, i), v = l.slice(i + 1);
      if (k.trim().startsWith("Portal oficial")) v = l.split("Portal oficial:")[1];
      out.push(`<div class="rr"><dt>${escapar(k.trim())}</dt><dd>${escapar(v.trim())}</dd></div>`);
    } else if (l === l.toUpperCase() || l.startsWith("RECIBO DE PAGO")) {
      out.push(`<div class="rt">${escapar(l.trim())}</div>`);
    } else out.push(`<div class="rp">${escapar(l.trim())}</div>`);
  }
  return out.join("");
}

function vistaRecibo(estado, ref) {
  const txt = N.leerRecibo(estado, ref, "txt");
  if (txt === null) return null;
  const js = N.leerRecibo(estado, ref, "json");
  const datos = js ? JSON.parse(js) : {};
  return `<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Recibo ${escapar(ref)}</title>
<link rel="stylesheet" href="/static/estilos.css"></head>
<body class="recibo-pagina">
<main class="recibo-hoja">
<div class="recibo-sello">PAGADO</div>
<h1>Recibo ${escapar(ref)}</h1>
<p class="muted">${escapar(String(datos.negocio || ""))}</p>
<dl class="recibo-lista">${reciboHtml(txt)}</dl>
<div class="acciones no-imprimir">
<button onclick="window.print()" class="btn primario">Imprimir / Guardar PDF</button>
<a class="btn" href="/recibos/${escapar(ref)}.txt" download>Descargar .txt</a>
<a class="btn" href="/recibos/${escapar(ref)}.json" download>Descargar .json</a>
<a class="btn" href="/cobro/${escapar(ref)}">Volver al cobro</a>
</div>
</main><script src="/static/recibo.js"></script></body></html>`;
}

function activo(ruta) {
  const a = ARCHIVOS[ruta];
  if (!a) return json({ error: "No encontrado" }, 404);
  return new Response(a.texto, { status: 200, headers: { "Content-Type": a.tipo, "Cache-Control": "no-cache", ...SEGURIDAD } });
}

async function ejemploTexto(env, request, nombre) {
  const a = ARCHIVOS["/ejemplos/" + nombre];
  return a ? a.texto : null;
}

const REF = "(V-\\d{1,6})";

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const ruta = decodeURIComponent(url.pathname);
    const metodo = request.method;
    let m;

    // ---------------------------------------------------------- páginas y estáticos
    if (metodo === "GET" || metodo === "HEAD") {
      if (ruta === "/" || ruta === "/index.html" || ruta === "/demo" || /^\/cobro\/V-\d{1,6}$/i.test(ruta))
        return activo("/index.html");
      if (ruta.startsWith("/static/") || ruta.startsWith("/ejemplos/")) return activo(ruta);
      if (ruta === "/api/buzon/estado")
        // La demo web no guarda nada en el servidor ni recibe avisos reales: la escucha automática
        // vive en el servidor Python del repositorio (servidor.py + buzon_escucha.py).
        return json({ escucha: "en_espera", modos: ["manual"], demo_web: true,
          nota: "Demo web sin estado: los avisos se prueban en la pestaña Demo. La escucha automática funciona en el servidor Python.",
          imap: { configurado: false, activo: false, carpeta: null, solo_lectura: true, ultima_revision: null,
            correos_revisados: 0, pagos_confirmados: 0, ultimo_error: null },
          webhook: { disponible: false, protegido_con_token: false, ultimo_mensaje: null, mensajes_recibidos: 0, pagos_confirmados: 0 },
          ultima_revision: null, correos_procesados: 0, pagos_confirmados: 0 });
      if (ruta === "/api/salud") return json({ ok: true, hora: N.ahoraIso(), version: "demo-web" });
      if (ruta === "/api/ejemplos")
        return json({ ejemplos: Object.keys(EJEMPLOS_NOMBRES).sort().map((f) => ({ archivo: f, nombre: EJEMPLOS_NOMBRES[f] })) });
      if ((m = /^\/api\/ejemplos\/([\w.\-]+)$/.exec(ruta)) && !m[1].includes("..")) {
        const t = await ejemploTexto(env, request, m[1]);
        return t === null ? json({ error: "No existe ese ejemplo" }, 404) : json({ archivo: m[1], texto: t });
      }
      if (ruta === "/api/herramientas") return json({ herramientas: N.HERRAMIENTAS,
        uso: "POST /api/ia/<herramienta> con {estado_sesion, ...parametros}. La respuesta incluye 'estado_sesion' actualizado, 'voz' y 'pantalla'." });
      if (ruta === "/api") return json({ nombre: "Cobro directo CoDi/SPEI sin APIs · demo",
        nota: "API sin estado en el servidor: envía tu 'estado_sesion' en cada POST y guarda el 'estado_sesion' que se devuelve.",
        endpoints: ["POST /api/cobros", "POST /api/cobros/listar", "POST /api/cobros/V-101/estado", "POST /api/avisos",
          "POST /api/parsear", "POST /api/cep/V-101", "POST /api/cobros/V-101/recibo", "POST /recibos/V-101.txt",
          "POST /recibos/V-101.json", "POST /recibo/V-101", "POST /api/ia/<herramienta>", "GET /api/herramientas"] });
    }

    if (metodo !== "POST") return json({ error: "No encontrado" }, 404);

    let datos;
    try { datos = await leerJson(request); }
    catch { return json({ error: "JSON inválido" }, 400); }
    // 'estado_sesion' es el estado del visitante; 'estado' se conserva para el estado del cobro.
    const estado = N.normalizarEstado(datos.estado_sesion ?? (datos.estado && typeof datos.estado === "object" ? datos.estado : null));
    const conEstado = (obj, codigo = 200, extra) => json({ ...obj, estado_sesion: estado }, codigo, extra);

    if (ruta === "/api/config") {
      N.guardarConfig(estado, datos);
      return conEstado({ ...estado.config, frase_codi: N.FRASE_CODI, credito: N.CREDITO });
    }
    if (ruta === "/api/cobros") {
      try { return conEstado(N.crearCobro(estado, datos.monto, datos.concepto), 201); }
      catch (e) { return json({ error: e.message }, 400); }
    }
    if (ruta === "/api/cobros/listar") return conEstado({ cobros: N.listarCobros(estado) });
    if (ruta === "/api/avisos/listar") return conEstado({ avisos: N.listarAvisos(estado) });
    if ((m = new RegExp(`^/api/cobros/${REF}(?:/(estado|confirmar|cancelar|recibo))?$`, "i").exec(ruta))) {
      const ref = m[1].toUpperCase(), accion = (m[2] || "estado").toLowerCase();
      if (accion === "estado") { const c = N.estadoCobro(estado, ref); return c ? conEstado(c) : json({ error: "No existe ese cobro" }, 404); }
      if (accion === "recibo") { const r = N.emitirRecibo(estado, ref); return conEstado(r, r.ok ? 200 : 409); }
      const c = accion === "confirmar" ? N.confirmarManual(estado, ref) : N.cancelarCobro(estado, ref);
      return c ? conEstado(c) : json({ error: "No existe ese cobro" }, 404);
    }
    if (ruta === "/api/avisos") {
      let t = datos.texto || "";
      if (!String(t).trim() && datos.ejemplo) {
        const nombre = String(datos.ejemplo).split("/").pop();
        if (/^[\w.\-]+$/.test(nombre)) t = (await ejemploTexto(env, request, nombre)) || "";
      }
      if (!String(t).trim()) return json({ error: "Pega el texto del correo del banco." }, 400);
      return conEstado(await N.procesarAvisoBancario(estado, String(t)));
    }
    if (ruta === "/api/parsear") {
      let t = datos.texto || "";
      if (!String(t).trim() && datos.ejemplo) {
        const nombre = String(datos.ejemplo).split("/").pop();
        if (/^[\w.\-]+$/.test(nombre)) t = (await ejemploTexto(env, request, nombre)) || "";
      }
      if (!String(t).trim()) return json({ error: "Envía el texto del aviso en 'texto' o un 'ejemplo'." }, 400);
      return json({ aviso: parsearAviso(String(t)) });
    }
    if (ruta === "/api/cep/leer") {
      if (!String(datos.contenido || "").trim()) return json({ error: "Envía el CEP (XML o texto) en 'contenido'." }, 400);
      return json({ cep: CEP.parsearCep(String(datos.contenido)) });
    }
    if ((m = new RegExp(`^/api/cep/${REF}$`, "i").exec(ruta))) {
      const r = N.verificarCep(estado, m[1].toUpperCase(), datos.contenido || null, datos.emisor || null);
      return r.ok ? conEstado(r) : json(r, 404);
    }
    if ((m = new RegExp(`^/recibos/${REF}\\.(txt|json)$`, "i").exec(ruta))) {
      const ref = m[1].toUpperCase(), fmt = m[2].toLowerCase();
      const t = N.leerRecibo(estado, ref, fmt);
      if (t === null) return json({ error: "Todavía no hay recibo para ese cobro" }, 404);
      return texto(t, 200, fmt === "txt" ? "text/plain; charset=utf-8" : "application/json; charset=utf-8",
        { "Content-Disposition": `attachment; filename="recibo-${ref}.${fmt}"` });
    }
    if ((m = new RegExp(`^/recibo/${REF}$`, "i").exec(ruta))) {
      const v = vistaRecibo(estado, m[1].toUpperCase());
      return v ? texto(v, 200, "text/html; charset=utf-8") : texto("Todavía no hay recibo para ese cobro", 404);
    }
    if ((m = /^\/api\/ia\/(\w+)$/.exec(ruta))) {
      const nombre = m[1];
      let r;
      if (nombre === "crear_cobro") r = N.ia.crear_cobro(estado, datos.monto, datos.concepto);
      else if (nombre === "procesar_aviso_bancario") {
        let t = datos.texto ?? datos.texto_correo ?? "";
        if (!String(t).trim() && datos.ejemplo) {
          const ej = String(datos.ejemplo).split("/").pop();
          if (/^[\w.\-]+$/.test(ej)) t = (await ejemploTexto(env, request, ej)) || "";
        }
        r = await N.ia.procesar_aviso_bancario(estado, String(t));
      } else if (nombre === "estado_cobro") r = N.ia.estado_cobro(estado, datos.referencia);
      else if (nombre === "verificar_cep") r = N.ia.verificar_cep(estado, datos.referencia, datos.contenido_cep || datos.contenido || null, datos.emisor || null);
      else if (nombre === "emitir_recibo") r = N.ia.emitir_recibo(estado, datos.referencia);
      else return json({ error: "Herramienta desconocida", herramientas: N.HERRAMIENTAS.map((h) => h.nombre) }, 404);
      return conEstado(r);
    }
    return json({ error: "No encontrado" }, 404);
  },
};
