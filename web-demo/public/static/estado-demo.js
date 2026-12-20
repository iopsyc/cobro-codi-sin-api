// Adaptador de la demo web: guarda el estado de ESTE navegador (localStorage) y lo envía
// en cada llamada a la API del Worker, que no guarda nada en el servidor. Así cada visitante
// tiene sus propios cobros. La interfaz (app.js) no cambia: solo se envuelve fetch.
(() => {
  const CLAVE = "cobro-demo-estado-v1";
  const fetchOriginal = window.fetch.bind(window);

  function leerEstado() {
    try { return JSON.parse(localStorage.getItem(CLAVE) || "null"); } catch { return null; }
  }
  function guardarEstado(e) {
    if (!e) return;
    try { localStorage.setItem(CLAVE, JSON.stringify(e)); } catch { /* almacenamiento lleno o bloqueado */ }
  }
  window.reiniciarDemo = () => { localStorage.removeItem(CLAVE); location.href = "/"; };

  async function post(ruta, cuerpo) {
    const r = await fetchOriginal(ruta, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(Object.assign({}, cuerpo || {}, { estado_sesion: leerEstado() })),
    });
    return r;
  }

  async function conEstado(r) {
    const tipo = r.headers.get("Content-Type") || "";
    if (!tipo.includes("json")) return r;
    const datos = await r.clone().json().catch(() => null);
    if (datos && datos.estado_sesion) {
      guardarEstado(datos.estado_sesion);
      delete datos.estado_sesion;
      return new Response(JSON.stringify(datos), { status: r.status, headers: { "Content-Type": "application/json; charset=utf-8" } });
    }
    return r;
  }

  const mapaGet = [
    [/^\/api\/config$/, "/api/config"],
    [/^\/api\/cobros$/, "/api/cobros/listar"],
    [/^\/api\/avisos$/, "/api/avisos/listar"],
    [/^\/api\/cobros\/(V-\d{1,6})$/i, (m) => `/api/cobros/${m[1]}/estado`],
    [/^\/api\/cep\/(V-\d{1,6})$/i, (m) => `/api/cep/${m[1]}`],
  ];

  window.fetch = async (entrada, opciones = {}) => {
    const url = typeof entrada === "string" ? entrada : entrada.url;
    const ruta = new URL(url, location.origin).pathname;
    const metodo = (opciones.method || "GET").toUpperCase();
    if (new URL(url, location.origin).origin !== location.origin) return fetchOriginal(entrada, opciones);

    if (ruta === "/api/config/qr" && metodo === "POST") {
      const blob = opciones.body;
      const tipo = (opciones.headers && opciones.headers["Content-Type"]) || blob.type;
      if (!/^image\/(png|jpeg|webp|svg\+xml)$/.test(tipo) || blob.size > 1_500_000) {
        return new Response(JSON.stringify({ error: "Sube una imagen PNG, JPG, WEBP o SVG de hasta 1.5 MB." }), { status: 400, headers: { "Content-Type": "application/json" } });
      }
      const dataUrl = await new Promise((ok, mal) => { const fr = new FileReader(); fr.onload = () => ok(fr.result); fr.onerror = mal; fr.readAsDataURL(blob); });
      return conEstado(await post("/api/config", { qr_imagen: dataUrl }));
    }

    if (metodo === "GET") {
      for (const [re, destino] of mapaGet) {
        const m = re.exec(ruta);
        if (m) return conEstado(await post(typeof destino === "function" ? destino(m) : destino, {}));
      }
      return fetchOriginal(entrada, opciones);
    }

    if (metodo === "POST" && ruta.startsWith("/api/")) {
      let cuerpo = {};
      try { cuerpo = opciones.body ? JSON.parse(opciones.body) : {}; } catch { cuerpo = {}; }
      return conEstado(await post(ruta, cuerpo));
    }
    return fetchOriginal(entrada, opciones);
  };

  // Recibos: se piden por POST con el estado del visitante y se abren/descargan como blob.
  async function pedirRecibo(ruta) {
    const r = await post(ruta, {});
    if (!r.ok) { alert("Todavía no hay recibo para ese cobro"); return null; }
    return r;
  }
  window.abrirRecibo = async (ruta) => {
    const r = await pedirRecibo(ruta);
    if (!r) return;
    const blob = new Blob([await r.text()], { type: "text/html; charset=utf-8" });
    const u = URL.createObjectURL(blob);
    const w = window.open(u, "_blank");
    if (!w) location.href = u;
  };
  window.descargarRecibo = async (ruta, nombre) => {
    const r = await pedirRecibo(ruta);
    if (!r) return;
    const tipo = ruta.endsWith(".json") ? "application/json" : "text/plain";
    const blob = new Blob([await r.text()], { type: tipo + "; charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob); a.download = nombre;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  };

  document.addEventListener("click", (e) => {
    const a = e.target.closest("a[href]");
    if (!a) return;
    const href = a.getAttribute("href") || "";
    let m;
    if ((m = /^\/recibo\/(V-\d{1,6})$/i.exec(href))) { e.preventDefault(); window.abrirRecibo(href); }
    else if ((m = /^\/recibos\/(V-\d{1,6})\.(txt|json)$/i.exec(href))) { e.preventDefault(); window.descargarRecibo(href, `recibo-${m[1].toUpperCase()}.${m[2].toLowerCase()}`); }
  }, true);
})();
