class ScribeError(Exception):
    """Base domain exception for AI Medical Scribe."""


class ScribeStateTransitionError(ScribeError):
    """Raised when a request, draft, or source snapshot transition is invalid."""


class ScribeScopeError(ScribeError):
    """Raised when related Scribe objects do not match appointment/doctor scope."""


class ScribeImmutabilityError(ScribeError):
    """Raised when attempting to modify immutable Scribe fields or records."""


class ScribeValidationError(ScribeError):
    """Raised when Scribe domain invariants are invalid."""
