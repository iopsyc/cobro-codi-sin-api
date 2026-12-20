# Cobro directo CoDi / SPEI · 0 % comisión · sin APIs de pago

**Demo en vivo:** https://cobro-codi-sin-api.vercel.app

Material educativo para aprender a confirmar cobros por **CoDi** y **SPEI**
directo en la cuenta del negocio, sin APIs de pago de terceros y a
**0 % de comisión**. El dinero nunca pasa por un intermediario: llega directo
al banco del negocio. El sistema solo lee el aviso de depósito que envía el propio banco, cruza el pago con el cobro y genera el recibo.

Está pensado para propinas, oficios, mostradores y micronegocios que cobran en
persona con un Tótem o tarjeta NFC/QR, y como base para quien quiera añadir
confirmación automática a una tienda en línea pequeña.

## Qué resuelve y por qué funciona a 0 % comisión

- **CoDi y SPEI ya vienen incluidos en la app del banco.** El negocio puede
  mostrar su QR CoDi estático y su CLABE sin contratar nada adicional.
- **Sin intermediarios de cobro.** No hay pasarela ni API de pagos entre el
  cliente y la cuenta del negocio, así que no hay comisión por transacción.
- **La confirmación también es gratis.** Cuando cae un depósito, el banco envía
  un aviso por correo. Este proyecto lee ese aviso (pegado, o leído de un buzón
  dedicado) y confirma el cobro solo.
- **Respaldo oficial:** cualquier pago CoDi viaja sobre SPEI y genera su
  Comprobante Electrónico de Pago (CEP) en el portal oficial de Banxico
  (https://www.banxico.org.mx/cep/). Aquí se preparan los datos de esa consulta
  y se puede cotejar el CEP descargado (XML o texto) contra el cobro.

> Nota técnica: para que un QR **CoDi** traiga un monto fijo firmado, lo genera
> la app bancaria del negocio o un participante autorizado. Con el QR CoDi
> estático, esta pantalla muestra el monto en grande con botón de copiar, la
> CLABE en un toque y una referencia corta por cobro.

## Las 4 fases

| Fase | Qué hace |
|---|---|
| **1 · Pantalla Tótem QR/CLABE** | Página móvil ligera: monto grande copiable, espacio para el QR CoDi estático del banco, CLABE en 1 toque, referencia corta (V-101, V-102…) y estado en vivo *Esperando pago...*. |
| **2 · Lector de correo bancario + CEP Banxico** | Lee el aviso de depósito (Banorte calibrado con la estructura real de sus avisos «SPEI RECIBIDO»; BBVA, Nu, Mercado Pago y genérico por etiquetas) y lo cruza con el cobro por referencia o por monto. Prepara la consulta del CEP y coteja el CEP descargado. |
| **3 · Recibo `.txt` / `.json`** | Al confirmarse el pago genera el recibo en texto, en JSON y una vista imprimible / PDF con fecha, monto, referencia, clave de rastreo y datos del CEP. |
| **4 · Capa envolvente para IA** | Funciones `crear_cobro`, `procesar_aviso_bancario`, `estado_cobro`, `verificar_cep` y `emitir_recibo`, cada una con una frase corta lista para voz y un texto para pantalla, para que un asistente acompañe el cobro. |

## Cómo se cruza el pago con el cobro

- Si el aviso trae la referencia del cobro (V-###) en el concepto, la
  referencia o el cuerpo, se cruza por referencia y se exige el mismo monto.
- El aviso de Banorte «SPEI RECIBIDO» **no trae concepto ni referencia**, así
  que se cruza por monto exacto entre cobros pendientes de las últimas 24 h:
  - un solo cobro con ese monto → confirmado;
  - varios cobros con el mismo monto → el más antiguo queda *en revisión* y el
    negocio lo confirma a mano desde la pestaña *Cobros*;
  - ninguno → aviso sin cobro asociado.
- Un mismo aviso (misma clave de rastreo) nunca confirma dos cobros.
- Los correos de transferencias enviadas (SPEI ENVIADO) se ignoran.

Consejo práctico: para evitar ambigüedades, conviene no tener dos cobros
pendientes con exactamente el mismo monto (por ejemplo, cobrar $250.01 y
$250.02) o pedir al cliente que ponga la referencia si su banco lo permite.

## Probar la demo en vivo

Abre https://cobro-codi-sin-api.vercel.app desde el celular:

1. En **Cobrar**, escribe un monto (por ejemplo 250) y pulsa *Crear cobro*.
2. En **Demo**, pulsa *Simular depósito del cobro abierto* o carga uno de los
   ejemplos con 1 clic y pulsa *Procesar aviso*.
3. La pantalla cambia sola a *¡Pago confirmado!* y aparecen *Ver recibo*,
   *Recibo .txt* y *Recibo .json*.

La demo web no guarda nada en el servidor: cada visitante tiene sus propios
cobros de prueba, guardados solo en su navegador, así que varias personas
pueden probarla al mismo tiempo sin pisarse. Todos los datos son ficticios
(EJEMPLO); la CLABE `072000000000000009` es de ejemplo.

## Correrlo localmente (1 comando)

Solo necesitas Python 3.9 o superior (biblioteca estándar, sin instalar nada).

```bash
./iniciar.sh          # abre http://127.0.0.1:8765
./iniciar.sh 8866     # otro puerto
HOST=0.0.0.0 ./iniciar.sh   # visible desde el celular en la misma red
./detener.sh
```

Antes de usarlo con un negocio real, copia `config.ejemplo.json` a
`config.json` y pon ahí el nombre, titular, banco, CLABE y la imagen del QR
CoDi estático del negocio (también se puede hacer desde la pestaña *Negocio*).

### Pruebas automáticas (19 pruebas)

```bash
python3 pruebas/test_e2e.py
```

Usan una base, recibos y configuración temporales.

### Capa para IA (fase 4), desde la terminal

```bash
python3 ai_checkout_tool.py crear 250 "Corte EJEMPLO"
python3 ai_checkout_tool.py aviso ejemplos/banorte_spei_recibido_EJEMPLO.txt
python3 ai_checkout_tool.py estado V-101
python3 ai_checkout_tool.py recibo V-101
python3 ai_checkout_tool.py cep V-101 ejemplos/cep_EJEMPLO.xml BBVA
```

## API local

- `POST /api/cobros` `{monto, concepto}` · `GET /api/cobros` · `GET /api/cobros/V-101`
- `POST /api/avisos` `{texto}` o `{ejemplo}`
- `POST /api/cobros/V-101/confirmar` · `POST /api/cobros/V-101/cancelar`
- `GET /recibos/V-101.txt` · `GET /recibos/V-101.json` · `GET /recibo/V-101`
- `GET /api/cep/V-101` · `POST /api/cep/V-101` `{contenido, emisor}`
- `GET /api/herramientas` (lista de funciones para IA)

## Demo web en la nube (`web-demo/`)

`web-demo/` contiene la versión desplegable en la nube: la misma lógica
(crear cobro, lector de avisos, CEP, recibos y capa IA) portada a JavaScript,
con el estado de cada visitante en su navegador. Funciona en Cloudflare
Workers y, con el adaptador `web-demo/api/index.js` + `web-demo/vercel.json`,
también en Vercel.

```bash
cd web-demo
npx wrangler dev        # probar en local
npx wrangler deploy     # publicar en Cloudflare (necesita tu cuenta)
```

Para Vercel: importa este repositorio y usa `web-demo` como directorio raíz.

Los archivos estáticos de `web-demo/public/` se incluyen dentro del Worker
(`web-demo/src/assets.js`). Si cambias algo en `public/`, vuelve a generar ese
archivo antes de publicar.

### API de la demo web (sin estado en el servidor)

Envía el `estado_sesion` que te devolvió la llamada anterior (o nada en la
primera) y guarda el `estado_sesion` de la respuesta.

```bash
B=https://cobro-codi-sin-api.vercel.app
# Leer un aviso de ejemplo
curl -s -X POST $B/api/parsear -H 'Content-Type: application/json' \
  -d '{"ejemplo":"banorte_spei_recibido_EJEMPLO.txt"}'
# Crear cobro
curl -s -X POST $B/api/cobros -H 'Content-Type: application/json' \
  -d '{"monto":"250","concepto":"Corte EJEMPLO"}'
# Procesar aviso (manda el estado_sesion recibido antes)
curl -s -X POST $B/api/avisos -H 'Content-Type: application/json' \
  -d '{"estado_sesion": {...}, "ejemplo":"banorte_spei_recibido_EJEMPLO.txt"}'
# CEP de Banxico: preparar consulta y cotejar el CEP descargado
curl -s -X POST $B/api/cep/V-101 -H 'Content-Type: application/json' \
  -d '{"estado_sesion": {...}, "contenido": "<XML del CEP>"}'
# Recibos descargables
curl -s -X POST $B/recibos/V-101.txt  -H 'Content-Type: application/json' -d '{"estado_sesion": {...}}'
curl -s -X POST $B/recibos/V-101.json -H 'Content-Type: application/json' -d '{"estado_sesion": {...}}'
# Capa IA: /api/ia/crear_cobro, /api/ia/procesar_aviso_bancario, /api/ia/estado_cobro,
#          /api/ia/verificar_cep, /api/ia/emitir_recibo
```

## Archivos

| Archivo | Qué hace |
|---|---|
| `servidor.py` | Servidor web local y API (http.server) |
| `nucleo.py` | Cobros, cruce de avisos, estados, recibos, CEP (SQLite) |
| `parsers/bank_email_parser.py` | Lee avisos de depósito de bancos mexicanos |
| `verifiers/cep_banxico.py` | Valida y prepara la consulta del CEP; lee CEP XML/texto |
| `ai_checkout_tool.py` | Funciones para el asistente de IA (fase 4) |
| `static/` | Interfaz móvil (HTML/CSS/JS), QR de ejemplo |
| `ejemplos/` | Correos y CEP ficticios (EJEMPLO) |
| `config.ejemplo.json` | Datos de ejemplo del negocio (copiar a `config.json`) |
| `pruebas/test_e2e.py` | 19 pruebas end-to-end |
| `buzon_escucha.py` | Escucha automática de avisos bancarios por IMAP (solo lectura) |
| `buzon.env.ejemplo` | Configuración de ejemplo del buzón (copiar a `buzon.env`, que no se sube) |
| `integraciones/` | Gmail Apps Script y Cloudflare Email Worker para el webhook |
| `BUZON_AUTOMATICO.md` | Guía de 3 pasos para activar la escucha automática |
| `pruebas/test_buzon.py` | 11 pruebas de la escucha automática |
| `web-demo/` | Demo web desplegable en Cloudflare Workers o Vercel |


## Escucha automática de avisos bancarios

El módulo `buzon_escucha.py` lee en **solo lectura** el buzón dedicado donde llegan los avisos de depósito del banco y confirma los cobros solos, sin APIs de pago y sin tocar el banco. También hay un webhook instantáneo (`POST /api/buzon/webhook`) para Gmail Apps Script o Cloudflare Email Routing. Guía completa: [BUZON_AUTOMATICO.md](BUZON_AUTOMATICO.md).

> **Aviso de seguridad:** antes de exponer el webhook a internet, define siempre `BUZON_WEBHOOK_TOKEN` en el servidor con un valor largo y secreto. Si no se define, `POST /api/buzon/webhook` acepta mensajes sin token y cualquiera podría enviar avisos falsos.

```bash
python3 pruebas/test_e2e.py     # 19 pruebas
python3 pruebas/test_buzon.py   # 11 pruebas de la escucha automática
```

## Siguientes pasos para producción

- La lectura automática del buzón dedicado de avisos del banco ya está incluida:
  ver [BUZON_AUTOMATICO.md](BUZON_AUTOMATICO.md) (IMAP solo lectura, Gmail Apps Script o
  Cloudflare Email Routing + `POST /api/buzon/webhook`).
- Recalibrar BBVA, Nu y Mercado Pago con un aviso real de cada banco.
- La consulta del CEP se hace en el portal oficial de Banxico.

## Licencia

MIT. Ver [LICENSE](LICENSE).

---
Cobrar con CoDi es gratis. Pagar con CoDi es gratis.

Jazmín Calderón · Human Aurora AI Lab en colaboración con RYA
