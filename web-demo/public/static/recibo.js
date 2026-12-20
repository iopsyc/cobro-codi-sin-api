// Vista del recibo abierta como blob: los botones de descarga vuelven a pedir el recibo por POST.
(() => {
  const CLAVE = "cobro-demo-estado-v1";
  document.addEventListener("click", async (e) => {
    const a = e.target.closest("a[href]");
    if (!a) return;
    const href = a.getAttribute("href") || "";
    const m = /^\/recibos\/(V-\d{1,6})\.(txt|json)$/i.exec(href);
    if (m) {
      e.preventDefault();
      let estado = null;
      try { estado = JSON.parse(localStorage.getItem(CLAVE) || "null"); } catch {}
      const r = await fetch(href, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ estado_sesion: estado }) });
      if (!r.ok) return;
      const d = document.createElement("a");
      d.href = URL.createObjectURL(new Blob([await r.text()], { type: (m[2] === "json" ? "application/json" : "text/plain") + ";charset=utf-8" }));
      d.download = `recibo-${m[1].toUpperCase()}.${m[2].toLowerCase()}`;
      document.body.appendChild(d); d.click(); d.remove();
    } else if (/^\/cobro\//.test(href) || href === "/") {
      e.preventDefault();
      if (window.opener) { window.opener.focus(); window.close(); } else location.href = href;
    }
  }, true);
})();
