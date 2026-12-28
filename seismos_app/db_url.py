"""alldata bazasiga SQLAlchemy orqali ulanish manzili."""

from decouple import config as env_config
from sqlalchemy.engine import URL


def get_db_url():
    # URL.create paroldagi @ : / kabi belgilarni o'zi to'g'ri yozadi
    return URL.create(
        "mysql+mysqlconnector",
        username=env_config("DB_USER"),
        password=env_config("DB_PASSWORD"),
        host=env_config("DB_HOST", default="localhost"),
        port=int(env_config("DB_PORT", default="3306") or 3306),
        database=env_config("DB_NAME"),
    )
