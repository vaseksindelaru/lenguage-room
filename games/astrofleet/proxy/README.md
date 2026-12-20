# 🚀 AstroFleet — Documentación del Proyecto

> *"Space Quest meets Duolingo, pero donde morir es gracioso y el alemán te salva la vida"*

---

## 📁 Estructura del Repositorio

```
roger-main/
├── astrofleet-proxy/       ← Servidor Node.js (desplegado en Railway)
│   ├── server.js           ← Proxy entre el juego y API de Gemini
│   ├── package.json
│   └── .env.example        ← Plantilla de variables de entorno
│
└── astrofleet-game/        ← Juego en Phaser.js (Frontend)
    ├── src/
    │   ├── scenes/         ← Escenas del juego (Menú, Juego, Diálogo)
    │   ├── services/       ← Conexión con Proxy e IA
    │   └── constants.js    ← Configuración global y vocabulario
    └── index.html
```

---

## 🛠️ Setup Inicial

### Paso 1: Desplegar el Proxy (Backend)

```bash
cd astrofleet-proxy
npm install

# Copiar el archivo de ejemplo
cp .env.example .env
# Editar .env con tu API key real de Gemini

# Probar localmente
npm run dev
# → El proxy corre en http://localhost:3000
```

**Desplegar en Railway (gratis):**
1. Ve a [railway.app](https://railway.app) → New Project → Deploy from GitHub
2. Selecciona este repo
3. En Settings → Variables, añade:
   - `GEMINI_API_KEY` = tu key
   - `GAME_AUTH_SECRET` = un token aleatorio (ej: `astrofleet-secret-2026`)
4. Railway te dará una URL como `https://astrofleet-xxxxx.railway.app`

### Paso 2: Ejecutar el Juego (Frontend)

El juego está construido con Phaser 3 y Vite.

```bash
cd astrofleet-game
npm install
npm run dev
```

1. Abre el navegador en `http://localhost:5173`.
2. Asegúrate de que en `astrofleet-game/src/constants.js` la constante `PROXY_URL` coincide con tu URL de Railway.

---

## 🎮 Mecánicas del Juego

- **Exploración**: Muévete con las flechas del teclado.
- **Interacción**: Acércate a un NPC y presiona **E** para abrir la terminal de comunicación.
- **Aprendizaje**: Escribe en el idioma objetivo (Alemán). La IA evaluará tu respuesta.
- **Consecuencias**: Si respondes correctamente, se activarán acciones en el mundo (ej: abrir puertas).

---

## 🤖 Endpoints del Proxy

| Endpoint | Método | Descripción |
|----------|--------|-------------|
| `GET /health` | GET | Verificar que el proxy está vivo |
| `POST /npc` | POST | Interacción con NPCs |
| `POST /narrate` | POST | Narración de objetos |

---

## ⚠️ Seguridad

- La **API Key de Gemini** nunca se expone en el frontend.
- Todas las peticiones al proxy requieren el header `x-astrofleet-secret`.
- El servidor proxy actúa como filtro para evitar abusos de la API de Google.
