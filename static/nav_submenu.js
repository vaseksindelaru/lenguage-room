/**
 * Submenú de hover para la barra KRK-9 (se usa desde nav.js).
 * Cada módulo con variedad muestra, al pasar el cursor, la lista de sus
 * elementos reales y una entrada «＋ Crear …» que lleva a la página con el
 * formulario ya abierto.
 */
(function () {
    const USER_ID = 'legacy_vaclav';
    const CACHE_TTL = 20000;
    const cache = {}; // id -> {at, items}

    const u = encodeURIComponent;
    const HUB = {
        projects: { title: 'Proyectos', route: '/projects', create: 'Crear proyecto', api: '/api/ideas/data', pick: d => (d.projects || []).map(p => ({ name: p.name, href: `/projects?project=${u(p.id)}` })) },
        ideas:    { title: 'Ideas',    route: '/ideas',    create: 'Crear idea',     api: '/api/ideas/data', pick: d => (d.ideas || []).map(i => ({ name: i.title || i.id, href: `/ideas?idea=${u(i.id)}` })) },
        news:     { title: 'Noticias', route: '/news',     create: 'Crear espacio',  api: '/api/rooms?user_id=' + USER_ID, pick: d => (d.rooms || []).filter(r => r.type === 'news' || r.type === 'briefing').map(r => ({ name: r.name, href: `/news-config?ws=${u(r.id)}` })) },
        story:    { title: 'Story',    route: '/story',    create: 'Crear historia', local: 'rw_scene_builder_custom_scenes', pickRaw: raw => { try { const a = JSON.parse(raw); return (Array.isArray(a) ? a : Object.values(a || {})).map(s => ({ name: s.title || s.name || s.id, href: `/story?scene=${u(s.sceneId || s.id)}` })); } catch (e) { return []; } } },
        chat:     { title: 'Chat',     route: '/chat',     create: 'Nueva sala',     api: '/api/rooms?user_id=' + USER_ID, pick: d => (d.rooms || []).filter(r => r.type === 'chat' || r.type === 'conversation').map(r => ({ name: r.name, href: `/chat?ws=${u(r.id)}` })) },
        charts:   { title: 'Charts',   route: '/charts',   create: 'Añadir valor',   api: '/api/charts/symbols', pick: d => (d.symbols || []).map(s => ({ name: `${s.symbol}${s.name && s.name !== s.symbol ? ' · ' + s.name : ''}`, href: `/charts?symbol=${u(s.symbol)}` })) },
        dictionary: { title: 'Dictionary', route: '/dictionary', create: 'Crear lista', local: 'dictionaryLists', pickRaw: raw => { try { const d = JSON.parse(raw); return ['default', ...((d.lists || []).map(l => l.name))].map(n => ({ name: n, href: `/dictionary?list=${u(n)}` })); } catch (e) { return []; } } },
        calendar: { title: 'Calendar', route: '/calendar', create: 'Nuevo evento', api: '/api/calendar/events?user_id=' + USER_ID, pick: d => (d.events || []).slice(0, 6).map((e, i) => ({ name: e.summary || e.title, href: `/calendar?event=${i}` })) },
        mail:     { title: 'Messages', route: '/mail',     create: 'Escribir / enviar', api: '/api/mail/mailboxes', pick: d => (Array.isArray(d) ? d : d.mailboxes || []).slice(0, 6).map(m => { const b = String(m.name || m).replace(/^raw_/, ''); return { name: b, href: `/mail?mailbox=${u(b)}` }; }) },
        games:    { title: 'Games', route: '/games/astrofleet', create: 'Jugar', api: '', pick: () => [], staticItems: [{ name: '🚀 AstroFleet: Language Quest', href: '/games/astrofleet' }] },
        library:  { title: 'Library', route: '/library', create: 'Añadir material', api: '/api/library/data', pick: d => (d.items || []).slice(0, 12).map(it => ({ name: `${(d.fields?.[it.field]?.icon) || '🗂'} ${it.title}`, href: `/library?field=${u(it.field)}` })) },
        study:    { title: 'Cage Classrooms', route: '/studying-room?home=1', create: 'Crear sala de estudio', api: '/api/study/rooms', pick: d => (d.rooms || []).map(r => ({ name: `${r.icon || '🎓'} ${r.name}${r.chapter ? ' · ' + r.chapter : ''}`, href: `/studying-room?room=${u(r.id)}` })) },
    };

    // La barra llama «Briefing» a /news: mismo grupo.
    HUB.briefing = HUB.news;

    async function fetchItems(id) {
        const hub = HUB[id];
        if (!hub) return [];
        if (hub.staticItems) return hub.staticItems;
        if (hub.local) return hub.pickRaw(localStorage.getItem(hub.local) || '');
        const hit = cache[id];
        if (hit && Date.now() - hit.at < CACHE_TTL) return hit.items;
        try {
            const r = await fetch(hub.api);
            const d = await r.json();
            const items = hub.pick(d).slice(0, 12);
            cache[id] = { at: Date.now(), items };
            return items;
        } catch (e) {
            return (hit && hit.items) || [];
        }
    }

    function buildPanel(hub, items) {
        const rows = items.length
            ? items.map(it => `<a href="${it.href}" class="krk9-sub-item">${escapeHtml(it.name)}</a>`).join('')
            : '<span class="krk9-sub-empty">Aún no hay elementos</span>';
        return `
            <div class="krk9-sub-head">${hub.title} <span class="krk9-sub-count">${items.length}</span></div>
            <div class="krk9-sub-list">${rows}</div>
            <a href="${hub.route}" class="krk9-sub-item krk9-sub-open" style="border-top:1px solid #2a2a4a;margin-top:4px;">↗ Abrir ${hub.title} completo</a>
            <a href="${hub.route}" class="krk9-sub-create">＋ ${hub.create}</a>
        `;
    }

    function escapeHtml(s) {
        return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    }

    function attach(link, id, panel) {
        const hub = HUB[id];
        if (!hub) return;
        let hideTimer = null;
        let built = false;

        const show = () => {
            clearTimeout(hideTimer);
            // Solo un submenú abierto a la vez.
            document.querySelectorAll('.krk9-submenu.open').forEach(p => { if (p !== panel) p.classList.remove('open'); });
            if (!built) {
                built = true;
                panel.innerHTML = '<div class="krk9-sub-loading">Cargando…</div>';
                fetchItems(id).then(items => { panel.innerHTML = buildPanel(hub, items); });
            }
            const rect = link.getBoundingClientRect();
            // Deja libre la esquina derecha de la barra (campana, idioma, sonido, ocultar y
            // el botón ☰ Menú que desoculta el dashboard): el panel no debe quedar debajo.
            const esquina = ['krk9-bell', 'krk9-lang-btn', 'krk9-radio-mute', 'krk9-nav-hide', 'krk9-nav-show']
                .map(id => document.getElementById(id))
                .reduce((min, b) => {
                    if (!b) return min;
                    const r = b.getBoundingClientRect();
                    return r.width ? Math.min(min, r.left) : min;
                }, window.innerWidth);
            const ancho = panel.offsetWidth || 250;
            panel.style.left = Math.max(8, Math.min(rect.left, esquina - 12 - ancho)) + 'px';
            // El panel se abre por debajo del dashboard, nunca encima de él; con la barra
            // oculta, desde el extremo superior. Y nunca tapa el menú de la jaula (migas
            // + fila de herramientas), que sigue siendo clicable encima del panel.
            const barra = document.querySelector('.top-nav');
            const oculta = document.body.classList.contains('krk9-nav-hidden');
            const borde = !oculta && barra ? barra.getBoundingClientRect().bottom : 0;
            const filas = ['.crumb-row', '#viewTools']
                .map(sel => document.querySelector(sel))
                .filter(e => e && e.getBoundingClientRect().height);
            const bajoCage = filas.length ? Math.max(...filas.map(e => e.getBoundingClientRect().bottom)) : 0;
            panel.style.top = Math.max(oculta ? 4 : rect.bottom + 4, borde + 4, bajoCage + 6) + 'px';
            panel.classList.add('open');
        };
        const hide = () => { hideTimer = setTimeout(() => panel.classList.remove('open'), 180); };

        link.classList.add('has-sub');
        link.addEventListener('mouseenter', show);
        link.addEventListener('focus', show);
        link.addEventListener('mouseleave', hide);
        panel.addEventListener('mouseenter', () => clearTimeout(hideTimer));
        panel.addEventListener('mouseleave', hide);
        // Clic corto en el módulo sigue abriendo la página completa.
    }

    window.KRK9_SUBMENU = { HUB, attach, fetchItems, buildPanel };
})();
