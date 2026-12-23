/**
 * KRK-9 Floating Copilot Widget (vanilla JS, zero bundler).
 * - Un solo FAB persistente abajo a la derecha en todas las páginas.
 * - Drawer lateral compacto con contexto vivo, 3 chips, micro-misión,
 *   comandos '/', menciones '@hermes/@lila/@ibbex' con confirmación,
 *   botón [+ Eco] conectado a parrot.js y voz PTT en el idioma activo.
 */
(function () {
  if (typeof window === 'undefined' || document.getElementById('krk9-fab')) return;

  const USER_ID = 'legacy_vaclav';
  const SENT_HISTORY_KEY = 'krk9_input_history';
  const DISMISSED_MISSION_KEY = 'krk9_mission_dismissed';

  const SPEECH_LANG = {
    en: 'en-US',
    de: 'de-DE',
    es: 'es-ES',
    fr: 'fr-FR',
    pt: 'pt-PT',
    it: 'it-IT',
    cs: 'cs-CZ',
    pl: 'pl-PL',
    ru: 'ru-RU',
  };

  const SLASH_COMMANDS = [
    { cmd: '/ayuda', desc: 'Ver comandos locales' },
    { cmd: '/idioma de', desc: 'Cambiar objetivo a alemán' },
    { cmd: '/idioma en', desc: 'Cambiar objetivo a inglés' },
    { cmd: '/modo eco', desc: 'Práctica suave mezclada' },
    { cmd: '/modo inmersion', desc: 'Solo en idioma objetivo' },
    { cmd: '/modo correccion', desc: 'Priorizar mejora natural' },
    { cmd: '/modo silencio', desc: 'Sin retos ni chistes' },
    { cmd: '/lore crew', desc: 'Humor retro equilibrado' },
    { cmd: '/lore space_quest', desc: 'Más loro espacial' },
    { cmd: '/memoria', desc: 'Ver hechos guardados' },
    { cmd: '/memoria + ', desc: 'Guardar nuevo hecho' },
    { cmd: '/recados', desc: 'Ver cola del harnés' },
    { cmd: '/estado', desc: 'Preferencias y cadena LLM' },
    { cmd: '/limpiar', desc: 'Vaciar este hilo local' },
  ];

  const MENTIONS = [
    { cmd: '@hermes ', desc: 'Encolar recado para Hermes' },
    { cmd: '@lila ', desc: 'Encolar nota para Lila' },
    { cmd: '@ibbex ', desc: 'Encolar revisión para IBBEX' },
  ];

  const FAB_ICON_URL = '/static/krk9_parrot_fab.png?v=1';

  let isOpen = false;
  let lastFocus = null;
  let currentPrefs = { target_lang: 'en', mode: 'eco', lore_level: 'crew' };
  let currentChips = [];
  let loadedOnce = false;
  let inputHistory = [];
  let histIdx = -1;
  let recognition = null;
  let recording = false;

  try {
    inputHistory = JSON.parse(localStorage.getItem(SENT_HISTORY_KEY) || '[]');
  } catch (e) {
    inputHistory = [];
  }

  function escHtml(s) {
    return String(s ?? '').replace(/[&<>"']/g, c => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function buildUI() {
    const fab = document.createElement('button');
    fab.id = 'krk9-fab';
    fab.type = 'button';
    fab.title = 'KRK-9 Copiloto (Alt+K)';
    fab.setAttribute('aria-label', 'Abrir asistente KRK-9');
    fab.setAttribute('aria-expanded', 'false');
    fab.innerHTML = `<img id="krk9-fab-img" src="${FAB_ICON_URL}" alt="KRK-9" draggable="false"><span id="krk9-fab-badge">0</span>`;

    const drawer = document.createElement('aside');
    drawer.id = 'krk9-drawer';
    drawer.setAttribute('role', 'dialog');
    drawer.setAttribute('aria-label', 'Consola KRK-9');
    drawer.setAttribute('aria-hidden', 'true');
    drawer.innerHTML = `
      <div class="krk9-hd">
        <div class="krk9-hd-left">
          <img class="krk9-hd-avatar" src="${FAB_ICON_URL}" alt="">
          <span class="krk9-dot" id="krk9-dot"></span>
          <span class="krk9-title">KRK-9</span>
          <span class="krk9-mod" id="krk9-mod">…</span>
        </div>
        <div class="krk9-hd-actions">
          <select class="krk9-hd-sel" id="krk9-lang-sel" title="Idioma objetivo">
            <option value="en">EN</option>
            <option value="de">DE</option>
            <option value="es">ES</option>
            <option value="fr">FR</option>
            <option value="cs">CS</option>
          </select>
          <select class="krk9-hd-sel" id="krk9-mode-sel" title="Modo de práctica">
            <option value="eco">Eco</option>
            <option value="inmersion">Inmers.</option>
            <option value="correccion">Corr.</option>
            <option value="silencio">Silenc.</option>
          </select>
          <a class="krk9-icon-btn" href="/assistant" title="Abrir The Command Roost completo">↗</a>
          <button type="button" class="krk9-icon-btn" id="krk9-close" title="Cerrar (Esc)">×</button>
        </div>
      </div>
      <div class="krk9-chips" id="krk9-chips"></div>
      <div id="krk9-mission-slot"></div>
      <div class="krk9-msgs" id="krk9-msgs"></div>
      <div class="krk9-suggest" id="krk9-suggest"></div>
      <div class="krk9-input-row">
        <button type="button" class="krk9-mic" id="krk9-mic" title="Hablar (dictado)">🎤</button>
        <textarea id="krk9-input" rows="1" placeholder="Pregunta, /comando o @hermes…"></textarea>
        <button type="button" class="krk9-send" id="krk9-send" title="Enviar (Enter)">➤</button>
      </div>
      <div class="krk9-foot">
        <span id="krk9-status">Alt+K abre · Esc cierra · / comandos · @ recados</span>
        <span id="krk9-prov">listo</span>
      </div>
    `;

    document.body.appendChild(fab);
    document.body.appendChild(drawer);

    // El loro y su panel se insertan ya con su hoja de estilos aplicada: si no, se
    // pintan un instante con el estilo por defecto (visible, sin posición fija) y
    // luego se recolocan/esconden. Es el parpadeo que se ve al cambiar de página.
    fab.style.visibility = 'hidden';
    drawer.style.visibility = 'hidden';
    const showWhenStyled = () => {
      fab.style.visibility = '';
      drawer.style.visibility = '';
    };
    const cssLink = document.getElementById('krk9-widget-css');
    if (!cssLink) {
      showWhenStyled();
    } else {
      let done = false;
      const once = () => { if (!done) { done = true; showWhenStyled(); } };
      try { if (cssLink.sheet) once(); } catch (e) { once(); }
      if (!done) {
        cssLink.addEventListener('load', once, {once: true});
        cssLink.addEventListener('error', once, {once: true});
        // por si la hoja ya estaba cargada sin disparar el evento otra vez
        setTimeout(once, 400);
      }
    }

    // El loro es un widget más: se arrastra y recuerda su sitio (comparte la
    // clave de posiciones con los paneles del escritorio).
    const POS_KEY = 'krk9_desktop_widget_pos';
    const readPos = () => { try { return JSON.parse(localStorage.getItem(POS_KEY) || '{}') || {}; } catch (e) { return {}; } };
    const savePos = (p) => { try { localStorage.setItem(POS_KEY, JSON.stringify(p)); } catch (e) {} };
    const saved = readPos().assistant;
    let suppressClick = false;
    if (saved && typeof saved.left === 'number' && typeof saved.top === 'number') {
      fab.style.left = Math.min(Math.max(saved.left, 0), window.innerWidth - 60) + 'px';
      fab.style.top = Math.min(Math.max(saved.top, 0), window.innerHeight - 40) + 'px';
      fab.style.right = 'auto'; fab.style.bottom = 'auto';
    }
    let moved = false;
    let pendingMove = null, rafId = 0;
    fab.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 && e.pointerType === 'mouse') return;
      const r = fab.getBoundingClientRect();
      const dx = e.clientX - r.left, dy = e.clientY - r.top;
      const startX = e.clientX, startY = e.clientY;
      moved = false;
      fab.classList.add('dragging-fab');
      e.preventDefault();   // sin selección de texto ni arrastre nativo de la imagen
      // Los escuchas van en document: aunque el puntero salga del botón (o pase
      // sobre la imagen), el arrastre no se corta.
      const apply = (x, y) => {
        fab.style.left = Math.min(Math.max(x, 0), window.innerWidth - 58) + 'px';
        fab.style.top = Math.min(Math.max(y, 0), window.innerHeight - 58) + 'px';
        fab.style.right = 'auto'; fab.style.bottom = 'auto';
      };
      const move = (ev) => {
        if (!moved && Math.abs(ev.clientX - startX) + Math.abs(ev.clientY - startY) <= 3) return;
        moved = true;
        pendingMove = {x: ev.clientX - dx, y: ev.clientY - dy};
        if (rafId) return;                       // un frame como máximo por pintado
        rafId = requestAnimationFrame(() => {
          rafId = 0;
          if (!pendingMove) return;
          const {x, y} = pendingMove;
          pendingMove = null;
          apply(x, y);
        });
      };
      const up = () => {
        document.removeEventListener('pointermove', move, true);
        document.removeEventListener('pointerup', up, true);
        document.removeEventListener('pointercancel', up, true);
        if (rafId) { cancelAnimationFrame(rafId); rafId = 0; }
        // el último movimiento pendiente no se pierde: se aplica ahora
        if (pendingMove) { apply(pendingMove.x, pendingMove.y); pendingMove = null; }
        fab.classList.remove('dragging-fab');
        if (moved) {
          const p = readPos();
          p.assistant = { left: parseInt(fab.style.left, 10), top: parseInt(fab.style.top, 10) };
          savePos(p);
          suppressClick = true;   // el clic que sigue al arrastre no abre
        }
      };
      document.addEventListener('pointermove', move, true);
      document.addEventListener('pointerup', up, true);
      document.addEventListener('pointercancel', up, true);
    });

    fab.addEventListener('click', () => {
      if (suppressClick) { suppressClick = false; return; }
      toggleDrawer();
    });
    drawer.querySelector('#krk9-close').addEventListener('click', closeDrawer);
    drawer.querySelector('#krk9-send').addEventListener('click', () => sendMessage());
    drawer.querySelector('#krk9-mic').addEventListener('click', toggleVoice);
    drawer.querySelector('#krk9-lang-sel').addEventListener('change', e => updatePref({ target_lang: e.target.value }));
    drawer.querySelector('#krk9-mode-sel').addEventListener('change', e => updatePref({ mode: e.target.value }));

    const input = drawer.querySelector('#krk9-input');
    input.addEventListener('keydown', onInputKeydown);
    input.addEventListener('input', () => {
      input.style.height = 'auto';
      input.style.height = Math.min(96, input.scrollHeight) + 'px';
      renderSuggestions(input.value);
    });
  }

  function getPagePayload() {
    const extra = (window.__krk9PageContext && typeof window.__krk9PageContext === 'object')
      ? window.__krk9PageContext
      : {};
    let selection = '';
    try { selection = String(window.getSelection() || '').trim().slice(0, 400); } catch (e) {}
    return {
      path: location.pathname || '/',
      query: location.search || '',
      title: document.title || '',
      selection,
      ...extra,
    };
  }

  function setPendingBadge(n) {
    const badge = document.getElementById('krk9-fab-badge');
    if (!badge) return;
    const count = Number(n) || 0;
    badge.textContent = count > 9 ? '9+' : String(count);
    badge.classList.toggle('visible', count > 0);
  }

  function setOfflineState(offline) {
    const fab = document.getElementById('krk9-fab');
    const dot = document.getElementById('krk9-dot');
    if (fab) fab.classList.toggle('offline', !!offline);
    if (dot) dot.classList.toggle('offline', !!offline);
  }

  async function refreshContext() {
    try {
      const url = `/api/assistant/context?user_id=${encodeURIComponent(USER_ID)}`
        + `&path=${encodeURIComponent(location.pathname || '/')}`
        + `&query=${encodeURIComponent(location.search || '')}`;
      const r = await fetch(url);
      if (!r.ok) return;
      const d = await r.json();
      currentPrefs = d.prefs || currentPrefs;
      currentChips = d.chips || [];

      const modEl = document.getElementById('krk9-mod');
      if (modEl) modEl.textContent = `· ${d.summary || d.module || ''}`;

      const langSel = document.getElementById('krk9-lang-sel');
      const modeSel = document.getElementById('krk9-mode-sel');
      if (langSel && currentPrefs.target_lang) langSel.value = currentPrefs.target_lang;
      if (modeSel && currentPrefs.mode) modeSel.value = currentPrefs.mode;

      setPendingBadge(d.pending_harness || 0);
      setOfflineState(!d.llm_ready);
      renderChips(currentChips);
      renderMission(d.mission);
    } catch (e) {
      setOfflineState(true);
    }
  }

  function renderChips(chips) {
    const host = document.getElementById('krk9-chips');
    if (!host) return;
    host.innerHTML = '';
    (chips || []).slice(0, 3).forEach((c, idx) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'krk9-chip';
      btn.textContent = c.label;
      btn.title = `${c.prompt} (Alt+${idx + 1})`;
      btn.addEventListener('click', () => {
        const prompt = c.prompt || '';
        const input = document.getElementById('krk9-input');
        if (prompt.endsWith(' ')) {
          input.value = prompt;
          input.focus();
          renderSuggestions(prompt);
        } else {
          sendMessage(prompt);
        }
      });
      host.appendChild(btn);
    });
  }

  function renderMission(mission) {
    const slot = document.getElementById('krk9-mission-slot');
    if (!slot) return;
    slot.innerHTML = '';
    if (!mission || !mission.text) return;
    try {
      const dismissed = JSON.parse(sessionStorage.getItem(DISMISSED_MISSION_KEY) || '{}');
      if (dismissed[mission.id]) return;
    } catch (e) {}

    const box = document.createElement('div');
    box.className = 'krk9-mission';
    const go = document.createElement('button');
    go.type = 'button';
    go.className = 'krk9-mission-btn';
    go.textContent = `🎯 ${mission.text}`;
    go.addEventListener('click', () => sendMessage(mission.prompt || mission.text));

    const close = document.createElement('button');
    close.type = 'button';
    close.className = 'krk9-mission-x';
    close.title = 'Descartar';
    close.textContent = '×';
    close.addEventListener('click', () => {
      box.remove();
      try {
        const dismissed = JSON.parse(sessionStorage.getItem(DISMISSED_MISSION_KEY) || '{}');
        dismissed[mission.id] = 1;
        sessionStorage.setItem(DISMISSED_MISSION_KEY, JSON.stringify(dismissed));
      } catch (e) {}
    });

    box.appendChild(go);
    box.appendChild(close);
    slot.appendChild(box);
  }

  async function loadHistory() {
    const host = document.getElementById('krk9-msgs');
    if (!host) return;
    try {
      const r = await fetch(`/api/assistant/history?user_id=${encodeURIComponent(USER_ID)}&limit=18`);
      const d = await r.json();
      host.innerHTML = '';
      const msgs = d.messages || [];
      if (!msgs.length) {
        const empty = document.createElement('div');
        empty.className = 'krk9-empty';
        empty.textContent = 'KRK-9 en línea. Pulsa un chip arriba, pregúntame sobre esta página, usa /ayuda o manda un recado con @hermes.';
        host.appendChild(empty);
        return;
      }
      msgs.forEach(m => {
        const meta = m.meta || {};
        appendMsg(m.role === 'user' ? 'user' : 'assistant', m.text, {
          provider: meta.provider,
          latency_ms: meta.latency_ms,
          correction: meta.correction,
          suggested_words: meta.suggested_words,
        });
      });
    } catch (e) {
      host.innerHTML = '';
    }
  }

  function saveWordToParrot(wordObj, btn) {
    const word = (wordObj.word || '').trim();
    if (!word) return;
    try {
      const marked = JSON.parse(localStorage.getItem('dictionaryParrotWords') || '[]');
      if (!marked.includes(word)) marked.push(word);
      localStorage.setItem('dictionaryParrotWords', JSON.stringify(marked));

      const custom = JSON.parse(localStorage.getItem('customDictionaryWords') || '[]');
      if (!custom.some(w => (w.word || '').toLowerCase() === word.toLowerCase())) {
        const lang = (wordObj.lang || 'en').toLowerCase();
        custom.push({
          word,
          translation1: lang === 'de' ? '' : (wordObj.translation || ''),
          translation2: lang === 'de' ? (wordObj.translation || '') : '',
          category: 'krk9-eco',
        });
        localStorage.setItem('customDictionaryWords', JSON.stringify(custom));
      }
    } catch (e) {}

    fetch('/api/assistant/echo', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        user_id: USER_ID,
        word,
        translation: wordObj.translation || '',
        lang: wordObj.lang || currentPrefs.target_lang || 'en',
      }),
    }).catch(() => {});

    if (btn) {
      btn.textContent = `✓ ${word}`;
      btn.classList.add('saved');
      btn.disabled = true;
    }
  }

  async function speakText(text) {
    const lang = SPEECH_LANG[currentPrefs.target_lang] || 'en-US';
    try {
      const voice = currentPrefs.target_lang === 'de' ? 'de-DE-ConradNeural' : 'en-US-GuyNeural';
      const resp = await fetch('/api/tts-preview', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text: text.slice(0, 260), voice }),
      });
      if (!resp.ok) throw new Error('tts');
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const audio = new Audio(url);
      audio.onended = () => URL.revokeObjectURL(url);
      await audio.play();
    } catch (e) {
      try {
        const u = new SpeechSynthesisUtterance(text.slice(0, 260));
        u.lang = lang;
        speechSynthesis.speak(u);
      } catch (err) {}
    }
  }

  function appendMsg(role, text, opts = {}) {
    const host = document.getElementById('krk9-msgs');
    if (!host) return null;
    const empty = host.querySelector('.krk9-empty');
    if (empty) empty.remove();

    const div = document.createElement('div');
    div.className = `krk9-msg ${role}`;

    const body = document.createElement('div');
    body.textContent = text;
    div.appendChild(body);

    if (role === 'assistant' && opts.correction && opts.correction.wrong) {
      const corr = document.createElement('div');
      corr.className = 'krk9-corr';
      corr.textContent = `Eco rápido: "${opts.correction.wrong}" → "${opts.correction.right}"`
        + (opts.correction.reason ? ` (${opts.correction.reason})` : '');
      div.appendChild(corr);
    }

    if (role === 'assistant' && Array.isArray(opts.suggested_words) && opts.suggested_words.length) {
      const row = document.createElement('div');
      row.className = 'krk9-echo-row';
      opts.suggested_words.forEach(w => {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'krk9-echo-btn';
        b.textContent = `+ Eco: ${w.word}`;
        b.title = w.translation ? `Guardar "${w.word}" (${w.translation}) en el loro` : `Guardar "${w.word}"`;
        b.addEventListener('click', () => saveWordToParrot(w, b));
        row.appendChild(b);
      });
      div.appendChild(row);
    }

    if (opts.preview) {
      const card = document.createElement('div');
      card.className = 'krk9-confirm';
      const p = opts.preview;
      const summary = document.createElement('div');
      summary.textContent = `→ @${p.to}: ${p.payload ? p.payload.text : p.text}`;
      card.appendChild(summary);

      const actions = document.createElement('div');
      actions.className = 'krk9-confirm-actions';
      const okBtn = document.createElement('button');
      okBtn.type = 'button';
      okBtn.className = 'krk9-btn-ok';
      okBtn.textContent = 'Confirmar envío';
      const cancelBtn = document.createElement('button');
      cancelBtn.type = 'button';
      cancelBtn.className = 'krk9-btn-cancel';
      cancelBtn.textContent = 'Cancelar';

      okBtn.addEventListener('click', async () => {
        okBtn.disabled = true;
        cancelBtn.disabled = true;
        try {
          const r = await fetch('/api/harness/dispatch', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              user_id: USER_ID,
              target: p.to,
              text: p.payload ? p.payload.text : p.text,
              page: p.page || location.pathname,
              context_ref: p.payload ? p.payload.context_ref : '',
              confirmed: true,
            }),
          });
          const res = await r.json();
          if (res.ok) {
            card.textContent = `✓ Encolado en outbox/${p.to}.jsonl (${res.message.id})`;
          } else {
            card.textContent = `⚠️ ${res.error || 'No se pudo enviar'}`;
          }
        } catch (err) {
          card.textContent = `⚠️ ${err.message}`;
        }
      });

      cancelBtn.addEventListener('click', () => {
        card.textContent = 'Cancelado. No se escribió nada.';
      });

      actions.appendChild(okBtn);
      actions.appendChild(cancelBtn);
      card.appendChild(actions);
      div.appendChild(card);
    }

    if (role === 'assistant') {
      const meta = document.createElement('div');
      meta.className = 'krk9-msg-meta';
      const info = document.createElement('span');
      const parts = [];
      if (opts.provider) parts.push(opts.provider);
      if (typeof opts.latency_ms === 'number' && opts.latency_ms > 0) parts.push(`${opts.latency_ms}ms`);
      info.textContent = parts.join(' · ') || 'krk-9';
      meta.appendChild(info);

      const spk = document.createElement('button');
      spk.type = 'button';
      spk.className = 'krk9-speak-btn';
      spk.title = 'Escuchar';
      spk.textContent = '🔊';
      spk.addEventListener('click', () => speakText(text));
      meta.appendChild(spk);
      div.appendChild(meta);
    }

    host.appendChild(div);
    host.scrollTop = host.scrollHeight;
    return div;
  }

  function renderSuggestions(val) {
    const box = document.getElementById('krk9-suggest');
    if (!box) return;
    const t = (val || '').trimStart();
    let list = [];
    if (t.startsWith('/') && !t.includes('\n')) {
      list = SLASH_COMMANDS.filter(x => x.cmd.toLowerCase().startsWith(t.toLowerCase()));
    } else if (t.startsWith('@') && !t.includes(' ')) {
      list = MENTIONS.filter(x => x.cmd.toLowerCase().startsWith(t.toLowerCase()));
    }
    if (!list.length) {
      box.classList.remove('open');
      box.innerHTML = '';
      return;
    }
    box.innerHTML = list.slice(0, 6).map(it =>
      `<button type="button" data-cmd="${escHtml(it.cmd)}"><span>${escHtml(it.cmd)}</span><span class="desc">${escHtml(it.desc)}</span></button>`
    ).join('');
    box.querySelectorAll('button').forEach(btn => {
      btn.addEventListener('click', () => {
        const input = document.getElementById('krk9-input');
        input.value = btn.dataset.cmd;
        box.classList.remove('open');
        input.focus();
      });
    });
    box.classList.add('open');
  }

  async function updatePref(patch) {
    try {
      const r = await fetch('/api/assistant/prefs', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user_id: USER_ID, ...patch }),
      });
      const d = await r.json();
      if (d.ok) {
        currentPrefs = d.prefs;
        refreshContext();
      }
    } catch (e) {}
  }

  async function sendMessage(overrideText) {
    const input = document.getElementById('krk9-input');
    const sendBtn = document.getElementById('krk9-send');
    const provEl = document.getElementById('krk9-prov');
    const text = (overrideText !== undefined ? overrideText : input.value).trim();
    if (!text) return;

    if (overrideText === undefined) {
      input.value = '';
      input.style.height = 'auto';
    }
    document.getElementById('krk9-suggest')?.classList.remove('open');

    inputHistory = [text, ...inputHistory.filter(x => x !== text)].slice(0, 20);
    histIdx = -1;
    try { localStorage.setItem(SENT_HISTORY_KEY, JSON.stringify(inputHistory)); } catch (e) {}

    appendMsg('user', text);
    sendBtn.disabled = true;
    provEl.textContent = 'pensando…';

    try {
      const r = await fetch('/api/assistant/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          user_id: USER_ID,
          message: text,
          page: getPagePayload(),
        }),
      });
      const d = await r.json();
      if (d.reply) {
        appendMsg('assistant', d.reply, {
          provider: d.provider,
          latency_ms: d.latency_ms,
          correction: d.correction,
          suggested_words: d.suggested_words,
          preview: d.needs_confirmation ? d.preview : null,
        });
        provEl.textContent = d.provider || 'local';
        setPendingBadge(d.pending_harness || 0);
        setOfflineState(!!d.offline);
        if (text.startsWith('/idioma') || text.startsWith('/modo') || text.startsWith('/lore')) {
          refreshContext();
        }
        if (text.startsWith('/limpiar')) {
          loadHistory();
        }
      } else {
        appendMsg('assistant', `⚠️ ${d.error || 'Sin respuesta'}`, { provider: 'error' });
        provEl.textContent = 'error';
      }
    } catch (e) {
      appendMsg('assistant', `Motor fuera de alcance: ${e.message}. Comprueba audio_server.`, { provider: 'local' });
      provEl.textContent = 'offline';
      setOfflineState(true);
    } finally {
      sendBtn.disabled = false;
      input.focus();
    }
  }

  function toggleVoice() {
    if (recording) {
      try { recognition && recognition.stop(); } catch (e) {}
      return;
    }
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SR) {
      appendMsg('assistant', 'Este navegador no soporta dictado (SpeechRecognition).', { provider: 'local' });
      return;
    }
    recognition = new SR();
    recognition.lang = SPEECH_LANG[currentPrefs.target_lang] || 'en-US';
    recognition.interimResults = false;
    recognition.continuous = false;
    const mic = document.getElementById('krk9-mic');
    const provEl = document.getElementById('krk9-prov');
    recognition.onresult = e => {
      const input = document.getElementById('krk9-input');
      input.value = (input.value ? input.value + ' ' : '') + e.results[0][0].transcript;
      input.focus();
    };
    recognition.onerror = () => stopVoice();
    recognition.onend = () => stopVoice();
    recording = true;
    mic.classList.add('recording');
    provEl.textContent = `🎤 ${recognition.lang}`;
    recognition.start();
  }

  function stopVoice() {
    recording = false;
    document.getElementById('krk9-mic')?.classList.remove('recording');
    const provEl = document.getElementById('krk9-prov');
    if (provEl && provEl.textContent.startsWith('🎤')) provEl.textContent = 'listo';
  }

  function trapFocus(e) {
    const drawer = document.getElementById('krk9-drawer');
    if (!isOpen || e.key !== 'Tab' || !drawer) return;
    const focusables = [...drawer.querySelectorAll('button, a[href], select, textarea, input')]
      .filter(el => !el.disabled && el.offsetParent !== null);
    if (!focusables.length) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  }

  function onInputKeydown(e) {
    const input = e.target;
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      sendMessage();
    } else if (e.key === 'ArrowUp' && !input.value && inputHistory.length) {
      e.preventDefault();
      histIdx = Math.min(inputHistory.length - 1, histIdx + 1);
      input.value = inputHistory[histIdx] || '';
    } else if (e.key === 'ArrowDown' && histIdx >= 0) {
      e.preventDefault();
      histIdx -= 1;
      input.value = histIdx >= 0 ? inputHistory[histIdx] : '';
    }
  }

  function openDrawer() {
    const fab = document.getElementById('krk9-fab');
    const drawer = document.getElementById('krk9-drawer');
    if (!fab || !drawer) return;
    lastFocus = document.activeElement;
    isOpen = true;
    fab.classList.add('open');
    fab.setAttribute('aria-expanded', 'true');
    drawer.classList.add('open');
    drawer.setAttribute('aria-hidden', 'false');
    document.dispatchEvent(new CustomEvent('krk9:assistant-open'));
    refreshContext();
    if (!loadedOnce) {
      loadedOnce = true;
      loadHistory();
    }
    setTimeout(() => document.getElementById('krk9-input')?.focus(), 40);
  }

  function closeDrawer() {
    const fab = document.getElementById('krk9-fab');
    const drawer = document.getElementById('krk9-drawer');
    if (!fab || !drawer || !isOpen) return;
    isOpen = false;
    stopVoice();
    fab.classList.remove('open');
    fab.setAttribute('aria-expanded', 'false');
    drawer.classList.remove('open');
    drawer.setAttribute('aria-hidden', 'true');
    document.getElementById('krk9-suggest')?.classList.remove('open');
    document.dispatchEvent(new CustomEvent('krk9:assistant-close'));
    if (lastFocus && typeof lastFocus.focus === 'function') {
      try { lastFocus.focus(); } catch (e) {}
    }
  }

  function toggleDrawer() {
    if (isOpen) closeDrawer(); else openDrawer();
  }

  document.addEventListener('keydown', e => {
    if (e.altKey && (e.key === 'k' || e.key === 'K')) {
      e.preventDefault();
      toggleDrawer();
      return;
    }
    if (e.key === 'Escape' && isOpen) {
      const sug = document.getElementById('krk9-suggest');
      if (sug && sug.classList.contains('open')) {
        sug.classList.remove('open');
      } else {
        closeDrawer();
      }
      return;
    }
    if (e.altKey && isOpen && ['1', '2', '3'].includes(e.key)) {
      const idx = Number(e.key) - 1;
      const chip = document.querySelectorAll('#krk9-chips .krk9-chip')[idx];
      if (chip) { e.preventDefault(); chip.click(); }
      return;
    }
    trapFocus(e);
  });

  function init() {
    buildUI();
    // Poll ligero inicial para el badge de recados y estado offline.
    refreshContext();
  }

  window.KRK9Widget = { open: openDrawer, close: closeDrawer, toggle: toggleDrawer, refreshContext, send: sendMessage };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
