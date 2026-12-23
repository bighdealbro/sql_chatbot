import duckdb

from app.executor import execute_query, validate_sql_safety


def _sample_conn() -> duckdb.DuckDBPyConnection:
    conn = duckdb.connect(":memory:")
    conn.execute("CREATE TABLE items AS SELECT i AS id, i * 10 AS price FROM range(1, 51) t(i)")
    return conn


def test_sql_safety_blocks_destructive_queries():
    assert validate_sql_safety("DROP TABLE items")[0] is False
    assert validate_sql_safety("DELETE FROM items WHERE id = 1")[0] is False
    assert validate_sql_safety("SELECT * FROM items; DROP TABLE items")[0] is False
    assert validate_sql_safety("   ")[0] is False


def test_sql_safety_allows_select_and_cte():
    assert validate_sql_safety("SELECT * FROM items LIMIT 5")[0] is True
    assert validate_sql_safety("WITH cte AS (SELECT * FROM items) SELECT * FROM cte")[0] is True


def test_smart_output_sizing():
    conn = _sample_conn()

    small = execute_query(conn, "SELECT * FROM items LIMIT 5")
    assert small.success is True
    assert small.is_truncated is False
    assert len(small.display_df) == 5

    large = execute_query(conn, "SELECT * FROM items", full_threshold=20, preview_rows=10)
    assert large.success is True
    assert large.is_truncated is True
    assert large.total_rows == 50
    assert len(large.display_df) == 10
    assert len(large.full_df) == 50

    empty = execute_query(conn, "SELECT * FROM items WHERE id = 999")
    assert empty.success is True
    assert empty.total_rows == 0
    assert empty.is_truncated is False

    conn.close()