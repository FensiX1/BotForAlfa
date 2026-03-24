from aiogram.types import ReplyKeyboardMarkup, KeyboardButton

kbd1 = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text="Продолжить отчёт"),
        ],
        [
            KeyboardButton(text="Завершить отчёт"),
        ],
        [
            KeyboardButton(text="Новый отчёт"),
        ],
    ],

    resize_keyboard=True,

    one_time_keyboard=True,
)

kbd2 = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text="Х5"),
            KeyboardButton(text="Арест"),
            KeyboardButton(text="Инвестиции"),
            KeyboardButton(text="ВинБек"),
            KeyboardButton(text="Претензии"),
        ],
        [
            KeyboardButton(text="Удержание КК"),
            KeyboardButton(text="Удержание ДК"),
            KeyboardButton(text="Комплаенс"),
            KeyboardButton(text="ФизЮр"),
        ],
        [
            KeyboardButton(text="Взыскание"),
            KeyboardButton(text="Доставка"),
            KeyboardButton(text="Ипотека"),
            KeyboardButton(text="Альфа Онли"),
        ],
    
        [
            KeyboardButton(text="Оформит в УКД"),
            KeyboardButton(text="Заполнить дату"),
        ],
    ],
    resize_keyboard=True,
)

kbd3 = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text="Вчера"),
        ],
        [
            KeyboardButton(text="Сегодня"),
        ],
        [
            KeyboardButton(text="Своя дата"),
        ],
        [
            KeyboardButton(text="Назад"),
        ],
    ],
    resize_keyboard=True,
    one_time_keyboard=True,
)


kbd41 = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text="0.5"),
            KeyboardButton(text="1"),
            KeyboardButton(text="1.5"),
            KeyboardButton(text="2"),
        ],
        [
            KeyboardButton(text="2.5"),
            KeyboardButton(text="3"),
            KeyboardButton(text="3.5"),
            KeyboardButton(text="4"),
        ],
        [
            KeyboardButton(text="4.5"),
            KeyboardButton(text="5"),
            KeyboardButton(text="5.5"),
            KeyboardButton(text="6"),
        ],
        [
            KeyboardButton(text="➡️ Далее"),
        ],
    ],
    resize_keyboard=True,
    one_time_keyboard=True,
)

kbd42 = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text="6.5"),
            KeyboardButton(text="7"),
            KeyboardButton(text="7.5"),
            KeyboardButton(text="8"),
        ],
        [
            KeyboardButton(text="8.5"),
            KeyboardButton(text="9"),
            KeyboardButton(text="9.5"),
            KeyboardButton(text="10"),
        ],
        [
            KeyboardButton(text="10.5"),
            KeyboardButton(text="11"),
            KeyboardButton(text="11.5"),
            KeyboardButton(text="12"),
        ],
        [
            KeyboardButton(text="⬅️ Назад"),
        ],
    ],
    resize_keyboard=True,
    one_time_keyboard=True,
)

kbd4 = kbd41

kbd5 = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text="Да, пользовался"),
        ],
        [
            KeyboardButton(text="Бота нету"),
        ],
    ],
    resize_keyboard=True,
    one_time_keyboard=True,
)
kbd6 = ReplyKeyboardMarkup(
    keyboard=[
        [
            KeyboardButton(text="Да, озвучивал"),
        ],
        [
            KeyboardButton(text="Нет, не озвучивал"),
        ],
    ],
    resize_keyboard=True,
    one_time_keyboard=True,
)
