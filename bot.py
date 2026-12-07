"""
bot.py
======
Index Prescript Device - a User-Installable Discord App (discord.py >= 2.4).

* Works in servers, DMs and group DMs without admin rights (User Install).
* No privileged intents: never reads message content.
* Persistent [Complete Prescript] / [Defy Prescript] buttons survive restarts
  (discord.ui.DynamicItem, keyed by the Prescript ID inside the custom_id).

Run:  python bot.py
"""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
import re
from typing import Literal, Optional, Union

import discord
from discord import app_commands
from dotenv import load_dotenv

load_dotenv()

from database import (  # noqa: E402  (after load_dotenv so tunables see .env)
    URGENT_CHANCE,
    CompletionResult,
    Database,
    DefyResult,
    LevelInfo,
    Prescript,
    UserStats,
    cloak_length,
    next_promotion,
)
from image_generator import render_prescript_card  # noqa: E402
from prescript_engine import generate_prescript  # noqa: E402

log = logging.getLogger("prescript")

CYAN = discord.Colour(0x00A8FF)
ELECTRIC = discord.Colour(0x00F0FF)
DEFIED = discord.Colour(0x1B2A36)

_rng = secrets.SystemRandom()

ERROR_TEXT = {
    "none_active": "No active Prescript is bound to you. Use `/prescript receive` to be issued one.",
    "not_found": "That Prescript could not be found in the Index.",
    "not_owner": "This directive was not issued to you.",
    "already_completed": "This Prescript has already been fulfilled.",
    "already_defied": "This Prescript has already been defied.",
    "superseded": "This Prescript was superseded by a newer directive.",
    "lapsed": "The window for this Prescript has closed. Use `/prescript receive` for a new one.",
}

# After these errors the buttons on the original message are dead, so we grey them out.
_DEAD_BUTTON_LABEL = {
    "already_completed": "Prescript Fulfilled",
    "already_defied": "Prescript Defied",
    "superseded": "Prescript Superseded",
    "lapsed": "Prescript Lapsed",
}


# --------------------------------------------------------------------------- #
# SMALL HELPERS
# --------------------------------------------------------------------------- #

def error_text(code: str, retry_after: int = 0) -> str:
    if code == "too_soon":
        s = "" if retry_after == 1 else "s"
        return f"The Index does not accept instant fulfillment. Wait **{retry_after}** more second{s}."
    return ERROR_TEXT.get(code, "The device could not process that request.")


def ts(unix: float, style: str = "R") -> str:
    return f"<t:{int(unix)}:{style}>"


def progress_bar(current: int, total: int, width: int = 16) -> str:
    frac = 0.0 if total <= 0 else max(0.0, min(1.0, current / total))
    filled = round(frac * width)
    return "█" * filled + "░" * (width - filled)


def _db(interaction: discord.Interaction) -> Database:
    return interaction.client.db  # type: ignore[attr-defined]


def _is_ephemeral(interaction: discord.Interaction) -> bool:
    msg = interaction.message
    return bool(msg and msg.flags.ephemeral)


def cloak_text(level: int) -> str:
    cm, label = cloak_length(level)
    return "None issued" if cm == 0 else f"{cm} cm // {label}"


# --------------------------------------------------------------------------- #
# EMBEDS
# --------------------------------------------------------------------------- #

def card_embed(p: Prescript, filename: str, mode_label: str, superseded_id: Optional[int]) -> discord.Embed:
    if p.urgent:
        embed = discord.Embed(
            title="[URGENT DIRECTIVE]",
            description=f"**Double XP.** Fulfill this before {ts(p.deadline)}.",
            colour=ELECTRIC,
        )
    else:
        embed = discord.Embed(description=f"Window closes {ts(p.deadline)}.", colour=CYAN)
    embed.set_image(url=f"attachment://{filename}")
    footer = f"PRESCRIPT #{p.id:06d} · {mode_label.upper()}"
    if superseded_id:
        footer += f" · #{superseded_id:06d} superseded"
    embed.set_footer(text=footer)
    return embed


def completion_embeds(res: CompletionResult) -> list[discord.Embed]:
    assert res.prescript and res.new_info and res.user
    p, info, user = res.prescript, res.new_info, res.user
    breakdown = f"base {res.base_xp}" + (f" + streak {res.bonus_xp}" if res.bonus_xp else "")
    block = (
        f"XP GAINED : +{res.xp_gained}  ({breakdown})\n"
        f"STREAK    : {user.streak}\n"
        f"LEVEL     : {info.level} // {info.rank}\n"
        f"{progress_bar(info.xp_into_level, info.xp_for_next)} {info.xp_into_level}/{info.xp_for_next} XP"
    )
    embed = discord.Embed(
        title="URGENT PRESCRIPT FULFILLED" if p.urgent else "PRESCRIPT FULFILLED",
        description=f"```\n{block}\n```",
        colour=ELECTRIC if p.urgent else CYAN,
    )
    if p.note:
        embed.add_field(name="Note", value=p.note, inline=False)
    remaining = info.xp_for_next - info.xp_into_level
    embed.set_footer(text=f"{remaining} XP to Research Lv. {info.level + 1} · PRESCRIPT #{p.id:06d}")
    embeds = [embed]

    if res.leveled_up and res.old_info:
        old = res.old_info
        rank_line = f"{old.rank} → {info.rank}" if res.promoted else info.rank
        up = (
            f"INDEX RESEARCH LEVEL : {old.level} → {info.level}\n"
            f"LORE RANK            : {rank_line}\n"
            f"CLOAK LENGTH         : {cloak_text(info.level)}"
        )
        embeds.append(
            discord.Embed(
                title=f"PROMOTION // {info.rank.upper()}" if res.promoted else f"RESEARCH LEVEL {info.level}",
                description=f"```\n{up}\n```",
                colour=ELECTRIC,
            )
        )
    return embeds


def defy_embed(res: DefyResult) -> discord.Embed:
    assert res.prescript and res.user
    block = (
        f"STREAK   : {res.lost_streak} → 0\n"
        f"STANDING : {res.user.standing}\n"
        "\nThe Index has noted your refusal.\nFulfill your next Prescript to restore your standing."
    )
    embed = discord.Embed(title="PRESCRIPT DEFIED", description=f"```\n{block}\n```", colour=DEFIED)
    embed.set_footer(text=f"PRESCRIPT #{res.prescript.id:06d}")
    return embed


def profile_embed(user: Union[discord.User, discord.Member], stats: UserStats, active: Optional[Prescript]) -> discord.Embed:
    info: LevelInfo = stats.info
    embed = discord.Embed(
        title="INDEX RESEARCH DEVICE // PROFILE",
        description=(
            "```\n"
            f"RESEARCH LV. {info.level}  //  {info.rank.upper()}\n"
            f"{progress_bar(info.xp_into_level, info.xp_for_next)} {info.xp_into_level}/{info.xp_for_next} XP\n"
            "```"
        ),
        colour=CYAN,
    )
    embed.set_author(name=user.display_name, icon_url=user.display_avatar.url)
    embed.add_field(name="Lore Rank", value=info.rank, inline=True)
    embed.add_field(name="Standing", value=stats.standing, inline=True)
    embed.add_field(name="Cloak Length", value=cloak_text(info.level), inline=True)
    embed.add_field(name="Completed", value=str(stats.completed), inline=True)
    embed.add_field(name="Current Streak", value=f"{stats.streak}  (best {stats.best_streak})", inline=True)
    embed.add_field(name="Defied", value=str(stats.defied), inline=True)

    promo = next_promotion(info.level)
    if promo:
        embed.add_field(name="Next Rank", value=f"{promo[0]} at Lv. {promo[1]}", inline=True)
    embed.add_field(name="Total XP", value=f"{stats.xp:,}", inline=True)

    if active and active.deadline:
        tag = "**[URGENT]** " if active.urgent else ""
        embed.add_field(
            name="Active Prescript",
            value=f"{tag}#{active.id:06d} — expires {ts(active.deadline)}\n> {active.text}",
            inline=False,
        )
    else:
        embed.add_field(name="Active Prescript", value="None. Use `/prescript receive`.", inline=False)
    return embed


# --------------------------------------------------------------------------- #
# PERSISTENT BUTTONS
# --------------------------------------------------------------------------- #

def resolved_view(label: str, style: discord.ButtonStyle) -> discord.ui.View:
    """A one-button, disabled view shown after a Prescript is resolved."""
    view = discord.ui.View(timeout=60)  # short timeout: it only needs to render once
    view.add_item(discord.ui.Button(label=label, style=style, disabled=True))
    return view


class CompleteButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"prescript:complete:(?P<pid>[0-9]+)",
):
    def __init__(self, pid: int) -> None:
        super().__init__(
            discord.ui.Button(
                label="Complete Prescript",
                style=discord.ButtonStyle.success,
                custom_id=f"prescript:complete:{pid}",
            )
        )
        self.pid = pid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls(int(match["pid"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        res = await _db(interaction).complete_prescript(interaction.user.id, prescript_id=self.pid)
        if not res.ok:
            await _button_error(interaction, res.code, res.retry_after)
            return
        await interaction.response.edit_message(
            view=resolved_view("Prescript Fulfilled", discord.ButtonStyle.success)
        )
        await interaction.followup.send(embeds=completion_embeds(res), ephemeral=_is_ephemeral(interaction))

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await _report_error(interaction, error)


class DefyButton(
    discord.ui.DynamicItem[discord.ui.Button],
    template=r"prescript:defy:(?P<pid>[0-9]+)",
):
    def __init__(self, pid: int) -> None:
        super().__init__(
            discord.ui.Button(
                label="Defy Prescript",
                style=discord.ButtonStyle.danger,
                custom_id=f"prescript:defy:{pid}",
            )
        )
        self.pid = pid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match: re.Match[str], /):
        return cls(int(match["pid"]))

    async def callback(self, interaction: discord.Interaction) -> None:
        res = await _db(interaction).defy_prescript(interaction.user.id, prescript_id=self.pid)
        if not res.ok:
            await _button_error(interaction, res.code)
            return
        await interaction.response.edit_message(
            view=resolved_view("Prescript Defied", discord.ButtonStyle.danger)
        )
        await interaction.followup.send(embed=defy_embed(res), ephemeral=_is_ephemeral(interaction))

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        await _report_error(interaction, error)


def prescript_view(pid: int) -> discord.ui.View:
    view = discord.ui.View(timeout=None)
    view.add_item(CompleteButton(pid))
    view.add_item(DefyButton(pid))
    return view


async def _button_error(interaction: discord.Interaction, code: str, retry_after: int = 0) -> None:
    """Report a failed button press; grey out the buttons if they can never work again."""
    text = error_text(code, retry_after)
    if code in _DEAD_BUTTON_LABEL:
        await interaction.response.edit_message(
            view=resolved_view(_DEAD_BUTTON_LABEL[code], discord.ButtonStyle.secondary)
        )
        await interaction.followup.send(text, ephemeral=True)
    else:
        await interaction.response.send_message(text, ephemeral=True)


async def _report_error(interaction: discord.Interaction, error: Exception) -> None:
    log.error("Interaction failed", exc_info=error)
    message = "The device malfunctioned. The Index regrets the inconvenience; try again shortly."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
    except discord.HTTPException:
        pass


# --------------------------------------------------------------------------- #
# COMMANDS
# --------------------------------------------------------------------------- #

# User Install + Guild Install, usable in servers, DMs and group DMs.
prescript = app_commands.Group(
    name="prescript",
    description="Your personal Index Prescript Device.",
    allowed_installs=app_commands.AppInstallationType(guild=True, user=True),
    allowed_contexts=app_commands.AppCommandContext(guild=True, dm_channel=True, private_channel=True),
)


@prescript.command(name="receive", description="Receive a fresh Prescript from the Index.")
@app_commands.describe(
    mode="IRL = physical-world directives, Digital = Discord/online directives, Mixed = either.",
    ephemeral="Only you can see the Prescript.",
)
async def receive(
    interaction: discord.Interaction,
    mode: Literal["IRL", "Digital", "Mixed"] = "Mixed",
    ephemeral: bool = False,
) -> None:
    await interaction.response.defer(ephemeral=ephemeral)  # image rendering can exceed 3 s
    db, uid = _db(interaction), interaction.user.id

    recent = await db.get_recent_components(uid)
    generated = generate_prescript(mode.lower(), recent)
    urgent = _rng.random() < URGENT_CHANCE

    p, superseded = await db.create_prescript(uid, generated.text, mode.lower(), urgent)
    await db.add_recent_components(uid, generated.component_ids)

    info = (await db.get_user(uid)).info
    png = await asyncio.to_thread(render_prescript_card, p.text, info.level, info.rank, p.id, p.urgent)
    filename = f"prescript_{p.id:06d}.png"
    file = discord.File(png, filename=filename, description=p.text[:1000])

    await interaction.followup.send(
        embed=card_embed(p, filename, mode, superseded),
        file=file,
        view=prescript_view(p.id),
        ephemeral=ephemeral,
    )


@prescript.command(name="complete", description="Fulfill your active Prescript.")
@app_commands.describe(note="Optional note about how you carried it out.", ephemeral="Only you can see the result.")
async def complete(
    interaction: discord.Interaction,
    note: Optional[app_commands.Range[str, 1, 200]] = None,
    ephemeral: bool = False,
) -> None:
    res = await _db(interaction).complete_prescript(interaction.user.id, None, note)
    if not res.ok:
        await interaction.response.send_message(error_text(res.code, res.retry_after), ephemeral=True)
        return
    await interaction.response.send_message(embeds=completion_embeds(res), ephemeral=ephemeral)


@prescript.command(name="profile", description="View your Index Research Level and standing.")
@app_commands.describe(ephemeral="Only you can see your profile.")
async def profile(interaction: discord.Interaction, ephemeral: bool = False) -> None:
    db = _db(interaction)
    stats = await db.get_user(interaction.user.id)
    active = await db.get_active_prescript(interaction.user.id)
    await interaction.response.send_message(
        embed=profile_embed(interaction.user, stats, active), ephemeral=ephemeral
    )


@app_commands.context_menu(name="Issue Prescript")
@app_commands.guild_install()
@app_commands.user_install()
@app_commands.allowed_contexts(guilds=True, dms=True, private_channels=True)
async def issue_prescript(interaction: discord.Interaction, user: Union[discord.Member, discord.User]) -> None:
    """Right-click a user -> Apps -> Issue Prescript. Card is tailored to their display name."""
    await interaction.response.defer()
    db, issuer = _db(interaction), interaction.user.id

    recent = await db.get_recent_components(issuer)
    generated = generate_prescript("mixed", recent, target_name=user.display_name)
    p = await db.log_issued_prescript(user.id, issuer, generated.text, "mixed")
    await db.add_recent_components(issuer, generated.component_ids)

    info = (await db.get_user(issuer)).info
    png = await asyncio.to_thread(render_prescript_card, p.text, info.level, info.rank, p.id, False)
    filename = f"prescript_{p.id:06d}.png"
    embed = discord.Embed(description=f"A Prescript has been issued to {user.mention}.", colour=CYAN)
    embed.set_image(url=f"attachment://{filename}")
    embed.set_footer(text=f"PRESCRIPT #{p.id:06d} · ISSUED BY {interaction.user.display_name.upper()}")
    await interaction.followup.send(
        embed=embed,
        file=discord.File(png, filename=filename, description=p.text[:1000]),
        allowed_mentions=discord.AllowedMentions.none(),
    )


# --------------------------------------------------------------------------- #
# BOT
# --------------------------------------------------------------------------- #

class PrescriptTree(app_commands.CommandTree):
    async def on_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError) -> None:
        await _report_error(interaction, error)


class PrescriptBot(discord.Client):
    def __init__(self) -> None:
        intents = discord.Intents.default()  # no privileged intents, ever
        intents.message_content = False
        super().__init__(intents=intents)
        self.tree = PrescriptTree(self)
        self.db = Database()

    async def setup_hook(self) -> None:
        await self.db.connect()
        self.add_dynamic_items(CompleteButton, DefyButton)  # buttons keep working after restarts
        self.tree.add_command(prescript)
        self.tree.add_command(issue_prescript)
        if os.getenv("SYNC_COMMANDS", "true").strip().lower() in ("1", "true", "yes", "on"):
            synced = await self.tree.sync()
            log.info("Synced %d global command(s): %s", len(synced), ", ".join(c.name for c in synced))

    async def on_ready(self) -> None:
        assert self.user is not None
        log.info("Index Prescript Device online as %s (%s)", self.user, self.user.id)

    async def close(self) -> None:
        await self.db.close()
        await super().close()


_TOKEN_RE = re.compile(r"[\w-]{15,}\.[\w-]{5,}\.[\w-]{20,}")


def clean_token(raw: str) -> str:
    """
    Pull a bot token out of whatever was pasted into the DISCORD_TOKEN variable.

    Tolerates quotes, spaces, a 'DISCORD_TOKEN=' prefix, extra lines, and a token that
    was split by line breaks while pasting. The token itself is never printed.
    """
    raw = raw or ""
    match = _TOKEN_RE.search(raw)  # token on its own line, maybe with other text around it
    if not match:
        match = _TOKEN_RE.search(re.sub(r"\s+", "", raw))  # token split by line breaks
    if not match:
        raise SystemExit(
            "DISCORD_TOKEN does not look like a Discord bot token. In your host's variables, delete it "
            "and add it again: the value must be only the token, on one line, with no quotes or spaces."
        )
    token = match.group(0)
    if token != raw:
        log.warning("DISCORD_TOKEN contained extra characters (spaces, quotes or line breaks). "
                    "They were removed, but please re-enter the variable cleanly.")
    return token


def main() -> None:
    discord.utils.setup_logging(level=logging.INFO)
    raw = os.getenv("DISCORD_TOKEN", "")
    if not raw.strip():
        raise SystemExit("DISCORD_TOKEN is missing. Set it in your host's variables (or in .env).")
    token = clean_token(raw)
    parts = token.split(".")
    # Safe diagnostics: shape only, never the token itself.
    log.info("Token check: %d chars, parts %s, raw variable had %d chars",
             len(token), "/".join(str(len(x)) for x in parts), len(raw))
    log.info("Database path: %s", os.getenv("DATABASE_PATH", "").strip() or "prescripts.db")
    try:
        PrescriptBot().run(token, log_handler=None)
    except discord.LoginFailure:
        raise SystemExit(
            "LOGIN FAILED: Discord rejected the bot token. It is wrong, or it was reset. "
            "Developer Portal > Bot > Reset Token, copy the NEW token and paste only the token "
            "into the DISCORD_TOKEN variable."
        )


if __name__ == "__main__":
    main()
