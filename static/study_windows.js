// --- ventanas de la Sala de estudio ---
// Cada panel (curso, página, vídeo, terminal, asistente) se puede mover y redimensionar.
// La posición y el tamaño se guardan en el almacén de SU ventana (winStore) y
// sobreviven al reinicio. El vídeo conserva su lógica propia (videoApplyWin / videoDragSetup).
// Posiciones de partida en cascada: cada ventana asoma su cabecera sobre la anterior.
// (top 0 = se coloca bajo la fila de botones; left null = pegado a la derecha)
const MOVABLE_DEFAULT = {
  courseBox: {w: 640, h: 300, top: 0, left: 24},
  pageBox: {w: 700, h: 340, top: 52, left: 60},
  term: {w: 620, h: 260, top: 104, left: 96},
  chatBox: {w: 400, h: 380, top: 0, left: null},   // null = pegado a la derecha
  learnerBox: {w: 520, h: 320, top: 156, left: 132},
};

const MOVABLE_MIN = {w: 320, h: 160};

// Cada ventana del navegador tiene su propio estado: la normal y la segunda
// (win=2, para el otro monitor) no se pisan entre sí. En la normal las claves
// quedan como siempre, sin sufijo.
function winKey(k) {
  return k + (typeof WIN_SUFFIX !== 'undefined' ? WIN_SUFFIX : '');
}

// almacén de esta ventana: la ventana normal usa siempre localStorage (como antes);
// la segunda (?win=2) usa sessionStorage salvo que se pida persistir (persist=1).
// En la segunda ventana, todas las claves de la sala (krk9_study_*) llevan sufijo
// para no pisar las de la ventana normal.
function winStore() {
  let base;
  try { base = (!WIN_MODE) ? localStorage : (WIN_PERSIST ? localStorage : sessionStorage); }
  catch (e) { return localStorage; }
  if (!WIN_SUFFIX) return base;
  const sx = (k) => (typeof k === 'string' && k.startsWith('krk9_study_')) ? k + WIN_SUFFIX : k;
  return {
    getItem: (k) => base.getItem(sx(k)),
    setItem: (k, v) => base.setItem(sx(k), v),
    removeItem: (k) => base.removeItem(sx(k)),
    key: (i) => base.key(i),
    get length() { return base.length; },
  };
}

function movableKey(id) { return 'krk9_study_win_' + ((S.room && S.room.id) || 'none') + '_' + id; }

function movableState(id) {
  try { return JSON.parse(winStore().getItem(movableKey(id)) || 'null') || {}; } catch (e) { return {}; }
}

function movableSave(id, patch) {
  const s = Object.assign(movableState(id), patch);
  try { winStore().setItem(movableKey(id), JSON.stringify(s)); } catch (e) {}
}

function movableBox(id) { return document.getElementById(id); }

// el panel pasa a ventana flotante
function movableEnable(box, id) {
  if (!box) return;
  if (!box.classList.contains('movable')) {
    box.classList.add('movable');
    box.style.position = 'fixed';
    box.style.zIndex = '255';
  }
  // al tocarla, al frente: se engancha una sola vez y aunque la ventana estuviera oculta
  if (!box.dataset.frontReady) {
    box.dataset.frontReady = '1';
    box.addEventListener('pointerdown', () => movableBringFront(id), true);
  }
  const head = box.querySelector('.course-head, .page-head, .chat-head, .term-head, .arch-head, .prompt-head') || box;
  head.classList.add('movable-head');
  if (!head.title) head.title = 'Arrastra para mover la ventana';
  if (!box.querySelector(':scope > .movable-grip')) {
    const grip = document.createElement('span');
    grip.className = 'movable-grip';
    grip.title = 'Redimensionar';
    box.appendChild(grip);
  }
}

// margen superior: las ventanas nunca tapan la fila de botones (Curso, Página, …)
function movableMinTop() {
  const tools = document.getElementById('viewTools');
  // con autohide la fila es una capa fija que se esconde sola: no reserva espacio arriba
  if (tools && tools.classList.contains('autohide')) return 10;
  const r = tools && tools.getBoundingClientRect();
  return r && r.height ? Math.max(0, Math.round(r.bottom) + 10) : 8;
}

function movableApply(id) {
  const box = movableBox(id);
  if (!box) return;
  movableEnable(box, id);
  if (box.classList.contains('fs-open')) return;
  const s = movableState(id);
  const d = Object.assign({}, MOVABLE_DEFAULT[id.startsWith('term') ? 'term' : id] || {w: 640, h: 420, top: 100, left: null});
  const vw = window.innerWidth, vh = window.innerHeight;
  const minTop = movableMinTop();
  const w = Math.min(Math.max(Number(s.w) || Math.min(d.w, vw - 40), MOVABLE_MIN.w), vw - 20);
  const h = Math.min(Math.max(Number(s.h) || Math.min(d.h, vh - minTop - 40), MOVABLE_MIN.h), vh - minTop - 10);
  const defLeft = d.left === null ? vw - w - 24 : d.left;
  const left = Math.min(Math.max(Number(s.left) || defLeft, 0), vw - w);
  const top = Math.min(Math.max(Number(s.top) || minTop + (d.top || 0), minTop), vh - h);
  box.style.width = w + 'px';
  box.style.height = h + 'px';
  box.style.left = left + 'px';
  box.style.top = top + 'px';
  box.style.right = 'auto';
  box.style.bottom = 'auto';
  box.style.maxHeight = 'none';
  box.style.overflow = 'auto';
  fitPanelContent(id);
}

function movableReset(id) {
  try { winStore().removeItem(movableKey(id)); } catch (e) {}
  const box = movableBox(id);
  if (box) {
    box.classList.remove('fs-open');
    box.style.width = box.style.height = box.style.left = box.style.top = '';
  }
  movableApply(id);
}

// botón ⟲ en la cabecera: vuelve al tamaño y sitio originales
function movableAddReset(id, head) {
  if (!head || head.querySelector('.movable-reset')) return;
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'movable-reset';
  btn.textContent = '⟲';
  btn.title = 'Volver a su tamaño y sitio';
  btn.addEventListener('click', (e) => { e.stopPropagation(); movableReset(id); });
  // antes del ⌃ de plegar: el caret (ocultar) siempre queda el último de la fila
  const fold = head.querySelector(':scope > .fold');
  if (fold) head.insertBefore(btn, fold);
  else head.appendChild(btn);
}

function movableDragSetup(id) {
  const box = movableBox(id);
  if (!box || box.dataset.dragReady) return;
  box.dataset.dragReady = '1';
  movableEnable(box, id);
  const head = box.querySelector('.movable-head') || box;
  const grip = box.querySelector(':scope > .movable-grip');
  let raf = 0, pending = null;

  const startDrag = (e, mode) => {
    if (e.button !== undefined && e.button !== 0) return;
    if (mode === 'drag' && e.target.closest('button, a, input, textarea, select, .more-menu')) return;
    if (box.classList.contains('fs-open')) return;
    e.preventDefault();
    const r = box.getBoundingClientRect();
    const sx = e.clientX, sy = e.clientY;
    const start = {left: r.left, top: r.top, w: r.width, h: r.height};
    box.classList.add('dragging');
    const move = (ev) => {
      pending = ev;
      if (raf) return;
      raf = requestAnimationFrame(() => {
        raf = 0;
        const ev2 = pending; if (!ev2) return;
        const dx = ev2.clientX - sx, dy = ev2.clientY - sy;
        const vw = window.innerWidth, vh = window.innerHeight;
        if (mode === 'drag') {
          const minTop = movableMinTop();
          const left = Math.min(Math.max(start.left + dx, 0), vw - 80);
          const top = Math.min(Math.max(start.top + dy, minTop), vh - 40);
          box.style.left = left + 'px';
          box.style.top = top + 'px';
        } else {
          const w = Math.min(Math.max(start.w + dx, MOVABLE_MIN.w), vw - start.left - 4);
          const h = Math.min(Math.max(start.h + dy, MOVABLE_MIN.h), vh - start.top - 4);
          box.style.width = w + 'px';
          box.style.height = h + 'px';
        }
      });
    };
    const up = () => {
      document.removeEventListener('pointermove', move);
      document.removeEventListener('pointerup', up);
      document.removeEventListener('pointercancel', up);
      if (raf) { cancelAnimationFrame(raf); raf = 0; }
      box.classList.remove('dragging');
      movableSave(id, {
        left: parseInt(box.style.left, 10), top: parseInt(box.style.top, 10),
        w: parseInt(box.style.width, 10), h: parseInt(box.style.height, 10),
      });
      fitPanelContent(id);
    };
    document.addEventListener('pointermove', move);
    document.addEventListener('pointerup', up);
    document.addEventListener('pointercancel', up);
  };

  head.addEventListener('pointerdown', (e) => startDrag(e, 'drag'));
  if (grip) grip.addEventListener('pointerdown', (e) => { e.stopPropagation(); startDrag(e, 'resize'); });
}

// traer una ventana al frente: la última que abres o tocas queda arriba.
// Se lleva la cuenta del orden para que no dependa de z-index sueltos.
// El vídeo entra en la misma pila aunque tenga su propio arrastre.
let MOVABLE_STACK = [];
// ventanas que forman parte de la pila aunque aún no tengan el estilo .movable
const MOVABLE_ALWAYS = ['videoBox'];
function movableStackIds() {
  return [...document.querySelectorAll('.movable'), ...MOVABLE_ALWAYS.map(id => document.getElementById(id))]
    .filter(b => b && b.id).map(b => b.id);
}
function movableBringFront(id) {
  const box = movableBox(id);
  if (!box) return;
  MOVABLE_STACK = MOVABLE_STACK.filter(x => x !== id);
  MOVABLE_STACK.push(id);
  movableStackIds().forEach(x => { if (!MOVABLE_STACK.includes(x)) MOVABLE_STACK.unshift(x); });
  MOVABLE_STACK.forEach((x, i) => {
    const b = movableBox(x);
    if (b) b.style.zIndex = String(255 + i);
  });
}

// Al redimensionar, el contenido se adapta al alto de la ventana: el terminal
// estira su editor (el resto de paneles solo se desplazan) y CodeMirror se recalcula
// (si no, mide mal hasta el siguiente refresco).
function fitPanelContent(id) {
  const box = movableBox(id);
  if (!box) return;
  box.querySelectorAll('.term').forEach((term) => {
    const edEl = term.querySelector('.CodeMirror');
    const cm = edEl && edEl.CodeMirror;
    if (!cm) return;
    // el editor se queda con el alto que no usan la cabecera, la barra de archivos,
    // la salida y los botones
    const used = Array.from(term.children).filter((c) => c !== edEl)
      .reduce((a, c) => a + c.getBoundingClientRect().height, 0);
    const avail = Math.round(term.clientHeight - used - 2);
    cm.setSize(null, Math.max(120, avail));
    cm.refresh();
  });
  // la salida del terminal crece con lo que queda libre
  box.querySelectorAll('.term-out').forEach((out) => { out.style.maxHeight = 'none'; out.style.flex = '1 1 auto'; });
}

function movableSetup(id) {
  const box = movableBox(id);
  if (!box) return;
  if (box.classList.contains('hidden') || box.classList.contains('hide-box') || box.classList.contains('gone')) {
    // una ventana oculta mide 0: se coloca cuando la muestren
    movableEnable(box, id); movableDragSetup(id);
    const h = box.querySelector('.movable-head'); if (h) movableAddReset(id, h);
    return;
  }
  movableApply(id);
  movableDragSetup(id);
  const head = box.querySelector('.movable-head');
  if (head) movableAddReset(id, head);
}

// prepara todos los paneles movibles de la sala (el vídeo ya tiene lo suyo)
function movableSetupAll() {
  const ids = ['courseBox', 'pageBox', 'chatBox', 'archBox', 'promptBox', 'learnerBox', 'tareaPanel'];
  document.querySelectorAll('.term-block').forEach((el) => { if (el.id) ids.push(el.id); });
  ids.forEach(movableSetup);
  window.addEventListener('resize', () => ids.forEach((id) => {
    const box = movableBox(id);
    if (box && !box.classList.contains('hidden')) movableApply(id);
  }));
}
