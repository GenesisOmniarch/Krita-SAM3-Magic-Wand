from .base import ConceptPrompt, Engine, Instance, PointPrompt


def create_engine(kind: str, **kwargs) -> Engine:
    """Factory: ``sam3.1`` (default) or ``mock``."""
    kind = (kind or "sam3.1").lower()
    if kind in ("mock", "test"):
        from .mock import MockEngine

        return MockEngine()
    if kind in ("sam3.1", "sam31", "sam3.1-multiplex", "multiplex"):
        from .sam31 import Sam31Engine

        return Sam31Engine(**kwargs)
    raise ValueError(f"unknown engine: {kind}")


__all__ = ["ConceptPrompt", "Engine", "Instance", "PointPrompt", "create_engine"]
