# Morgens Bot — Steuerpult für Discord, Twitch und OBS

Kostenloser Multi-Server Discord-Bot mit Twitch-Chatbot, OBS-Overlays und Web-Dashboard (installierbar als Desktop- und Mobile-PWA).

[![Bot einladen](https://img.shields.io/badge/Discord-Bot%20einladen-19191B?style=flat-square&logo=discord&logoColor=white)](https://discord.com/oauth2/authorize?client_id=1563209540726431846&permissions=1410178739446&scope=bot%20applications.commands)
[![Web Dashboard](https://img.shields.io/badge/Dashboard-%C3%96ffnen-6E7BF2?style=flat-square&logo=googlechrome&logoColor=white)](https://bot.mrmorgens.de/)
[![Support Discord](https://img.shields.io/badge/Support-Discord-19191B?style=flat-square&logo=discord&logoColor=white)](https://discord.gg/M2EQRjjmaH)
[![Made by Mr_Morgens](https://img.shields.io/badge/Twitch-Mr__Morgens-19191B?style=flat-square&logo=twitch&logoColor=white)](https://twitch.tv/Mr_Morgens)

---

## Funktionen

### Musik-Bot (YouTube & SoundCloud)
- Direktes Abspielen von **YouTube**- & **SoundCloud**-Links (inkl. Playlists & Textsuche) per `/play`
- Interaktive Steuerungs-Buttons (`Pause/Weiter`, `Skip`, `Stopp`), Warteschlange (`/queue`), Lautstärke (`/volume`) und automatisches Verlassen bei Inaktivität

### 11 Social Alerts
- **Twitch-Benachrichtigungen** (garantiert 1× am Stream-Anfang, neustart-fest)
- **YouTube**, **Bluesky**, **Reddit**, **Kick**, **Podcasts**, **RSS-Feeds**, **Spiel-Updates** (Steam News API inkl. Schnellwahl für CS2, Assetto Corsa, ACC, GTA V, Rust, Minecraft u. v. m.) sowie **TikTok**, **X** & **Instagram** (per RSS-Feed)

### Grundlagen & Community
- **Willkommen & Abschied** (mit automatischer Beitrittsrolle & Embed-Vorschau)
- **Reaktionsrollen** (beliebig viele Nachrichten & Emojis)
- **Ebenen (XP & Level-System)** inkl. Rollen-Belohnungen, Live-Bestenliste, `/rank`, `/leaderboard` & **Mitglied der Woche** (`/mitglied-der-woche`)
- **Starboard** (beliebte Nachrichten automatisch ab X ⭐-Reaktionen sammeln)
- **Moderator & Honeypot-Spamschutz** (Wort-Blacklist, Anti-Link, Anti-Caps + automatische Spam-Bot-Falle mit Timeout/Kick/Ban)

### Serververwaltung, Sicherheit & Hilfsprogramme
- **Server-Sicherheit (komplett modular):** Anti-Nuke, Anti-Raid, Anti-Scam & Phishing-Schutz, Alt-Account-Schutz, Klick-Verifizierung, Server-Log (Audit-Log) & Notfall-Lockdown (`/lockdown`, `/unlockdown`)
- **Ticketsystem** (persistente Kategorie-Buttons, Rollen-Berechtigungen, Claim- & Schließen-Buttons, HTML-Transkripte)
- **Twitch Chatbot & OBS Overlays:** Eigener Twitch IRC-Chatbot (Befehle, Timer, Zitate, Zähler, Watchtime, Spamfilter, Chat-Alerts) + **OBS Alert Box** & **Multi-Plattform Chat-Box** (Twitch, Kick, YouTube, TikTok & Discord mit 10 Designs)
- **Community-Extras:** Team-Bewerbungen, Coins & Rollen-Shop, Geburtstage, Stream-Zeitplan, Auto-Responder, 14-Tage Server-Statistiken (Analytics) & integrierter KI-Hilfe-Assistent (Gemini)
- **Benutzerdefinierte Befehle** (`!befehl` mit eigenem Server-Prefix & Embed-Option)
- **Warnsystem** (`/warn`, `/warnings`, `/clearwarns` + automatischer Timeout/Kick + Dashboard-Verlauf)
- **Vorschlagsbox** (`/vorschlag` + automatische 👍/👎-Abstimmung & Diskussions-Thread)
- **Einladungs-Tracker** (`/invites` + Einladungs-Log)
- **1-Klick Server Stats** (`📊 SERVER STATS 📊` → `# members-112` o. ä. per Dashboard oder `/serverstats-setup`)
- **Temporäre Sprachkanäle** (Join-to-Create Sprachkanäle mit Control-Panel)
- **Neustart-feste Gewinnspiele & Erinnerungen** (`/remind` + geplante wiederkehrende Nachrichten)
- **Umfragen, Embed-Nachrichten, Server-Emojis-Galerie, Bot Personalizer & AFK-Status (`/afk`)**

---

## Slash-Commands

| Kategorie | Befehle |
| --- | --- |
| **Musik** | `/play`, `/skip`, `/pause`, `/resume`, `/queue`, `/volume`, `/stop` |
| **Community & Economy** | `/rank`, `/leaderboard`, `/mitglied-der-woche`, `/vorschlag`, `/invites`, `/serverstats-setup`, `/coins`, `/daily`, `/shop`, `/buy`, `/geburtstag`, `/schedule` |
| **Sicherheit & Moderation** | `/warn`, `/warnings`, `/clearwarns`, `/lockdown`, `/unlockdown`, `/lock`, `/unlock`, `/clear` |
| **Tools & Info** | `/remind`, `/afk`, `/steal`, `/7tv`, `/google`, `/wetter`, `/freegames`, `/invite`, `/help`, `/update` |

---

## Sicherheit & Datenschutz
- **Multi-Server-Isolation:** Alle Einstellungen & Daten werden strikt getrennt pro Discord-Server gespeichert.
- **Discord OAuth2-Verifizierung:** Nur Server-Besitzer & Administratoren können ihren jeweiligen Server im Dashboard verwalten.
- **Minimale Bot-Rechte:** Der Einladungslink fordert nur die wirklich benötigten Berechtigungen an (kein Voll-Admin nötig).
- **Eingebaute Schutzmechanismen:** SSRF-Filter für externe Feeds, API-Rate-Limiting, XSS-Schutz und `AllowedMentions`-Schutz gegen Massenpings.
- **Geheime Tokens:** `config.json` ist per `.gitignore` ausgeschlossen und wird niemals veröffentlicht.

---

Entwickelt von **[Mr_Morgens](https://twitch.tv/Mr_Morgens)**
