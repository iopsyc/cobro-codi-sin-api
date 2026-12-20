# Escucha automática de avisos bancarios (solo lectura)

Cuando un cliente paga por CoDi o SPEI, el dinero llega **directo a la cuenta del negocio** y el banco manda un correo de aviso de depósito. Este módulo lee **solo esos avisos** y confirma el cobro en automático: la pantalla cambia sola a *¡Pago confirmado!* y se genera el recibo.

- Sin APIs de pago y sin intermediarios.
- **Sin tocar el banco:** no entra a tu banca, no mueve dinero y no pide tu contraseña bancaria.
- **Solo lectura:** el lector IMAP abre el buzón en modo solo lectura y nunca marca, mueve ni borra correos.
- **Filtro estricto:** solo pasan avisos de depósito recibido. Se ignoran correos personales y transferencias salientes (*SPEI ENVIADO*, *CARGO SPEI*).
- **Sin repetir:** cada correo se registra por su `Message-ID`, y cada depósito además por su clave de rastreo.

Solo usa la biblioteca estándar de Python 3 (nada que instalar).

---

> **Aviso de seguridad:** antes de exponer el webhook a internet, define siempre `BUZON_WEBHOOK_TOKEN` en el servidor con un valor largo y secreto. Si no se define, `POST /api/buzon/webhook` acepta mensajes sin token y cualquiera podría enviar avisos falsos.

## Antes de empezar (recomendado)

1. Usa un **buzón dedicado** para los avisos (por ejemplo `avisos@correo-ejemplo.invalid`).
2. En la banca en línea del negocio, registra ese buzón para recibir los avisos de **depósitos SPEI/CoDi**. Si prefieres usar tu correo de siempre, crea ahí una regla que copie solo los avisos del banco a ese buzón dedicado.
3. Elige **una** de las 3 vías de abajo.

---

## Vía 1 · IMAP (lector en tu computadora o servidor)

1. Copia `buzon.env.ejemplo` como `buzon.env` y llena `BUZON_IMAP_HOST`, `BUZON_IMAP_USER` y `BUZON_IMAP_PASS` (usa una *contraseña de aplicación* del correo, nunca la de tu banco). Opcional: `BUZON_REMITENTES_PERMITIDOS` con el dominio del banco.
2. Prueba una revisión:
   ```bash
   python3 buzon_escucha.py --una-vez
   ```
3. Déjalo escuchando en segundo plano:
   ```bash
   python3 buzon_escucha.py
   ```
   (o programa `--una-vez` cada minuto con cron). Revisa cada `BUZON_INTERVALO_SEG` segundos (15 por defecto).

## Vía 2 · Gmail con Google Apps Script (gratis, cada minuto)

1. Abre <https://script.google.com> con la cuenta del buzón dedicado y pega `integraciones/gmail_apps_script.js`.
2. En *Configuración del proyecto → Propiedades de la secuencia de comandos* agrega:
   - `WEBHOOK_URL` = `https://tu-dominio-ejemplo.com/api/buzon/webhook`
   - `BUZON_TOKEN` = el mismo valor que `BUZON_WEBHOOK_TOKEN` en el servidor.
3. Ejecuta una vez `instalarDisparador` y acepta los permisos. El script busca **solo** `subject:("SPEI RECIBIDO" OR "ABONO SPEI" OR "depósito" OR "CoDi")`, reenvía el aviso al webhook y le pone la etiqueta `AvisoBancarioProcesado` para no repetirlo. Nunca lee correos personales.

## Vía 3 · Cloudflare Email Routing (instantáneo, menos de 2 segundos)

1. En Cloudflare, activa Email Routing en tu dominio y crea el Worker con `integraciones/cloudflare_email_worker.js`. Agrega `WEBHOOK_URL` y el secreto `BUZON_TOKEN` (y opcional `REMITENTES_PERMITIDOS`).
2. Crea la regla que entrega `avisos@tu-dominio-ejemplo.com` a ese Worker.
3. Registra esa dirección en tu banco como correo de avisos de depósito. Cada aviso llega al webhook en menos de 2 segundos.

---

## Endpoints

- `POST /api/buzon/webhook`: acepta JSON `{"message_id": "...", "from": "...", "subject": "...", "body": "..."}` o el correo MIME crudo (`text/plain` o `message/rfc822`). Si `BUZON_WEBHOOK_TOKEN` está definido (obligatorio si el servidor es accesible desde internet), exige `X-Buzon-Token: <token>` o `Authorization: Bearer <token>`; si no coincide responde `401`. Responde con `resultado`: `confirmado`, `en_revision`, `sin_cobro`, `ignorado` o `duplicado`.
- `GET /api/buzon/estado`: estado de la escucha (`activa` / `en espera`), modo, última revisión y totales. Nunca muestra contraseñas ni tokens.

En la pestaña **Negocio** aparece el indicador *Escucha automática: activa / en espera*.

## Función reutilizable

```python
import buzon_escucha
r = buzon_escucha.procesar_mensaje_raw(correo_mime_crudo, fuente="imap")
print(r["resultado"])
```

## Pruebas

```bash
python3 pruebas/test_e2e.py
python3 pruebas/test_buzon.py
```

---
Cobrar con CoDi es gratis. Pagar con CoDi es gratis.
Jazmín Calderón · Human Aurora AI Lab en colaboración con RYA

> Nota: la demo web publicada es una versión sin estado en el servidor y no recibe avisos reales; la escucha automática funciona en el servidor Python (`servidor.py` y `buzon_escucha.py`).
