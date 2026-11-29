"""A busy reader must never fail the ingest run (Ingest news #484, statement timeout).

Needs a real Postgres: set TEST_DATABASE_URL.
"""

from __future__ import annotations

import os
import time

import pytest

from newshub import db

DB_URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not DB_URL, reason="set TEST_DATABASE_URL to run database tests")


@pytest.fixture
def ingest_conn():
    conn = db.connect(DB_URL)
    assert db.apply_schema(conn) is True
    yield conn
    conn.close()


def test_schema_step_skips_quickly_when_a_reader_holds_a_lock(ingest_conn):
    reader = db.connect(DB_URL)  # not autocommit: the SELECT leaves a transaction open
    try:
        reader.execute("select count(*) from news_items").fetchone()
        start = time.monotonic()
        assert db.apply_schema(ingest_conn, lock_timeout="1s") is False
        assert time.monotonic() - start < 10
        assert ingest_conn.execute("select 1").fetchone()[0] == 1  # run can carry on
    finally:
        reader.close()


def test_autocommit_reader_does_not_block_schema(ingest_conn):
    reader = db.connect(DB_URL)
    reader.autocommit = True  # what the MCP server now does
    try:
        reader.execute("select count(*) from news_items").fetchone()
        assert db.apply_schema(ingest_conn, lock_timeout="1s") is True
    finally:
        reader.close()
