"""The AI that reads bid documents, behind one small interface so it can be replaced or faked."""

import base64
import logging
from dataclasses import dataclass
from decimal import Decimal
from functools import lru_cache
from typing import Protocol

import anthropic
from pydantic import BaseModel, ValidationError

from app.config import get_settings
from app.errors import AppError

log = logging.getLogger("llm")
# US dollars per million tokens (input, output). A model that is not listed shows no cost.
PRICES = {
    "claude-opus-5-6": (Decimal(4), Decimal(20)),
    "claude-opus-5-5": (Decimal(4), Decimal(20)),
    "claude-sonnet-5-6": (Decimal(2), Decimal(10)),
}


class AiError(AppError):
    """Trying again by itself will not help. The message is safe to show."""


class AiBusy(AppError):
    """Nothing is wrong with the document, so it waits and is tried again. With `minutes`, no other document
    could be read now either, and all of them wait that long."""

    def __init__(self, message: str, minutes: int | None = None):
        super().__init__(message)
        self.minutes = minutes


@dataclass(frozen=True)
class Answer[T: BaseModel]:
    data: T
    model: str
    input_tokens: int
    output_tokens: int
    cost_usd: Decimal | None


class LLMProvider(Protocol):
    model: str

    def read_pdf[T: BaseModel](self, pdf: bytes, system: str, question: str, shape: type[T]) -> Answer[T]: ...


class AnthropicProvider:
    def __init__(self, api_key: str, model: str):
        self.client = anthropic.Anthropic(api_key=api_key, timeout=600.0)
        self.model = model

    def read_pdf[T: BaseModel](self, pdf: bytes, system: str, question: str, shape: type[T]) -> Answer[T]:
        try:
            with self.client.beta.messages.stream(
                model=self.model,
                max_tokens=64_000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=system,
                output_config={
                    "effort": "medium",
                    "format": {"type": "json_schema", "schema": anthropic.transform_schema(shape)},
                },
                messages=[
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "document",
                                "source": {
                                    "type": "base64",
                                    "media_type": "application/pdf",
                                    "data": base64.standard_b64encode(pdf).decode(),
                                },
                            },
                            {"type": "text", "text": question},
                        ],
                    }
                ],
            ) as stream:
                message = stream.get_final_message()
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError):
            raise AiBusy(
                "Claude did not accept the API key. An admin must check ANTHROPIC_API_KEY in .env.", 60
            ) from None
        except anthropic.NotFoundError:
            raise AiBusy(f"Claude does not know the model '{self.model}'. Check LLM_MODEL.", 60) from None
        except anthropic.RateLimitError:
            raise AiBusy("Claude is receiving too many requests from this account.", 5) from None
        except anthropic.APIStatusError as exc:
            log.warning("Claude answered %s: %s", exc.status_code, exc.message)
            if exc.status_code >= 500:
                raise AiBusy("Claude is not available right now.") from None
            if "credit balance" in str(exc.message):
                raise AiBusy(
                    "The Claude account has no credit left. An admin must add some in the Claude Console.", 60
                ) from None
            raise AiError(f"Claude could not accept this document (error {exc.status_code}).") from None
        except anthropic.APIConnectionError:
            raise AiBusy("Could not reach Claude. Check the internet connection.", 5) from None

        if message.stop_reason != "end_turn":
            log.warning("Claude stopped early: %s", message.stop_reason)
            reasons = {
                "max_tokens": "The document is too long to read in one go.",
                "refusal": "Claude declined to read this document.",
            }
            raise AiError(reasons.get(message.stop_reason, "Claude did not give a usable answer. Try again."))
        text = "".join(block.text for block in message.content if block.type == "text")
        try:
            data = shape.model_validate_json(text)
        except ValidationError:
            raise AiError("Claude's answer was not in the expected form. Try again.") from None
        used = message.usage
        read = (
            used.input_tokens + (used.cache_creation_input_tokens or 0) + (used.cache_read_input_tokens or 0)
        )
        price = PRICES.get(message.model)
        cost = (read * price[0] + used.output_tokens * price[1]) / 1_000_000 if price else None
        return Answer(data, message.model, read, used.output_tokens, cost)


@lru_cache
def get_llm() -> LLMProvider | None:
    """None when no reader is set up."""
    settings = get_settings()
    if settings.llm_provider == "mock":
        from app.mock_llm import MockProvider

        return MockProvider()
    if settings.anthropic_api_key:
        return AnthropicProvider(settings.anthropic_api_key, settings.llm_model)
    return None
