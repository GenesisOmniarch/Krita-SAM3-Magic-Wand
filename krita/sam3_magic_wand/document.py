"""Selection document: the list of prompted objects that make up a selection.

Pure Python (no Krita / Qt) so that it can be unit-tested.  Every mutating
method records an undo snapshot.
"""

from __future__ import annotations

import copy

OPS = ("add", "subtract", "intersect", "xor")

# logit offset per unit of the "sensitivity" slider (-1 .. +1)
SENSITIVITY_SCALE = 6.0


class SelectionDocument:
    def __init__(self):
        self.objects: list[dict] = []
        self.active_id: int | None = None
        self._next_id = 1
        self._undo: list[tuple] = []
        self._redo: list[tuple] = []

    # -- history ---------------------------------------------------------------

    def _snapshot(self) -> tuple:
        return (copy.deepcopy(self.objects), self.active_id, self._next_id)

    def _restore(self, snap: tuple) -> None:
        self.objects, self.active_id, self._next_id = copy.deepcopy(snap[0]), snap[1], snap[2]

    def checkpoint(self) -> None:
        """Record the current state before a change."""
        self._undo.append(self._snapshot())
        if len(self._undo) > 200:
            self._undo.pop(0)
        self._redo.clear()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._snapshot())
        self._restore(self._undo.pop())
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._snapshot())
        self._restore(self._redo.pop())
        return True

    # -- queries -----------------------------------------------------------------

    def get(self, oid: int | None) -> dict | None:
        for o in self.objects:
            if o["id"] == oid:
                return o
        return None

    @property
    def active(self) -> dict | None:
        return self.get(self.active_id)

    def is_empty(self) -> bool:
        return not self.objects

    # -- object creation -----------------------------------------------------------

    def _new(self, kind: str, op: str, **fields) -> dict:
        if op not in OPS:
            raise ValueError(op)
        o = {"id": self._next_id, "type": kind, "op": op}
        o.update(fields)
        self._next_id += 1
        self.objects.append(o)
        self.active_id = o["id"]
        return o

    def new_points_object(self, op: str = "add", point=None, label: int = 1, box=None, sensitivity: float = 0.0, method="points") -> dict:
        self.checkpoint()
        pts = [[float(point[0]), float(point[1]), int(label)]] if point is not None else []
        return self._new(
            "points",
            op,
            points=pts,
            box=[float(v) for v in box] if box is not None else None,
            sensitivity=float(sensitivity),
            method=method,
        )

    def new_concept_object(
        self,
        op: str = "add",
        text: str | None = None,
        box=None,
        box_label: int = 1,
        min_score: float = 0.5,
        seed=None,
    ) -> dict:
        """Open-vocabulary object: every instance matching a text, exemplar
        boxes, or the objects under seed clicks ("select all similar")."""
        self.checkpoint()
        boxes = [[float(v) for v in box] + [int(box_label)]] if box is not None else []
        seeds = [[float(seed[0]), float(seed[1]), int(box_label)]] if seed is not None else []
        return self._new(
            "concept",
            op,
            text=(text or "").strip() or None,
            boxes=boxes,
            seed_points=seeds,
            min_score=float(min_score),
            exclude=[],
            include=[],
        )

    # -- edits on the active object ------------------------------------------------------

    def add_point(self, x: float, y: float, label: int = 1, op_if_new: str = "add") -> dict:
        o = self.active
        if o is None or o["type"] != "points":
            return self.new_points_object(op_if_new, (x, y), label)
        self.checkpoint()
        o["points"].append([float(x), float(y), int(label)])
        return o

    def set_box(self, box, op_if_new: str = "add") -> dict:
        o = self.active
        if o is None or o["type"] != "points":
            return self.new_points_object(op_if_new, box=box)
        self.checkpoint()
        o["box"] = [float(v) for v in box]
        return o

    def add_exemplar(self, box, label: int = 1, op_if_new: str = "add") -> dict:
        o = self.active
        if o is None or o["type"] != "concept":
            return self.new_concept_object(op_if_new, box=box, box_label=label)
        self.checkpoint()
        o["boxes"].append([float(v) for v in box] + [int(label)])
        return o

    def add_seed(self, x: float, y: float, label: int = 1) -> dict | None:
        """Add a positive/negative example click to the active concept object."""
        o = self.active
        if o is None or o["type"] != "concept":
            return None
        self.checkpoint()
        o.setdefault("seed_points", []).append([float(x), float(y), int(label)])
        return o

    def remove_last_prompt(self) -> bool:
        """Remove the last click/box of the active object (object goes if empty)."""
        o = self.active
        if o is None:
            return False
        self.checkpoint()
        if o["type"] == "points":
            if o["points"]:
                o["points"].pop()
            elif o.get("box"):
                o["box"] = None
            if not o["points"] and not o.get("box"):
                self._delete(o["id"])
        else:
            seeds = o.setdefault("seed_points", [])
            if seeds:
                seeds.pop()
            elif o["boxes"]:
                o["boxes"].pop()
            if not o["boxes"] and not seeds and not o.get("text"):
                self._delete(o["id"])
        return True

    def toggle_instance(self, oid: int, index: int, currently_selected: bool) -> None:
        o = self.get(oid)
        if o is None or o["type"] != "concept":
            return
        self.checkpoint()
        inc, exc = o.setdefault("include", []), o.setdefault("exclude", [])
        if currently_selected:
            if index in inc:
                inc.remove(index)
            if index not in exc:
                exc.append(index)
        else:
            if index in exc:
                exc.remove(index)
            if index not in inc:
                inc.append(index)

    def set_field(self, oid: int, key: str, value, record: bool = True) -> None:
        o = self.get(oid)
        if o is None or o.get(key) == value:
            return
        if record:
            self.checkpoint()
        o[key] = value

    def set_op(self, oid: int, op: str) -> None:
        if op not in OPS:
            raise ValueError(op)
        self.set_field(oid, "op", op)

    def _delete(self, oid: int) -> None:
        self.objects = [o for o in self.objects if o["id"] != oid]
        if self.active_id == oid:
            self.active_id = self.objects[-1]["id"] if self.objects else None

    def delete(self, oid: int) -> None:
        if self.get(oid) is None:
            return
        self.checkpoint()
        self._delete(oid)

    def clear(self) -> None:
        if not self.objects:
            return
        self.checkpoint()
        self.objects = []
        self.active_id = None

    def deactivate(self) -> None:
        """Next plain click starts a new object."""
        self.active_id = None

    def set_active(self, oid: int | None) -> None:
        if oid is None or self.get(oid) is not None:
            self.active_id = oid

    # -- serialisation ---------------------------------------------------------------------

    def to_objects(self) -> list[dict]:
        out = []
        for o in self.objects:
            if o["type"] == "points":
                if not o["points"] and not o.get("box"):
                    continue
                out.append(
                    {
                        "id": o["id"],
                        "type": o.get("method", "points"),
                        "op": o["op"],
                        "points": o["points"],
                        "box": o.get("box"),
                        # positive sensitivity = lower logit threshold = larger mask
                        "threshold": -float(o.get("sensitivity", 0.0)) * SENSITIVITY_SCALE,
                    }
                )
            else:
                if not o.get("text") and not o["boxes"] and not o.get("seed_points"):
                    continue
                out.append(
                    {
                        "id": o["id"],
                        "type": "concept",
                        "op": o["op"],
                        "text": o.get("text"),
                        "boxes": o["boxes"],
                        "seed_points": list(o.get("seed_points") or []),
                        "min_score": float(o.get("min_score", 0.5)),
                        "exclude": list(o.get("exclude", [])),
                        "include": list(o.get("include", [])),
                    }
                )
        return out

    def describe(self, o: dict) -> str:
        sign = {"add": "+", "subtract": "−", "intersect": "∩", "xor": "△"}[o["op"]]
        if o["type"] == "points":
            pos = sum(1 for p in o["points"] if p[2] == 1)
            neg = len(o["points"]) - pos
            parts = []
            if o.get("box"):
                parts.append("▭")
            if pos:
                parts.append(f"+{pos}")
            if neg:
                parts.append(f"−{neg}")
            return f"{sign} #{o['id']} " + " ".join(parts)
        label = f"“{o['text']}”" if o.get("text") else ""
        if o["boxes"]:
            label += f" ▭×{len(o['boxes'])}"
        if o.get("seed_points"):
            label += f" ≈×{len(o['seed_points'])}"
        return f"{sign} #{o['id']} {label.strip()}"
