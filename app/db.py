import re
from pathlib import Path
from typing import Any

import duckdb
import pandas as pd


def sanitize_identifier(name: str) -> str:
    """Convert any filename, sheet name, or column name into safe SQL snake_case."""
    cleaned = str(name).strip().lower()
    cleaned = re.sub(r"[^a-z0-9]+", "_", cleaned)
    cleaned = cleaned.strip("_")
    if not cleaned:
        cleaned = "col"
    if cleaned[0].isdigit():
        cleaned = f"t_{cleaned}"
    return cleaned


def _deduplicate_names(names: list[str]) -> list[str]:
    """Ensure duplicate sanitized column names stay unique (e.g., id, id_2)."""
    seen: dict[str, int] = {}
    result: list[str] = []
    for name in names:
        if name not in seen:
            seen[name] = 1
            result.append(name)
        else:
            seen[name] += 1
            result.append(f"{name}_{seen[name]}")
    return result


class DataSession:
    """Manages an isolated in-memory DuckDB instance for uploaded CSV/XLSX files."""

    def __init__(self) -> None:
        self.conn: duckdb.DuckDBPyConnection = duckdb.connect(database=":memory:")
        self.tables: list[str] = []

    def _register_dataframe(self, table_name: str, df: pd.DataFrame) -> str:
        safe_table = sanitize_identifier(table_name)
        # Ensure unique table names across multiple uploads
        base_name = safe_table
        counter = 2
        while safe_table in self.tables:
            safe_table = f"{base_name}_{counter}"
            counter += 1

        # Sanitize and deduplicate column names
        df = df.copy()
        df.columns = _deduplicate_names([sanitize_identifier(c) for c in df.columns])

        self.conn.register("_tmp_df", df)
        self.conn.execute(f'CREATE OR REPLACE TABLE "{safe_table}" AS SELECT * FROM _tmp_df')
        self.conn.unregister("_tmp_df")

        self.tables.append(safe_table)
        return safe_table

    def load_file(self, file_obj: Any, filename: str) -> list[str]:
        """Load a CSV or multi-sheet XLSX file into DuckDB. Returns created table names."""
        path = Path(filename)
        suffix = path.suffix.lower()
        stem = path.stem
        loaded: list[str] = []

        if suffix == ".csv":
            df = pd.read_csv(file_obj)
            loaded.append(self._register_dataframe(stem, df))
        elif suffix in {".xlsx", ".xls"}:
            sheets: dict[str, pd.DataFrame] = pd.read_excel(file_obj, sheet_name=None)
            for sheet_name, df in sheets.items():
                if df.empty and len(df.columns) == 0:
                    continue
                table_name = f"{stem}_{sheet_name}" if len(sheets) > 1 else stem
                loaded.append(self._register_dataframe(table_name, df))
        else:
            raise ValueError(f"Unsupported file type: {suffix}. Upload .csv or .xlsx.")

        return loaded

    def get_schema_summary(self, sample_rows: int = 3) -> str:
        """Return a clean text schema + sample rows for the LLM prompt."""
        if not self.tables:
            return "No tables loaded yet."

        sections: list[str] = []
        for table in self.tables:
            row_count = self.conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
            cols = self.conn.execute(f'DESCRIBE "{table}"').fetchall()
            col_lines = [f"  - {col[0]} ({col[1]})" for col in cols]

            sample_df = self.conn.execute(f'SELECT * FROM "{table}" LIMIT {sample_rows}').df()
            sample_str = sample_df.to_string(index=False)

            sections.append(
                f"Table: {table} ({row_count} rows)\n"
                f"Columns:\n" + "\n".join(col_lines) + "\n"
                f"Sample rows:\n{sample_str}"
            )

        return "\n\n".join(sections)

    def close(self) -> None:
        self.conn.close()