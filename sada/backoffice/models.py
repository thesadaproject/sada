"""Modèles SQLAlchemy 2.0 (Core) de la base du back-office.

Les tables sont décrites ici, une seule source de vérité pour le schéma. Tout changement passe
par une migration Alembic (`schema/versions/`), générée depuis ce `metadata` :
`python -m sada.backoffice.migrations revision "message"`. Un test reconstruit la base par les
migrations et la compare à ces modèles : un changement oublié fait échouer la CI.

Toute table métier porte `mosque_id` : c'est la clé de cloisonnement (locataire).
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

metadata = sa.MetaData()


def _d(sql: str) -> sa.TextClause:
    """Valeur par défaut SQL littérale (ex. `_d("'khutba'")` -> `DEFAULT 'khutba'`)."""
    return sa.text(sql)


mosques = sa.Table(
    "mosques",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("slug", sa.Text, nullable=False, unique=True),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("timezone", sa.Text, nullable=False, server_default=_d("'Europe/Paris'")),
    sa.Column("mawaqit_url", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("orchestrator_url", sa.Text, nullable=False, server_default=_d("'http://127.0.0.1:8088'")),
    sa.Column("orchestrator_token", sa.Text, nullable=False, server_default=_d("''")),
    # Empreinte (sha256) du jeton que l'orchestrateur de la mosquée présente au back-office.
    sa.Column("agent_token_hash", sa.Text, nullable=False, server_default=_d("''")),
    # Last Mawaqit times (JSON) and when they were fetched: fallback if the site is down.
    # Empreinte de la clé de diffusion (OBS -> serveur de réception).
    sa.Column("publish_key_hash", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("mawaqit_cache", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("mawaqit_cached_at", sa.Float, nullable=False, server_default=_d("0")),
    sa.Column("state_dir", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("output_dir", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("publish_dir", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("default_imam_id", sa.Integer),
    sa.Column("auto_import", sa.Integer, nullable=False, server_default=_d("1")),
    sa.Column("created_at", sa.Text, nullable=False),
    # ajoutées après coup (voir migrations 3) : présentes dès la création d'une base neuve
    sa.Column("logo_path", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("onboarded_at", sa.Text, nullable=False, server_default=_d("''")),
    # couleurs de la mosquée dans les clips (migration 5), vides = charter actuelle
    sa.Column("brand_green", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("brand_gold", sa.Text, nullable=False, server_default=_d("''")),
    # habillage des vidéos (migration 8) : derniers réglages choisis, JSON ; vide = réglages par défaut
    sa.Column("habillage_defaults", sa.Text, nullable=False, server_default=_d("''")),
    # Show the live recitation position on paired Sada Screens (migration 7).
    sa.Column("recitation_screens", sa.Integer, nullable=False, server_default=_d("0")),
    # French translation alongside Arabic recitation subtitles in Sada Studio (migration 8).
    sa.Column("recitation_translation", sa.Text, nullable=False, server_default=_d("'ar_fr'")),
    # French captions of the khutba on paired screens, who recognises the speech ("local" | "gladia"), and whether the
    # remote provider also translates; `captions_automatic`: sentences are translated by the machine, not only sure texts
    # shown (migration 10).
    sa.Column("captions_screens", sa.Integer, nullable=False, server_default=_d("0")),
    sa.Column("captions_engine", sa.Text, nullable=False, server_default=_d("'local'")),
    sa.Column("captions_automatic", sa.Integer, nullable=False, server_default=_d("0")),
    sa.Column("captions_remote_translation", sa.Integer, nullable=False, server_default=_d("0")),
)

# Sessions of the remote captions still to be deleted at the provider (it keeps their sound until then). No address nor
# text: only the number the provider gave. The row goes once the provider has deleted it (migration 10).
captions_sessions = sa.Table(
    "captions_sessions",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("opened_at", sa.Float, nullable=False),
    sa.Column("ended_at", sa.Float),
)

users = sa.Table(
    "users",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column(
        "username", sa.Text(collation="NOCASE").with_variant(sa.Text(), "postgresql"), nullable=False, unique=True
    ),
    sa.Column("display_name", sa.Text, nullable=False),
    sa.Column("password_hash", sa.Text, nullable=False),
    sa.Column("role", sa.Text, sa.CheckConstraint("role IN ('admin', 'responsable', 'imam')"), nullable=False),
    sa.Column("active", sa.Integer, nullable=False, server_default=_d("1")),
    sa.Column("created_at", sa.Text, nullable=False),
    sa.Column("last_login_at", sa.Text),
    # Permissions choisies à la main (liste JSON) ; vide : celles du rôle.
    sa.Column("permissions", sa.Text, nullable=False, server_default=_d("''")),
    # Compte créé ou mot de passe fixé par un admin : la personne doit choisir le sien avant tout.
    sa.Column("must_change_password", sa.Integer, nullable=False, server_default=_d("0")),
    # Administrateur de la plateforme : règle ce qui est commun à toutes les mosquées (modèle,
    # transcription). Jamais attribué par un formulaire, seulement en ligne de commande.
    sa.Column("platform_admin", sa.Integer, nullable=False, server_default=_d("0")),
    # Address for the studio checks (empty: none) and the account's own unsubscription from them.
    sa.Column("email", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("studio_mail_optout", sa.Integer, nullable=False, server_default=_d("0")),
)

auth_sessions = sa.Table(
    "auth_sessions",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("token_hash", sa.Text, nullable=False, unique=True),
    sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    sa.Column("csrf", sa.Text, nullable=False),
    sa.Column("created_at", sa.REAL, nullable=False),
    sa.Column("expires_at", sa.REAL, nullable=False),
    sa.Column("last_seen_at", sa.REAL, nullable=False),
    sa.Column("ip", sa.Text),
    sa.Column("user_agent", sa.Text),
    sa.Column("flash", sa.Text),
    # Mosque the session is opened on (NULL until chosen) and whether the operator entered it as
    # support (every write is then audited).
    sa.Column("mosque_id", sa.Integer),
    sa.Column("support", sa.Integer, nullable=False, server_default=_d("0")),
)

# Extra mosques a person belongs to, besides the home one (users.mosque_id).
memberships = sa.Table(
    "memberships",
    metadata,
    sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id", ondelete="CASCADE"), primary_key=True),
)

khutbas = sa.Table(
    "khutbas",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("run_id", sa.Text, nullable=False),
    sa.Column("session_index", sa.Integer, nullable=False),
    sa.Column("label", sa.Text, nullable=False),
    sa.Column("planned", sa.Text),
    sa.Column("date", sa.Text),
    sa.Column("start_clock", sa.Text),
    sa.Column("end_clock", sa.Text),
    sa.Column("duration_s", sa.REAL),
    sa.Column("imam_id", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("speaker", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("theme", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("output_dir", sa.Text, nullable=False),
    sa.Column("recording", sa.Text),
    sa.Column("start_pos", sa.REAL),
    sa.Column("end_pos", sa.REAL),
    sa.Column("video_path", sa.Text),
    sa.Column("verses_count", sa.Integer, nullable=False, server_default=_d("0")),
    # ajoutées après coup (voir migration 2)
    sa.Column("kind", sa.Text, nullable=False, server_default=_d("'khutba'")),
    sa.Column("title", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("series", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("session_no", sa.Integer),
    # tarawih: {"reciters": [...], "segments": [{"name", "start", "end"}]} (offsets in s)
    sa.Column("chapters", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("imported_at", sa.Text, nullable=False),
    sa.UniqueConstraint("mosque_id", "run_id", "session_index"),
)

clips = sa.Table(
    "clips",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("khutba_id", sa.Integer, sa.ForeignKey("khutbas.id"), nullable=False),
    sa.Column("idx", sa.Integer, nullable=False),
    sa.Column("kind", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("why", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("start", sa.REAL, nullable=False),
    sa.Column("end", sa.REAL, nullable=False),
    sa.Column("file_path", sa.Text, nullable=False),
    sa.Column("video_source", sa.Text),
    sa.Column("source_offset", sa.REAL),
    sa.Column("crop", sa.Text),
    sa.Column(
        "status",
        sa.Text,
        sa.CheckConstraint("status IN ('a_valider', 'valide', 'rejete', 'publie')"),
        nullable=False,
        server_default=_d("'a_valider'"),
    ),
    sa.Column("version", sa.Integer, nullable=False, server_default=_d("1")),
    sa.Column("needs_regen", sa.Integer, nullable=False, server_default=_d("0")),
    sa.Column("regen_state", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("regen_error", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("decided_by", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("decided_at", sa.Text),
    sa.Column("reject_reason", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("created_at", sa.Text, nullable=False),
    sa.Column("updated_at", sa.Text, nullable=False),
    # ajoutées après coup (voir migration 7) : clip créé à la main, bornes choisies par un humain
    sa.Column(
        "origin", sa.Text, sa.CheckConstraint("origin IN ('ia', 'manuel')"), nullable=False, server_default=_d("'ia'")
    ),
    sa.Column("title", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("bounds_by", sa.Integer, sa.ForeignKey("users.id")),
    sa.UniqueConstraint("khutba_id", "idx"),
)

corrections = sa.Table(
    "corrections",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("khutba_id", sa.Integer, sa.ForeignKey("khutbas.id"), nullable=False),
    sa.Column("seg_index", sa.Integer, nullable=False),
    sa.Column("field", sa.Text, sa.CheckConstraint("field IN ('text', 'fr')"), nullable=False),
    sa.Column("original", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("value", sa.Text, nullable=False),
    sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("created_at", sa.Text, nullable=False),
    sa.UniqueConstraint("khutba_id", "seg_index", "field"),
)

# Sous-titres ajoutés à la main à un instant précis (passage que la transcription a sauté, souvent de
# l'arabe) : appliqués en mémoire comme les corrections, les fichiers du pipeline restent intacts.
added_subtitles = sa.Table(
    "added_subtitles",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("khutba_id", sa.Integer, sa.ForeignKey("khutbas.id"), nullable=False),
    sa.Column("start", sa.Float, nullable=False),
    sa.Column("end", sa.Float, nullable=False),
    sa.Column("text", sa.Text, nullable=False),
    sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("created_at", sa.Text, nullable=False),
)

# Vidéo « habillée » d'une session (migration 8) : une par session, refaite à chaque nouveau rendu.
habillages = sa.Table(
    "habillages",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("khutba_id", sa.Integer, sa.ForeignKey("khutbas.id"), nullable=False, unique=True),
    sa.Column("options", sa.Text, nullable=False, server_default=_d("'{}'")),
    sa.Column(
        "status",
        sa.Text,
        sa.CheckConstraint("status IN ('', 'en_cours', 'pret', 'echec')"),
        nullable=False,
        server_default=_d("''"),
    ),
    sa.Column("progress", sa.Float, nullable=False, server_default=_d("0")),
    sa.Column("error", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("file_path", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("duration_s", sa.Float),
    sa.Column("preview_at", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("started_at", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("finished_at", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("updated_at", sa.Text, nullable=False),
)

# Post-live processing of one session (transcription, clips, import): one row per (mosque, run, session).
# Same status vocabulary as every other job (`jobs.JobStatus`).
processing = sa.Table(
    "processing",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("run_id", sa.Text, nullable=False),
    sa.Column("session_index", sa.Integer, nullable=False),
    sa.Column(
        "status",
        sa.Text,
        sa.CheckConstraint("status IN ('attente', 'en_cours', 'termine', 'echec')"),
        nullable=False,
        server_default=_d("'attente'"),
    ),
    sa.Column("error", sa.Text),
    sa.Column("started_at", sa.Text),
    sa.Column("finished_at", sa.Text),
    sa.Column("step", sa.Text),
    sa.Column("step_at", sa.Text),
    sa.UniqueConstraint("mosque_id", "run_id", "session_index"),
)

# Background translation of a session's subtitle tracks: same status vocabulary as the habillage and the clips.
translation_jobs = sa.Table(
    "translation_jobs",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("khutba_id", sa.Integer, sa.ForeignKey("khutbas.id"), nullable=False, unique=True),
    sa.Column(
        "status",
        sa.Text,
        sa.CheckConstraint("status IN ('', 'en_cours', 'pret', 'echec')"),
        nullable=False,
        server_default=_d("''"),
    ),
    sa.Column("progress", sa.Float, nullable=False, server_default=_d("0")),
    sa.Column("error", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("started_at", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("finished_at", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("updated_at", sa.Text, nullable=False),
)

connectors = sa.Table(
    "connectors",
    metadata,
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False, primary_key=True),
    sa.Column("key", sa.Text, nullable=False, primary_key=True),
    sa.Column("enabled", sa.Integer, nullable=False, server_default=_d("0")),
    sa.Column("settings", sa.Text, nullable=False, server_default=_d("'{}'")),
)

notifications = sa.Table(
    "notifications",
    metadata,
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), primary_key=True),
    sa.Column(
        "mode",
        sa.Text,
        sa.CheckConstraint("mode IN ('', 'webhook', 'telegram')"),
        nullable=False,
        server_default=_d("''"),
    ),
    sa.Column("webhook", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("telegram_token", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("telegram_chat", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("updated_at", sa.Text),
)

live_targets = sa.Table(
    "live_targets",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("label", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("url", sa.Text, nullable=False),
    sa.Column("enabled", sa.Integer, nullable=False, server_default=_d("1")),
    sa.Column("created_at", sa.Text, nullable=False),
    sa.Column("updated_at", sa.Text),
)

# Programme of each mosque (dars, conferences, hand-entered khutbas): one row per event, the
# entry kept as JSON so the engine (`sada.events`) stays the only judge of its validity.
events = sa.Table(
    "events",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("uid", sa.Text, nullable=False),
    sa.Column("data", sa.Text, nullable=False),
    sa.Column("position", sa.Integer, nullable=False, server_default=_d("0")),
    sa.UniqueConstraint("mosque_id", "uid"),
)

# One occurrence of a programme entry (a recurring dars is not stored day by day): only the ones that left the
# ordinary course get a row. `missing` = time passed with no live nor video (a replay to import); `skipped` = marked
# as not held; `imported` = a video was attached (`run_id`). No row = nothing to say about that day.
event_occurrences = sa.Table(
    "event_occurrences",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("event_uid", sa.Text, nullable=False),
    sa.Column("day", sa.Text, nullable=False),
    sa.Column(
        "status",
        sa.Text,
        sa.CheckConstraint("status IN ('missing', 'skipped', 'imported')"),
        nullable=False,
        server_default=_d("'missing'"),
    ),
    sa.Column("run_id", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("created_at", sa.Text, nullable=False),
    sa.Column("updated_at", sa.Text, nullable=False),
    sa.UniqueConstraint("mosque_id", "event_uid", "day"),
)

live_input = sa.Table(
    "live_input",
    metadata,
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), primary_key=True),
    sa.Column(
        "mode", sa.Text, sa.CheckConstraint("mode IN ('camera', 'push')"), nullable=False, server_default=_d("'camera'")
    ),
    sa.Column("url", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("updated_at", sa.Text),
)

storage = sa.Table(
    "storage",
    metadata,
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), primary_key=True),
    sa.Column("endpoint", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("region", sa.Text, nullable=False, server_default=_d("'auto'")),
    sa.Column("bucket", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("access_key", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("secret_key", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("prefix", sa.Text, nullable=False, server_default=_d("'rediffusions/'")),
    sa.Column("enabled", sa.Integer, nullable=False, server_default=_d("0")),
    sa.Column("updated_at", sa.Text),
)

# Tarawih of a mosque: one row, read by the engine only between the two dates (Ramadan).
tarawih = sa.Table(
    "tarawih",
    metadata,
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), primary_key=True),
    sa.Column(
        "mode",
        sa.Text,
        sa.CheckConstraint("mode IN ('off', 'audio', 'video')"),
        nullable=False,
        server_default=_d("'audio'"),
    ),
    sa.Column("start_date", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("end_date", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("offset_min", sa.Integer, nullable=False, server_default=_d("20")),
    # safety cap only: a night ends on a long silence with nobody at the front
    sa.Column("max_min", sa.Integer, nullable=False, server_default=_d("180")),
    # broadcast the time right after isha (announcements, appeals for donations)
    sa.Column("after_isha", sa.Integer, nullable=False, server_default=_d("0")),
    sa.Column("isha_min", sa.Integer, nullable=False, server_default=_d("10")),
    sa.Column("silence_end_min", sa.Integer, nullable=False, server_default=_d("6")),
    # ordered roster of reciters (JSON list) and per-night overrides (JSON {"YYYY-MM-DD": [names]})
    sa.Column("reciters", sa.Text, nullable=False, server_default=_d("'[]'")),
    sa.Column("nights", sa.Text, nullable=False, server_default=_d("'{}'")),
    # who confirmed filming the prayer, and when (video mode only)
    sa.Column("video_confirmed_by", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("video_confirmed_at", sa.Text),
    sa.Column("updated_at", sa.Text),
)

# Where a mosque's prayer times come from (migration 21): Mawaqit (read live, never copied or
# published by Sada), calculated from the mosque's coordinates, or typed by the mosque. One row per
# mosque; no row = Mawaqit when an address is set, else nothing chosen yet.
prayer_settings = sa.Table(
    "prayer_settings",
    metadata,
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), primary_key=True),
    sa.Column(
        "source",
        sa.Text,
        sa.CheckConstraint("source IN ('mawaqit', 'computed', 'manual')"),
        nullable=False,
        server_default=_d("'mawaqit'"),
    ),
    # Calculation settings (JSON, see `sada.prayer_calc.params_from`) and the iqama delays after the adhan.
    sa.Column("calc", sa.Text, nullable=False, server_default=_d("'{}'")),
    # Whether the read-only public endpoint answers for this mosque (never for a Mawaqit one).
    sa.Column("public", sa.Integer, nullable=False, server_default=_d("1")),
    # Jumu'a times ("HH:MM", at most three), JSON list: weekly, so not part of the daily rows.
    sa.Column("jumua", sa.Text, nullable=False, server_default=_d("'[]'")),
    sa.Column("updated_at", sa.Text),
    # Identity on the public pages (migration 24): two accent colours ('#rrggbb', '' = Sada's own) and
    # whether the mosque's logo (mosques.logo_path) is shown on them.
    sa.Column("accent", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("accent2", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("show_logo", sa.Integer, nullable=False, server_default=_d("0")),
)

# Prayer times a mosque entered itself: one row per mosque and day, "HH:MM" or '' (not set). They are the
# whole timetable of a manual mosque, and per-day corrections over the calculation of a computed one.
prayer_times = sa.Table(
    "prayer_times",
    metadata,
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), primary_key=True),
    sa.Column("day", sa.Text, primary_key=True),  # YYYY-MM-DD, the mosque's local date
    sa.Column("fajr", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("sunrise", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("dhuhr", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("asr", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("maghrib", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("isha", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("fajr_iqama", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("dhuhr_iqama", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("asr_iqama", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("maghrib_iqama", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("isha_iqama", sa.Text, nullable=False, server_default=_d("''")),
)

screen_texts = sa.Table(
    "screen_texts",
    metadata,
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False, primary_key=True),
    sa.Column("screen", sa.Text, nullable=False, primary_key=True),
    sa.Column("slot", sa.Text, nullable=False, primary_key=True),
    sa.Column("text", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("updated_at", sa.Text),
)

publications = sa.Table(
    "publications",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("clip_id", sa.Integer, sa.ForeignKey("clips.id"), nullable=False),
    sa.Column("clip_version", sa.Integer, nullable=False),
    sa.Column("connector", sa.Text, nullable=False),
    sa.Column("status", sa.Text, sa.CheckConstraint("status IN ('publie', 'refuse', 'erreur')"), nullable=False),
    sa.Column("location", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("caption", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("message", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("created_at", sa.Text, nullable=False),
)

audit = sa.Table(
    "audit",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id")),
    sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("action", sa.Text, nullable=False),
    sa.Column("object_type", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("object_id", sa.Integer),
    sa.Column("details", sa.Text, nullable=False, server_default=_d("'{}'")),
    sa.Column("ip", sa.Text),
    sa.Column("created_at", sa.Text, nullable=False),
)

# Search index (migration 18): one row per transcript segment and per translation of it, in its own
# language. Filled at import from the pipeline output; `search.py` reads and writes it.
# `norm` is the normalised text (Arabic folded, lower case) the full-text index is built on;
# `tsv` is its PostgreSQL tsvector (NULL on SQLite, where an FTS5 table mirrors `norm`);
# `embedding` is the float32 vector of the semantic search, filled after the live by `traitement`.
transcript_segments = sa.Table(
    "transcript_segments",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("sermon_id", sa.Integer, sa.ForeignKey("khutbas.id", ondelete="CASCADE"), nullable=False),
    sa.Column("seg_index", sa.Integer, nullable=False),
    sa.Column("source", sa.Text, nullable=False, server_default=_d("'transcript'")),
    sa.Column("start", sa.Float, nullable=False),
    sa.Column("end", sa.Float, nullable=False),
    sa.Column("lang", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("text", sa.Text, nullable=False),
    sa.Column("norm", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("tsv", sa.Text().with_variant(postgresql.TSVECTOR(), "postgresql")),
    sa.Column("embedding", sa.LargeBinary),
)

# Quran verses recited or quoted in a session, language independent (verse search).
verse_citations = sa.Table(
    "verse_citations",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("sermon_id", sa.Integer, sa.ForeignKey("khutbas.id", ondelete="CASCADE"), nullable=False),
    sa.Column("surah", sa.Integer, nullable=False),
    sa.Column("ayah", sa.Integer, nullable=False),
    sa.Column("t", sa.Float, nullable=False),
)

# Full-text side of the search index, specific to each engine. SQLite: an FTS5 table mirroring `norm`
# (kept in step by triggers). PostgreSQL: a GIN index on `tsv`, the `unaccent` extension and, when
# the server ships pgvector, a `segment_vectors` table with an HNSW index. An extension the database
# user may not create is skipped: the search falls back (accents folded in Python, brute-force cosine).
_SQLITE_SEARCH_DDL = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS transcript_segments_fts USING fts5(norm, content='transcript_segments',"
    " content_rowid='id', tokenize='unicode61 remove_diacritics 2')",
    "CREATE TRIGGER IF NOT EXISTS transcript_segments_ai AFTER INSERT ON transcript_segments BEGIN"
    " INSERT INTO transcript_segments_fts(rowid, norm) VALUES (new.id, new.norm); END",
    "CREATE TRIGGER IF NOT EXISTS transcript_segments_ad AFTER DELETE ON transcript_segments BEGIN"
    " INSERT INTO transcript_segments_fts(transcript_segments_fts, rowid, norm) VALUES ('delete', old.id, old.norm);"
    " END",
    "CREATE TRIGGER IF NOT EXISTS transcript_segments_au AFTER UPDATE OF norm ON transcript_segments BEGIN"
    " INSERT INTO transcript_segments_fts(transcript_segments_fts, rowid, norm) VALUES ('delete', old.id, old.norm);"
    " INSERT INTO transcript_segments_fts(rowid, norm) VALUES (new.id, new.norm); END",
)
EMBEDDING_DIM = 384


def pg_extension(conn, name: str, create: bool = False) -> str | None:
    """Schema of the PostgreSQL extension `name`, created in `public` if allowed; None if absent."""
    ext = sa.table("pg_extension", sa.column("extname"), sa.column("extnamespace"), schema="pg_catalog")
    ns = sa.table("pg_namespace", sa.column("oid"), sa.column("nspname"), schema="pg_catalog")
    q = sa.select(ns.c.nspname).select_from(ext.join(ns, ns.c.oid == ext.c.extnamespace)).where(ext.c.extname == name)
    schema = conn.execute(q).scalar()
    if schema or not create:
        return schema
    try:
        with conn.begin_nested():
            conn.execute(sa.text(f"CREATE EXTENSION IF NOT EXISTS {name} SCHEMA public"))
    except sa.exc.DBAPIError:
        return None  # not shipped by the server, or the database user may not create it
    return conn.execute(q).scalar()


def create_vector_table(conn) -> bool:
    """`segment_vectors` (pgvector + HNSW), when the extension exists. True if the table is usable."""
    schema = pg_extension(conn, "vector", create=True)
    if not schema:
        return False
    conn.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS segment_vectors (segment_id INTEGER PRIMARY KEY"
            f' REFERENCES transcript_segments(id) ON DELETE CASCADE, embedding "{schema}".vector({EMBEDDING_DIM}))'
        )
    )
    conn.execute(
        sa.text(
            "CREATE INDEX IF NOT EXISTS segment_vectors_hnsw ON segment_vectors"
            f' USING hnsw (embedding "{schema}".vector_cosine_ops)'
        )
    )
    return True


def create_search_extras(conn) -> None:
    """Full-text and vector side of the search index, outside the tables (idempotent): FTS5 table and its
    triggers on SQLite; GIN index, `unaccent` and `segment_vectors` on PostgreSQL."""
    if conn.dialect.name == "sqlite":
        for ddl in _SQLITE_SEARCH_DDL:
            conn.exec_driver_sql(ddl)
    elif conn.dialect.name == "postgresql":
        conn.execute(
            sa.text("CREATE INDEX IF NOT EXISTS transcript_segments_tsv ON transcript_segments USING gin (tsv)")
        )
        pg_extension(conn, "unaccent", create=True)
        create_vector_table(conn)


@sa.event.listens_for(transcript_segments, "after_create")
def _search_extras(target, conn, **kw) -> None:
    create_search_extras(conn)


# --- Studio devices (migration 22): the PC of a mosque that streams on its own ----------------------
# A device belongs to one mosque for good. Its secret is kept as a hash only; a revoked one stays as a
# row (history, audit) but opens nothing.
devices = sa.Table(
    "devices",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("secret_hash", sa.Text, nullable=False, server_default=_d("''")),
    # key rotation: the previous secret keeps working until the device uses the new one (or its grace ends)
    sa.Column("prev_secret_hash", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("prev_valid_until", sa.Float, nullable=False, server_default=_d("0")),
    sa.Column("rotate_requested", sa.Integer, nullable=False, server_default=_d("0")),
    sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("created_at", sa.Text, nullable=False),
    sa.Column("last_seen_at", sa.Float),
    sa.Column("last_ip", sa.Text),
    sa.Column("app_version", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("last_state", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("camera_ok", sa.Integer),
    sa.Column("mic_ok", sa.Integer),
    sa.Column("bitrate_kbps", sa.Integer),
    # checks of the PC reported by the heartbeat (JSON: auto_login, update_hours, sleep_disabled)
    sa.Column("health", sa.Text, nullable=False, server_default=_d("''")),
    # told to stay quiet (an administrator took the stream over): no live order until then
    sa.Column("held_until", sa.Float, nullable=False, server_default=_d("0")),
    sa.Column("revoked_at", sa.Text),
    sa.Column("revoked_by", sa.Integer, sa.ForeignKey("users.id")),
)

# Pairing in the television way (RFC 8628 in spirit): pending -> approved -> claimed, or expired.
device_pairings = sa.Table(
    "device_pairings",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("device_code_hash", sa.Text, nullable=False, unique=True),
    sa.Column("user_code_hash", sa.Text, nullable=False),
    sa.Column(
        "status",
        sa.Text,
        sa.CheckConstraint("status IN ('pending', 'approved', 'claimed')"),
        nullable=False,
        server_default=_d("'pending'"),
    ),
    sa.Column("created_at", sa.Float, nullable=False),
    sa.Column("expires_at", sa.Float, nullable=False),
    sa.Column("ip", sa.Text),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id")),
    sa.Column("device_id", sa.Integer, sa.ForeignKey("devices.id")),
    sa.Column("approved_by", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("approved_at", sa.Float),
    sa.Column("claimed_at", sa.Float),
    sa.Column("suggested_name", sa.Text, nullable=False, server_default=_d("''")),
)

# Sada Screen: read-only receivers (a TV in the women's room, the overflow hall). Kept apart from `devices`, so a
# screen can never be mistaken for a studio anywhere a device is looked up (credential `sscr_` vs `sdev_`).
screen_devices = sa.Table(
    "screen_devices",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("secret_hash", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("created_at", sa.Text, nullable=False),
    sa.Column("last_seen_at", sa.Float),
    sa.Column("last_ip", sa.Text),
    sa.Column("user_agent", sa.Text),
    # sound off by default: a screen in a room that already has the mosque's loudspeakers would echo
    sa.Column("audio", sa.Integer, nullable=False, server_default=_d("0")),
    sa.Column(
        "idle",
        sa.Text,
        sa.CheckConstraint("idle IN ('prayer_times', 'black')"),
        nullable=False,
        server_default=_d("'prayer_times'"),
    ),
    # grows at every change made from the console: the screen sees it at its next poll
    sa.Column("rev", sa.Integer, nullable=False, server_default=_d("1")),
    # WHEP sessions the screen opened on the relay (JSON list of [session, opened_at]), closed on revocation
    sa.Column("whep_sessions", sa.Text, nullable=False, server_default=_d("'[]'")),
    # last read of the programme (WHEP offer or HLS file): the console's "watching"
    sa.Column("watched_at", sa.Float),
    sa.Column("revoked_at", sa.Text),
    sa.Column("revoked_by", sa.Integer, sa.ForeignKey("users.id")),
)

# Pairing of a screen: same state machine as `device_pairings` (pending -> approved -> claimed, or expired), plus
# `rejected` (refused from a Sada Studio of the mosque, see `studio/screens/pending`).
screen_pairings = sa.Table(
    "screen_pairings",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("device_code_hash", sa.Text, nullable=False, unique=True),
    sa.Column("user_code_hash", sa.Text, nullable=False),
    sa.Column(
        "status",
        sa.Text,
        sa.CheckConstraint("status IN ('pending', 'approved', 'claimed', 'rejected')"),
        nullable=False,
        server_default=_d("'pending'"),
    ),
    sa.Column("created_at", sa.Float, nullable=False),
    sa.Column("expires_at", sa.Float, nullable=False),
    sa.Column("ip", sa.Text),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id")),
    sa.Column("device_id", sa.Integer, sa.ForeignKey("screen_devices.id")),
    sa.Column("approved_by", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("approved_at", sa.Float),
    sa.Column("claimed_at", sa.Float),
    sa.Column("suggested_name", sa.Text, nullable=False, server_default=_d("''")),
    # slug the receiver was told about (found the mosque's Sada Studio on its network): the studio of that mosque,
    # calling from the same public address, may approve it in one click
    sa.Column("mosque_hint", sa.Text, nullable=False, server_default=_d("''")),
    # the short code in clear while pending, for that studio to show it (the operator checks it matches the TV)
    sa.Column("user_code", sa.Text, nullable=False, server_default=_d("''")),
)

# Studio settings of a mosque (defaults apply while no row exists).
studio_settings = sa.Table(
    "studio_settings",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False, unique=True),
    sa.Column("start_margin_s", sa.Integer, nullable=False, server_default=_d("120")),
    sa.Column("offline_alert_min", sa.Integer, nullable=False, server_default=_d("10")),
    sa.Column("khutba_min", sa.Integer, nullable=False, server_default=_d("60")),
    sa.Column("dars_min", sa.Integer, nullable=False, server_default=_d("90")),
    sa.Column("preflight_min", sa.Integer, nullable=False, server_default=_d("30")),
)

# Broadcast quality of a mosque (resolution, video bit rate, frame rate); 720p defaults while no row exists.
stream_quality = sa.Table(
    "stream_quality",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False, unique=True),
    sa.Column("height", sa.Integer, nullable=False, server_default=_d("720")),
    sa.Column("video_kbps", sa.Integer, nullable=False, server_default=_d("0")),  # 0 = default of the resolution
    sa.Column("fps", sa.Integer, nullable=False, server_default=_d("0")),  # 0 or below 30 (saved before the floor): 30
)

# Lives started or stopped by hand from a device (origin `manual`), and scheduled slots stopped by hand
# (origin `slot_stop`, `slot_key` names the occurrence): the server's memory of what the order must not repeat.
studio_runs = sa.Table(
    "studio_runs",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("device_id", sa.Integer, sa.ForeignKey("devices.id")),
    sa.Column("origin", sa.Text, sa.CheckConstraint("origin IN ('manual', 'slot_stop', 'announce')"), nullable=False),
    sa.Column("kind", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("title", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("slot_key", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("started_at", sa.Float, nullable=False),
    sa.Column("ended_at", sa.Float),
)

# Who holds the mosque's stream right now (device, OBS key or control room): the exclusivity memory.
studio_claims = sa.Table(
    "studio_claims",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False, unique=True),
    sa.Column("source", sa.Text, sa.CheckConstraint("source IN ('device', 'obs', 'regie')"), nullable=False),
    sa.Column("device_id", sa.Integer, sa.ForeignKey("devices.id")),
    sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("label", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("since", sa.Float, nullable=False),
)

# Setup mode of a studio device: the mosque's orchestrator is wanted awake (and composing a rehearsal programme)
# until `until`, renewed by the application. What a platform scaler reads to wake the orchestrator, and what
# lets it go back to sleep: no row, or a row in the past, means nobody needs it.
setup_leases = sa.Table(
    "setup_leases",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False, unique=True),
    sa.Column("device_id", sa.Integer, sa.ForeignKey("devices.id")),
    sa.Column("since", sa.Float, nullable=False),
    sa.Column("until", sa.Float, nullable=False),
)

# The web control room asks the Sada Studio for its picture, outside any live: one row per mosque, renewed
# every few seconds while somebody watches. Nothing is broadcast: the device publishes to a relay path no
# orchestrator reads (see studio_preview.py). `watched_until`: the control room is open (the devices then
# send their heartbeat more often, so a request is seen within seconds).
preview_requests = sa.Table(
    "preview_requests",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False, unique=True),
    sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id")),
    sa.Column("since", sa.Float, nullable=False, server_default="0"),
    sa.Column("until", sa.Float, nullable=False, server_default="0"),
    sa.Column("watched_until", sa.Float, nullable=False, server_default="0"),
)

# What the Tarawih settings gained after the first schema: an optional maximum length chosen by the mosque (NULL: no
# limit, the night ends on its natural conditions), and a qiyam / tahajjud at a fixed hour on its own period of nights
# (empty: the tarawih's). Kept apart from `tarawih`, whose `max_min` (default 180) is no longer read.
tarawih_options = sa.Table(
    "tarawih_options",
    metadata,
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), primary_key=True),
    sa.Column("cap_min", sa.Integer),
    sa.Column("qiyam_time", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("qiyam_start", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("qiyam_end", sa.Text, nullable=False, server_default=_d("''")),
)

# Problems of the studio, as the server sees them from the heartbeat: one row per incident, open until
# the cause is gone. `open_key` (unique while open, NULL once resolved) keeps a problem from being
# opened twice, even by two replicas; the mail columns drive the anti-spam (one mail per incident,
# limited reminders, one "resolved" mail).
studio_incidents = sa.Table(
    "studio_incidents",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("mosque_id", sa.Integer, sa.ForeignKey("mosques.id"), nullable=False),
    sa.Column("device_id", sa.Integer, sa.ForeignKey("devices.id")),
    sa.Column("kind", sa.Text, nullable=False),
    sa.Column("slot_key", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("open_key", sa.Text, unique=True),
    sa.Column("detail", sa.Text, nullable=False, server_default=_d("''")),
    sa.Column("opened_at", sa.Float, nullable=False),
    sa.Column("resolved_at", sa.Float),
    sa.Column("mailed_at", sa.Float),
    sa.Column("mail_count", sa.Integer, nullable=False, server_default=_d("0")),
    sa.Column("resolved_mailed", sa.Integer, nullable=False, server_default=_d("0")),
)
sa.Index("studio_incidents_mosque", studio_incidents.c.mosque_id, studio_incidents.c.resolved_at)
sa.Index("devices_mosque", devices.c.mosque_id)
sa.Index("studio_runs_mosque", studio_runs.c.mosque_id, studio_runs.c.started_at)


sa.Index("audit_mosque", audit.c.mosque_id, audit.c.id)
sa.Index("clips_mosque", clips.c.mosque_id, clips.c.status)
sa.Index("khutbas_mosque", khutbas.c.mosque_id, khutbas.c.date)
sa.Index("live_targets_mosque", live_targets.c.mosque_id)
sa.Index("transcript_segments_sermon", transcript_segments.c.sermon_id, transcript_segments.c.seg_index)
sa.Index("transcript_segments_mosque", transcript_segments.c.mosque_id)
sa.Index("verse_citations_ref", verse_citations.c.mosque_id, verse_citations.c.surah, verse_citations.c.ayah)
sa.Index("verse_citations_sermon", verse_citations.c.sermon_id)

# tables métier, dans l'ordre de création (dépendances : FK)
TABLES = (
    mosques,
    users,
    auth_sessions,
    memberships,
    khutbas,
    clips,
    corrections,
    added_subtitles,
    habillages,
    connectors,
    notifications,
    live_targets,
    live_input,
    storage,
    screen_texts,
    publications,
    audit,
    transcript_segments,
    verse_citations,
    devices,
    device_pairings,
    screen_devices,
    screen_pairings,
    studio_settings,
    stream_quality,
    studio_runs,
    studio_claims,
    studio_incidents,
    setup_leases,
)


# ---------------------------------------------------------------- ORM classes
# Mapped on the tables above (single schema source); queries go through them.
from sqlalchemy.orm import DeclarativeBase  # noqa: E402


class Base(DeclarativeBase):
    metadata = metadata


class Mosque(Base):
    __table__ = mosques


class User(Base):
    __table__ = users


class AuthSession(Base):
    __table__ = auth_sessions


class Membership(Base):
    __table__ = memberships


class Khutba(Base):
    __table__ = khutbas


class Clip(Base):
    __table__ = clips


class Correction(Base):
    __table__ = corrections


class AddedSubtitle(Base):
    __table__ = added_subtitles


class Habillage(Base):
    __table__ = habillages


class Processing(Base):
    __table__ = processing


class TranslationJob(Base):
    __table__ = translation_jobs


class Connector(Base):
    __table__ = connectors


class Notification(Base):
    __table__ = notifications


class LiveTarget(Base):
    __table__ = live_targets


class Event(Base):
    __table__ = events


class EventOccurrence(Base):
    __table__ = event_occurrences


class LiveInput(Base):
    __table__ = live_input


class Storage(Base):
    __table__ = storage


class Tarawih(Base):
    __table__ = tarawih


class PrayerSettings(Base):
    __table__ = prayer_settings


class PrayerDay(Base):
    __table__ = prayer_times


class ScreenText(Base):
    __table__ = screen_texts


class Publication(Base):
    __table__ = publications


class Audit(Base):
    __table__ = audit


class TranscriptSegment(Base):
    __table__ = transcript_segments


class VerseCitation(Base):
    __table__ = verse_citations


class Device(Base):
    __table__ = devices


class DevicePairing(Base):
    __table__ = device_pairings


class ScreenDevice(Base):
    __table__ = screen_devices


class CaptionsSession(Base):
    __table__ = captions_sessions


class ScreenPairing(Base):
    __table__ = screen_pairings


class StudioSettings(Base):
    __table__ = studio_settings


class StreamQuality(Base):
    __table__ = stream_quality


class StudioRun(Base):
    __table__ = studio_runs


class StudioClaim(Base):
    __table__ = studio_claims


class SetupLease(Base):
    __table__ = setup_leases


class PreviewRequest(Base):
    __table__ = preview_requests


class TarawihOptions(Base):
    __table__ = tarawih_options


class StudioIncident(Base):
    __table__ = studio_incidents
