# Flame Python API: practical notes

Traps in Flame's Python API that its own docstrings don't mention, written for an
assistant about to call `run_python`. Each note was checked with a test call in Flame
2027.2, except those that say they are a report or not yet checked. For what a call takes and returns, ask the running Flame: `search_api` and
`introspect` read the API's own docs, so they always match the Flame you are talking to.

## Reading the API's own docs

- **Signatures are in the docstring, not in `inspect`.** Flame's classes are Boost.Python
  bindings: `inspect.signature` fails on their methods. The first line of a method's
  docstring is its signature, with each argument's type in brackets and optional
  arguments in square brackets; `introspect` returns it as `signature`.
- **`__doc__` is not always a string.** `flame.PyAttribute.__doc__` is a property object.
  Check `isinstance(doc, str)` before using one.
- **Batch node attributes are not in the reference.** They exist only on a node, not on
  its class, and not even in `dir(node)`: `node.attributes` names them.
  `describe_node_type` lists them with their defaults (it creates a node and deletes it
  again).

## Values

- **Attributes are `PyAttribute` objects, not plain values.** `str()` of one comes back
  wrapped in single quotes (`'clip_01'`). Use `.get_value()` for the real value, or the
  bridge's `_s()` helper for a plain string. Compare `clip.name.get_value() == "x"`, never
  `clip.name == "x"`.
- **Some attributes can't be read in every state.** A Timewarp node's `duration` raises
  `RuntimeError` unless the node is in Duration mode. Read attributes you loop over
  inside `try`.
- **A missing attribute is `None`, not an error.** Flame objects answer `None` for names
  they don't have, so `hasattr` is always true and a misspelt method fails later with
  "'NoneType' object is not callable". Check the name with `introspect` first.
- **Don't trust a returned `True`.** Some calls report success and change nothing:
  `flame.mediahub.archives.set_path()` can return `True` and leave the path as it was.
  Read the state back after any change that matters.

## Running code

- **Everything runs on Flame's main thread.** While your code runs, Flame's interface is
  frozen and no other action runs. Keep each call short; give `run_python` a
  `timeout` for anything that loops, and don't wrap the loop in a bare `except:`,
  which catches the stop.
- **A modal dialog or a foreground render stops Python.** Nothing answers until it
  closes; `flame_status` then reports `busy`.
- **Probe unknown calls one at a time, on a scratch project, after saving.** A wrong call
  can crash Flame outright, and a script that tries several hides which one did it.

## Batch

- **`render()` takes no node.** It renders every Render and Write File node that isn't
  bypassed. To render only some, bypass the others first and restore them afterwards;
  `render_batch_nodes` does this.
- **A colour label must be one Flame knows.** `schematic_colour_label` accepts only the
  Batch labels of the colour coding table (`colour_coding.cfg`: Red, Green, Blue, ... by
  default, plus any the site adds); any other name raises "The colour label does not
  exist in the colour coding table".
- **Set `schematic_colour` before `schematic_colour_label`.** Setting the colour clears
  the label, so the other order leaves the node coloured but unlabelled.
- **Deleting batch nodes: reported crashes, cause unknown.** Two Flame 2027.2 crashes were
  reported, each right after `run_python` code that deleted a batch clip node (once in a
  call that also did several other things). This is second-hand and not reproduced, so it
  is not known what caused them. To take a node out of use, `park_node` disconnects,
  renames and moves it without deleting it. If you do delete, do it in a call of its own,
  after saving.
- **Switching batch groups can lose unsaved work; saving first saves everyone's.**
  Bringing back a group open in the background reloads it from its last save (reported,
  not yet checked). `switch_batch_group(save_first=True)` saves the whole project before
  switching, which also keeps a person's in-progress work they may not have meant to save:
  ask first where someone may have been working. That the save writes the open group's
  current state is not yet checked.
- **Node names are not unique keys.** A duplicated node keeps the original's name
  (`render1` and `render1`), so `get_node(name)` finds only one of them.
