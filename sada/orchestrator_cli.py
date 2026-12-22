"""Command line of the orchestrator, built from `Config`."""

from __future__ import annotations

import argparse

from .config import Config
from .i18n import _
from .state import SessionParams

# Command-line aliases: the flag keeps the field name, unless a shorter name is in use.
CLI_ALIASES = {
    "jumua_times_override": ("--times",),
    "mosque_name": ("--mosque-name",),
    "mosque_name_ar": ("--mosque-name-ar",),
}


def cli_type(template):
    """Argument type, deduced from the default value of the setting."""
    if isinstance(template, bool):
        return lambda v: str(v).strip().lower() in ("1", "true", "yes", "on", "oui")
    if isinstance(template, int):
        return int
    if isinstance(template, float):
        return float
    return str


def parser() -> argparse.ArgumentParser:
    """Command line built from Config: one flag per setting, same name as the JSON key.

    Nothing is defaulted here: an absent flag stays None and Config.load applies the one precedence
    (flag > SADA_<FIELD> environment > --config file > default). Per-session timings (khutba, dars)
    are only read from the JSON file: `{"khutba": {"silence_stop_s": 60}}`.
    """
    from dataclasses import MISSING, fields

    from .config import env_name

    ap = argparse.ArgumentParser(description=_("Sadā — orchestrator"))
    ap.add_argument("--config", help=_("JSON configuration file"))
    for f in fields(Config):
        template = (
            f.default
            if f.default is not MISSING
            else (f.default_factory() if f.default_factory is not MISSING else None)
        )
        if isinstance(template, SessionParams):
            continue
        flags = (f"--{f.name.replace('_', '-')}",) + tuple(CLI_ALIASES.get(f.name, ()))
        ap.add_argument(
            *flags,
            dest=f.name,
            type=cli_type(template),
            default=None,
            metavar=f.name.upper(),
            help=_("default {default} ; env {env}", default=repr(template), env=env_name(f.name)),
        )
    return ap
