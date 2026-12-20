"""``@declared``: a function takes and answers its declared objects, checked every time it runs (2.2, plan P1).

The operator, 2026-12-16: *"every input and output accepts only these objects - no fallback"*. A step that takes a
JSON request names its ``input_*`` object; a step that answers JSON names its ``output_*`` object. Each call is
validated against the strict model rendered from the reference (``lib.models``), in the product as in the tests:

- the request is refused before the step does anything - :class:`~dbabrain.lib.model_rules.DeclarationError`,
  kind ``request``, naming the step and every field;
- an answer that breaks its declaration is the failure of the step that built it - the same error, kind
  ``internal`` - and the run never goes on with it, so the next run knows which step to retry.

What it returns is what the function returned, untouched: a caller reads the same dict it read before.

    @declared(takes="input_run_sql", answers="output_run_sql")
    def run_sql(request: dict[str, Any]) -> dict[str, Any]: ...

``request`` names the parameter that carries the input (``request`` unless said). ``or_none`` declares that the
step may answer ``None`` - nothing to say (an entry that records no RMAN chain) - and it is the only answer that
skips the model. ``attribute`` names the attribute of the answer that is the declared object, for a step whose
answer is a result object carrying it (a backup run's ``metadata``).

Declaring costs nothing at import: the name is checked against the reference, the class is built at the first call.
"""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import Any, TypeVar

from dbabrain.lib.model_rules import validated

F = TypeVar("F", bound=Callable[..., Any])


def declared(*, takes: str = "", answers: str = "", request: str = "request", or_none: bool = False,
             attribute: str = "") -> Callable[[F], F]:
    """Hold a function to its declared input (``takes``) and output (``answers``) objects."""
    if not takes and not answers:
        raise ValueError("@declared names the object it takes, the one it answers, or both")
    if attribute and not answers:
        raise ValueError("@declared(attribute=...) names where the answered object is: it needs answers=")
    from dbabrain.lib import models

    for name in (takes, answers):
        if name and name not in models.MODELS:
            # A name the reference does not have fails where the function is defined.
            raise KeyError(f"@declared names {name!r}, which the reference does not declare")

    def wrap(function: F) -> F:
        step = f"{function.__module__}.{function.__qualname__}"
        signature = inspect.signature(function)
        if takes and request not in signature.parameters:
            raise ValueError(f"{step}: @declared(takes={takes!r}) names the parameter {request!r}, "
                             f"which it does not have")

        @functools.wraps(function)
        def run(*args: Any, **kwargs: Any) -> Any:
            if takes:
                bound = signature.bind(*args, **kwargs)
                bound.apply_defaults()
                validated(takes, bound.arguments[request], where=f"{step} request", side="input")
            answer = function(*args, **kwargs)
            if answers and not (or_none and answer is None):
                held = getattr(answer, attribute) if attribute else answer
                validated(answers, held, where=f"{step} answer" + (f".{attribute}" if attribute else ""),
                          side="output")
            return answer

        run.__declared__ = {"takes": takes, "answers": answers, "or_none": or_none,  # type: ignore[attr-defined]
                            "attribute": attribute}
        return run  # type: ignore[return-value]

    return wrap
