"""Exceptions raised by the queue."""


class ValidationError(ValueError):
    """The caller sent data the contract does not allow. Nothing was stored."""


class ConflictError(Exception):
    """A run_id already exists with a different request."""
