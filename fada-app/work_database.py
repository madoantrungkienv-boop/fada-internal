"""PostgreSQL connection for the Portal when the work schema has been activated."""

import re


def row_factory(cursor):
    keys = tuple(column.name for column in cursor.description) if cursor.description else ()

    class Row(tuple):
        def keys(self):
            return keys

        def __getitem__(self, key):
            return super().__getitem__(keys.index(key) if isinstance(key, str) else key)

    return Row


class Database:
    def __init__(self, connection):
        self.connection = connection
        self.writing = False

    def begin(self):
        if self.writing:
            raise RuntimeError('Work transaction already started')
        self.connection.execute('BEGIN')
        self.writing = True
        # Keep the existing Portal read-check-write semantics under concurrent requests.
        self.connection.execute('SELECT pg_advisory_xact_lock(76160041)')

    def execute(self, sql, params=()):
        sql = sql.strip()
        if sql.upper() == 'BEGIN IMMEDIATE':
            self.begin()
            return
        if not re.match(r'(?i)^select\b', sql) and not self.writing:
            self.begin()
        return self.connection.execute(sql.replace('%', '%%').replace('?', '%s'), params)

    def executemany(self, sql, params):
        if not self.writing:
            self.begin()
        with self.connection.cursor() as cursor:
            cursor.executemany(sql.replace('%', '%%').replace('?', '%s'), params)

    def commit(self):
        if self.writing:
            self.connection.execute('COMMIT')
            self.writing = False

    def rollback(self):
        if self.writing:
            self.connection.execute('ROLLBACK')
            self.writing = False

    def close(self):
        self.connection.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        if exc_type:
            self.rollback()
        else:
            self.commit()


def connect(dsn):
    import psycopg

    connection = psycopg.connect(dsn, autocommit=True, row_factory=row_factory,
                                 options='-c search_path=fada_work,pg_catalog -c statement_timeout=15000')
    database = Database(connection)
    try:
        if database.execute('SELECT version FROM schema_state').fetchone() != (1,):
            raise RuntimeError('Fada work schema version does not match Portal')
        return database
    except BaseException:
        database.close()
        raise
