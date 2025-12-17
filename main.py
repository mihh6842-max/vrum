#!/usr/bin/env python3
# -- coding: utf-8 --

import logging
import asyncio
import os
import calendar
import json
import random
from datetime import datetime, date
from typing import Dict, Any, Tuple, List
import aiohttp

# ========== Настройка логирования ==========
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ========== Конфигурация бота ==========
BOT_TOKEN = "8282296291:AAGANeeTV7Kg9IW-rGfGWuRp45DLdmDfMaE"
GROUP_CHAT_ID = "-1003048087292"
API_BASE_URL = f"https://api.telegram.org/bot{BOT_TOKEN}"

# Файлы для сохранения заказов / использованных ID
PENDING_ORDERS_FILE = "pending_orders.json"
USED_ORDER_IDS_FILE = "used_order_ids.json"

# Состояния админов во время подтверждения/отклонения
admin_states: Dict[int, Dict[str, Any]] = {}

# Класс состояния заказа для каждого пользователя
class OrderState:
    def __init__(self):
        self.direction: str = None  # "moscow_kuznetsk" или "kuznetsk_moscow"
        self.volume: float = None
        self.weight: float = None
        self.pickup_address: str = None
        self.pickup_contact: str = None
        self.pickup_date: str = None  # dd.mm.yyyy
        self.delivery_address: str = None
        self.delivery_contact: str = None
        self.comment: str = None
        self.comment_media: List[Tuple[str, str]] = []  # list of (type, file_id)
        self.current_step: str = "start"
        self.current_month: int = datetime.now().month
        self.current_year: int = datetime.now().year
        self.username: str = None

# Сессии пользователей: user_id -> OrderState
user_sessions: Dict[int, OrderState] = {}

# ========== Утилиты для сохранения / загрузки заказов и ID ==========
def generate_unique_order_id() -> int:
    """Generate a unique 8-digit order ID that hasn't been used before"""
    try:
        if os.path.exists(USED_ORDER_IDS_FILE):
            with open(USED_ORDER_IDS_FILE, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                # привести к множеству int (на случай, если в файле строки)
                try:
                    used_ids = set(int(x) for x in loaded)
                except Exception:
                    used_ids = set(loaded)
        else:
            used_ids = set()

        while True:
            new_id = random.randint(10_000_000, 99_999_999)
            if new_id not in used_ids:
                used_ids.add(new_id)
                with open(USED_ORDER_IDS_FILE, "w", encoding="utf-8") as f:
                    json.dump(list(used_ids), f, ensure_ascii=False, indent=2)
                return new_id
    except Exception as e:
        logger.error(f"Order ID generation error: {e}")
        return int(datetime.now().timestamp() % 100000000)

def save_pending_order(order_id: int, user_id: int, state: OrderState):
    try:
        state_dict = {
            'direction': state.direction,
            'volume': state.volume,
            'weight': state.weight,
            'pickup_address': state.pickup_address,
            'pickup_contact': state.pickup_contact,
            'pickup_date': state.pickup_date,
            'delivery_address': state.delivery_address,
            'delivery_contact': state.delivery_contact,
            'comment': state.comment,
            # Преобразуем tuple -> list для сериализации
            'comment_media': [[t, fid] for t, fid in state.comment_media],
            'username': state.username
        }

        if os.path.exists(PENDING_ORDERS_FILE):
            with open(PENDING_ORDERS_FILE, "r", encoding="utf-8") as f:
                pending_orders = json.load(f)
        else:
            pending_orders = {}

        pending_orders[str(order_id)] = {
            'user_id': user_id,
            'state': state_dict
        }

        with open(PENDING_ORDERS_FILE, "w", encoding="utf-8") as f:
            json.dump(pending_orders, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"Error saving pending order: {e}")

def load_pending_order(order_id: int):
    try:
        if os.path.exists(PENDING_ORDERS_FILE):
            with open(PENDING_ORDERS_FILE, "r", encoding="utf-8") as f:
                pending_orders = json.load(f)
            return pending_orders.get(str(order_id))
        return None
    except Exception as e:
        logger.error(f"Error loading pending order: {e}")
        return None

def remove_pending_order(order_id: int):
    try:
        if os.path.exists(PENDING_ORDERS_FILE):
            with open(PENDING_ORDERS_FILE, "r", encoding="utf-8") as f:
                pending_orders = json.load(f)

            if str(order_id) in pending_orders:
                del pending_orders[str(order_id)]
                with open(PENDING_ORDERS_FILE, "w", encoding="utf-8") as f:
                    json.dump(pending_orders, f, ensure_ascii=False, indent=2)
    except Exception as e:
        logger.error(f"Error removing pending order: {e}")

# ========== Клавиатуры (inline) ==========
def get_calendar_keyboard(month: int, year: int, direction: str) -> Dict:
    """Возвращает inline-клавиатуру календаря для выбора даты.
       Рабочие дни зависят от направления."""
    cal = calendar.monthcalendar(year, month)
    month_name = calendar.month_name[month]

    # Определяем рабочие дни для каждого направления (weekday: Пн=0..Вс=6)
    allowed_days = {
        "moscow_kuznetsk": [0, 6],  # Понедельник и Воскресенье
        "kuznetsk_moscow": [3, 4]   # Четверг и Пятница
    }.get(direction, [])

    kb = []
    kb.append([{"text": f"{month_name} {year}", "callback_data": "ignore"}])

    # Заголовок дней недели
    week_days = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
    kb.append([{"text": d, "callback_data": "ignore"} for d in week_days])

    for week in cal:
        row = []
        for i, day in enumerate(week):
            if day == 0:
                row.append({"text": " ", "callback_data": "ignore"})
            else:
                dt = date(year, month, day)
                dow = dt.weekday()
                # Доступна только если не в прошлом и в allowed_days
                if dt >= date.today() and dow in allowed_days:
                    row.append({
                        "text": str(day),
                        "callback_data": f"date_{year}_{month}_{day}"
                    })
                else:
                    row.append({"text": " ", "callback_data": "ignore"})
        kb.append(row)

    # Навигация месяцев
    kb.append([
        {"text": "‹ Пред", "callback_data": f"prev_month_{year}_{month}"},
        {"text": "След ›", "callback_data": f"next_month_{year}_{month}"}
    ])

    return {"inline_keyboard": kb}

def get_start_keyboard() -> Dict:
    return {"inline_keyboard": [
        [{"text": "Москва→Кузнецк", "callback_data": "direction_moscow_kuznetsk"}],
        [{"text": "Кузнецк→Москва", "callback_data": "direction_kuznetsk_moscow"}]
    ]}

def get_confirm_keyboard() -> Dict:
    return {"inline_keyboard": [
        [{"text": "Добавить комментарий", "callback_data": "add_comment"}],
        [{"text": "Оформить заказ", "callback_data": "confirm_order"}],
        [{"text": "Отменить", "callback_data": "cancel_order"}]
    ]}

def get_comment_keyboard() -> Dict:
    return {"inline_keyboard": [
        [{"text": "Пропустить", "callback_data": "skip_comment"}],
        [{"text": "Отменить", "callback_data": "cancel_order"}]
    ]}

def get_admin_keyboard(order_id: int) -> Dict:
    # Четыре кнопки: Подтвердить, Подтвердить с комментарием, Отклонить, Отклонить с комментарием
    return {"inline_keyboard": [
        [
            {"text": "✅ Подтвердить", "callback_data": f"admin_confirm_{order_id}"},
            {"text": "✅ Подтвердить💬", "callback_data": f"admin_confirm_comment_{order_id}"}
        ],
        [
            {"text": "❌ Отклонить", "callback_data": f"admin_reject_{order_id}"},
            {"text": "❌ Отклонить💬", "callback_data": f"admin_reject_comment_{order_id}"}
        ]
    ]}

def get_admin_confirm_keyboard(order_id: int) -> Dict:
    # Кнопки при запросе комментария: можно пропустить (тогда подтвердится без текста) или вернуться назад
    return {"inline_keyboard": [
        [{"text": "Пропустить и подтвердить", "callback_data": f"admin_confirm_{order_id}"}],
        [{"text": "↩️ Назад", "callback_data": f"admin_back_{order_id}"}]
    ]}

def get_admin_reject_keyboard(order_id: int) -> Dict:
    # Кнопки при запросе причины отклонения: можно пропустить (тогда отклонится без текста) или вернуться назад
    return {"inline_keyboard": [
        [{"text": "Пропустить и отклонить", "callback_data": f"admin_reject_{order_id}"}],
        [{"text": "↩️ Назад", "callback_data": f"admin_back_{order_id}"}]
    ]}

def get_status_keyboard(order_id: int, status: str) -> Dict:
    status_text = "✅ ПОДТВЕРЖДЕНО" if status == "confirmed" else "❌ ОТКЛОНЕНО"
    return {"inline_keyboard": [
        [{"text": status_text, "callback_data": "ignore"}]
    ]}

# ========== Форматирование сообщения о заказе ==========
def format_order_message(state: OrderState, order_id: int = None) -> str:
    dir_text = "Москва → Кузнецк" if state.direction == "moscow_kuznetsk" else "Кузнецк → Москва"
    parts = []
    if order_id:
        parts.append(f"📦 Заявка на логистику\n🆔 Заказ №{order_id}")
    else:
        parts.append("📦 Заявка на логистику")
    parts.append(f"📍 Направление: {dir_text}")
    parts.append(f"📏 Объем: {state.volume} м³" if state.volume is not None else "📏 Объем: —")
    parts.append(f"⚖️ Масса: {state.weight} кг" if state.weight is not None else "⚖️ Масса: —")
    parts.append(f"🏠 Адрес загрузки: {state.pickup_address or '—'}")
    parts.append(f"📞 Контакт загрузки: {state.pickup_contact or '—'}")
    parts.append(f"📅 Дата загрузки: {state.pickup_date or '—'}")
    parts.append(f"🏠 Адрес выгрузки: {state.delivery_address or '—'}")
    parts.append(f"📞 Контакт выгрузки: {state.delivery_contact or '—'}")
    if state.comment:
        parts.append(f"💬 Комментарий: {state.comment}")
    return "\n".join(parts)

# ========== HTTP запросы к Telegram API ==========
async def send_message(chat_id:int, text:str, reply_markup:Dict=None) -> Dict:
    url = f"{API_BASE_URL}/sendMessage"
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    if reply_markup:
        # Telegram API корректно принимает JSON-вложение, но на всякий случай сериализуем
        payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    async with aiohttp.ClientSession() as s:
        async with s.post(url, json=payload) as r:
            return await r.json()

async def edit_message(chat_id:int, message_id:int, text:str, reply_markup:Dict=None) -> Dict:
    url = f"{API_BASE_URL}/editMessageText"
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "HTML"
    }
    if reply_markup:
        payload["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
    async with aiohttp.ClientSession() as s:
        async with s.post(url, json=payload) as r:
            return await r.json()

async def delete_message(chat_id: int, message_id: int) -> Dict:
    url = f"{API_BASE_URL}/deleteMessage"
    payload = {"chat_id": chat_id, "message_id": message_id}
    async with aiohttp.ClientSession() as s:
        async with s.post(url, json=payload) as r:
            return await r.json()

async def send_photo(chat_id: int, photo: str, caption: str = None) -> Dict:
    url = f"{API_BASE_URL}/sendPhoto"
    payload = {"chat_id": chat_id, "photo": photo}
    if caption:
        payload["caption"] = caption
    async with aiohttp.ClientSession() as s:
        async with s.post(url, json=payload) as r:
            return await r.json()

async def send_voice(chat_id: int, voice: str, caption: str = None) -> Dict:
    url = f"{API_BASE_URL}/sendVoice"
    payload = {"chat_id": chat_id, "voice": voice}
    if caption:
        payload["caption"] = caption
    async with aiohttp.ClientSession() as s:
        async with s.post(url, json=payload) as r:
            return await r.json()

async def answer_callback_query(cb_id:str, text:str=None) -> Dict:
    url = f"{API_BASE_URL}/answerCallbackQuery"
    payload = {"callback_query_id": cb_id}
    if text:
        payload["text"] = text
    async with aiohttp.ClientSession() as s:
        async with s.post(url, json=payload) as r:
            return await r.json()

# ========== Обработчики логики бота ==========
async def handle_start_command(user_id:int, chat_id:int, username: str = None):
    user_sessions[user_id] = OrderState()
    if username:
        user_sessions[user_id].username = username
        mention = f"@{username}"
    else:
        mention = "пользователь"
    start_text = (f"{mention}, добро пожаловать в наш сервис доставки!\n"
                  f"По всем вопросам можете написать нам: @mebelsea\n\n"
                  f"Выберите направление доставки:")
    await send_message(chat_id, start_text, get_start_keyboard())

async def handle_direction_selection(user_id:int, chat_id:int, msg_id:int, direction:str):
    if user_id not in user_sessions:
        user_sessions[user_id] = OrderState()
    st = user_sessions[user_id]
    st.direction = direction
    st.current_step = "volume"
    txt = "Москва→Кузнецк" if direction == "moscow_kuznetsk" else "Кузнецк→Москва"
    await edit_message(chat_id, msg_id, f"📍 Направление: {txt}\nВведите объём (м³):")

async def handle_text_input(user_id:int, chat_id:int, text:str):
    if user_id not in user_sessions:
        await send_message(chat_id, "❌ Сессия истекла. Отправьте /start")
        return
    st = user_sessions[user_id]
    try:
        if st.current_step == "volume":
            v = float(text.replace(',', '.')); assert v > 0
            st.volume = v; st.current_step = "weight"
            await send_message(chat_id, "⚖️ Введите массу (кг):")
        elif st.current_step == "weight":
            w = float(text.replace(',', '.')); assert w > 0
            st.weight = w; st.current_step = "pickup_address"
            await send_message(chat_id, "🏠 Адрес загрузки:")
        elif st.current_step == "pickup_address":
            st.pickup_address = text; st.current_step = "pickup_contact"
            await send_message(chat_id, "📞 Телефон загрузки:")
        elif st.current_step == "pickup_contact":
            st.pickup_contact = text; st.current_step = "pickup_date"
            kb = get_calendar_keyboard(st.current_month, st.current_year, st.direction)
            await send_message(chat_id, "📅 Выберите дату:", kb)
        elif st.current_step == "delivery_address":
            st.delivery_address = text; st.current_step = "delivery_contact"
            await send_message(chat_id, "📞 Телефон выгрузки:")
        elif st.current_step == "delivery_contact":
            st.delivery_contact = text; st.current_step = "confirmation"
            out = format_order_message(st)
            out += "\n\n✅ Проверьте и подтвердите:"
            await send_message(chat_id, out, get_confirm_keyboard())
        elif st.current_step == "comment":
            st.comment = text; st.current_step = "confirmation"
            out = format_order_message(st)
            out += "\n\n✅ Проверьте и подтвердите:"
            await send_message(chat_id, out, get_confirm_keyboard())
        else:
            await send_message(chat_id, "❌ Ошибка, отправьте /start")
    except Exception:
        await send_message(chat_id, "❌ Некорректное значение. Попробуйте ещё раз.")

async def handle_date_selection(user_id:int, chat_id:int, msg_id:int, y:int, m:int, d:int):
    if user_id not in user_sessions: return
    st = user_sessions[user_id]
    st.pickup_date = f"{d:02d}.{m:02d}.{y}"
    st.current_step = "delivery_address"
    await edit_message(chat_id, msg_id, f"📅 Дата: {st.pickup_date}\n🏠 Адрес выгрузки:")

async def handle_month_navigation(user_id:int, chat_id:int, msg_id:int, nav:str, y:int, m:int):
    if user_id not in user_sessions: return
    st = user_sessions[user_id]
    if nav == "prev":
        if m == 1:
            st.current_month = 12
            st.current_year = y - 1
        else:
            st.current_month = m - 1
            st.current_year = y
    else:
        if m == 12:
            st.current_month = 1
            st.current_year = y + 1
        else:
            st.current_month = m + 1
            st.current_year = y
    kb = get_calendar_keyboard(st.current_month, st.current_year, st.direction)
    await edit_message(chat_id, msg_id, "📅 Выберите дату:", kb)

async def handle_add_comment(user_id:int, chat_id:int, msg_id:int):
    st = user_sessions.get(user_id)
    if not st: return
    st.current_step = "comment"
    await edit_message(chat_id, msg_id, "💬 Введите комментарий (текст, фото или голосовое сообщение):", get_comment_keyboard())

async def handle_skip_comment(user_id:int, chat_id:int, msg_id:int):
    st = user_sessions.get(user_id)
    if not st: return
    st.current_step = "confirmation"
    out = format_order_message(st)
    out += "\n\n✅ Проверьте и подтвердите:"
    await edit_message(chat_id, msg_id, out, get_confirm_keyboard())

async def handle_order_confirmation(user_id:int, chat_id:int, msg_id:int):
    if user_id not in user_sessions: return
    st = user_sessions[user_id]
    oid = generate_unique_order_id()

    # Формируем сообщение для админ-группы
    user_mention = f"@{st.username}" if st.username else f"Пользователь (ID: {user_id})"
    admin_msg = format_order_message(st, oid) + f"\n\n👤 Пользователь: {user_mention}"

    admin_message = await send_message(int(GROUP_CHAT_ID), admin_msg, get_admin_keyboard(oid))

    # Сохраняем заказ как pending
    save_pending_order(oid, user_id, st)

    # Отправляем медиафайлы отдельным сообщениям (если есть)
    if st.comment_media:
        media_message = f"📎 Медиафайлы для заказа №{oid}:"
        await send_message(int(GROUP_CHAT_ID), media_message)
        for media_type, file_id in st.comment_media:
            try:
                if media_type == "photo":
                    await send_photo(int(GROUP_CHAT_ID), file_id, f"Фото для заказа №{oid}")
                elif media_type == "voice":
                    await send_voice(int(GROUP_CHAT_ID), file_id, f"Голосовое сообщение для заказа №{oid}")
            except Exception as e:
                logger.error(f"Ошибка при отправке медиафайла: {e}")
                await send_message(int(GROUP_CHAT_ID), f"❌ Ошибка при отправке медиафайла для заказа №{oid}")

    await edit_message(chat_id, msg_id, f"✅ Заказ №{oid} оформлен и отправлен на модерацию!")
    # Удаляем сессию пользователя
    if user_id in user_sessions:
        del user_sessions[user_id]

async def handle_order_cancellation(user_id:int, chat_id:int, msg_id:int):
    user_sessions.pop(user_id, None)
    await edit_message(chat_id, msg_id, "❌ Заказ отменён.")

# ========== Обработка действий администратора (в группе) ==========
async def handle_admin_confirmation_request(chat_id:int, msg_id:int, oid:int, admin_id: int):
    # Запускаем режим ввода комментария — админ может прислать текст чтобы сразу подтвердить,
    # либо нажать "Пропустить и подтвердить" (callback), либо "Назад".
    admin_states[admin_id] = {"action": "confirm", "order_id": oid, "original_msg_id": msg_id}
    await send_message(chat_id, f"✍️ Введите комментарий для подтверждения заказа №{oid} (отправьте сообщение — и заказ подтвердится сразу, или нажмите кнопку ниже чтобы пропустить):", get_admin_confirm_keyboard(oid))

async def handle_admin_rejection_request(chat_id:int, msg_id:int, oid:int, admin_id: int):
    # Режим ввода причины отклонения — админ может прислать текст чтобы сразу отклонить,
    # либо нажать "Пропустить и отклонить" (callback), либо "Назад".
    admin_states[admin_id] = {"action": "reject", "order_id": oid, "original_msg_id": msg_id}
    await send_message(chat_id, f"✍️ Введите причину отклонения заказа №{oid} (отправьте сообщение — и заказ будет отклонён сразу, или нажмите кнопку ниже чтобы пропустить):", get_admin_reject_keyboard(oid))

async def handle_admin_back(chat_id:int, msg_id:int, oid:int, admin_id: int):
    # Возвращаемся к исходному сообщению заказа (обычно в группе)
    if admin_id in admin_states:
        del admin_states[admin_id]

    order_data = load_pending_order(oid)
    if not order_data:
        await edit_message(chat_id, msg_id, f"❌ Заказ №{oid} не найден или уже обработан.")
        return

    st = OrderState()
    for key, value in order_data['state'].items():
        # Восстановим comment_media как список кортежей
        if key == "comment_media" and value:
            st.comment_media = [(t, fid) for t, fid in value]
        else:
            setattr(st, key, value)

    user_mention = f"@{st.username}" if st.username else f"Пользователь (ID: {order_data['user_id']})"
    admin_msg = format_order_message(st, oid) + f"\n\n👤 Пользователь: {user_mention}"
    await edit_message(chat_id, msg_id, admin_msg, get_admin_keyboard(oid))

async def handle_admin_confirm_final(chat_id:int, msg_id:int, oid:int, admin_id: int, admin_message: str = None):
    order_data = load_pending_order(oid)
    if not order_data:
        await edit_message(chat_id, msg_id, f"❌ Заказ №{oid} не найден или уже обработан.")
        return

    user_id = order_data['user_id']
    st = OrderState()
    for key, value in order_data['state'].items():
        if key == "comment_media" and value:
            st.comment_media = [(t, fid) for t, fid in value]
        else:
            setattr(st, key, value)

    user_mention = f"@{st.username}" if st.username else f"Пользователь (ID: {user_id})"
    admin_msg = format_order_message(st, oid) + f"\n\n👤 Пользователь: {user_mention}"
    if admin_message:
        admin_msg += f"\n\n💬 Комментарий администратора: {admin_message}"
    admin_msg += "\n\n✅ ПОДТВЕРЖДЕНО АДМИНИСТРАТОРОМ"

    await edit_message(chat_id, msg_id, admin_msg, get_status_keyboard(oid, "confirmed"))

    # Отправляем уведомление пользователю
    msg = (f"✅ Заказ №{oid} подтверждён!\n\n" + format_order_message(st, oid))
    if admin_message:
        msg += f"\n\n💬 Комментарий администратора: {admin_message}"
    msg += "\n\n🎉 Менеджер скоро свяжется."
    await send_message(user_id, msg)

    remove_pending_order(oid)
    if admin_id in admin_states:
        del admin_states[admin_id]

async def handle_admin_reject_final(chat_id:int, msg_id:int, oid:int, admin_id: int, admin_message: str = None):
    order_data = load_pending_order(oid)
    if not order_data:
        await edit_message(chat_id, msg_id, f"❌ Заказ №{oid} не найден или уже обработан.")
        return

    user_id = order_data['user_id']
    st = OrderState()
    for key, value in order_data['state'].items():
        if key == "comment_media" and value:
            st.comment_media = [(t, fid) for t, fid in value]
        else:
            setattr(st, key, value)

    user_mention = f"@{st.username}" if st.username else f"Пользователь (ID: {user_id})"
    admin_msg = format_order_message(st, oid) + f"\n\n👤 Пользователь: {user_mention}"
    if admin_message:
        admin_msg += f"\n\n📝 Причина отклонения: {admin_message}"
    admin_msg += "\n\n❌ ОТКЛОНЕНО АДМИНИСТРАТОРОМ"

    await edit_message(chat_id, msg_id, admin_msg, get_status_keyboard(oid, "rejected"))

    # Уведомление пользователю
    msg = (f"❌ Заказ №{oid} отклонён.\n\n" + format_order_message(st, oid))
    if admin_message:
        msg += f"\n\n📝 Причина отклонения: {admin_message}"
    await send_message(user_id, msg)

    remove_pending_order(oid)
    if admin_id in admin_states:
        del admin_states[admin_id]

# ========== Основной обработчик апдейтов ==========
async def process_update(update:Dict[str,Any]):
    try:
        if "message" in update:
            msg = update["message"]
            uid = msg["from"]["id"]
            cid = msg["chat"]["id"]

            # Если админ в состоянии ввода комментария/причины (только в группе)
            if uid in admin_states and str(cid) == str(GROUP_CHAT_ID):
                admin_state = admin_states[uid]
                order_id = admin_state["order_id"]

                if "text" in msg:
                    admin_message = msg["text"]
                    if admin_state["action"] == "confirm":
                        # Если админ написал текст — сразу подтверждаем с этим текстом
                        await handle_admin_confirm_final(cid, admin_state["original_msg_id"], order_id, uid, admin_message)
                        # удалить текст админа (чтобы чат не засорялся)
                        await delete_message(cid, msg["message_id"])
                    elif admin_state["action"] == "reject":
                        # Админ написал причину — сразу отклоняем
                        await handle_admin_reject_final(cid, admin_state["original_msg_id"], order_id, uid, admin_message)
                        await delete_message(cid, msg["message_id"])
                return

            # Сохраняем username, если есть
            username = msg["from"].get("username")
            if uid not in user_sessions:
                user_sessions[uid] = OrderState()
            if username:
                user_sessions[uid].username = username

            # Фото в комментарии
            if "photo" in msg and user_sessions.get(uid) and user_sessions[uid].current_step == "comment":
                fid = msg["photo"][-1]["file_id"]
                user_sessions[uid].comment_media.append(("photo", fid))
                await send_message(cid, "✅ Фото принято, введите ещё или подтвердите:", get_comment_keyboard())
                return

            # Voice в комментарии
            if "voice" in msg and user_sessions.get(uid) and user_sessions[uid].current_step == "comment":
                fid = msg["voice"]["file_id"]
                user_sessions[uid].comment_media.append(("voice", fid))
                await send_message(cid, "✅ Голос принято, введите ещё или подтвердите:", get_comment_keyboard())
                return

            if "text" in msg:
                txt = msg["text"]
                if txt == "/start":
                    await handle_start_command(uid, cid, username)
                else:
                    await handle_text_input(uid, cid, txt)

        elif "callback_query" in update:
            cb = update["callback_query"]
            uid = cb["from"]["id"]
            cid = cb["message"]["chat"]["id"]
            mid = cb["message"]["message_id"]

            # Сохраняем username если есть
            username = cb["from"].get("username")
            if uid not in user_sessions:
                user_sessions[uid] = OrderState()
            if username:
                user_sessions[uid].username = username

            await answer_callback_query(cb["id"])
            d = cb["data"]
            if d == "ignore":
                return

            # Обрабатывать более специфичные префиксы раньше
            if d.startswith("admin_confirm_comment_"):
                oid = int(d.replace("admin_confirm_comment_", ""))
                await handle_admin_confirmation_request(cid, mid, oid, uid)
            elif d.startswith("admin_reject_comment_"):
                oid = int(d.replace("admin_reject_comment_", ""))
                await handle_admin_rejection_request(cid, mid, oid, uid)
            elif d.startswith("admin_confirm_"):
                # immediate confirm (no comment)
                oid_str = d.replace("admin_confirm_", "")
                try:
                    oid = int(oid_str)
                except:
                    return
                # Если админ в режиме ввода комментария — используем оригинальное message_id
                target_mid = mid
                if uid in admin_states and admin_states[uid].get("order_id") == oid:
                    target_mid = admin_states[uid].get("original_msg_id", mid)
                await handle_admin_confirm_final(cid, target_mid, oid, uid, None)
            elif d.startswith("admin_reject_"):
                # immediate reject (no comment)
                oid_str = d.replace("admin_reject_", "")
                try:
                    oid = int(oid_str)
                except:
                    return
                target_mid = mid
                if uid in admin_states and admin_states[uid].get("order_id") == oid:
                    target_mid = admin_states[uid].get("original_msg_id", mid)
                await handle_admin_reject_final(cid, target_mid, oid, uid, None)
            elif d.startswith("admin_back_"):
                oid = int(d.replace("admin_back_", ""))
                # Если админ в режиме ввода — вернуть исходное message_id, иначе использовать mid
                target_mid = mid
                if uid in admin_states and admin_states[uid].get("order_id") == oid:
                    target_mid = admin_states[uid].get("original_msg_id", mid)
                await handle_admin_back(cid, target_mid, oid, uid)
            elif d == "direction_moscow_kuznetsk" or d == "direction_kuznetsk_moscow":
                # эти значения обрабатываются выше в части direction_, но оставлени на всякий случай
                await handle_direction_selection(uid, cid, mid, d.replace("direction_", ""))
            elif d.startswith("date_"):
                _, yy, mm, dd = d.split("_")
                await handle_date_selection(uid, cid, mid, int(yy), int(mm), int(dd))
            elif d.startswith("prev_month_") or d.startswith("next_month_"):
                p = d.split("_")
                nav = "prev" if p[0] == "prev" else "next"
                await handle_month_navigation(uid, cid, mid, nav, int(p[2]), int(p[3]))
            elif d == "add_comment":
                await handle_add_comment(uid, cid, mid)
            elif d == "skip_comment":
                await handle_skip_comment(uid, cid, mid)
            elif d == "confirm_order":
                await handle_order_confirmation(uid, cid, mid)
            elif d == "cancel_order":
                await handle_order_cancellation(uid, cid, mid)

    except Exception as e:
        logger.error(f"Processing error: {e}")

# Получение обновлений (long polling)
async def get_updates(offset:int=0) -> Dict:
    url = f"{API_BASE_URL}/getUpdates"
    params = {"offset": offset, "timeout": 30}
    async with aiohttp.ClientSession() as s:
        async with s.get(url, params=params) as r:
            return await r.json()

# Главный цикл
async def main():
    logger.info("Bot started")
    offset = 0
    while True:
        try:
            res = await get_updates(offset)
            if res.get("ok"):
                for u in res.get("result", []):
                    await process_update(u)
                    offset = u["update_id"] + 1
            await asyncio.sleep(1)
        except Exception as e:
            logger.error(f"Loop error: {e}")
            await asyncio.sleep(5)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Stopped by user")
    except Exception as e:
        logger.error(f"Fatal: {e}")