import json
import os
from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands

TOKEN = os.environ["DISCORD_TOKEN"]
DATA_FILE = os.getenv("DATA_FILE", "data.json")
BLUE, LIGHT_BLUE = "🔵", "🩵"

# ---------- збереження даних ----------
data = {"reactions": {}, "lobbies": {}, "temp": [], "warns": {}}
if os.path.exists(DATA_FILE):
    with open(DATA_FILE, encoding="utf-8") as f:
        data.update(json.load(f))


def save():
    with open(DATA_FILE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(DATA_FILE + ".tmp", DATA_FILE)


intents = discord.Intents.default()
intents.members = True  # увімкнути Server Members Intent у порталі


class Bot(commands.Bot):
    async def setup_hook(self):
        await self.tree.sync()


bot = Bot(command_prefix="!", intents=intents)


async def reply(i: discord.Interaction, text: str):
    send = i.followup.send if i.response.is_done() else i.response.send_message
    await send(text, ephemeral=True)


def command(name, description, **perms):
    """Слеш-команда, доступна тільки з потрібними правами."""
    def wrap(func):
        func = app_commands.checks.has_permissions(**perms)(func)
        func = app_commands.default_permissions(**perms)(func)
        func = app_commands.guild_only()(func)
        return bot.tree.command(name=name, description=description)(func)
    return wrap


async def allowed(i: discord.Interaction, target) -> bool:
    """Не можна карати себе, власника та людей з вищою або такою ж роллю."""
    if not isinstance(target, discord.Member):
        return True
    g = i.guild
    if target == i.user or target == g.owner or target == g.me:
        await reply(i, "Цю людину покарати не можна.")
    elif i.user != g.owner and target.top_role >= i.user.top_role:
        await reply(i, "У цієї людини роль не нижча за вашу.")
    elif target.top_role >= g.me.top_role:
        await reply(i, "Підніміть роль бота вище за роль цієї людини.")
    else:
        return True
    return False


# ---------- ролі за реакціями ----------
def role_problem(i: discord.Interaction, r: discord.Role):
    p = r.permissions
    if r.is_default() or r.managed or r >= i.guild.me.top_role:
        return f"Бот не може видавати роль {r.name}. Підніміть роль бота вище."
    if i.user != i.guild.owner and r >= i.user.top_role:
        return f"Роль {r.name} не нижча за вашу."
    if p.administrator or p.manage_guild or p.manage_roles or p.ban_members:
        return f"Роль {r.name} має модераторські права, за реакцією її видавати небезпечно."
    return None


@command("roles", "Створити повідомлення з ролями за реакціями", manage_roles=True)
async def roles(i: discord.Interaction, blue: discord.Role, light_blue: discord.Role,
                text: str = "Оберіть свою роль:"):
    for r in (blue, light_blue):
        if problem := role_problem(i, r):
            return await reply(i, problem)
    await i.response.defer(ephemeral=True)
    msg = await i.channel.send(
        f"{text}\n{BLUE} {blue.mention}\n{LIGHT_BLUE} {light_blue.mention}",
        allowed_mentions=discord.AllowedMentions.none())
    await msg.add_reaction(BLUE)
    await msg.add_reaction(LIGHT_BLUE)
    data["reactions"][str(msg.id)] = {BLUE: blue.id, LIGHT_BLUE: light_blue.id}
    save()
    await reply(i, "Готово.")


@command("gamerole", "Одна ігрова роль за реакцією (для пошуку тімейтів)", manage_roles=True)
async def gamerole(i: discord.Interaction, role: discord.Role, emoji: str = "🎮",
                   text: str = "Натисни реакцію, щоб отримати роль і шукати тімейтів:"):
    if problem := role_problem(i, role):
        return await reply(i, problem)
    await i.response.defer(ephemeral=True)
    msg = await i.channel.send(f"{text}\n{emoji.strip()} {role.mention}",
                               allowed_mentions=discord.AllowedMentions.none())
    try:
        await msg.add_reaction(emoji.strip())
    except discord.HTTPException:
        await msg.delete()
        return await reply(i, "Не вдалося поставити таке емодзі. Виберіть інше.")
    data["reactions"][str(msg.id)] = {emoji.strip(): role.id}
    save()
    await reply(i, "Готово.")


async def change_role(payload: discord.RawReactionActionEvent, add: bool):
    pair = data["reactions"].get(str(payload.message_id))
    guild = bot.get_guild(payload.guild_id) if payload.guild_id else None
    if not pair or not guild or str(payload.emoji) not in pair:
        return
    member = guild.get_member(payload.user_id)
    role = guild.get_role(pair[str(payload.emoji)])
    if not member or member.bot or not role:
        return
    try:
        await (member.add_roles if add else member.remove_roles)(role)
    except discord.Forbidden:
        print(f"Немає прав на роль {role.name}")


@bot.event
async def on_raw_reaction_add(payload):
    await change_role(payload, True)


@bot.event
async def on_raw_reaction_remove(payload):
    await change_role(payload, False)


# ---------- модерація ----------
@command("timeout", "Таймаут (мут у чаті та войсі)", moderate_members=True)
async def timeout(i: discord.Interaction, member: discord.Member,
                  minutes: app_commands.Range[int, 1, 40320], reason: str = "Не вказана"):
    if await allowed(i, member):
        await member.timeout(timedelta(minutes=minutes), reason=f"{i.user}: {reason}")
        await reply(i, f"{member.mention}: таймаут на {minutes} хв. Причина: {reason}")


@command("untimeout", "Зняти таймаут", moderate_members=True)
async def untimeout(i: discord.Interaction, member: discord.Member):
    if await allowed(i, member):
        await member.timeout(None, reason=str(i.user))
        await reply(i, f"Таймаут з {member.mention} знято.")


async def voice_mute(i, member, value: bool):
    if not await allowed(i, member):
        return
    if not member.voice:
        return await reply(i, "Людина зараз не у войсі.")
    await member.edit(mute=value, reason=str(i.user))
    await reply(i, f"{member.mention}: мікрофон {'вимкнено' if value else 'увімкнено'}.")


@command("mute", "Вимкнути мікрофон у войсі", mute_members=True)
async def mute(i: discord.Interaction, member: discord.Member):
    await voice_mute(i, member, True)


@command("unmute", "Увімкнути мікрофон у войсі", mute_members=True)
async def unmute(i: discord.Interaction, member: discord.Member):
    await voice_mute(i, member, False)


@command("disconnect", "Викинути з войсу", move_members=True)
async def disconnect(i: discord.Interaction, member: discord.Member):
    if await allowed(i, member):
        await member.move_to(None, reason=str(i.user))
        await reply(i, f"{member.mention} відключено від войсу.")


@command("kick", "Вигнати з сервера", kick_members=True)
async def kick(i: discord.Interaction, member: discord.Member, reason: str = "Не вказана"):
    if await allowed(i, member):
        await member.kick(reason=f"{i.user}: {reason}")
        await reply(i, f"{member} вигнано. Причина: {reason}")


@command("ban", "Забанити", ban_members=True)
async def ban(i: discord.Interaction, user: discord.User, reason: str = "Не вказана"):
    if await allowed(i, i.guild.get_member(user.id) or user):
        await i.guild.ban(user, reason=f"{i.user}: {reason}", delete_message_seconds=0)
        await reply(i, f"{user} забанено. Причина: {reason}")


@command("unban", "Розбанити (вставте ID людини)", ban_members=True)
async def unban(i: discord.Interaction, user: discord.User):
    await i.guild.unban(user, reason=str(i.user))
    await reply(i, f"{user} розбанено.")


@command("warn", "Видати попередження", moderate_members=True)
async def warn(i: discord.Interaction, member: discord.Member, reason: str):
    if not await allowed(i, member):
        return
    items = data["warns"].setdefault(f"{i.guild_id}:{member.id}", [])
    items.append(f"{reason[:150]} (від {i.user})")
    save()
    await reply(i, f"{member.mention} отримав попередження №{len(items)}: {reason}")


@command("warnings", "Список попереджень", moderate_members=True)
async def warnings(i: discord.Interaction, member: discord.Member):
    items = data["warns"].get(f"{i.guild_id}:{member.id}", [])
    text = "\n".join(f"{n}. {w}" for n, w in enumerate(items[-10:], max(1, len(items) - 9)))
    await reply(i, text or "Попереджень немає.")


@command("clearwarns", "Зняти всі попередження", moderate_members=True)
async def clearwarns(i: discord.Interaction, member: discord.Member):
    if await allowed(i, member):
        data["warns"].pop(f"{i.guild_id}:{member.id}", None)
        save()
        await reply(i, f"Попередження {member.mention} знято.")


@command("clear", "Видалити останні повідомлення", manage_messages=True)
async def clear(i: discord.Interaction, amount: app_commands.Range[int, 1, 100]):
    await i.response.defer(ephemeral=True)
    deleted = await i.channel.purge(limit=amount)
    await reply(i, f"Видалено: {len(deleted)}")


@command("slowmode", "Повільний режим (0 = вимкнути)", manage_channels=True)
async def slowmode(i: discord.Interaction, seconds: app_commands.Range[int, 0, 21600]):
    await i.channel.edit(slowmode_delay=seconds)
    await reply(i, f"Повільний режим: {seconds} с.")


async def set_lock(i, locked: bool):
    over = i.channel.overwrites_for(i.guild.default_role)
    over.send_messages = False if locked else None
    await i.channel.set_permissions(i.guild.default_role, overwrite=over)
    await reply(i, "Канал закрито." if locked else "Канал відкрито.")


@command("lock", "Закрити канал для повідомлень", manage_channels=True)
async def lock(i: discord.Interaction):
    await set_lock(i, True)


@command("unlock", "Відкрити канал", manage_channels=True)
async def unlock(i: discord.Interaction):
    await set_lock(i, False)


@bot.tree.error
async def on_error(i: discord.Interaction, error):
    if isinstance(error, app_commands.MissingPermissions):
        text = "У вас немає прав на цю команду."
    elif isinstance(getattr(error, "original", None), discord.Forbidden):
        text = "Боту бракує прав. Перевірте його права та положення ролі."
    else:
        print(repr(error))
        text = "Щось пішло не так, подробиці в консолі."
    await reply(i, text)


# ---------- тимчасові голосові канали ----------
@command("voice_setup", "Обрати канал, при вході в який створюється кімната", manage_channels=True)
async def voice_setup(i: discord.Interaction, channel: discord.VoiceChannel):
    data["lobbies"][str(i.guild_id)] = channel.id
    save()
    await reply(i, f"Готово. Заходьте в {channel.mention}, і бот створить кімнату.")


async def delete_if_empty(channel):
    if channel.id in data["temp"] and not channel.members:
        try:
            await channel.delete()
        except discord.NotFound:
            pass
        if channel.id in data["temp"]:
            data["temp"].remove(channel.id)
            save()


@bot.event
async def on_voice_state_update(member, before, after):
    if before.channel == after.channel:
        return
    if before.channel:
        await delete_if_empty(before.channel)
    lobby = after.channel
    if not lobby or lobby.id != data["lobbies"].get(str(member.guild.id)):
        return
    overwrites = dict(lobby.category.overwrites) if lobby.category else {}
    own = overwrites.get(member, discord.PermissionOverwrite())
    own.update(view_channel=True, connect=True, manage_channels=True)
    overwrites[member] = own
    channel = await member.guild.create_voice_channel(
        f"Кімната {member.display_name}"[:100],
        category=lobby.category, overwrites=overwrites)
    data["temp"].append(channel.id)
    save()
    try:
        await member.move_to(channel)
    except discord.HTTPException:
        await delete_if_empty(channel)  # людина вже вийшла


@bot.event
async def on_ready():
    # прибрати порожні кімнати, що залишились після перезапуску
    for channel_id in list(data["temp"]):
        channel = bot.get_channel(channel_id)
        if channel:
            await delete_if_empty(channel)
        else:
            data["temp"].remove(channel_id)
    save()
    print(f"Бот {bot.user} працює")


bot.run(TOKEN)
import json
import os
from datetime import timedelta

import discord
from discord import app_commands
from discord.ext import commands

TOKEN = os.environ["DISCORD_TOKEN"]
DATA_FILE = os.getenv("DATA_FILE", "data.json")
BLUE, LIGHT_BLUE = "🔵", "🩵"

# ---------- збереження даних ----------
data = {"reactions": {}, "lobbies": {}, "temp": [], "warns": {}}
if os.path.exists(DATA_FILE):
    with open(DATA_FILE, encoding="utf-8") as f:
        data.update(json.load(f))


def save():
    with open(DATA_FILE + ".tmp", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(DATA_FILE + ".tmp", DATA_FILE)


intents = discord.Intents.default()
intents.members = True  # увімкнути Server Members Intent у порталі


class Bot(commands.Bot):
    async def setup_hook(self):
        await self.tree.sync()


bot = Bot(command_prefix="!", intents=intents)


async def reply(i: discord.Interaction, text: str):
    send = i.followup.send if i.response.is_done() else i.response.send_message
    await send(text, ephemeral=True)


def command(name, description, **perms):
    """Слеш-команда, доступна тільки з потрібними правами."""
    def wrap(func):
        func = app_commands.checks.has_permissions(**perms)(func)
        func = app_commands.default_permissions(**perms)(func)
        func = app_commands.guild_only()(func)
        return bot.tree.command(name=name, description=description)(func)
    return wrap


async def allowed(i: discord.Interaction, target) -> bool:
    """Не можна карати себе, власника та людей з вищою або такою ж роллю."""
    if not isinstance(target, discord.Member):
        return True
    g = i.guild
    if target == i.user or target == g.owner or target == g.me:
        await reply(i, "Цю людину покарати не можна.")
    elif i.user != g.owner and target.top_role >= i.user.top_role:
        await reply(i, "У цієї людини роль не нижча за вашу.")
    elif target.top_role >= g.me.top_role:
        await reply(i, "Підніміть роль бота вище за роль цієї людини.")
    else:
        return True
    return False


# ---------- ролі за реакціями ----------
@command("roles", "Створити повідомлення з ролями за реакціями", manage_roles=True)
async def roles(i: discord.Interaction, blue: discord.Role, light_blue: discord.Role,
                text: str = "Оберіть свою роль:"):
    for r in (blue, light_blue):
        p = r.permissions
        if r.is_default() or r.managed or r >= i.guild.me.top_role:
            return await reply(i, f"Бот не може видавати роль {r.name}. Підніміть роль бота вище.")
        if i.user != i.guild.owner and r >= i.user.top_role:
            return await reply(i, f"Роль {r.name} не нижча за вашу.")
        if p.administrator or p.manage_guild or p.manage_roles or p.ban_members:
            return await reply(i, f"Роль {r.name} має модераторські права, за реакцією її видавати небезпечно.")
    await i.response.defer(ephemeral=True)
    msg = await i.channel.send(
        f"{text}\n{BLUE} {blue.mention}\n{LIGHT_BLUE} {light_blue.mention}",
        allowed_mentions=discord.AllowedMentions.none())
    await msg.add_reaction(BLUE)
    await msg.add_reaction(LIGHT_BLUE)
    data["reactions"][str(msg.id)] = {BLUE: blue.id, LIGHT_BLUE: light_blue.id}
    save()
    await reply(i, "Готово.")


async def change_role(payload: discord.RawReactionActionEvent, add: bool):
    pair = data["reactions"].get(str(payload.message_id))
    guild = bot.get_guild(payload.guild_id) if payload.guild_id else None
    if not pair or not guild or str(payload.emoji) not in pair:
        return
    member = guild.get_member(payload.user_id)
    role = guild.get_role(pair[str(payload.emoji)])
    if not member or member.bot or not role:
        return
    try:
        await (member.add_roles if add else member.remove_roles)(role)
    except discord.Forbidden:
        print(f"Немає прав на роль {role.name}")


@bot.event
async def on_raw_reaction_add(payload):
    await change_role(payload, True)


@bot.event
async def on_raw_reaction_remove(payload):
    await change_role(payload, False)


# ---------- модерація ----------
@command("timeout", "Таймаут (мут у чаті та войсі)", moderate_members=True)
async def timeout(i: discord.Interaction, member: discord.Member,
                  minutes: app_commands.Range[int, 1, 40320], reason: str = "Не вказана"):
    if await allowed(i, member):
        await member.timeout(timedelta(minutes=minutes), reason=f"{i.user}: {reason}")
        await reply(i, f"{member.mention}: таймаут на {minutes} хв. Причина: {reason}")


@command("untimeout", "Зняти таймаут", moderate_members=True)
async def untimeout(i: discord.Interaction, member: discord.Member):
    if await allowed(i, member):
        await member.timeout(None, reason=str(i.user))
        await reply(i, f"Таймаут з {member.mention} знято.")


async def voice_mute(i, member, value: bool):
    if not await allowed(i, member):
        return
    if not member.voice:
        return await reply(i, "Людина зараз не у войсі.")
    await member.edit(mute=value, reason=str(i.user))
    await reply(i, f"{member.mention}: мікрофон {'вимкнено' if value else 'увімкнено'}.")


@command("mute", "Вимкнути мікрофон у войсі", mute_members=True)
async def mute(i: discord.Interaction, member: discord.Member):
    await voice_mute(i, member, True)


@command("unmute", "Увімкнути мікрофон у войсі", mute_members=True)
async def unmute(i: discord.Interaction, member: discord.Member):
    await voice_mute(i, member, False)


@command("disconnect", "Викинути з войсу", move_members=True)
async def disconnect(i: discord.Interaction, member: discord.Member):
    if await allowed(i, member):
        await member.move_to(None, reason=str(i.user))
        await reply(i, f"{member.mention} відключено від войсу.")


@command("kick", "Вигнати з сервера", kick_members=True)
async def kick(i: discord.Interaction, member: discord.Member, reason: str = "Не вказана"):
    if await allowed(i, member):
        await member.kick(reason=f"{i.user}: {reason}")
        await reply(i, f"{member} вигнано. Причина: {reason}")


@command("ban", "Забанити", ban_members=True)
async def ban(i: discord.Interaction, user: discord.User, reason: str = "Не вказана"):
    if await allowed(i, i.guild.get_member(user.id) or user):
        await i.guild.ban(user, reason=f"{i.user}: {reason}", delete_message_seconds=0)
        await reply(i, f"{user} забанено. Причина: {reason}")


@command("unban", "Розбанити (вставте ID людини)", ban_members=True)
async def unban(i: discord.Interaction, user: discord.User):
    await i.guild.unban(user, reason=str(i.user))
    await reply(i, f"{user} розбанено.")


@command("warn", "Видати попередження", moderate_members=True)
async def warn(i: discord.Interaction, member: discord.Member, reason: str):
    if not await allowed(i, member):
        return
    items = data["warns"].setdefault(f"{i.guild_id}:{member.id}", [])
    items.append(f"{reason[:150]} (від {i.user})")
    save()
    await reply(i, f"{member.mention} отримав попередження №{len(items)}: {reason}")


@command("warnings", "Список попереджень", moderate_members=True)
async def warnings(i: discord.Interaction, member: discord.Member):
    items = data["warns"].get(f"{i.guild_id}:{member.id}", [])
    text = "\n".join(f"{n}. {w}" for n, w in enumerate(items[-10:], max(1, len(items) - 9)))
    await reply(i, text or "Попереджень немає.")


@command("clearwarns", "Зняти всі попередження", moderate_members=True)
async def clearwarns(i: discord.Interaction, member: discord.Member):
    if await allowed(i, member):
        data["warns"].pop(f"{i.guild_id}:{member.id}", None)
        save()
        await reply(i, f"Попередження {member.mention} знято.")


@command("clear", "Видалити останні повідомлення", manage_messages=True)
async def clear(i: discord.Interaction, amount: app_commands.Range[int, 1, 100]):
    await i.response.defer(ephemeral=True)
    deleted = await i.channel.purge(limit=amount)
    await reply(i, f"Видалено: {len(deleted)}")


@command("slowmode", "Повільний режим (0 = вимкнути)", manage_channels=True)
async def slowmode(i: discord.Interaction, seconds: app_commands.Range[int, 0, 21600]):
    await i.channel.edit(slowmode_delay=seconds)
    await reply(i, f"Повільний режим: {seconds} с.")


async def set_lock(i, locked: bool):
    over = i.channel.overwrites_for(i.guild.default_role)
    over.send_messages = False if locked else None
    await i.channel.set_permissions(i.guild.default_role, overwrite=over)
    await reply(i, "Канал закрито." if locked else "Канал відкрито.")


@command("lock", "Закрити канал для повідомлень", manage_channels=True)
async def lock(i: discord.Interaction):
    await set_lock(i, True)


@command("unlock", "Відкрити канал", manage_channels=True)
async def unlock(i: discord.Interaction):
    await set_lock(i, False)


@bot.tree.error
async def on_error(i: discord.Interaction, error):
    if isinstance(error, app_commands.MissingPermissions):
        text = "У вас немає прав на цю команду."
    elif isinstance(getattr(error, "original", None), discord.Forbidden):
        text = "Боту бракує прав. Перевірте його права та положення ролі."
    else:
        print(repr(error))
        text = "Щось пішло не так, подробиці в консолі."
    await reply(i, text)


# ---------- тимчасові голосові канали ----------
@command("voice_setup", "Обрати канал, при вході в який створюється кімната", manage_channels=True)
async def voice_setup(i: discord.Interaction, channel: discord.VoiceChannel):
    data["lobbies"][str(i.guild_id)] = channel.id
    save()
    await reply(i, f"Готово. Заходьте в {channel.mention}, і бот створить кімнату.")


async def delete_if_empty(channel):
    if channel.id in data["temp"] and not channel.members:
        try:
            await channel.delete()
        except discord.NotFound:
            pass
        if channel.id in data["temp"]:
            data["temp"].remove(channel.id)
            save()


@bot.event
async def on_voice_state_update(member, before, after):
    if before.channel == after.channel:
        return
    if before.channel:
        await delete_if_empty(before.channel)
    lobby = after.channel
    if not lobby or lobby.id != data["lobbies"].get(str(member.guild.id)):
        return
    overwrites = dict(lobby.category.overwrites) if lobby.category else {}
    own = overwrites.get(member, discord.PermissionOverwrite())
    own.update(view_channel=True, connect=True, manage_channels=True)
    overwrites[member] = own
    channel = await member.guild.create_voice_channel(
        f"Кімната {member.display_name}"[:100],
        category=lobby.category, overwrites=overwrites)
    data["temp"].append(channel.id)
    save()
    try:
        await member.move_to(channel)
    except discord.HTTPException:
        await delete_if_empty(channel)  # людина вже вийшла


@bot.event
async def on_ready():
    # прибрати порожні кімнати, що залишились після перезапуску
    for channel_id in list(data["temp"]):
        channel = bot.get_channel(channel_id)
        if channel:
            await delete_if_empty(channel)
        else:
            data["temp"].remove(channel_id)
    save()
    print(f"Бот {bot.user} працює")


bot.run(TOKEN)
