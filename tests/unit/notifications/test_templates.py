"""Template rendering contracts for Notifications.

Pure unit tests: no database, provider, or Payment Processing dependencies.
"""

import inspect
from dataclasses import FrozenInstanceError, is_dataclass

import pytest

from app.notifications.templates import (
    EnglishTemplateRenderer,
    TemplateContext,
    TemplateRenderer,
)


def test_template_context_is_frozen_dataclass():
    assert is_dataclass(TemplateContext)
    context = TemplateContext(reference="PL-100")
    assert context.reason is None

    with pytest.raises(FrozenInstanceError):
        context.reference = "PL-200"
    with pytest.raises(FrozenInstanceError):
        context.reason = "changed"


def test_template_renderer_exposes_render_signature():
    signature = inspect.signature(TemplateRenderer.render)

    assert list(signature.parameters) == ["self", "template_code", "context"]
    assert signature.parameters["template_code"].annotation in (str, "str")
    assert signature.parameters["context"].annotation in (TemplateContext, "TemplateContext")
    assert signature.return_annotation in (str, "str")

    concrete_signature = inspect.signature(EnglishTemplateRenderer.render)
    assert list(concrete_signature.parameters) == list(signature.parameters)


def test_payment_completed_renders_success_message():
    renderer = EnglishTemplateRenderer()
    context = TemplateContext(reference="PL-100")

    assert (
        renderer.render("payment.completed", context)
        == "Your payment PL-100 was successful."
    )


def test_payment_failed_renders_reason_and_refund():
    renderer = EnglishTemplateRenderer()
    context = TemplateContext(reference="PL-101", reason="Insufficient biller balance")

    assert renderer.render("payment.failed", context) == (
        "Your payment PL-101 failed. Reason: Insufficient biller balance. "
        "Your funds have been returned."
    )


def test_payment_failed_without_reason_uses_safe_fallback():
    renderer = EnglishTemplateRenderer()
    context = TemplateContext(reference="PL-102", reason=None)

    content = renderer.render("payment.failed", context)

    assert "None" not in content
    assert content.startswith("Your payment PL-102 failed. Reason: ")
    assert content.endswith(". Your funds have been returned.")
    reason = content.removeprefix("Your payment PL-102 failed. Reason: ").removesuffix(
        ". Your funds have been returned."
    )
    assert reason.strip() != ""


def test_payment_unknown_renders_processing_message():
    renderer = EnglishTemplateRenderer()
    context = TemplateContext(reference="PL-103")

    assert (
        renderer.render("payment.unknown", context)
        == "Your payment PL-103 is still being processed."
    )


@pytest.mark.parametrize(
    ("template_code", "reason"),
    [
        ("payment.completed", "biller confirmed"),
        ("payment.unknown", "biller timeout"),
        ("payment.unknown", "biller unavailable"),
        ("payment.unknown", "biller result uncertain"),
        ("payment.unknown", "biller confirmation timed out"),
    ],
)
def test_technical_reasons_never_appear_in_completed_or_unknown_messages(
    template_code, reason
):
    renderer = EnglishTemplateRenderer()
    context = TemplateContext(reference="PL-104", reason=reason)

    content = renderer.render(template_code, context)

    assert reason not in content


@pytest.mark.parametrize("template_code", ["payment.refunded", "unknown", ""])
def test_unknown_template_code_raises_value_error(template_code):
    renderer = EnglishTemplateRenderer()
    context = TemplateContext(reference="PL-105")

    with pytest.raises(ValueError):
        renderer.render(template_code, context)
