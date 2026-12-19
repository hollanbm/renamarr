from collections.abc import Callable

from renamarr.exceptions import ArrOperationError
from renamarr.telemetry.http import ArrOperation, arr_api_call


def require[Value](value: Value | None, message: str) -> Value:
    """Return a required generated-client value or raise a type error."""
    if value is None:
        raise TypeError(message)
    return value


def translate_api_error[Result, Error: Exception](
    service: str,
    caught_exception: type[Error],
    operation: ArrOperation,
    verb: str,
    target: str,
    action: Callable[[], Result],
) -> Result:
    """Run an API action and translate expected client errors."""
    try:
        with arr_api_call.set(operation):
            return action()
    except caught_exception as error:
        raise ArrOperationError(f"{verb} {service} {target} failed: {error}") from error
