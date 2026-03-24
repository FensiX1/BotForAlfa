from aiogram.types import BotCommand

private = [
    BotCommand(command='menu', description='Открыть меню'),
    BotCommand(command='new', description='Новый отчёт'),
    BotCommand(command='editstars',
               description='Редактировать оценки'),
    BotCommand(command='edittime',
               description='Редактировать время'),
    BotCommand(command='editdate', description='Редактировать дату'),
    BotCommand(command='edittransfer', description='Редактировать трансферы'),
    BotCommand(command='editend',
               description='Редактировать кол-во закрытых клиентов'),
    BotCommand(command='editquest',
               description='Редактировать кол-во вопросов клиенту'),
    BotCommand(command='editsell',
               description='Редактировать кол-во оформивших в УКД'),
    BotCommand(command='editadvice',
               description='Редактировать советы'),
    BotCommand(command='editbot',
               description='Редактировать работу с ботом'),
    BotCommand(command='editname',
               description='Редактировать имя в отчёте'),
]
