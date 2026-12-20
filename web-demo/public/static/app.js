(() => {
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => Array.from(document.querySelectorAll(s));
  let cfg = {};
  let actual = null;      // cobro abierto
  let ultimoEstado = null;
  let temporizador = null;
  let vozActiva = localStorage.getItem("voz") !== "0";

  async function api(ruta, opciones = {}) {
    const r = await fetch(ruta, Object.assign({ headers: { "Content-Type": "application/json" } }, opciones));
    const tipo = r.headers.get("Content-Type") || "";
    const cuerpo = tipo.includes("json") ? await r.json() : await r.text();
    if (!r.ok) throw new Error((cuerpo && cuerpo.error) || `Error ${r.status}`);
    return cuerpo;
  }

  function toast(msg) {
    const t = $("#toast");
    t.textContent = msg; t.hidden = false;
    clearTimeout(toast._t); toast._t = setTimeout(() => (t.hidden = true), 1800);
  }

  async function copiar(texto, etiqueta) {
    try { await navigator.clipboard.writeText(texto); }
    catch {
      const ta = document.createElement("textarea"); ta.value = texto; document.body.appendChild(ta);
      ta.select(); document.execCommand("copy"); ta.remove();
    }
    toast(`${etiqueta} copiado`);
  }

  function hablar(texto) {
    if (!vozActiva || !("speechSynthesis" in window) || !texto) return;
    try {
      speechSynthesis.cancel();
      const u = new SpeechSynthesisUtterance(texto);
      u.lang = "es-MX";
      const v = speechSynthesis.getVoices().find((x) => /es[-_]MX/i.test(x.lang)) || speechSynthesis.getVoices().find((x) => /^es/i.test(x.lang));
      if (v) u.voice = v;
      speechSynthesis.speak(u);
    } catch {}
  }

  function pesosHablados(monto) {
    const n = Number(monto); const e = Math.floor(n); const c = Math.round((n - e) * 100);
    return `${e} ${e === 1 ? "peso" : "pesos"}` + (c ? ` con ${c} centavos` : "");
  }

  function dinero(m) {
    return Number(m).toLocaleString("es-MX", { style: "currency", currency: "MXN" });
  }
  function clabeBonita(c) {
    const d = String(c || "").replace(/\D/g, "");
    return d.length === 18 ? `${d.slice(0, 3)} ${d.slice(3, 7)} ${d.slice(7, 11)} ${d.slice(11, 15)} ${d.slice(15)}` : d;
  }

  // ---------------- vistas
  function mostrarVista(nombre) {
    $$(".tab").forEach((b) => b.classList.toggle("activa", b.dataset.vista === nombre));
    $$(".vista").forEach((v) => v.classList.toggle("activa", v.id === `vista-${nombre}`));
    if (nombre === "cobros") cargarListas();
    if (nombre === "demo") cargarEjemplos();
    if (nombre === "negocio") cargarBuzon();
  }
  $$(".tab").forEach((b) => b.addEventListener("click", () => mostrarVista(b.dataset.vista)));

  // ---------------- config
  async function cargarConfig() {
    cfg = await api("/api/config");
    $("#nombre-negocio").textContent = cfg.negocio || "Negocio";
    $("#frase-codi").textContent = cfg.frase_codi;
    $("#credito").textContent = cfg.credito;
    $("#qr-img").src = (cfg.qr_imagen || "/static/qr-codi-ejemplo.svg") + "?v=" + Date.now();
    $("#clabe").textContent = clabeBonita(cfg.clabe);
    $("#banco-negocio").textContent = cfg.banco ? `· ${cfg.banco}` : "";
    $("#titular").textContent = cfg.titular || "";
    $("#cfg-negocio").value = cfg.negocio || "";
    $("#cfg-titular").value = cfg.titular || "";
    $("#cfg-banco").value = cfg.banco || "";
    $("#cfg-clabe").value = cfg.clabe || "";
    if (cfg.voz_activa === false && localStorage.getItem("voz") === null) vozActiva = false;
    pintarBotonVoz();
  }

  // ---------------- cobro
  $("#form-cobro").addEventListener("submit", async (e) => {
    e.preventDefault();
    const err = $("#error-cobro"); err.hidden = true;
    try {
      const c = await api("/api/cobros", { method: "POST", body: JSON.stringify({ monto: $("#monto").value, concepto: $("#concepto").value }) });
      $("#form-cobro").reset();
      abrirCobro(c.referencia);
    } catch (ex) { err.textContent = ex.message; err.hidden = false; }
  });

  async function abrirCobro(ref) {
    mostrarVista("cobrar");
    history.replaceState(null, "", `/cobro/${ref}`);
    ultimoEstado = null;
    await refrescar(ref, true);
    clearInterval(temporizador);
    temporizador = setInterval(() => refrescar(ref), 1500);
  }

  function nuevoCobro() {
    clearInterval(temporizador);
    actual = null;
    $("#panel-cobro").hidden = true;
    $("#panel-nuevo").hidden = false;
    history.replaceState(null, "", "/");
    $("#monto").focus();
  }
  $("#btn-nuevo").addEventListener("click", nuevoCobro);

  async function refrescar(ref, primera = false) {
    let c;
    try { c = await api(`/api/cobros/${ref}`); } catch { return; }
    actual = c;
    $("#panel-nuevo").hidden = true;
    $("#panel-cobro").hidden = false;
    $("#chip-ref").textContent = c.referencia;
    $("#ref-cobro").textContent = c.referencia;
    const cc = $("#chip-concepto");
    cc.hidden = !c.concepto; cc.textContent = c.concepto || "";
    $("#monto-grande").textContent = dinero(c.monto);
    pintarEstado(c, primera);
  }

  function pintarEstado(c, primera) {
    const est = $("#estado");
    const textos = {
      pendiente: "Esperando pago...",
      confirmado: "¡Pago confirmado!",
      revision: "Pago en revisión",
      cancelado: "Cobro cancelado",
    };
    est.className = "estado " + (c.estado === "pendiente" ? "esperando" : c.estado);
    $("#estado-texto").textContent = textos[c.estado] || c.estado;
    const det = $("#estado-detalle");
    if (c.estado === "confirmado") {
      const a = c.aviso || {};
      det.textContent = `Confirmado por ${c.metodo_cruce === "manual" ? "el negocio" : "aviso del banco" + (a.banco ? " (" + a.banco + ")" : "")}${c.metodo_cruce && c.metodo_cruce !== "manual" ? " · cruce por " + c.metodo_cruce : ""}`;
      $("#acciones-confirmado").hidden = false;
      $("#btn-recibo").href = `/recibo/${c.referencia}`;
      $("#btn-recibo-txt").href = `/recibos/${c.referencia}.txt`;
      $("#btn-recibo-json").href = `/recibos/${c.referencia}.json`;
      $("#btn-cancelar").hidden = true;
      cargarCep(c.referencia);
      clearInterval(temporizador);
    } else {
      $("#acciones-confirmado").hidden = true;
      $("#btn-cancelar").hidden = c.estado === "cancelado";
      det.textContent = c.estado === "revision" ? "Hay más de un cobro posible o el monto no coincide. El negocio lo confirma a mano." : "La pantalla cambia sola en cuanto se registra el depósito.";
      if (c.estado === "cancelado") clearInterval(temporizador);
    }
    if (ultimoEstado !== null && ultimoEstado !== c.estado && c.estado === "confirmado") {
      hablar(`¡Pago confirmado! Recibimos ${pesosHablados(c.monto)}. Aquí tienes tu recibo.`);
      if (navigator.vibrate) navigator.vibrate([80, 40, 80]);
    }
    ultimoEstado = c.estado;
  }

  $("#btn-cancelar").addEventListener("click", async () => {
    if (!actual) return;
    await api(`/api/cobros/${actual.referencia}/cancelar`, { method: "POST", body: "{}" });
    refrescar(actual.referencia);
  });

  $$("[data-copiar]").forEach((b) => b.addEventListener("click", () => {
    if (!actual) return;
    const q = b.dataset.copiar;
    if (q === "monto") copiar(Number(actual.monto).toFixed(2), "Monto");
    if (q === "clabe") copiar(String(cfg.clabe || "").replace(/\D/g, ""), "CLABE");
    if (q === "referencia") copiar(actual.referencia, "Referencia");
  }));

  function pintarBotonVoz() { $("#btn-voz").textContent = vozActiva ? "🔊 Voz activada" : "🔇 Voz apagada"; }
  $("#btn-voz").addEventListener("click", () => {
    if (!actual) return;
    const t = $("#estado-texto").textContent;
    if (!vozActiva) { vozActiva = true; localStorage.setItem("voz", "1"); }
    else if ($("#btn-voz").dataset.leido === actual.referencia + actual.estado) { vozActiva = false; localStorage.setItem("voz", "0"); pintarBotonVoz(); return; }
    $("#btn-voz").dataset.leido = actual.referencia + actual.estado;
    pintarBotonVoz();
    hablar(`${t.replace(/[.!…]+$/, "")}. Cobro ${actual.referencia} por ${pesosHablados(actual.monto)}.`);
  });

  // ---------------- CEP
  async function cargarCep(ref) {
    try {
      const r = await api(`/api/cep/${ref}`);
      const c = r.consulta; const f = c.campos;
      $("#cep-contenido").innerHTML = `
        <p>Consulta oficial: <a href="${c.portal}" target="_blank" rel="noopener">${c.portal}</a></p>
        <ul>
          <li>Fecha: <b>${f.fecha || "—"}</b></li>
          <li>${f.tipoCriterio === "T" ? "Clave de rastreo" : "Número de referencia"}: <b>${f.criterio || "—"}</b></li>
          <li>Institución receptora: <b>${f.receptor || "—"}</b></li>
          <li>Institución emisora: <b>${f.emisor || "(viene en el CEP)"}</b></li>
          <li>Cuenta beneficiaria: <b>${f.cuenta || "—"}</b></li>
          <li>Monto: <b>${f.monto || "—"}</b></li>
        </ul>
        ${c.faltantes.length ? `<p class="muted">Para completar la consulta falta: ${c.faltantes.join(", ")}.</p>` : ""}`;
      if (r.cep) $("#cep-resultado").textContent = r.cotejo && r.cotejo.coincide ? "CEP cotejado: coincide con el cobro." : "CEP registrado; revísalo.";
    } catch {}
  }
  $("#btn-cep").addEventListener("click", async () => {
    if (!actual) return;
    let contenido = $("#cep-texto").value;
    const arch = $("#cep-archivo").files[0];
    if (arch) contenido = await arch.text();
    if (!contenido.trim()) { toast("Sube o pega el CEP"); return; }
    const r = await api(`/api/cep/${actual.referencia}`, { method: "POST", body: JSON.stringify({ contenido }) });
    $("#cep-resultado").textContent = r.cep && r.cep.valido
      ? (r.cotejo && r.cotejo.coincide ? "CEP cotejado: coincide con el cobro." : "CEP leído, pero no coincide del todo: revísalo.")
      : "No se pudo leer el CEP: " + ((r.cep && r.cep.errores) || []).join(" ");
  });

  // ---------------- listas
  const NOMBRE_ESTADO = { pendiente: "Esperando", confirmado: "Pagado", revision: "En revisión", cancelado: "Cancelado" };
  async function cargarListas() {
    const { cobros } = await api("/api/cobros");
    const lc = $("#lista-cobros");
    lc.innerHTML = cobros.length ? "" : `<p class="muted">Todavía no hay cobros.</p>`;
    cobros.forEach((c) => {
      const d = document.createElement("div");
      d.className = "item";
      d.innerHTML = `<div><b>${c.referencia}</b> · ${dinero(c.monto)}<br><small class="muted">${(c.concepto || "Sin concepto").replace(/</g, "&lt;")}</small></div>
        <div style="display:flex;gap:6px;align-items:center"><span class="estado-mini ${c.estado}">${NOMBRE_ESTADO[c.estado] || c.estado}</span>
        ${c.estado === "revision" ? `<button class="btn" data-conf="${c.referencia}">Confirmar</button>` : ""}
        ${c.estado === "confirmado" ? `<a class="btn" href="/recibo/${c.referencia}" target="_blank">Recibo</a>` : ""}</div>`;
      d.addEventListener("click", (e) => { if (e.target.closest("a,button")) return; abrirCobro(c.referencia); });
      lc.appendChild(d);
    });
    $$("[data-conf]").forEach((b) => b.addEventListener("click", async () => {
      await api(`/api/cobros/${b.dataset.conf}/confirmar`, { method: "POST", body: "{}" });
      cargarListas();
    }));
    const { avisos } = await api("/api/avisos");
    const la = $("#lista-avisos");
    la.innerHTML = avisos.length ? "" : `<p class="muted">Todavía no se han procesado avisos.</p>`;
    avisos.forEach((a) => {
      const d = document.createElement("div");
      d.className = "item"; d.style.cursor = "default";
      d.innerHTML = `<div><b>${a.banco || "—"}</b> · ${a.monto ? dinero(a.monto) : "sin monto"}<br><small class="muted">${a.detalle || ""}</small></div>
        <span class="estado-mini ${a.resultado === "confirmado" ? "confirmado" : a.resultado === "ambiguo" || a.resultado === "monto_distinto" ? "revision" : "cancelado"}">${a.resultado}${a.cobro ? " · " + a.cobro : ""}</span>`;
      la.appendChild(d);
    });
  }

  // ---------------- demo
  let ejemplosCargados = false;
  async function cargarEjemplos() {
    if (ejemplosCargados) return;
    const { ejemplos } = await api("/api/ejemplos");
    $("#ejemplo").innerHTML = ejemplos.map((e) => `<option value="${e.archivo}">${e.nombre}</option>`).join("");
    ejemplosCargados = true;
  }
  $("#btn-cargar-ejemplo").addEventListener("click", async () => {
    const e = await api(`/api/ejemplos/${$("#ejemplo").value}`);
    $("#correo").value = e.texto;
  });

  function mostrarResultado(r) {
    const d = $("#resultado-aviso");
    d.hidden = false;
    const a = r.aviso || {};
    d.innerHTML = `<b>${r.mensaje}</b>
      <pre>Banco: ${a.banco || "—"}
Tipo: ${a.tipo || "—"}
Monto: ${a.monto ? dinero(a.monto) : "—"}
Concepto: ${a.concepto || "—"}
Referencia banco: ${a.referencia || "—"}
Referencia de cobro: ${(a.referencias_cobro || []).join(", ") || "—"}
Fecha: ${a.fecha || "—"} ${a.hora || ""}
Clave de rastreo: ${a.clave_rastreo || "—"}
Resultado: ${r.resultado}</pre>
      ${r.recibo && r.recibo.ok ? `<div class="acciones"><a class="btn primario" target="_blank" href="${r.recibo.url_vista}">Ver recibo</a></div>` : ""}`;
  }

  $("#btn-procesar").addEventListener("click", async () => {
    try {
      const r = await api("/api/avisos", { method: "POST", body: JSON.stringify({ texto: $("#correo").value }) });
      mostrarResultado(r);
      if (actual) refrescar(actual.referencia);
    } catch (ex) { toast(ex.message); }
  });

  $("#btn-simular").addEventListener("click", async () => {
    if (!actual || actual.estado === "confirmado") { toast("Primero crea o abre un cobro pendiente"); mostrarVista("cobrar"); return; }
    const monto = Number(actual.monto).toLocaleString("en-US", { minimumFractionDigits: 2 });
    const ahora = new Date();
    const meses = ["ENE","FEB","MAR","ABR","MAY","JUN","JUL","AGO","SEP","OCT","NOV","DIC"];
    const f = `${String(ahora.getDate()).padStart(2, "0")}/${meses[ahora.getMonth()]}/${ahora.getFullYear()}`;
    const h = ahora.toTimeString().slice(0, 8);
    const clave = `MBANEJEMPLO${Date.now()}`;
    const texto = `Subject: Notificacion SPEI RECIBIDO\n\nNotificacion Correo Electronico\nSPEI Recibido\nEstimado(a)\nTITULAR EJEMPLO :\nSe\nrealizo un ABONO SPEI de $               ${monto} MN el\n${f} a\nlas ${h}\nhoras a la cuenta ************0000 Clave de Rastreo\n${clave}\n\nNota: consulta el CEP en 'https://www.banxico.org.mx/cep/'`;
    $("#correo").value = texto;
    const r = await api("/api/avisos", { method: "POST", body: JSON.stringify({ texto }) });
    mostrarResultado(r);
    mostrarVista("cobrar");
    refrescar(actual.referencia);
  });

  // ---------------- negocio
  $("#form-negocio").addEventListener("submit", async (e) => {
    e.preventDefault();
    const msg = $("#cfg-msg");
    try {
      await api("/api/config", { method: "POST", body: JSON.stringify({
        negocio: $("#cfg-negocio").value, titular: $("#cfg-titular").value,
        banco: $("#cfg-banco").value, clabe: $("#cfg-clabe").value.replace(/\D/g, ""),
      }) });
      const qr = $("#cfg-qr").files[0];
      if (qr) {
        const r = await fetch("/api/config/qr", { method: "POST", headers: { "Content-Type": qr.type }, body: qr });
        if (!r.ok) throw new Error((await r.json()).error || "No se pudo subir el QR");
      }
      await cargarConfig();
      msg.textContent = "Datos guardados.";
    } catch (ex) { msg.textContent = ex.message; }
  });

  // ---------------- buzón automático
  function fechaCorta(iso) {
    if (!iso) return "—";
    const d = new Date(iso);
    return isNaN(d) ? iso : d.toLocaleString("es-MX", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
  }
  async function cargarBuzon() {
    let e;
    try { e = await api("/api/buzon/estado"); } catch { return; }
    const activa = e.escucha === "activa";
    $("#buzon-titulo").textContent = "Escucha automática: " + (activa ? "activa" : "en espera");
    $("#buzon-punto").className = "buzon-punto" + (activa ? " activa" : "");
    const nombres = { imap: "buzón IMAP (solo lectura)", webhook: "aviso instantáneo", manual: "pegado manual en Demo" };
    $("#buzon-detalle").textContent = "Modo: " + (e.modos || []).map((m) => nombres[m] || m).join(" + ") + ". Solo se leen avisos de depósito; nunca se toca el banco.";
    $("#buzon-datos").innerHTML =
      "<div><dt>Última revisión</dt><dd>" + fechaCorta(e.ultima_revision) + "</dd></div>" +
      "<div><dt>Correos procesados</dt><dd>" + (e.correos_procesados || 0) + "</dd></div>" +
      "<div><dt>Pagos confirmados en automático</dt><dd>" + (e.pagos_confirmados || 0) + "</dd></div>";
  }
  setInterval(() => { if ($("#vista-negocio").classList.contains("activa")) cargarBuzon(); }, 10000);

  // ---------------- inicio
  (async function inicio() {
    await cargarConfig();
    cargarBuzon();
    const m = location.pathname.match(/^\/cobro\/(V-\d{1,6})$/i);
    if (m) abrirCobro(m[1].toUpperCase());
    else if (location.pathname === "/demo") mostrarVista("demo");
  })();
})();
