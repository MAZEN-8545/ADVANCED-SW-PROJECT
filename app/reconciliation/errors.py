"""Errors raised by the Reconciliation module."""


class ReconciliationError(Exception):
    """Base class for every reconciliation domain error."""


class ReportNotFoundError(ReconciliationError):
    """No reconciliation report exists for the requested id."""


class DifferenceNotFoundError(ReconciliationError):
    """No reconciliation difference exists for the requested id."""


class InvalidReviewNoteError(ReconciliationError):
    """The resolution note is blank or exceeds the stored length."""


class DifferenceAlreadyReviewedError(ReconciliationError):
    """The flagged difference has already been closed by support."""


class InvalidSettlementError(ReconciliationError):
    """The uploaded file or its metadata violates the settlement contract."""


class UnknownBillerError(ReconciliationError):
    """The settlement belongs to a biller PayLink does not know."""


class InvalidSettlementFileError(InvalidSettlementError):
    """The CSV text failed the strict settlement parser."""

    def __init__(self, message: str, line_number: int) -> None:
        super().__init__(message)
        self.line_number = line_number
