/**
 * Cloudflare Email Worker: aviso bancario instantáneo (menos de 2 segundos).
 *
 * Cloudflare Email Routing entrega el buzón dedicado (ej. avisos@tu-dominio-ejemplo.com)
 * a este Worker. El Worker aplica el filtro estricto de avisos de depósito y manda
 * el correo crudo a POST /api/buzon/webhook. No toca el banco ni mueve dinero.
 *
 * Variables / secretos del Worker:
 *   WEBHOOK_URL  = https://tu-dominio-ejemplo.com/api/buzon/webhook
 *   BUZON_TOKEN  = el mismo valor de BUZON_WEBHOOK_TOKEN del servidor (secreto)
 *   REMITENTES_PERMITIDOS = (opcional) dominios o correos separados por comas, ej. "banco-ejemplo.invalid"
 */

const DEPOSITO = /SPEI\s+RECIBID|ABONO\s+SPEI|DEP[OÓ]SITO|TRANSFERENCIA\s+RECIBIDA|RECIBISTE|TE\s+(ENVIARON|DEPOSITARON|TRANSFIRIERON)|CODI/i;
const SALIENTE = /SPEI\s+ENVIAD|CARGO\s+SPEI|TRANSFERENCIA\s+(FUE\s+)?ENVIADA|ENVIASTE/i;

function permitido(remitente, lista) {
  if (!lista) return true;
  const dir = String(remitente || '').toLowerCase();
  const dominio = dir.split('@').pop();
  return lista.split(',').map((x) => x.trim().toLowerCase().replace(/^@/, '')).filter(Boolean)
    .some((p) => (p.includes('@') ? dir === p : dominio === p || dominio.endsWith('.' + p)));
}

export default {
  async email(message, env, ctx) {
    const asunto = message.headers.get('subject') || '';
    const remitente = message.from || '';

    if (!permitido(remitente, env.REMITENTES_PERMITIDOS)) {
      return; // no es del banco: se deja pasar sin hacer nada
    }

    // Leer el correo crudo (MIME) completo.
    const crudo = await new Response(message.raw).text();
    const texto = asunto + '\n' + crudo;

    if (SALIENTE.test(texto) && !/RECIBID|ABONO/i.test(texto)) return;
    if (!DEPOSITO.test(texto)) return;

    const enviar = fetch(env.WEBHOOK_URL, {
      method: 'POST',
      headers: {
        'Content-Type': 'message/rfc822',
        'X-Buzon-Token': env.BUZON_TOKEN || ''
      },
      body: crudo
    });
    if (ctx && ctx.waitUntil) ctx.waitUntil(enviar); else await enviar;
  }
};
