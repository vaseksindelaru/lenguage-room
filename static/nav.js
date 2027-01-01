/**
 * Shared KRK-9 top dashboard bar across all pages.
 * - Fixed at top with hide/show toggle (persisted in localStorage)
 * - Home anchor button (parrot HD + "KRK-9 · Rooms") shown on subpages, hidden on '/'
 * - Modules organized into practical visual groups with subtle dividers
 */
(function () {
    const STORAGE_KEY = 'krk9_nav_hidden';
    const PARROT_HD_URL = '/static/krk9_parrot_hd.png?v=1';

    const MODULE_GROUPS = [
        [
            { id: 'briefing',   label: '📰 Briefing',   href: '/news' },
            { id: 'chat',       label: '💬 Chat',       href: '/chat' },
            { id: 'dictionary', label: '📖 Dictionary', href: '/dictionary' },
            { id: 'story',      label: '📜 Story',      href: '/story' },
        ],
        [
            { id: 'projects',   label: '📁 Proyectos',  href: '/projects' },
            { id: 'study',      label: '🎓 Cage Classrooms', href: '/studying-room?home=1' },
            { id: 'ideas',      label: '💡 Ideas',      href: '/ideas' },
            { id: 'charts',     label: '📈 Charts',     href: '/charts' },
        ],
        [
            { id: 'calendar',   label: '📅 Calendar',   href: '/calendar' },
            { id: 'mail',       label: '💬 Messages',  href: '/mail' },
        ],
        [
            { id: 'assistant',  label: '🦜 Roost',     href: '/assistant' },
            { id: 'library',    label: '📚 Library',    href: '/library' },
            { id: 'radio',      label: '📻 Radio',      href: '/radio' },
            { id: 'widgets',    label: '🧩 Widgets',    href: '/widgets' },
            { id: 'games',      label: '🎮 Games',      href: '/games/astrofleet' },
        ],
    ];

    // Módulos con variedad: al pasar el cursor despliegan su lista real + «Crear».
    const WITH_SUBMENU = new Set(['projects', 'ideas', 'news', 'briefing', 'story', 'chat', 'charts', 'dictionary', 'calendar', 'mail', 'games', 'library', 'study']);

    function injectStyles() {
        if (document.getElementById('krk9-nav-styles')) return;
        const style = document.createElement('style');
        style.id = 'krk9-nav-styles';
        style.textContent = `
            :root { --krk9-nav-height: 58px; }
            body:not([data-no-body-pad="true"]) {
                padding-top: var(--krk9-nav-height, 58px) !important;
                transition: padding-top .2s ease;
            }
            .top-nav {
                position: fixed; top: 0; left: 0; right: 0; z-index: 1001;
                display: flex; align-items: center; justify-content: space-between; gap: 12px;
                padding: 7px 16px;
                background: linear-gradient(180deg, rgba(16, 24, 48, 0.96), rgba(14, 20, 40, 0.92));
                backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px);
                border-bottom: 1px solid #2b345c;
                box-shadow: 0 4px 18px rgba(0, 0, 0, 0.28);
                transition: transform .22s ease, opacity .2s ease;
            }
            .top-nav.krk9-hidden {
                transform: translateY(-100%);
                opacity: 0;
                pointer-events: none;
            }
            .top-nav .krk9-home-btn {
                display: inline-flex; align-items: center; gap: 9px;
                padding: 5px 13px 5px 6px; border-radius: 999px;
                background: rgba(250, 204, 21, 0.08);
                border: 1px solid rgba(250, 204, 21, 0.38);
                color: #f4f6ff; text-decoration: none;
                font-size: .92rem; font-weight: 700; letter-spacing: .01em;
                white-space: nowrap; flex-shrink: 0;
                transition: all .16s ease;
            }
            .top-nav .krk9-home-btn:hover {
                background: rgba(250, 204, 21, 0.16);
                border-color: rgba(250, 204, 21, 0.72);
                color: #fff;
                box-shadow: 0 0 12px rgba(250, 204, 21, 0.22);
                transform: translateY(-1px);
            }
            .top-nav .krk9-home-avatar {
                width: 30px; height: 30px; border-radius: 50%; object-fit: contain;
                border: 1.5px solid rgba(250, 204, 21, 0.65);
                background: radial-gradient(circle at 50% 40%, #1d284d, #0b111f);
                flex-shrink: 0;
            }
            .top-nav .nav-links {
                display: flex; gap: 4px; align-items: center; flex-wrap: nowrap;
                flex: 1; justify-content: flex-start;
                overflow-x: auto; overflow-y: hidden;
                scrollbar-width: thin; scrollbar-color: #5865f2 #171b30;
                padding: 2px 4px 4px;
            }
            /* en pantallas estrechas el nav se desplaza: pista visible para no creer que faltan salas */
            .top-nav .nav-links { mask-image: linear-gradient(90deg, #000 92%, transparent); }
            .top-nav .nav-links::-webkit-scrollbar { height: 6px; display: block; }
            .top-nav .nav-links::-webkit-scrollbar-track { background: #171b30; border-radius: 3px; }
            .top-nav .nav-links::-webkit-scrollbar-thumb { background: #5865f2; border-radius: 3px; }
            .top-nav .nav-links::-webkit-scrollbar-thumb:hover { background: #7b85f7; }
            .top-nav .nav-group {
                display: inline-flex; align-items: center; gap: 3px;
                padding: 2px 4px; border-radius: 10px;
                background: rgba(255, 255, 255, 0.025);
                border: 1px solid rgba(255, 255, 255, 0.04);
                flex-shrink: 0;
            }
            .top-nav .nav-group.muted {
                background: transparent;
                border-color: transparent;
                padding: 2px 2px;
            }
            .top-nav .nav-sep {
                width: 1px; height: 20px; margin: 0 4px;
                background: linear-gradient(180deg, transparent, #384370, transparent);
                flex-shrink: 0;
            }
            .top-nav .nav-links a,
            .top-nav .nav-extra a {
                color: #cfd6f2; text-decoration: none; font-size: .82rem; font-weight: 600;
                padding: 6px 10px; border-radius: 7px; transition: all .15s;
                white-space: nowrap; border-bottom: 2px solid transparent;
            }
            .top-nav .nav-links a:hover:not(.disabled),
            .top-nav .nav-extra a:hover {
                background: rgba(88, 101, 242, 0.18); color: #ffffff;
            }
            .top-nav .nav-links a.active,
            .top-nav .nav-extra a.active {
                background: rgba(88, 101, 242, 0.24); color: #fff;
                border-bottom: 2px solid #5865f2;
            }
            .top-nav .nav-links a.disabled {
                opacity: 0.4; cursor: not-allowed; pointer-events: none;
                font-size: .78rem; padding: 5px 8px;
            }
            .top-nav .nav-right {
                display: flex; align-items: center; gap: 6px; flex-shrink: 0;
            }
            .top-nav .nav-extra {
                display: flex; align-items: center; gap: 4px;
            }
            .krk9-nav-toggle {
                background: rgba(42, 46, 84, 0.85); color: #d6ddfa; border: 1px solid #3c4678;
                border-radius: 8px; padding: 6px 10px; font-size: .76rem; font-weight: 600;
                cursor: pointer; transition: all .15s; white-space: nowrap; line-height: 1.2;
            }
            .krk9-nav-toggle:hover { background: #3f4880; color: #fff; border-color: #5865f2; }
            .krk9-radio-btn {
                background: rgba(42, 46, 84, 0.85); color: #d6ddfa; border: 1px solid #3c4678;
                border-radius: 8px; padding: 4px 8px; font-size: .8rem; cursor: pointer;
                line-height: 1.2; transition: all .15s;
            }
            .krk9-radio-btn:hover { background: #3f4880; border-color: #5865f2; }
            .krk9-radio-btn.muted { color: #f2a5b0; border-color: #6b2233; }
            .krk9-dock { display: grid; grid-template-columns: repeat(2, 30px); grid-auto-rows: 26px;
                gap: 4px; align-items: center; justify-items: center;
                padding: 5px; border: 1px solid rgba(88, 101, 242, 0.45); border-radius: 14px;
                background: rgba(88, 101, 242, 0.06); }
            /* flecha de ocultar: fila inferior, delgada y del ancho de los 3 botones */
            .krk9-dock .krk9-nav-toggle { font-size: 1.0625rem; }
            /* los cuatro botones pequeños del dock, del mismo tamaño */
            .krk9-dock > * { box-sizing: border-box; width: 30px; height: 26px; padding: 0;
                display: flex; align-items: center; justify-content: center;
                font-size: 1.0625rem; line-height: 1; border-radius: 8px;
                background: rgba(42, 46, 84, 0.85); color: #d6ddfa;
                border: 1px solid #3c4678;
                box-shadow: inset 0 1px 0 rgba(255,255,255,.06), 0 1px 2px rgba(0,0,0,.25);
                transition: all .15s; }
            .krk9-dock > *:hover { background: #3f4880; color: #fff; border-color: #5865f2; }
            .krk9-dock .krk9-bell { text-decoration: none; }
            .krk9-dock .krk9-nav-toggle { padding: 0; }
            .krk9-bell {
                position: relative; text-align: center; text-decoration: none;
                background: rgba(42, 46, 84, 0.85); color: #d6ddfa; border: 1px solid #3c4678;
                border-radius: 8px; padding: 0; font-size: 1.0625rem; line-height: 1;
                transition: all .15s;
            }
            .krk9-bell:hover { background: #3f4880; border-color: #5865f2; }
            .krk9-bell-count {
                position: absolute; top: -5px; right: -5px; min-width: 15px; height: 15px;
                border-radius: 999px; background: #e74c3c; color: #fff; font-size: .58rem;
                font-weight: 700; line-height: 15px; text-align: center; padding: 0 3px;
            }
            .krk9-bell-count[hidden] { display: none; }
            .krk9-nav-show {
                position: fixed; top: 8px; right: 14px; z-index: 1002;
                display: none; align-items: center; gap: 6px;
                background: rgba(22, 33, 62, 0.94); backdrop-filter: blur(10px);
                color: #cfd6ff; border: 1px solid #3b4275; border-radius: 999px;
                padding: 6px 13px; font-size: .8rem; font-weight: 600;
                cursor: pointer; box-shadow: 0 4px 16px rgba(0, 0, 0, 0.4);
                transition: all .15s;
            }
            .krk9-nav-show:hover { background: #5865f2; color: #fff; border-color: #5865f2; }
            .krk9-lang-menu { position: fixed; z-index: 1003; background: #161421; border: 1px solid #3c4678;
                border-radius: 10px; padding: 4px; display: flex; flex-direction: column; gap: 2px;
                box-shadow: 0 8px 24px rgba(0,0,0,.4); }
            .krk9-lang-menu[hidden] { display: none; }
            .krk9-lang-menu button { background: none; border: none; color: #d6ddfa; text-align: left;
                padding: 6px 10px; border-radius: 7px; cursor: pointer; font-size: .84rem; white-space: nowrap; }
            .krk9-lang-menu button:hover { background: #2a2e54; }
            .krk9-lang-menu button.active { background: #5865f2; color: #fff; }
            .krk9-nav-show.visible { display: inline-flex; }
            .top-nav .nav-links a.has-sub::after { content: '▾'; margin-left: 4px; font-size: .62rem; opacity: .7; }
            .krk9-submenu {
                position: fixed; z-index: 1000; width: 250px; max-height: 340px; overflow-y: auto;
                background: #10152b; border: 1px solid #3b4275; border-radius: 10px;
                box-shadow: 0 10px 30px rgba(0,0,0,.5); padding: 6px;
                display: none; font-size: .8rem;
            }
            .krk9-submenu.open { display: block; }
            .krk9-sub-head {
                display: flex; justify-content: space-between; align-items: center;
                color: #9aa4c0; font-size: .68rem; font-weight: 700; text-transform: uppercase;
                letter-spacing: .05em; padding: 5px 8px 7px;
            }
            .krk9-sub-count { background: #2a2a4a; color: #cfd6ff; border-radius: 999px; padding: 1px 7px; }
            .krk9-sub-list { display: flex; flex-direction: column; }
            .krk9-sub-item {
                color: #dbe2ff; text-decoration: none; padding: 6px 8px; border-radius: 6px;
                white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
            }
            .krk9-sub-item:hover { background: rgba(88,101,242,.22); color: #fff; }
            .krk9-sub-empty, .krk9-sub-loading { color: #777; padding: 6px 8px; }
            .krk9-sub-create {
                display: block; margin-top: 4px; padding: 7px 8px; border-radius: 6px;
                color: #7983f5; font-weight: 600; text-decoration: none;
                border-top: 1px solid #2a2a4a;
            }
            .krk9-sub-create:hover { background: rgba(88,101,242,.18); color: #fff; }
            @media (max-width: 900px) {
                .top-nav { padding: 6px 10px; gap: 6px; }
                .top-nav .nav-links { justify-content: flex-start; }
                .top-nav .krk9-home-btn { padding: 4px 10px 4px 5px; font-size: .82rem; }
                .top-nav .krk9-home-avatar { width: 26px; height: 26px; }
                .top-nav .nav-links a { font-size: .78rem; padding: 5px 8px; }
            }
        `;
        document.head.appendChild(style);
    }

    function isHomePath() {
        const p = (window.location && window.location.pathname) || '/';
        return p === '/' || p === '/index.html';
    }

    function renderGroup(items, activeId, isMuted) {
        const links = items.map(m => {
            const classes = ['module-btn'];
            if (m.id === activeId) classes.push('active');
            if (m.disabled) classes.push('disabled');
            const titleAttr = m.disabled ? ' title="Próximamente"' : '';
            const clickAttr = m.disabled ? ' onclick="return false;" tabindex="-1" aria-disabled="true"' : '';
            return `<a href="${m.href}" class="${classes.join(' ')}" data-section="${m.id}"${titleAttr}${clickAttr}>${m.label}</a>`;
        }).join('');
        return `<div class="nav-group${isMuted ? ' muted' : ''}">${links}</div>`;
    }

    function renderNav() {
        injectStyles();

        const host = document.getElementById('top-nav');
        if (!host) return;

        const activeId = host.dataset.active || '';
        const hideRooms = host.dataset.hideRooms === 'true' || isHomePath();

        // Optional page-specific extra buttons (e.g. 📜 ⚙️ on /chat, 🗂️ on /dictionary)
        const extraTpl = document.getElementById('nav-extra-template');
        const extraHtml = extraTpl ? extraTpl.innerHTML.trim() : '';

        const homeBtnHtml = hideRooms
            ? ''
            : `<a href="/" class="krk9-home-btn" title="Ir a inicio — KRK-9 · Rooms">
                   <img src="${PARROT_HD_URL}" class="krk9-home-avatar" alt="KRK-9">
                   <span>KRK-9 · Rooms</span>
               </a>`;

        const groupsHtml = MODULE_GROUPS
            .map((grp, idx) => renderGroup(grp, activeId, idx === MODULE_GROUPS.length - 1))
            .join('<span class="nav-sep" aria-hidden="true"></span>');

        host.className = 'top-nav';
        host.innerHTML = `
            ${homeBtnHtml}
            <div class="nav-links" id="nav-links">${groupsHtml}</div>
            <div class="nav-right">
                ${extraHtml ? `<div class="nav-extra">${extraHtml}</div>` : ''}
                <div class="krk9-dock">
                    <a class="krk9-bell" id="krk9-bell" href="/mail" title="Notificaciones">🔔<span class="krk9-bell-count" id="krk9-bell-count" hidden>0</span></a>
                    <button type="button" class="krk9-radio-btn krk9-lang-btn" id="krk9-lang-btn" title="Idioma" aria-haspopup="true" aria-expanded="false">🌐 ES</button>
                    <button type="button" class="krk9-radio-btn" id="krk9-radio-mute" title="Silenciar radio" aria-label="Silenciar radio">🔊</button>
                    <button type="button" class="krk9-nav-toggle" id="krk9-nav-hide" title="Ocultar barra" aria-label="Ocultar barra">👁</button>
                </div>
            </div>
        `;

        // Submenús de hover (si nav_submenu.js está cargado)
        if (window.KRK9_SUBMENU) {
            host.querySelectorAll('.module-btn[data-section]').forEach(link => {
                const id = link.dataset.section;
                if (!WITH_SUBMENU.has(id)) return;
                let panel = document.getElementById('krk9-submenu-' + id);
                if (!panel) {
                    panel = document.createElement('div');
                    panel.id = 'krk9-submenu-' + id;
                    panel.className = 'krk9-submenu';
                    document.body.appendChild(panel);
                }
                window.KRK9_SUBMENU.attach(link, id, panel);
            });
        }

        let showBtn = document.getElementById('krk9-nav-show');
        if (!showBtn) {
            showBtn = document.createElement('button');
            showBtn.type = 'button';
            showBtn.id = 'krk9-nav-show';
            showBtn.className = 'krk9-nav-show';
            showBtn.title = 'Mostrar menú principal';
            showBtn.textContent = '☰ Menú';
            document.body.appendChild(showBtn);
        }

        function updateHeightVar(hidden) {
            const h = hidden ? 0 : Math.ceil(host.getBoundingClientRect().height || 58);
            document.documentElement.style.setProperty('--krk9-nav-height', h + 'px');
            document.dispatchEvent(new CustomEvent('krk9:navchange', { detail: { hidden, height: h } }));
        }

        function applyHidden(hidden) {
            const eye = document.getElementById('krk9-nav-hide');
            if (eye) {
                eye.textContent = '🙈';
                eye.title = hidden ? 'Mostrar barra' : 'Ocultar barra';
            }
            // Al ocultar la barra, el submenú abierto se cierra: si no, queda debajo del
            // botón ☰ Menú que aparece en la esquina para desocultar el dashboard.
            if (hidden) document.querySelectorAll('.krk9-submenu.open').forEach(p => p.classList.remove('open'));
            host.classList.toggle('krk9-hidden', hidden);
            showBtn.classList.toggle('visible', hidden);
            document.body.classList.toggle('krk9-nav-hidden', hidden);
            // Al ocultar el dashboard vuelve el menú de la jaula (☰ Menú lo había plegado).
            if (hidden) document.querySelectorAll('.crumb-row').forEach(f => f.classList.remove('hidden'));
            try { localStorage.setItem(STORAGE_KEY, hidden ? '1' : '0'); } catch (e) {}
            updateHeightVar(hidden);
            // La esquina cambia de tamaño al ocultar/mostrar la barra: la fila de migas
            // vuelve a reservar su ancho (marcarEsquina se define más abajo).
            if (window.krk9MarcarEsquina) window.krk9MarcarEsquina();
        }

        document.getElementById('krk9-nav-hide').addEventListener('click', () => applyHidden(true));

        // Idioma: menú del nav (en todas las páginas). Guarda la preferencia y avisa a la página.
        const langBtn = document.getElementById('krk9-lang-btn');
        const langMenu = document.createElement('div');
        langMenu.className = 'krk9-lang-menu';
        langMenu.id = 'krk9-lang-menu';
        langMenu.hidden = true;
        langMenu.innerHTML = ['es|🇪🇸 ES', 'en|🇬🇧 EN', 'de|🇩🇪 DE']
            .map(x => { const [code, label] = x.split('|'); return `<button type="button" data-lang="${code}">${label}</button>`; }).join('');
        document.body.appendChild(langMenu);
        const langNow = () => { try { return localStorage.getItem('krk9_ideas_lang') || 'es'; } catch (e) { return 'es'; } };
        function syncLangBtn() {
            const lang = langNow();
            const flag = { es: '🇪🇸', en: '🇬🇧', de: '🇩🇪' }[lang] || '🌐';
            langBtn.textContent = flag + ' ' + lang.toUpperCase();
            langMenu.querySelectorAll('button').forEach(b => b.classList.toggle('active', b.dataset.lang === lang));
        }
        langBtn.addEventListener('click', (e) => {
            e.stopPropagation();
            const open = langMenu.hidden;
            if (open) {
                const r = langBtn.getBoundingClientRect();
                langMenu.style.right = Math.max(8, window.innerWidth - r.right) + 'px';
                langMenu.style.top = (r.bottom + 4) + 'px';
            }
            langMenu.hidden = !open;
            langBtn.setAttribute('aria-expanded', String(open));
        });
        langMenu.querySelectorAll('button').forEach(b => b.addEventListener('click', () => {
            try { localStorage.setItem('krk9_ideas_lang', b.dataset.lang); } catch (e) {}
            langMenu.hidden = true;
            langBtn.setAttribute('aria-expanded', 'false');
            syncLangBtn();
            document.dispatchEvent(new CustomEvent('krk9:langselect', { detail: { lang: b.dataset.lang } }));
        }));
        document.addEventListener('click', (e) => {
            if (!langMenu.hidden && !langMenu.contains(e.target) && e.target !== langBtn) { langMenu.hidden = true; langBtn.setAttribute('aria-expanded', 'false'); }
        });
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') { langMenu.hidden = true; langBtn.setAttribute('aria-expanded', 'false'); }
        });
        syncLangBtn();

        // Botón pequeño de radio: enciende/apaga el widget y silencia.
        // Corneta: silencio temporal de TODO (radio incluida, que sigue encendida).
        const muteBtn = document.getElementById('krk9-radio-mute');
        function isMuted() {
            try { return !!JSON.parse(localStorage.getItem('krk9_master_muted') || 'false'); }
            catch (e) { return false; }
        }
        function syncMuteBtn() {
            const muted = isMuted();
            muteBtn.classList.toggle('muted', muted);
            muteBtn.textContent = muted ? '🔇' : '🔊';
            muteBtn.title = muted ? 'Quitar silencio' : 'Silenciar todo';
            muteBtn.setAttribute('aria-pressed', String(muted));
        }
        muteBtn.addEventListener('click', () => {
            const muted = !isMuted();
            try { localStorage.setItem('krk9_master_muted', JSON.stringify(muted)); } catch (e) {}
            document.dispatchEvent(new CustomEvent('krk9:radiomute', { detail: { muted } }));
            document.dispatchEvent(new CustomEvent('krk9:mastermute', { detail: { muted } }));
            syncMuteBtn();
        });
        document.addEventListener('krk9:radiomute', syncMuteBtn);
        document.addEventListener('krk9:mastermute', syncMuteBtn);
        syncMuteBtn();

        // Campanita: suma lo no leído de Gmail, del canal cgAlpha y de los canales
        // de YouTube que sigue el usuario (suscripciones → vídeo nuevo).
        const bell = document.getElementById('krk9-bell-count');
        async function refreshBell() {
            let mail = 0, krk9 = 0, yt = 0, ytItems = [], src = {mail: true, krk9: true, youtube: true};
            try {
                const n = await (await fetch('/api/notify')).json();
                if (n.ok) { krk9 = n.krk9 || 0; yt = n.youtube || 0; ytItems = n.youtube_items || []; if (n.sources) src = n.sources; }
            } catch (e) {}
            if (src.mail) try {
                const res = await fetch('/api/mail/list?mailbox=inbox&page_size=30');
                const d = await res.json();
                mail = (d.messages || []).filter(m => m.unread).length;
            } catch (e) {}
            const total = mail + krk9 + yt;
            // La lista de correo solo trae la primera página (30): si está llena de
            // no leídos, hay más, así que se marca con «+» en vez de dar un número falso.
            const more = mail >= 30;
            const label = total > 99 ? '99+' : String(total) + (more ? '+' : '');
            bell.textContent = label;
            bell.hidden = total === 0;
            const b = document.getElementById('krk9-bell');
            if (b) {
                const parts = [];
                if (mail) parts.push(`${mail}${more ? '+' : ''} correo(s) sin leer`);
                if (krk9) parts.push(`${krk9} aviso(s) del canal cgAlpha`);
                if (yt) parts.push(`${yt} vídeo(s) nuevo(s) de YouTube`);
                b.title = parts.length ? parts.join(' · ') : 'Notificaciones';
                b.dataset.detail = JSON.stringify({mail, krk9, yt, ytItems});
            }
        }
        refreshBell();
        setInterval(refreshBell, 120_000);
        window.krk9RefreshBell = refreshBell;   // otras páginas (Messages) apagan la campanita al marcar leído
        showBtn.addEventListener('click', () => applyHidden(false));

        // La esquina del dashboard flota sobre la primera fila del contenido: la fila
        // de migas (con su buscador) se estira hasta los bordes de la ventana y reserva
        // el ancho de la esquina para que nada quede debajo.
        const marcarEsquina = () => {
            const ids = ['krk9-bell', 'krk9-lang-btn', 'krk9-radio-mute', 'krk9-nav-hide', 'krk9-nav-show'];
            const xs = ids.map(id => {
                const e = document.getElementById(id);
                const r = e && e.getBoundingClientRect();
                return r && r.width ? r.left : Infinity;
            });
            const fila = document.querySelector('.crumb-row');
            const vw = document.documentElement.clientWidth;   // sin la barra de desplazamiento
            // Con la barra oculta la esquina queda vacía (el ☰ Menú vive en la fila).
            const minX = document.body.classList.contains('krk9-nav-hidden') ? Infinity : Math.min(...xs);
            const reserva = fila && isFinite(minX) ? Math.max(0, Math.round(vw - minX + 10)) : 0;
            // Cuánto le falta a la fila para tocar los bordes: se mide sobre su contenedor
            // (.wrap, con su margen automático), no sobre la fila ya estirada.
            const caja = fila && (fila.closest('.wrap') || fila.parentElement);
            let izq = 0, der = 0;
            if (caja) {
                const cr = caja.getBoundingClientRect();
                const s = getComputedStyle(caja);
                izq = Math.max(0, Math.round(cr.left + parseFloat(s.paddingLeft || 0)));
                der = Math.max(0, Math.round(vw - (cr.right - parseFloat(s.paddingRight || 0))));
            }
            const raiz = document.documentElement.style;
            raiz.setProperty('--krk9-esquina', reserva + 'px');
            raiz.setProperty('--krk9-fila-izq', izq + 'px');
            raiz.setProperty('--krk9-fila-der', der + 'px');
        };
        marcarEsquina();
        window.krk9MarcarEsquina = marcarEsquina;  // la sala la vuelve a medir al abrirse
        window.addEventListener('resize', marcarEsquina);

        window.addEventListener('resize', () => {
            const hidden = host.classList.contains('krk9-hidden');
            updateHeightVar(hidden);
        });

        let initiallyHidden = false;
        try { initiallyHidden = localStorage.getItem(STORAGE_KEY) === '1'; } catch (e) {}
        // Páginas que arrancan con el dashboard plegado (la jaula: su menú va arriba y basta).
        if (document.body.hasAttribute('data-nav-inicio-oculto')) initiallyHidden = true;
        applyHidden(initiallyHidden);
        requestAnimationFrame(() => updateHeightVar(initiallyHidden));

        // Widget global KRK-9 (FAB + drawer en todas las páginas con nav.js)
        if (!document.getElementById('krk9-widget-css')) {
            const link = document.createElement('link');
            link.id = 'krk9-widget-css';
            link.rel = 'stylesheet';
            link.href = '/static/krk9_widget.css';
            document.head.appendChild(link);
        }
        if (!document.getElementById('krk9-widget-js')) {
            const script = document.createElement('script');
            script.id = 'krk9-widget-js';
            script.src = '/static/krk9_widget.js';
            script.defer = true;
            document.body.appendChild(script);
        }
        // Bus de la radio de fondo: la música suena en una ventana aparte que
        // sobrevive a la navegación (si el navegador no lo permite, cada vista
        // reproduce por su cuenta).
        if (!window.KRK9RadioBus && !document.getElementById('krk9-radio-bus-js')) {
            const bs = document.createElement('script');
            bs.id = 'krk9-radio-bus-js';
            bs.src = '/static/krk9_radio_bus.js';
            bs.defer = true;
            document.body.appendChild(bs);
        }
        // Widgets del escritorio (radio, mercado, notificaciones) en todas las páginas.
        // Se marca ANTES de cargar: el script en curso aún no define KRK9Widgets y
        // sin esto una segunda llamada a renderNav lo cargaría dos veces.
        if (!window.KRK9Widgets && !document.getElementById('krk9-widgets-js') && !window.__kdwLoading) {
            window.__kdwLoading = true;
            const ws = document.createElement('script');
            ws.id = 'krk9-widgets-js';
            ws.src = '/static/krk9_widgets.js';
            ws.defer = true;
            document.body.appendChild(ws);
        }
    }

    if (document.getElementById('top-nav')) {
        renderNav();
    } else if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', renderNav);
    } else {
        renderNav();
    }
})();
