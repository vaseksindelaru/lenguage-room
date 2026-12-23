/**
 * Bus de la radio de fondo (KRK-9).
 *
 * La música suena en una ventana aparte (/radio-bg) que sobrevive a la
 * navegación entre páginas. Esta ayuda conecta cualquier vista (página /radio,
 * widget del escritorio) con esa ventana por BroadcastChannel:
 *
 *   KRK9RadioBus.ensure()  → abre la ventana si no existe
 *   KRK9RadioBus.send(cmd) → {type:'play'|'pause'|'stop'|'next'|'prev'|'load'|'mute', …}
 *   KRK9RadioBus.onState(fn) → fn({track, playing, muted, index})
 *   KRK9RadioBus.available → true si la ventana responde
 *
 * Si la ventana no puede abrirse (popup bloqueado o sin BroadcastChannel),
 * available queda en false y cada vista reproduce por su cuenta.
 */
(function () {
    const CHANNEL = 'krk9-radio-bg';
    const WIN_NAME = 'krk9-radio-bg';
    let bc = null;
    try { bc = 'BroadcastChannel' in window ? new BroadcastChannel(CHANNEL) : null; } catch (e) { bc = null; }

    let available = false;
    let last = null;
    let win = null;
    const listeners = [];

    if (bc) {
        bc.onmessage = (e) => {
            const d = e.data || {};
            if (d.type !== 'state') return;
            available = true;
            last = d;
            listeners.forEach(fn => { try { fn(d); } catch (err) {} });
        };
        bc.postMessage({ type: 'who' });  // pregunta si ya hay ventana abierta
    }

    function isOpen() {
        try { return win && !win.closed; } catch (e) { return false; }
    }
    function ensure() {
        if (!bc) return null;
        if (isOpen()) return win;
        // Ventana pequeña y fija; debe abrirse dentro de un clic del usuario.
        win = window.open('/radio-bg', WIN_NAME, 'width=400,height=150,menubar=no,toolbar=no,location=no,status=no');
        return win;
    }
    function closeWindow() {
        try {
            // Si esta página no abrió la ventana (p. ej. tras recargar /radio),
            // no hay referencia: se recupera por su nombre sin abrir una nueva.
            if (!win || win.closed) win = window.open('', WIN_NAME);
            if (win && !win.closed && win.location && String(win.location.href).includes('/radio-bg')) win.close();
        } catch (e) {}
        win = null; available = false; last = null;
    }
    /** Recarga la ventana de fondo abierta con la versión actual del servidor.
     *  No se puede cerrar (el navegador solo deja cerrar ventanas que abrió
     *  este mismo documento), pero sí navegarla: es la misma ventana, con el
     *  HTML nuevo. Devuelve true si se encontró. */
    function refreshWindow() {
        try {
            if (!win || win.closed) win = window.open('', WIN_NAME);
            if (!win || win.closed) return false;
            win.location.href = '/radio-bg?refresh=' + Date.now();
            available = false; last = null;
            return true;
        } catch (e) { return false; }
    }
    function send(cmd) {
        if (!bc) return false;
        bc.postMessage(cmd);
        return true;
    }
    function onState(fn) {
        listeners.push(fn);
        if (last) { try { fn(last); } catch (e) {} }
        return () => {
            const i = listeners.indexOf(fn);
            if (i >= 0) listeners.splice(i, 1);
        };
    }

    window.KRK9RadioBus = {
        ensure, send, onState, closeWindow, refreshWindow,
        get available() { return available; },
        get last() { return last; },
    };
})();
