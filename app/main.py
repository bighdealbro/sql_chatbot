import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import streamlit as st

from app.agent import SQLAgent
from app.db import DataSession
from app.executor import execute_query

st.set_page_config(page_title="SQL Chatbot", page_icon="🗄️", layout="wide")


def init_state() -> None:
    if "db" not in st.session_state:
        st.session_state.db = DataSession()
    if "loaded_files" not in st.session_state:
        st.session_state.loaded_files = set()
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if "agent" not in st.session_state:
        st.session_state.agent = SQLAgent()


def render_assistant_message(msg: dict, idx: int) -> None:
    """Render a stored assistant message (clarification, SQL + data, or error)."""
    st.markdown(msg["content"])

    if msg.get("sql_query"):
        st.code(msg["sql_query"], language="sql")

    if msg.get("status_message"):
        if msg.get("is_error"):
            st.error(msg["status_message"])
        elif msg.get("is_truncated"):
            st.warning(msg["status_message"])
        else:
            st.caption(msg["status_message"])

    if msg.get("display_df") is not None:
        st.dataframe(msg["display_df"], use_container_width=True)

    if msg.get("csv_bytes") is not None and msg.get("is_truncated"):
        st.download_button(
            label=f"⬇️ Download full result ({msg['total_rows']:,} rows CSV)",
            data=msg["csv_bytes"],
            file_name=f"query_result_{idx}.csv",
            mime="text/csv",
            key=f"download_{idx}",
        )


init_state()

# ---------------- Sidebar: File Upload & Schema ----------------
with st.sidebar:
    st.header("📂 Upload Data")
    uploaded_files = st.file_uploader(
        "Upload CSV or Excel files (multi-table & multi-sheet supported)",
        type=["csv", "xlsx", "xls"],
        accept_multiple_files=True,
    )

    if uploaded_files:
        for file in uploaded_files:
            file_key = f"{file.name}_{file.size}"
            if file_key not in st.session_state.loaded_files:
                try:
                    tables = st.session_state.db.load_file(file, file.name)
                    st.session_state.loaded_files.add(file_key)
                    st.success(f"Loaded `{file.name}` → {', '.join(f'`{t}`' for t in tables)}")
                except Exception as e:
                    st.error(f"Failed to load `{file.name}`: {e}")

    st.divider()
    st.subheader("Detected Tables")
    if st.session_state.db.tables:
        for table in st.session_state.db.tables:
            with st.expander(f"📄 {table}"):
                cols = st.session_state.db.conn.execute(f'DESCRIBE "{table}"').fetchall()
                for col_name, col_type, *_ in cols:
                    st.text(f"• {col_name} ({col_type})")
    else:
        st.info("Upload at least one `.csv` or `.xlsx` file to begin.")

    st.divider()
    if st.button("🗑️ Reset Session", use_container_width=True):
        st.session_state.db.close()
        for key in ["db", "loaded_files", "messages"]:
            st.session_state.pop(key, None)
        st.rerun()

# ---------------- Main Area: Chat Interface ----------------
st.title("🗄️ SQL Chatbot")
st.caption("Upload one or more CSV/XLSX files, ask questions in plain English, and get verified DuckDB SQL + results.")

for idx, msg in enumerate(st.session_state.messages):
    with st.chat_message(msg["role"]):
        if msg["role"] == "assistant":
            render_assistant_message(msg, idx)
        else:
            st.markdown(msg["content"])

if prompt := st.chat_input("Ask a question about your data..."):
    if not st.session_state.db.tables:
        st.warning("Please upload a CSV or Excel file in the sidebar first.")
        st.stop()

    # 1. Show & store user message
    st.session_state.messages.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    # 2. Build clean text-only history for Gemini
    llm_history = [
        {"role": m["role"], "content": m["content"]}
        for m in st.session_state.messages
    ]
    schema_summary = st.session_state.db.get_schema_summary()

    # 3. Call Gemini & execute SQL (with 1 automatic self-heal retry)
    with st.chat_message("assistant"):
        with st.spinner("Thinking..."):
            try:
                agent_res = st.session_state.agent.ask(schema_summary, llm_history)

                if agent_res.action == "clarify":
                    assistant_msg = {
                        "role": "assistant",
                        "content": agent_res.message,
                    }
                else:
                    sql = agent_res.sql_query or ""
                    exec_res = execute_query(st.session_state.db.conn, sql)

                    # Self-heal once if DuckDB returned an execution error
                    if not exec_res.success and exec_res.error:
                        retry_res = st.session_state.agent.ask(
                            schema_summary,
                            llm_history,
                            error_context=exec_res.error,
                        )
                        if retry_res.action == "sql" and retry_res.sql_query:
                            agent_res = retry_res
                            exec_res = execute_query(st.session_state.db.conn, retry_res.sql_query)

                    csv_bytes = (
                        exec_res.full_df.to_csv(index=False).encode("utf-8")
                        if exec_res.full_df is not None and exec_res.is_truncated
                        else None
                    )

                    assistant_msg = {
                        "role": "assistant",
                        "content": agent_res.message,
                        "sql_query": exec_res.sql_query,
                        "status_message": exec_res.status_message,
                        "is_error": not exec_res.success,
                        "is_truncated": exec_res.is_truncated,
                        "display_df": exec_res.display_df,
                        "total_rows": exec_res.total_rows,
                        "csv_bytes": csv_bytes,
                    }

            except Exception as e:
                assistant_msg = {
                    "role": "assistant",
                    "content": "Something went wrong while processing your request.",
                    "status_message": str(e),
                    "is_error": True,
                }

        st.session_state.messages.append(assistant_msg)
        render_assistant_message(assistant_msg, len(st.session_state.messages) - 1)