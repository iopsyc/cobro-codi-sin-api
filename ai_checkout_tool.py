"""Capa lista para Fase 4: funciones envolventes para un asistente de IA.

Cada función devuelve un diccionario con:
  ok        True/False
  voz       frase corta lista para leer en voz alta
  pantalla  texto corto para mostrar
  datos     detalle estructurado (cobro, aviso, recibo, CEP)

También se puede usar desde la terminal:
  python3 ai_checkout_tool.py crear 250 "Corte de cabello"
  python3 ai_checkout_tool.py estado V-101
  python3 ai_checkout_tool.py aviso ejemplos/banorte_spei_recibido_EJEMPLO.txt
  python3 ai_checkout_tool.py recibo V-101
  python3 ai_checkout_tool.py cep V-101 [ejemplos/cep_EJEMPLO.xml] [banco_emisor]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import nucleo

HERRAMIENTAS = [
    {"nombre": "crear_cobro", "descripcion": "Crea un cobro con monto y concepto opcional; devuelve la referencia corta (V-###).",
     "parametros": {"monto": "número", "concepto": "texto opcional"}},
    {"nombre": "procesar_aviso_bancario", "descripcion": "Lee el aviso de depósito que mandó el banco, lo cruza con el cobro y lo confirma si coincide.",
     "parametros": {"texto_correo": "texto del correo del banco"}},
    {"nombre": "estado_cobro", "descripcion": "Dice si un cobro está esperando pago, en revisión o confirmado.",
     "parametros": {"referencia": "V-###"}},
    {"nombre": "verificar_cep", "descripcion": "Prepara la consulta del CEP oficial de Banxico y, si se da el CEP descargado, lo coteja.",
     "parametros": {"referencia": "V-###", "contenido_cep": "XML o texto opcional", "emisor": "banco emisor opcional"}},
    {"nombre": "emitir_recibo", "descripcion": "Genera el recibo .txt y .json de un cobro confirmado.",
     "parametros": {"referencia": "V-###"}},
]


def _pesos(monto) -> str:
    from decimal import Decimal
    d = Decimal(str(monto))
    entero = int(d)
    cent = int((d - entero) * 100)
    txt = f"{entero:,} pesos" if entero != 1 else "1 peso"
    if cent:
        txt += f" con {cent} centavos"
    return txt


def crear_cobro(monto, concepto: str | None = None) -> dict:
    """Crea un cobro y devuelve la referencia para mostrársela al cliente."""
    try:
        c = nucleo.crear_cobro(monto, concepto)
    except ValueError as e:
        return {"ok": False, "voz": str(e), "pantalla": str(e), "datos": None}
    voz = f"Cobro {c['referencia']} por {_pesos(c['monto'])}. Muestra el código QR o la CLABE para pagar."
    return {"ok": True, "voz": voz, "pantalla": f"Cobro {c['referencia']} · {c['monto_formato']} · Esperando pago…",
            "referencia": c["referencia"], "datos": c}


def procesar_aviso_bancario(texto_correo: str) -> dict:
    """Procesa un aviso de depósito del banco y confirma el cobro si coincide."""
    r = nucleo.procesar_aviso_bancario(texto_correo, origen="asistente")
    c = r.get("cobro")
    resultado = r["resultado"]
    if resultado == "confirmado":
        voz = f"¡Pago confirmado! Recibimos {_pesos(c['monto'])} del cobro {c['referencia']}. Aquí tienes tu recibo."
        pantalla = f"¡Pago confirmado! {c['referencia']} · {c['monto_formato']}"
    elif resultado == "duplicado":
        voz = "Ese aviso del banco ya lo habíamos registrado."
        pantalla = r["mensaje"]
    elif resultado in ("ambiguo", "monto_distinto"):
        voz = "Llegó un depósito, pero necesito que lo revises antes de confirmarlo."
        pantalla = r["mensaje"]
    elif resultado == "ignorado":
        voz = "Ese correo no parece un depósito recibido."
        pantalla = r["mensaje"]
    else:
        voz = "Llegó un depósito, pero no encontré un cobro pendiente que coincida."
        pantalla = r["mensaje"]
    return {"ok": resultado == "confirmado", "resultado": resultado, "voz": voz, "pantalla": pantalla,
            "recibo": r.get("recibo"), "datos": r}


def estado_cobro(referencia: str) -> dict:
    """Consulta el estado de un cobro."""
    c = nucleo.estado_cobro(referencia)
    if not c:
        m = f"No encuentro el cobro {referencia}."
        return {"ok": False, "voz": m, "pantalla": m, "datos": None}
    if c["estado"] == "confirmado":
        voz = f"El cobro {c['referencia']} ya está pagado: {_pesos(c['monto'])}."
        pantalla = f"¡Pago confirmado! {c['referencia']}"
    elif c["estado"] == "revision":
        voz = f"El cobro {c['referencia']} está en revisión."
        pantalla = f"En revisión · {c['referencia']}"
    elif c["estado"] == "cancelado":
        voz = f"El cobro {c['referencia']} fue cancelado."
        pantalla = f"Cancelado · {c['referencia']}"
    else:
        voz = f"El cobro {c['referencia']} por {_pesos(c['monto'])} sigue esperando el pago."
        pantalla = f"Esperando pago… {c['referencia']}"
    return {"ok": True, "estado": c["estado"], "voz": voz, "pantalla": pantalla, "datos": c}


def verificar_cep(referencia: str, contenido_cep: str | None = None, emisor: str | None = None) -> dict:
    """Prepara la consulta del CEP y, opcionalmente, coteja el CEP descargado."""
    r = nucleo.verificar_cep(referencia, contenido_cep, emisor)
    if not r.get("ok"):
        return {"ok": False, "voz": r["mensaje"], "pantalla": r["mensaje"], "datos": r}
    if r.get("cep"):
        if r["cotejo"] and r["cotejo"]["coincide"]:
            voz = f"El comprobante CEP del cobro {r['referencia']} coincide con el pago."
        else:
            voz = f"Revisé el comprobante CEP del cobro {r['referencia']}; conviene revisarlo a mano."
        pantalla = voz
    elif r["consulta"]["listo_para_consultar"]:
        voz = "Ya tengo los datos para consultar el comprobante CEP en el portal oficial de Banxico."
        pantalla = "Consulta CEP lista: " + r["consulta"]["portal"]
    else:
        faltan = ", ".join(r["consulta"]["faltantes"] + r["consulta"]["errores"]) or "datos"
        voz = f"Para consultar el CEP falta: {faltan}."
        pantalla = voz
    return {"ok": True, "voz": voz, "pantalla": pantalla, "datos": r}


def emitir_recibo(referencia: str) -> dict:
    """Genera el recibo de un cobro confirmado."""
    r = nucleo.emitir_recibo(referencia)
    if not r.get("ok"):
        return {"ok": False, "voz": r["mensaje"], "pantalla": r["mensaje"], "datos": r}
    texto = nucleo.leer_recibo(referencia, "txt")
    voz = f"Aquí está tu recibo del cobro {r['referencia']}."
    return {"ok": True, "voz": voz, "pantalla": f"Recibo {r['referencia']} listo", "recibo_texto": texto, "datos": r}


def _main(argv: list[str]) -> int:
    if len(argv) < 2 or argv[1] in ("-h", "--help", "ayuda"):
        print(__doc__)
        print(json.dumps(HERRAMIENTAS, ensure_ascii=False, indent=2))
        return 0
    cmd, args = argv[1], argv[2:]
    if cmd == "crear":
        out = crear_cobro(args[0], args[1] if len(args) > 1 else None)
    elif cmd == "estado":
        out = estado_cobro(args[0])
    elif cmd == "aviso":
        out = procesar_aviso_bancario(Path(args[0]).read_text(encoding="utf-8") if args else sys.stdin.read())
    elif cmd == "recibo":
        out = emitir_recibo(args[0])
    elif cmd == "cep":
        contenido = Path(args[1]).read_text(encoding="utf-8") if len(args) > 1 else None
        out = verificar_cep(args[0], contenido, args[2] if len(args) > 2 else None)
    else:
        print(f"Comando desconocido: {cmd}")
        return 2
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv))

