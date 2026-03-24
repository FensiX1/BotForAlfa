import re
import json
from datetime import datetime, timedelta
from random import randint,choice
from pathlib import Path
from typing import Optional

import aiosqlite
from aiogram import Router, types, F
from aiogram.filters import CommandStart, Command, or_f, StateFilter
from aiogram.types import FSInputFile, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import StatesGroup, State

from keyboards import reply
from logs.logger_config import logger

user_private_router = Router()

# ----------------------------
# SQLite config
# ----------------------------
PROJECT_ROOT = Path(__file__).resolve().parents[1]
MEDIA_DIR = PROJECT_ROOT / "Пикчи"
DB_PATH = PROJECT_ROOT / "BaseOtchets.sqlite3"


async def connect_to_db() -> aiosqlite.Connection:
    conn = await aiosqlite.connect(DB_PATH)
    conn.row_factory = aiosqlite.Row
    await init_db(conn)
    return conn


async def init_db(conn: aiosqlite.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY,
            username TEXT NOT NULL
        )
        """
    )


    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_vfm (
            user_id INTEGER PRIMARY KEY,
            file_id TEXT,
            updated_at TEXT
        )
        """
    )


    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS day_reports (
            user_id INTEGER NOT NULL,
            date TEXT NOT NULL, -- ISO: YYYY-MM-DD
            time REAL NOT NULL,
            stars INTEGER NOT NULL,
            ended INTEGER NOT NULL,
            quest INTEGER NOT NULL,
            transfer TEXT NOT NULL, -- JSON string
            sell INTEGER NOT NULL,
            bot INTEGER NOT NULL, -- 0/1
            advice INTEGER NOT NULL, -- 0/1
            PRIMARY KEY (user_id, date),
            FOREIGN KEY (user_id) REFERENCES users(id)
        )
        """
    )

    try:
        cur = await conn.execute("PRAGMA table_info(day_reports)")
        cols = await cur.fetchall()
        await cur.close()

        time_col = next((c for c in cols if c["name"] == "time"), None)
        if time_col and str(time_col["type"]).upper() != "REAL":
            logger.warning(None, extra={"action": f"migrate day_reports.time {time_col['type']} -> REAL"})
            await conn.execute("ALTER TABLE day_reports RENAME TO day_reports_old")

            await conn.execute(
                """
                CREATE TABLE day_reports (
                    user_id INTEGER NOT NULL,
                    date TEXT NOT NULL,
                    time REAL NOT NULL,
                    stars INTEGER NOT NULL,
                    ended INTEGER NOT NULL,
                    quest INTEGER NOT NULL,
                    transfer TEXT NOT NULL,
                    sell INTEGER NOT NULL,
                    bot INTEGER NOT NULL,
                    advice INTEGER NOT NULL,
                    PRIMARY KEY (user_id, date),
                    FOREIGN KEY (user_id) REFERENCES users(id)
                )
                """
            )

            await conn.execute(
                """
                INSERT INTO day_reports (user_id, date, time, stars, ended, quest, transfer, sell, bot, advice)
                SELECT user_id, date, CAST(time AS REAL), stars, ended, quest, transfer, sell, bot, advice
                FROM day_reports_old
                """
            )

            await conn.execute("DROP TABLE day_reports_old")
    except Exception as e:
        logger.error(None, extra={"action": f"init_db migrate error: {e}"})

    await conn.commit()


# ----------------------------
# VFM screenshot storage 
# ----------------------------
async def set_vfm_file_id(user_id: int, file_id: str) -> None:
    conn = await connect_to_db()
    try:
        await conn.execute(
            "INSERT INTO user_vfm (user_id, file_id, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET file_id=excluded.file_id, updated_at=excluded.updated_at",
            (user_id, file_id, datetime.utcnow().isoformat()),
        )
        await conn.commit()
    finally:
        await conn.close()


async def get_vfm_file_id(user_id: int) -> Optional[str]:
    conn = await connect_to_db()
    try:
        cur = await conn.execute("SELECT file_id FROM user_vfm WHERE user_id = ?", (user_id,))
        row = await cur.fetchone()
        await cur.close()
        return row["file_id"] if row and row["file_id"] else None
    finally:
        await conn.close()


async def clear_vfm_file_id(user_id: int) -> None:
    conn = await connect_to_db()
    try:
        await conn.execute("DELETE FROM user_vfm WHERE user_id = ?", (user_id,))
        await conn.commit()
    finally:
        await conn.close()


def dt_to_iso(d: datetime) -> str:
    return d.date().isoformat()


def format_hours(h: float) -> str:
    if abs(h - round(h)) > 1e-9:
        return f"{h:g} часа"
    n = int(round(h))
    if n == 1:
        return "1 час"
    if n in (2, 3, 4):
        return f"{n} часа"
    return f"{n} часов"


# ----------------------------
# Edit-mode helpers
# ----------------------------
async def set_edit_mode(state: FSMContext, field: str) -> None:
    """
    Помечаем, что пользователь редактирует ровно одно поле.
    После ввода значения мы НЕ продолжаем цепочку сценария, а возвращаем меню (kbd1).
    """
    await state.update_data(edit_mode=True, edit_field=field)


async def pop_edit_mode(state: FSMContext) -> tuple[bool, str | None]:
    """
    Забираем (и сбрасываем) флаг edit_mode, чтобы он не залипал.
    """
    data = await state.get_data()
    edit_mode = bool(data.get("edit_mode"))
    edit_field = data.get("edit_field")
    if edit_mode:
        await state.update_data(edit_mode=False, edit_field=None)
    return edit_mode, edit_field


class Form(StatesGroup):
    time = State()  
    stars = State()
    closed_clients = State()
    question_clients = State()
    screenshot = State()  
    sell = State()
    name = State()
    rename = State()


user_reports: dict[int, "DayReport"] = {}


def get_user_report(user_id: int) -> "DayReport":
    if user_id not in user_reports:
        user_reports[user_id] = DayReport()
    return user_reports[user_id]


class DayReport:
    def __init__(self):
        self.date: Optional[datetime] = None
        self.time: Optional[float] = None
        self.stars: Optional[int] = None
        self.end: Optional[int] = None
        self.quest: Optional[int] = None
        self.transfer = {
            "Комплаенс": 0,
            "Арест": 0,
            "Инвестиции": 0,
            "Удержание КК": 0,
            "Удержание ДК": 0,
            "Х5": 0,
            "ВинБек": 0,
            "Взыскание": 0,
            "Доставка": 0,
            "Ипотека": 0,
            "Альфа Онли": 0,
            "Претензии": 0,
            "ФизЮр": 0,
            "МВНО": 0,
        }
        self.ukd = {"Озвучка продаж": 0}  
        self.bot: Optional[bool] = None
        self.advice: Optional[bool] = None

    def set_transfer(self, transfer: str):
        self.transfer[transfer] += 1

    def remove_transfer(self, transfer: str):
        if self.transfer.get(transfer, 0) > 0:
            self.transfer[transfer] -= 1

    @property
    def sell(self) -> int:
        return int(self.ukd.get("Озвучка продаж", 0))

    @sell.setter
    def sell(self, value: int) -> None:
        self.ukd["Озвучка продаж"] = max(0, int(value))

    def dic_for_db(self) -> dict:
        return {
            "date": dt_to_iso(self.date) if self.date else None,
            "time": self.time,
            "stars": self.stars,
            "ended": self.end,
            "quest": self.quest,
            "transfer": {k: v for k, v in self.transfer.items() if v != 0},
            "sell": self.sell,
            "bot": int(bool(self.bot)) if self.bot is not None else None,
            "advice": int(bool(self.advice)) if self.advice is not None else None,
        }


# ----------------------------
# Handlers
# ----------------------------
@user_private_router.message(CommandStart())
async def start_cmd(message: types.Message, state: FSMContext):
    logger.info(None, extra={"user_id": message.from_user.id, "action": "start_cmd"})
    await message.answer("Напиши своё ФИО, оно будет использовано в отчёте")
    await state.set_state(Form.name)


@user_private_router.message(StateFilter(Form.name))
async def set_name(message: types.Message, state: FSMContext):
    conn = None
    try:
        conn = await connect_to_db()
        await conn.execute(
            """
            INSERT INTO users (id, username) VALUES (?, ?)
            ON CONFLICT(id) DO UPDATE SET username=excluded.username
            """,
            (message.from_user.id, message.text.strip()),
        )
        await conn.commit()
        logger.info(None, extra={"user_id": message.from_user.id, "action": f"set_name {message.text}"})
        await message.answer("Имя сохранено ✅", reply_markup=reply.kbd1)
        await state.clear()
    except Exception as e:
        logger.error(None, extra={"user_id": message.from_user.id, "action": f"set_name error: {e}"})
        await message.answer("Не смог сохранить имя. Попробуй ещё раз.", reply_markup=reply.kbd1)
    finally:
        if conn:
            await conn.close()


@user_private_router.message(StateFilter(Form.rename))
async def rename_user(message: types.Message, state: FSMContext):
    conn = None
    try:
        conn = await connect_to_db()
        await conn.execute(
            """
            INSERT INTO users (id, username) VALUES (?, ?)
            ON CONFLICT(id) DO UPDATE SET username=excluded.username
            """,
            (message.from_user.id, message.text.strip()),
        )
        await conn.commit()
        logger.info(None, extra={"user_id": message.from_user.id, "action": f"rename_user {message.text}"})
        await message.answer(f"Имя пользователя изменено на: {message.text.strip()}", reply_markup=reply.kbd1)
    except Exception as e:
        logger.error(None, extra={"user_id": message.from_user.id, "action": f"rename_user error: {e}"})
        await message.answer("Не смог изменить имя. Попробуй ещё раз.", reply_markup=reply.kbd1)
    finally:
        if conn:
            await conn.close()
        await state.clear()


hand1 = {"меню", "menu"}


@user_private_router.message(or_f(F.text.lower().in_(hand1), Command("menu")))
async def menu_cmd(message: types.Message, state: FSMContext):
    await state.clear()
    logger.info(None, extra={"user_id": message.from_user.id, "action": "menu_cmd"})
    await message.answer("Меню", reply_markup=reply.kbd1)


@user_private_router.message(F.text == "Назад")
async def menu_cmd(message: types.Message, state: FSMContext):
    logger.info(None, extra={"user_id": message.from_user.id, "action": "back"})
    await message.answer("Продолжаем работать с трансферами", reply_markup=reply.kbd2)

hand2 = {"новый отчёт"}

@user_private_router.message(or_f(F.text.lower().in_(hand2), Command("new")))
async def new_cmd(message: types.Message, state: FSMContext):
    user_reports[message.from_user.id] = DayReport()
    try:
        await clear_vfm_file_id(message.from_user.id)
    except Exception as e:
        logger.warning(None, extra={"user_id": message.from_user.id, "action": f"clear_vfm on new_cmd error: {e}"})
    await state.clear()
    logger.info(None, extra={"user_id": message.from_user.id, "action": "new_cmd"})
    await message.answer("Начинаем", reply_markup=reply.kbd2)


@user_private_router.message(F.text == "Продолжить отчёт")
async def continue_report(message: types.Message):
    report = get_user_report(message.from_user.id)
    if report.bot is None:
        logger.info(None, extra={"user_id": message.from_user.id, "action": "continue_report, not_filled"})
        await message.answer("Работа с трансферами", reply_markup=reply.kbd2)
    else:
        logger.info(None, extra={"user_id": message.from_user.id, "action": "continue_report, already_filled"})
        await message.answer("Воспользуйся командами для исправления определённого пункта", reply_markup=reply.kbd1)


hand3 = {
    "Комплаенс",
    "Арест",
    "Инвестиции",
    "Удержание КК",
    "Удержание ДК",
    "Х5",
    "ВинБек",
    "Взыскание",
    "Доставка",
    "Ипотека",
    "Альфа Онли",
    "Претензии",
    "ФизЮр",
    "МВНО"
}



@user_private_router.message(F.text == "Озвучил продажу")
async def handle_ukd(message: types.Message):
    report = get_user_report(message.from_user.id)
    report.sell += 1

    cancel_kbd_inline = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Отменить", callback_data="cancel_ukd")]]
    )
    logger.info(None, extra={"user_id": message.from_user.id, "action": "handle_ukd +1"})
    await message.answer(f"Добавлено: Озвучка продаж (+1). Сейчас: {report.sell}", reply_markup=cancel_kbd_inline)


@user_private_router.callback_query(F.data == "cancel_ukd")
async def cancel_ukd(callback_query: types.CallbackQuery):
    report = get_user_report(callback_query.from_user.id)
    if report.sell > 0:
        report.sell -= 1

    logger.info(None, extra={"user_id": callback_query.from_user.id, "action": "cancel_ukd -1"})
    await callback_query.answer("Озвучка продаж отменена (-1)", show_alert=True)
    await callback_query.message.edit_reply_markup()


@user_private_router.message(F.text.in_(hand3))
async def handle_transfer(message: types.Message):
    report = get_user_report(message.from_user.id)
    transfer_type = message.text
    report.set_transfer(transfer_type)

    cancel_kbd_inline = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="Отменить", callback_data="cancel_transfer_" + transfer_type)]
        ]
    )
    logger.info(None, extra={"user_id": message.from_user.id, "action": f"handle_transfer {transfer_type}"})
    await message.answer(f"Добавлен трансфер на {transfer_type}", reply_markup=cancel_kbd_inline)


@user_private_router.callback_query(F.data.startswith("cancel_transfer_"))
async def cancel_transfer(callback_query: types.CallbackQuery):
    report = get_user_report(callback_query.from_user.id)
    last_transfer = callback_query.data[len("cancel_transfer_") :]
    report.remove_transfer(last_transfer)

    logger.info(None, extra={"user_id": callback_query.from_user.id, "action": f"cancel_transfer {last_transfer}"})
    await callback_query.answer(f"Трансфер на {last_transfer} отменён", show_alert=True)
    await callback_query.message.edit_reply_markup()


@user_private_router.message(or_f(Command("editdate"), F.text == "Заполнить дату"))
async def edit_date(message: types.Message, state: FSMContext):
    await state.clear()
    logger.info(None, extra={"user_id": message.from_user.id, "action": "edit_date"})
    await message.answer(text="Выбери дату", reply_markup=reply.kbd3)


hand6 = {"Вчера", "Сегодня"}


@user_private_router.message(F.text.in_(hand6))
async def handler_date(message: types.Message, state: FSMContext):
    report = get_user_report(message.from_user.id)
    data = datetime.now() - timedelta(days=1 if message.text == "Вчера" else 0)

    report.date = data
    logger.info(None, extra={"user_id": message.from_user.id, "action": f"handler_date {data.strftime('%d.%m.%Y')}"})
    await message.answer("Сколько часов ты отработал?", reply_markup=reply.kbd41)
    await state.set_state(Form.time)


@user_private_router.message(F.text == "Своя дата")
async def ask_for_date(message: types.Message, state: FSMContext):
    await state.clear()
    logger.info(None, extra={"user_id": message.from_user.id, "action": "ask_for_date"})
    await message.answer("Введите дату в формате ДД.ММ.ГГГГ", reply_markup=reply.kbd1)


hand8 = re.compile(r"^\d{2}\.\d{2}\.\d{4}$")


@user_private_router.message(F.text.regexp(hand8))
async def handle_custom_date(message: types.Message, state: FSMContext):
    report = get_user_report(message.from_user.id)
    data = datetime.strptime(message.text, "%d.%m.%Y")
    report.date = data

    logger.info(None, extra={"user_id": message.from_user.id, "action": f"handle_custom_date {data.isoformat()}"})
    await message.answer(f"Дата установлена: {report.date.strftime('%d.%m.%Y')}", reply_markup=reply.kbd41)
    await state.set_state(Form.time)


# ----------------------------
# ЧАСЫ
# ----------------------------
@user_private_router.message(StateFilter(Form.time), F.text == "➡️ Далее")
async def hours_next(message: types.Message):
    await message.answer("Выбери часы:", reply_markup=reply.kbd42)


@user_private_router.message(StateFilter(Form.time), F.text == "⬅️ Назад")
async def hours_back(message: types.Message):
    await message.answer("Выбери часы:", reply_markup=reply.kbd41)


hand9_hours = re.compile(r"^(?:\d{1,2}(?:\.5)?)$")


@user_private_router.message(StateFilter(Form.time), F.text.regexp(hand9_hours))
async def handler_time(message: types.Message, state: FSMContext):
    report = get_user_report(message.from_user.id)

    try:
        hours = float(message.text)
    except ValueError:
        await message.answer("Неверный формат. Выбери кнопкой.", reply_markup=reply.kbd41)
        return

    if hours < 0.5 or hours > 12:
        await message.answer("Часы должны быть от 0.5 до 12", reply_markup=reply.kbd41)
        return

    report.time = hours
    logger.info(None, extra={"user_id": message.from_user.id, "action": f"time {hours}"})

    edit_mode, edit_field = await pop_edit_mode(state)
    if edit_mode and edit_field == "time":
        await state.clear()
        await message.answer("Время обновлено ✅")
        return

    await message.answer("Напиши оценки без пробелов и других знаков (например, 52), если их нет то напиши 0")
    await state.set_state(Form.stars)


# ----------------------------
# Числовой ввод 
# ----------------------------
hand9_digits = re.compile(r"^\d+$")


@user_private_router.message(F.text.regexp(hand9_digits))
async def handler_numeric_input(message: types.Message, state: FSMContext):
    PROJECT_DIR = Path(__file__).resolve().parent.parent
    PIKCHI_DIR = PROJECT_DIR / "Пикчи"
    report = get_user_report(message.from_user.id)

    edit_mode, edit_field = await pop_edit_mode(state)
    current_state = await state.get_state()

    match current_state:
        case Form.stars:
            text = message.text.strip()

            if not text or not text.isdigit() or any(ch not in "012345" for ch in text):
                await message.answer("Введи оценки цифрами от 0 до 5, например: 555")
                return

            report.stars = text  
            logger.info(
                None,
                extra={
                    "user_id": message.from_user.id,
                    "action": f"stars (edit) -> {report.stars}"
                }
            )

            if edit_mode and edit_field == "stars":
                await state.clear()
                await message.answer("Оценки обновлены ✅", reply_markup=reply.kbd1)
                return

            await message.answer(
                f"Новые оценки: {', '.join(text)}."
            )
            await message.answer("Сколько вы закрыли клиентов статусом 'Завершён'?")
            await state.set_state(Form.closed_clients)


        case Form.closed_clients:
            report.end = int(message.text)
            logger.info(None, extra={"user_id": message.from_user.id, "action": f"end {report.end}"})

            if edit_mode and edit_field == "end":
                await state.clear()
                await message.answer("Завершённые клиенты обновлены ✅", reply_markup=reply.kbd1)
                return

            await message.answer(f"Количество клиентов закрытых статусом 'Завершён': {report.end}.")
            await message.answer("А сколько статусом 'Вопрос клиенту'?")
            await state.set_state(Form.question_clients)

        case Form.question_clients:
            report.quest = int(message.text)
            logger.info(None, extra={"user_id": message.from_user.id, "action": f"quest {report.quest}"})

            if edit_mode and edit_field == "quest":
                await state.clear()
                await message.answer("Вопросы клиенту обновлены ✅", reply_markup=reply.kbd1)
                return

            await message.answer(f"Количество вопросов клиентам: {report.quest}.")
            await message.answer("Пользовался ботом?", reply_markup=reply.kbd5)
            await state.clear()

        case Form.sell:
            report.sell = int(message.text)
            logger.info(None, extra={"user_id": message.from_user.id, "action": f"sell {report.sell}"})

            if edit_mode and edit_field == "sell":
                await state.clear()
                await message.answer("Озвучка продаж обнолвена ✅", reply_markup=reply.kbd1)
                return

            await message.answer(f"Количество озвученных продаж: {report.sell}.")
            await message.answer("Пользовался ботом?", reply_markup=reply.kbd5)
            await state.clear()

        case _:
            logger.warning(None, extra={"user_id": message.from_user.id, "action": f"echo {message.text}"})
            if randint(1, 10000) == 13:
                photka4 = FSInputFile(str(PIKCHI_DIR / "Siega.jpg"))
                await message.answer_photo(photo=photka4, caption="Ты слаб")
            else:
                await message.answer("Тыкай лучше по кнопочкам")


hand10 = {"Да, пользовался", "Не использовал"}


@user_private_router.message(F.text.in_(hand10))
async def handler_bot(message: types.Message, state: FSMContext):
    report = get_user_report(message.from_user.id)
    report.bot = (message.text == "Да, пользовался")
    logger.info(None, extra={"user_id": message.from_user.id, "action": f"bot {report.bot}"})

    edit_mode, edit_field = await pop_edit_mode(state)
    if edit_mode and edit_field == "bot":
        await state.clear()
        await message.answer("Бот обновлён ✅", reply_markup=reply.kbd1)
        return

    await message.answer("А советы озвучивал?", reply_markup=reply.kbd6)


hand11 = {"Да, озвучивал", "Нет, не озвучивал"}


@user_private_router.message(F.text.in_(hand11))
async def handler_advice(message: types.Message, state: FSMContext):
    report = get_user_report(message.from_user.id)
    report.advice = (message.text == "Да, озвучивал")
    logger.info(None, extra={"user_id": message.from_user.id, "action": f"advice {report.advice}"})

    edit_mode, edit_field = await pop_edit_mode(state)
    if edit_mode and edit_field == "advice":
        await state.clear()
        await message.answer("Советы обновлены ✅", reply_markup=reply.kbd1)
        return

    await message.answer("Скинь скрин из ВФМ (просто фото одним сообщением) 📸")
    await state.set_state(Form.screenshot)



@user_private_router.message(StateFilter(Form.screenshot))
async def handler_screenshot(message: types.Message, state: FSMContext):
    """
    Принимаем скрин из ВФМ и сохраняем только Telegram file_id в БД (таблица user_vfm).
    Файл на диск не качаем.
    """
    file_id: Optional[str] = None

    if message.photo:
        file_id = message.photo[-1].file_id

    if not file_id and message.document and message.document.mime_type and message.document.mime_type.startswith("image/"):
        file_id = message.document.file_id

    if not file_id:
        await message.answer("Нужна именно картинка (фото/изображение). Скинь ещё раз скрин из ВФМ 📸")
        return

    try:
        await set_vfm_file_id(message.from_user.id, file_id)
    except Exception as e:
        logger.error(None, extra={"user_id": message.from_user.id, "action": f"save vfm_file_id error: {e}"})
        await message.answer("Не смог сохранить скрин. Попробуй ещё раз.")
        return

    logger.info(None, extra={"user_id": message.from_user.id, "action": "vfm screenshot saved"})
    data = await state.get_data()
    is_edit = bool(data.get("edit_vfm"))

    await state.clear()

    if is_edit:
        await message.answer("Скрин из ВФМ обновлён ✅", reply_markup=reply.kbd1)
    else:
        await message.answer("Скрин получил ✅ Готов отчёт ✅", reply_markup=reply.kbd1)


# ----------------------------
# Editors 
# ----------------------------
@user_private_router.message(Command("editvfm"))
async def edit_vfm(message: types.Message, state: FSMContext):
    """
    /editvfm — заменить последний скрин из ВФМ (меняем только file_id в таблице user_vfm).
    Никаких файлов на диск не качаем.
    """
    logger.info(None, extra={"user_id": message.from_user.id, "action": "edit_vfm"})
    await state.clear()
    await state.update_data(edit_vfm=True)
    await message.answer("Пришли новый скрин из ВФМ (фото одним сообщением) 📸")
    await state.set_state(Form.screenshot)


@user_private_router.message(Command("edittime"))
async def edit_time(message: types.Message, state: FSMContext):
    logger.info(None, extra={"user_id": message.from_user.id, "action": "edittime"})
    await message.answer("Выбери новое количество часов:", reply_markup=reply.kbd41)
    await set_edit_mode(state, "time")
    await state.set_state(Form.time)


@user_private_router.message(Command("editstars"))
async def edit_stars(message: types.Message, state: FSMContext):
    logger.info(None, extra={"user_id": message.from_user.id, "action": "edit_stars"})
    await message.answer("Введите новые оценки:")
    await set_edit_mode(state, "stars")
    await state.set_state(Form.stars)


@user_private_router.message(Command("editend"))
async def edit_end(message: types.Message, state: FSMContext):
    logger.info(None, extra={"user_id": message.from_user.id, "action": "edit_end"})
    await message.answer("Введите новое количество клиентов закрытых статусом 'Завершён':")
    await set_edit_mode(state, "end")
    await state.set_state(Form.closed_clients)


@user_private_router.message(Command("editquest"))
async def edit_quest(message: types.Message, state: FSMContext):
    logger.info(None, extra={"user_id": message.from_user.id, "action": "edit_quest"})
    await message.answer("Введите новое количество вопросов клиенту:")
    await set_edit_mode(state, "quest")
    await state.set_state(Form.question_clients)


@user_private_router.message(Command("edittransfer"))
async def edit_transfer(message: types.Message, state: FSMContext):
    await state.clear()
    logger.info(None, extra={"user_id": message.from_user.id, "action": "edit_transfer"})
    await message.answer("Работа с трансферами:", reply_markup=reply.kbd2)


@user_private_router.message(Command("editsell"))
async def edit_sell(message: types.Message, state: FSMContext):
    logger.info(None, extra={"user_id": message.from_user.id, "action": "edit_sell"})
    await message.answer("Введите новое количество озвученных продаж:")
    await set_edit_mode(state, "sell")
    await state.set_state(Form.sell)


@user_private_router.message(Command("editbot"))
async def edit_bot(message: types.Message, state: FSMContext):
    logger.info(None, extra={"user_id": message.from_user.id, "action": "edit_bot"})
    await message.answer("Всё таки пользовался?", reply_markup=reply.kbd5)
    await set_edit_mode(state, "bot")


@user_private_router.message(Command("editadvice"))
async def edit_advice(message: types.Message, state: FSMContext):
    logger.info(None, extra={"user_id": message.from_user.id, "action": "edit_advice"})
    await message.answer("Озвучивал советы?", reply_markup=reply.kbd6)
    await set_edit_mode(state, "advice")


@user_private_router.message(Command("editname"))
async def edit_name(message: types.Message, state: FSMContext):
    logger.info(None, extra={"user_id": message.from_user.id, "action": "edit_name"})
    await message.answer("Введи новое имя для отчёта:")
    await state.set_state(Form.rename)


# ----------------------------
# End report 
# ----------------------------
@user_private_router.message(F.text == "Завершить отчёт")
async def end_report(message: types.Message, state: FSMContext):
    report = get_user_report(message.from_user.id)

    PROJECT_DIR = Path(__file__).resolve().parent.parent
    PIKCHI_DIR = PROJECT_DIR / "Пикчи"

    def media_file(filename: str) -> FSInputFile:
        p = PIKCHI_DIR / filename
        if not p.exists():
            raise FileNotFoundError(f"Media file not found: {p}")
        return FSInputFile(str(p))

    vfm_file_id = None
    try:
        vfm_file_id = await get_vfm_file_id(message.from_user.id)
    except Exception as e:
        logger.warning(None, extra={"user_id": message.from_user.id, "action": f"get_vfm in end_report error: {e}"})

    required_ok = (
        report.time is not None
        and report.date is not None
        and report.stars is not None
        and report.end is not None
        and report.quest is not None
        and report.sell is not None
        and report.bot is not None
        and report.advice is not None
        and vfm_file_id is not None
    )

    if not required_ok:
        missing_fields = []
        if report.date is None:
            missing_fields.append("дату")
        if report.time is None:
            missing_fields.append("время")
        if report.stars is None:
            missing_fields.append("оценки")
        if report.end is None:
            missing_fields.append("количество клиентов закрытых статусом 'Завершён'")
        if report.quest is None:
            missing_fields.append("количество вопросов клиенту")
        if report.sell is None:
            missing_fields.append("количество озвученных продаж")
        if report.bot is None:
            missing_fields.append("бота")
        if report.advice is None:
            missing_fields.append("советы")
        if vfm_file_id is None:
            missing_fields.append("скрин из ВФМ")

        logger.info(None, extra={"user_id": message.from_user.id, "action": f"not end_report {missing_fields}"})
        await message.answer(
            f"Не торопись, попей чайку. Ты не заполнил: {', '.join(missing_fields)}.",
            reply_markup=reply.kbd1,
        )

        if len(missing_fields) == 8:
            photka3 = media_file("Why.jpg")
            await message.answer_photo(photo=photka3)

        return

    conn = None
    username = None
    try:
        conn = await connect_to_db()
        cursor = await conn.execute("SELECT username FROM users WHERE id = ?", (message.from_user.id,))
        row = await cursor.fetchone()
        await cursor.close()
        username = row["username"] if row else None
    except Exception as e:
        logger.error(None, extra={"user_id": message.from_user.id, "action": f"end_report name error: {e}"})
        await message.answer("Не смог прочитать имя из базы. Попробуй /editname или проверь логи.", reply_markup=reply.kbd1)
        return
    finally:
        if conn:
            await conn.close()

    if not username:
        await message.answer("Твоего имени нету в бз, введи команду /editname", reply_markup=reply.kbd1)
        return

    transfers_str = (
        f"4. Переводы ({', '.join([f'{key}: {value}' for key, value in report.transfer.items() if value > 0])})\n"
        if any(report.transfer.values())
        else "4. Переводов не было\n"
    )


    total_calls = report.end + report.quest
    plan_calls = 8 * report.time
    stars_str = str(report.stars or "")
    stars = [int(ch) for ch in stars_str if ch.isdigit()]
    voc = round(sum(stars) / len(stars), 2) if stars else "-"

    tr_count = sum(report.transfer.values())

    def percent(part: int | float, whole: int | float) -> str:
        return f"{(part / whole):.2%}" if whole else "0%"

    tr_percent = percent(tr_count, total_calls) if tr_count else "0%"
    quest_percent = percent(report.quest, total_calls)
    sell_percent = percent(report.sell, total_calls) if report.sell else "0%"

    kpi_ratio = round(total_calls / plan_calls, 2) if plan_calls else 0

    stars_display = ", ".join(stars_str) if stars_str else "-"

    lines = [
        username,
        f"1. {report.date:%d.%m.%Y}, {format_hours(report.time)}",
        f"2. Оценок нет" if stars_display == "0" else f"2. Оценки ({stars_display})",
        f"3. Завершён: {report.end}, вопрос клиенту: {report.quest}",
        transfers_str.rstrip(), 
        f"5. Озвучено продаж: {report.sell}",
        "6. "
        + ("Советы озвучены" if report.advice else "Советы не озвучены")
        + ", "
        + ("бот использован" if report.bot else "бот не использован"),
        "",
        "📊 Показатели за день:",
        f"📝 KPI Принятых чатов: {total_calls} из {plan_calls:g} ({kpi_ratio})",
        f"💯 KPI VOC: {voc}",
        f"📦 %TR: {tr_percent}",
        f"⏰ %Вопрос клиенту: {quest_percent}",
        f"💰 %озвучка продаж: {sell_percent}",
    ]

    report_text = "\n".join(line for line in lines if line != "" or True)

    await message.answer_photo(
        photo=vfm_file_id,
        caption=report_text,
        reply_markup=reply.kbd1,
    )
    await state.clear()


# ----------------------------
# Пасхалки
# ----------------------------
@user_private_router.message(F.text.lower() == "донат")
async def donat(message: types.Message):
    PROJECT_DIR = Path(__file__).resolve().parent.parent
    PIKCHI_DIR = PROJECT_DIR / "Пикчи"
    photka2 = FSInputFile(str(PIKCHI_DIR / "Donation.jpg"))
    logger.info(None, extra={"user_id": message.from_user.id, "action": "pas donat"})
    await message.answer_photo(
        photo=photka2,
        caption="Бот самостоятельный и не требует денег, но вы можете отправить донат по номеру ***********",
    )



spi = [
    "Работать на улице — не одно и тоже, что протирать штаны с продюсерами и режиссерами.",
    "Паникует ли Джейсон Стэтхем? Нет, я не паникую, но каждый день я испытываю страх по самым разным причинам. Он мотивирует меня.",
    "Будь самим собой, имей свою точку зрения, умей постоять за себя и за своих близких — и тебя будут уважать.",
    "Моя семья великолепна. Папа долгое время работал на аукционах. А сейчас он певец на Канарских островах.",
    "Безнадежно — это когда на крышку гроба падает земля. Остальное можно исправить.",
    "Не обещай того, что не по силам.",
    "Почему я живу в Голливуде? Да потому что тут находится более великих режиссеров на квадратный дюйм, чем где бы то ни было в мире.",
    "Я рос в окружении множества колоритных персонажей, которые занимались не совсем законными делами. Остальное можно прочесть в книгах. Но главное — это опыт.",
    "В гараже у Гая лежат специальные маты, и еще к нему захаживает один приятель, большой специалист по части драк. Мы втроем просто убиваем друг друга на этих матах.",
    "Вот такое у меня хобби — бить по физиономии лучших друзей.",
    "Возвращать стоит только тех людей, которые ушли по нашей вине.",
    "В любом процессе важна не скорость, а удовольствие.",
    "Как бы ни были прекрасны ваши слова, судить о вас будут по вашим поступкам.",
    "Люди часто спрашивают меня, могу ли я кого-то убить. А я знаю, что моя мама может — потому что она прекрасно владеет сковородкой.",
    "Живи в свое удовольствие, но не забывай про тех, кто рядом.",
    "Женщины у вас потрясающие! В России встречаются просто убойные красотки.",
    "Играть в кино — последнее, о чем я мечтал.",
    "Когда ты одинок — это не значит, что ты слабый. Это значит, ты достаточно сильный, чтобы ждать то, что ты заслуживаешь.",
    "Люблю русских людей: мужики суровые, а женщины очень красивые.",
    "Если человек не умеет держать язык за зубами, то зубы ему не нужны.",
    "Не слушай тех, кто хвалит. Слушай тех, кто ругает.",
    "Молчание — лучший способ ответа на бессмысленные вопросы.",
    "Круто, когда есть люди, которые поддержат тебя всегда и везде.",
    "У каждого человека есть достоинства, за которые стоит прощать его недостатки.",
    "Очень часто люди, которых ты считаешь врагами, на самом деле таковыми не являются.",
    "Бороться можно и без кулаков.",
    "Самое сложное для человека — противостоять самому себе.",
    "Характер — это главное.",
    "Когда я был ребенком, мой старший брат занимался боевыми искусствами. Он был фанатом Брюса Ли — и постоянно тренировался на мне.",
    "И так обидно, что время из нормальных делает мразей...",
    "Если у вас есть мечта — вы должны за нее биться.",
    "Если у вас есть страсть — добивайтесь, а не пускайте дело на самотек.",
    "Никогда не надо пускать дела на самотек и ждать.",
    "Да, моя работа требует много времени и внимания, но главное — научиться любить то, что ты делаешь.",
    "Если не научиться любить то, что ты делаешь, можно стать похожим на белку в колесе — люди быстро сгорают.",
    "Лосось проплывает тысячи километров, преодолевает пороги, откладывает икру и, изможденный, дохнет. Так вот, запомни: ты не лосось.",
    "Я очень хороший человек. Но жене это не нравится.",
    "Шнурки на кроссах завязывавают сами знаете кто: засунул их — и ништяк.",
    "Главное — в любой ситуации — оставайся человеком.",
    "В уличном театре ты должен играть весело, не давая людям заскучать...",
    "Я эгоист, но я ответственный эгоист: я не совершаю того, из-за чего кому-то будет плохо.",
    "Меня вводят в бешенство крашеные стервы, общающиеся матом, потерявшие женственность.",
    "Неважно, чем я занимаюсь: прыгаю в воду, гоняю на картинге или готовлю обед — меня постоянно обуревает дух соперничества.",
    "Сегодня люди стали гораздо дешевле, чем то, что на них надето.",
    "Я никогда не паникую, но я испытываю страх — и это лучший мотиватор.",
    "Не важно, как именно тебя ударили. Важно, что ты встал и смог ответить.",
    "Если есть мечта — за нее нужно биться.",
    "Быть воином — самый эффективный способ прожить эту жизнь.",
    "Если каждый день употреблять одну и ту же пищу — это приедается. Так и в жизни: пробуйте новое.",
    "Дай то, что у тебя есть — и ты удивишься, насколько это может быть ценным.",
    "Если тщательно обходить все неприятности — можно лишиться множества удовольствий.",
    "Рассудительность приходит с опытом. А опыт — с чередой ошибок.",
    "Мы живем в обществе, где доставщик пиццы приедет быстрее скорой.",
    "Я предпочитаю меньше слов и больше дела.",
    "Мое дело — рассказать правду, а не заставить вас поверить в нее.",
    "Никого сегодня не волнует твой внутренний мир. Людям важно, как ты одет и громко ли смеешься над их шутками.",
    "Идиоты, приправленные алкоголем — вот секрет любой потасовки.",
    "Даже если у вас есть голова, это не означает наличие в ней мозга.",
    "Не спешите вытаскивать людей из дерьма. Возможно, это их естественная среда обитания.",
    "Если пришел заниматься — занимайся! Лучше выжать из себя все соки за 40 минут, чем полтора часа порхать по залу.",
    "Есть такая штука как «Двигаться дальше». Попробуйте — поможет.",
    "Я надеюсь, Всевышний сойдет с небес и оштрафует цивилизацию за превышение скорости.",
    "Никогда не принимайте жизнь слишком серьезно: никто из нее живым не выберется.",
    "Теория — это когда вы знаете все, но ничего не работает. Практика — это когда все работает, но никто не знает почему.",
    "Мы совмещаем теорию и практику: ничего не работает и никто не знает почему!",
    "Не стоит принимать доброту за слабость, грубость за силу, а подлость за умение жить.",
    "Тем, кого вдохновляют мои герои, не помешало бы лишний раз подумать.",
    "Правда ли, что смех увеличивает жизнь? Это смотря, с кем ты смеешься и над кем.",
    "Гай Ричи считает, что актерская школа — наихудшее в мире.",
    "Люди, которые считают, что деньги могут сделать все, сами готовы все сделать за деньги.",
    "Я пришёл из ниоткуда, поэтому не боюсь пропасть в никуда.",
    "Я определенно не являюсь Томом Крузом или Брэдом Питтом.",
    "Даже при серьезной ссоре не пытайтесь задеть человека за живое — слова запомнятся надолго.",
    "За фильм «Адреналин» «Оскара» никогда не получишь — как и за любой фильм, в котором я снимался.",
    "Обдумывайте не то, что я сказал, а то, о чем я промолчал.",
    "Гордость парня — это порядочность его девушки.",
    "Большинство сегодняшних экшенов только подготавливают зрителя к экшену.",
    "В эротических сценах нет ничего сложного. Просто надо помнить расписание и не съесть утром гамбургер с луком.",
    "В каждом есть то, что ему неизвестно.",
    "Если бы я сам выбирал фильм, я бы взялся за то, что умею делать хорошо.",
    "Я занимался дайвингом в пещерах. Это было не совсем безопасно.",
    "Когда мой первый фильм вышел в прокат, мы с режиссером поклялись еще раз сделать подобное.",
    "Месть — то, что разрушает тебя изнутри.",
    "Кто-то уйдет и бросит тебя, а кто-то встанет рядом и будет прикрывать от пуль.",
    "Спокойствие сильнее эмоций. Молчание громче крика. Равнодушие страшнее войны.",
    "Могучие мышцы хороши, чтобы красоваться перед зеркалом. Мне нужно тело, чтобы бегать, плавать и драться.",
    "Люди всегда оценивают вас.",
    "Превосходство — это когда есть на что насрать, и есть чем.",
    "И какие машины предпочитаешь? — Немецкие с механическими коробками передач.",
    "Какой я к черту бренд? Бренд — это Ким Кардашьян.",
    "Я плохо помню, сколько фильмов на моем счету, но у каждого была своя история.",
    "Как однажды граф сказал мушкетерам: я мало цепляюсь за жизнь, чтобы бояться смерти.",
    "У меня был огромный опыт путешествий по миру. Он научил дисциплине, сосредоточенности и уберег от бед.",
    "Давно ты ее собираешь? — Два года. — Отлично! Ну и скоро мы прокатимся? — Мы? Никогда!",
    "Меня назвали лучшим худшим человеком в мире. Не знаю, как это воспринять.",
    "Мне нравится Калифорния — великое место, но я никогда не был достаточно долго на одном месте, чтобы сказать, что хочу остаться.",
    "Фильм нарезан так, что вы видите только отдельные удары и слышите оглушительные звуки. В юности я обожал Брюса Ли и Джеки Чана — вот это настоящая работа.",
    "Самое главное в жизни — это найти свой второй носок.",
    "Сниму квартиру. Порядок на районе гарантирую.",
    "Я живу, как карта ляжет. Ты живёшь, как мамка скажет.",
    "Взял нож — режь, взял дошик — ешь.",
    "Если заблудился в лесу — иди домой.",
    "Сила — не в бабках. Ведь бабки — уже старые.",
    "В жизни всегда есть две дороги: одна — первая, а другая — вторая.",
    "Я вообще делаю что хочу. Хочу импланты — звоню врачу.",
    "Настоящий мужчина, как ковёр тёти Зины — с каждым годом лысеет.",
    "Из проведённых 64-х боёв у меня 64 победы. Все бои были с тенью.",
    "Никогда не сдавайтесь, идите к своей цели! А если будет сложно — сдавайтесь.",
    "Запомни: всего одна ошибка — и ты ошибся.",
    "Делай, как надо. Как не надо — не делай.",
    "Работа — это не волк. Работа — ворк. А волк — это ходить.",
    "Не будьте эгоистами: в первую очередь думайте о себе!",
    "Мы должны оставаться мыми, а они — оними.",
    "Марианскую впадину знаешь? Это я упал.",
    "Как говорил мой дед: «Я твой дед».",
    "Жи-ши пиши от души.",
    "Без подошвы тапочки — это просто тряпочки.",
    "Слово — не воробей. Вообще ничто не воробей, кроме самого воробья.",
    "Если тебе где-то не рады в рваных носках — то и в целых туда идти не стоит.",
    "Работа не волк. Никто не волк. Только волк — волк.",
    "Если закрыть глаза — становится темно.",
    "Тут — это вам не там.",
    "В Риме был, а папы не видал.",
    "Кто рано встаёт — тому весь день спать хочется.",
    "Если ты смелый, ловкий и очень сексуальный — иди домой, ты пьян.",
    "Школа не сцепление — можно и кинуть.",
    "Если жизнь — это вызов, то я перезвоню.",
    "Я так много читал о вреде алкоголя, что решил бросить читать.",
    "Не знаешь, как поступить — поступи как знаешь.",
    "Девушки как кредит: кому-то дают, а кому-то нет.",
    "Пары — не удары, можно и пропустить.",
    "Пиво, водка, турничок — через часик я качок.",
    "У меня с собой две пушки: одна огнестрел, другая для подружки.",
    "Настоящий мужик на руках носит только ящик пива, а не свою кралю.",
    "Дают — бери. Не дают — отбери.",
    "Детство — это когда все в колготках, но не педики.",
    "Иногда мне так лень ставить чайник, что я просто иду за пивом!",
    "Однажды мне стало лень обходить гору, так что я прошел её насквозь. Теперь это называют туннелем.",
    "Если жена делает тебя счастливой — какая разница, чья это жена?",
    "Какая разница кто с кем спит? Главное, что все выспались.",
    "Я раньше работал курьером — только я разносил не посылки, а ебальники.",
    "На днях был в качалке, занимался с тренажерами… тренажеры стали сильнее, пацаны.",
]

@user_private_router.message(F.text.lower() == "цитата")
async def quote_handler(message: types.Message):
    logger.info(None, extra={"user_id": message.from_user.id, "action": "pas random_quote"})
    await message.answer(choice(spi))


@user_private_router.message(F.text == "EDM")
async def edm(message: types.Message):
    logger.info(None, extra={"user_id": message.from_user.id, "action": "pas EDM"})
    await message.answer("It's painful to see you, Railly")
    

@user_private_router.message(F.text.lower() == "вспоминай")
async def memory_text(message: types.Message):
    logger.info(None, extra={"user_id": message.from_user.id, "action": "pas memory"})
    await message.answer("Хотя бы иногда...")


@user_private_router.message(F.text == "me")
async def me_text(message: types.Message):
    logger.info(None, extra={"user_id": message.from_user.id, "action": "pas me"})
    await message.answer("Жизнь слишком коротка, чтобы сделать разбег")


@user_private_router.message(F.text.lower() == "весна")
async def vesna(message: types.Message):
    PROJECT_DIR = Path(__file__).resolve().parent.parent
    PIKCHI_DIR = PROJECT_DIR / "Пикчи"
    audio = FSInputFile(str(PIKCHI_DIR / "OG Buda - ^__^ ;D ;3.mp3"))
    logger.info(None, extra={"user_id": message.from_user.id, "action": "pas vesna"})
    await message.answer_audio(
        audio=audio,
        caption="Вайб весны",
        title="^__^ ;D :3",
        performer="OG Buda",
    )


@user_private_router.message(F.text.lower() == "красота")
async def beatiful(message: types.Message):
    PROJECT_DIR = Path(__file__).resolve().parent.parent
    PIKCHI_DIR = PROJECT_DIR / "Пикчи"
    video = FSInputFile(str(PIKCHI_DIR / "Beatiful.mp4"))
    logger.info(None, extra={"user_id": message.from_user.id, "action": "pas beatifull"})
    await message.answer_video(video=video)


@user_private_router.message(F.text.lower() == "странно")
async def strange(message: types.Message):
    PROJECT_DIR = Path(__file__).resolve().parent.parent
    PIKCHI_DIR = PROJECT_DIR / "Пикчи"
    video = FSInputFile(str(PIKCHI_DIR / "Strange.mp4"))
    logger.info(None, extra={"user_id": message.from_user.id, "action": "pas strange"})
    await message.answer_video(video=video)


@user_private_router.message(F.text.lower() == "золотые слова")
async def gold_word(message: types.Message):
    PROJECT_DIR = Path(__file__).resolve().parent.parent
    PIKCHI_DIR = PROJECT_DIR / "Пикчи"
    video = FSInputFile(str(PIKCHI_DIR / "GoldWords.mp4"))
    logger.info(None, extra={"user_id": message.from_user.id, "action": "pas gold_word"})
    await message.answer_video(video=video)


@user_private_router.message(F.text.lower() == "танец")
async def tanec(message: types.Message):
    PROJECT_DIR = Path(__file__).resolve().parent.parent
    PIKCHI_DIR = PROJECT_DIR / "Пикчи"
    audio = FSInputFile(str(PIKCHI_DIR / "LXNER_v_tance.mp3"))
    logger.info(None, extra={"user_id": message.from_user.id, "action": "tanec"})
    await message.answer_audio(
        audio=audio,
        caption="Вайб легкого танца, но уже без неё...",
        title="в танце",
        performer="LXNER",
    )


# ----------------------------
# Echo
# ----------------------------
@user_private_router.message()
async def echo(message: types.Message, state: FSMContext):
    PROJECT_DIR = Path(__file__).resolve().parent.parent
    PIKCHI_DIR = PROJECT_DIR / "Пикчи"
    current_state = await state.get_state()

    match current_state:
        case _:
            logger.warning(None, extra={"user_id": message.from_user.id, "action": f"echo {message.text}"})
            if randint(1, 10000) == 13:
                photka4 = FSInputFile(str(PIKCHI_DIR / "Siega.jpg"))
                await message.answer_photo(photo=photka4, caption="Ты слаб")
            else:
                await message.answer("Тыкай лучше по кнопочкам")
