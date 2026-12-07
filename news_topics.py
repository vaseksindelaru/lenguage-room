"""Temas de conversación construidos a partir del briefing del News Room.

El News Room guarda el último briefing y sus artículos en
state["users"][uid]["news_conversation"]["last_briefing"]. Aquí se convierten
esos artículos en "temas" con el mismo formato que usaba la rotación fija
(theme / hook / seed_vocab) para que el resto del bot no cambie.
"""
from state_manager import load_state

MAX_NEWS_TOPICS = 6

# Único tema cuando todavía no hay briefing generado.
NO_BRIEFING_TOPIC = {
    "theme": "Today's News",
    "hook": (
        "There is no news briefing yet. Open the News Room, generate one, "
        "and then we can talk about the stories."
    ),
    "seed_vocab": [],
}


def _briefing_for(user: dict) -> dict:
    return ((user.get("news_conversation") or {}).get("last_briefing") or {})


def get_news_topics(uid: str | None = None, state: dict | None = None) -> list[dict]:
    """Temas = artículos del último briefing (del usuario `uid` o del primero que tenga)."""
    state = state if state is not None else load_state()
    users = state.get("users", {})

    if uid and uid in users:
        candidates = [users[uid]]
    else:
        candidates = list(users.values())

    for user in candidates:
        briefing = _briefing_for(user)
        articles = briefing.get("articles") or []
        topics = []
        for article in articles:
            title = (article.get("title") or "").strip()
            if not title:
                continue
            summary = (article.get("summary") or "").strip()
            topics.append({
                "theme": title,
                "hook": f"What do you think about this story: {title}?",
                "seed_vocab": [],
                "source": article.get("source"),
                "link": article.get("link"),
                "summary": summary,
            })
        if topics:
            return topics[:MAX_NEWS_TOPICS]

    return [dict(NO_BRIEFING_TOPIC)]
