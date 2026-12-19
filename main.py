import os
import re
import html
import hmac
import json
import time
import shutil
import hashlib
import random
import asyncio
import xml.etree.ElementTree as ET
from collections import deque
from urllib.parse import urlparse, quote
import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks
from aiohttp import web

try:
    import yt_dlp
except ImportError:
    yt_dlp = None

CONFIG_FILE = "config.json"
TWITCH_STATE_FILE = "twitch_state.json"
SOCIAL_STATE_FILE = "social_state.json"

# Versionsnummer & Start-ID (für den automatischen "Aktualisieren"-Button im Dashboard)
BOT_VERSION = "2.1.0"
BOT_BOOT_ID = str(int(time.time()))

SUPPORTED_SOCIAL_PLATFORMS = {
    "tiktok": {"label": "TikTok", "color": "#FE2C55", "emoji": "🎵"},
    "x": {"label": "X (Twitter)", "color": "#1DA1F2", "emoji": "𝕏"},
    "bluesky": {"label": "Bluesky", "color": "#0085FF", "emoji": "🦋"},
    "youtube": {"label": "YouTube", "color": "#FF0000", "emoji": "▶️"},
    "reddit": {"label": "Reddit", "color": "#FF4500", "emoji": "👽"},
    "instagram": {"label": "Instagram", "color": "#E1306C", "emoji": "📸"},
    "rss": {"label": "RSS-Feed", "color": "#F26522", "emoji": "📰"},
    "kick": {"label": "Kick", "color": "#53FC18", "emoji": "🟢"},
    "podcast": {"label": "Podcast", "color": "#8E44AD", "emoji": "🎙️"},
    "game_updates": {"label": "Spiel-Update", "color": "#23A55A", "emoji": "🎮"},
}

# Musik-Bot Einstellungen (YouTube & SoundCloud)
MUSIC_MAX_PLAYLIST_ITEMS = 25
MUSIC_IDLE_DISCONNECT_SECONDS = 300
MUSIC_STREAM_CACHE_TTL = 20 * 60
FFMPEG_BEFORE_OPTIONS = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"
FFMPEG_OPTIONS = "-vn"

YDL_EXTRACT_OPTS = {
    "format": "bestaudio/best",
    "quiet": True,
    "no_warnings": True,
    "default_search": "ytsearch1",
    "source_address": "0.0.0.0",
    "extract_flat": "in_playlist",
    "playlistend": MUSIC_MAX_PLAYLIST_ITEMS,
    "skip_download": True,
    "nocheckcertificate": True,
}
YDL_SINGLE_STREAM_OPTS = {
    "format": "bestaudio/best",
    "quiet": True,
    "no_warnings": True,
    "noplaylist": True,
    "source_address": "0.0.0.0",
    "skip_download": True,
    "nocheckcertificate": True,
}

ALLOWED_MUSIC_DOMAINS = (
    "youtube.com",
    "youtu.be",
    "soundcloud.com",
)

# Einstellungen für zuverlässige "1x am Stream-Anfang"-Benachrichtigungen
TWITCH_OFFLINE_CONFIRM_CHECKS = 5          # 5 Minuten am Stück offline, bevor Stream als beendet gilt
TWITCH_MAX_FRESH_START_UPTIME = 15 * 60    # Bei Erststart/unbekanntem Status nur alerten, wenn Stream <= 15 Min. läuft
TWITCH_SAME_STREAM_TOLERANCE = 15 * 60     # Toleranz zum Erkennen desselben Streams nach Neustart
TWITCH_MIN_ALERT_COOLDOWN = 30 * 60        # Mindestabstand (30 Min.) zwischen zwei Alerts pro Server & Streamer

# Cache-Dauer für verifizierte Discord OAuth Tokens (vermeidet Discord-API Rate-Limits)
OAUTH_CACHE_TTL_SECONDS = 120

config_cache = {}
config_loaded_ok = False
config_lock = asyncio.Lock()

# Verhindert Mehrfach-Start der HTTP-API & Mehrfach-Migration bei Discord-Reconnects
api_server_started = False
api_runner = None
legacy_migrated = False

# Persistenter Live-Status pro "<guild_id>:<streamer>" (überlebt Bot-Neustarts)
twitch_streamers_state = {}

# Persistenter Status für Social Alerts (YouTube, Bluesky, Reddit, RSS, Kick, Podcast, Spiel-Updates, etc.)
social_alerts_state = {}

# OAuth-Token-Cache: sha256(token) -> {"expires_at": float, "manageable_guilds": set[str]}
oauth_guild_cache = {}

# Verhindert Doppelklick beim Schließen von Tickets & hält Referenzen auf Giveaway-Tasks
closing_ticket_channels = set()
active_giveaway_tasks = set()

# Multi-Server Musik-Player: guild_id (int) -> GuildMusicPlayer
music_players = {}

UPTIME_UNIT_SECONDS = {
    "second": 1,
    "minute": 60,
    "hour": 3600,
    "day": 86400,
    "week": 604800,
    "month": 2592000,
    "year": 31536000,
}
UPTIME_PART_PATTERN = re.compile(r"\b(\d+)\s+(second|minute|hour|day|week|month|year)s?\b", re.IGNORECASE)
INVALID_TWITCH_MARKERS = (
    "offline",
    "not found",
    "error",
    "invalid",
    "rate limit",
    "too many requests",
    "could not",
    "<html",
    "<!doctype",
)

CORS_HEADERS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization, X-API-Key",
}


# --- KONFIGURATION (MULTI-SERVER + IN-MEMORY CACHE + SICHERES SPEICHERN) ---
def default_guild_config():
    return {
        "twitch_monitors": [],
        "social_alerts": [],
        "welcome": {},
        "tickets": {},
        "reaction_roles": [],
        "blocked_words": [],
    }


def load_config():
    global config_cache, config_loaded_ok
    if not os.path.exists(CONFIG_FILE):
        config_cache = {}
        config_loaded_ok = True
        return config_cache
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("Konfigurationsdatei enthält kein gültiges JSON-Objekt.")
        config_cache = data
        config_loaded_ok = True
        return config_cache
    except Exception as e:
        config_loaded_ok = False
        print(f"❌ Fehler beim Lesen der {CONFIG_FILE}: {e}")
        return None


def get_config():
    return config_cache


def get_guild_config(guild_id):
    cfg = get_config()
    guilds = cfg.get("guilds", {})
    if not isinstance(guilds, dict):
        return default_guild_config()

    raw = guilds.get(str(guild_id))
    if not isinstance(raw, dict):
        return default_guild_config()

    merged = default_guild_config()
    merged.update(raw)
    return merged


def save_config(new_config):
    global config_cache, config_loaded_ok
    if not config_loaded_ok and os.path.exists(CONFIG_FILE):
        print(f"❌ Speichern abgebrochen: {CONFIG_FILE} konnte zuvor nicht sauber geladen werden (Schutz vor Datenverlust).")
        return False

    tmp_file = f"{CONFIG_FILE}.tmp"
    try:
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(new_config, f, indent=4, ensure_ascii=False)
        os.replace(tmp_file, CONFIG_FILE)
        config_cache = dict(new_config)
        config_loaded_ok = True
        return True
    except Exception as e:
        print(f"❌ Fehler beim Speichern der {CONFIG_FILE}: {e}")
        try:
            if os.path.exists(tmp_file):
                os.remove(tmp_file)
        except OSError:
            pass
        return False


async def save_guild_section(guild_id, section_key, value):
    async with config_lock:
        cfg = dict(get_config())
        guilds = dict(cfg.get("guilds", {})) if isinstance(cfg.get("guilds"), dict) else {}
        g_cfg = dict(guilds.get(str(guild_id), default_guild_config()))
        g_cfg[section_key] = value
        guilds[str(guild_id)] = g_cfg
        cfg["guilds"] = guilds
        return save_config(cfg)


async def migrate_legacy_config_if_needed():
    """Übernimmt bestehende Einzel-Server-Einstellungen automatisch einmalig in guilds[guild_id]."""
    global legacy_migrated
    if legacy_migrated or not config_loaded_ok:
        return
    legacy_migrated = True

    cfg = get_config()
    existing_guilds = cfg.get("guilds")
    if isinstance(existing_guilds, dict) and len(existing_guilds) > 0:
        return

    legacy_twitch = cfg.get("twitch_monitors", []) if isinstance(cfg.get("twitch_monitors"), list) else []
    legacy_welcome = cfg.get("welcome", {}) if isinstance(cfg.get("welcome"), dict) else {}
    legacy_tickets = cfg.get("tickets", {}) if isinstance(cfg.get("tickets"), dict) else {}
    legacy_rr = cfg.get("reaction_roles", []) if isinstance(cfg.get("reaction_roles"), list) else []
    legacy_blocked = cfg.get("blocked_words", []) if isinstance(cfg.get("blocked_words"), list) else []

    has_legacy = any([legacy_twitch, legacy_welcome, legacy_tickets, legacy_rr, legacy_blocked])
    if not has_legacy:
        return

    owner_guild_id = None

    # 1) Versuche Besitzer-Server über Kanal-IDs zu erkennen
    candidate_channel_ids = []
    if legacy_welcome.get("channel_id"):
        candidate_channel_ids.append(legacy_welcome.get("channel_id"))
    if legacy_tickets.get("panel_channel_id"):
        candidate_channel_ids.append(legacy_tickets.get("panel_channel_id"))
    for m in legacy_twitch:
        if isinstance(m, dict) and m.get("alert_channel_id"):
            candidate_channel_ids.append(m.get("alert_channel_id"))

    for cid_raw in candidate_channel_ids:
        cid = parse_int(cid_raw)
        if cid:
            ch = bot.get_channel(cid)
            if ch and getattr(ch, "guild", None):
                owner_guild_id = str(ch.guild.id)
                break

    # 2) Versuche Besitzer-Server über Rollen-IDs zu erkennen
    if not owner_guild_id:
        candidate_role_ids = []
        if legacy_welcome.get("role_id"):
            candidate_role_ids.append(legacy_welcome.get("role_id"))
        for rr in legacy_rr:
            if isinstance(rr, dict) and rr.get("role_id"):
                candidate_role_ids.append(rr.get("role_id"))

        for rid_raw in candidate_role_ids:
            rid = parse_int(rid_raw)
            if not rid:
                continue
            for g in bot.guilds:
                if g.get_role(rid):
                    owner_guild_id = str(g.id)
                    break
            if owner_guild_id:
                break

    # 3) Fallback, falls Bot aktuell nur auf einem Server ist
    if not owner_guild_id and len(bot.guilds) == 1:
        owner_guild_id = str(bot.guilds[0].id)

    if not owner_guild_id:
        return

    async with config_lock:
        new_cfg = dict(get_config())
        guilds = dict(new_cfg.get("guilds", {})) if isinstance(new_cfg.get("guilds"), dict) else {}
        if owner_guild_id not in guilds:
            guilds[owner_guild_id] = {
                "twitch_monitors": legacy_twitch,
                "welcome": legacy_welcome,
                "tickets": legacy_tickets,
                "reaction_roles": legacy_rr,
                "blocked_words": legacy_blocked,
            }
            new_cfg["guilds"] = guilds
            if save_config(new_cfg):
                print(f"🔄 Bestehende Einstellungen automatisch auf Server {owner_guild_id} (Multi-Server-Struktur) migriert.")

    # Auch eventuelle alte twitch_state.json Keys (ohne "<guild_id>:") migrieren
    migrated_state = False
    for key in list(twitch_streamers_state.keys()):
        if ":" not in key:
            twitch_streamers_state[f"{owner_guild_id}:{key}"] = twitch_streamers_state.pop(key)
            migrated_state = True
    if migrated_state:
        save_twitch_state()


# --- TWITCH-STATUS PERSISTENZ (VERHINDERT DOPPEL-ALERTS BEI NEUSTARTS) ---
def load_twitch_state():
    global twitch_streamers_state
    if not os.path.exists(TWITCH_STATE_FILE):
        twitch_streamers_state = {}
        return twitch_streamers_state
    try:
        with open(TWITCH_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            twitch_streamers_state = data
        else:
            twitch_streamers_state = {}
    except Exception as e:
        print(f"⚠️ Konnte {TWITCH_STATE_FILE} nicht lesen (starte mit leerem Status): {e}")
        twitch_streamers_state = {}
    return twitch_streamers_state


def save_twitch_state():
    tmp_file = f"{TWITCH_STATE_FILE}.tmp"
    try:
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(twitch_streamers_state, f, indent=2, ensure_ascii=False)
        os.replace(tmp_file, TWITCH_STATE_FILE)
        return True
    except Exception as e:
        print(f"⚠️ Konnte {TWITCH_STATE_FILE} nicht speichern: {e}")
        try:
            if os.path.exists(tmp_file):
                os.remove(tmp_file)
        except OSError:
            pass
        return False


def parse_uptime_seconds(text):
    matches = UPTIME_PART_PATTERN.findall(text or "")
    if not matches:
        return None
    total = 0
    for amount_str, unit in matches:
        total += int(amount_str) * UPTIME_UNIT_SECONDS[unit.lower()]
    return total


# --- HILFSFUNKTIONEN & DISCORD OAUTH VERIFIZIERUNG ---
def json_response(payload, status=200):
    return web.json_response(payload, status=status, headers=CORS_HEADERS)


def parse_int(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(str(value).strip())
    except (ValueError, TypeError):
        return None


def parse_color(value, default=0x5865F2):
    if isinstance(value, int) and not isinstance(value, bool):
        if 0 <= value <= 0xFFFFFF:
            return value
        return default
    if isinstance(value, str):
        cleaned = value.strip().lstrip("#")
        if cleaned:
            try:
                parsed = int(cleaned, 16)
                if 0 <= parsed <= 0xFFFFFF:
                    return parsed
            except ValueError:
                pass
    return default


def color_to_hex(value, default="#5865F2"):
    if isinstance(value, str):
        cleaned = value.strip().lstrip("#")
        if len(cleaned) == 6:
            try:
                int(cleaned, 16)
                return f"#{cleaned.upper()}"
            except ValueError:
                pass
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 0xFFFFFF:
        return f"#{value:06X}"
    return default


def get_configured_api_key():
    env_key = os.environ.get("API_KEY", "").strip()
    if env_key:
        return env_key
    return str(get_config().get("api_key", "")).strip()


def has_valid_admin_api_key(request):
    expected_key = get_configured_api_key()
    if not expected_key:
        return False
    provided_key = request.headers.get("X-API-Key", "").strip()
    return bool(provided_key) and hmac.compare_digest(provided_key, expected_key)


async def verify_guild_access(request, guild_id_str):
    """Prüft per Discord OAuth Bearer-Token (oder Admin API-Key), ob der Nutzer diesen Server verwalten darf."""
    if has_valid_admin_api_key(request):
        return None

    auth_header = request.headers.get("Authorization", "").strip()
    if not auth_header.startswith("Bearer "):
        return json_response(
            {"error": "Nicht angemeldet. Bitte verbinde dich zuerst mit Discord."},
            status=401,
        )

    token = auth_header[7:].strip()
    if not token:
        return json_response(
            {"error": "Ungültiger Discord-Login. Bitte verbinde dich neu mit Discord."},
            status=401,
        )

    now = time.time()
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

    # Abgelaufene Cache-Einträge gelegentlich aufräumen
    if len(oauth_guild_cache) > 500:
        for k in list(oauth_guild_cache.keys()):
            if oauth_guild_cache[k].get("expires_at", 0) < now:
                oauth_guild_cache.pop(k, None)

    cached = oauth_guild_cache.get(token_hash)
    if cached and cached.get("expires_at", 0) > now:
        manageable = cached.get("manageable_guilds", set())
    else:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    "https://discord.com/api/v10/users/@me/guilds",
                    headers={"Authorization": f"Bearer {token}"},
                    timeout=aiohttp.ClientTimeout(total=8),
                ) as resp:
                    if resp.status in (401, 403):
                        oauth_guild_cache.pop(token_hash, None)
                        return json_response(
                            {"error": "Deine Discord-Sitzung ist abgelaufen. Bitte melde dich neu an."},
                            status=401,
                        )
                    if resp.status == 429:
                        return json_response(
                            {"error": "Discord-API kurzzeitig überlastet. Bitte in wenigen Sekunden erneut versuchen."},
                            status=429,
                        )
                    if resp.status != 200:
                        return json_response(
                            {"error": f"Discord-Authentifizierung fehlgeschlagen (HTTP {resp.status})."},
                            status=502,
                        )
                    guilds_data = await resp.json()
        except Exception as e:
            print(f"⚠️ Fehler bei Discord-OAuth-Prüfung: {e}")
            return json_response(
                {"error": "Verbindung zur Discord-Authentifizierung fehlgeschlagen."},
                status=502,
            )

        if not isinstance(guilds_data, list):
            return json_response({"error": "Unerwartete Antwort von Discord."}, status=502)

        manageable = set()
        for g in guilds_data:
            if not isinstance(g, dict) or not g.get("id"):
                continue
            try:
                perms = int(g.get("permissions", 0))
            except (ValueError, TypeError):
                perms = 0
            if g.get("owner") or (perms & 0x8) == 0x8 or (perms & 0x20) == 0x20:
                manageable.add(str(g["id"]))

        oauth_guild_cache[token_hash] = {
            "expires_at": now + OAUTH_CACHE_TTL_SECONDS,
            "manageable_guilds": manageable,
        }

    if str(guild_id_str) not in manageable:
        return json_response(
            {"error": "Keine Berechtigung für diesen Server (Administrator oder 'Server verwalten' erforderlich)."},
            status=403,
        )

    return None


async def parse_json_body(request):
    try:
        data = await request.json()
        if not isinstance(data, dict):
            return None, json_response({"error": "Ungültiger JSON-Body (Objekt erwartet)."}, status=400)
        return data, None
    except Exception:
        return None, json_response({"error": "Ungültiges JSON in der Anfrage."}, status=400)


async def resolve_authorized_guild(request, data):
    """Validiert guild_id aus dem JSON-Body, prüft Discord-Rechte und gibt das Guild-Objekt zurück."""
    guild_id_int = parse_int(data.get("guild_id"))
    if not guild_id_int:
        return None, json_response({"error": "Bitte wähle zuerst oben einen Discord-Server aus (guild_id fehlt)."}, status=400)

    auth_err = await verify_guild_access(request, str(guild_id_int))
    if auth_err:
        return None, auth_err

    guild = bot.get_guild(guild_id_int)
    if not guild:
        return None, json_response(
            {"bot_in_guild": False, "error": "Der Bot ist noch nicht auf diesem Server."},
            status=404,
        )

    return guild, None


async def fetch_guild_text_channel(guild, channel_id):
    """Stellt sicher, dass der Zielkanal existiert UND wirklich zu diesem Server gehört."""
    channel = guild.get_channel(channel_id)
    if channel is None:
        try:
            fetched = await bot.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return None
        if getattr(fetched, "guild", None) and fetched.guild.id == guild.id:
            channel = fetched
        else:
            return None

    if not hasattr(channel, "send"):
        return None
    return channel


async def close_ticket_channel(interaction: discord.Interaction):
    channel = interaction.channel
    if not channel:
        if not interaction.response.is_done():
            await interaction.response.send_message("❌ Kanal nicht gefunden.", ephemeral=True)
        return

    if channel.id in closing_ticket_channels:
        if not interaction.response.is_done():
            await interaction.response.send_message("⏳ Dieses Ticket wird bereits geschlossen...", ephemeral=True)
        return

    closing_ticket_channels.add(channel.id)
    try:
        if not interaction.response.is_done():
            await interaction.response.send_message("🔒 Das Ticket wird in 5 Sekunden geschlossen...")
        await asyncio.sleep(5)
        await channel.delete(reason=f"Ticket geschlossen von {interaction.user}")
    except discord.Forbidden:
        try:
            await interaction.followup.send("❌ Dem Bot fehlt die Berechtigung, diesen Kanal zu löschen!", ephemeral=True)
        except Exception:
            pass
    except discord.NotFound:
        pass
    except Exception as e:
        print(f"❌ Fehler beim Schließen des Tickets {channel.id}: {e}")
        try:
            await interaction.followup.send(f"❌ Fehler beim Schließen des Tickets: {e}", ephemeral=True)
        except Exception:
            pass
    finally:
        closing_ticket_channels.discard(channel.id)


# --- PERSISTENT TICKET VIEWS ---
class PersistentTicketCloseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Ticket schließen",
        style=discord.ButtonStyle.danger,
        emoji="🔒",
        custom_id="persistent_ticket_close",
    )
    async def close_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        await close_ticket_channel(interaction)


class PersistentTicketButton(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(
        label="Ticket erstellen",
        style=discord.ButtonStyle.primary,
        emoji="🎫",
        custom_id="persistent_ticket_create",
    )
    async def create_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        member = interaction.user

        if not guild:
            await interaction.response.send_message("❌ Tickets können nur auf einem Server erstellt werden.", ephemeral=True)
            return

        await interaction.response.defer(ephemeral=True)

        category = discord.utils.get(guild.categories, name="TICKETS")
        if not category:
            try:
                category = await guild.create_category("TICKETS")
            except (discord.Forbidden, discord.HTTPException):
                category = None

        safe_username = re.sub(r"[^a-z0-9_-]", "-", member.name.lower()).strip("-") or str(member.id)
        clean_name = f"ticket-{safe_username}"[:95]

        overwrites = {
            guild.default_role: discord.PermissionOverwrite(read_messages=False),
            member: discord.PermissionOverwrite(read_messages=True, send_messages=True, attach_files=True),
            guild.me: discord.PermissionOverwrite(read_messages=True, send_messages=True, manage_channels=True),
        }

        try:
            channel = await guild.create_text_channel(name=clean_name, category=category, overwrites=overwrites)

            g_cfg = get_guild_config(guild.id)
            t_cfg = g_cfg.get("tickets", {}) if isinstance(g_cfg.get("tickets"), dict) else {}
            open_msg = t_cfg.get(
                "open_message",
                "Willkommen {user}! Ein Teammitglied wird sich gleich um dein Anliegen kümmern.",
            )
            embed_color = parse_color(t_cfg.get("embed_color", "#23a55a"), default=0x23A55A)

            embed = discord.Embed(
                title="🎫 Support-Ticket",
                description=open_msg.replace("{user}", member.mention),
                color=embed_color,
            )
            await channel.send(content=f"{member.mention}", embed=embed, view=PersistentTicketCloseView())
            await interaction.followup.send(f"✅ Dein Ticket wurde erstellt: {channel.mention}", ephemeral=True)
        except discord.Forbidden:
            await interaction.followup.send("❌ Dem Bot fehlen Berechtigungen zum Erstellen von Kanälen!", ephemeral=True)
        except Exception as e:
            await interaction.followup.send(f"❌ Fehler beim Erstellen des Tickets: {e}", ephemeral=True)


# --- DISCORD BOT KLASSE & INTENTS ---
class MorgensBot(commands.Bot):
    async def setup_hook(self):
        self.add_view(PersistentTicketButton())
        self.add_view(PersistentTicketCloseView())
        try:
            synced = await self.tree.sync()
            cmd_names = ", ".join(f"/{c.name}" for c in synced)
            print(f"⚡ {len(synced)} Slash-Command(s) synchronisiert: {cmd_names}")
        except Exception as e:
            print(f"⚠️ Fehler beim Synchronisieren der Slash-Commands: {e}")


intents = discord.Intents.default()
intents.message_content = True
intents.reactions = True
intents.guilds = True
intents.voice_states = True

try:
    intents.members = True
except Exception:
    pass

bot = MorgensBot(command_prefix="!", intents=intents)


# --- MULTI-SERVER MUSIK-BOT (YOUTUBE & SOUNDCLOUD) ---
def find_ffmpeg_executable():
    ffmpeg_bin = shutil.which("ffmpeg")
    if ffmpeg_bin:
        return ffmpeg_bin
    try:
        import imageio_ffmpeg  # optionaler Fallback auf Hosting-Umgebungen ohne System-FFmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def format_duration(seconds):
    if seconds is None:
        return "Live / Unbekannt"
    try:
        total = int(seconds)
    except (ValueError, TypeError):
        return "Unbekannt"
    if total <= 0:
        return "Live / Unbekannt"
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def detect_music_source(url_or_extractor):
    val = str(url_or_extractor or "").lower()
    if "soundcloud" in val:
        return "SoundCloud", 0xFF5500, "🟠"
    return "YouTube", 0xFF0000, "🔴"


def validate_music_query(raw_query):
    """Prüft Links auf YouTube/SoundCloud; reiner Text wird als YouTube-Suche verwendet."""
    query = str(raw_query or "").strip()
    if not query:
        return None, "Bitte gib einen YouTube- oder SoundCloud-Link (oder Suchbegriff) ein."

    if re.match(r"^https?://", query, re.IGNORECASE):
        try:
            host = (urlparse(query).hostname or "").lower()
        except Exception:
            host = ""
        is_allowed = any(host == dom or host.endswith(f".{dom}") for dom in ALLOWED_MUSIC_DOMAINS)
        if not is_allowed:
            return None, "Es werden nur **YouTube**- und **SoundCloud**-Links (oder Suchbegriffe) unterstützt."
        return query, None

    return f"ytsearch1:{query}", None


def _extract_tracks_sync(query, requester_name):
    with yt_dlp.YoutubeDL(YDL_EXTRACT_OPTS) as ydl:
        info = ydl.extract_info(query, download=False)

    if not info:
        return [], False

    now = time.time()
    tracks = []

    if "entries" in info and info["entries"] is not None:
        is_playlist = not str(query).startswith("ytsearch")
        for entry in info["entries"]:
            if not entry:
                continue
            webpage_url = entry.get("webpage_url") or entry.get("url") or ""
            if webpage_url and not re.match(r"^https?://", webpage_url, re.IGNORECASE):
                entry_id = entry.get("id")
                if entry_id and "youtube" in str(entry.get("ie_key", "") or info.get("extractor", "")).lower():
                    webpage_url = f"https://www.youtube.com/watch?v={entry_id}"
            if not webpage_url:
                continue

            # Bei Flat-Playlist ist entry["url"] meist die Webpage-URL, nicht der direkte Audio-Stream
            direct_stream = None
            if entry.get("acodec") or (entry.get("url") and entry.get("url") != webpage_url and entry.get("protocol")):
                direct_stream = entry.get("url")

            source_name, _, _ = detect_music_source(entry.get("extractor") or webpage_url or info.get("extractor"))
            tracks.append(
                {
                    "title": entry.get("title") or "Unbekannter Titel",
                    "webpage_url": webpage_url,
                    "stream_url": direct_stream,
                    "extracted_at": now if direct_stream else 0,
                    "duration": entry.get("duration"),
                    "thumbnail": entry.get("thumbnail"),
                    "uploader": entry.get("uploader") or entry.get("channel") or "",
                    "source": source_name,
                    "requester": requester_name,
                }
            )
            if len(tracks) >= MUSIC_MAX_PLAYLIST_ITEMS:
                break
        return tracks, is_playlist and len(tracks) > 1

    webpage_url = info.get("webpage_url") or query
    source_name, _, _ = detect_music_source(info.get("extractor") or webpage_url)
    tracks.append(
        {
            "title": info.get("title") or "Unbekannter Titel",
            "webpage_url": webpage_url,
            "stream_url": info.get("url"),
            "extracted_at": now if info.get("url") else 0,
            "duration": info.get("duration"),
            "thumbnail": info.get("thumbnail"),
            "uploader": info.get("uploader") or info.get("channel") or "",
            "source": source_name,
            "requester": requester_name,
        }
    )
    return tracks, False


def _resolve_stream_sync(webpage_url):
    with yt_dlp.YoutubeDL(YDL_SINGLE_STREAM_OPTS) as ydl:
        info = ydl.extract_info(webpage_url, download=False)
    if not info:
        return None
    if "entries" in info and info["entries"]:
        info = next((e for e in info["entries"] if e), None)
        if not info:
            return None
    return {
        "stream_url": info.get("url"),
        "title": info.get("title"),
        "duration": info.get("duration"),
        "thumbnail": info.get("thumbnail"),
        "uploader": info.get("uploader") or info.get("channel") or "",
        "webpage_url": info.get("webpage_url") or webpage_url,
    }


def build_now_playing_embed(track, volume_pct=50, queued_count=0):
    source_name, color_int, icon = detect_music_source(track.get("source") or track.get("webpage_url"))
    embed = discord.Embed(
        title=f"{icon} Spielt jetzt ({source_name})",
        description=f"**[{track.get('title', 'Unbekannter Titel')}]({track.get('webpage_url', '')})**",
        color=color_int,
    )
    embed.add_field(name="⏱️ Dauer", value=format_duration(track.get("duration")), inline=True)
    embed.add_field(name="🔊 Lautstärke", value=f"{volume_pct}%", inline=True)
    embed.add_field(name="👤 Angefragt von", value=track.get("requester", "Unbekannt"), inline=True)
    if track.get("uploader"):
        embed.add_field(name="🎤 Kanal / Artist", value=track["uploader"], inline=True)
    if queued_count > 0:
        embed.add_field(name="📋 Warteschlange", value=f"{queued_count} weitere(r) Song(s)", inline=True)
    if track.get("thumbnail"):
        embed.set_thumbnail(url=track["thumbnail"])
    return embed


class MusicControlView(discord.ui.View):
    def __init__(self, guild_id: int):
        super().__init__(timeout=900)
        self.guild_id = guild_id

    async def _check_same_vc(self, interaction: discord.Interaction):
        guild = interaction.guild
        if not guild or not guild.voice_client or not guild.voice_client.is_connected():
            await interaction.response.send_message("❌ Der Bot ist aktuell in keinem Sprachkanal.", ephemeral=True)
            return False
        if not interaction.user.voice or interaction.user.voice.channel != guild.voice_client.channel:
            await interaction.response.send_message(
                "❌ Du musst im selben Sprachkanal wie der Bot sein, um die Musik zu steuern.",
                ephemeral=True,
            )
            return False
        return True

    @discord.ui.button(label="Pause / Weiter", style=discord.ButtonStyle.secondary, emoji="⏯️")
    async def toggle_pause(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._check_same_vc(interaction):
            return
        vc = interaction.guild.voice_client
        if vc.is_playing():
            vc.pause()
            await interaction.response.send_message("⏸️ Wiedergabe pausiert.", ephemeral=True)
        elif vc.is_paused():
            vc.resume()
            await interaction.response.send_message("▶️ Wiedergabe fortgesetzt.", ephemeral=True)
        else:
            await interaction.response.send_message("ℹ️ Aktuell läuft kein Song.", ephemeral=True)

    @discord.ui.button(label="Überspringen", style=discord.ButtonStyle.primary, emoji="⏭️")
    async def skip_track(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._check_same_vc(interaction):
            return
        vc = interaction.guild.voice_client
        if vc.is_playing() or vc.is_paused():
            vc.stop()
            await interaction.response.send_message("⏭️ Song übersprungen.")
        else:
            await interaction.response.send_message("ℹ️ Aktuell läuft kein Song zum Überspringen.", ephemeral=True)

    @discord.ui.button(label="Stopp", style=discord.ButtonStyle.danger, emoji="⏹️")
    async def stop_music(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self._check_same_vc(interaction):
            return
        player = get_music_player(self.guild_id)
        await player.stop_and_clear(interaction.guild, disconnect=True)
        await interaction.response.send_message("⏹️ Musik gestoppt, Warteschlange geleert und Sprachkanal verlassen.")


class GuildMusicPlayer:
    def __init__(self, guild_id: int):
        self.guild_id = guild_id
        self.queue = deque()
        self.current = None
        self.volume = 0.5
        self.text_channel_id = None
        self.lock = asyncio.Lock()
        self.idle_task = None

    def cancel_idle_timer(self):
        if self.idle_task and not self.idle_task.done():
            self.idle_task.cancel()
        self.idle_task = None

    def start_idle_timer(self, guild):
        self.cancel_idle_timer()

        async def _idle_disconnect():
            try:
                await asyncio.sleep(MUSIC_IDLE_DISCONNECT_SECONDS)
                vc = guild.voice_client
                if vc and vc.is_connected() and not vc.is_playing() and not vc.is_paused() and not self.queue:
                    await self.stop_and_clear(guild, disconnect=True)
                    if self.text_channel_id:
                        ch = guild.get_channel(self.text_channel_id)
                        if ch:
                            try:
                                await ch.send("💤 Keine Aktivität mehr – ich habe den Sprachkanal verlassen.")
                            except Exception:
                                pass
            except asyncio.CancelledError:
                pass
            except Exception as e:
                print(f"⚠️ Fehler im Musik-Idle-Timer ({guild.id}): {e}")

        self.idle_task = asyncio.create_task(_idle_disconnect())

    async def stop_and_clear(self, guild, disconnect=True):
        self.cancel_idle_timer()
        self.queue.clear()
        self.current = None
        vc = guild.voice_client if guild else None
        if vc:
            try:
                if vc.is_playing() or vc.is_paused():
                    vc.stop()
            except Exception:
                pass
            if disconnect and vc.is_connected():
                try:
                    await vc.disconnect(force=False)
                except Exception:
                    pass

    async def play_next(self, guild, announce_in_channel=True):
        async with self.lock:
            vc = guild.voice_client
            if not vc or not vc.is_connected():
                self.current = None
                self.queue.clear()
                return None

            if vc.is_playing() or vc.is_paused():
                return self.current

            ffmpeg_exe = find_ffmpeg_executable()
            if not ffmpeg_exe:
                self.current = None
                return None

            while self.queue:
                track = self.queue.popleft()
                stream_url = track.get("stream_url")
                extracted_at = track.get("extracted_at", 0)

                # Frische Stream-URL holen (für Playlist-Einträge oder abgelaufene URLs)
                if not stream_url or (time.time() - extracted_at) > MUSIC_STREAM_CACHE_TTL:
                    try:
                        resolved = await asyncio.to_thread(_resolve_stream_sync, track["webpage_url"])
                        if resolved and resolved.get("stream_url"):
                            track["stream_url"] = resolved["stream_url"]
                            track["extracted_at"] = time.time()
                            if resolved.get("title"):
                                track["title"] = resolved["title"]
                            if resolved.get("duration") is not None:
                                track["duration"] = resolved["duration"]
                            if resolved.get("thumbnail"):
                                track["thumbnail"] = resolved["thumbnail"]
                            if resolved.get("uploader"):
                                track["uploader"] = resolved["uploader"]
                            stream_url = resolved["stream_url"]
                        else:
                            stream_url = None
                    except Exception as ex:
                        print(f"⚠️ Konnte Stream für '{track.get('title')}' nicht laden: {ex}")
                        stream_url = None

                if not stream_url:
                    if self.text_channel_id:
                        ch = guild.get_channel(self.text_channel_id)
                        if ch:
                            try:
                                await ch.send(f"⚠️ Konnte **{track.get('title', 'Track')}** nicht abspielen – überspringe...")
                            except Exception:
                                pass
                    continue

                try:
                    self.cancel_idle_timer()
                    raw_audio = discord.FFmpegPCMAudio(
                        stream_url,
                        executable=ffmpeg_exe,
                        before_options=FFMPEG_BEFORE_OPTIONS,
                        options=FFMPEG_OPTIONS,
                    )
                    source = discord.PCMVolumeTransformer(raw_audio, volume=self.volume)
                    self.current = track

                    def _after_playback(err):
                        if err:
                            print(f"⚠️ Audio-Wiedergabefehler auf '{guild.name}': {err}")
                        fut = asyncio.run_coroutine_threadsafe(
                            self.play_next(guild, announce_in_channel=True),
                            bot.loop,
                        )

                        def _log_future_err(done_fut):
                            try:
                                done_fut.result()
                            except Exception as cb_err:
                                print(f"⚠️ Fehler beim Starten des nächsten Songs auf '{guild.name}': {cb_err}")

                        fut.add_done_callback(_log_future_err)

                    vc.play(source, after=_after_playback)

                    if announce_in_channel and self.text_channel_id:
                        ch = guild.get_channel(self.text_channel_id)
                        if ch:
                            try:
                                embed = build_now_playing_embed(
                                    track,
                                    volume_pct=int(round(self.volume * 100)),
                                    queued_count=len(self.queue),
                                )
                                await ch.send(embed=embed, view=MusicControlView(guild.id))
                            except Exception:
                                pass

                    return track
                except Exception as play_err:
                    print(f"❌ Fehler beim Starten der Audiowiedergabe auf '{guild.name}': {play_err}")
                    self.current = None
                    continue

            # Warteschlange leer -> Idle-Timer starten
            self.current = None
            self.start_idle_timer(guild)
            return None


def get_music_player(guild_id: int) -> GuildMusicPlayer:
    player = music_players.get(guild_id)
    if not player:
        player = GuildMusicPlayer(guild_id)
        music_players[guild_id] = player
    return player


# --- MUSIK SLASH-COMMANDS (/play, /skip, /pause, /resume, /queue, /volume, /stop) ---
@bot.tree.command(name="play", description="Spielt Musik von YouTube oder SoundCloud in deinem Sprachkanal ab")
@app_commands.describe(link="YouTube- oder SoundCloud-Link (oder ein Suchbegriff)")
async def slash_play(interaction: discord.Interaction, link: str):
    guild = interaction.guild
    if not guild:
        await interaction.response.send_message("❌ Dieser Befehl funktioniert nur auf einem Discord-Server.", ephemeral=True)
        return

    if not interaction.user.voice or not interaction.user.voice.channel:
        await interaction.response.send_message("❌ Du musst zuerst in einem Sprachkanal sein!", ephemeral=True)
        return

    if yt_dlp is None:
        await interaction.response.send_message(
            "❌ Das Paket `yt-dlp` ist auf dem Bot-Host noch nicht installiert (siehe `requirements.txt`).",
            ephemeral=True,
        )
        return

    if not find_ffmpeg_executable():
        await interaction.response.send_message(
            "❌ `ffmpeg` wurde auf dem Bot-Host nicht gefunden. Bitte FFmpeg auf dem Server bereitstellen.",
            ephemeral=True,
        )
        return

    normalized_query, validation_error = validate_music_query(link)
    if validation_error:
        await interaction.response.send_message(f"❌ {validation_error}", ephemeral=True)
        return

    target_vc = interaction.user.voice.channel
    existing_vc = guild.voice_client

    if existing_vc and existing_vc.is_connected() and existing_vc.channel != target_vc:
        if existing_vc.is_playing() or existing_vc.is_paused():
            await interaction.response.send_message(
                f"❌ Ich spiele bereits Musik in **{existing_vc.channel.name}**. Komm dazu oder stoppe die Wiedergabe zuerst!",
                ephemeral=True,
            )
            return

    await interaction.response.defer()

    # Sprachkanal betreten oder wechseln
    try:
        if not existing_vc or not existing_vc.is_connected():
            await target_vc.connect(self_deaf=True)
        elif existing_vc.channel != target_vc:
            await existing_vc.move_to(target_vc)
    except discord.Forbidden:
        await interaction.followup.send(f"❌ Mir fehlen Berechtigungen, um **{target_vc.name}** beizutreten oder dort zu sprechen.")
        return
    except RuntimeError as rt_err:
        await interaction.followup.send(
            f"❌ Sprachverbindung fehlgeschlagen (`PyNaCl` auf dem Bot-Host installiert?): {rt_err}"
        )
        return
    except Exception as e:
        await interaction.followup.send(f"❌ Konnte dem Sprachkanal nicht beitreten: {e}")
        return

    # Audio-Infos von YouTube / SoundCloud laden (im Hintergrund-Thread, blockiert den Bot nicht)
    try:
        tracks, is_playlist = await asyncio.to_thread(
            _extract_tracks_sync,
            normalized_query,
            interaction.user.display_name,
        )
    except Exception as e:
        await interaction.followup.send(f"❌ Konnte den Link nicht laden (YouTube/SoundCloud-Fehler): `{str(e)[:250]}`")
        return

    if not tracks:
        await interaction.followup.send("❌ Es wurde kein abspielbarer Track gefunden.")
        return

    player = get_music_player(guild.id)
    player.text_channel_id = interaction.channel_id
    player.cancel_idle_timer()

    vc = guild.voice_client
    was_busy = bool(vc and (vc.is_playing() or vc.is_paused()))

    for t in tracks:
        player.queue.append(t)

    if not was_busy:
        started_track = await player.play_next(guild, announce_in_channel=False)
        if not started_track:
            await interaction.followup.send("❌ Konnte die Audiowiedergabe nicht starten.")
            return

        embed = build_now_playing_embed(
            started_track,
            volume_pct=int(round(player.volume * 100)),
            queued_count=len(player.queue),
        )
        if is_playlist:
            embed.set_footer(text=f"Playlist geladen: {len(tracks)} Songs hinzugefügt (max. {MUSIC_MAX_PLAYLIST_ITEMS}).")
        await interaction.followup.send(embed=embed, view=MusicControlView(guild.id))
    else:
        if is_playlist:
            embed = discord.Embed(
                title="📋 Playlist zur Warteschlange hinzugefügt",
                description=f"**{len(tracks)} Songs** wurden zur Warteschlange hinzugefügt.",
                color=0x5865F2,
            )
            embed.add_field(name="📋 Gesamt in Warteschlange", value=str(len(player.queue)), inline=True)
            await interaction.followup.send(embed=embed)
        else:
            added = tracks[0]
            source_name, color_int, icon = detect_music_source(added.get("source") or added.get("webpage_url"))
            embed = discord.Embed(
                title=f"{icon} Zur Warteschlange hinzugefügt ({source_name})",
                description=f"**[{added.get('title', 'Unbekannter Titel')}]({added.get('webpage_url', '')})**",
                color=color_int,
            )
            embed.add_field(name="⏱️ Dauer", value=format_duration(added.get("duration")), inline=True)
            embed.add_field(name="📋 Position", value=f"#{len(player.queue)}", inline=True)
            if added.get("thumbnail"):
                embed.set_thumbnail(url=added["thumbnail"])
            await interaction.followup.send(embed=embed)


@bot.tree.command(name="skip", description="Überspringt den aktuell laufenden Song")
async def slash_skip(interaction: discord.Interaction):
    guild = interaction.guild
    if not guild or not guild.voice_client or not guild.voice_client.is_connected():
        await interaction.response.send_message("❌ Der Bot ist aktuell in keinem Sprachkanal.", ephemeral=True)
        return
    if not interaction.user.voice or interaction.user.voice.channel != guild.voice_client.channel:
        await interaction.response.send_message("❌ Du musst im selben Sprachkanal wie der Bot sein.", ephemeral=True)
        return
    if guild.voice_client.is_playing() or guild.voice_client.is_paused():
        guild.voice_client.stop()
        await interaction.response.send_message("⏭️ Aktueller Song wurde übersprungen.")
    else:
        await interaction.response.send_message("ℹ️ Aktuell wird kein Song abgespielt.", ephemeral=True)


@bot.tree.command(name="pause", description="Pausiert die aktuelle Musikwiedergabe")
async def slash_pause(interaction: discord.Interaction):
    guild = interaction.guild
    if not guild or not guild.voice_client or not guild.voice_client.is_connected():
        await interaction.response.send_message("❌ Der Bot ist aktuell in keinem Sprachkanal.", ephemeral=True)
        return
    if not interaction.user.voice or interaction.user.voice.channel != guild.voice_client.channel:
        await interaction.response.send_message("❌ Du musst im selben Sprachkanal wie der Bot sein.", ephemeral=True)
        return
    if guild.voice_client.is_playing():
        guild.voice_client.pause()
        await interaction.response.send_message("⏸️ Musik pausiert.")
    else:
        await interaction.response.send_message("ℹ️ Es läuft gerade keine Musik.", ephemeral=True)


@bot.tree.command(name="resume", description="Setzt die pausierte Musikwiedergabe fort")
async def slash_resume(interaction: discord.Interaction):
    guild = interaction.guild
    if not guild or not guild.voice_client or not guild.voice_client.is_connected():
        await interaction.response.send_message("❌ Der Bot ist aktuell in keinem Sprachkanal.", ephemeral=True)
        return
    if not interaction.user.voice or interaction.user.voice.channel != guild.voice_client.channel:
        await interaction.response.send_message("❌ Du musst im selben Sprachkanal wie der Bot sein.", ephemeral=True)
        return
    if guild.voice_client.is_paused():
        guild.voice_client.resume()
        await interaction.response.send_message("▶️ Musik fortgesetzt.")
    else:
        await interaction.response.send_message("ℹ️ Die Musik ist aktuell nicht pausiert.", ephemeral=True)


@bot.tree.command(name="queue", description="Zeigt den aktuellen Song und die Warteschlange an")
async def slash_queue(interaction: discord.Interaction):
    guild = interaction.guild
    if not guild:
        await interaction.response.send_message("❌ Nur auf einem Server verfügbar.", ephemeral=True)
        return

    player = get_music_player(guild.id)
    if not player.current and not player.queue:
        await interaction.response.send_message("📭 Die Warteschlange ist aktuell leer.", ephemeral=True)
        return

    lines = []
    if player.current:
        lines.append(
            f"**Spielt jetzt:** [{player.current.get('title')}]({player.current.get('webpage_url')}) "
            f"(`{format_duration(player.current.get('duration'))}`)"
        )

    if player.queue:
        lines.append("\n**Als Nächstes:**")
        for idx, track in enumerate(list(player.queue)[:15], start=1):
            lines.append(
                f"`{idx}.` [{track.get('title')}]({track.get('webpage_url')}) "
                f"(`{format_duration(track.get('duration'))}`)"
            )
        if len(player.queue) > 15:
            lines.append(f"_... und {len(player.queue) - 15} weitere Songs_")

    embed = discord.Embed(title="🎵 Musik-Warteschlange", description="\n".join(lines), color=0x5865F2)
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="volume", description="Ändert die Musik-Lautstärke (1–100%)")
@app_commands.describe(prozent="Lautstärke in Prozent (1 bis 100)")
async def slash_volume(interaction: discord.Interaction, prozent: app_commands.Range[int, 1, 100]):
    guild = interaction.guild
    if not guild or not guild.voice_client or not guild.voice_client.is_connected():
        await interaction.response.send_message("❌ Der Bot ist aktuell in keinem Sprachkanal.", ephemeral=True)
        return
    if not interaction.user.voice or interaction.user.voice.channel != guild.voice_client.channel:
        await interaction.response.send_message("❌ Du musst im selben Sprachkanal wie der Bot sein.", ephemeral=True)
        return

    player = get_music_player(guild.id)
    player.volume = prozent / 100.0
    if isinstance(guild.voice_client.source, discord.PCMVolumeTransformer):
        guild.voice_client.source.volume = player.volume

    await interaction.response.send_message(f"🔊 Lautstärke auf **{prozent}%** eingestellt.")


@bot.tree.command(name="stop", description="Stoppt die Musik, leert die Warteschlange und verlässt den Sprachkanal")
async def slash_stop(interaction: discord.Interaction):
    guild = interaction.guild
    if not guild or not guild.voice_client or not guild.voice_client.is_connected():
        await interaction.response.send_message("❌ Der Bot ist aktuell in keinem Sprachkanal.", ephemeral=True)
        return
    if not interaction.user.voice or interaction.user.voice.channel != guild.voice_client.channel:
        await interaction.response.send_message("❌ Du musst im selben Sprachkanal wie der Bot sein.", ephemeral=True)
        return

    player = get_music_player(guild.id)
    await player.stop_and_clear(guild, disconnect=True)
    await interaction.response.send_message("⏹️ Musik gestoppt, Warteschlange geleert und Sprachkanal verlassen.")


# --- MULTI-SERVER MULTI-TWITCH MONITOR TASK ---
@tasks.loop(seconds=60)
async def check_twitch_live_status():
    cfg = get_config()
    guilds_cfg = cfg.get("guilds", {})
    if not isinstance(guilds_cfg, dict) or not guilds_cfg:
        return

    # Gruppiert alle Überwachungen nach Twitch-Kanalname (1 API-Aufruf pro Streamer für alle Server!)
    targets_by_streamer = {}
    for guild_id_str, g_cfg in guilds_cfg.items():
        if not isinstance(g_cfg, dict):
            continue
        guild_id_int = parse_int(guild_id_str)
        if not guild_id_int:
            continue
        guild = bot.get_guild(guild_id_int)
        if not guild:
            continue

        monitors = g_cfg.get("twitch_monitors", [])
        if not isinstance(monitors, list):
            continue

        seen_for_guild = set()
        for item in monitors:
            if not isinstance(item, dict):
                continue
            channel_name = str(item.get("twitch_channel", "")).strip().lower()
            alert_channel_id = item.get("alert_channel_id")
            if not channel_name or not alert_channel_id or channel_name in seen_for_guild:
                continue
            seen_for_guild.add(channel_name)
            targets_by_streamer.setdefault(channel_name, []).append((guild, item))

    if not targets_by_streamer:
        return

    state_changed = False

    async with aiohttp.ClientSession() as session:
        for channel_name, guild_targets in targets_by_streamer.items():
            url = f"https://decapi.me/twitch/uptime/{channel_name}"
            try:
                async with session.get(url, timeout=aiohttp.ClientTimeout(total=8)) as resp:
                    if resp.status != 200:
                        continue
                    text = (await resp.text()).strip()
            except Exception as e:
                print(f"⚠️ Twitch-Status-Prüfung für '{channel_name}' übersprungen: {e}")
                continue

            text_lower = text.lower()
            now = int(time.time())

            is_offline_resp = "offline" in text_lower
            uptime_seconds = None
            if not is_offline_resp:
                if not text or any(marker in text_lower for marker in INVALID_TWITCH_MARKERS):
                    continue
                uptime_seconds = parse_uptime_seconds(text)
                if uptime_seconds is None:
                    continue

            for guild, item in guild_targets:
                guild_id_str = str(guild.id)
                state_key = f"{guild_id_str}:{channel_name}"
                had_previous_state = state_key in twitch_streamers_state
                state = twitch_streamers_state.get(state_key)
                if not isinstance(state, dict):
                    state = {
                        "is_online": False,
                        "offline_streak": 0,
                        "last_alert_at": 0,
                        "last_stream_start": 0,
                    }

                # 1) Eindeutig offline -> erst nach mehreren Checks als wirklich beendet werten
                if is_offline_resp:
                    new_streak = int(state.get("offline_streak", 0)) + 1
                    state["offline_streak"] = new_streak
                    if state.get("is_online") and new_streak >= TWITCH_OFFLINE_CONFIRM_CHECKS:
                        state["is_online"] = False
                        print(f"⚫ Twitch-Stream '{channel_name}' (Server {guild.name}) als offline bestätigt.")
                    twitch_streamers_state[state_key] = state
                    state_changed = True
                    continue

                # 2) Online -> Offline-Zähler zurücksetzen
                if state.get("offline_streak", 0) != 0:
                    state["offline_streak"] = 0
                    state_changed = True

                # Bereits als live gemeldet -> garantiert keine zweite Benachrichtigung senden
                if state.get("is_online"):
                    twitch_streamers_state[state_key] = state
                    continue

                estimated_start = now - uptime_seconds
                last_stream_start = int(state.get("last_stream_start", 0) or 0)
                last_alert_at = int(state.get("last_alert_at", 0) or 0)

                # Schutz 1: Derselbe Stream (z. B. nach kurzem Abbruch oder Bot-Neustart)
                if last_stream_start > 0 and abs(estimated_start - last_stream_start) <= TWITCH_SAME_STREAM_TOLERANCE:
                    state["is_online"] = True
                    twitch_streamers_state[state_key] = state
                    state_changed = True
                    continue

                # Schutz 2: Cooldown (verhindert Spam bei OBS-Crash kurz nach Streamstart)
                if last_alert_at > 0 and (now - last_alert_at) < TWITCH_MIN_ALERT_COOLDOWN:
                    state["is_online"] = True
                    state["last_stream_start"] = estimated_start
                    twitch_streamers_state[state_key] = state
                    state_changed = True
                    continue

                # Schutz 3: Erststart ohne Status & Stream läuft schon > 15 Min. -> kein verspäteter Alert
                if not had_previous_state and uptime_seconds > TWITCH_MAX_FRESH_START_UPTIME:
                    state["is_online"] = True
                    state["last_stream_start"] = estimated_start
                    twitch_streamers_state[state_key] = state
                    state_changed = True
                    print(f"ℹ️ Twitch-Stream '{channel_name}' (Server {guild.name}) läuft bereits ({text}) – als live gemerkt.")
                    continue

                # Stream hat neu begonnen -> Benachrichtigung genau EINMAL an diesen Server senden
                alert_channel_id = item.get("alert_channel_id")
                ch_id_int = parse_int(alert_channel_id)
                if not ch_id_int:
                    continue

                try:
                    discord_channel = await fetch_guild_text_channel(guild, ch_id_int)
                    if not discord_channel:
                        print(f"⚠️ Twitch-Alert-Kanal {alert_channel_id} auf Server '{guild.name}' nicht gefunden.")
                        continue

                    color_int = parse_color(item.get("color", "#9146FF"), default=0x9146FF)
                    msg_template = item.get("message") or f"🔴 Hey @everyone! **{channel_name}** ist jetzt live auf Twitch!"

                    embed = discord.Embed(
                        title=f"🔴 {channel_name} ist jetzt live auf Twitch!",
                        url=f"https://twitch.tv/{channel_name}",
                        description=f"Schau vorbei: https://twitch.tv/{channel_name}\n\n**Laufzeit:** {text}",
                        color=color_int,
                    )
                    embed.set_thumbnail(url="https://static-cdn.jtvnw.net/jtv_user_pictures/twitch-profile_image-large.png")

                    await discord_channel.send(content=msg_template.replace("{streamer}", channel_name), embed=embed)
                    state["is_online"] = True
                    state["offline_streak"] = 0
                    state["last_alert_at"] = now
                    state["last_stream_start"] = estimated_start
                    twitch_streamers_state[state_key] = state
                    state_changed = True
                    print(f"📢 Twitch-Alert für '{channel_name}' auf Server '{guild.name}' (Kanal {alert_channel_id}) gesendet!")
                except discord.Forbidden:
                    print(f"❌ Fehlende Berechtigung für Twitch-Alert-Kanal {alert_channel_id} auf Server '{guild.name}'.")
                except Exception as e:
                    print(f"⚠️ Fehler beim Senden des Twitch-Alerts für '{channel_name}' auf Server '{guild.name}': {e}")

    if state_changed:
        save_twitch_state()


@check_twitch_live_status.before_loop
async def before_twitch_check():
    await bot.wait_until_ready()


# --- SOCIAL ALERTS ENGINE (YOUTUBE, BLUESKY, REDDIT, RSS, KICK, PODCAST, SPIEL-UPDATES, TIKTOK/X/INSTA RSS) ---
def load_social_state():
    global social_alerts_state
    if not os.path.exists(SOCIAL_STATE_FILE):
        social_alerts_state = {}
        return social_alerts_state
    try:
        with open(SOCIAL_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        social_alerts_state = data if isinstance(data, dict) else {}
    except Exception as e:
        print(f"⚠️ Konnte {SOCIAL_STATE_FILE} nicht lesen: {e}")
        social_alerts_state = {}
    return social_alerts_state


def save_social_state():
    tmp_file = f"{SOCIAL_STATE_FILE}.tmp"
    try:
        with open(tmp_file, "w", encoding="utf-8") as f:
            json.dump(social_alerts_state, f, indent=2, ensure_ascii=False)
        os.replace(tmp_file, SOCIAL_STATE_FILE)
        return True
    except Exception as e:
        print(f"⚠️ Konnte {SOCIAL_STATE_FILE} nicht speichern: {e}")
        try:
            if os.path.exists(tmp_file):
                os.remove(tmp_file)
        except OSError:
            pass
        return False


def strip_html_text(raw_text, max_len=280):
    if not raw_text:
        return ""
    cleaned = re.sub(r"<[^>]+>", " ", str(raw_text))
    cleaned = html.unescape(cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _xml_local(tag):
    return tag.split("}", 1)[-1] if "}" in tag else tag


def parse_rss_or_atom_latest(xml_text):
    """Parst RSS 2.0 und Atom XML Feeds (YouTube, Reddit, Podcast, RSS, Patch-Notes, RSS-Bridges)."""
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return None

    root_name = _xml_local(root.tag).lower()

    # Atom-Feed (<feed><entry>...) – u. a. YouTube & Reddit
    if root_name == "feed":
        entry = None
        for child in root:
            if _xml_local(child.tag).lower() == "entry":
                entry = child
                break
        if entry is None:
            return None

        item_id = ""
        title = ""
        link = ""
        author = ""
        summary = ""
        thumbnail = ""

        for el in entry:
            name = _xml_local(el.tag).lower()
            if name in ("id", "videoid") and el.text:
                if not item_id or name == "videoid":
                    item_id = el.text.strip()
            elif name == "title" and el.text:
                title = el.text.strip()
            elif name == "link":
                href = el.attrib.get("href", "").strip()
                rel = el.attrib.get("rel", "alternate").lower()
                if href and (not link or rel == "alternate"):
                    link = href
            elif name == "author":
                for sub in el:
                    if _xml_local(sub.tag).lower() == "name" and sub.text:
                        author = sub.text.strip()
                        break
            elif name in ("summary", "content") and el.text and not summary:
                summary = strip_html_text(el.text)
            elif name == "group":
                for sub in el:
                    sname = _xml_local(sub.tag).lower()
                    if sname == "thumbnail" and sub.attrib.get("url"):
                        thumbnail = sub.attrib["url"]
                    elif sname == "description" and sub.text and not summary:
                        summary = strip_html_text(sub.text)
            elif name == "thumbnail" and el.attrib.get("url") and not thumbnail:
                thumbnail = el.attrib["url"]

        if not item_id:
            item_id = link or title
        if not item_id:
            return None
        return {
            "id": item_id,
            "title": title or "Neuer Beitrag",
            "url": link,
            "author": author,
            "summary": summary,
            "thumbnail": thumbnail,
        }

    # RSS 2.0 Feed (<rss><channel><item>...)
    channel = None
    for child in root:
        if _xml_local(child.tag).lower() == "channel":
            channel = child
            break
    if channel is None:
        return None

    feed_title = ""
    feed_image = ""
    item = None
    for child in channel:
        cname = _xml_local(child.tag).lower()
        if cname == "title" and child.text and not feed_title:
            feed_title = child.text.strip()
        elif cname == "image":
            if child.attrib.get("href") and not feed_image:
                feed_image = child.attrib["href"]
            else:
                for sub in child:
                    if _xml_local(sub.tag).lower() == "url" and sub.text:
                        feed_image = sub.text.strip()
                        break
        elif cname == "item" and item is None:
            item = child

    if item is None:
        return None

    item_id = ""
    title = ""
    link = ""
    author = feed_title
    summary = ""
    thumbnail = feed_image

    for el in item:
        name = _xml_local(el.tag).lower()
        if name == "guid" and el.text:
            item_id = el.text.strip()
        elif name == "title" and el.text:
            title = el.text.strip()
        elif name == "link" and el.text:
            link = el.text.strip()
        elif name in ("author", "creator") and el.text:
            author = el.text.strip()
        elif name in ("description", "encoded") and el.text and not summary:
            summary = strip_html_text(el.text)
        elif name in ("thumbnail", "content") and el.attrib.get("url"):
            mtype = el.attrib.get("type", "")
            if name == "thumbnail" or mtype.startswith("image/"):
                thumbnail = el.attrib["url"]
        elif name == "image" and el.attrib.get("href"):
            thumbnail = el.attrib["href"]
        elif name == "enclosure" and el.attrib.get("url") and not link:
            if not el.attrib.get("type", "").startswith("image/"):
                link = el.attrib["url"]

    if not item_id:
        item_id = link or title
    if not item_id:
        return None
    return {
        "id": item_id,
        "title": title or "Neuer Beitrag",
        "url": link,
        "author": author,
        "summary": summary,
        "thumbnail": thumbnail,
    }


async def resolve_youtube_channel_id(session, raw_target):
    target = str(raw_target or "").strip()
    if not target:
        return None

    # Direkte Channel-ID (UC...)
    if re.fullmatch(r"UC[\w-]{22}", target):
        return target

    # URL mit /channel/UC...
    ch_match = re.search(r"youtube\.com/channel/(UC[\w-]{22})", target, re.IGNORECASE)
    if ch_match:
        return ch_match.group(1)

    # URL bereits als Feed-URL
    feed_match = re.search(r"channel_id=(UC[\w-]{22})", target, re.IGNORECASE)
    if feed_match:
        return feed_match.group(1)

    # @Handle oder Kanal-URL auflösen
    if re.match(r"^https?://", target, re.IGNORECASE):
        url = target
    else:
        handle = target if target.startswith("@") else f"@{target}"
        url = f"https://www.youtube.com/{quote(handle)}"

    try:
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept-Language": "de-DE,de;q=0.9,en;q=0.8",
        }
        async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            page_html = await resp.text()
        for pattern in (
            r'"externalId"\s*:\s*"(UC[\w-]{22})"',
            r'"channelId"\s*:\s*"(UC[\w-]{22})"',
            r'itemprop="identifier"\s+content="(UC[\w-]{22})"',
            r'youtube\.com/feeds/videos\.xml\?channel_id=(UC[\w-]{22})',
        ):
            m = re.search(pattern, page_html)
            if m:
                return m.group(1)
    except Exception as e:
        print(f"⚠️ YouTube-Kanal-Auflösung für '{target}' fehlgeschlagen: {e}")
    return None


async def fetch_social_alert_latest(session, platform, target, resolved_url=""):
    """Ruft den neuesten Beitrag / Live-Status für die jeweilige Plattform ab."""
    headers = {"User-Agent": "MorgensDiscordBot/2.0 (+https://discord.com)"}

    if platform == "youtube":
        feed_url = resolved_url
        if not feed_url:
            cid = await resolve_youtube_channel_id(session, target)
            if not cid:
                return None
            feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"
        async with session.get(feed_url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            return parse_rss_or_atom_latest(await resp.text())

    if platform == "bluesky":
        actor = str(target).strip().lstrip("@")
        if "." not in actor:
            actor = f"{actor}.bsky.social"
        url = f"https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed?actor={quote(actor)}&limit=3&filter=posts_no_replies"
        async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            payload = await resp.json()
        feed = payload.get("feed") or []
        if not feed:
            return None
        post = feed[0].get("post") or {}
        uri = post.get("uri", "")
        record = post.get("record") or {}
        author_obj = post.get("author") or {}
        handle = author_obj.get("handle") or actor
        rkey = uri.rsplit("/", 1)[-1] if "/" in uri else ""
        post_url = f"https://bsky.app/profile/{handle}/post/{rkey}" if rkey else f"https://bsky.app/profile/{handle}"
        text = str(record.get("text") or "").strip()
        thumb = ""
        embed_obj = post.get("embed") or {}
        if isinstance(embed_obj.get("images"), list) and embed_obj["images"]:
            thumb = embed_obj["images"][0].get("thumb") or embed_obj["images"][0].get("fullsize") or ""
        elif author_obj.get("avatar"):
            thumb = author_obj["avatar"]
        return {
            "id": uri or post.get("cid", ""),
            "title": f"Neuer Bluesky-Post von @{handle}",
            "url": post_url,
            "author": author_obj.get("displayName") or handle,
            "summary": text[:280] + ("…" if len(text) > 280 else ""),
            "thumbnail": thumb,
        }

    if platform == "reddit":
        sub = re.sub(r"^https?://(www\.)?reddit\.com/r/", "", str(target).strip(), flags=re.IGNORECASE)
        sub = sub.lstrip("/").lstrip("r/").split("/")[0].strip()
        if not sub:
            return None
        url = f"https://www.reddit.com/r/{quote(sub)}/new/.rss"
        async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            item = parse_rss_or_atom_latest(await resp.text())
            if item and not item.get("author"):
                item["author"] = f"r/{sub}"
            return item

    if platform == "game_updates":
        raw = str(target).strip()
        # Entweder Steam App-ID (Zahl) oder direkte Patchnotes-RSS-URL
        if re.fullmatch(r"\d+", raw):
            url = f"https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/?appid={raw}&count=3&maxlength=320"
            async with session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    return None
                payload = await resp.json()
            news_items = ((payload.get("appnews") or {}).get("newsitems")) or []
            if not news_items:
                return None
            newest = news_items[0]
            return {
                "id": str(newest.get("gid") or newest.get("url") or ""),
                "title": str(newest.get("title") or "Neues Spiel-Update").strip(),
                "url": str(newest.get("url") or f"https://store.steampowered.com/news/app/{raw}"),
                "author": str(newest.get("feedlabel") or newest.get("author") or f"Steam App {raw}"),
                "summary": strip_html_text(newest.get("contents", "")),
                "thumbnail": f"https://cdn.akamai.steamstatic.com/steam/apps/{raw}/header.jpg",
            }
        if re.match(r"^https?://", raw, re.IGNORECASE):
            async with session.get(raw, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                if resp.status != 200:
                    return None
                return parse_rss_or_atom_latest(await resp.text())
        return None

    if platform == "kick":
        channel = str(target).strip().lower().lstrip("@")
        channel = re.sub(r"^https?://(www\.)?kick\.com/", "", channel).split("/")[0].strip()
        if not channel:
            return None
        url = f"https://kick.com/api/v2/channels/{quote(channel)}"
        kick_headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "Accept": "application/json",
        }
        async with session.get(url, headers=kick_headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status != 200:
                return None
            payload = await resp.json()
        livestream = payload.get("livestream")
        if not livestream or not livestream.get("is_live", True):
            return {"is_live": False, "id": ""}
        stream_id = str(livestream.get("id") or livestream.get("created_at") or "live")
        thumb = ""
        if isinstance(livestream.get("thumbnail"), dict):
            thumb = livestream["thumbnail"].get("url") or ""
        return {
            "is_live": True,
            "id": stream_id,
            "title": str(livestream.get("session_title") or f"{channel} ist jetzt live auf Kick!"),
            "url": f"https://kick.com/{channel}",
            "author": channel,
            "summary": f"Kategorie: {((livestream.get('categories') or [{}])[0]).get('name', 'Live Stream')}",
            "thumbnail": thumb,
        }

    # RSS, Podcast sowie TikTok / X / Instagram via RSS-Feed-URL
    feed_url = resolved_url or str(target).strip()
    if not re.match(r"^https?://", feed_url, re.IGNORECASE):
        return None
    async with session.get(feed_url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)) as resp:
        if resp.status != 200:
            return None
        return parse_rss_or_atom_latest(await resp.text())


@tasks.loop(seconds=180)
async def check_social_alerts():
    cfg = get_config()
    guilds_cfg = cfg.get("guilds", {})
    if not isinstance(guilds_cfg, dict) or not guilds_cfg:
        return

    # Gruppiert nach (platform, fetch_key), damit jeder externe Feed nur 1x pro Durchlauf abgefragt wird
    grouped_targets = {}
    for guild_id_str, g_cfg in guilds_cfg.items():
        if not isinstance(g_cfg, dict):
            continue
        guild_id_int = parse_int(guild_id_str)
        guild = bot.get_guild(guild_id_int) if guild_id_int else None
        if not guild:
            continue

        alerts = g_cfg.get("social_alerts", [])
        if not isinstance(alerts, list):
            continue

        for item in alerts:
            if not isinstance(item, dict):
                continue
            platform = str(item.get("platform", "")).strip().lower()
            target = str(item.get("target", "")).strip()
            alert_channel_id = item.get("alert_channel_id")
            if platform not in SUPPORTED_SOCIAL_PLATFORMS or not target or not alert_channel_id:
                continue
            resolved_url = str(item.get("resolved_url", "") or "").strip()
            fetch_key = (platform, (resolved_url or target).lower())
            grouped_targets.setdefault(fetch_key, []).append((guild, item))

    if not grouped_targets:
        return

    state_changed = False

    async with aiohttp.ClientSession() as session:
        for (platform, _), guild_items in grouped_targets.items():
            sample_item = guild_items[0][1]
            try:
                latest = await fetch_social_alert_latest(
                    session,
                    platform,
                    sample_item.get("target", ""),
                    sample_item.get("resolved_url", ""),
                )
            except Exception as e:
                print(f"⚠️ Social-Alert-Abruf ({platform} / {sample_item.get('target')}) fehlgeschlagen: {e}")
                continue

            if not latest:
                continue

            meta = SUPPORTED_SOCIAL_PLATFORMS[platform]

            for guild, item in guild_items:
                alert_id = str(item.get("id") or f"{platform}:{item.get('target')}")
                state_key = f"{guild.id}:{alert_id}"
                prev_state = social_alerts_state.get(state_key)

                # Sonderbehandlung Live-Plattform Kick (1x pro Stream-Start)
                if platform == "kick":
                    is_live = bool(latest.get("is_live"))
                    if not is_live:
                        if isinstance(prev_state, dict) and prev_state.get("is_online"):
                            prev_state["is_online"] = False
                            social_alerts_state[state_key] = prev_state
                            state_changed = True
                        continue

                    stream_id = latest.get("id", "")
                    if isinstance(prev_state, dict) and (
                        prev_state.get("is_online") or prev_state.get("last_seen_id") == stream_id
                    ):
                        continue
                    if prev_state is None:
                        # Bei Erststart keine alten Streams nachmelden, aber Status merken
                        social_alerts_state[state_key] = {"is_online": True, "last_seen_id": stream_id}
                        state_changed = True
                        continue
                else:
                    latest_id = str(latest.get("id") or "").strip()
                    if not latest_id:
                        continue
                    if prev_state is None:
                        # Erstes Einlesen -> neuesten Eintrag merken, ohne alte Beiträge zu spammen
                        social_alerts_state[state_key] = {"last_seen_id": latest_id}
                        state_changed = True
                        continue
                    if isinstance(prev_state, dict) and prev_state.get("last_seen_id") == latest_id:
                        continue

                # Neuer Beitrag / neuer Kick-Stream -> genau 1x an den Discord-Kanal senden
                ch_id_int = parse_int(item.get("alert_channel_id"))
                if not ch_id_int:
                    continue

                try:
                    discord_channel = await fetch_guild_text_channel(guild, ch_id_int)
                    if not discord_channel:
                        continue

                    color_int = parse_color(item.get("color", meta["color"]), default=parse_color(meta["color"]))
                    display_target = item.get("label") or item.get("target") or meta["label"]
                    msg_template = item.get("message") or f"{meta['emoji']} Neues Update von **{display_target}**!"
                    content_text = (
                        msg_template
                        .replace("{target}", str(display_target))
                        .replace("{title}", str(latest.get("title") or ""))
                        .replace("{url}", str(latest.get("url") or ""))
                        .replace("{author}", str(latest.get("author") or display_target))
                    )

                    embed = discord.Embed(
                        title=f"{meta['emoji']} {latest.get('title', 'Neuer Beitrag')}"[:250],
                        url=latest.get("url") or None,
                        description=latest.get("summary") or (latest.get("url") or ""),
                        color=color_int,
                    )
                    if latest.get("author"):
                        embed.set_author(name=f"{meta['label']} • {latest['author']}")
                    else:
                        embed.set_author(name=meta["label"])
                    if latest.get("thumbnail"):
                        embed.set_thumbnail(url=latest["thumbnail"])

                    await discord_channel.send(content=content_text, embed=embed)

                    if platform == "kick":
                        social_alerts_state[state_key] = {"is_online": True, "last_seen_id": latest.get("id", "")}
                    else:
                        social_alerts_state[state_key] = {"last_seen_id": str(latest.get("id", ""))}
                    state_changed = True
                    print(f"📢 Social-Alert ({meta['label']}: {display_target}) auf Server '{guild.name}' gesendet!")
                except discord.Forbidden:
                    print(f"❌ Fehlende Berechtigung für Social-Alert-Kanal {ch_id_int} auf Server '{guild.name}'.")
                except Exception as send_err:
                    print(f"⚠️ Fehler beim Senden des Social-Alerts auf '{guild.name}': {send_err}")

    if state_changed:
        save_social_state()


@check_social_alerts.before_loop
async def before_social_alerts_check():
    await bot.wait_until_ready()


# --- DASHBOARD API SERVER ---
async def handle_bot_info(request):
    if request.method == "OPTIONS":
        return web.Response(headers=CORS_HEADERS)

    return json_response(
        {
            "online": True,
            "bot_name": bot.user.name if bot.user else "Morgens-Bot",
            "client_id": str(bot.user.id) if bot.user else "",
            "guild_count": len(bot.guilds),
            "bot_version": BOT_VERSION,
            "boot_id": BOT_BOOT_ID,
        }
    )


async def handle_guild_data(request):
    if request.method == "OPTIONS":
        return web.Response(headers=CORS_HEADERS)

    guild_id_int = parse_int(request.match_info.get("guild_id"))
    if not guild_id_int:
        return json_response({"error": "Ungültige Server-ID."}, status=400)

    auth_err = await verify_guild_access(request, str(guild_id_int))
    if auth_err:
        return auth_err

    guild = bot.get_guild(guild_id_int)
    if not guild:
        return json_response(
            {
                "bot_in_guild": False,
                "error": "Der Bot ist noch nicht auf diesem Server. Lade ihn zuerst ein!",
            },
            status=404,
        )

    channels = [{"id": str(c.id), "name": c.name} for c in guild.text_channels]
    channels.sort(key=lambda x: x["name"].lower())

    roles = [
        {"id": str(r.id), "name": r.name}
        for r in reversed(guild.roles)
        if r.name != "@everyone"
    ]

    g_cfg = get_guild_config(guild.id)
    saved_config = {
        "twitch_monitors": g_cfg.get("twitch_monitors", []),
        "social_alerts": g_cfg.get("social_alerts", []),
        "welcome": g_cfg.get("welcome", {}),
        "tickets": g_cfg.get("tickets", {}),
        "reaction_roles": g_cfg.get("reaction_roles", []),
        "blocked_words": g_cfg.get("blocked_words", []),
    }

    return json_response(
        {
            "bot_in_guild": True,
            "guild_name": guild.name,
            "channels": channels,
            "roles": roles,
            "config": saved_config,
        }
    )


async def handle_send_message(request):
    if request.method == "OPTIONS":
        return web.Response(headers=CORS_HEADERS)

    data, err = await parse_json_body(request)
    if err:
        return err

    guild, err = await resolve_authorized_guild(request, data)
    if err:
        return err

    channel_id = parse_int(data.get("channel_id"))
    if not channel_id:
        return json_response({"error": "Ungültige oder fehlende channel_id."}, status=400)

    title = str(data.get("title", "") or "").strip()
    body = str(data.get("body", "") or "").strip()
    content = str(data.get("content", "") or "").strip()
    color = parse_color(data.get("color", 0x5865F2))

    if not title and not body and not content:
        return json_response({"error": "Nachrichtentext darf nicht leer sein."}, status=400)

    try:
        channel = await fetch_guild_text_channel(guild, channel_id)
        if not channel:
            return json_response({"error": "Kanal nicht gefunden oder gehört nicht zu diesem Server."}, status=404)

        embed = discord.Embed(description=body or None, color=color)
        if title:
            embed.title = title

        await channel.send(content=content or None, embed=embed)
        return json_response({"success": True})
    except discord.Forbidden:
        return json_response({"error": "Dem Bot fehlen Berechtigungen in diesem Kanal."}, status=403)
    except Exception as e:
        return json_response({"error": str(e)}, status=500)


async def handle_send_poll(request):
    if request.method == "OPTIONS":
        return web.Response(headers=CORS_HEADERS)

    data, err = await parse_json_body(request)
    if err:
        return err

    guild, err = await resolve_authorized_guild(request, data)
    if err:
        return err

    channel_id = parse_int(data.get("channel_id"))
    if not channel_id:
        return json_response({"error": "Ungültige oder fehlende channel_id."}, status=400)

    question = str(data.get("question", "Umfrage") or "Umfrage").strip()
    options = data.get("options", [])
    color = parse_color(data.get("color", 0x5865F2))

    if not isinstance(options, list) or not options:
        return json_response({"error": "Mindestens eine Umfrage-Option ist erforderlich."}, status=400)

    try:
        channel = await fetch_guild_text_channel(guild, channel_id)
        if not channel:
            return json_response({"error": "Kanal nicht gefunden oder gehört nicht zu diesem Server."}, status=404)

        desc = ""
        emojis_to_add = []
        for opt in options:
            if not isinstance(opt, dict):
                continue
            text = str(opt.get("text", "") or "").strip()
            emoji = str(opt.get("emoji", "") or "").strip()
            if text:
                prefix = f"{emoji} " if emoji else "• "
                desc += f"{prefix}**{text}**\n\n"
                if emoji:
                    emojis_to_add.append(emoji)

        if not desc:
            return json_response({"error": "Mindestens eine gültige Option mit Text ist erforderlich."}, status=400)

        desc += "_Reagiere unten mit dem entsprechenden Emoji zum Abstimmen!_"
        embed = discord.Embed(title=f"📊 {question}", description=desc, color=color)
        poll_msg = await channel.send(embed=embed)

        for emoji in emojis_to_add:
            try:
                await poll_msg.add_reaction(emoji)
            except Exception as react_err:
                print(f"⚠️ Konnte Umfrage-Emoji '{emoji}' nicht hinzufügen: {react_err}")

        return json_response({"success": True, "message_id": str(poll_msg.id)})
    except discord.Forbidden:
        return json_response({"error": "Dem Bot fehlen Berechtigungen in diesem Kanal."}, status=403)
    except Exception as e:
        return json_response({"error": str(e)}, status=500)


# --- SPEICHER-ROUTEN (PRO SERVER ISOLIERT) ---
async def handle_save_twitch(request):
    if request.method == "OPTIONS":
        return web.Response(headers=CORS_HEADERS)

    data, err = await parse_json_body(request)
    if err:
        return err

    guild, err = await resolve_authorized_guild(request, data)
    if err:
        return err

    monitors = data.get("twitch_monitors", [])
    if not isinstance(monitors, list):
        return json_response({"error": "twitch_monitors muss eine Liste sein."}, status=400)

    cleaned_monitors = []
    seen_channels = set()
    for item in monitors:
        if not isinstance(item, dict):
            continue
        t_name = str(item.get("twitch_channel", "")).strip().lower()
        ch_id = parse_int(item.get("alert_channel_id"))
        if not t_name or not ch_id or t_name in seen_channels:
            continue
        # Sicherstellen, dass der Alert-Kanal zu diesem Server gehört
        ch = await fetch_guild_text_channel(guild, ch_id)
        if not ch:
            return json_response(
                {"error": f"Alert-Kanal {ch_id} gehört nicht zu Server '{guild.name}'."},
                status=400,
            )
        seen_channels.add(t_name)
        cleaned_monitors.append(
            {
                "twitch_channel": t_name,
                "alert_channel_id": str(ch_id),
                "channel_name": ch.name,
                "message": str(item.get("message") or "🔴 Hey @everyone! {streamer} ist jetzt live auf Twitch!"),
                "color": color_to_hex(item.get("color", "#9146FF"), default="#9146FF"),
            }
        )

    if not await save_guild_section(guild.id, "twitch_monitors", cleaned_monitors):
        return json_response({"error": "Fehler beim Speichern von config.json."}, status=500)

    # Entfernte Streamer dieses Servers aus dem Live-Status-Speicher bereinigen
    prefix = f"{guild.id}:"
    removed_any = False
    for key in list(twitch_streamers_state.keys()):
        if key.startswith(prefix):
            streamer_name = key[len(prefix):]
            if streamer_name not in seen_channels:
                twitch_streamers_state.pop(key, None)
                removed_any = True
    if removed_any:
        save_twitch_state()

    print(f"💾 Twitch-Überwachungen für Server '{guild.name}' gespeichert: {len(cleaned_monitors)} Streamer aktiv")
    return json_response({"success": True})


async def handle_save_social_alerts(request):
    if request.method == "OPTIONS":
        return web.Response(headers=CORS_HEADERS)

    data, err = await parse_json_body(request)
    if err:
        return err

    guild, err = await resolve_authorized_guild(request, data)
    if err:
        return err

    raw_alerts = data.get("social_alerts", [])
    if not isinstance(raw_alerts, list):
        return json_response({"error": "social_alerts muss eine Liste sein."}, status=400)

    cleaned_alerts = []
    seen_keys = set()

    async with aiohttp.ClientSession() as session:
        for item in raw_alerts:
            if not isinstance(item, dict):
                continue
            platform = str(item.get("platform", "")).strip().lower()
            target = str(item.get("target", "")).strip()
            ch_id = parse_int(item.get("alert_channel_id"))
            if platform not in SUPPORTED_SOCIAL_PLATFORMS or not target or not ch_id:
                continue

            ch = await fetch_guild_text_channel(guild, ch_id)
            if not ch:
                return json_response(
                    {"error": f"Alert-Kanal {ch_id} gehört nicht zu Server '{guild.name}'."},
                    status=400,
                )

            resolved_url = str(item.get("resolved_url", "") or "").strip()

            # Plattform-spezifische Validierung / Auflösung
            if platform == "youtube" and not resolved_url:
                yt_cid = await resolve_youtube_channel_id(session, target)
                if not yt_cid:
                    return json_response(
                        {
                            "error": (
                                f"YouTube-Kanal '{target}' konnte nicht aufgelöst werden. "
                                "Nutze ein gültiges @Handle, eine Kanal-URL oder direkt die Channel-ID (beginnt mit UC...)."
                            )
                        },
                        status=400,
                    )
                resolved_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={yt_cid}"
            elif platform in ("rss", "podcast", "tiktok", "x", "instagram"):
                if not re.match(r"^https?://", target, re.IGNORECASE):
                    meta_name = SUPPORTED_SOCIAL_PLATFORMS[platform]["label"]
                    return json_response(
                        {"error": f"Für {meta_name} wird eine gültige RSS/Atom-Feed-URL (https://...) benötigt."},
                        status=400,
                    )
                resolved_url = target
            elif platform == "game_updates":
                if not re.fullmatch(r"\d+", target) and not re.match(r"^https?://", target, re.IGNORECASE):
                    return json_response(
                        {"error": "Für Spiel-Updates bitte eine Steam App-ID (z. B. 730) oder eine Patch-RSS-URL angeben."},
                        status=400,
                    )

            dedupe_key = (platform, (resolved_url or target).lower(), str(ch_id))
            if dedupe_key in seen_keys:
                continue
            seen_keys.add(dedupe_key)

            meta = SUPPORTED_SOCIAL_PLATFORMS[platform]
            alert_id = str(item.get("id") or hashlib.sha1(f"{platform}:{target.lower()}:{ch_id}".encode("utf-8")).hexdigest()[:12])
            cleaned_alerts.append(
                {
                    "id": alert_id,
                    "platform": platform,
                    "target": target,
                    "label": str(item.get("label") or target).strip(),
                    "resolved_url": resolved_url,
                    "alert_channel_id": str(ch_id),
                    "channel_name": ch.name,
                    "message": str(item.get("message") or f"{meta['emoji']} Neues Update von **{{target}}**!"),
                    "color": color_to_hex(item.get("color", meta["color"]), default=meta["color"]),
                }
            )

    if not await save_guild_section(guild.id, "social_alerts", cleaned_alerts):
        return json_response({"error": "Fehler beim Speichern von config.json."}, status=500)

    # Entfernte Alerts aus social_state.json bereinigen
    valid_ids = {a["id"] for a in cleaned_alerts}
    prefix = f"{guild.id}:"
    removed_any = False
    for key in list(social_alerts_state.keys()):
        if key.startswith(prefix) and key[len(prefix):] not in valid_ids:
            social_alerts_state.pop(key, None)
            removed_any = True
    if removed_any:
        save_social_state()

    print(f"💾 Social Alerts für Server '{guild.name}' gespeichert: {len(cleaned_alerts)} aktiv")
    return json_response({"success": True, "social_alerts": cleaned_alerts})


async def handle_save_welcome(request):
    if request.method == "OPTIONS":
        return web.Response(headers=CORS_HEADERS)

    data, err = await parse_json_body(request)
    if err:
        return err

    guild, err = await resolve_authorized_guild(request, data)
    if err:
        return err

    channel_id_str = str(data.get("channel_id", "") or "").strip()
    if channel_id_str:
        cid = parse_int(channel_id_str)
        if not cid or not await fetch_guild_text_channel(guild, cid):
            return json_response({"error": "Willkommens-Kanal gehört nicht zu diesem Server."}, status=400)

    role_id_str = str(data.get("role_id", "") or "").strip()
    if role_id_str:
        rid = parse_int(role_id_str)
        if not rid or not guild.get_role(rid):
            return json_response({"error": "Ausgewählte Rolle gehört nicht zu diesem Server."}, status=400)

    welcome_cfg = {
        "channel_id": channel_id_str,
        "role_id": role_id_str,
        "title": str(data.get("title", "👋 Willkommen auf dem Server!") or "👋 Willkommen auf dem Server!"),
        "message": str(
            data.get("message", "Hey {user}, schön dass du auf {server} bist! Du bist Mitglied #{count}.")
            or "Hey {user}, schön dass du auf {server} bist! Du bist Mitglied #{count}."
        ),
        "color": color_to_hex(data.get("color", "#5865F2"), default="#5865F2"),
    }

    if not await save_guild_section(guild.id, "welcome", welcome_cfg):
        return json_response({"error": "Fehler beim Speichern von config.json."}, status=500)

    print(f"💾 Willkommens-Einstellungen für Server '{guild.name}' gespeichert.")
    return json_response({"success": True})


async def handle_save_tickets(request):
    if request.method == "OPTIONS":
        return web.Response(headers=CORS_HEADERS)

    data, err = await parse_json_body(request)
    if err:
        return err

    guild, err = await resolve_authorized_guild(request, data)
    if err:
        return err

    existing = get_guild_config(guild.id).get("tickets", {})
    if not isinstance(existing, dict):
        existing = {}

    panel_channel_id = str(data.get("panel_channel_id", existing.get("panel_channel_id", "")) or "").strip()
    if panel_channel_id:
        cid = parse_int(panel_channel_id)
        if not cid or not await fetch_guild_text_channel(guild, cid):
            return json_response({"error": "Ticket-Panel-Kanal gehört nicht zu diesem Server."}, status=400)

    tickets_cfg = {
        "panel_channel_id": panel_channel_id,
        "panel_title": str(data.get("panel_title", existing.get("panel_title", "🎫 Support-Ticket eröffnen")) or "🎫 Support-Ticket eröffnen"),
        "panel_desc": str(
            data.get(
                "panel_desc",
                existing.get("panel_desc", "Klicke auf den Button unten, um ein privates Ticket mit dem Team zu öffnen."),
            )
            or "Klicke auf den Button unten, um ein privates Ticket mit dem Team zu öffnen."
        ),
        "panel_color": color_to_hex(data.get("panel_color", existing.get("panel_color", "#5865F2")), default="#5865F2"),
        "open_message": str(
            data.get(
                "open_message",
                existing.get("open_message", "Willkommen {user}! Ein Teammitglied wird sich gleich um dein Anliegen kümmern."),
            )
            or "Willkommen {user}! Ein Teammitglied wird sich gleich um dein Anliegen kümmern."
        ),
        "embed_color": color_to_hex(data.get("embed_color", existing.get("embed_color", "#23a55a")), default="#23A55A"),
    }

    if not await save_guild_section(guild.id, "tickets", tickets_cfg):
        return json_response({"error": "Fehler beim Speichern von config.json."}, status=500)

    print(f"💾 Ticket-Einstellungen für Server '{guild.name}' gespeichert.")
    return json_response({"success": True})


async def handle_save_reaction_roles(request):
    if request.method == "OPTIONS":
        return web.Response(headers=CORS_HEADERS)

    data, err = await parse_json_body(request)
    if err:
        return err

    guild, err = await resolve_authorized_guild(request, data)
    if err:
        return err

    reaction_roles = data.get("reaction_roles", [])
    if not isinstance(reaction_roles, list):
        return json_response({"error": "reaction_roles muss eine Liste sein."}, status=400)

    cleaned_rr = []
    for item in reaction_roles:
        if not isinstance(item, dict):
            continue
        msg_id = str(item.get("message_id", "")).strip()
        emoji = str(item.get("emoji", "")).strip()
        rid = parse_int(item.get("role_id"))
        if not msg_id or not emoji or not rid:
            continue
        role = guild.get_role(rid)
        if not role:
            return json_response({"error": f"Rolle {rid} gehört nicht zu Server '{guild.name}'."}, status=400)
        cleaned_rr.append(
            {
                "message_id": msg_id,
                "emoji": emoji,
                "role_id": str(rid),
                "role_name": item.get("role_name") or f"@ {role.name}",
            }
        )

    if not await save_guild_section(guild.id, "reaction_roles", cleaned_rr):
        return json_response({"error": "Fehler beim Speichern von config.json."}, status=500)

    print(f"💾 Reaktionsrollen für Server '{guild.name}' aktualisiert: {len(cleaned_rr)} Zuordnung(en)")
    return json_response({"success": True})


async def handle_save_automod(request):
    if request.method == "OPTIONS":
        return web.Response(headers=CORS_HEADERS)

    data, err = await parse_json_body(request)
    if err:
        return err

    guild, err = await resolve_authorized_guild(request, data)
    if err:
        return err

    raw_words = data.get("blocked_words", [])
    if not isinstance(raw_words, list):
        return json_response({"error": "blocked_words muss eine Liste sein."}, status=400)

    cleaned_words = [str(w).lower().strip() for w in raw_words if str(w).strip()]

    if not await save_guild_section(guild.id, "blocked_words", cleaned_words):
        return json_response({"error": "Fehler beim Speichern von config.json."}, status=500)

    print(f"🛡️ Auto-Mod Blacklist für Server '{guild.name}' aktualisiert: {len(cleaned_words)} Wörter")
    return json_response({"success": True})


# --- PANEL- & INTERAKTIONS-ROUTEN ---
async def handle_post_ticket_panel(request):
    if request.method == "OPTIONS":
        return web.Response(headers=CORS_HEADERS)

    data, err = await parse_json_body(request)
    if err:
        return err

    guild, err = await resolve_authorized_guild(request, data)
    if err:
        return err

    channel_id = parse_int(data.get("channel_id"))
    if not channel_id:
        return json_response({"error": "Ungültige oder fehlende channel_id."}, status=400)

    channel = await fetch_guild_text_channel(guild, channel_id)
    if not channel:
        return json_response({"error": "Kanal nicht gefunden oder gehört nicht zu diesem Server."}, status=404)

    title = str(data.get("title", "🎫 Support-Ticket eröffnen") or "🎫 Support-Ticket eröffnen").strip()
    desc = str(
        data.get("desc", "Klicke unten auf den Button, um ein Ticket mit dem Team zu öffnen.")
        or "Klicke unten auf den Button, um ein Ticket mit dem Team zu öffnen."
    ).strip()
    color = parse_color(data.get("color", 0x5865F2))

    existing = get_guild_config(guild.id).get("tickets", {})
    if not isinstance(existing, dict):
        existing = {}

    tickets_cfg = {
        "panel_channel_id": str(channel_id),
        "panel_title": title,
        "panel_desc": desc,
        "panel_color": color_to_hex(data.get("color", existing.get("panel_color", "#5865F2")), default="#5865F2"),
        "open_message": str(
            data.get(
                "open_message",
                existing.get("open_message", "Willkommen {user}! Ein Teammitglied wird sich gleich um dein Anliegen kümmern."),
            )
            or "Willkommen {user}! Ein Teammitglied wird sich gleich um dein Anliegen kümmern."
        ),
        "embed_color": color_to_hex(data.get("embed_color", existing.get("embed_color", "#23a55a")), default="#23A55A"),
    }

    if not await save_guild_section(guild.id, "tickets", tickets_cfg):
        return json_response({"error": "Ticket-Einstellungen konnten nicht in config.json gespeichert werden."}, status=500)

    try:
        embed = discord.Embed(title=title, description=desc, color=color)
        await channel.send(embed=embed, view=PersistentTicketButton())
        return json_response({"success": True})
    except discord.Forbidden:
        return json_response({"error": "Dem Bot fehlen Berechtigungen in diesem Kanal."}, status=403)
    except Exception as e:
        return json_response({"error": str(e)}, status=500)


async def handle_start_giveaway(request):
    if request.method == "OPTIONS":
        return web.Response(headers=CORS_HEADERS)

    data, err = await parse_json_body(request)
    if err:
        return err

    guild, err = await resolve_authorized_guild(request, data)
    if err:
        return err

    channel_id = parse_int(data.get("channel_id"))
    if not channel_id:
        return json_response({"error": "Ungültige oder fehlende channel_id."}, status=400)

    prize = str(data.get("prize", "Überraschung") or "Überraschung").strip()
    duration = parse_int(data.get("duration_minutes", 10))
    winners_count = parse_int(data.get("winners_count", 1))

    if not duration or duration < 1 or duration > 43200:
        return json_response({"error": "Dauer muss zwischen 1 und 43200 Minuten liegen."}, status=400)
    if not winners_count or winners_count < 1 or winners_count > 50:
        return json_response({"error": "Anzahl der Gewinner muss zwischen 1 und 50 liegen."}, status=400)

    try:
        channel = await fetch_guild_text_channel(guild, channel_id)
        if not channel:
            return json_response({"error": "Kanal nicht gefunden oder gehört nicht zu diesem Server."}, status=404)

        embed = discord.Embed(
            title=f"🎉 GEWINNSPIEL: {prize} 🎉",
            description=f"Reagiere mit 🎉, um teilzunehmen!\n\n**Dauer:** {duration} Minute(n)\n**Gewinner:** {winners_count}",
            color=0xFEE75C,
        )
        msg = await channel.send(embed=embed)
        await msg.add_reaction("🎉")

        async def end_giveaway():
            try:
                await asyncio.sleep(duration * 60)
                refreshed_msg = await channel.fetch_message(msg.id)
                reaction = discord.utils.get(refreshed_msg.reactions, emoji="🎉")
                if not reaction:
                    await channel.send(f"😢 Niemand hat am Gewinnspiel für **{prize}** teilgenommen.")
                    return

                users = [u async for u in reaction.users() if not u.bot]
                if not users:
                    await channel.send(f"😢 Niemand hat am Gewinnspiel für **{prize}** teilgenommen.")
                    return

                winners = random.sample(users, min(len(users), winners_count))
                winner_mentions = ", ".join([w.mention for w in winners])
                await channel.send(f"🎉 Herzlichen Glückwunsch {winner_mentions}! Du hast **{prize}** gewonnen! 🎁")
            except discord.NotFound:
                print(f"⚠️ Giveaway-Nachricht {msg.id} wurde vor Ablauf gelöscht.")
            except discord.Forbidden:
                print(f"❌ Fehlende Berechtigung beim Auswerten des Giveaways in Kanal {channel_id}.")
            except Exception as ex:
                print(f"❌ Fehler beim Beenden des Giveaways: {ex}")

        task = asyncio.create_task(end_giveaway())
        active_giveaway_tasks.add(task)
        task.add_done_callback(active_giveaway_tasks.discard)

        return json_response({"success": True})
    except discord.Forbidden:
        return json_response({"error": "Dem Bot fehlen Berechtigungen in diesem Kanal."}, status=403)
    except Exception as e:
        return json_response({"error": str(e)}, status=500)


async def start_api_server():
    global api_server_started, api_runner
    if api_server_started:
        return

    app = web.Application()

    # Öffentliche Bot-Info
    app.router.add_route("GET", "/api/bot-info", handle_bot_info)
    app.router.add_route("OPTIONS", "/api/bot-info", handle_bot_info)

    # Basis-Routen (per Discord OAuth pro Server geschützt)
    app.router.add_route("GET", "/api/guild/{guild_id}", handle_guild_data)
    app.router.add_route("OPTIONS", "/api/guild/{guild_id}", handle_guild_data)
    app.router.add_route("POST", "/api/send-message", handle_send_message)
    app.router.add_route("OPTIONS", "/api/send-message", handle_send_message)
    app.router.add_route("POST", "/api/send-poll", handle_send_poll)
    app.router.add_route("OPTIONS", "/api/send-poll", handle_send_poll)

    # Speicher-Routen (pro Server isoliert)
    app.router.add_route("POST", "/api/twitch/save", handle_save_twitch)
    app.router.add_route("OPTIONS", "/api/twitch/save", handle_save_twitch)
    app.router.add_route("POST", "/api/social-alerts/save", handle_save_social_alerts)
    app.router.add_route("OPTIONS", "/api/social-alerts/save", handle_save_social_alerts)
    app.router.add_route("POST", "/api/welcome/save", handle_save_welcome)
    app.router.add_route("OPTIONS", "/api/welcome/save", handle_save_welcome)
    app.router.add_route("POST", "/api/tickets/save", handle_save_tickets)
    app.router.add_route("OPTIONS", "/api/tickets/save", handle_save_tickets)
    app.router.add_route("POST", "/api/reaction-roles/save", handle_save_reaction_roles)
    app.router.add_route("OPTIONS", "/api/reaction-roles/save", handle_save_reaction_roles)
    app.router.add_route("POST", "/api/automod/save", handle_save_automod)
    app.router.add_route("OPTIONS", "/api/automod/save", handle_save_automod)

    # Panel- & Interaktions-Routen
    app.router.add_route("POST", "/api/tickets/post-panel", handle_post_ticket_panel)
    app.router.add_route("OPTIONS", "/api/tickets/post-panel", handle_post_ticket_panel)
    app.router.add_route("POST", "/api/giveaway/start", handle_start_giveaway)
    app.router.add_route("OPTIONS", "/api/giveaway/start", handle_start_giveaway)

    runner = web.AppRunner(app)
    await runner.setup()

    server_port = parse_int(os.environ.get("SERVER_PORT")) or 25184
    try:
        site = web.TCPSite(runner, "0.0.0.0", server_port)
        await site.start()
        api_runner = runner
        api_server_started = True
        print(f"🌐 Multi-Server Dashboard-API läuft auf Port {server_port} (geschützt per Discord OAuth)")
    except OSError as e:
        await runner.cleanup()
        print(f"❌ Dashboard-API konnte Port {server_port} nicht binden: {e}")


# --- BOT EVENTS (ALLE PRO SERVER ISOLIERT) ---
@bot.event
async def on_ready():
    print(f"🤖 Bot erfolgreich verbunden als: {bot.user} (ID: {bot.user.id}) | Aktiv auf {len(bot.guilds)} Server(n)")
    await migrate_legacy_config_if_needed()
    await start_api_server()
    if not check_twitch_live_status.is_running():
        check_twitch_live_status.start()
    if not check_social_alerts.is_running():
        check_social_alerts.start()


@bot.event
async def on_guild_join(guild):
    print(f"➕ Bot wurde zu neuem Server hinzugefügt: {guild.name} (ID: {guild.id})")


@bot.event
async def on_guild_remove(guild):
    print(f"➖ Bot wurde von Server entfernt: {guild.name} (ID: {guild.id})")
    music_players.pop(guild.id, None)


@bot.event
async def on_voice_state_update(member, before, after):
    guild = member.guild
    if not guild:
        return

    # Wenn der Bot selbst getrennt wurde -> Player sauber zurücksetzen
    if bot.user and member.id == bot.user.id:
        if before.channel and not after.channel:
            player = music_players.get(guild.id)
            if player:
                await player.stop_and_clear(guild, disconnect=False)
        return

    # Wenn der Bot alleine im Sprachkanal zurückbleibt -> automatisch verlassen
    vc = guild.voice_client
    if vc and vc.is_connected() and vc.channel:
        human_members = [m for m in vc.channel.members if not m.bot]
        if len(human_members) == 0:
            player = music_players.get(guild.id)
            if player:
                await player.stop_and_clear(guild, disconnect=True)
            else:
                try:
                    await vc.disconnect(force=False)
                except Exception:
                    pass


# Rückwärtskompatibilität für bereits vor dem Update geöffnete Tickets mit custom_id="close_<channel_id>"
@bot.event
async def on_interaction(interaction: discord.Interaction):
    if interaction.type == discord.InteractionType.component and isinstance(interaction.data, dict):
        custom_id = interaction.data.get("custom_id", "")
        if isinstance(custom_id, str) and custom_id.startswith("close_"):
            await close_ticket_channel(interaction)


# Auto-Moderation: Wortfilter pro Server
@bot.event
async def on_message(message):
    if message.author.bot or not message.guild:
        return

    g_cfg = get_guild_config(message.guild.id)
    blocked = g_cfg.get("blocked_words", [])
    msg_lower = message.content.lower()

    for word in blocked:
        if word and word in msg_lower:
            try:
                await message.delete()
                warn = await message.channel.send(
                    f"⚠️ {message.author.mention}, deine Nachricht enthielt ein unerlaubtes Wort und wurde entfernt."
                )
                await asyncio.sleep(4)
                try:
                    await warn.delete()
                except (discord.NotFound, discord.Forbidden):
                    pass
                return
            except discord.Forbidden:
                print(f"❌ Fehlende Berechtigung zum Löschen von Nachrichten auf Server '{message.guild.name}'!")
                break
            except discord.NotFound:
                return
            except Exception as e:
                print(f"❌ Fehler bei Auto-Mod auf Server '{message.guild.name}': {e}")
                break

    await bot.process_commands(message)


@bot.event
async def on_raw_reaction_add(payload: discord.RawReactionActionEvent):
    if bot.user and payload.user_id == bot.user.id:
        return
    if not payload.guild_id:
        return

    guild = bot.get_guild(payload.guild_id)
    if not guild:
        return

    member = payload.member or guild.get_member(payload.user_id)
    if not member:
        try:
            member = await guild.fetch_member(payload.user_id)
        except Exception:
            return
    if not member or member.bot:
        return

    g_cfg = get_guild_config(guild.id)
    incoming_emoji = str(payload.emoji).strip()

    for item in g_cfg.get("reaction_roles", []):
        if not isinstance(item, dict):
            continue
        stored_emoji = str(item.get("emoji", "")).strip()
        if str(payload.message_id) == str(item.get("message_id", "")):
            if incoming_emoji == stored_emoji or payload.emoji.name == stored_emoji:
                role_id_int = parse_int(item.get("role_id"))
                if not role_id_int:
                    continue
                role = guild.get_role(role_id_int)
                if role:
                    try:
                        await member.add_roles(role, reason="Reaktionsrolle vergeben")
                        print(f"✅ Rolle '{role.name}' an {member.name} auf Server '{guild.name}' vergeben.")
                    except discord.Forbidden:
                        print(f"❌ Berechtigungsfehler auf '{guild.name}': Bot-Rolle muss über '{role.name}' stehen!")
                    except Exception as e:
                        print(f"❌ Fehler bei Reaktionsrolle (add): {e}")


@bot.event
async def on_raw_reaction_remove(payload: discord.RawReactionActionEvent):
    if bot.user and payload.user_id == bot.user.id:
        return
    if not payload.guild_id:
        return

    guild = bot.get_guild(payload.guild_id)
    if not guild:
        return

    member = guild.get_member(payload.user_id)
    if not member:
        try:
            member = await guild.fetch_member(payload.user_id)
        except Exception:
            return
    if not member or member.bot:
        return

    g_cfg = get_guild_config(guild.id)
    incoming_emoji = str(payload.emoji).strip()

    for item in g_cfg.get("reaction_roles", []):
        if not isinstance(item, dict):
            continue
        stored_emoji = str(item.get("emoji", "")).strip()
        if str(payload.message_id) == str(item.get("message_id", "")):
            if incoming_emoji == stored_emoji or payload.emoji.name == stored_emoji:
                role_id_int = parse_int(item.get("role_id"))
                if not role_id_int:
                    continue
                role = guild.get_role(role_id_int)
                if role and role in member.roles:
                    try:
                        await member.remove_roles(role, reason="Reaktionsrolle entfernt")
                        print(f"🗑️ Rolle '{role.name}' von {member.name} auf Server '{guild.name}' entfernt.")
                    except discord.Forbidden:
                        print(f"❌ Berechtigungsfehler beim Entfernen von '{role.name}' auf '{guild.name}'.")
                    except Exception as e:
                        print(f"❌ Fehler bei Reaktionsrolle (remove): {e}")


@bot.event
async def on_member_join(member):
    g_cfg = get_guild_config(member.guild.id)
    w_cfg = g_cfg.get("welcome", {})
    if not isinstance(w_cfg, dict):
        return

    channel_id = w_cfg.get("channel_id")
    role_id = w_cfg.get("role_id")

    # 1. Automatische Begrüßungsrolle
    role_id_int = parse_int(role_id)
    if role_id_int:
        try:
            role = member.guild.get_role(role_id_int)
            if role:
                await member.add_roles(role, reason="Automatische Willkommensrolle")
                print(f"✅ Willkommensrolle '{role.name}' an {member.name} auf '{member.guild.name}' vergeben.")
        except discord.Forbidden:
            print(f"❌ Berechtigungsfehler: Konnte Willkommensrolle {role_id_int} auf '{member.guild.name}' nicht vergeben.")
        except Exception as e:
            print(f"⚠️ Konnte Willkommensrolle nicht vergeben: {e}")

    # 2. Begrüßungsnachricht posten
    channel_id_int = parse_int(channel_id)
    if not channel_id_int:
        return

    channel = member.guild.get_channel(channel_id_int)
    if not channel:
        return

    title = w_cfg.get("title", "Willkommen!")
    raw_msg = w_cfg.get("message", "Hey {user}, willkommen auf {server}!")
    msg = (
        raw_msg
        .replace("{user}", member.mention)
        .replace("{server}", member.guild.name)
        .replace("{count}", str(member.guild.member_count))
    )

    color_int = parse_color(w_cfg.get("color", "#5865F2"), default=0x5865F2)

    embed = discord.Embed(title=title, description=msg, color=color_int)
    if member.avatar:
        embed.set_thumbnail(url=member.avatar.url)

    try:
        await channel.send(embed=embed)
    except discord.Forbidden:
        print(f"❌ Fehlende Berechtigung zum Senden der Willkommensnachricht auf '{member.guild.name}'.")
    except Exception as e:
        print(f"❌ Fehler beim Senden der Willkommensnachricht: {e}")


# --- START & FEHLERPRÜFUNG ---
load_twitch_state()
load_social_state()
loaded = load_config()
if loaded is None:
    print(f"❌ FEHLER: '{CONFIG_FILE}' konnte nicht geladen werden. Bitte prüfe die JSON-Syntax.")
else:
    token = loaded.get("bot_token")
    if not token or token == "DEIN_BOT_TOKEN":
        print(f"❌ FEHLER: In '{CONFIG_FILE}' ist kein gültiger 'bot_token' eingetragen!")
    else:
        try:
            bot.run(token)
        except discord.errors.PrivilegedIntentsRequired:
            print("❌ FEHLER: Privileged Intents nicht aktiviert! Aktiviere im Discord Developer Portal unter Bot: Server Members Intent & Message Content Intent.")
        except discord.errors.LoginFailure:
            print("❌ FEHLER: Ungültiger Bot-Token. Erneuere den Token im Discord Developer Portal.")
        except Exception as e:
            print(f"❌ Kritischer Startfehler: {e}")
