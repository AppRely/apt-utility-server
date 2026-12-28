from contextvars import ContextVar

_usage_context = ContextVar("ai_assistant_claude_usage", default=None)


def _empty_usage():
    return {
        "api_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_creation": 0,
        "cache_read": 0,
        "total_input_tokens": 0,
        "total_tokens": 0,
    }


def start_usage_tracking():
    """Start usage tracking for the current request context."""
    return _usage_context.set(_empty_usage())


def reset_usage(token=None):
    """Return and clear usage tracking, optionally restoring a prior context."""
    usage = get_usage()
    if token is None:
        _usage_context.set(None)
    else:
        _usage_context.reset(token)
    return usage


def get_usage():
    usage = _usage_context.get()
    return dict(usage) if usage is not None else None


def record_usage(response):
    """Record token usage from one successful Anthropic response."""
    usage = _usage_context.get()
    if usage is None:
        return

    response_usage = getattr(response, "usage", None)
    if response_usage is None:
        return

    input_tokens = getattr(response_usage, "input_tokens", 0) or 0
    output_tokens = getattr(response_usage, "output_tokens", 0) or 0
    cache_creation = getattr(response_usage, "cache_creation_input_tokens", 0) or 0
    cache_read = getattr(response_usage, "cache_read_input_tokens", 0) or 0
    total_input_tokens = input_tokens + cache_creation + cache_read

    usage["api_calls"] += 1
    usage["input_tokens"] += input_tokens
    usage["output_tokens"] += output_tokens
    usage["cache_creation"] += cache_creation
    usage["cache_read"] += cache_read
    usage["total_input_tokens"] += total_input_tokens
    usage["total_tokens"] += total_input_tokens + output_tokens
