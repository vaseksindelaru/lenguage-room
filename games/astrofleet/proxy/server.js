// ============================================================
//  AstroFleet — Gemini Proxy Server
//  Intermediario seguro entre el juego (Frontend) y Gemini API
//  Despliega en Railway.app (gratis) en 5 minutos
// ============================================================

const express = require("express");
const fetch = require("node-fetch");
const cors = require("cors");
const app = express();

app.use(cors({
    origin: "*",
    methods: ["GET", "POST", "OPTIONS"],
    allowedHeaders: ["Content-Type", "x-astrofleet-secret"]
}));
app.use(express.json({ limit: "10kb" })); // Limitar tamaño de requests

// ── Seguridad básica ──────────────────────────────────────────
const GEMINI_API_KEY = process.env.GEMINI_API_KEY;
const GAME_AUTH_SECRET = process.env.GAME_AUTH_SECRET || process.env.ROBLOX_SECRET; // Token secreto para validar requests
const PORT = process.env.PORT || 8080;

if (!GEMINI_API_KEY) {
    console.error("❌ FATAL: GEMINI_API_KEY no está definida como variable de entorno.");
    process.exit(1);
}

// ── Modelo de Gemini a usar ───────────────────────────────────
const GEMINI_MODEL = "gemini-2.0-flash";
const GEMINI_URL = `https://generativelanguage.googleapis.com/v1beta/models/${GEMINI_MODEL}:generateContent?key=${GEMINI_API_KEY}`;

// ── Middleware: verificar que la request viene de nuestro juego ─
function verifyGameSecret(req, res, next) {
    const secret = req.headers["x-astrofleet-secret"];
    // Si GAME_AUTH_SECRET está definido, lo verificamos. Si no, saltamos (modo dev).
    if (GAME_AUTH_SECRET && secret !== GAME_AUTH_SECRET) {
        console.warn("⚠️  Request sin token válido rechazada.");
        return res.status(401).json({ error: "Unauthorized" });
    }
    next();
}

// ── Helpers ───────────────────────────────────────────────────

/** Construye el prompt del NPC para Gemini */
function buildNPCPrompt(npcPersonality, playerMessage, targetLanguage, playerLevel) {
    return `
Eres ${npcPersonality} en una nave espacial de comedia de ciencia ficción.
El jugador está aprendiendo ${targetLanguage} (nivel ${playerLevel}/10).
Tu misión:
1. Responde EN PERSONAJE en ${targetLanguage} (máx 2 oraciones, vocabulario apropiado para nivel ${playerLevel}).
2. Evalúa si el jugador usó correctamente el idioma.
3. Decide la acción del juego.

Mensaje del jugador: "${playerMessage}"

Responde ÚNICAMENTE con este JSON válido (sin markdown, sin texto extra):
{
  "npc_dialogue": "Tu respuesta en ${targetLanguage} aquí",
  "evaluation": "correct | partial | incorrect",
  "game_action": "open_door | deny_access | give_hint | laugh_sarcastically | call_security",
  "feedback_es": "Tip de máx 12 palabras en español para el jugador",
  "xp_reward": 0
}

Reglas de XP: correct=25, partial=10, incorrect=0.
Reglas de acción: solo abre la puerta si evaluation es "correct".
  `.trim();
}

/** Construye el prompt del Narrador Sarcástico */
function buildNarratorPrompt(objectName, objectDescription, targetLanguage, playerLevel) {
    return `
Eres el narrador sarcástico de un videojuego espacial cómico estilo Space Quest de los años 90.
El jugador (nivel ${playerLevel}/10 de ${targetLanguage}) acaba de examinar: "${objectName}" (${objectDescription}).

Escribe UNA descripción sarcástica de máximo 30 palabras en español.
Incluye una referencia burlona a que debería saber cómo se dice esto en ${targetLanguage}.
No uses markdown. Solo texto plano y gracioso.
  `.trim();
}

/** Local Brain para desarrollo sin Gemini API Key */
function handleLocalEval(playerMessage, targetLanguage) {
    const msg = playerMessage.toLowerCase();
    const lang = targetLanguage.toLowerCase();

    // Diccionario de Respuestas Divertidas por Idioma
    const responses = {
        'german': {
            win: "Na gut, Conserje... Du darfst eintreten. Aber fass nichts an! Die Station ist schon schmutzig genug.",
            win_tr: "Está bien, conserje... puedes entrar. ¡Pero no toques nada! La estación ya está bastante sucia.",
            fail: [
                "Was laberst du? Ich verstehe kein Wort! Sprich Deutsch oder geh weg!",
                "Ist das dein Ernst? Putz lieber den Schleim vom Boden, statt mich zu nerven.",
                "Dein Deutsch ist schrecklicher als der Geruch eines Aliens. Versuch es nochmal!"
            ],
            fail_tr: [
                "¿Qué balbuceas? ¡No entiendo ni una palabra! ¡Habla alemán o vete!",
                "¿Es en serio? Mejor limpia el lodo del suelo en vez de molestarme.",
                "Tu alemán es peor que el aliento de un alien. ¡Inténtalo de nuevo!"
            ],
            keywords: ['eintreten', 'tür öffnen', 'bitte', 'hausmeister', 'reinlassen', 'conserje', 'abrir', 'sauber']
        },
        'english': {
            win: "Fine, janitor... You may enter. But don't touch anything! This station is already a mess.",
            win_tr: "Bien, conserje... puedes entrar. ¡Pero no toques nada! Esta estación ya es un desastre.",
            fail: [
                "What are you mumbeling? I don't understand a single word! Speak English!",
                "Are you serious? Go back to mopping the slime and stop bothering me.",
                "Your English is more broken than our ventilation system. Try again!"
            ],
            fail_tr: [
                "¿Qué murmuras? ¡No entiendo ni una palabra! ¡Habla inglés!",
                "¿Hablas en serio? Vuelve a limpiar el lodo y deja de molestarme.",
                "Tu inglés está más roto que nuestro sistema de ventilación. ¡Inténtalo de nuevo!"
            ],
            keywords: ['enter', 'open', 'door', 'please', 'janitor', 'cleaning', 'let me in']
        },
        'spanish': {
            win: "Vale, barrendero espacial... Pasa de una vez. ¡Pero no me ensucies el suelo con ese cubo!",
            win_tr: "Vale, barrendero espacial... Pasa de una vez. ¡Pero no me ensucies el suelo con ese cubo!",
            fail: [
                "¿Qué dices? ¡No te entiendo nada! ¡Habla con propiedad!",
                "¿Es una broma? Vuelve a tu rincón a limpiar baba alienígena y no me molestes.",
                "¡Tu forma de hablar es un insulto a mis circuitos! ¡Esfuérzate más!"
            ],
            fail_tr: [
                "¿Qué dices? ¡No te entiendo nada! ¡Habla con propiedad!",
                "¿Es una broma? Vuelve a tu rincón a limpiar baba alienígena y no me molestes.",
                "¡Tu forma de hablar es un insulto a mis circuitos! ¡Esfuérzate más!"
            ],
            keywords: ['entrar', 'abrir', 'puerta', 'por favor', 'limpiar', 'conserje', 'pasar']
        }
    };

    const currentLang = responses[lang] || responses['german']; // Default to German if language not found
    const match = currentLang.keywords.some(p => msg.includes(p));

    if (match) {
        return {
            npc_dialogue: currentLang.win,
            evaluation: "correct",
            game_action: "open_door",
            feedback_es: `Traducción: "${currentLang.win_tr}" - ¡El guardia te deja pasar!`,
            xp_reward: 25
        };
    } else {
        const randomIndex = Math.floor(Math.random() * currentLang.fail.length);
        const randomAnswer = currentLang.fail[randomIndex];
        const randomTr = currentLang.fail_tr[randomIndex];

        return {
            npc_dialogue: randomAnswer,
            evaluation: "incorrect",
            game_action: "deny_access",
            feedback_es: `Traducción: "${randomTr}" (Pista: usa palabras como '${currentLang.keywords[0]}')`,
            xp_reward: 0
        };
    }
}

// ── Rutas ─────────────────────────────────────────────────────

/** Ruta informativa para navegadores */
app.get("/npc", (req, res) => {
    res.send("<h1>AstroFleet NPC Endpoint</h1><p>Este endpoint solo acepta peticiones <b>POST</b> desde el juego.</p>");
});

/** Health check */
app.get("/health", (req, res) => {
    res.json({
        status: "🚀 AstroFleet Proxy Online",
        model: GEMINI_MODEL,
        timestamp: new Date().toISOString()
    });
});

/** POST /npc */
app.post("/npc", verifyGameSecret, async (req, res) => {
    const { npcPersonality, playerMessage, targetLanguage, playerLevel } = req.body;

    if (!npcPersonality || !playerMessage || !targetLanguage || playerLevel === undefined) {
        return res.status(400).json({ error: "Faltan campos requeridos" });
    }

    // Si la API Key es de prueba, usamos el cerebro local
    if (!GEMINI_API_KEY || GEMINI_API_KEY === "demo_key_for_testing" || GEMINI_API_KEY.includes("tu_api_key")) {
        console.log("🛠️  Usando Local Brain (API Key no configurada)");
        return res.json(handleLocalEval(playerMessage, targetLanguage));
    }

    const prompt = buildNPCPrompt(npcPersonality, playerMessage, targetLanguage, playerLevel);

    try {
        const geminiResponse = await fetch(GEMINI_URL, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                contents: [{ parts: [{ text: prompt }] }],
                generationConfig: {
                    temperature: 0.75,
                    maxOutputTokens: 300,
                    responseMimeType: "application/json"
                }
            }),
            signal: AbortSignal.timeout(10000)
        });

        if (!geminiResponse.ok) {
            console.warn("⚠️ Gemini falló, usando Local Brain como respaldo.");
            return res.json(handleLocalEval(playerMessage, targetLanguage));
        }

        const data = await geminiResponse.json();
        const rawText = data.candidates?.[0]?.content?.parts?.[0]?.text;

        if (!rawText) throw new Error("Respuesta vacía");

        const parsed = JSON.parse(rawText);
        return res.json(parsed);

    } catch (error) {
        console.error("Error en /npc, cayendo a Local Brain:", error.message);
        return res.json(handleLocalEval(playerMessage, targetLanguage));
    }
});

/**
 * POST /narrate
 * El Narrador Sarcástico examina objetos
 * Body: { objectName, objectDescription, targetLanguage, playerLevel }
 */
app.post("/narrate", verifyGameSecret, async (req, res) => {
    const { objectName, objectDescription, targetLanguage, playerLevel } = req.body;

    if (!objectName || !targetLanguage || playerLevel === undefined) {
        return res.status(400).json({ error: "Faltan campos requeridos" });
    }

    const prompt = buildNarratorPrompt(objectName, objectDescription || "objeto misterioso", targetLanguage, playerLevel);

    try {
        const geminiResponse = await fetch(GEMINI_URL, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
                contents: [{ parts: [{ text: prompt }] }],
                generationConfig: { temperature: 0.9, maxOutputTokens: 100 }
            }),
            signal: AbortSignal.timeout(8000)
        });

        const data = await geminiResponse.json();
        const narration = data.candidates?.[0]?.content?.parts?.[0]?.text ?? "Un objeto. Misterioso. Como tu nivel de alemán.";

        return res.json({ narration: narration.trim() });

    } catch (error) {
        console.error("Error en /narrate:", error.message);
        return res.json({ narration: "El narrador también está confundido. Y eso ya es decir mucho." });
    }
});

// ── Iniciar servidor ──────────────────────────────────────────
app.listen(PORT, () => {
    console.log(`🚀 AstroFleet Proxy corriendo en puerto ${PORT}`);
    console.log(`   Modelo Gemini: ${GEMINI_MODEL}`);
    console.log(`   Secret verificación: ${GAME_AUTH_SECRET ? "✅ Activo" : "⚠️  Desactivado (modo dev)"}`);
});
