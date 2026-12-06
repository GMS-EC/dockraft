import contextvars
import threading
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any, Callable, Dict, Iterator, Optional

current_instance_id: ContextVar[str] = ContextVar("dockraft_instance_id", default="default")
current_user_ctx: ContextVar[Optional[Dict[str, Any]]] = ContextVar("dockraft_current_user", default=None)


def get_current_instance_id() -> str:
    return current_instance_id.get()


def set_current_instance_id(instance_id: str) -> Token:
    return current_instance_id.set(instance_id or "default")


def reset_current_instance_id(token: Token) -> None:
    current_instance_id.reset(token)


@contextmanager
def instance_scope(instance_id: str) -> Iterator[None]:
    """Context manager that binds current_instance_id for the duration of the block."""
    token = set_current_instance_id(instance_id)
    try:
        yield
    finally:
        reset_current_instance_id(token)


def get_current_user_ctx() -> Optional[Dict[str, Any]]:
    return current_user_ctx.get()


def set_current_user_ctx(user: Optional[Dict[str, Any]]) -> Token:
    return current_user_ctx.set(user)


def reset_current_user_ctx(token: Token) -> None:
    current_user_ctx.reset(token)


def run_in_thread_with_context(
    target: Callable[..., Any],
    *args: Any,
    daemon: bool = True,
    name: Optional[str] = None,
    **kwargs: Any,
) -> threading.Thread:
    """Starts a threading.Thread preserving the caller's ContextVars (instance_id, user)."""
    ctx = contextvars.copy_context()
    t = threading.Thread(
        target=ctx.run,
        args=(target, *args),
        kwargs=kwargs,
        daemon=daemon,
        name=name,
    )
    t.start()
    return t


class ScopedManagerProxy:
    """
    Transparent proxy that routes attribute reads/writes/deletes and __dict__
    to the active InstanceRuntime's manager based on current_instance_id ContextVar.
    Supports pytest monkeypatch and unittest.mock.patch cleanly across Python 3.10-3.14.
    """

    __slots__ = ("_attr_name",)

    def __init__(self, attr_name: str):
        object.__setattr__(self, "_attr_name", attr_name)

    def _get_target(self) -> Any:
        from app.core.instance_registry import instance_registry
        runtime = instance_registry.get_current()
        return getattr(runtime, object.__getattribute__(self, "_attr_name"))

    @property
    def __dict__(self) -> Dict[str, Any]:
        return self._get_target().__dict__

    def __getattr__(self, name: str) -> Any:
        return getattr(self._get_target(), name)

    def __setattr__(self, name: str, value: Any) -> None:
        setattr(self._get_target(), name, value)

    def __delattr__(self, name: str) -> None:
        delattr(self._get_target(), name)

    def __repr__(self) -> str:
        return repr(self._get_target())

