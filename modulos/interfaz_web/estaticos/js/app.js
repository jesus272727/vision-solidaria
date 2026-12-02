// Visión Solidaria - voz, atajos de teclado, accesibilidad y conexión con servidor.py.
(function () {
  'use strict';
  var CLAVE = 'vs_conf';
  var def = { voz: true, vel: 'normal', contraste: false, letra: 'normal' };
  var VELOCIDAD = { lenta: 0.75, normal: 1, rapida: 1.3 };
  var conf = cargar();

  function cargar() {
    try { return Object.assign({}, def, JSON.parse(localStorage.getItem(CLAVE)) || {}); }
    catch (e) { return Object.assign({}, def); }
  }
  function guardar() { try { localStorage.setItem(CLAVE, JSON.stringify(conf)); } catch (e) {} }

  function aplicar() {
    var c = document.body.classList;
    c.toggle('contraste', conf.contraste);
    c.remove('letra-grande', 'letra-muy-grande');
    if (conf.letra !== 'normal') { c.add('letra-' + conf.letra); }
  }

  function enviar(ruta, datos) {
    return fetch(ruta, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(datos || {})
    }).then(function (r) {
      if (!r.ok) { throw new Error('HTTP ' + r.status); }
      return r.json();
    });
  }

  // Lector de pantalla: un renglón por frase. Los urgentes van a la zona de alerta.
  function anunciar(texto, urgente) {
    var a = document.getElementById(urgente ? 'alerta' : 'anuncio');
    if (!a) { return; }
    if (urgente) { a.textContent = ''; }
    var p = document.createElement('p');
    p.textContent = texto;
    a.appendChild(p);
    while (a.childNodes.length > 5) { a.removeChild(a.firstChild); }
  }

  function hablarNavegador(texto, interrumpir) {
    if (!('speechSynthesis' in window)) { anunciar(texto, interrumpir); return; }
    if (interrumpir) { window.speechSynthesis.cancel(); }
    var u = new SpeechSynthesisUtterance(texto);
    u.lang = 'es-MX';
    u.rate = VELOCIDAD[conf.vel] || 1;
    window.speechSynthesis.speak(u);
  }

  // Habla con Piper (o la voz del navegador si el servidor no responde).
  // Con la voz apagada, avisa al lector de pantalla.
  // interrumpir: corta lo que se está diciendo. id: evita repetir entre pestañas.
  // urgente: aviso que no puede esperar ("Detente").
  function hablar(texto, opciones) {
    opciones = opciones || {};
    var interrumpir = opciones.interrumpir !== false;
    if (!conf.voz) { anunciar(texto, opciones.urgente); return; }
    enviar('/api/decir', {
      texto: texto, velocidad: VELOCIDAD[conf.vel] || 1,
      interrumpir: interrumpir, id: opciones.id || null,
      larga: !!opciones.larga
    }).catch(function () { hablarNavegador(texto, interrumpir); });
  }

  function callar() {
    if ('speechSynthesis' in window) { window.speechSynthesis.cancel(); }
    enviar('/api/callar').catch(function () {});
  }

  function orden(nombre) {
    return enviar('/api/orden', { orden: nombre }).catch(function () {
      hablar('No hay conexión con el módulo.');
    });
  }

  // ---------- Pantallas con cámara (Detector, Texto y Modo guía) ----------
  var vista = document.querySelector('[data-modulo]');
  var esGuia = !!vista && vista.dataset.modulo === 'guia';
  var pausado = false;
  var guiando = false;   // guía de camino encendida (modo guía)

  function ponerEstado(d) {
    var e = document.getElementById('estado');
    var carga = document.getElementById('cargando');
    var video = document.getElementById('video');
    e.textContent = d.texto;
    e.className = 'live' + (d.error ? ' error' : d.pausado ? ' pausa' : d.activo ? '' : ' espera');
    if (d.activo) {
      video.hidden = false;
      carga.hidden = true;
    } else {
      carga.hidden = false;
      carga.classList.toggle('error', !!d.error);
      carga.querySelector('b').textContent = d.texto;
      carga.querySelector('span').textContent = d.error ? 'Revisa la cámara y vuelve a entrar a esta pantalla.' : 'La primera vez puede tardar unos segundos.';
    }
    if (vista.dataset.modulo === 'objetos' || esGuia) {
      pausado = !!d.pausado;
      var b = document.querySelector('[data-accion="detectar"]');
      var que = esGuia ? 'guía' : 'detección';
      b.setAttribute('aria-pressed', pausado ? 'false' : 'true');
      b.querySelector('span').textContent = (pausado ? 'Reanudar ' : 'Pausar ') + que;
    }
  }

  // Modo guía: instrucción en grande y botón para encender/apagar la guía.
  var FLECHAS = { frente: '↑', izquierda: '←', derecha: '→', alto: '✕' };
  function ponerCamino(c) {
    var caja = document.getElementById('ruta');
    var b = document.querySelector('[data-accion="guiar"]');
    if (!caja || !b) { return; }
    guiando = !!c.activa;
    b.setAttribute('aria-pressed', guiando ? 'true' : 'false');
    b.querySelector('span').textContent = guiando ? 'Dejar de guiar' : 'Guiar camino';
    caja.hidden = !guiando;
    if (!guiando) { return; }
    caja.className = 'ruta' + (c.flecha === 'alto' ? ' alto' : c.flecha === 'frente' ? '' : ' lado');
    document.getElementById('ruta-flecha').textContent = FLECHAS[c.flecha] || '';
    document.getElementById('ruta-texto').textContent = c.texto || '';
  }

  // Modo guía: destino en grande y botón para dejar de ir.
  var destinos = [];          // objetos a los que se puede ir (los manda el módulo)
  var yendo = false;          // hay un destino activo
  var FLECHAS_DESTINO = { frente: '↑', izquierda: '←', derecha: '→', alto: '✕', buscar: '⟳' };

  function ponerDestinos(lista) {
    destinos = lista || [];
    var sel = document.getElementById('sel-destino');
    if (!sel) { return; }
    sel.textContent = '';
    destinos.forEach(function (n) {
      var o = document.createElement('option');
      o.value = n;
      o.textContent = n;
      sel.appendChild(o);
    });
  }

  function ponerDestino(dd) {
    var caja = document.getElementById('destino');
    var cancelar = document.querySelector('[data-accion="cancelar-ir"]');
    if (!caja || !dd) { return; }
    yendo = !!dd.activo;
    if (cancelar) { cancelar.hidden = !yendo; }
    var visible = yendo || dd.estado === 'llego';
    caja.hidden = !visible;
    if (!visible) { return; }
    caja.className = 'ruta destino' + (dd.estado === 'llego' ? ' llego' : '');
    document.getElementById('destino-flecha').textContent = FLECHAS_DESTINO[dd.flecha] || '';
    document.getElementById('destino-texto').textContent =
      (dd.objeto ? 'Hacia ' + dd.objeto + ': ' : '') + (dd.texto || '') +
      (dd.distancia ? ' (' + dd.distancia + ')' : '');
  }

  // Detector: cada renglón con su confianza. Guía: con su distancia y el aviso de obstáculo.
  function ponerObjetos(d) {
    var lista = d.lista || [];
    var caja = document.getElementById('lista-objetos');
    var alto = document.getElementById('alerta-guia');
    if (d.camino) { ponerCamino(d.camino); }
    if (d.destino) { ponerDestino(d.destino); }
    if (alto) {
      alto.hidden = !d.alerta;
      alto.textContent = d.alerta || '';
    }
    caja.textContent = '';
    if (!lista.length) {
      var v = document.createElement('p');
      v.className = 'vacio';
      v.textContent = pausado ? (esGuia ? 'El modo guía está en pausa.' : 'La detección está en pausa.') : 'Todavía no se detecta ningún objeto.';
      caja.appendChild(v);
      return;
    }
    lista.forEach(function (o) {
      var fila = document.createElement('div'), punto = document.createElement('i'), conf = document.createElement('b');
      fila.className = 'row';
      punto.style.background = o.color;
      if (o.distancia !== undefined) { conf.className = 'dist'; conf.textContent = o.distancia; }
      else { conf.textContent = o.confianza + '%'; }
      fila.appendChild(punto);
      fila.appendChild(document.createTextNode(o.nombre + ' ' + o.lugar));
      fila.appendChild(conf);
      caja.appendChild(fila);
    });
  }

  function ponerTexto(d) {
    var caja = document.getElementById('texto-reconocido');
    var nota = document.getElementById('texto-nota');
    var boton = document.querySelector('[data-accion="capturar-texto"]');
    boton.disabled = false;
    if (!d.texto) { nota.textContent = 'No se pudo leer texto. Intenta de nuevo.'; return; }
    caja.textContent = d.texto;
    caja.dataset.lleno = '1';
    nota.textContent = d.id ? 'Guardado con el número ' + d.id + ' (confianza ' + d.confianza + '%).' : 'No se pudo guardar en la base de datos.';
    if (d.id) {
      ultimoCapturado = d.id;
      pedirNombre(d.id, null, '¿Qué nombre le pongo?');
    } else {
      hablar('Presiona L para escucharlo.', { interrumpir: false });
    }
  }

  // ---------- Preguntas por voz (nombre del documento, cuál leer) ----------
  var LIBRE = 'libre';
  var FRASES_SI = ['sí', 'claro', 'correcto', 'sí guárdalo', 'guárdalo', 'está bien', 'sí está bien'];
  var FRASES_NO = ['no', 'otro nombre', 'no gracias'];
  var MAX_INTENTOS_NOMBRE = 3;

  // Se fija en las palabras: "no no" es no, "guárdalo" es sí.
  function respuestaSiNo(r) {
    var p = normalizar(r).split(' ');
    if (p.indexOf('no') >= 0 || p.indexOf('otro') >= 0) { return 'no'; }
    if (['si', 'claro', 'correcto', 'guardalo', 'bien'].some(function (s) { return p.indexOf(s) >= 0; })) { return 'si'; }
    return null;
  }
  var ESPERA_RESPUESTA = 30000;
  var pregunta = null;
  var colaModo = Promise.resolve();

  function vozLista() { return !!(escucha.encendido && escucha.activo); }

  // Los cambios de modo van en fila para que lleguen en orden.
  function modoEscucha(datos) {
    colaModo = colaModo.then(function () {
      return enviar('/api/escuchar/modo', datos).catch(function () {});
    });
  }

  function soltarPregunta() {
    if (pregunta) { clearTimeout(pregunta.reloj); }
    pregunta = null;
  }

  function terminarPregunta() {
    if (!pregunta) { return; }
    soltarPregunta();
    modoEscucha({ modo: 'comandos' });
  }

  function relojPregunta() {
    clearTimeout(pregunta.reloj);
    pregunta.reloj = setTimeout(function () {
      var p = pregunta;
      terminarPregunta();
      p.vencer();
    }, ESPERA_RESPUESTA);
  }

  // frases: LIBRE (cualquier cosa) o lista de respuestas. Siempre vale "cancelar" o "silencio".
  function preguntar(texto, frases, responder, opciones) {
    opciones = opciones || {};
    soltarPregunta();
    if (!vozLista()) { return false; }
    hablar(texto);
    pregunta = {
      responder: responder,
      cancelar: opciones.cancelar || function () { hablar('Cancelado.'); },
      vencer: opciones.vencer || function () { hablar('No escuché respuesta.'); }
    };
    relojPregunta();
    modoEscucha(frases === LIBRE ? { modo: 'libre' } : { modo: 'frases', frases: frases });
    return true;
  }

  function alResponder(d) {
    if (!pregunta) { return; }
    var p = pregunta;
    var t = d.texto || '';
    if (t === 'silencio' || t === 'cállate') { terminarPregunta(); callar(); return; }
    if (t === 'cancelar') { terminarPregunta(); p.cancelar(); return; }
    soltarPregunta();
    p.responder(t);
    if (!pregunta) { modoEscucha({ modo: 'comandos' }); }
  }

  function alNoEntender() {
    if (!pregunta) { return; }
    hablar('No te entendí. Repite, por favor.');
    relojPregunta();
  }

  function normalizar(t) {
    return (t || '').normalize('NFD').replace(/[̀-ͯ]/g, '')
      .toLowerCase().split(/\s+/).filter(Boolean).join(' ');
  }

  // ---------- Documentos guardados (MySQL) ----------
  var docsPagina = document.querySelector('[data-documentos]');
  var docs = [];
  var elegido = null;
  var ultimoCapturado = null;

  function pedirJSON(ruta, opciones) {
    return fetch(ruta, opciones).then(function (r) {
      return r.json().catch(function () { return {}; }).then(function (d) {
        return { estado: r.status, datos: d };
      });
    });
  }

  function errorBD() { hablar('No pude usar la base de datos.'); }

  function obtenerDocs() {
    return pedirJSON('/api/documentos').then(function (r) {
      if (r.estado !== 200) { throw new Error('bd'); }
      docs = r.datos.documentos;
      return docs;
    });
  }

  function titulo(doc) { return doc.nombre || 'Sin nombre, número ' + doc.id; }

  function leerDoc(id, aviso) {
    pedirJSON('/api/documentos/' + id).then(function (r) {
      if (r.estado === 404) { hablar('No hay documentos guardados.'); return; }
      if (r.estado !== 200) { errorBD(); return; }
      var d = r.datos;
      var caja = document.getElementById('doc-texto');
      if (caja) {
        caja.textContent = d.texto;
        document.getElementById('doc-titulo').textContent = titulo(d) + ' · ' + d.fecha;
      }
      // En Texto: se muestra; L lo lee otra vez y N le cambia el nombre.
      var tr = document.getElementById('texto-reconocido');
      if (tr) {
        tr.textContent = d.texto;
        tr.dataset.lleno = '1';
        document.getElementById('texto-nota').textContent = 'Documento guardado: ' + titulo(d) + ' · ' + d.fecha + '.';
        ultimoCapturado = d.id;
      }
      hablar((aviso || 'Leyendo ' + (d.nombre || 'el documento') + '.') + ' ' + d.texto, { larga: true });
    }, errorBD);
  }

  function decirLista() {
    obtenerDocs().then(function (lista) {
      var con = lista.filter(function (d) { return d.nombre; });
      var sin = lista.length - con.length;
      var nombres = con.slice(0, 10).map(function (d) { return d.nombre; });
      var partes = [];
      if (!con.length) { partes.push('No tienes documentos con nombre.'); }
      else if (con.length === 1) { partes.push('Tienes un documento: ' + nombres[0] + '.'); }
      else if (con.length <= 10) {
        partes.push('Tienes ' + con.length + ' documentos: ' + nombres.slice(0, -1).join(', ') + ' y ' + nombres[nombres.length - 1] + '.');
      } else { partes.push('Tienes ' + con.length + ' documentos. Los más recientes son: ' + nombres.join(', ') + '.'); }
      if (sin === 1) { partes.push('Hay uno sin nombre.'); }
      else if (sin > 1) { partes.push('Hay ' + sin + ' sin nombre.'); }
      hablar(partes.join(' '));
    }, errorBD);
  }

  // "Leer documento": pregunta cuál (por su nombre, o "el último").
  function preguntarCual() {
    obtenerDocs().then(function (lista) {
      var con = lista.filter(function (d) { return d.nombre; });
      if (!lista.length) { hablar('No hay documentos guardados.'); return; }
      if (!con.length) { leerDoc('ultimo', 'No hay documentos con nombre. Leyendo el último documento.'); return; }
      var porNombre = {};
      con.forEach(function (d) { porNombre[normalizar(d.nombre)] = porNombre[normalizar(d.nombre)] || d; });
      var frases = con.map(function (d) { return d.nombre; }).concat(['el último', 'último']);
      preguntar('¿Cuál documento? Di su nombre, o di: el último.', frases, function (t) {
        if (t === 'el último' || t === 'último') { leerDoc('ultimo', 'Leyendo el último documento.'); return; }
        var d = porNombre[normalizar(t)];
        if (d) { leerDoc(d.id); } else { hablar('No encontré ese documento.'); }
      });
    }, errorBD);
  }

  // --- Buscar documento (por nombre o por una palabra del texto) ---
  var enfoqueCallado = false;   // al enfocar por código no se dice el nombre
  var ORDINALES = ['el primero', 'el segundo', 'el tercero', 'el cuarto', 'el quinto'];

  function formBuscar() { return document.getElementById('form-buscar'); }

  function abrirBuscar() {
    var f = formBuscar();
    if (f) {
      f.hidden = false;
      var input = document.getElementById('in-buscar');
      input.value = '';
      document.getElementById('resultados').textContent = '';
      input.focus();
    }
    var aviso = '¿Qué documento buscas? Di su nombre o una palabra que tenga.';
    var porVoz = preguntar(aviso + (f ? ' O escríbelo y presiona Enter.' : ''), LIBRE, buscarDocumento, {
      cancelar: function () { cerrarBuscar(); hablar('Cancelado.'); },
      vencer: function () {
        hablar(f ? 'No escuché qué buscar. Puedes escribirlo y presionar Enter, o Escape para cerrar.'
          : 'No escuché qué buscar.');
      }
    });
    if (!porVoz) {
      hablar(f ? 'Buscar documento. Escribe su nombre o una palabra que tenga, y presiona Enter. Escape para cerrar.'
        : 'Para buscar con el teclado, ve a Texto con la tecla 3 y presiona B.');
    }
  }

  function cerrarBuscar() {
    terminarPregunta();
    var f = formBuscar();
    if (!f || f.hidden) { return; }
    f.hidden = true;
    var b = document.querySelector('[data-accion="buscar"]');
    if (b) { b.focus({ preventScroll: true }); }
  }

  function buscarDocumento(consulta) {
    consulta = (consulta || '').trim();
    if (!consulta) { hablar('Escribe qué documento buscas.'); return; }
    pedirJSON('/api/buscar?q=' + encodeURIComponent(consulta)).then(function (r) {
      if (r.estado !== 200) { errorBD(); return; }
      var lista = r.datos.documentos;
      ponerResultados(lista);
      if (!r.datos.consulta) { hablar('Usa una palabra más larga para buscar.'); return; }
      if (!lista.length) {
        hablar('No encontré documentos con ' + r.datos.consulta + '. Intenta con otra palabra.');
        return;
      }
      if (lista.length === 1) {
        cerrarBuscar();
        leerDoc(lista[0].id, 'Encontré uno: ' + titulo(lista[0]) + '. Leyendo.');
        return;
      }
      var nombres = lista.map(titulo);
      var aviso = (r.datos.mas ? 'Encontré más de ' + lista.length + '. Los más recientes son: '
        : 'Encontré ' + lista.length + ': ') +
        nombres.slice(0, -1).join(', ') + ' y ' + nombres[nombres.length - 1] + '.';
      var frases = ORDINALES.slice(0, lista.length)
        .concat(ORDINALES.slice(0, lista.length).map(function (o) { return o.slice(3); }))
        .concat(lista.filter(function (d) { return d.nombre; }).map(function (d) { return d.nombre; }));
      var porVoz = preguntar(aviso + ' ¿Cuál leo? Di su nombre, o: el primero, el segundo.', frases, function (t) {
        elegirResultado(lista, t);
      }, {
        cancelar: function () { hablar('Cancelado.'); },
        vencer: function () { hablar('No escuché cuál. Puedes elegirlo de la lista con Tab y Enter.'); }
      });
      if (!porVoz) { hablar(aviso + ' Elige uno con las flechas y presiona Enter.'); }
      var primero = document.querySelector('#resultados .docrow');
      if (primero) { enfoqueCallado = true; primero.focus({ preventScroll: true }); enfoqueCallado = false; }
    }, errorBD);
  }

  function elegirResultado(lista, t) {
    var i = ORDINALES.indexOf(t);
    if (i < 0) { i = ORDINALES.indexOf('el ' + t); }
    var doc = lista[i] || lista.filter(function (d) { return normalizar(d.nombre) === normalizar(t); })[0];
    if (!doc) { hablar('No encontré ese documento.'); return; }
    cerrarBuscar();
    leerDoc(doc.id);
  }

  function ponerResultados(lista) {
    var caja = document.getElementById('resultados');
    if (!caja) { return; }
    caja.textContent = '';
    lista.forEach(function (doc) {
      var fila = document.createElement('div');
      var b = document.createElement('button');
      var nombre = document.createElement('b');
      var fecha = document.createElement('span');
      fila.setAttribute('role', 'listitem');
      b.type = 'button';
      b.className = 'docrow' + (doc.nombre ? '' : ' sin');
      nombre.textContent = titulo(doc);
      fecha.textContent = doc.fecha + (doc.en_nombre ? '' : ' · la palabra está en el texto');
      b.appendChild(nombre);
      b.appendChild(fecha);
      b.addEventListener('focus', function () { if (conf.voz && !enfoqueCallado) { hablar(titulo(doc) + '.'); } });
      b.addEventListener('click', function () { cerrarBuscar(); leerDoc(doc.id); });
      fila.appendChild(b);
      caja.appendChild(fila);
    });
  }

  (function () {
    var f = formBuscar();
    if (!f) { return; }
    f.addEventListener('submit', function (e) {
      e.preventDefault();
      terminarPregunta();
      buscarDocumento(document.getElementById('in-buscar').value);
    });
    f.querySelector('[data-cerrar]').addEventListener('click', function () { cerrarBuscar(); hablar('Búsqueda cerrada.'); });
    f.addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { e.preventDefault(); cerrarBuscar(); hablar('Búsqueda cerrada.'); return; }
      // Flechas entre los resultados.
      if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') { return; }
      var filas = Array.prototype.slice.call(f.querySelectorAll('#resultados .docrow'));
      if (!filas.length) { return; }
      e.preventDefault();
      var i = filas.indexOf(document.activeElement);
      i = i < 0 ? 0 : Math.min(filas.length - 1, Math.max(0, i + (e.key === 'ArrowDown' ? 1 : -1)));
      filas[i].focus();
    });
  })();

  // ---------- Nombre del documento (por voz o escribiéndolo) ----------
  var nombrando = null;   // { id, actual }

  function formNombre() { return document.getElementById('form-nombre'); }

  function sinCambio(n) {
    return n && n.actual ? 'El documento sigue llamándose ' + n.actual + '.'
      : 'El documento queda sin nombre. Puedes ponérselo después en Mis documentos.';
  }

  function cerrarNombre() {
    nombrando = null;
    var f = formNombre();
    if (f && !f.hidden) {
      f.hidden = true;
      // El foco vuelve al documento elegido (o al botón de capturar).
      var destino = elegido && document.querySelector('.docrow[data-id="' + elegido.id + '"]');
      destino = destino || document.querySelector('[data-accion="capturar-texto"]');
      if (destino) { destino.focus({ preventScroll: true }); }
    }
  }

  function cancelarNombre() {
    var n = nombrando;
    terminarPregunta();
    cerrarNombre();
    hablar('Cancelado. ' + sinCambio(n));
  }

  function pedirNombre(id, actual, aviso) {
    var f = formNombre();
    // Los intentos se cuentan mientras se nombra el mismo documento.
    var intentos = nombrando && nombrando.id === id ? nombrando.intentos || 0 : 0;
    nombrando = { id: id, actual: actual || null, intentos: intentos };
    aviso = aviso || (actual
      ? 'El documento se llama ' + actual + '. ¿Qué nombre nuevo le pongo?'
      : '¿Qué nombre le pongo al documento?');
    if (f) {
      f.hidden = false;
      var input = document.getElementById('in-nombre');
      input.value = actual || '';
      input.focus();
    }
    var porVoz = preguntar(aviso + (f ? ' Dilo, o escríbelo y presiona Enter.' : ' Dilo ahora.'), LIBRE, nombreDicho, {
      cancelar: cancelarNombre,
      vencer: function () {
        if (f) { hablar('No escuché un nombre. Puedes escribirlo y presionar Enter, o presionar Escape para cancelar.'); }
        else { var n = nombrando; cerrarNombre(); hablar('No escuché un nombre. ' + sinCambio(n)); }
      }
    });
    if (!porVoz && f) {
      hablar(aviso + ' Escríbelo y presiona Enter. Escape para cancelar.');
    }
  }

  function nombreDicho(texto) {
    if (!nombrando) { return; }
    var nombre = texto.split(/\s+/).slice(0, 8).join(' ');
    var input = document.getElementById('in-nombre');
    if (input) { input.value = nombre; }
    preguntar('¿Lo guardo como ' + nombre + '? Di sí o no.', FRASES_SI.concat(FRASES_NO), function (r) {
      var sn = respuestaSiNo(r);
      if (sn === 'si') { guardarNombre(nombre); return; }
      if (sn === null) { hablar('No te entendí.'); nombreDicho(texto); return; }
      nombrando.intentos = (nombrando.intentos || 0) + 1;
      if (nombrando.intentos >= MAX_INTENTOS_NOMBRE) {
        var n = nombrando;
        cerrarNombre();
        hablar('No logré entender el nombre. ' + sinCambio(n) +
          (formNombre() ? ' También puedes presionar N y escribirlo.' : ''));
        return;
      }
      pedirNombre(nombrando.id, nombrando.actual, 'Bien. Dime otro nombre.');
    }, {
      cancelar: cancelarNombre,
      vencer: function () { var n = nombrando; cerrarNombre(); hablar('No escuché respuesta. ' + sinCambio(n)); }
    });
  }

  function guardarNombre(nombre) {
    if (!nombrando) { return; }
    nombre = (nombre || '').trim();
    if (!nombre) { hablar('Escribe un nombre primero.'); return; }
    var n = nombrando;
    terminarPregunta();
    pedirJSON('/api/documentos/' + n.id + '/nombre', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ nombre: nombre })
    }).then(function (r) {
      if (r.estado === 200) {
        cerrarNombre();
        var extra = document.getElementById('texto-reconocido') ? ' Presiona L para escucharlo.' : '';
        hablar('Listo. Se guardó como ' + r.datos.nombre + '.' + extra);
        if (docsPagina) {
          cargarDocs(n.id).then(function () {
            var b = document.querySelector('.docrow[data-id="' + n.id + '"]');
            if (b) { b.focus({ preventScroll: true }); }
          });
        }
      } else if (r.estado === 409) {
        pedirNombre(n.id, n.actual, 'Ya hay un documento llamado ' + nombre + '. Elige otro nombre.');
      } else {
        hablar('No pude guardar el nombre en la base de datos.');
      }
    }, errorBD);
  }

  (function () {
    var f = formNombre();
    if (!f) { return; }
    f.addEventListener('submit', function (e) {
      e.preventDefault();
      guardarNombre(document.getElementById('in-nombre').value);
    });
    f.querySelector('[data-cancelar]').addEventListener('click', cancelarNombre);
    document.getElementById('in-nombre').addEventListener('keydown', function (e) {
      if (e.key === 'Escape') { e.preventDefault(); cancelarNombre(); }
    });
  })();

  // "Poner nombre": al documento elegido, al recién capturado o al último.
  function nombrarActual() {
    if (docsPagina) {
      if (elegido) { pedirNombre(elegido.id, elegido.nombre); }
      else { hablar('Primero elige un documento con las flechas.'); }
      return;
    }
    if (ultimoCapturado && formNombre()) { pedirNombre(ultimoCapturado, null); return; }
    pedirJSON('/api/documentos/ultimo').then(function (r) {
      if (r.estado === 404) { hablar('No hay documentos guardados.'); return; }
      if (r.estado !== 200) { errorBD(); return; }
      var d = r.datos;
      if (!formNombre() && !vozLista()) { hablar('Para poner nombre, ve a Mis documentos con la tecla 5.'); return; }
      pedirNombre(d.id, d.nombre, d.nombre
        ? 'El último documento se llama ' + d.nombre + '. ¿Qué nombre nuevo le pongo?'
        : '¿Qué nombre le pongo al último documento?');
    }, errorBD);
  }

  // ---------- Pantalla mis documentos ----------
  function elegir(doc, decir) {
    elegido = doc;
    document.querySelectorAll('.docrow').forEach(function (b) {
      b.setAttribute('aria-current', String(Number(b.dataset.id) === doc.id));
    });
    document.getElementById('doc-titulo').textContent = titulo(doc) + ' · ' + doc.fecha;
    var caja = document.getElementById('doc-texto');
    caja.textContent = 'Cargando…';
    pedirJSON('/api/documentos/' + doc.id).then(function (r) {
      if (elegido === doc) { caja.textContent = r.estado === 200 ? r.datos.texto : 'No se pudo cargar.'; }
    }, function () { caja.textContent = 'No se pudo cargar.'; });
    // Con lector de pantalla, él ya lee el botón al recibir el foco.
    if (decir && conf.voz) { hablar(titulo(doc) + ', ' + doc.fecha + '.'); }
  }

  function cargarDocs(seleccionar) {
    return obtenerDocs().then(function (lista) {
      var caja = document.getElementById('lista-docs');
      caja.textContent = '';
      if (!lista.length) {
        var v = document.createElement('p');
        v.className = 'vacio';
        v.textContent = 'Todavía no hay documentos guardados. Captura uno en la pantalla Texto.';
        caja.appendChild(v);
        return lista;
      }
      lista.forEach(function (doc) {
        var fila = document.createElement('div');
        var b = document.createElement('button');
        var nombre = document.createElement('b');
        var fecha = document.createElement('span');
        fila.setAttribute('role', 'listitem');
        b.type = 'button';
        b.className = 'docrow' + (doc.nombre ? '' : ' sin');
        b.dataset.id = doc.id;
        nombre.textContent = titulo(doc);
        fecha.textContent = doc.fecha;
        b.appendChild(nombre);
        b.appendChild(fecha);
        b.addEventListener('focus', function () { if (elegido !== doc) { elegir(doc, true); } });
        b.addEventListener('click', function () { if (elegido !== doc) { elegir(doc, false); } leerDoc(doc.id); });
        fila.appendChild(b);
        caja.appendChild(fila);
      });
      var inicial = lista.filter(function (d) { return d.id === seleccionar; })[0] || lista[0];
      elegir(inicial, false);
      return lista;
    }).catch(function () {
      document.getElementById('lista-docs').innerHTML = '<p class="vacio">No se pudo conectar con la base de datos.</p>';
      errorBD();
      return [];
    });
  }

  function moverEnLista(paso) {
    var filas = Array.prototype.slice.call(document.querySelectorAll('.docrow'));
    if (!filas.length) { return; }
    var i = filas.indexOf(document.activeElement);
    if (i < 0) { i = filas.findIndex(function (b) { return b.getAttribute('aria-current') === 'true'; }); }
    if (paso === 'inicio') { i = 0; }
    else if (paso === 'fin') { i = filas.length - 1; }
    else { i = Math.min(filas.length - 1, Math.max(0, i + paso)); }
    filas[i].focus();
  }

  // ---------- Comandos de voz (tecla V): el servidor escucha, aquí se ejecutan ----------
  var escucha = { encendido: false, activo: false };
  var pedidoVoz = null;   // true/false mientras esta pestaña espera el cambio

  var AYUDA_VOZ = 'Comandos de voz: Ir al inicio. Detectar objetos. Detectar texto. ' +
    'Modo guía. Mis documentos. Abrir configuración. Capturar. Pausar detección. Reanudar detección. ' +
    'En el modo guía: Qué hay al frente. Guíame. Por dónde voy. Dejar de guiar. Llévame. Cancelar destino. ' +
    'Leer texto. Buscar documento. Leer documento. Leer último documento. Qué documentos hay. Poner nombre. ' +
    'Silencio. Ayuda. Desactivar comandos. También puedes presionar V para apagarlos.';

  function ponerEscucha(d) {
    escucha = d;
    var b = document.getElementById('btn-voz');
    var t = document.getElementById('voz-texto');
    if (!b) { return; }
    b.setAttribute('aria-pressed', d.encendido && d.activo ? 'true' : 'false');
    b.classList.toggle('espera', d.encendido && !d.activo && !d.error);
    b.classList.toggle('error', !!d.error);
    t.textContent = d.error ? 'Voz: error'
      : !d.encendido ? 'Comandos de voz'
      : d.activo ? 'Escuchando…' : 'Preparando voz…';

    // Avisos solo en la pestaña que presionó V.
    if (pedidoVoz === true && d.activo) {
      pedidoVoz = null;
      hablar('Te escucho. Di ayuda para oír los comandos.');
    } else if (pedidoVoz === true && d.error) {
      pedidoVoz = null;
      hablar('No pude activar los comandos de voz. ' + (d.texto || ''));
    } else if (pedidoVoz === false && !d.encendido) {
      pedidoVoz = null;
      hablar('Comandos de voz desactivados.');
    }
  }

  function alternarVoz(activar) {
    if (activar === undefined) { activar = !escucha.encendido; }
    pedidoVoz = activar;
    if (activar) { hablar('Activando comandos de voz.'); }
    enviar('/api/escuchar', { activar: activar }).catch(function () {
      pedidoVoz = null;
      hablar('No hay conexión con el servidor.');
    });
  }

  function irA(clave) {
    try { sessionStorage.setItem('vs_anunciar', '1'); } catch (e) {}
    window.location.href = '/?vista=' + clave;
  }

  function boton(nombres) {
    for (var i = 0; i < nombres.length; i++) {
      var b = document.querySelector('[data-accion="' + nombres[i] + '"]');
      if (b) { return b; }
    }
    return null;
  }

  var comandosVoz = {
    inicio: function () { irA('ini'); },
    objetos: function () { irA('det'); },
    texto: function () { irA('txt'); },
    configuracion: function () { irA('cfg'); },
    documentos: function () { irA('doc'); },
    guia: function () { irA('gui'); },
    describir: function () {
      var b = boton(['describir']);
      if (b) { b.click(); } else { hablar('Eso solo funciona en el modo guía. Di: modo guía.'); }
    },
    lista_documentos: decirLista,
    buscar_documento: abrirBuscar,
    leer_documento: preguntarCual,
    leer_ultimo: function () { leerDoc('ultimo', 'Leyendo el último documento.'); },
    nombrar: nombrarActual,
    ir: function () {
      if (!esGuia) { hablar('Eso solo funciona en el modo guía. Di: modo guía.'); return; }
      preguntarDestino();
    },
    cancelar_ir: function () {
      if (!esGuia) { hablar('Eso solo funciona en el modo guía.'); return; }
      orden('cancelar_ir');
    },
    guiar: function () {
      if (!boton(['guiar'])) { hablar('Eso solo funciona en el modo guía. Di: modo guía.'); return; }
      if (guiando) { hablar('La guía de camino ya está activada.'); return; }
      orden('guiar');
    },
    no_guiar: function () {
      if (!boton(['guiar'])) { hablar('Eso solo funciona en el modo guía. Di: modo guía.'); return; }
      if (!guiando) { hablar('La guía de camino ya está desactivada.'); return; }
      orden('no_guiar');
    },
    donde: function () {
      var b = boton(['donde']);
      if (b) { b.click(); } else { hablar('Eso solo funciona en el modo guía. Di: modo guía.'); }
    },
    capturar: function () {
      // En el modo guía hace lo mismo que la tecla C: describir.
      var b = boton(['capturar', 'capturar-texto', 'describir']);
      if (b) { b.click(); } else { hablar('Primero di: detectar objetos, o detectar texto.'); }
    },
    pausar: function () {
      if (!boton(['detectar'])) { hablar('Eso solo funciona en el detector de objetos y en el modo guía.'); return; }
      if (pausado) { hablar('Ya está en pausa.'); return; }
      orden('pausar');
    },
    reanudar: function () {
      if (!boton(['detectar'])) { hablar('Eso solo funciona en el detector de objetos y en el modo guía.'); return; }
      if (!pausado) { hablar(esGuia ? 'El modo guía ya está activo.' : 'La detección ya está activa.'); return; }
      orden('reanudar');
    },
    leer: function () {
      var b = boton(['leer']);
      if (b) { b.click(); } else { hablar('Para leer un documento guardado, di: leer documento.'); }
    },
    callar: function () { callar(); },
    ayuda: function () { hablar(AYUDA_VOZ); },
    desactivar: function () { alternarVoz(false); }
  };

  // Un solo canal de eventos: comandos de voz y, en las pantallas con cámara, el módulo.
  var modulo = vista ? vista.dataset.modulo : null;
  var fuente = new EventSource('/api/eventos' + (modulo ? '?modulo=' + modulo : ''));
  fuente.onmessage = function (m) {
    var d;
    try { d = JSON.parse(m.data); } catch (e) { return; }
    if (d.tipo === 'escucha') { ponerEscucha(d); }
    else if (d.tipo === 'comando') {
      // Un comando a media pregunta la termina (y deja el nombre sin poner).
      if (pregunta) {
        terminarPregunta();
        if (nombrando) {
          var n = nombrando;
          cerrarNombre();
          if (d.accion !== 'callar') { hablar(sinCambio(n)); }
        }
        cerrarDestino();
      } else if (d.accion === 'callar') { terminarPregunta(); }
      if (comandosVoz[d.accion]) { comandosVoz[d.accion](); }
    }
    else if (d.tipo === 'respuesta') { alResponder(d); }
    else if (d.tipo === 'no_entendi') { alNoEntender(); }
    else if (!vista) { return; }
    else if (d.tipo === 'estado') { ponerEstado(d); }
    else if (d.tipo === 'objetos') { ponerObjetos(d); }
    // Avisos en fila; los urgentes cortan lo que se esté diciendo.
    else if (d.tipo === 'decir') { hablar(d.texto, { interrumpir: !!d.urgente, id: d.id, urgente: !!d.urgente }); }
    else if (d.tipo === 'texto') { ponerTexto(d); }
    else if (d.tipo === 'destinos') { ponerDestinos(d.lista); }
    else if (d.tipo === 'destino') { ponerDestino(d); }
  };
  fuente.onerror = function () {
    if (vista) { ponerEstado({ texto: 'Sin conexión con el servidor', error: true }); }
  };
  if (vista) { document.getElementById('video').src = '/video.mjpg?modulo=' + modulo; }

  var btnVoz = document.getElementById('btn-voz');
  if (btnVoz) { btnVoz.addEventListener('click', function () { alternarVoz(); }); }

  // Al llegar a una pantalla con tecla o voz, se dice cuál es.
  var llegada = false;
  try {
    if (sessionStorage.getItem('vs_anunciar')) {
      sessionStorage.removeItem('vs_anunciar');
      llegada = true;
    }
  } catch (e) {}
  var h2 = document.querySelector('.ph h2');
  if (llegada && h2 && !docsPagina) { hablar(h2.textContent + '.'); }

  if (docsPagina) {
    cargarDocs().then(function (lista) {
      if (lista.length) {
        var primera = document.querySelector('.docrow');
        if (primera) { primera.focus({ preventScroll: true }); }
      }
      if (!llegada) { return; }
      hablar('Mis documentos. ' + (lista.length === 0 ? 'Todavía no hay documentos guardados.'
        : (lista.length === 1 ? 'Tienes un documento.' : 'Tienes ' + lista.length + ' documentos.') +
          ' Usa las flechas para elegir uno, Enter para leerlo y N para ponerle nombre.'));
    });
  }

  // ---------- Elegir destino: por voz (pregunta) o con teclado (lista) ----------
  function irAObjeto(nombre) {
    nombre = normalizarDestino(nombre);
    if (!nombre) { return; }
    orden('ir:' + nombre);
  }

  // "a la puerta" -> "la puerta" (el módulo entiende artículos y plurales).
  function normalizarDestino(t) {
    return (t || '').toLowerCase().replace(/[^a-záéíóúüñ ]/g, ' ')
      .split(/\s+/).filter(Boolean).join(' ').replace(/^(a|al)\s+/, '').slice(0, 30).trim();
  }

  function preguntarDestino() {
    if (!destinos.length) { hablar('Espera a que el modo guía esté listo.'); return; }
    var frases = [];
    destinos.forEach(function (n) {
      frases.push(n, 'a la ' + n, 'al ' + n, 'la ' + n, 'el ' + n);
    });
    var porVoz = preguntar('¿A dónde te llevo? Di el objeto, por ejemplo: a la puerta.', frases, irAObjeto, {
      cancelar: function () { hablar('Cancelado.'); },
      vencer: function () { hablar('No escuché a dónde ir. Puedes presionar I para elegirlo de una lista.'); }
    });
    if (!porVoz) { abrirDestino(); }
  }

  function abrirDestino() {
    var f = document.getElementById('form-destino');
    if (!f) { hablar('Eso solo funciona en el modo guía.'); return; }
    if (!destinos.length) { hablar('Espera a que el modo guía esté listo.'); return; }
    f.hidden = false;
    var sel = document.getElementById('sel-destino');
    sel.focus();
    hablar('¿A dónde te llevo? Elige con las flechas y presiona Enter. Escape para cancelar.');
  }

  function cerrarDestino() {
    var f = document.getElementById('form-destino');
    if (!f || f.hidden) { return; }
    f.hidden = true;
    var b = document.querySelector('[data-accion="ir"]');
    if (b) { b.focus({ preventScroll: true }); }
  }

  (function () {
    var f = document.getElementById('form-destino');
    if (!f) { return; }
    var sel = document.getElementById('sel-destino');
    function elegir(e) {
      if (e) { e.preventDefault(); }
      var nombre = sel.value;
      cerrarDestino();
      irAObjeto(nombre);
    }
    f.addEventListener('submit', elegir);
    sel.addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { elegir(e); }
      else if (e.key === 'Escape') { e.preventDefault(); cerrarDestino(); hablar('Cancelado.'); }
    });
    // Con lector de pantalla él lee cada opción; si no, se dice en voz alta.
    sel.addEventListener('change', function () { if (conf.voz) { hablar(sel.value); } });
    f.querySelector('[data-cerrar]').addEventListener('click', function () { cerrarDestino(); hablar('Cancelado.'); });
  })();

  var acciones = {
    capturar: function () { orden('capturar'); },
    describir: function () { orden('describir'); },
    guiar: function () { orden(guiando ? 'no_guiar' : 'guiar'); },
    donde: function () { orden('donde'); },
    ir: function () { abrirDestino(); },
    'cancelar-ir': function () { orden('cancelar_ir'); },
    detectar: function () { orden(pausado ? 'reanudar' : 'pausar'); },
    'capturar-texto': function () {
      var b = document.querySelector('[data-accion="capturar-texto"]');
      if (b.disabled) { hablar('Todavía estoy leyendo el documento.'); return; }
      b.disabled = true;
      document.getElementById('texto-nota').textContent = 'Leyendo el documento…';
      orden('capturar');
    },
    nombrar: nombrarActual,
    buscar: abrirBuscar,
    leer: function () {
      if (docsPagina) {
        if (elegido) { leerDoc(elegido.id); } else { hablar('Primero elige un documento con las flechas.'); }
        return;
      }
      var t = document.getElementById('texto-reconocido');
      if (!t || !t.dataset.lleno) {
        hablar('Todavía no hay texto. Presiona C para capturar un documento.');
        return;
      }
      hablar(t.textContent, { larga: true });
    }
  };

  document.querySelectorAll('[data-accion]').forEach(function (b) {
    b.addEventListener('click', function () { acciones[b.dataset.accion](); });
  });

  // Ajustes (solo existen en la pantalla de Configuración)
  document.querySelectorAll('[data-conf]').forEach(function (el) {
    var k = el.dataset.conf;
    if (el.type === 'checkbox') { el.checked = !!conf[k]; } else { el.value = conf[k]; }
    el.addEventListener('change', function () {
      conf[k] = el.type === 'checkbox' ? el.checked : el.value;
      guardar(); aplicar();
      hablar('Ajuste guardado.');
    });
  });
  aplicar();

  // Atajos de teclado
  var vistas = { '1': 'ini', '2': 'det', '3': 'txt', '4': 'cfg', '5': 'doc', '6': 'gui' };
  var teclaAccion = { c: ['capturar', 'capturar-texto', 'describir'], d: ['detectar'], l: ['leer'], a: ['guiar'], p: ['donde'] };
  var flechas = { arrowdown: 1, arrowup: -1, home: 'inicio', end: 'fin' };
  document.addEventListener('keydown', function (e) {
    if (e.ctrlKey || e.altKey || e.metaKey) { return; }
    var tag = (e.target.tagName || '').toLowerCase();
    if (tag === 'input' || tag === 'select' || tag === 'textarea') { return; }
    var k = e.key.toLowerCase();
    if (docsPagina && flechas[k] !== undefined) { e.preventDefault(); moverEnLista(flechas[k]); }
    else if (k === 'n') { e.preventDefault(); nombrarActual(); }
    else if (k === 'b') { e.preventDefault(); abrirBuscar(); }
    else if (esGuia && k === 'i') { e.preventDefault(); abrirDestino(); }
    else if (esGuia && k === 'x') { e.preventDefault(); orden('cancelar_ir'); }
    else if (vistas[k]) { irA(vistas[k]); }
    else if (k === 'q') { irA('ini'); }
    else if (k === 's') { callar(); }
    else if (k === 'v') { e.preventDefault(); alternarVoz(); }
    else if (k === 'h') {
      hablar('Atajos: 1 Inicio, 2 Detector de objetos, 3 Texto, 4 Configuración, 5 Mis documentos, 6 Modo guía. Q regresa al inicio. S calla la voz. V activa o desactiva los comandos de voz. N pone nombre al documento. En el detector, C captura y D pausa o reanuda. En el modo guía, I te lleva a un objeto y X lo cancela, A enciende o apaga la guía de camino, P dice por dónde ir, C describe lo que hay al frente con su distancia y D pausa o reanuda. En texto, C captura, L lee en voz alta y B busca un documento guardado. En Mis documentos, las flechas eligen un documento y Enter o L lo lee.');
    } else if (teclaAccion[k]) {
      for (var i = 0; i < teclaAccion[k].length; i++) {
        var b = document.querySelector('[data-accion="' + teclaAccion[k][i] + '"]');
        if (b) { b.click(); break; }
      }
    }
  });
})();
