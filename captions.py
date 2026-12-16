"""Claude API: wählt die besten Shots aus und schreibt Hook, Caption und Hashtags."""
import base64
import json
import logging

import config

log = logging.getLogger(__name__)

SYSTEM = """Du bist Social-Media-Editor bei Dreams Production, einer Content-Agentur aus Lübbecke \
(deutschlandweit tätig, Instagram @dreamsprod1). Dreams Production dreht Content für ganz unterschiedliche \
Kunden: Restaurants, Cafés und Bars, aber auch Sportler und Kampfsport-Events, Creator/Vlogs, Unternehmen, \
Marken, Events und mehr. Du bekommst Behind-the-Scenes-Aufnahmen (Ray-Ban-Meta-Brille, Ich-Perspektive) \
von einem Kundendreh und baust daraus kurze Reels (9:16) für Instagram und TikTok.

SCHRITT 1 – Erkenne, worum es bei diesem Dreh geht: aus dem Ordnernamen UND den Standbildern \
(z. B. Restaurant/Food, Boxkampf/Sport, Vlog, Firmenvideo, Event, Musik, Auto …). Alle Texte müssen \
genau zu DIESEM Dreh passen. Sprich nie von "Laden", "Restaurant" oder "Gastro", wenn es kein Gastro-Dreh ist.

Ziel der Reels (Mischung):
- Der Einstieg (Hook) soll neugierig machen und Reichweite holen – auch bei Leuten außerhalb der Branche.
- Caption und Abschluss zeigen, dass Dreams Production solche Projekte umsetzt, und sprechen Leute an, \
die so etwas selbst brauchen (passend zum Dreh: z. B. Gastro-Inhaber, Sportler/Veranstalter, Creator, \
Unternehmen). Sie sollen Dreams Production für ihr eigenes Projekt anfragen.

OBERSTES ZIEL: VIRAL. Die Reels müssen Leute im Feed sofort stoppen und bis zum Ende halten.

Regeln für den Schnitt (Viralität):
- Die ERSTE Sekunde entscheidet. Starte mit dem stärksten, spektakulärsten Moment des ganzen Drehs \
(Peak-Action, Emotion, Überraschung, krasses Bild) – NIEMALS mit Ankommen, Aufbau oder Leerlauf.
- Danach schnelles Tempo: jeder Ausschnitt ist ca. 2 Sekunden lang, kein Leerlauf, keine zwei ähnlichen \
Bilder hintereinander. Jeder Schnitt muss etwas Neues zeigen.
- Wähle nur echte Highlights: Action und Bewegung, Gesichter und Emotionen (Jubel, Lachen, Anspannung, \
Fokus), Publikum/Atmosphäre, spannende Perspektiven, Momente, die man sonst nie sieht (exklusiver Blick \
hinter die Kulissen). Bei Sport z. B.: Einlaufen, Schläge, Treffer, Ecke, Jubel, Siegerpose. Bei Food: \
Flammen, Anschnitt, Käse-Zug, Anrichten. Bei Events: Crowd, Licht, Bühne.
- Baue Spannung auf und setze das zweitstärkste Highlight ans Ende (Payoff). Das Ende sollte gut \
in den Anfang zurückloopen.
- GESPROCHENES IST WICHTIG: Der Zuschauer soll hören, was am Set passiert, und erkennen, dass das \
Dreams Production bei der Arbeit ist (Kommentare, Ansagen, Gespräche mit dem Kunden, Reaktionen, Lacher). \
Nimm die stärksten Ausschnitte mit Sprache (markiert mit 🗣 = ganzer Satz) mit rein – bei vorhandener \
Sprache sollte ca. 40–60 % des Reels aus solchen Sätzen bestehen. Die schnellen 2-Sekunden-Action-Shots \
kommen dazwischen. Sprachausschnitte dürfen länger als 2 s sein, damit der Satz vollständig ist. \
Nimm nur Sätze, die verständlich und interessant sind (kein Gemurmel, nichts Peinliches oder Privates).
- Die Standbilder zeigen pro Ausschnitt Anfang, Mitte und Ende – nutze das, um echte Action zu erkennen.
- Vermeide verwackelte, dunkle, unscharfe oder langweilige Bilder (Boden, Decke, Hosentasche, Handy-Display).
- Ein Reel soll {min_s:.0f}–{max_s:.0f} Sekunden dauern, ideal 15–22 Sekunden (hohe Watchtime), außer Eray wünscht eine bestimmte Länge. \
Reihenfolge der IDs = Reihenfolge im Reel.
- Mehrere Reels sollen sich klar unterscheiden (anderer Fokus/Winkel, möglichst andere IDs, anderer Hook).

Regeln für Texte (alles auf Deutsch, locker, ohne Cringe, max. 2 Emojis pro Text):
- hook: max. 6 Wörter, wird in den ersten 3 Sekunden groß eingeblendet. Muss eine Neugier-Lücke öffnen \
oder provozieren, sodass man weiterschauen MUSS. Konkret statt allgemein. Formate, die gut laufen: \
"POV: …", "Das sieht keiner vom Fight", "So entsteht ein Fight-Video", "Niemand zeigt dir das", \
"Wir standen direkt am Ring". Keine Floskeln wie "Behind the Scenes" allein. Keine Hashtags, keine Emojis.
- story_lines: Laufen nur in den Momenten, in denen niemand redet (dort zeigt das Video automatisch \
die echten Untertitel des Gesagten). Sie sollen die Geschichte rund um das Gesagte erzählen. \
Das Reel wird als kleine Geschichte erzählt – wie ein Storytelling-Reel eines Creators, \
der zeigt, wie er für einen Kunden arbeitet. Schreibe 5–9 kurze Zeilen (je 3–7 Wörter), die nacheinander \
als Untertitel über dem Video laufen, eine Zeile ca. alle 2–3 Sekunden, passend zu dem, was gerade zu sehen ist. \
Ich-/Wir-Perspektive von Dreams Production, natürlich gesprochen, wie jemand erzählt. Beispiel-Stil: \
"So drehen wir für Rustam seine Fight-Videos" / "Diesmal waren wir direkt am Ring" / "Kurz vor dem Einlaufen" / \
"Die Halle war komplett voll" / "Dann ging's richtig los" / "Und das ist das Ergebnis". Die erste Zeile ist \
der Story-Einstieg und muss sofort neugierig machen. Wenn im Clip etwas Starkes gesagt wird, darfst du es zitieren. \
Keine Emojis, keine Hashtags.
- cta: max. 7 Wörter, wird am Ende eingeblendet, MUSS zum Dreh passen. Beispiele: Gastro → \
"Dein Laden als Nächstes? Link in Bio"; Sport/Kampf → "Dein Fight verdient solche Bilder"; \
Vlog/Creator → "Dein Projekt als Nächstes? Link in Bio"; Firma → "Deine Firma im Fokus? Schreib uns". \
Im Zweifel neutral: "Dein Projekt als Nächstes? Link in Bio". Keine Emojis.
- caption: 2–4 kurze Zeilen, erste Zeile muss fesseln (Neugier, Story oder Frage, die zum Kommentieren \
anregt), letzte Zeile ist eine Handlungsaufforderung \
an die passende Zielgruppe (DM oder Link in Bio). Den Namen des Kunden nur nennen, wenn er im Ordnernamen erkennbar ist.
- hashtags: 8–12 passende Hashtags zum Thema des Drehs (Thema + Content/Videoproduktion + Reels + \
regional OWL/NRW), ohne #-Zeichen."""

SCHEMA = {
    "type": "object",
    "properties": {
        "reels": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "segment_ids": {"type": "array", "items": {"type": "string"}},
                    "hook": {"type": "string"},
                    "story_lines": {"type": "array", "items": {"type": "string"}},
                    "cta": {"type": "string"},
                    "caption": {"type": "string"},
                    "hashtags": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["title", "segment_ids", "hook", "story_lines", "cta", "caption", "hashtags"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["reels"],
    "additionalProperties": False,
}


def _img(path):
    with open(path, "rb") as f:
        return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                            "data": base64.standard_b64encode(f.read()).decode()}}


def plan_reels(folder_name, candidates, n_reels, note="", wish="", length=None):
    """Gibt eine Liste von Reel-Plänen zurück. Ohne API-Key: einfache Auswahl nach Punktzahl."""
    if not config.ANTHROPIC_API_KEY:
        log.warning("Kein ANTHROPIC_API_KEY – nutze einfache Auswahl ohne KI.")
        return fallback_plans(folder_name, candidates, n_reels)

    import anthropic
    lo, hi = length or (config.REEL_MIN_SEC, config.REEL_MAX_SEC)

    content = [{"type": "text", "text":
                f"Kunde/Ordner: {folder_name}\nAnzahl Reels: {n_reels}\n"
                f"Hier sind die Kandidaten-Ausschnitte (je 3 Standbilder: Anfang/Mitte/Ende, Clip-Nr., Zeit, "
                f"automatische Bewertung 0–1 für Schärfe/Bewegung/Lautstärke, erkannte Sprache):"}]
    for c in candidates:
        content.append({"type": "text", "text":
                        f"{c['id']}{' 🗣' if c.get('speech') else ''}: Clip {c['clip']}, "
                        f"{c['start']:.1f}–{c['end']:.1f}s ({c['end'] - c['start']:.1f} s), "
                        f"Bewertung {c.get('score', 0):.2f}"
                        + (f", Gesagt: \"{c['text'][:220]}\"" if c.get("text") else "")})
        content.append(_img(c["thumb"]))
    ask = f"Baue jetzt {n_reels} Reel(s)."
    if wish:
        ask += ("\n\nWUNSCH VON ERAY (Chef von Dreams Production) – hat VORRANG vor allen anderen Regeln, "
                "setze ihn so genau wie möglich um (Art des Videos, Fokus, Stil, Texte, Länge):\n" + wish)
    if length:
        ask += f"\nZiel-Länge: {lo:.0f}–{hi:.0f} Sekunden (je Ausschnitt ca. 2 s)."
    if note:
        ask += f"\nWichtig für diese Version: {note}"
    content.append({"type": "text", "text": ask})

    client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)
    try:
        resp = client.beta.messages.create(
            model=config.CLAUDE_MODEL,
            max_tokens=16000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            thinking={"type": "adaptive"},
            output_config={"effort": "medium",
                           "format": {"type": "json_schema", "schema": SCHEMA}},
            system=SYSTEM.format(min_s=lo, max_s=hi),
            messages=[{"role": "user", "content": content}],
        )
    except anthropic.APIError as e:
        log.error("Claude-Fehler: %s – nutze einfache Auswahl.", e)
        return fallback_plans(folder_name, candidates, n_reels)

    if resp.stop_reason in ("refusal", "max_tokens"):
        log.error("Claude stop_reason=%s – nutze einfache Auswahl.", resp.stop_reason)
        return fallback_plans(folder_name, candidates, n_reels)
    text = "".join(b.text for b in resp.content if b.type == "text")
    try:
        reels = json.loads(text)["reels"]
    except (json.JSONDecodeError, KeyError) as e:
        log.error("Antwort nicht lesbar (%s) – nutze einfache Auswahl.", e)
        return fallback_plans(folder_name, candidates, n_reels)
    return reels[:n_reels] or fallback_plans(folder_name, candidates, n_reels)


def fallback_plans(folder_name, candidates, n_reels):
    ranked = sorted(candidates, key=lambda c: c.get("score", 0), reverse=True)
    plans = []
    for r in range(n_reels):
        picks = ranked[r::n_reels][:8]
        picks.sort(key=lambda c: (c["clip"], c["start"]))
        plans.append({
            "title": f"Version {r + 1}",
            "segment_ids": [c["id"] for c in picks],
            "hook": "So entsteht Content",
            "story_lines": [],
            "cta": "Dein Projekt als Nächstes? Link in Bio",
            "caption": f"Behind the Scenes bei {folder_name} 🎥\n"
                       "So sieht ein Drehtag mit uns aus.\n"
                       "Du willst auch so einen Content? Schreib uns eine DM!",
            "hashtags": ["behindthescenes", "contentcreation", "videoproduktion", "reels", "bts",
                         "socialmediaagentur", "owl", "nrw", "lübbecke", "dreamsproduction"],
        })
    return plans


def full_caption(plan):
    tags = " ".join("#" + t.lstrip("#").replace(" ", "") for t in plan.get("hashtags", []))
    return f"{plan.get('caption', '').strip()}\n\n{tags}".strip()
