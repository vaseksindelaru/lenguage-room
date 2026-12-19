/**
 * Loro de KRK9 🦜
 *
 * Runtime compartido por todas las páginas de KRK9: de vez en cuando
 * interrumpe repitiendo una palabra marcada en el diccionario, como un loro
 * real (repite sin entender). Muestra la palabra y su traducción como ayuda
 * para memorizar, en modo normal o en modo quiz (traducción oculta).
 *
 * Estado en localStorage:
 *   dictionaryParrotWords  lista de palabras marcadas (strings)
 *   parrotConfig           { enabled, mode, lang, voice, minSec, maxSec, sites }
 */

const CFG_KEY = 'parrotConfig';
const WORDS_KEY = 'dictionaryParrotWords';

export const PARROT_PAGES = [
  { path: '/',            label: '🏠 Inicio' },
  { path: '/chat',        label: '💬 Chat' },
  { path: '/news',        label: '📰 News' },
  { path: '/dictionary',  label: '📖 Diccionario' },
  { path: '/ideas',       label: '💡 Ideas' },
  { path: '/assistant',   label: '🤖 Assistant' },
  { path: '/news-config', label: '⚙️ News config' },
];

const DEFAULT_CFG = {
  enabled: true,
  mode: 'normal',        // normal | quiz
  lang: 'es',            // idioma de la traducción mostrada: es | de | both
  voice: 'en-US-GuyNeural', // voz inglesa del loro
  minSec: 25,
  maxSec: 70,
  sites: { all: true, list: PARROT_PAGES.map(p => p.path) },
};

export function getParrotConfig() {
  let raw = {};
  try { raw = JSON.parse(localStorage.getItem(CFG_KEY) || '{}'); } catch (e) { raw = {}; }
  const cfg = { ...DEFAULT_CFG, ...raw };
  cfg.sites = { ...DEFAULT_CFG.sites, ...(raw.sites || {}) };
  cfg.minSec = Math.max(5, Number(cfg.minSec) || DEFAULT_CFG.minSec);
  cfg.maxSec = Math.max(cfg.minSec, Number(cfg.maxSec) || DEFAULT_CFG.maxSec);
  return cfg;
}

export function saveParrotConfig(cfg) {
  localStorage.setItem(CFG_KEY, JSON.stringify(cfg));
}

export function getMarkedWords() {
  try { return JSON.parse(localStorage.getItem(WORDS_KEY) || '[]'); } catch (e) { return []; }
}

export function setMarkedWords(words) {
  localStorage.setItem(WORDS_KEY, JSON.stringify([...new Set(words)]));
}

/* ── Datos de las palabras (base + propias) ─────────────────────────── */

let _vocabPromise = null;
function _loadVocab() {
  if (!_vocabPromise) {
    _vocabPromise = fetch('/dict-data/vocabulary.json')
      .then(r => (r.ok ? r.json() : { words: [] }))
      .catch(() => ({ words: [] }));
  }
  return _vocabPromise;
}

/** Palabras marcadas con sus traducciones, resolviendo base + propias. */
export async function getParrotWordData() {
  const marked = new Set(getMarkedWords());
  if (!marked.size) return [];
  const vocab = await _loadVocab();
  let custom = [];
  try { custom = JSON.parse(localStorage.getItem('customDictionaryWords') || '[]'); } catch (e) { custom = []; }
  const byWord = new Map();
  for (const w of [...(vocab.words || []), ...custom]) byWord.set(w.word, w);
  return [...marked].map(word => {
    const w = byWord.get(word) || {};
    return {
      word,
      translation1: w.translation1 || w.translation || '',
      translation2: w.translation2 || '',
      category: w.category || '',
    };
  }).filter(w => w.translation1 || w.translation2);
}

/* ── Voz y bocadillo ────────────────────────────────────────────────── */

async function speak(word, cfg) {
  try {
    const resp = await fetch('/api/tts-preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: word, voice: cfg.voice }),
    });
    if (!resp.ok) throw new Error('tts ' + resp.status);
    const blob = await resp.blob();
    const url = URL.createObjectURL(blob);
    const audio = new Audio(url);
    audio.onended = () => URL.revokeObjectURL(url);
    await audio.play();
  } catch (e) {
    try {
      const u = new SpeechSynthesisUtterance(word);
      u.lang = 'en-US';
      speechSynthesis.speak(u);
    } catch (err) { /* sin voz disponible: el bocadillo sigue mostrando el texto */ }
  }
}

function translationText(pick, cfg) {
  if (cfg.lang === 'de') return pick.translation2 || pick.translation1;
  if (cfg.lang === 'both') {
    return [pick.translation1, pick.translation2].filter(Boolean).join(' / ');
  }
  return pick.translation1 || pick.translation2;
}

let _bubble = null;

const BUBBLE_CSS = `
#parrot-bubble-global {
  position: fixed; right: 18px; bottom: 88px; max-width: 320px;
  background: #1e293b; border: 1px solid #facc15; border-radius: 12px;
  padding: 10px 14px; z-index: 9000; color: #f1f5f9; font-family: Inter, sans-serif;
  opacity: 0; transform: translateY(8px); transition: opacity .25s, transform .25s;
  pointer-events: none; box-shadow: 0 6px 24px rgba(0,0,0,.45);
}
#parrot-bubble-global.visible { opacity: 1; transform: translateY(0); pointer-events: auto; }
#parrot-bubble-global .parrot-head { display: flex; align-items: center; gap: 8px; margin-bottom: 4px; }
#parrot-bubble-global .parrot-icon { font-size: 20px; animation: parrot-bob 1s ease-in-out infinite; }
#parrot-bubble-global .parrot-word { font-weight: 700; font-size: 16px; color: #facc15; }
#parrot-bubble-global .parrot-trans { font-size: 13px; color: #e2e8f0; }
#parrot-bubble-global .parrot-reveal {
  margin-top: 6px; background: #334155; color: #e2e8f0; border: none;
  border-radius: 6px; padding: 4px 10px; font-size: 12px; cursor: pointer;
}
@keyframes parrot-bob { 0%,100% { transform: translateY(0); } 50% { transform: translateY(-3px); } }
`;

function _ensureBubbleCss() {
  if (document.getElementById('parrot-bubble-css')) return;
  const style = document.createElement('style');
  style.id = 'parrot-bubble-css';
  style.textContent = BUBBLE_CSS;
  document.head.appendChild(style);
}

function showBubble(pick, cfg) {
  _ensureBubbleCss();
  if (!_bubble) {
    _bubble = document.createElement('div');
    _bubble.id = 'parrot-bubble-global';
    document.body.appendChild(_bubble);
  }
  const trans = translationText(pick, cfg);
  const quiz = cfg.mode === 'quiz';
  _bubble.innerHTML = `
    <div class="parrot-head"><span class="parrot-icon">🦜</span><span class="parrot-word">${_esc(pick.word)}</span></div>
    <div class="parrot-trans" ${quiz ? 'hidden' : ''}><span class="parrot-flag">→</span> ${_esc(trans)}</div>
    ${quiz ? '<button class="parrot-reveal">👁 Mostrar traducción</button>' : ''}`;
  _bubble.classList.add('visible');
  clearTimeout(_bubble._t);
  const hide = () => _bubble.classList.remove('visible');
  if (quiz) {
    const transEl = _bubble.querySelector('.parrot-trans');
    const reveal = () => { transEl.hidden = false; _bubble.querySelector('.parrot-reveal')?.remove(); };
    _bubble.querySelector('.parrot-reveal').addEventListener('click', reveal);
    _bubble._revealTimer = setTimeout(reveal, 8000);
    _bubble._t = setTimeout(hide, 12000);
  } else {
    _bubble._t = setTimeout(hide, 6000);
  }
}

function _esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

/* ── Programación ───────────────────────────────────────────────────── */

let _timer = null;
let _last = null;

export function stopParrot() {
  clearTimeout(_timer);
  _timer = null;
}

function _siteEnabled(cfg) {
  const path = location.pathname.replace(/\/+$/, '') || '/';
  if (cfg.sites.all) return true;
  return (cfg.sites.list || []).some(p => (p.replace(/\/+$/, '') || '/') === path);
}

/** Arranca el loro en la página actual si está activado y hay palabras. */
export async function startParrot() {
  stopParrot();
  const cfg = getParrotConfig();
  if (!cfg.enabled || !_siteEnabled(cfg)) return;
  const words = await getParrotWordData();
  if (!words.length) return;

  const schedule = () => {
    const wait = (cfg.minSec + Math.random() * (cfg.maxSec - cfg.minSec)) * 1000;
    _timer = setTimeout(async () => {
      await parrotSpeak();
      schedule();
    }, wait);
  };
  schedule();
}

/** El loro elige una palabra al azar (sin repetir la última), la dice y la muestra. */
export async function parrotSpeak(pickOverride) {
  const cfg = getParrotConfig();
  const words = await getParrotWordData();
  if (!words.length) return;
  const pool = words.length > 1 ? words.filter(w => w.word !== _last) : words;
  const pick = pickOverride || pool[Math.floor(Math.random() * pool.length)];
  _last = pick.word;
  showBubble(pick, cfg);
  await speak(pick.word, cfg);
  return pick;
}

/** Confirmación inmediata al marcar/desmarcar una palabra. */
export async function peekParrot(word, on) {
  const cfg = getParrotConfig();
  if (!on) return;
  const words = await getParrotWordData();
  const pick = words.find(w => w.word === word);
  if (pick) {
    showBubble(pick, { ...cfg, mode: 'normal' });
    await speak(pick.word, cfg);
  }
}

/* ── Ventana de configuración (compartida) ──────────────────────────── */

export function openParrotConfig() {
  if (document.getElementById('parrot-config-modal')) return;
  const cfg = getParrotConfig();
  const marked = getMarkedWords();
  const modal = document.createElement('div');
  modal.id = 'parrot-config-modal';
  modal.innerHTML = `
    <style>
      #parrot-config-modal { position: fixed; inset: 0; z-index: 9999; display: flex; align-items: center; justify-content: center; font-family: Inter, sans-serif; }
      #parrot-config-modal .pc-backdrop { position: absolute; inset: 0; background: rgba(0,0,0,.6); }
      #parrot-config-modal .pc-box { position: relative; width: min(480px, 92vw); max-height: 86vh; overflow: auto;
        background: #1e293b; color: #e2e8f0; border: 1px solid rgba(255,255,255,.12); border-radius: 14px; padding: 18px 20px; }
      #parrot-config-modal h2 { font-size: 17px; margin: 0 0 10px; color: #facc15; }
      #parrot-config-modal h3 { font-size: 12px; text-transform: uppercase; letter-spacing: .05em; color: #94a3b8; margin: 14px 0 6px; }
      #parrot-config-modal label { font-size: 13px; display: flex; align-items: center; gap: 8px; margin: 5px 0; }
      #parrot-config-modal input[type=number], #parrot-config-modal select {
        background: #0f172a; color: #f1f5f9; border: 1px solid rgba(255,255,255,.15); border-radius: 6px; padding: 4px 8px; font-size: 13px; }
      #parrot-config-modal .pc-note { font-size: 12px; color: #94a3b8; line-height: 1.45; }
      #parrot-config-modal .pc-actions { display: flex; gap: 8px; justify-content: flex-end; margin-top: 16px; }
      #parrot-config-modal button { border: none; border-radius: 8px; padding: 8px 14px; font-size: 13px; font-weight: 600; cursor: pointer; }
      #parrot-config-modal .pc-test { background: #334155; color: #e2e8f0; }
      #parrot-config-modal .pc-save { background: #facc15; color: #1e293b; }
      #parrot-config-modal .pc-sites label { font-size: 13px; }
    </style>
    <div class="pc-backdrop"></div>
    <div class="pc-box">
      <h2>🦜 EL LORO DE KRK9</h2>
      <p class="pc-note">Repite de vez en cuando una palabra marcada con 🦜 en el diccionario,
        como un loro real: repite sin entender. La traducción se muestra al pronunciarla.
        Ahora hay <b>${marked.length}</b> palabra(s) marcada(s).</p>

      <label style="margin-top:10px;"><input type="checkbox" id="pc-enabled" ${cfg.enabled ? 'checked' : ''}> Activado (por defecto)</label>

      <h3>Modo</h3>
      <label><input type="radio" name="pc-mode" value="normal" ${cfg.mode === 'normal' ? 'checked' : ''}> Normal — palabra + traducción</label>
      <label><input type="radio" name="pc-mode" value="quiz" ${cfg.mode === 'quiz' ? 'checked' : ''}> Quiz — traducción oculta (👁 para mostrarla)</label>

      <h3>Idioma</h3>
      <label>Voz del loro (inglés):
        <select id="pc-voice">
          <option value="en-US-GuyNeural" ${cfg.voice === 'en-US-GuyNeural' ? 'selected' : ''}>en-US Guy</option>
          <option value="en-US-JennyNeural" ${cfg.voice === 'en-US-JennyNeural' ? 'selected' : ''}>en-US Jenny</option>
          <option value="en-GB-RyanNeural" ${cfg.voice === 'en-GB-RyanNeural' ? 'selected' : ''}>en-GB Ryan</option>
          <option value="en-GB-SoniaNeural" ${cfg.voice === 'en-GB-SoniaNeural' ? 'selected' : ''}>en-GB Sonia</option>
        </select>
      </label>
      <label>Traducción que aparece:
        <select id="pc-lang">
          <option value="es" ${cfg.lang === 'es' ? 'selected' : ''}>Español</option>
          <option value="de" ${cfg.lang === 'de' ? 'selected' : ''}>Alemán</option>
          <option value="both" ${cfg.lang === 'both' ? 'selected' : ''}>Ambos</option>
        </select>
      </label>

      <h3>Cuándo interrumpe</h3>
      <label>Espera mínima (s): <input type="number" id="pc-min" min="5" value="${cfg.minSec}" style="width:80px;"></label>
      <label>Espera máxima (s): <input type="number" id="pc-max" min="10" value="${cfg.maxSec}" style="width:80px;"></label>

      <h3>Sitios de interrupción</h3>
      <div class="pc-sites">
        <label><input type="checkbox" id="pc-sites-all" ${cfg.sites.all ? 'checked' : ''}> <b>Todos</b></label>
        ${PARROT_PAGES.map(p => `
          <label style="margin-left:18px;">
            <input type="checkbox" class="pc-site" data-path="${p.path}" ${cfg.sites.all || (cfg.sites.list || []).includes(p.path) ? 'checked' : ''} ${cfg.sites.all ? 'disabled' : ''}> ${p.label}
          </label>`).join('')}
      </div>

      <div class="pc-actions">
        <button class="pc-test" id="pc-test">🦜 Probar</button>
        <button class="pc-save" id="pc-save">Guardar</button>
      </div>
    </div>`;
  document.body.appendChild(modal);
  const close = () => modal.remove();
  modal.querySelector('.pc-backdrop').addEventListener('click', close);
  modal.querySelector('#pc-sites-all').addEventListener('change', (e) => {
    modal.querySelectorAll('.pc-site').forEach(c => { c.disabled = e.target.checked; if (e.target.checked) c.checked = true; });
  });
  modal.querySelector('#pc-test').addEventListener('click', () => parrotSpeak());
  modal.querySelector('#pc-save').addEventListener('click', () => {
    const all = modal.querySelector('#pc-sites-all').checked;
    const list = [...modal.querySelectorAll('.pc-site')].filter(c => c.checked).map(c => c.dataset.path);
    const minSec = Math.max(5, Number(modal.querySelector('#pc-min').value) || 25);
    const maxSec = Math.max(minSec, Number(modal.querySelector('#pc-max').value) || 70);
    const next = {
      enabled: modal.querySelector('#pc-enabled').checked,
      mode: modal.querySelector('input[name=pc-mode]:checked').value,
      lang: modal.querySelector('#pc-lang').value,
      voice: modal.querySelector('#pc-voice').value,
      minSec, maxSec,
      sites: { all, list: all ? PARROT_PAGES.map(p => p.path) : list },
    };
    saveParrotConfig(next);
    startParrot();
    close();
  });
}

/* Arranque automático en cualquier página que importe este módulo. */
if (typeof window !== 'undefined') {
  window.__parrot = { startParrot, stopParrot, parrotSpeak, peekParrot, openParrotConfig, getParrotConfig, saveParrotConfig };
  document.addEventListener('krk9:assistant-open', () => stopParrot());
  document.addEventListener('krk9:assistant-close', () => startParrot());
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => startParrot());
  else startParrot();
}
