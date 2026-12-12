"""The plain data types a caller hands to run_agent."""

from collections.abc import Callable
from dataclasses import dataclass, field


class Transient(Exception):
    """A tool raises this for an error worth retrying at once."""


@dataclass
class Tool:
    name: str
    fn: Callable  # called as fn(**args)
    params: dict[str, type] = field(default_factory=dict)  # every param is required
    gated: bool = False  # needs the user's approval before it runs
    secret_params: tuple[str, ...] = ()  # values that must reach fn and nothing else


@dataclass
class AgentConfig:
    max_steps: int = 20
    max_invalid_replies: int = 3
    transient_retries: int = 2
    max_context_chars: int = 20_000
