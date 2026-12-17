"""English notification templates for payment events."""

from dataclasses import dataclass
from typing import Protocol

FALLBACK_FAILURE_REASON = "biller refused payment"


@dataclass(frozen=True)
class TemplateContext:
    reference: str
    reason: str | None = None


class TemplateRenderer(Protocol):
    def render(self, template_code: str, context: TemplateContext) -> str: ...


class EnglishTemplateRenderer:
    def render(self, template_code: str, context: TemplateContext) -> str:
        match template_code:
            case "payment.completed":
                return f"Your payment {context.reference} was successful."
            case "payment.failed":
                # Avoid showing customers an empty reason or the word "None".
                reason = (context.reason or "").strip() or FALLBACK_FAILURE_REASON
                return (
                    f"Your payment {context.reference} failed. Reason: {reason}. "
                    "Your funds have been returned."
                )
            case "payment.unknown":
                return f"Your payment {context.reference} is still being processed."
            case _:
                raise ValueError(f"unknown template code: {template_code}")
