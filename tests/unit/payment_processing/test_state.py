from itertools import product

import pytest

from app.payment_processing.state import IllegalTransition, PaymentState, PaymentStatus

LEGAL = {
    ("Initiated", "FundsHeld"),
    ("Initiated", "Rejected"),
    ("FundsHeld", "SentToBiller"),
    ("SentToBiller", "Completed"),
    ("SentToBiller", "Failed"),
    ("SentToBiller", "Unknown"),
    ("Unknown", "Completed"),
    ("Unknown", "Failed"),
    ("Failed", "Refunded"),
}


@pytest.mark.parametrize(("current", "target"), tuple(product(PaymentStatus, repeat=2)))
def test_transition_matrix(current, target):
    payment = PaymentState(current)
    assert payment.can_transition_to(target) == ((current, target) in LEGAL)
    if (current, target) in LEGAL:
        payment.transition_to(target)
        assert payment.status == target
    else:
        with pytest.raises(IllegalTransition):
            payment.transition_to(target)
        assert payment.status == current
