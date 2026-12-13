import os
import sys


from sam3_magic_wand.document import SENSITIVITY_SCALE, SelectionDocument  # noqa: E402


def test_click_flow_and_undo_redo():
    d = SelectionDocument()
    a = d.add_point(10, 10)  # creates object 1
    d.add_point(20, 20, 0)  # refines object 1
    assert a["id"] == 1 and len(a["points"]) == 2 and d.active_id == 1
    b = d.new_points_object("subtract", (5, 5))
    assert b["id"] == 2 and d.active_id == 2
    assert [o["op"] for o in d.to_objects()] == ["add", "subtract"]
    assert d.undo() and len(d.objects) == 1
    assert d.undo() and len(d.objects[0]["points"]) == 1
    assert d.redo() and len(d.objects[0]["points"]) == 2
    assert d.redo() and len(d.objects) == 2
    assert not d.redo()
    # a new edit clears the redo stack
    d.undo()
    d.add_point(1, 1)
    assert not d.can_redo()


def test_deactivate_starts_new_object():
    d = SelectionDocument()
    d.add_point(1, 1)
    d.deactivate()
    o = d.add_point(2, 2)
    assert o["id"] == 2 and len(d.objects) == 2


def test_box_and_remove_last_prompt():
    d = SelectionDocument()
    d.set_box([0, 0, 10, 10])
    d.add_point(5, 5)
    assert d.active["box"] == [0, 0, 10, 10]
    d.remove_last_prompt()
    assert d.active["points"] == [] and d.active["box"]
    d.remove_last_prompt()
    assert d.is_empty() and d.active is None


def test_concept_instances_toggle_and_serialisation():
    d = SelectionDocument()
    c = d.new_concept_object("add", text="  cat ", min_score=0.4)
    assert c["text"] == "cat"
    d.toggle_instance(c["id"], 3, currently_selected=True)
    assert c["exclude"] == [3]
    d.toggle_instance(c["id"], 3, currently_selected=False)
    assert c["exclude"] == [] and c["include"] == [3]
    d.add_exemplar([1, 2, 3, 4], 0)
    req = d.to_objects()[0]
    assert req["type"] == "concept" and req["boxes"] == [[1, 2, 3, 4, 0]] and req["min_score"] == 0.4
    # empty objects are not sent
    d.new_concept_object("add", text="")
    assert len(d.to_objects()) == 1


def test_sensitivity_maps_to_threshold():
    d = SelectionDocument()
    o = d.add_point(1, 1)
    d.set_field(o["id"], "sensitivity", 0.5, record=False)
    assert d.to_objects()[0]["threshold"] == -0.5 * SENSITIVITY_SCALE
    assert not d.can_undo() or len(d._undo) == 1  # slider change not recorded


def test_describe():
    d = SelectionDocument()
    d.set_box([0, 0, 2, 2])
    d.add_point(1, 1)
    d.add_point(1, 1, 0)
    assert d.describe(d.active) == "+ #1 ▭ +1 −1"
    c = d.new_concept_object("subtract", text="sky")
    assert d.describe(c) == "− #2 “sky”"
