import re
from dataclasses import dataclass
from typing import Optional

import duckdb
import pandas as pd

# Destructive or filesystem-modifying SQL keywords we refuse to execute
FORBIDDEN_KEYWORDS = re.compile(
    r"\b(DROP|DELETE|INSERT|UPDATE|ALTER|CREATE|TRUNCATE|REPLACE|ATTACH|DETACH|COPY|EXPORT|IMPORT|PRAGMA)\b",
    re.IGNORECASE,
)

ALLOWED_START = re.compile(r"^\s*(SELECT|WITH|DESCRIBE|SHOW|EXPLAIN)\b", re.IGNORECASE)


@dataclass
class ExecutionResult:
    success: bool
    sql_query: str
    full_df: Optional[pd.DataFrame] = None
    display_df: Optional[pd.DataFrame] = None
    total_rows: int = 0
    is_truncated: bool = False
    error: Optional[str] = None
    status_message: str = ""


def validate_sql_safety(sql_query: str) -> tuple[bool, str]:
    """Validate that a SQL query is a single, read-only statement."""
    if not sql_query or not sql_query.strip():
        return False, "The SQL query was empty."

    cleaned = sql_query.strip().rstrip(";").strip()

    # Block multiple statements separated by semicolons
    if ";" in cleaned:
        return False, "Only a single read-only SQL query is allowed at a time."

    if not ALLOWED_START.match(cleaned):
        return False, "Only read-only queries (SELECT / WITH) are permitted."

    match = FORBIDDEN_KEYWORDS.search(cleaned)
    if match:
        return False, f"Blocked unsafe SQL keyword: '{match.group(1).upper()}'."

    return True, cleaned


def execute_query(
    conn: duckdb.DuckDBPyConnection,
    sql_query: str,
    full_threshold: int = 20,
    preview_rows: int = 10,
) -> ExecutionResult:
    """
    Safely execute a read-only DuckDB query and apply smart output sizing.
    - If rows <= full_threshold: returns the entire result.
    - If rows > full_threshold: returns a snippet of preview_rows + keeps full_df for download.
    """
    is_safe, result_or_error = validate_sql_safety(sql_query)
    if not is_safe:
        return ExecutionResult(
            success=False,
            sql_query=sql_query,
            error=result_or_error,
            status_message=result_or_error,
        )

    safe_sql = result_or_error

    try:
        full_df = conn.execute(safe_sql).df()
        total_rows = len(full_df)

        if total_rows == 0:
            return ExecutionResult(
                success=True,
                sql_query=safe_sql,
                full_df=full_df,
                display_df=full_df,
                total_rows=0,
                is_truncated=False,
                status_message="Query ran successfully, but returned 0 rows.",
            )

        if total_rows <= full_threshold:
            return ExecutionResult(
                success=True,
                sql_query=safe_sql,
                full_df=full_df,
                display_df=full_df,
                total_rows=total_rows,
                is_truncated=False,
                status_message=f"Showing all {total_rows} row(s).",
            )

        display_df = full_df.head(preview_rows)
        return ExecutionResult(
            success=True,
            sql_query=safe_sql,
            full_df=full_df,
            display_df=display_df,
            total_rows=total_rows,
            is_truncated=True,
            status_message=(
                f"Output is large ({total_rows:,} rows). "
                f"Showing a snippet of the first {preview_rows} rows — download the CSV below for the full result."
            ),
        )

    except duckdb.Error as e:
        return ExecutionResult(
            success=False,
            sql_query=safe_sql,
            error=str(e),
            status_message=f"SQL Execution Error: {e}",
        )
    except Exception as e:
        return ExecutionResult(
            success=False,
            sql_query=safe_sql,
            error=str(e),
            status_message=f"Unexpected error while running query: {e}",
        )