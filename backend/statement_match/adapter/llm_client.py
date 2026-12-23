import json
import logging
import time
from typing import Any

from openai import OpenAI
from openai.types.shared_params import ResponseFormatJSONSchema

from config import config

logger = logging.getLogger(__name__)

RESPONSE_FORMAT: ResponseFormatJSONSchema = {
    "type": "json_schema",
    "json_schema": {
        "name": "statement_match",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "results": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "transaction_id": {"type": "integer"},
                            "matched": {"type": "boolean"},
                            "amount_eur": {"type": ["integer", "null"]},
                            "confidence": {"type": "number"},
                            "statement_excerpt": {"type": ["string", "null"]},
                            "reason": {"type": "string"},
                        },
                        "required": [
                            "transaction_id",
                            "matched",
                            "amount_eur",
                            "confidence",
                            "statement_excerpt",
                            "reason",
                        ],
                        "additionalProperties": False,
                    },
                }
            },
            "required": ["results"],
            "additionalProperties": False,
        },
    },
}


class LlmProviderError(Exception):
    pass


class StatementMatchLlmClient:
    def __init__(self):
        self.model = config.statement_match_model

    def match_statement(self, prompt: str) -> dict[str, Any]:
        if not self.model:
            raise LlmProviderError("Statement match model is not configured.")

        client = OpenAI(
            base_url=config.statement_match_base_url,
            api_key=config.statement_match_api_key,
        )

        started_at = time.monotonic()
        try:
            response = client.chat.completions.create(
                model=self.model,
                reasoning_effort="low",
                max_completion_tokens=config.statement_match_max_tokens,
                store=False,  # the prompt contains the bank statement
                response_format=RESPONSE_FORMAT,
                messages=[
                    {
                        "role": "system",
                        "content": "You match transactions to statement text and return JSON only.",
                    },
                    {"role": "user", "content": prompt},
                ],
            )
        except Exception as exc:
            raise LlmProviderError("Statement match provider request failed.") from exc

        duration_ms = round((time.monotonic() - started_at) * 1000)
        usage = response.usage
        logger.info(
            "statement_match_llm_response duration_ms=%s input_tokens=%s output_tokens=%s",
            duration_ms,
            usage.prompt_tokens if usage else None,
            usage.completion_tokens if usage else None,
        )

        content = response.choices[0].message.content if response.choices else None
        if not content:
            raise LlmProviderError("Statement match provider returned no content.")

        try:
            return json.loads(content)
        except json.JSONDecodeError as exc:
            raise LlmProviderError("Statement match provider returned invalid JSON.") from exc
