/**
 * Widgets del escritorio KRK-9 ("attach in screen").
 *
 * Cada tarjeta que tenga un proceso vivo puede mostrar su widget flotante:
 *   - radio   → anterior, play, stop, siguiente, silenciar y canción actual.
 *   - charts  → mini gráfico del valor que elijas (p.ej. IBM), refrescándose.
 *   - notifications → avisos nuevos (correos, noticias, YouTube).
 *
 * Se eligen en /widgets (o desde el panel de cada página) y se apagan con su ✕;
 * el radio también se enciende/apaga desde el botón pequeño 🔊 de la barra.
 * Persistencia: localStorage 'krk9_desktop_widgets'.
 */
(function () {
    const KEY = 'krk9_desktop_widgets';
    const DEFAULTS = { radio: false, charts: false, notifications: false, assistant: true };
    let config = { ...DEFAULTS };
    try { config = { ...DEFAULTS, ...JSON.parse(localStorage.getItem(KEY) || '{}') }; } catch (e) {}

    function save() {
        try { localStorage.setItem(KEY, JSON.stringify(config)); } catch (e) {}
        document.dispatchEvent(new CustomEvent('krk9:widgetschange', { detail: { ...config } }));
    }

    function styles() {
        if (document.getElementById('kdw-styles')) return;
        const s = document.createElement('style');
        s.id = 'kdw-styles';
        s.textContent = `
          .kdw-stack { position: static; z-index: 990; }
          .kdw { background: rgba(16,21,43,.97); border: 1px solid #3b4275; border-radius: 12px;
                 box-shadow: 0 10px 28px rgba(0,0,0,.45); color: #dbe2ff; width: 260px;
                 font-family: Inter, system-ui, sans-serif; font-size: .78rem; overflow: hidden;
                 position: fixed; z-index: 990; touch-action: none; }
          .kdw.dragging { box-shadow: 0 16px 40px rgba(0,0,0,.6); border-color: #5865f2; opacity: .96; }
          .kdw-head { display: flex; align-items: center; gap: 6px; padding: 7px 10px;
                      background: rgba(88,101,242,.12); border-bottom: 1px solid #2a3157;
                      font-weight: 700; font-size: .7rem; text-transform: uppercase; letter-spacing: .05em; color: #9aa4c0;
                      cursor: grab; user-select: none; }
          .kdw-head:active { cursor: grabbing; }
          .kdw-head .x { margin-left: auto; background: none; border: none; color: #889; cursor: pointer; font-size: .8rem; }
          .kdw-head .x:hover { color: #f2a5b0; }
          .kdw-body { padding: 9px 10px; }
          .kdw-now { display: flex; gap: 8px; align-items: center; margin-bottom: 7px; }
          .kdw-now img { width: 38px; height: 38px; border-radius: 6px; object-fit: cover; background: #0f0f1a; }
          .kdw-now .t { font-weight: 600; font-size: .76rem; line-height: 1.25;
                        display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
          .kdw-now .a { color: #7b84a3; font-size: .68rem; margin-top: 2px; }
          /* Controles alargados; icono centrado con flex en un área fija. */
          .kdw-ctl { display: flex; gap: 4px; justify-content: stretch; align-items: stretch;
                     background: #0b0f1e; border: 1px solid #2a2a4a; border-radius: 12px; padding: 4px; }
          .kdw-ctl button { flex: 1; min-width: 0; height: 25px; padding: 0 5px;
                            background: linear-gradient(180deg, #1b2240 0%, #131830 100%);
                            border: 1px solid #333d6b; color: #dbe2ff;
                            border-radius: 9px; cursor: pointer; font-size: .74rem; line-height: 1;
                            display: inline-flex; align-items: center; justify-content: center;
                            box-shadow: inset 0 1px 0 rgba(255,255,255,.07), 0 1px 3px rgba(0,0,0,.35);
                            transition: background .15s, border-color .15s, box-shadow .1s; }
          .kdw-ctl button.main { flex: 1.6; color: #fff;
                                 background: linear-gradient(180deg, #6b77f7 0%, #5865f2 55%, #4a56d6 100%);
                                 border-color: #6f7af8;
                                 box-shadow: inset 0 1px 0 rgba(255,255,255,.22), 0 2px 8px rgba(88,101,242,.4); }
          .kdw-ctl button svg { width: 12px; height: 12px; display: block; }
          .kdw-ctl button.main svg { width: 14px; height: 14px; }
          .kdw-ctl button:hover { border-color: #5865f2; }
          .kdw-ctl button:active { box-shadow: inset 0 2px 4px rgba(0,0,0,.5); transform: translateY(1px); }
          .kdw-ctl button.muted { color: #f2a5b0; border-color: #6b2233; }
          .kdw-ctl button.on { color: #8fb3ff; border-color: #5865f2; background: rgba(88,101,242,.18); }
          .kdw canvas { width: 100%; height: 64px; display: block; background: #0b0f1e; border-radius: 8px; }
          .kdw-chart-meta { display: flex; justify-content: space-between; margin-top: 5px; color: #7b84a3; font-size: .68rem; }
          .kdw-chart-meta b { color: #dbe2ff; }
          .kdw select { width: 100%; background: #0f0f1a; color: #ccc; border: 1px solid #2a2a4a;
                        border-radius: 6px; padding: 3px 5px; font-size: .7rem; margin-bottom: 6px; }
          .kdw-item { display: flex; gap: 6px; padding: 5px 4px; border-bottom: 1px solid #1f2542; cursor: pointer; }
          .kdw-item:last-child { border-bottom: none; }
          .kdw-item:hover { background: #1a2038; }
          .kdw-item .g { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
          .kdw-item .m { color: #6f7896; font-size: .66rem; flex-shrink: 0; }
          .kdw-empty { color: #6f7896; padding: 6px 2px; }
        `;
        document.head.appendChild(s);
    }

    let stack = null;
    function mount() {
        styles();
        if (!stack) {
            stack = document.createElement('div');
            stack.className = 'kdw-stack';
            stack.id = 'kdw-stack';
            document.body.appendChild(stack);
        }
    }

    // ─── Posiciones movibles ──────────────────────────────────
    const POS_KEY = 'krk9_desktop_widget_pos';
    const ORDER = ['radio', 'charts', 'notifications'];
    function readPositions() {
        try { return JSON.parse(localStorage.getItem(POS_KEY) || '{}') || {}; } catch (e) { return {}; }
    }
    function writePositions(p) {
        try { localStorage.setItem(POS_KEY, JSON.stringify(p)); } catch (e) {}
    }
    function defaultPos(id) {
        const w = 260, h = 200;
        const i = Math.max(0, ORDER.indexOf(id));
        const top = Math.max(70, window.innerHeight - 86 - (i + 1) * (h + 10) + (ORDER.length - 1 - i) * 0);
        return { left: Math.max(8, window.innerWidth - w - 14), top };
    }
    function place(el, id) {
        const saved = readPositions()[id];
        const pos = saved || defaultPos(id);
        el.style.left = clamp(pos.left, 0, window.innerWidth - 60) + 'px';
        el.style.top = clamp(pos.top, 0, window.innerHeight - 40) + 'px';
    }
    function clamp(v, a, b) { return Math.min(Math.max(Number(v) || 0, a), Math.max(a, b)); }

    function makeDraggable(el, id) {
        const head = el.querySelector('.kdw-head');
        place(el, id);
        head.addEventListener('pointerdown', (e) => {
            if (e.target.closest('button')) return;  // el ✕ no arrastra
            const r = el.getBoundingClientRect();
            const dx = e.clientX - r.left, dy = e.clientY - r.top;
            el.classList.add('dragging');
            try { head.setPointerCapture(e.pointerId); } catch (err) { /* puntero sintético o ya liberado */ }
            const move = (ev) => {
                el.style.left = clamp(ev.clientX - dx, 0, window.innerWidth - 100) + 'px';
                el.style.top = clamp(ev.clientY - dy, 0, window.innerHeight - 36) + 'px';
            };
            const up = () => {
                el.classList.remove('dragging');
                head.removeEventListener('pointermove', move);
                head.removeEventListener('pointerup', up);
                head.removeEventListener('pointercancel', up);
                const p = readPositions();
                p[id] = { left: parseInt(el.style.left, 10), top: parseInt(el.style.top, 10) };
                writePositions(p);
            };
            head.addEventListener('pointermove', move);
            head.addEventListener('pointerup', up);
            head.addEventListener('pointercancel', up);
        });
    }

    function panel(id, title, icon) {
        let el = document.getElementById('kdw-' + id);
        if (!el) {
            el = document.createElement('div');
            el.className = 'kdw';
            el.id = 'kdw-' + id;
            el.innerHTML = `<div class="kdw-head">${icon} ${title}
                <button class="x" title="Apagar widget" data-off="${id}">✕</button></div>
                <div class="kdw-body"></div>`;
            stack.appendChild(el);
            makeDraggable(el, id);
            el.querySelector('[data-off]').addEventListener('click', () => toggle(id, false));
        }
        return el.querySelector('.kdw-body');
    }

    function remove(id) {
        const el = document.getElementById('kdw-' + id);
        if (el) el.remove();
    }

    function toggle(id, on) {
        config[id] = on === undefined ? !config[id] : !!on;
        save();
        if (id === 'assistant') {
            // El loro no es un panel: se muestra o se quita directamente.
            document.body.classList.toggle('krk9-no-fab', !config.assistant);
            if (!config.assistant) {
                const fab = document.getElementById('krk9-fab');
                if (fab) fab.remove();
            } else if (!document.getElementById('krk9-fab')) {
                // Vuelve a montar el FAB sin recargar la página.
                const s = document.createElement('script');
                s.src = '/static/krk9_widget.js?remount=' + Date.now();
                document.body.appendChild(s);
            }
            return;
        }
        if (config[id]) build(id); else remove(id);
    }

    function build(id) {
        mount();
        if (id === 'radio') buildRadio();
        if (id === 'charts') buildCharts();
        if (id === 'notifications') buildNotifications();
        if (id === 'assistant') buildAssistantWidget();
    }

    // El loro del asistente: no es un panel, solo el botón flotante.
    function buildAssistantWidget() {
        if (!document.body.classList.contains('krk9-no-fab')) document.body.classList.add('krk9-want-fab');
    }

    // ─── Radio ─────────────────────────────────────────────────
    let radioState = null, player = null, ytReady = false, current = null;
    const YT_API = 'https://www.youtube.com/iframe_api';

    // Iconos SVG: misma geometría y caja para todos, así el centrado es exacto.
    const SVG_ICONS = {
        prev: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="5" y="5" width="2.5" height="14" rx="1"/><path d="M20 5v14L8 12z"/></svg>',
        play: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M8 4.5v15L20 12z"/></svg>',
        pause: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6.5" y="5" width="4" height="14" rx="1"/><rect x="13.5" y="5" width="4" height="14" rx="1"/></svg>',
        stop: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><rect x="6" y="6" width="12" height="12" rx="2"/></svg>',
        next: '<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M4 5v14l12-7z"/><rect x="16.5" y="5" width="2.5" height="14" rx="1"/></svg>',
        shuffle: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 7h3l10 10h3"/><path d="M4 17h3L17 7h3"/><path d="M17 4l3 3-3 3"/><path d="M17 14l3 3-3 3"/></svg>',
    };
    const svgIcon = (name) => SVG_ICONS[name] || '';

    function buildRadio() {
        const body = panel('radio', 'Radio', '📻');
        body.innerHTML = `
          <div class="kdw-now"><img id="kdw-r-thumb" alt="">
            <div style="min-width:0"><div class="t" id="kdw-r-title">Sin canción</div>
            <div class="a" id="kdw-r-artist"></div></div></div>
          <div class="kdw-ctl">
            <button id="kdw-r-prev" title="Anterior" aria-label="Anterior">${svgIcon('prev')}</button>
            <button id="kdw-r-play" class="main" title="Reproducir / pausa" aria-label="Reproducir o pausar">${svgIcon('play')}</button>
            <button id="kdw-r-stop" title="Detener" aria-label="Detener">${svgIcon('stop')}</button>
            <button id="kdw-r-next" title="Siguiente" aria-label="Siguiente">${svgIcon('next')}</button>
            <button id="kdw-r-shuffle" title="Reproducción aleatoria" aria-label="Reproducción aleatoria">${svgIcon('shuffle')}</button>
          </div>
          <div id="kdw-r-holder" style="width:0;height:0;overflow:hidden"><div id="kdw-r-player"></div></div>`;
        document.getElementById('kdw-r-play').addEventListener('click', async () => {
            if (ensureBg()) {
                const bus = bgBus();
                if (bus.available) {
                    bus.send({ type: current && document.getElementById('kdw-r-play').innerHTML.includes('M6.5') ? 'pause' : 'play' });
                    return;
                }
            }
            if (!ytReady) return;
            if (!current) {
                await loadRadioState();          // lo que está puesto en el servidor
                if (!current) { playIndex(0, true); return; }
            }
            try {
                const st = player.getPlayerState();
                if (st === 1) { player.pauseVideo(); report({ playing: false }); }
                else if (st === -1 || st === 5 || st === 0) {
                    // Nada cargado: carga la canción y arranca.
                    player.loadVideoById(current.id);
                    player.setVolume(savedVolume());
                    report({ track: current, playing: true });
                } else resumeOrPlay();
            } catch (err) { resumeOrPlay(); }
        });
        document.getElementById('kdw-r-stop').addEventListener('click', () => {
            if (ytReady) player.stopVideo();
            document.getElementById('kdw-r-play').innerHTML = svgIcon('play');
            report({ playing: false, position: 0 });
        });
        document.getElementById('kdw-r-next').addEventListener('click', () => {
            const bus = bgBus();
            if (ensureBg() && bus.available) { bus.send({ type: 'next' }); return; }
            nextTrack();
        });
        document.getElementById('kdw-r-prev').addEventListener('click', () => {
            const bus = bgBus();
            if (ensureBg() && bus.available) { bus.send({ type: 'prev' }); return; }
            prevTrack();
        });
        const shuffleBtn = document.getElementById('kdw-r-shuffle');
        shuffleBtn.addEventListener('click', () => setShuffle(!isShuffle()));
        syncShuffleBtn();
        if (!window.YT || !window.YT.Player) {
            if (!document.getElementById('kdw-yt-api')) {
                const s = document.createElement('script');
                s.id = 'kdw-yt-api'; s.src = YT_API;
                document.head.appendChild(s);
            }
            window.onYouTubeIframeAPIReady = () => initRadioPlayer();
        } else initRadioPlayer();
        loadRadioState();
        wireBackground();
    }

    // ─── Radio de fondo (ventana permanente) ──────────────────
    // Si la ventana /radio-bg está abierta (o se abre desde aquí), ella manda:
    // el sonido no se corta al cambiar de página. Si no, el widget reproduce.
    function bgBus() { return window.KRK9RadioBus || null; }
    let bgAvailable = false;
    function wireBackground() {
        const bus = bgBus();
        if (!bus) return;
        bus.onState((s) => {
            bgAvailable = true;
            if (!s || !s.track) return;
            current = s.track;
            renderRadioNow(current);
            const b = document.getElementById('kdw-r-play');
            if (b) b.innerHTML = svgIcon(s.playing ? 'pause' : 'play');
            // La ventana de fondo es la que suena: el reproductor local se calla
            // para que no haya audio duplicado.
            try { if (ytReady && player) player.pauseVideo(); } catch (err) {}
        });
        // Sondeo breve: si la ventana ya estaba abierta, responde enseguida.
        let tries = 0;
        const t = setInterval(() => {
            bus.send({ type: 'who' });
            if (++tries > 4) clearInterval(t);
        }, 700);
    }
    function ensureBg() {
        const bus = bgBus();
        if (!bus) return false;
        if (!bus.available) {
            const w = bus.ensure();
            if (!w || w.closed) return false;
        }
        return true;
    }

    // La corneta de la barra silencia temporalmente todo (la radio sigue encendida).
    // Al quitar el silencio se reanuda la reproducción si estaba sonando.
    // ─── Silencio temporal (corneta de la barra) ─────────────
    // No se usa mute() del iframe: tras desmutear, YouTube a veces deja el
    // reproductor muerto. En su lugar se BAJA EL VOLUMEN a 0 y se sube al
    // quitar el silencio, reanudando la reproducción si estaba sonando.
    const isActiveState = (s) => s === 1 || s === 3;  // PLAYING o BUFFERING
    const VOL_KEY = 'krk9_radio_volume';
    function savedVolume() {
        try {
            const v = JSON.parse(localStorage.getItem(VOL_KEY) || 'null');
            return typeof v === 'number' && v > 0 ? v : 80;
        } catch (e) { return 80; }
    }
    let wantPlaying = false;   // reproducción deseada mientras dura el silencio

    function parkCurrent() {
        // Deja el vídeo cargado en su minuto exacto y en pausa (listo para play).
        try {
            if (!current) return;
            const pos = Math.floor(player.getCurrentTime() || 0);
            player.loadVideoById({ videoId: current.id, startSeconds: pos });
            player.pauseVideo();
        } catch (err) {}
    }

    document.addEventListener('krk9:radiomute', (e) => {
        const muted = !!(e.detail && e.detail.muted);
        // El silencio se maneja solo desde la corneta del dashboard.
        if (ytReady && player) {
            try {
                if (muted) {
                    wantPlaying = isActiveState(player.getPlayerState());
                    player.setVolume(0);
                } else {
                    player.setVolume(savedVolume());
                    if (wantPlaying) player.playVideo();
                    wantPlaying = false;
                }
            } catch (err) {}
        }
        try { localStorage.setItem('krk9_radio_muted', JSON.stringify(muted)); } catch (err) {}
    });

    // Botón play del widget: si el reproductor estaba en silencio por la corneta,
    // primero se quita el silencio; si el iframe no responde, recarga y reproduce.
    function resumeOrPlay() {
        let muted = false;
        try { muted = !!JSON.parse(localStorage.getItem('krk9_radio_muted') || 'false'); } catch (e) {}
        if (muted) {
            try { localStorage.setItem('krk9_radio_muted', 'false'); } catch (e) {}
            document.dispatchEvent(new CustomEvent('krk9:radiomute', { detail: { muted: false } }));
        }
        try {
            const st = player.getPlayerState();
            if (st === 1) { player.pauseVideo(); }
            else if (st === 2 || st === 5 || st === 0) { player.playVideo(); }
            else { player.setVolume(savedVolume()); player.playVideo(); }
        } catch (err) { parkCurrent(); }
    }

    function initRadioPlayer() {
        if (ytReady || !document.getElementById('kdw-r-player')) return;
        player = new YT.Player('kdw-r-player', {
            height: '1', width: '1', videoId: '',
            playerVars: { playsinline: 1 },
            events: {
                onReady: () => { ytReady = true; if (radioState && radioState.current) applySaved(); },
                onStateChange: (e) => {
                    const b = document.getElementById('kdw-r-play');
                    if (e.data === YT.PlayerState.ENDED) nextTrack();
                    if (e.data === YT.PlayerState.PLAYING && b) { b.innerHTML = svgIcon('pause'); b.title = 'Pausa'; }
                    if (e.data === YT.PlayerState.PAUSED && b) { b.innerHTML = svgIcon('play'); b.title = 'Reproducir'; }
                },
            },
        });
    }

    async function loadRadioState(sync = false) {
        let next;
        try {
            next = await (await fetch('/api/radio/state')).json();
        } catch (e) { next = { stations: [], active: '', current: {} }; }
        const prevId = current && current.id;
        radioState = next;
        const st = (radioState.stations || []).find(s => s.id === radioState.active) || (radioState.stations || [])[0];
        current = (radioState.current && radioState.current.track) || (st && st.tracks && st.tracks[0]) || null;
        curIndex = Math.max(0, ((st && st.tracks) || []).findIndex(t => current && t.id === current.id));
        renderRadioNow(current);
        // Cambio hecho en otra vista (/radio, otra pestaña): se copia aquí.
        if (sync && current && ytReady) {
            const c = radioState.current || {};
            if (current.id !== prevId) player.loadVideoById(current.id);
            if (c.playing) { player.setVolume(savedVolume()); player.playVideo(); }
            else if (current.id !== prevId) player.pauseVideo();
            const b = document.getElementById('kdw-r-play');
            if (b) b.innerHTML = svgIcon(c.playing ? 'pause' : 'play');
        }
    }

    // Sincronización entre vistas: 'storage' entre pestañas y 'krk9:radiosync'
    // dentro de la misma (storage no dispara en la pestaña que escribe).
    const onSync = (msg) => {
        if (!msg || msg.from === 'widget') return;
        if (document.getElementById('kdw-radio')) loadRadioState(true);
    };
    window.addEventListener('storage', (e) => {
        if (e.key === 'krk9_radio_sync') {
            try { onSync(JSON.parse(e.newValue || '{}')); } catch (err) {}
        }
    });
    document.addEventListener('krk9:radiosync', (e) => onSync(e.detail));

    function renderRadioNow(t) {
        const thumb = document.getElementById('kdw-r-thumb');
        if (!thumb) return;
        thumb.src = (t && t.thumb) || '';
        document.getElementById('kdw-r-title').textContent = (t && t.title) || 'Sin canción';
        document.getElementById('kdw-r-artist').textContent = (t && t.artist) || '';
    }

    function applySaved() {
        const c = (radioState.current || {});
        if (c.track) {
            player.loadVideoById(c.track.id);
            if (!c.playing) player.pauseVideo();
            if (c.muted) player.mute();
        }
    }

    const activeStation = () => (radioState && radioState.stations.find(s => s.id === radioState.active)) || null;
    let curIndex = 0;
    function playIndex(i, user) {
        const st = activeStation();
        const tracks = (st && st.tracks) || [];
        if (!tracks.length) return;
        curIndex = Math.max(0, Math.min(i, tracks.length - 1));
        current = tracks[curIndex];
        renderRadioNow(current);
        if (ytReady) {
            player.loadVideoById(current.id);
            if (!user) player.pauseVideo();
        }
        report({ track: current, playing: !!user });
    }
    // ─── Reproducción aleatoria ──────────────────────────────
    const SHUF_KEY = 'krk9_radio_shuffle';
    function isShuffle() {
        try { return !!JSON.parse(localStorage.getItem(SHUF_KEY) || 'false'); } catch (e) { return false; }
    }
    function setShuffle(on) {
        try { localStorage.setItem(SHUF_KEY, JSON.stringify(!!on)); } catch (e) {}
        syncShuffleBtn();
        document.dispatchEvent(new CustomEvent('krk9:shuffle', { detail: { on: !!on } }));
    }
    function syncShuffleBtn() {
        const b = document.getElementById('kdw-r-shuffle');
        if (!b) return;
        const on = isShuffle();
        b.classList.toggle('on', on);
        b.title = on ? 'Aleatorio: activado' : 'Reproducción aleatoria';
    }
    function randomIndex(len) {
        if (len <= 1) return 0;
        let i = curIndex;
        while (i === curIndex) i = Math.floor(Math.random() * len);
        return i;
    }
    function realIndex() {
        const st = activeStation();
        const tracks = (st && st.tracks) || [];
        const i = current ? tracks.findIndex(t => t.id === current.id) : -1;
        return i >= 0 ? i : curIndex;
    }
    function nextTrack() {
        const st = activeStation();
        const len = ((st && st.tracks) || []).length;
        playIndex(isShuffle() && len > 1 ? randomIndex(len) : realIndex() + 1, true);
    }
    function prevTrack() { playIndex(realIndex() - 1, true); }
    async function report(body) {
        try {
            await fetch('/api/radio/current', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
            const msg = { at: Date.now(), from: 'widget', ...body };
            localStorage.setItem('krk9_radio_sync', JSON.stringify(msg));
            document.dispatchEvent(new CustomEvent('krk9:radiosync', { detail: msg }));
        } catch (e) {}
    }

    // ─── Charts ────────────────────────────────────────────────
    const CHART_KEY = 'krk9_widget_chart';
    function buildCharts() {
        const body = panel('charts', 'Mercado', '📈');
        let saved = { symbol: 'IBM', range: '1d', interval: '60m' };
        try { saved = { ...saved, ...JSON.parse(localStorage.getItem(CHART_KEY) || '{}') }; } catch (e) {}
        body.innerHTML = `
          <select id="kdw-c-symbol"></select>
          <canvas id="kdw-c-canvas" width="480" height="128"></canvas>
          <div class="kdw-chart-meta"><span id="kdw-c-name"></span><b id="kdw-c-price"></b></div>`;
        fetch('/api/charts/symbols').then(r => r.json()).then(d => {
            const sel = document.getElementById('kdw-c-symbol');
            sel.innerHTML = (d.symbols || [{ symbol: 'IBM', name: 'IBM' }])
                .map(s => `<option value="${s.symbol}">${s.name || s.symbol}</option>`).join('');
            sel.value = saved.symbol;
            sel.addEventListener('change', () => { saved.symbol = sel.value; persistChart(); loadChart(saved); });
        }).catch(() => {});
        loadChart(saved);

        function persistChart() { try { localStorage.setItem(CHART_KEY, JSON.stringify(saved)); } catch (e) {} }

        async function loadChart(cfg) {
            const price = document.getElementById('kdw-c-price');
            const name = document.getElementById('kdw-c-name');
            if (name) name.textContent = (cfg.symbol || '') + ' · ' + (cfg.range || '');
            try {
                const d = await (await fetch(`/api/charts/quote?symbol=${encodeURIComponent(cfg.symbol)}&range=${cfg.range}&interval=${cfg.interval}`)).json();
                if (!d.ok) throw new Error(d.error);
                drawChart(d.data);
                price.textContent = (d.data.price != null ? d.data.price.toFixed(2) : '') + ' ' + (d.data.currency || '');
            } catch (e) {
                if (price) price.textContent = 'sin datos';
                drawChart({ close: [] });
            }
        }

        function drawChart(data) {
            const cv = document.getElementById('kdw-c-canvas');
            const ctx = cv.getContext('2d');
            const W = cv.width, H = cv.height;
            ctx.clearRect(0, 0, W, H);
            const closes = (data.close || []).filter(v => v != null);
            if (!closes || closes.length < 2) {
                ctx.fillStyle = '#6f7896'; ctx.font = '14px Inter, sans-serif';
                ctx.fillText('Sin datos', 10, 22); return;
            }
            const min = Math.min(...closes), max = Math.max(...closes);
            const span = max - min || 1;
            const pts = closes.map((v, i) => [4 + i * (W - 8) / (closes.length - 1), H - 6 - (v - min) / span * (H - 12)]);
            const up = closes[closes.length - 1] >= closes[0];
            const color = up ? '#2ecc71' : '#e74c3c';
            const grad = ctx.createLinearGradient(0, 0, 0, H);
            grad.addColorStop(0, up ? 'rgba(46,204,113,.35)' : 'rgba(231,76,60,.35)');
            grad.addColorStop(1, 'rgba(0,0,0,0)');
            ctx.beginPath();
            pts.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
            ctx.strokeStyle = color; ctx.lineWidth = 1.6; ctx.stroke();
            ctx.lineTo(pts[pts.length - 1][0], H); ctx.lineTo(pts[0][0], H); ctx.closePath();
            ctx.fillStyle = grad; ctx.fill();
        }
        setInterval(() => loadChart(saved), 60_000);
    }

    // ─── Notificaciones ───────────────────────────────────────
    let seenIds = new Set();
    function buildNotifications() {
        const body = panel('notifications', 'Notificaciones', '🔔');
        body.innerHTML = '<div id="kdw-n-list" class="kdw-empty">Cargando…</div>';
        try { seenIds = new Set(JSON.parse(localStorage.getItem('krk9_notif_seen') || '[]')); } catch (e) {}
        refreshNotifications(true);
        setInterval(() => refreshNotifications(false), 120_000);
    }

    async function refreshNotifications(first) {
        const list = document.getElementById('kdw-n-list');
        if (!list) return;
        const items = [];
        try {
            const m = await (await fetch('/api/mail/list?mailbox=inbox&page_size=8')).json();
            (m.messages || m.envelopes || []).slice(0, 6).forEach(e => items.push({
                id: 'mail:' + e.id, icon: '📧', title: e.subject || '(sin asunto)', meta: 'Correo',
                href: '/mail',
            }));
        } catch (e) {}
        try {
            const n = await (await fetch('/api/news/ibbex/latest')).json();
            (n.items || n.news || []).slice(0, 4).forEach((it, i) => items.push({
                id: 'news:' + (it.link || it.title || i), icon: '📰', title: it.title || '', meta: 'Noticia',
                href: it.link || '/news',
            }));
        } catch (e) {}
        const fresh = items.filter(i => !seenIds.has(i.id));
        list.innerHTML = items.length ? items.map(i => `
          <div class="kdw-item" data-href="${escapeAttr(i.href || '')}">
            <span>${i.icon}</span><span class="g" title="${escapeAttr(i.title)}">${escapeHtml(i.title)}</span>
            <span class="m">${i.meta}</span></div>`).join('')
            : '<div class="kdw-empty">Nada nuevo por ahora.</div>';
        list.querySelectorAll('.kdw-item').forEach(el => el.addEventListener('click', () => {
            const h = el.dataset.href;
            if (h) h.startsWith('http') ? window.open(h, '_blank') : (location.href = h);
        }));
        if (!first && fresh.length) {
            const badge = document.title.startsWith('●') ? '' : '● ';
            document.title = badge + document.title;
        }
        seenIds = new Set(items.map(i => i.id));
        try { localStorage.setItem('krk9_notif_seen', JSON.stringify([...seenIds].slice(-200))); } catch (e) {}
    }

    function escapeHtml(s) { return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c])); }
    function escapeAttr(s) { return escapeHtml(s); }

    // ─── API pública ──────────────────────────────────────────
    window.KRK9Widgets = {
        toggle, config: () => ({ ...config }),
        radioPlayer: () => player,
        build: (id) => build(id),
        openSettings: () => { location.href = '/widgets'; },
    };

    function applyAll() {
        // El loro se monta antes que esto; si el asistente está apagado se quita.
        if (!config.assistant) {
            document.body.classList.add('krk9-no-fab');
            const fab = document.getElementById('krk9-fab');
            if (fab) fab.remove();
        }
        Object.keys(config).forEach(id => { if (config[id] && id !== 'assistant') build(id); });
    }
    document.addEventListener('DOMContentLoaded', applyAll);
    if (document.readyState !== 'loading') applyAll();
})();
