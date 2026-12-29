class ScribeError(Exception):
    pass


class ScribeStateTransitionError(ScribeError):
    pass


class ScribeScopeError(ScribeError):
    pass


class ScribeImmutabilityError(ScribeError):
    pass


class ScribeValidationError(ScribeError):
    pass
