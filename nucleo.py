"""Núcleo del cobro directo CoDi/SPEI a 0 % comisión (sin APIs de pago).

Flujo:
  crear cobro (referencia corta V-###) -> llega aviso de depósito del banco
  (pegado o leído del buzón) -> parser -> cruce por referencia o por monto ->
  cobro confirmado -> recibo .txt + .json.

Persistencia local en SQLite (datos/cobros.db). Solo biblioteca estándar.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import contextmanager
import threading
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path
from zoneinfo import ZoneInfo

from parsers.bank_email_parser import parsear_aviso
from verifiers import cep_banxico

BASE = Path(__file__).resolve().parent
TZ = ZoneInfo("America/Mexico_City")
FRASE_CODI = "Cobrar con CoDi es gratis. Pagar con CoDi es gratis."
CREDITO = "Jazmín Calderón · Human Aurora AI Lab en colaboración con RYA"

CONFIG_DEFECTO = {
    "negocio": "Negocio EJEMPLO",
    "titular": "Titular EJEMPLO",
    "banco": "Banorte",
    "clabe": "072000000000000009",
    "qr_imagen": "/static/qr-codi-ejemplo.svg",
    "referencia_inicial": 101,
    "ventana_horas": 24,
    "voz_activa": True,
}

_lock = threading.RLock()


def ahora() -> datetime:
    return datetime.now(TZ)


def rutas() -> dict:
    return {
        "db": Path(os.environ.get("COBRO_DB", BASE / "datos" / "cobros.db")),
        "recibos": Path(os.environ.get("COBRO_RECIBOS", BASE / "recibos")),
        "config": Path(os.environ.get("COBRO_CONFIG", BASE / "config.json")),
    }


def cargar_config() -> dict:
    cfg = dict(CONFIG_DEFECTO)
    p = rutas()["config"]
    if p.exists():
        try:
            cfg.update(json.loads(p.read_text(encoding="utf-8")))
        except Exception:
            pass
    return cfg


def guardar_config(cambios: dict) -> dict:
    cfg = cargar_config()
    for k in ("negocio", "titular", "banco", "clabe", "qr_imagen", "voz_activa"):
        if k in cambios and cambios[k] not in (None, ""):
            cfg[k] = cambios[k]
    rutas()["config"].write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return cfg


@contextmanager
def conectar():
    con = _abrir()
    try:
        yield con
        con.commit()
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def _abrir() -> sqlite3.Connection:
    p = rutas()["db"]
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS cobros (
            referencia TEXT PRIMARY KEY,
            numero INTEGER NOT NULL,
            monto TEXT NOT NULL,
            concepto TEXT,
            estado TEXT NOT NULL,
            creado TEXT NOT NULL,
            confirmado TEXT,
            metodo_cruce TEXT,
            aviso_id INTEGER
        );
        CREATE TABLE IF NOT EXISTS avisos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recibido TEXT NOT NULL,
            huella TEXT UNIQUE,
            banco TEXT, tipo TEXT, monto TEXT, concepto TEXT, referencia_banco TEXT,
            fecha TEXT, hora TEXT, clave_rastreo TEXT,
            resultado TEXT, cobro TEXT, detalle TEXT, texto TEXT
        );
        CREATE TABLE IF NOT EXISTS cep (
            cobro TEXT PRIMARY KEY,
            datos TEXT NOT NULL,
            cotejo TEXT,
            registrado TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS correos_procesados (
            message_id TEXT PRIMARY KEY,
            procesado TEXT NOT NULL,
            fuente TEXT,
            remitente TEXT,
            asunto TEXT,
            resultado TEXT,
            cobro TEXT,
            huella_contenido TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_correos_huella ON correos_procesados (huella_contenido);
        CREATE TABLE IF NOT EXISTS buzon_estado (
            clave TEXT PRIMARY KEY,
            valor TEXT
        );
        """
    )
    return con


def normalizar_monto(valor) -> Decimal:
    if isinstance(valor, (int, float, Decimal)):
        s = str(valor)
    else:
        s = str(valor or "").strip().replace("$", "").replace(" ", "")
        if "," in s and "." not in s and len(s.split(",")[-1]) == 2:
            s = s.replace(",", ".")
        s = s.replace(",", "")
    try:
        d = Decimal(s).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        raise ValueError("El monto no es válido.")
    if d <= 0:
        raise ValueError("El monto debe ser mayor que cero.")
    if d > Decimal("9999999.99"):
        raise ValueError("El monto es demasiado grande.")
    return d


def formato_monto(m) -> str:
    return f"${Decimal(str(m)):,.2f} MXN"


def _fila_cobro(r) -> dict | None:
    if r is None:
        return None
    d = dict(r)
    d["monto_formato"] = formato_monto(d["monto"])
    return d


# ---------------------------------------------------------------- cobros
def crear_cobro(monto, concepto: str | None = None) -> dict:
    m = normalizar_monto(monto)
    concepto = (concepto or "").strip()[:120] or None
    cfg = cargar_config()
    with _lock, conectar() as con:
        fila = con.execute("SELECT MAX(numero) AS n FROM cobros").fetchone()
        n = (fila["n"] or (int(cfg.get("referencia_inicial", 101)) - 1)) + 1
        ref = f"V-{n}"
        con.execute(
            "INSERT INTO cobros (referencia, numero, monto, concepto, estado, creado) VALUES (?,?,?,?,?,?)",
            (ref, n, f"{m:.2f}", concepto, "pendiente", ahora().isoformat(timespec="seconds")),
        )
        con.commit()
        return _fila_cobro(con.execute("SELECT * FROM cobros WHERE referencia=?", (ref,)).fetchone())


def estado_cobro(referencia: str) -> dict | None:
    ref = (referencia or "").strip().upper()
    with conectar() as con:
        c = _fila_cobro(con.execute("SELECT * FROM cobros WHERE referencia=?", (ref,)).fetchone())
        if not c:
            return None
        if c["aviso_id"]:
            a = con.execute("SELECT * FROM avisos WHERE id=?", (c["aviso_id"],)).fetchone()
            c["aviso"] = {k: a[k] for k in ("banco", "tipo", "monto", "fecha", "hora", "clave_rastreo", "concepto")} if a else None
        else:
            c["aviso"] = None
        cep = con.execute("SELECT datos, cotejo FROM cep WHERE cobro=?", (ref,)).fetchone()
        c["cep"] = {"datos": json.loads(cep["datos"]), "cotejo": json.loads(cep["cotejo"] or "null")} if cep else None
        c["recibo_disponible"] = (rutas()["recibos"] / f"recibo-{ref}.txt").exists()
        return c


def listar_cobros(limite: int = 50) -> list[dict]:
    with conectar() as con:
        return [_fila_cobro(r) for r in con.execute("SELECT * FROM cobros ORDER BY numero DESC LIMIT ?", (limite,))]


def cancelar_cobro(referencia: str) -> dict | None:
    ref = (referencia or "").strip().upper()
    with _lock, conectar() as con:
        con.execute("UPDATE cobros SET estado='cancelado' WHERE referencia=? AND estado IN ('pendiente','revision')", (ref,))
        con.commit()
    return estado_cobro(ref)


# ---------------------------------------------------------------- avisos
def _huella(aviso: dict, texto: str) -> str:
    if aviso.get("clave_rastreo"):
        return "CR:" + aviso["clave_rastreo"].upper()
    import hashlib
    base = "|".join(str(aviso.get(k) or "") for k in ("banco", "monto", "fecha", "hora", "concepto"))
    if not aviso.get("fecha"):
        base += "|" + re.sub(r"\s+", " ", texto)
    return "H:" + hashlib.sha256(base.encode()).hexdigest()[:24]


def procesar_aviso_bancario(texto: str, origen: str = "pegado") -> dict:
    """Lee un aviso de depósito, lo cruza con un cobro pendiente y, si coincide,
    lo confirma y emite el recibo.

    Reglas de cruce:
    1. Si el aviso trae la referencia del cobro (V-###) en concepto, referencia
       o cuerpo, se cruza por referencia y se exige que el monto coincida.
    2. Si no trae referencia (caso real de Banorte «SPEI RECIBIDO»), se cruza
       por monto exacto entre cobros pendientes recientes.
       - 1 candidato  -> confirmado.
       - varios       -> el más antiguo queda «en revisión» (confirmación manual).
       - ninguno      -> aviso sin cobro asociado.
    Un mismo aviso (misma clave de rastreo) nunca confirma dos cobros.
    """
    aviso = parsear_aviso(texto)
    res: dict = {"aviso": aviso, "resultado": None, "cobro": None, "mensaje": ""}
    elegido = None
    metodo = None
    with _lock:
        con = _abrir()
        try:
            huella = _huella(aviso, texto)
            previo = con.execute("SELECT * FROM avisos WHERE huella=?", (huella,)).fetchone()
            if previo:
                res.update(resultado="duplicado", mensaje="Este aviso ya se había procesado antes.")
                if previo["cobro"]:
                    res["cobro"] = estado_cobro(previo["cobro"])
                return res

            def registrar(resultado, cobro_ref, detalle):
                cur = con.execute(
                    """INSERT INTO avisos (recibido, huella, banco, tipo, monto, concepto, referencia_banco,
                       fecha, hora, clave_rastreo, resultado, cobro, detalle, texto)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (ahora().isoformat(timespec="seconds"), huella, aviso["banco"], aviso["tipo"], aviso["monto"],
                     aviso["concepto"], aviso["referencia"], aviso["fecha"], aviso["hora"], aviso["clave_rastreo"],
                     resultado, cobro_ref, detalle, texto[:20000]),
                )
                con.commit()
                return cur.lastrowid

            if not aviso["es_deposito"] or aviso["monto"] is None:
                registrar("ignorado", None, "; ".join(aviso["advertencias"]))
                res.update(resultado="ignorado", mensaje="El correo no parece un depósito recibido con monto. No se confirmó nada.")
                return res

            monto = Decimal(aviso["monto"])
            refs = list(aviso.get("referencias_cobro") or [])
            resultado = None
            detalle = ""

            if refs:
                marcas = ",".join("?" * len(refs))
                encontrados = con.execute(f"SELECT * FROM cobros WHERE referencia IN ({marcas}) ORDER BY numero", refs).fetchall()
                pendientes = [c for c in encontrados if c["estado"] in ("pendiente", "revision")]
                if not encontrados:
                    resultado, detalle = "sin_cobro", f"La referencia {', '.join(refs)} no existe."
                elif not pendientes:
                    resultado, detalle = "sin_cobro", f"El cobro {encontrados[0]['referencia']} ya estaba {encontrados[0]['estado']}."
                else:
                    c = pendientes[0]
                    if Decimal(c["monto"]) == monto:
                        elegido, metodo = c, "referencia"
                    else:
                        con.execute("UPDATE cobros SET estado='revision' WHERE referencia=?", (c["referencia"],))
                        detalle = (f"El cobro {c['referencia']} es por {formato_monto(c['monto'])} pero el depósito "
                                   f"fue de {formato_monto(monto)}. Queda en revisión.")
                        aid = registrar("monto_distinto", c["referencia"], detalle)
                        con.execute("UPDATE cobros SET aviso_id=? WHERE referencia=?", (aid, c["referencia"]))
                        con.commit()
                        res.update(resultado="monto_distinto", mensaje=detalle, cobro=estado_cobro(c["referencia"]))
                        return res
            else:
                cfg = cargar_config()
                desde = (ahora() - timedelta(hours=float(cfg.get("ventana_horas", 24)))).isoformat(timespec="seconds")
                cands = con.execute(
                    "SELECT * FROM cobros WHERE estado IN ('pendiente','revision') AND monto=? AND creado>=? ORDER BY numero",
                    (f"{monto:.2f}", desde),
                ).fetchall()
                if len(cands) == 1:
                    elegido, metodo = cands[0], "monto"
                elif len(cands) > 1:
                    c = cands[0]
                    con.execute("UPDATE cobros SET estado='revision' WHERE referencia=?", (c["referencia"],))
                    detalle = (f"Hay {len(cands)} cobros pendientes por {formato_monto(monto)} "
                               f"({', '.join(x['referencia'] for x in cands)}). Revisa y confirma a mano.")
                    aid = registrar("ambiguo", c["referencia"], detalle)
                    con.execute("UPDATE cobros SET aviso_id=? WHERE referencia=?", (aid, c["referencia"]))
                    con.commit()
                    res.update(resultado="ambiguo", mensaje=detalle, cobro=estado_cobro(c["referencia"]),
                               candidatos=[x["referencia"] for x in cands])
                    return res
                else:
                    resultado, detalle = "sin_cobro", f"No hay cobros pendientes por {formato_monto(monto)}."

            if elegido is None:
                registrar(resultado or "sin_cobro", None, detalle)
                res.update(resultado=resultado or "sin_cobro", mensaje=detalle or "No se encontró un cobro que coincida.")
                return res

            aid = registrar("confirmado", elegido["referencia"], f"Cruce por {metodo}.")
            con.execute(
                "UPDATE cobros SET estado='confirmado', confirmado=?, metodo_cruce=?, aviso_id=? WHERE referencia=?",
                (ahora().isoformat(timespec="seconds"), metodo, aid, elegido["referencia"]),
            )
            con.commit()
        finally:
            con.close()
    recibo = emitir_recibo(elegido["referencia"])
    cobro = estado_cobro(elegido["referencia"])
    res.update(resultado="confirmado", cobro=cobro, recibo=recibo,
               mensaje=f"Pago confirmado: {cobro['referencia']} por {cobro['monto_formato']} (cruce por {metodo}).")
    return res


def confirmar_manual(referencia: str) -> dict | None:
    """Confirmación manual por el negocio (por ejemplo, tras ver su app del banco)."""
    ref = (referencia or "").strip().upper()
    with _lock, conectar() as con:
        c = con.execute("SELECT * FROM cobros WHERE referencia=?", (ref,)).fetchone()
        if not c:
            return None
        if c["estado"] in ("confirmado", "cancelado"):
            return estado_cobro(ref)
        con.execute(
            "UPDATE cobros SET estado='confirmado', confirmado=?, metodo_cruce='manual' WHERE referencia=?",
            (ahora().isoformat(timespec="seconds"), ref),
        )
        con.commit()
    emitir_recibo(ref)
    return estado_cobro(ref)


def listar_avisos(limite: int = 30) -> list[dict]:
    with conectar() as con:
        return [dict(r) for r in con.execute(
            "SELECT id, recibido, banco, tipo, monto, concepto, referencia_banco, fecha, hora, clave_rastreo, resultado, cobro, detalle FROM avisos ORDER BY id DESC LIMIT ?",
            (limite,))]


# ---------------------------------------------------------------- CEP
def verificar_cep(referencia: str, contenido_cep: str | None = None, emisor: str | None = None) -> dict:
    """Prepara la consulta oficial del CEP para un cobro y, si se entrega el CEP
    descargado (XML o texto), lo lee y lo coteja contra el cobro."""
    cobro = estado_cobro(referencia)
    if not cobro:
        return {"ok": False, "mensaje": f"No existe el cobro {referencia}."}
    cfg = cargar_config()
    aviso = cobro.get("aviso") or {}
    consulta = cep_banxico.preparar_consulta_cep(
        fecha=aviso.get("fecha") or (cobro.get("confirmado") or cobro["creado"])[:10],
        clave_rastreo=aviso.get("clave_rastreo"),
        emisor=emisor or aviso.get("banco_ordenante"),
        receptor=cfg.get("banco"),
        cuenta_beneficiaria=cfg.get("clabe"),
        monto=cobro["monto"],
    )
    salida = {"ok": True, "referencia": cobro["referencia"], "consulta": consulta, "cep": None, "cotejo": None}
    if contenido_cep:
        datos = cep_banxico.parsear_cep(contenido_cep)
        cotejo = cep_banxico.cotejar_cep(datos, cobro, aviso.get("clave_rastreo"), cfg.get("clabe")) if datos.get("valido") else None
        with _lock, conectar() as con:
            con.execute(
                "INSERT OR REPLACE INTO cep (cobro, datos, cotejo, registrado) VALUES (?,?,?,?)",
                (cobro["referencia"], json.dumps(datos, ensure_ascii=False), json.dumps(cotejo, ensure_ascii=False),
                 ahora().isoformat(timespec="seconds")),
            )
            con.commit()
        salida.update(cep=datos, cotejo=cotejo)
        if cobro["estado"] == "confirmado":
            emitir_recibo(cobro["referencia"])
    return salida


# ---------------------------------------------------------------- recibos
def _f_local(iso):
    try:
        return datetime.fromisoformat(iso).astimezone(TZ).strftime("%d/%m/%Y %H:%M:%S")
    except Exception:
        return iso or "—"


def _bloque_cep(cobro: dict, cfg: dict) -> list[str]:
    aviso = cobro.get("aviso") or {}
    consulta = cep_banxico.preparar_consulta_cep(
        fecha=aviso.get("fecha") or (cobro.get("confirmado") or cobro["creado"])[:10],
        clave_rastreo=aviso.get("clave_rastreo"),
        emisor=aviso.get("banco_ordenante"),
        receptor=cfg.get("banco"),
        cuenta_beneficiaria=cfg.get("clabe"),
        monto=cobro["monto"],
    )
    c = consulta["campos"]
    L = ["COMPROBANTE ELECTRÓNICO DE PAGO (CEP)", "-" * 44, f"Portal oficial:   {cep_banxico.CEP_URL}"]
    L.append(f"Fecha:            {c['fecha'] or '—'}")
    L.append(f"Clave de rastreo: {c['criterio'] or '—'}")
    L.append(f"Banco receptor:   {cfg.get('banco', '—')}" + (f" [{c['receptor']}]" if c["receptor"] else ""))
    L.append(f"Banco emisor:     {aviso.get('banco_ordenante') or 'No viene en el aviso (ver CEP)'}")
    L.append(f"Monto:            {cobro['monto_formato']}")
    cep = cobro.get("cep")
    if cep:
        d = cep["datos"]
        L.append(f"CEP registrado:   {'leído' if d.get('valido') else 'revisar'}")
        if d.get("sello"):
            L.append(f"Sello digital:    {d['sello'][:32]}…")
        if cep.get("cotejo"):
            L.append(f"Cotejo con cobro: {'coincide' if cep['cotejo'].get('coincide') else 'revisar'}")
    else:
        L.append("CEP registrado:   pendiente (se valida después en el portal oficial)")
    return L


def emitir_recibo(referencia: str) -> dict:
    """Genera y guarda el recibo .txt y .json de un cobro confirmado."""
    cobro = estado_cobro(referencia)
    if not cobro:
        return {"ok": False, "mensaje": f"No existe el cobro {referencia}."}
    if cobro["estado"] != "confirmado":
        return {"ok": False, "mensaje": f"El cobro {cobro['referencia']} todavía no está confirmado."}
    cfg = cargar_config()
    aviso = cobro.get("aviso") or {}
    carpeta = rutas()["recibos"]
    carpeta.mkdir(parents=True, exist_ok=True)
    ref = cobro["referencia"]

    lineas = [
        "=" * 44,
        f"RECIBO DE PAGO  {ref}",
        "=" * 44,
        f"Negocio:          {cfg.get('negocio')}",
        f"Referencia:       {ref}",
        f"Concepto:         {cobro.get('concepto') or '—'}",
        f"Monto:            {cobro['monto_formato']}",
        "Estado:           PAGADO",
        f"Cobro creado:     {_f_local(cobro['creado'])}",
        f"Confirmado:       {_f_local(cobro['confirmado'])} (hora CDMX)",
        f"Cruce:            por {cobro.get('metodo_cruce') or '—'}",
        f"Medio:            {aviso.get('tipo') or 'SPEI'} directo a la cuenta del negocio",
        "Comisión:         0 %",
        "",
        "AVISO DEL BANCO",
        "-" * 44,
        f"Banco:            {aviso.get('banco') or ('Confirmación manual' if cobro.get('metodo_cruce') == 'manual' else '—')}",
        f"Fecha depósito:   {(aviso.get('fecha') or '—') + ' ' + (aviso.get('hora') or '')}".rstrip(),
        f"Clave de rastreo: {aviso.get('clave_rastreo') or '—'}",
        f"Concepto banco:   {aviso.get('concepto') or '—'}",
        "",
    ]
    lineas += _bloque_cep(cobro, cfg)
    lineas += ["", "-" * 44, FRASE_CODI, CREDITO, "=" * 44, ""]
    txt = "\n".join(lineas)
    datos = {
        "recibo": ref,
        "negocio": cfg.get("negocio"),
        "referencia": ref,
        "concepto": cobro.get("concepto"),
        "monto": cobro["monto"],
        "moneda": "MXN",
        "estado": "PAGADO",
        "creado": cobro["creado"],
        "confirmado": cobro["confirmado"],
        "metodo_cruce": cobro.get("metodo_cruce"),
        "comision": "0%",
        "aviso_banco": aviso or None,
        "cep": cobro.get("cep"),
        "cep_portal": cep_banxico.CEP_URL,
        "frase_codi": FRASE_CODI,
        "credito": CREDITO,
    }
    p_txt = carpeta / f"recibo-{ref}.txt"
    p_json = carpeta / f"recibo-{ref}.json"
    p_txt.write_text(txt, encoding="utf-8")
    p_json.write_text(json.dumps(datos, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "referencia": ref, "txt": p_txt.name, "json": p_json.name,
            "url_txt": f"/recibos/{ref}.txt", "url_json": f"/recibos/{ref}.json", "url_vista": f"/recibo/{ref}"}


def leer_recibo(referencia: str, formato: str = "txt") -> str | None:
    ref = (referencia or "").strip().upper()
    if not re.fullmatch(r"V-\d{1,6}", ref) or formato not in ("txt", "json"):
        return None
    p = rutas()["recibos"] / f"recibo-{ref}.{formato}"
    return p.read_text(encoding="utf-8") if p.exists() else None



# Alias corto usado por la escucha automática del buzón.
procesar_aviso = procesar_aviso_bancario


# ---------------------------------------------------------------- buzón automático
def correo_procesado(message_id: str | None = None, huella_contenido: str | None = None) -> dict | None:
    """Devuelve el registro previo de un correo (por Message-ID o por huella del contenido)."""
    with conectar() as con:
        fila = None
        if message_id:
            fila = con.execute("SELECT * FROM correos_procesados WHERE message_id=?", (message_id,)).fetchone()
        if fila is None and huella_contenido:
            fila = con.execute("SELECT * FROM correos_procesados WHERE huella_contenido=?", (huella_contenido,)).fetchone()
        return dict(fila) if fila else None


def registrar_correo(message_id: str, fuente: str, remitente: str | None, asunto: str | None,
                     resultado: str, cobro: str | None, huella_contenido: str | None) -> None:
    with _lock, conectar() as con:
        con.execute(
            """INSERT OR IGNORE INTO correos_procesados
               (message_id, procesado, fuente, remitente, asunto, resultado, cobro, huella_contenido)
               VALUES (?,?,?,?,?,?,?,?)""",
            (message_id, ahora().isoformat(timespec="seconds"), fuente, (remitente or "")[:200],
             (asunto or "")[:200], resultado, cobro, huella_contenido),
        )
        con.commit()


def guardar_estado_buzon(cambios: dict, incrementar: dict | None = None) -> None:
    """Guarda claves del estado del buzón (nunca contraseñas ni tokens)."""
    with _lock, conectar() as con:
        for k, v in cambios.items():
            con.execute("INSERT OR REPLACE INTO buzon_estado (clave, valor) VALUES (?,?)",
                        (k, None if v is None else str(v)))
        for k, n in (incrementar or {}).items():
            fila = con.execute("SELECT valor FROM buzon_estado WHERE clave=?", (k,)).fetchone()
            actual = int(fila["valor"]) if fila and fila["valor"] and str(fila["valor"]).isdigit() else 0
            con.execute("INSERT OR REPLACE INTO buzon_estado (clave, valor) VALUES (?,?)", (k, str(actual + int(n))))
        con.commit()


def leer_estado_buzon() -> dict:
    with conectar() as con:
        datos = {r["clave"]: r["valor"] for r in con.execute("SELECT clave, valor FROM buzon_estado")}
        datos["correos_registrados"] = con.execute("SELECT COUNT(*) AS n FROM correos_procesados").fetchone()["n"]
        return datos
