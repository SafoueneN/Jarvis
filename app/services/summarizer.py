from .. import llm
from ..config import settings

STYLES = {
    "court": "Résume en 3 phrases maximum.",
    "points": "Résume sous forme de 5 à 8 puces concises.",
    "detaille": "Fais un résumé structuré avec titres courts et puces, sans perdre d'information importante.",
    "actions": "Extrais uniquement les actions à faire, décisions et échéances, en liste à puces.",
}
CHUNK_CHARS = 12_000


def _split(text: str, size: int) -> list[str]:
    chunks, cur = [], ""
    for para in text.split("\n"):
        if len(cur) + len(para) > size and cur:
            chunks.append(cur); cur = ""
        cur += para + "\n"
        while len(cur) > size:
            chunks.append(cur[:size]); cur = cur[size:]
    if cur.strip():
        chunks.append(cur)
    return chunks


def summarize(text: str, style: str = "points", language: str = "français") -> str:
    text = text.strip()
    if not text:
        raise ValueError("Texte vide")
    instruction = STYLES.get(style, STYLES["points"])
    system = f"Tu es un assistant de synthèse précis. Réponds en {language}. {instruction} N'invente rien."

    if len(text) <= CHUNK_CHARS:
        return llm.complete(system, text, max_tokens=1200)

    # Map-reduce pour les longs textes
    partials = [
        llm.complete("Résume fidèlement ce fragment en puces, garde chiffres, noms et dates.",
                     chunk, model=settings.groq_fast_model, max_tokens=600)
        for chunk in _split(text, CHUNK_CHARS)
    ]
    return llm.complete(system, "Résumés partiels d'un même document :\n\n" + "\n\n".join(partials),
                        max_tokens=1500)
