# Dreams BTS Autopilot – Anleitung

## Betrieb über GitHub (kostenlos, ohne Server)
Der Bot läuft automatisch alle ~10 Minuten auf GitHub. Du musst nur einmal die Schlüssel eintragen:

**GitHub → dein Repository `dreams-bts` → Settings → Secrets and variables → Actions → „New repository secret“**

| Name | Inhalt |
|---|---|
| `TELEGRAM_TOKEN` | Token von @BotFather |
| `TELEGRAM_CHAT_ID` | deine Zahl von @userinfobot |
| `DRIVE_FOLDER_ID` | Ordner-ID vom BTS-Ordner |
| `GOOGLE_SERVICE_ACCOUNT_JSON` | der **komplette Text** aus `service_account.json` |
| `ANTHROPIC_API_KEY` | `sk-ant-...` |
| `IG_ACCESS_TOKEN` | Instagram-Token (`EAA...`) |
| `IG_USER_ID` | `17841480141105643` |

Danach: **Actions → „BTS Autopilot“ → „Run workflow“**. Nach 1–2 Minuten schreibt dir der Bot „Bin startklar!“.

Gut zu wissen:
- Der Bot reagiert nicht sofort, sondern beim nächsten Durchlauf (meist 5–20 Min.).
- Der Zustand (welche Ordner schon erledigt sind usw.) wird verschlüsselt in `state/` gespeichert. Nicht löschen.
- Wenn du einen Schlüssel änderst (z. B. neuen Telegram-Token), lösch die Datei `state/state.db.enc` – der Bot fängt dann frisch an.

---

## Alternative: eigener Server (Dauerbetrieb)

Was das Ding macht:
1. Du lädst die BTS-Clips eines Drehs in Google Drive hoch, in einen **neuen Unterordner** in `BTS` (z. B. `BTS/NJS`).
2. Der Server schaut alle 10 Minuten nach. Ist ein neuer Ordner da (und der Upload fertig), fragt dich der **Telegram-Bot**: „Neuer Ordner NJS (14 Clips) – bearbeiten?“
3. Bei ✅ lädt er die Clips, sucht die besten Stellen, lässt Claude die Shots auswählen und schneidet **2 Reels** (9:16, 15–30 s, Untertitel, Hook oben, Logo, Abschlusstext).
4. Du bekommst die Reels und die Caption in Telegram mit den Buttons **✅ Posten · ❌ Verwerfen · 🔁 Neu schneiden · ✏️ Caption ändern**.
5. Bei ✅ postet er auf **Instagram + TikTok**. Danach löscht er die Rohvideos auf dem Server. Deine Originale im Drive werden nicht angefasst.

Telegram-Befehle: `/check` (Drive sofort prüfen), `/ordner` (alte Ordner manuell bearbeiten), `/status` (offene Reels), `/tiktok_login` (TikTok verbinden).

---

## Schritt 1 – Telegram-Bot anlegen (5 Min.)
1. In Telegram **@BotFather** suchen → `/newbot` → Name z. B. „Dreams BTS“ → Benutzername z. B. `dreams_bts_bot`.
2. BotFather schickt dir einen **Token** (sieht aus wie `123456:ABC...`). → in `config.env` bei `TELEGRAM_TOKEN`.
3. In Telegram **@userinfobot** suchen → Start drücken → er zeigt deine **Id** (Zahl). → bei `TELEGRAM_CHAT_ID`.
4. Schreib deinem neuen Bot einmal „Hallo“, damit er dir schreiben darf.

## Schritt 2 – Google Drive Zugang (15 Min.)
1. https://console.cloud.google.com öffnen → oben **Projekt auswählen → Neues Projekt** → Name „dreams-bts“ → Erstellen.
2. Links **APIs & Dienste → Bibliothek** → „Google Drive API“ suchen → **Aktivieren**.
3. **APIs & Dienste → Anmeldedaten → Anmeldedaten erstellen → Dienstkonto** → Name „bts-bot“ → Fertig.
4. Das Dienstkonto anklicken → Reiter **Schlüssel → Schlüssel hinzufügen → Neuen Schlüssel → JSON**. Eine Datei wird heruntergeladen → umbenennen in `service_account.json`.
5. In der Datei steht eine E-Mail wie `bts-bot@dreams-bts.iam.gserviceaccount.com`. Kopieren.
6. In Google Drive den Ordner **BTS** anlegen → Rechtsklick → **Freigeben** → diese E-Mail einfügen → Rolle **Betrachter** → Senden.
7. Den BTS-Ordner öffnen. Die Adresse sieht so aus: `drive.google.com/drive/folders/1AbCdEf...` → der Teil nach `folders/` ist die **Ordner-ID** → bei `DRIVE_FOLDER_ID`.

## Schritt 3 – Claude API-Schlüssel (3 Min.)
1. https://console.anthropic.com → anmelden → **Settings → Billing**: ein paar Euro Guthaben aufladen (ein Ordner kostet grob 5–15 Cent).
2. **API Keys → Create Key** → kopieren → bei `ANTHROPIC_API_KEY`.

## Schritt 4 – Instagram (20 Min.)
Voraussetzung: @dreamsprod1 ist ein **Business- oder Creator-Konto** (Instagram-App → Einstellungen → Kontotyp). Eine Facebook-Seite ist **nicht** nötig.
1. https://developers.facebook.com → **Meine Apps → App erstellen** → Anwendungsfall „Andere“ → Typ **Business** → Name „Dreams BTS“.
2. In der App: Produkt **Instagram** hinzufügen → **API-Einrichtung mit Instagram-Login**.
3. Unter **„Zugriffstoken generieren“** → **Konto hinzufügen** → mit @dreamsprod1 anmelden → erlauben.
4. Den angezeigten **Token** kopieren → bei `IG_ACCESS_TOKEN`. Die daneben angezeigte **Instagram-Konto-ID** → bei `IG_USER_ID`.
5. Der Token hält 60 Tage, der Bot verlängert ihn automatisch jede Woche.

> Solange die Meta-App im Entwicklungsmodus ist, darf sie nur auf Konten posten, die du selbst in der App als Tester/Admin hinzugefügt hast – für dein eigenes Konto reicht das.

## Schritt 5 – TikTok (30 Min. + Wartezeit)
1. https://developers.tiktok.com → anmelden → **Manage apps → Connect an app**.
2. Produkte hinzufügen: **Login Kit** und **Content Posting API** (dort **Direct Post** aktivieren). Scopes: `user.info.basic`, `video.publish`.
3. Bei Login Kit eine **Redirect URI** eintragen, z. B. `https://www.deine-website.de/` (muss https sein, die Seite muss nichts können).
4. **Client key** und **Client secret** kopieren → `TIKTOK_CLIENT_KEY`, `TIKTOK_CLIENT_SECRET`, die Redirect-URI → `TIKTOK_REDIRECT_URI`.
5. Wenn der Bot läuft: in Telegram `/tiktok_login` schicken, Link öffnen, mit TikTok anmelden. Danach landest du auf deiner Website → die **komplette Adresse** aus der Browserzeile kopieren und dem Bot so schicken: `/tiktok_code https://www.deine-website.de/?code=...`
6. **Wichtig:** Bis TikTok deine App geprüft hat („Submit for review“ im Entwicklerportal), werden Videos nur **privat** (nur für dich sichtbar) gepostet. Du kannst sie in der TikTok-App dann auf „Öffentlich“ stellen. Nach der Freigabe in `config.env` `TIKTOK_PRIVACY=PUBLIC_TO_EVERYONE` setzen.

## Schritt 6 – Server mieten (10 Min.)
1. https://www.hetzner.com/cloud → Konto erstellen → **Projekt → Server hinzufügen**.
2. Standort **Nürnberg** oder **Falkenstein**, Image **Ubuntu 24.04**, Typ **CX22** (2 CPU, 4 GB RAM, 40 GB, ca. 4–5 €/Monat). Wenn du oft große Ordner hast: **CX32** (80 GB).
3. Bei „SSH-Key“ kannst du ein Root-Passwort wählen (kommt per Mail). → **Erstellen**. Du bekommst eine **IP-Adresse**.

## Schritt 7 – Installieren (15 Min.)
Auf deinem PC (Windows: „PowerShell“, Mac: „Terminal“):
1. Den Ordner `dreams-bts` auf den Server kopieren (IP ersetzen):
   ```
   scp -r dreams-bts root@DEINE-IP:/root/
   ```
2. Auf den Server einloggen:
   ```
   ssh root@DEINE-IP
   ```
3. Installieren:
   ```
   cd /root/dreams-bts && bash install.sh
   ```
4. `service_account.json` auf den Server kopieren (vom PC aus, neues Fenster):
   ```
   scp service_account.json root@DEINE-IP:/opt/dreams-bts/
   ```
5. Schlüssel eintragen: `nano /opt/dreams-bts/config.env` → Werte eintragen → **Strg+O, Enter, Strg+X**.
6. Starten:
   ```
   systemctl restart dreams-bts
   ```
7. Nach ein paar Sekunden schreibt dir der Bot „Bin startklar!“. Logs ansehen: `journalctl -u dreams-bts -f` (Beenden mit Strg+C).

## Anpassen
In `config.env` (danach `systemctl restart dreams-bts`):
- `REELS_PER_FOLDER` – wie viele Reels pro Ordner (1–3)
- `REEL_MIN_SEC` / `REEL_MAX_SEC` – Länge
- `ACCENT_COLOR` – Farbe vom Hook-Text (Standard: Lila aus deinem Logo, `BF6FED`)
- `WHISPER_MODEL` – `small` (gut) oder `base` (schneller, ungenauer)
- Logo austauschen: neue PNG mit transparentem Hintergrund nach `/opt/dreams-bts/assets/logo.png`

## Tipps
- Lade **alle Clips eines Drehs auf einmal** hoch. Der Bot fragt erst, wenn sich 10 Min. lang nichts mehr am Ordner geändert hat.
- Trend-Sounds legst du nach dem Posten in der App drauf, über die API geht das nicht.
- Kosten im Monat: Server ca. 5 €, Claude ca. 1–3 € bei 20 Ordnern.
