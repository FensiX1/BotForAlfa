import logging
import queue
from logging.handlers import QueueHandler, QueueListener


log_queue = queue.Queue()

file_handler = logging.FileHandler("logs/bot.log", encoding="utf-8")
formatter = logging.Formatter(
    "%(asctime)s - %(levelname)s - [%(user_id)s] - %(action)s")
file_handler.setFormatter(formatter)

queue_handler = QueueHandler(log_queue)

logger = logging.getLogger("bot_logger")
logger.setLevel(logging.INFO)
logger.addHandler(queue_handler)
logger.propagate = False

listener = QueueListener(log_queue, file_handler)
listener.start()
