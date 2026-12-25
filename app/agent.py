from typing import Literal, Optional

from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from app.config import settings


class AgentResponse(BaseModel):
    action: Literal["clarify", "sql"] = Field(
        description="Use 'clarify' if the user's question is ambiguous or missing details; use 'sql' when you have enough info to write an exact DuckDB SQL query."
    )
    message: str = Field(
        description="If action is 'clarify', a concise follow-up question. If action is 'sql', a brief 1-sentence explanation of what the query calculates."
    )
    sql_query: Optional[str] = Field(
        default=None,
        description="The executable DuckDB SQL query (SELECT or WITH only). Must be null when action is 'clarify'.",
    )


def _build_system_prompt(schema_summary: str) -> str:
    return f"""You are an expert DuckDB SQL assistant.
Your job is to help users query their uploaded CSV/XLSX tables accurately.

Here is the exact database schema and sample rows:
{schema_summary}

Rules:
1. Only use table names and column names that exist in the schema above.
2. Always generate valid DuckDB SQL (read-only SELECT or WITH queries only). Never use INSERT, UPDATE, DELETE, DROP, or ALTER.
3. Support multi-table JOINs, CTEs (WITH clauses), aggregations, and subqueries whenever needed.
4. If the user's question is ambiguous (e.g., unclear metric like "top customers" without specifying revenue vs. order count, multiple possible date columns, or unclear join condition), set action='clarify' and ask ONE short, specific clarifying question.
5. If the question is clear (or the user just answered your clarifying question), set action='sql', provide the SQL in sql_query, and write a brief explanation in message.
6. If the requested data does not exist in the tables, set action='clarify' and explain what columns are available.
"""


class SQLAgent:
    """Wraps Google Gemini 3.5 Flash with structured outputs for SQL generation and clarification."""

    def __init__(
        self,
        model: str = "gemini-3.5-flash",
        thinking_level: Literal["LOW", "MEDIUM", "HIGH", "XHIGH"] = "MEDIUM",
    ) -> None:
        settings.validate()
        self.client = genai.Client(api_key=settings.GEMINI_API_KEY)
        self.model = model
        self.thinking_level = thinking_level

    def ask(
        self,
        schema_summary: str,
        chat_history: list[dict[str, str]],
        error_context: Optional[str] = None,
    ) -> AgentResponse:
        """
        Send conversation history + schema to Gemini and return a validated AgentResponse.
        chat_history format: [{"role": "user" | "assistant", "content": "..."}]
        """
        contents: list[types.Content] = []
        for msg in chat_history:
            role = "model" if msg["role"] == "assistant" else "user"
            contents.append(
                types.Content(role=role, parts=[types.Part.from_text(text=msg["content"])])
            )

        if error_context:
            contents.append(
                types.Content(
                    role="user",
                    parts=[
                        types.Part.from_text(
                            text=f"The previous SQL query failed with this DuckDB error:\n{error_context}\nPlease fix the SQL query."
                        )
                    ],
                )
            )

        response = self.client.models.generate_content(
            model=self.model,
            contents=contents,
            config=types.GenerateContentConfig(
                system_instruction=_build_system_prompt(schema_summary),
                response_mime_type="application/json",
                response_schema=AgentResponse,
                temperature=0.0,
                thinking_config=types.ThinkingConfig(
                    thinking_level=self.thinking_level,
                ),
            ),
        )

        return AgentResponse.model_validate_json(response.text)
