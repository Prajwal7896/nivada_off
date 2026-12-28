import sqlite3

from sqlalchemy import event
from sqlalchemy.engine import Engine


@event.listens_for(Engine, "connect")
def register_sqlite_compatibility(dbapi_connection, connection_record):
    if isinstance(dbapi_connection, sqlite3.Connection):
        dbapi_connection.create_function(
            "num_nonnulls",
            -1,
            lambda *values: sum(value is not None for value in values),
        )
