import sqlite3

import os

from sqlalchemy import event
from sqlalchemy.engine import Engine


# Tests use isolated in-memory databases. Apply test environment before
# application modules inspect APP_ENV.
os.environ["APP_ENV"] = "test"


@event.listens_for(Engine, "connect")
def register_sqlite_compatibility(dbapi_connection, connection_record):
    if isinstance(dbapi_connection, sqlite3.Connection):
        dbapi_connection.create_function(
            "num_nonnulls",
            -1,
            lambda *values: sum(value is not None for value in values),
        )
