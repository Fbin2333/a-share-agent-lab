from __future__ import annotations

__all__ = ["AgentBulletinBoard", "IntelSnapshot"]


def __getattr__(name: str):
    if name == "AgentBulletinBoard":
        from .bulletin_board import AgentBulletinBoard

        return AgentBulletinBoard
    if name == "IntelSnapshot":
        from .snapshot import IntelSnapshot

        return IntelSnapshot
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
