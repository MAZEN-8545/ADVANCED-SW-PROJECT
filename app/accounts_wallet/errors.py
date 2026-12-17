"""Errors raised by the Accounts and Wallet module."""


class WalletError(Exception):
    """Base class for every wallet error."""


class WalletNotFoundError(WalletError):
    pass


class AccountNotFoundError(WalletError):
    """No account exists for the requested id."""


class AccountBlockedError(WalletError):
    """The account may view money but cannot start new money-in operations (A24)."""


class AccountAlreadyBlockedError(WalletError):
    """The account is already effectively blocked."""


class AccountNotBlockedError(WalletError):
    """The account is not currently blocked."""


class InvalidBlockReasonError(WalletError):
    """The block reason is missing, blank or longer than the column allows."""


class InvalidBlockedUntilError(WalletError):
    """The temporary block expiry is missing a timezone or is not in the future."""


class CustomerOnlyError(WalletError):
    """Only customer accounts may use the customer-only operation."""


class InvalidVerificationOutcomeError(WalletError):
    """The simulated verification outcome is not approved or rejected."""


class InvalidIdempotencyKeyError(WalletError):
    """The idempotency key is missing or outside the accepted length."""


class IdempotencyConflictError(WalletError):
    """The same idempotency key was reused for a different request payload."""


class InvalidCardError(WalletError):
    """The simulated card token is not one of the accepted test tokens."""


class PhoneAlreadyRegisteredError(WalletError):
    """The phone number already belongs to an account."""


class TerminalCodeAlreadyRegisteredError(WalletError):
    """The agent terminal code already belongs to an account."""


class InvalidAmountError(WalletError):
    pass


class InvalidReferenceError(WalletError):
    pass


class InsufficientFundsError(WalletError):
    pass


class DuplicateHoldError(WalletError):
    """A hold already exists for this payment reference."""


class HoldNotFoundError(WalletError):
    """No funds hold exists for this payment reference."""


class HoldStateError(WalletError):
    """The hold is not in a state that allows this operation."""


class HoldAmountMismatchError(WalletError):
    """The requested amount does not match the amount that was held."""
