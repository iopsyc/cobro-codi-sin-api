/**
 * Escucha automática de avisos bancarios con Google Apps Script (gratis).
 *
 * Revisa cada minuto SOLO los correos que parecen avisos de depósito del banco
 * y los reenvía al webhook del cobro directo. Nunca lee correos personales,
 * nunca borra nada y no toca el banco.
 *
 * Instalación rápida:
 *  1. Abre https://script.google.com con la cuenta del buzón dedicado y pega este archivo.
 *  2. Engrana (Configuración del proyecto) > Propiedades de la secuencia de comandos:
 *       WEBHOOK_URL = https://tu-dominio-ejemplo.com/api/buzon/webhook
 *       BUZON_TOKEN = el mismo valor de BUZON_WEBHOOK_TOKEN del servidor
 *  3. Ejecuta una vez "instalarDisparador" y acepta los permisos.
 */

// Búsqueda restringida: solo avisos de depósito y solo los que aún no tienen la etiqueta.
var BUSQUEDA = 'subject:("SPEI RECIBIDO" OR "ABONO SPEI" OR "depósito" OR "deposito" OR "transferencia recibida" OR "CoDi") -label:AvisoBancarioProcesado newer_than:2d';
var ETIQUETA = 'AvisoBancarioProcesado';
var MAX_HILOS = 20;

// Doble filtro local (por si la búsqueda de Gmail es amplia).
var DEPOSITO = /SPEIs+RECIBID|ABONOs+SPEI|DEP[OÓ]SITO|TRANSFERENCIAs+RECIBIDA|RECIBISTE|TEs+(ENVIARON|DEPOSITARON|TRANSFIRIERON)|CODI/i;
var SALIENTE = /SPEIs+ENVIAD|CARGOs+SPEI|TRANSFERENCIAs+(FUEs+)?ENVIADA|ENVIASTE/i;

function revisarAvisosBancarios() {
  var props = PropertiesService.getScriptProperties();
  var url = props.getProperty('WEBHOOK_URL');
  var token = props.getProperty('BUZON_TOKEN') || '';
  if (!url) throw new Error('Falta WEBHOOK_URL en las propiedades del proyecto.');

  var etiqueta = GmailApp.getUserLabelByName(ETIQUETA) || GmailApp.createLabel(ETIQUETA);
  var hilos = GmailApp.search(BUSQUEDA, 0, MAX_HILOS);

  hilos.forEach(function (hilo) {
    var mensajes = hilo.getMessages();
    var enviar = [];
    mensajes.forEach(function (m) {
      var asunto = m.getSubject() || '';
      var cuerpo = m.getPlainBody() || '';
      var texto = asunto + '\n' + cuerpo;
      if (SALIENTE.test(texto) && !/RECIBID|ABONO/i.test(texto)) return;
      if (!DEPOSITO.test(texto)) return;
      enviar.push(m);
    });

    var todoOk = true;
    enviar.forEach(function (m) {
      var payload = {
        message_id: m.getHeader('Message-ID') || ('gmail-' + m.getId()),
        from: m.getFrom(),
        subject: m.getSubject(),
        body: m.getPlainBody()
      };
      var r = UrlFetchApp.fetch(url, {
        method: 'post',
        contentType: 'application/json',
        headers: { 'X-Buzon-Token': token },
        payload: JSON.stringify(payload),
        muteHttpExceptions: true
      });
      if (r.getResponseCode() !== 200) todoOk = false;
    });
    // Solo se etiqueta si el servidor recibió todo, para reintentar en la siguiente vuelta si falló.
    if (todoOk) hilo.addLabel(etiqueta);
  });
}

function instalarDisparador() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'revisarAvisosBancarios') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('revisarAvisosBancarios').timeBased().everyMinutes(1).create();
}
