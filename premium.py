"""Premium (custom) emoji and auto reactions.

Custom emoji work when the bot's OWNER (the BotFather account) has Telegram
Premium: private chats, groups and supergroups, not channel posts.
"""
import html
import json
import logging
import random
import re

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, MessageEntity
from telegram.error import BadRequest
from telegram.ext import ExtBot

logger = logging.getLogger(__name__)

START_REACTION = "❤"  # shown with the big animation on /start
REACTIONS = ["❤", "🔥", "🥰", "👏", "🎉", "🤩", "⚡", "😍", "❤‍🔥", "💯", "👌", "😎"]

EMOJI = {}  # normal emoji -> custom_emoji_id
_pattern = None
MAX_ENTITIES = 90
# HTML parts that must stay untouched
_HTML_SKIP = re.compile(
    r"(<tg-emoji\b.*?</tg-emoji>|<code\b.*?</code>|<pre\b.*?</pre>|<[^>]+>|&[#\w]+;)",
    re.S,
)


def _clean(char):
    return char.replace("\ufe0f", "")


def set_map(mapping):
    global _pattern
    EMOJI.clear()
    EMOJI.update({_clean(k): v for k, v in mapping.items() if _clean(k)})
    if not EMOJI:
        _pattern = None
        return
    keys = sorted(EMOJI, key=len, reverse=True)
    body = "|".join(re.escape(k) for k in keys)
    # Never split a joined emoji (ZWJ sequence or skin tone).
    _pattern = re.compile(
        "(?<!\u200d)(?:" + body + ")\ufe0f?(?![\ufe0f\u200d\U0001F3FB-\U0001F3FF])"
    )


def _utf16(text):
    return len(text.encode("utf-16-le")) // 2


def _entities(text):
    found = []
    for match in _pattern.finditer(text):
        found.append(MessageEntity(
            type=MessageEntity.CUSTOM_EMOJI,
            offset=_utf16(text[:match.start()]),
            length=_utf16(match.group()),
            custom_emoji_id=EMOJI[_clean(match.group())],
        ))
        if len(found) >= MAX_ENTITIES:
            break
    return found


def _html(text):
    parts = _HTML_SKIP.split(text)
    for i in range(0, len(parts), 2):  # even indexes are plain text
        parts[i] = _pattern.sub(
            lambda m: f'<tg-emoji emoji-id="{html.escape(EMOJI[_clean(m.group())])}">'
                      f"{m.group()}</tg-emoji>",
            parts[i],
        )
    return "".join(parts)


def _markup(markup, bot):
    """Turns a button's leading emoji into a premium button icon."""
    if not isinstance(markup, InlineKeyboardMarkup):
        return markup
    rows = []
    for row in markup.inline_keyboard:
        new_row = []
        for button in row:
            match = _pattern.match(button.text)
            rest = button.text[match.end():].strip() if match else ""
            if match and rest and not button.copy_text:
                data = button.to_dict()
                data["text"] = rest
                data["icon_custom_emoji_id"] = EMOJI[_clean(match.group())]
                button = InlineKeyboardButton.de_json(data, bot)
            new_row.append(button)
        rows.append(new_row)
    return InlineKeyboardMarkup(rows)


class PremiumBot(ExtBot):
    """Adds premium emoji to everything the bot sends or edits."""

    async def _premium(self, method, field, entity_field, args, kwargs):
        plain = dict(kwargs)
        if _pattern is None:
            return await method(*args, **plain)

        fancy = dict(kwargs)
        value = fancy.get(field)
        if isinstance(value, str) and not fancy.get(entity_field):
            mode = fancy.get("parse_mode")
            if isinstance(mode, str) and mode.upper() == "HTML":
                fancy[field] = _html(value)
            elif not isinstance(mode, str):
                entities = _entities(value)
                if entities:
                    fancy[entity_field] = entities
        if fancy.get("reply_markup"):
            fancy["reply_markup"] = _markup(fancy["reply_markup"], self)

        try:
            return await method(*args, **fancy)
        except BadRequest as exc:
            if "not modified" in str(exc).lower():
                raise
            logger.warning("Premium emoji send failed, using normal emoji: %s", exc)
            return await method(*args, **plain)

    # The text/caption is passed by keyword by PTB's reply_* and edit_* shortcuts.
    async def send_message(self, chat_id, text, *args, **kwargs):
        if args:  # positional extras: send unchanged
            return await super().send_message(chat_id, text, *args, **kwargs)
        kwargs["text"] = text
        return await self._premium(super().send_message, "text", "entities",
                                   (chat_id,), kwargs)

    async def edit_message_text(self, text=None, *args, **kwargs):
        if text is not None:
            kwargs["text"] = text
        return await self._premium(super().edit_message_text, "text", "entities",
                                   args, kwargs)

    async def send_photo(self, chat_id, photo, caption=None, **kwargs):
        kwargs["caption"] = caption
        return await self._premium(super().send_photo, "caption", "caption_entities",
                                   (chat_id, photo), kwargs)

    async def send_video(self, chat_id, video, **kwargs):
        return await self._premium(super().send_video, "caption", "caption_entities",
                                   (chat_id, video), kwargs)

    async def send_animation(self, chat_id, animation, **kwargs):
        return await self._premium(super().send_animation, "caption", "caption_entities",
                                   (chat_id, animation), kwargs)

    async def send_document(self, chat_id, document, **kwargs):
        return await self._premium(super().send_document, "caption", "caption_entities",
                                   (chat_id, document), kwargs)


async def auto_react(update, context):
    """Big heart on /start, a random reaction on other messages."""
    message = update.effective_message
    if not message:
        return
    words = (message.text or "").split()
    is_start = bool(words) and words[0].split("@")[0].lower() == "/start"
    try:
        await message.set_reaction(
            START_REACTION if is_start else random.choice(REACTIONS),
            is_big=is_start,
        )
    except Exception as exc:  # reactions may be disabled in a group
        logger.debug("Reaction failed: %s", exc)


def dumps():
    return json.dumps(EMOJI, ensure_ascii=False)
