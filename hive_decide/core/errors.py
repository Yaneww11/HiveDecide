"""The single error that every core module raises for invalid input."""


class CoreInputError(ValueError):
    """Input breaks a method's preconditions; the message names the wrong value."""
