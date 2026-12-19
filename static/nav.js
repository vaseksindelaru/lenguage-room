/**
 * Shared KRK-9 top dashboard bar across all pages.
 * - Fixed at top with hide/show toggle (persisted in localStorage)
 * - Same module links on every page:
 *   🏠 Rooms (omitted on home '/'), 📰 Briefing, 💬 Chat, 📖 Dictionary,
 *   📚 Library, 📖 Story, 💡 Ideas, 🎮 Games
 */
(function () {
    const STORAGE_KEY = 'krk9_nav_hidden';

    const MODULES = [
        { id: 'rooms',      label: '🏠 Rooms',      href: '/' },
        { id: 'briefing',   label: '📰 Briefing',   href: '/news' },
        { id: 'chat',       label: '💬 Chat',       href: '/chat' },
        { id: 'dictionary', label: '📖 Dictionary', href: '/dictionary' },
        { id: 'library',    label: '📚 Library',    href: '#', disabled: true },
        { id: 'story',      label: '📜 Story',      href: '/story' },
        { id: 'ideas',      label: '💡 Ideas',      href: '/ideas' },
        { id: 'projects',   label: '📁 Proyectos',  href: '/projects' },
        { id: 'charts',     label: '📈 Charts',     href: '/charts' },
        { id: 'calendar',   label: '📅 Calendar',   href: '/calendar' },
        { id: 'mail',       label: '📧 Correos',    href: '/mail' },
        { id: 'games',      label: '🎮 Games',      href: '#', disabled: true },
    ];

    // Módulos con variedad: al pasar el cursor despliegan su lista real + «Crear».
    const WITH_SUBMENU = new Set(['projects', 'ideas', 'news', 'briefing', 'story', 'chat', 'charts', 'dictionary', 'calendar', 'mail']);

    function injectStyles() {
        if (document.getElementById('krk9-nav-styles')) return;
        const style = document.createElement('style');
        style.id = 'krk9-nav-styles';
        style.textContent = `
            :root { --krk9-nav-height: 54px; }
            body:not([data-no-body-pad="true"]) {
                padding-top: var(--krk9-nav-height, 54px) !important;
                transition: padding-top .2s ease;
            }
            .top-nav {
                position: fixed; top: 0; left: 0; right: 0; z-index: 1001;
                display: flex; align-items: center; justify-content: space-between; gap: 10px;
                padding: 8px 16px; background: rgba(22, 33, 62, 0.92);
                backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px);
                border-bottom: 1px solid #2a2a4a;
                transition: transform .22s ease, opacity .2s ease;
            }
            .top-nav.krk9-hidden {
                transform: translateY(-100%);
                opacity: 0;
                pointer-events: none;
            }
            .top-nav .brand {
                color: #5865f2; font-size: 1.05rem; font-weight: 700;
                text-decoration: none; white-space: nowrap; flex-shrink: 0;
                padding: 5px 8px; border-radius: 8px;
            }
            .top-nav .brand:hover { background: rgba(88, 101, 242, 0.12); }
            .top-nav .nav-links {
                display: flex; gap: 4px; align-items: center; flex-wrap: wrap;
                flex: 1; justify-content: center;
            }
            .top-nav .nav-links a,
            .top-nav .nav-extra a {
                color: #ccc; text-decoration: none; font-size: .85rem; font-weight: 600;
                padding: 6px 11px; border-radius: 8px; transition: all .15s;
                white-space: nowrap; border-bottom: 2px solid transparent;
            }
            .top-nav .nav-links a:hover:not(.disabled),
            .top-nav .nav-extra a:hover {
                background: rgba(88, 101, 242, 0.15); color: #7983f5;
            }
            .top-nav .nav-links a.active,
            .top-nav .nav-extra a.active {
                background: rgba(88, 101, 242, 0.2); color: #7983f5;
                border-bottom: 2px solid #5865f2;
            }
            .top-nav .nav-links a.disabled {
                opacity: 0.45; cursor: not-allowed; pointer-events: none;
            }
            .top-nav .nav-right {
                display: flex; align-items: center; gap: 6px; flex-shrink: 0;
            }
            .top-nav .nav-extra {
                display: flex; align-items: center; gap: 4px;
            }
            .krk9-nav-toggle {
                background: rgba(42, 42, 74, 0.75); color: #ccc; border: 1px solid #383862;
                border-radius: 8px; padding: 5px 10px; font-size: .78rem; font-weight: 600;
                cursor: pointer; transition: all .15s; white-space: nowrap; line-height: 1.2;
            }
            .krk9-nav-toggle:hover { background: #3a3a5a; color: #fff; border-color: #5865f2; }
            .krk9-nav-show {
                position: fixed; top: 8px; right: 14px; z-index: 1002;
                display: none; align-items: center; gap: 6px;
                background: rgba(22, 33, 62, 0.92); backdrop-filter: blur(10px);
                color: #cfd6ff; border: 1px solid #3b4275; border-radius: 999px;
                padding: 6px 13px; font-size: .8rem; font-weight: 600;
                cursor: pointer; box-shadow: 0 4px 16px rgba(0, 0, 0, 0.4);
                transition: all .15s;
            }
            .krk9-nav-show:hover { background: #5865f2; color: #fff; border-color: #5865f2; }
            .krk9-nav-show.visible { display: inline-flex; }
            .top-nav .nav-links a.has-sub::after { content: '▾'; margin-left: 4px; font-size: .62rem; opacity: .7; }
            .krk9-submenu {
                position: fixed; z-index: 1002; width: 250px; max-height: 340px; overflow-y: auto;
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
            @media (max-width: 760px) {
                .top-nav { padding: 6px 10px; gap: 6px; }
                .top-nav .nav-links {
                    flex-wrap: nowrap; overflow-x: auto; justify-content: flex-start;
                    scrollbar-width: none;
                }
                .top-nav .nav-links::-webkit-scrollbar { display: none; }
                .top-nav .nav-links a { font-size: .78rem; padding: 5px 8px; }
            }
        `;
        document.head.appendChild(style);
    }

    function isHomePath() {
        const p = (window.location && window.location.pathname) || '/';
        return p === '/' || p === '/index.html';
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

        const linksHtml = MODULES
            .filter(m => !(hideRooms && m.id === 'rooms'))
            .map(m => {
                const classes = ['module-btn'];
                if (m.id === activeId) classes.push('active');
                if (m.disabled) classes.push('disabled');
                const titleAttr = m.disabled ? ' title="Próximamente"' : '';
                const clickAttr = m.disabled ? ' onclick="return false;" tabindex="-1" aria-disabled="true"' : '';
                return `<a href="${m.href}" class="${classes.join(' ')}" data-section="${m.id}"${titleAttr}${clickAttr}>${m.label}</a>`;
            })
            .join('');

        host.className = 'top-nav';
        host.innerHTML = `
            <a href="/" class="brand" title="Inicio — Rooms">🎧 KRK-9</a>
            <div class="nav-links" id="nav-links">${linksHtml}</div>
            <div class="nav-right">
                ${extraHtml ? `<div class="nav-extra">${extraHtml}</div>` : ''}
                <button type="button" class="krk9-nav-toggle" id="krk9-nav-hide" title="Ocultar barra">▲ Ocultar</button>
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
            const h = hidden ? 0 : Math.ceil(host.getBoundingClientRect().height || 54);
            document.documentElement.style.setProperty('--krk9-nav-height', h + 'px');
            document.dispatchEvent(new CustomEvent('krk9:navchange', { detail: { hidden, height: h } }));
        }

        function applyHidden(hidden) {
            host.classList.toggle('krk9-hidden', hidden);
            showBtn.classList.toggle('visible', hidden);
            document.body.classList.toggle('krk9-nav-hidden', hidden);
            try { localStorage.setItem(STORAGE_KEY, hidden ? '1' : '0'); } catch (e) {}
            updateHeightVar(hidden);
        }

        document.getElementById('krk9-nav-hide').addEventListener('click', () => applyHidden(true));
        showBtn.addEventListener('click', () => applyHidden(false));

        window.addEventListener('resize', () => {
            const hidden = host.classList.contains('krk9-hidden');
            updateHeightVar(hidden);
        });

        let initiallyHidden = false;
        try { initiallyHidden = localStorage.getItem(STORAGE_KEY) === '1'; } catch (e) {}
        applyHidden(initiallyHidden);
        requestAnimationFrame(() => updateHeightVar(initiallyHidden));
    }

    if (document.getElementById('top-nav')) {
        renderNav();
    } else if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', renderNav);
    } else {
        renderNav();
    }
})();
