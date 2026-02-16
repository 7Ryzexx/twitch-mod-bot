from keep_alive import keep_alive
keep_alive()

import asyncio
import os
import time
from typing import Dict, Any

from aiogram import Bot, Dispatcher, F
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
from aiogram.filters import CommandStart, Command
from dotenv import load_dotenv

load_dotenv()

TOKEN = (os.getenv("BOT_TOKEN") or "").strip()
MOD_CHAT_ID = int(os.getenv("MOD_CHAT_ID", "0"))
COOLDOWN_SECONDS = int(os.getenv("COOLDOWN_SECONDS", "60"))  # антиспам: 1 заявка в минуту

if not TOKEN:
    raise SystemExit("❌ BOT_TOKEN не задан. Проверь .env (BOT_TOKEN=...)")

bot = Bot(TOKEN)
dp = Dispatcher()

# --- Память (без базы): состояние пользователя и антиспам ---
user_flow: Dict[int, Dict[str, Any]] = {}       # user_id -> {"type": "..."}
user_last_submit: Dict[int, float] = {}         # user_id -> timestamp


# --- Клавиатуры ---
def kb_entry() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🚨 Жалоба на зрителя", callback_data="flow:report_user")],
        [InlineKeyboardButton(text="🛡️ Жалоба на модера", callback_data="flow:report_mod")],
        [InlineKeyboardButton(text="📺 Жалоба на контент", callback_data="flow:report_content")],
        [InlineKeyboardButton(text="💡 Предложение", callback_data="flow:suggest")],
    ])

def kb_mod_actions(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(text="🟡 В работу", callback_data=f"mod:take:{user_id}"),
            InlineKeyboardButton(text="✅ Закрыто", callback_data=f"mod:close:{user_id}"),
        ],
        [
            InlineKeyboardButton(text="🟨 Уточнить", callback_data=f"mod:needinfo:{user_id}"),
        ]
    ])


def flow_name(flow_key: str) -> str:
    mapping = {
        "flow:report_user": "Жалоба на зрителя",
        "flow:report_mod": "Жалоба на модера",
        "flow:report_content": "Жалоба на контент",
        "flow:suggest": "Предложение",
    }
    return mapping.get(flow_key, flow_key)


def can_submit(user_id: int) -> int:
    """Возвращает 0 если можно, иначе сколько секунд ждать."""
    last = user_last_submit.get(user_id, 0)
    now = time.time()
    wait = int(COOLDOWN_SECONDS - (now - last))
    return max(0, wait)


# --- Команды ---
@dp.message(CommandStart())
async def start(message: Message):
    await message.answer(
        "Выбери тип обращения 👇\n\n"
        "После выбора просто напиши одним сообщением:\n"
        "• ник на Twitch (если есть)\n"
        "• что случилось / что предлагаешь\n"
        "• ссылки/таймкоды (если есть)",
        reply_markup=kb_entry()
    )

@dp.message(Command("chatid"))
async def chatid(message: Message):
    # Можно писать в группе модеров, чтобы узнать её ID
    await message.answer(f"chat_id этого чата: `{message.chat.id}`", parse_mode="Markdown")


# --- Выбор типа обращения ---
@dp.callback_query(F.data.startswith("flow:"))
async def choose_flow(cb: CallbackQuery):
    user_id = cb.from_user.id
    user_flow[user_id] = {"type": cb.data}

    tip = (
        "Ок. Теперь напиши обращение ОДНИМ сообщением.\n\n"
        "Рекомендую формат:\n"
        "• Twitch nick: ...\n"
        "• Суть: ...\n"
        "• Доказательства: ссылка/таймкод/клип (если есть)"
    )
    await cb.message.answer(f"**{flow_name(cb.data)}**\n\n{tip}", parse_mode="Markdown")
    await cb.answer()


# --- Приём текста от пользователя ---
@dp.message()
async def accept_text(message: Message):
    # Игнорим сообщения из мод-чата/групп: мы принимаем обращения только в личке бота
    if message.chat.type != "private":
        return

    user_id = message.from_user.id

    if user_id not in user_flow:
        await message.answer("Сначала нажми /start и выбери тип обращения 👇", reply_markup=kb_entry())
        return

    wait = can_submit(user_id)
    if wait > 0:
        await message.answer(f"Слишком часто. Подожди {wait} сек и попробуй снова.")
        return

    if MOD_CHAT_ID == 0:
        await message.answer("Бот включен ✅ Но MOD_CHAT_ID ещё не настроен (куда слать модерам).")
        return

    flow_key = user_flow[user_id]["type"]
    kind = flow_name(flow_key)

    username = message.from_user.username or "no_username"
    text = message.text or ""

    ticket_text = (
        "📩 **Новая заявка**\n\n"
        f"**Тип:** {kind}\n"
        f"**От:** @{username}\n"
        f"**TG ID:** {user_id}\n\n"
        f"**Текст:**\n{text}"
    )

    await bot.send_message(
        MOD_CHAT_ID,
        ticket_text,
        parse_mode="Markdown",
        reply_markup=kb_mod_actions(user_id)
    )

    user_last_submit[user_id] = time.time()
    user_flow.pop(user_id, None)

    await message.answer("Отправлено модераторам ✅")


# --- Действия модеров по кнопкам ---
async def safe_notify_user(user_id: int, text: str):
    try:
        await bot.send_message(user_id, text)
    except Exception:
        # если юзер закрыл чат/заблокировал бота — не падаем
        pass

@dp.callback_query(F.data.startswith("mod:take:"))
async def mod_take(cb: CallbackQuery):
    # Только из мод-чата
    if MOD_CHAT_ID != 0 and cb.message.chat.id != MOD_CHAT_ID:
        await cb.answer("Эти кнопки работают только в мод-чате.", show_alert=True)
        return

    user_id = int(cb.data.split(":")[2])

    await cb.message.edit_text(cb.message.text + "\n\n🟡 **Статус:** В работе", parse_mode="Markdown")
    await safe_notify_user(user_id, "Твою заявку взяли в работу 🟡")
    await cb.answer("Ок")

@dp.callback_query(F.data.startswith("mod:needinfo:"))
async def mod_needinfo(cb: CallbackQuery):
    if MOD_CHAT_ID != 0 and cb.message.chat.id != MOD_CHAT_ID:
        await cb.answer("Эти кнопки работают только в мод-чате.", show_alert=True)
        return

    user_id = int(cb.data.split(":")[2])

    await cb.message.edit_text(cb.message.text + "\n\n🟨 **Статус:** Нужны уточнения", parse_mode="Markdown")
    await safe_notify_user(user_id, "Нужны уточнения 🟨 Напиши детали/ссылку/таймкод в ответ этому боту (через /start и выбери тип заново).")
    await cb.answer("Ок")

@dp.callback_query(F.data.startswith("mod:close:"))
async def mod_close(cb: CallbackQuery):
    if MOD_CHAT_ID != 0 and cb.message.chat.id != MOD_CHAT_ID:
        await cb.answer("Эти кнопки работают только в мод-чате.", show_alert=True)
        return

    user_id = int(cb.data.split(":")[2])

    await cb.message.edit_text(cb.message.text + "\n\n✅ **Статус:** Закрыто", parse_mode="Markdown")
    await safe_notify_user(user_id, "Заявка обработана ✅")
    await cb.answer("Ок")


# --- Запуск ---
async def main():
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
