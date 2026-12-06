/**
 * i18n — Adaptación KRK-9 del i18n de roger_willkommen (wid-game)
 *
 * Mantiene la misma API que usa DictionaryPage/DictionaryScene:
 *   i18n.t(key), i18n.tCategory(cat), i18n.getLangInfo(code),
 *   i18n.getAvailableLangs(), i18n.trans1, i18n.trans2, i18n.saveSettings()
 *
 * Diferencias con el original:
 *   - Idioma meta = inglés (gameLang 'en'), no alemán.
 *   - Idioma de la interfaz = español (uiLang 'es'), no el idioma meta.
 *   - Traducciones por defecto: T1 español, T2 alemán.
 */

export const LANGUAGES = {
    en: { label: 'EN', flag: '🇬🇧', nativeName: 'English' },
    es: { label: 'ES', flag: '🇪🇸', nativeName: 'Español' },
    de: { label: 'DE', flag: '🇩🇪', nativeName: 'Deutsch' },
    fr: { label: 'FR', flag: '🇫🇷', nativeName: 'Français' },
    pt: { label: 'PT', flag: '🇧🇷', nativeName: 'Português' },
    it: { label: 'IT', flag: '🇮🇹', nativeName: 'Italiano' },
    cs: { label: 'CS', flag: '🇨🇿', nativeName: 'Čeština' },
    pl: { label: 'PL', flag: '🇵🇱', nativeName: 'Polski' },
    ru: { label: 'RU', flag: '🇷🇺', nativeName: 'Русский' },
    uk: { label: 'UK', flag: '🇺🇦', nativeName: 'Українська' },
    tr: { label: 'TR', flag: '🇹🇷', nativeName: 'Türkçe' },
    ar: { label: 'AR', flag: '🇸🇦', nativeName: 'العربية' },
};

const STRINGS = {
    dict_title: { es: 'DICCIONARIO', en: 'DICTIONARY', de: 'WÖRTERBUCH' },
    dict_title_options: { es: 'Diccionario', en: 'Dictionary', de: 'Wörterbuch' },
    dict_loading: { es: 'Cargando…', en: 'Loading…', de: 'Lädt…' },
    dict_stats_words: { es: 'palabras', en: 'words', de: 'Wörter' },
    dict_stats_mine: { es: 'mías', en: 'mine', de: 'eigene' },
    dict_stats_study: { es: 'para estudiar', en: 'to study', de: 'für Lernwörter' },
    dict_stats_filtered: { es: 'filtradas', en: 'filtered', de: 'gefiltert' },
    dict_search_ph: { es: 'Buscar palabra, traducción, categoría…', en: 'Search word, translation, category…', de: 'Wort, Übersetzung, Kategorie suchen…' },
    dict_sort_recent: { es: 'más recientes', en: 'most recent', de: 'neueste' },
    dict_sort_cat: { es: 'categoría', en: 'category', de: 'Kategorie' },
    dict_sort_pinned: { es: 'fijadas para estudiar', en: 'pinned to study', de: 'zum Lernen markiert' },
    dict_btn_add: { es: 'Añadir', en: 'Add', de: 'Hinzufügen' },
    dict_btn_clear: { es: 'LIMPIAR', en: 'CLEAR', de: 'LEEREN' },
    dict_ph_trans: { es: 'Traducción', en: 'Translation', de: 'Übersetzung' },
    dict_ph_cat: { es: 'Categoría', en: 'Category', de: 'Kategorie' },
    dict_ph_ex: { es: 'Ejemplo', en: 'Example', de: 'Beispiel' },
    dict_import: { es: 'Importar', en: 'Import', de: 'Importieren' },
    dict_export: { es: 'Exportar', en: 'Export', de: 'Exportieren' },
    dict_save: { es: 'Guardar', en: 'Save', de: 'Speichern' },
    dict_close: { es: 'Cerrar', en: 'Close', de: 'Schließen' },
    dict_paste_csv: { es: 'Pegar CSV', en: 'Paste CSV', de: 'CSV einfügen' },
    dict_paste_ph: { es: 'Pega los datos CSV aquí…', en: 'Paste CSV data here…', de: 'Fügen Sie hier die CSV-Daten ein…' },
    dict_import_format: { es: 'Formato: palabra, traducción, categoría, ejemplo', en: 'Format: word, translation, category, example', de: 'Format: Wort, Übersetzung, Kategorie, Beispiel' },
    dict_import_btn: { es: 'IMPORTAR', en: 'IMPORT', de: 'IMPORTIEREN' },
    dict_btn_starter: { es: 'Cargar palabras de inicio', en: 'Load starter words', de: 'Starter-Wörter laden' },
    dict_btn_clear_custom: { es: 'Borrar mías', en: 'Delete custom', de: 'Eigene löschen' },
    dict_btn_clear_all: { es: 'BORRAR TODO', en: 'DELETE ALL', de: 'ALLES LÖSCHEN' },
    dict_confirm_clear: { es: '¿Seguro que quieres borrarlo todo?', en: 'Are you sure you want to delete everything?', de: 'Möchten Sie wirklich alles löschen?' },
    settings_trans1: { es: 'Traducción 1', en: 'Translation 1', de: 'Übersetzung 1' },
    settings_trans2: { es: 'Traducción 2', en: 'Translation 2', de: 'Übersetzung 2' },
    settings_none: { es: 'ninguna', en: 'none', de: 'keine' },

    // Categorías
    cat_noun: { es: 'Sustantivo', en: 'Noun', de: 'Substantiv' },
    cat_verb: { es: 'Verbo', en: 'Verb', de: 'Verb' },
    cat_adj: { es: 'Adjetivo', en: 'Adjective', de: 'Adjektiv' },
    cat_adv: { es: 'Adverbio', en: 'Adverb', de: 'Adverb' },
    cat_pron: { es: 'Pronombre', en: 'Pronoun', de: 'Pronomen' },
    cat_prep: { es: 'Preposición', en: 'Preposition', de: 'Präposition' },
    cat_conj: { es: 'Conjunción', en: 'Conjunction', de: 'Konjunktion' },
    cat_int: { es: 'Interjección', en: 'Interjection', de: 'Interjektion' },
    cat_art: { es: 'Artículo', en: 'Article', de: 'Artikel' },
    cat_phrase: { es: 'Frase', en: 'Phrase', de: 'Phrase' },
    cat_expr: { es: 'Expresión', en: 'Expression', de: 'Ausdruck' },
    cat_gen: { es: 'General', en: 'General', de: 'Allgemein' },
};

class I18nManager {
    constructor() {
        this.gameLang = 'en';    // Idioma de las palabras (inglés)
        this.uiLang = 'es';      // Idioma de la interfaz
        this.trans1 = 'es';      // Traducción 1
        this.trans2 = 'de';      // Traducción 2
        this._loadSettings();
    }

    _loadSettings() {
        try {
            const stored = localStorage.getItem('krk9LanguageSettings');
            if (stored) {
                const data = JSON.parse(stored);
                this.gameLang = data.gameLang || 'en';
                this.uiLang = data.uiLang || 'es';
                this.trans1 = data.trans1 ?? 'es';
                this.trans2 = data.trans2 ?? 'de';
            }
        } catch (e) { /* defaults */ }
    }

    saveSettings() {
        try {
            localStorage.setItem('krk9LanguageSettings', JSON.stringify({
                gameLang: this.gameLang,
                uiLang: this.uiLang,
                trans1: this.trans1,
                trans2: this.trans2,
            }));
        } catch (e) { /* ignore */ }
    }

    /** Cadena de interfaz en el idioma de la interfaz. */
    t(key) {
        const entry = STRINGS[key];
        if (!entry) return key;
        return entry[this.uiLang] || entry['es'] || entry['en'] || key;
    }

    t1(key) {
        if (!this.trans1) return null;
        const entry = STRINGS[key];
        if (!entry) return null;
        return entry[this.trans1] || null;
    }

    t2(key) {
        if (!this.trans2) return null;
        const entry = STRINGS[key];
        if (!entry) return null;
        return entry[this.trans2] || null;
    }

    getLangInfo(code) {
        return LANGUAGES[code] || { label: code, flag: '🌐', nativeName: code };
    }

    getAvailableLangs() {
        return Object.keys(LANGUAGES);
    }

    /** Traduce el nombre de una categoría al idioma de la interfaz. */
    tCategory(catName) {
        if (!catName) return this.t('cat_gen');

        const normalized = String(catName).toLowerCase().trim();

        const categoryKeys = [
            'cat_noun', 'cat_verb', 'cat_adj', 'cat_adv', 'cat_pron',
            'cat_prep', 'cat_conj', 'cat_int', 'cat_art', 'cat_phrase',
            'cat_expr', 'cat_gen'
        ];

        for (const key of categoryKeys) {
            const entry = STRINGS[key];
            if (!entry) continue;
            for (const langCode in entry) {
                if (String(entry[langCode]).toLowerCase() === normalized) {
                    return this.t(key);
                }
            }
        }

        const aliases = {
            'substantiv': 'cat_noun', 'nomen': 'cat_noun', 'sustantivo': 'cat_noun', 'noun': 'cat_noun',
            'verb': 'cat_verb', 'verbo': 'cat_verb',
            'adjektiv': 'cat_adj', 'adjetivo': 'cat_adj', 'adjective': 'cat_adj',
            'adverb': 'cat_adv', 'adverbio': 'cat_adv',
            'artikel': 'cat_art', 'artículo': 'cat_art', 'articulo': 'cat_art',
            'pronomen': 'cat_pron', 'pronombre': 'cat_pron',
            'präposition': 'cat_prep', 'preposicion': 'cat_prep', 'preposición': 'cat_prep',
            'konjunktion': 'cat_conj', 'conjuncion': 'cat_conj', 'conjunción': 'cat_conj',
            'interjektion': 'cat_int', 'interjeccion': 'cat_int', 'interjección': 'cat_int',
            'phrase': 'cat_phrase', 'frase': 'cat_phrase',
            'ausdruck': 'cat_expr', 'expresion': 'cat_expr', 'expresión': 'cat_expr',
            'general': 'cat_gen', 'allgemein': 'cat_gen'
        };

        if (aliases[normalized]) return this.t(aliases[normalized]);

        return catName;
    }
}

export const i18n = new I18nManager();
