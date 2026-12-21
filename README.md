# 🤖 Morgens Discord Bot & Dashboard

**100 % kostenloser All-in-One Multi-Server Discord Bot** mit eigenem Web-Dashboard (installierbar als **PC- & Handy-App / PWA**). Alle Funktionen, die bei vielen anderen Bots hinter einer Paywall stecken, sind hier komplett frei nutzbar!

[![Bot einladen](https://img.shields.io/badge/Discord-Bot%20kostenlos%20einladen-5865F2?style=for-the-badge&logo=discord&logoColor=white)](https://discord.com/oauth2/authorize?client_id=1563209540726431846&permissions=1409104997494&scope=bot%20applications.commands)
[![Web Dashboard](https://img.shields.io/badge/Web--Dashboard-%C3%96ffnen-23A55A?style=for-the-badge&logo=googlechrome&logoColor=white)](http://fi17.bot-hosting.cloud:25184/)
[![Support Discord](https://img.shields.io/badge/Support--Discord-Ticket%20%C3%B6ffnen-5865F2?style=for-the-badge&logo=discord&logoColor=white)](https://discord.gg/M2EQRjjmaH)
[![Made by Mr_Morgens](https://img.shields.io/badge/Twitch-Mr__Morgens-9146FF?style=for-the-badge&logo=twitch&logoColor=white)](https://twitch.tv/Mr_Morgens)

---

## ✨ Alle Funktionen (100 % kostenlos & pro Server getrennt)

### 🎵 Musik-Bot (YouTube & SoundCloud)
- Direktes Abspielen von **YouTube**- & **SoundCloud**-Links (inkl. Playlists & Textsuche) per `/play`
- Interaktive Steuerungs-Buttons (`⏯️ Pause/Weiter`, `⏭️ Skip`, `⏹️ Stopp`), Warteschlange (`/queue`), Lautstärke (`/volume`) und automatisches Verlassen bei Inaktivität

### 📡 11 Social Alerts
- **Twitch-Benachrichtigungen** (garantiert 1× am Stream-Anfang, neustart-fest)
- **YouTube**, **Bluesky**, **Reddit**, **Kick**, **Podcasts**, **RSS-Feeds**, **Spiel-Updates** (Steam News API inkl. Schnellwahl für CS2, Assetto Corsa, ACC, GTA V, Rust, Minecraft u. v. m.) sowie **TikTok**, **X** & **Instagram** (per RSS-Feed)

### 🧩 Grundlagen & Community
- **Willkommen & Abschied** (mit automatischer Beitrittsrolle & Embed-Vorschau)
- **Reaktionsrollen** (beliebig viele Nachrichten & Emojis)
- **Ebenen (XP & Level-System)** inkl. Rollen-Belohnungen, Live-Bestenliste, `/rank`, `/leaderboard` & **Mitglied der Woche** (`/mitglied-der-woche`)
- **Starboard** (beliebte Nachrichten automatisch ab X ⭐-Reaktionen sammeln)
- **Moderator & Honeypot-Spamschutz** (Wort-Blacklist, Anti-Link, Anti-Caps + automatische Spam-Bot-Falle mit Timeout/Kick/Ban)

### 🛠️ Serververwaltung & Hilfsprogramme
- **Ticketsystem** (persistente „Ticket erstellen“- & „Ticket schließen“-Buttons)
- **Benutzerdefinierte Befehle** (`!befehl` mit eigenem Server-Prefix & Embed-Option)
- **Warnsystem** (`/warn`, `/warnings`, `/clearwarns` + automatischer Timeout/Kick + Dashboard-Verlauf)
- **Vorschlagsbox** (`/vorschlag` + automatische 👍/👎-Abstimmung & Diskussions-Thread)
- **Einladungs-Tracker** (`/invites` + Einladungs-Log)
- **1-Klick Server Stats** (`📊 SERVER STATS 📊` → `# members-112` o. ä. per Dashboard oder `/serverstats-setup`)
- **Temporäre Sprachkanäle** (Join-to-Create Sprachkanäle)
- **Neustart-feste Gewinnspiele & Erinnerungen** (`/remind` + geplante wiederkehrende Nachrichten)
- **Umfragen, Embed-Nachrichten, Server-Emojis-Galerie, Bot Personalizer & AFK-Status (`/afk`)**

---

## ⚡ Alle Slash-Commands

| Kategorie | Befehle |
| --- | --- |
| **🎵 Musik** | `/play`, `/skip`, `/pause`, `/resume`, `/queue`, `/volume`, `/stop` |
| **🏆 Community & Stats** | `/rank`, `/leaderboard`, `/mitglied-der-woche`, `/vorschlag`, `/invites`, `/serverstats-setup` |
| **🛡️ Moderation & Tools** | `/warn`, `/warnings`, `/clearwarns`, `/remind`, `/afk`, `/invite`, `/help` |

---

## 🔒 Sicherheit & Datenschutz
- **Multi-Server-Isolation:** Alle Einstellungen & Daten werden strikt getrennt pro Discord-Server gespeichert.
- **Discord OAuth2-Verifizierung:** Nur Server-Besitzer & Administratoren können ihren jeweiligen Server im Dashboard verwalten.
- **Minimale Bot-Rechte:** Der Einladungslink fordert nur die wirklich benötigten Berechtigungen an (kein Voll-Admin nötig).
- **Eingebaute Schutzmechanismen:** SSRF-Filter für externe Feeds, API-Rate-Limiting, XSS-Schutz und `AllowedMentions`-Schutz gegen Massenpings.
- **Geheime Tokens:** `config.json` ist per `.gitignore` ausgeschlossen und wird niemals veröffentlicht.

---

Made with 💜 by **[Mr_Morgens](https://twitch.tv/Mr_Morgens)**
