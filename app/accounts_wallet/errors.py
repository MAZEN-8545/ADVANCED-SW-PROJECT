"""Errors raised by the Accounts and Wallet module."""


class WalletError(Exception):
    """Base class for every wallet error."""


class WalletNotFoundError(WalletError):
    pass


class InvalidAmountError(WalletError):
    pass


class InvalidReferenceError(WalletError):
    pass


class InsufficientFundsError(WalletError):
    pass


class DuplicateHoldError(WalletError):
    """A hold already exists for this payment reference."""
