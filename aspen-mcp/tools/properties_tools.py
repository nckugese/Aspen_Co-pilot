"""Implementations for properties category tools.

get/set_property_method use manager.get_node_value/set_node_value (low-level).
add_component calls manager.get_app() and does COM operations directly.
"""

from __future__ import annotations

import logging

from tools import dialogs, dispid, knowledge_tools

logger = logging.getLogger(__name__)


def _reconcile_binary_interactions(app):
    """Trigger databank retrieval for all binary interaction parameter sets."""
    if app is None:
        return
    try:
        app.Reconcile(1 | 1048576 | 2097152)
    except Exception:
        logger.debug("App-level Reconcile failed (expected side-effect call)", exc_info=True)
    try:
        bi_node = app.Tree.FindNode(
            r"\Data\Properties\Parameters\Binary Interaction"
        )
        if bi_node is not None:
            for i in range(bi_node.Elements.Count):
                try:
                    inp = bi_node.Elements.Item(i).Elements("Input")
                    if inp is not None:
                        inp.Reconcile(1)
                except Exception:
                    logger.debug("Binary interaction reconcile failed for set %d", i)
    except Exception:
        logger.debug("Failed to reconcile binary interactions", exc_info=True)


_BI = r"\Data\Properties\Parameters\Binary Interaction"
_ACTIVITY = (("NRTL", "NRTL"), ("UNIQ", "UNIQ"), ("WILS", "WILSON"))   # in a method's name -> its binary set
GAPS_SHOWN = 15                                                        # pairs a gap line names


def _kids(node) -> list:
    try:
        return [c for c in knowledge_tools._children(node.Elements) if c is not None]
    except Exception:
        return []


def binary_gaps(app) -> list[dict]:
    """The component pairs the global method's activity model (NRTL, UNIQUAC, Wilson) has no
    binary parameters for: [{"set": "NRTL-1", "key": "NRTL", "pairs": n, "missing": [(i, j)],
    "estimate": "NO" | "YES"}], one a set that misses some. A set lists the pairs it holds as the
    two labels of each row of Input\\BDBANK2\\<key> (live V15); a pair it does not list has no
    parameters and is computed as an ideal solution unless ESTIMATE is YES (UNIFAC at the run).
    Conventional components only, Henry components left out. [] for another method or on any
    failure."""
    try:
        tree = app.Tree
        method = str(tree.FindNode(r"\Data\Properties\Specifications\Input\GOPSETNAME").Value or "").upper()
        prefix = next((s for m, s in _ACTIVITY if m in method), None)
        if prefix is None:
            return []
        comps = [str(c.Name) for c in _kids(tree.FindNode(rf"{_COMP_IN}\TYPE"))
                 if str(c.Value or "CONV").upper().startswith("CONV")]
        henry = set()
        for hs in _kids(tree.FindNode(r"\Data\Components\Henry-Comps")):
            henry |= {str(c.Value).upper() for c in _kids(tree.FindNode(rf"\Data\Components\Henry-Comps\{hs.Name}\Input\CID"))
                      if c.Value}
        comps = [c for c in comps if c.upper() not in henry]
        allp = [(a, b) for i, a in enumerate(comps) for b in comps[i + 1:]]
        out = []
        for s in _kids(tree.FindNode(_BI)):
            name = str(s.Name)
            if not name.upper().startswith(prefix + "-"):
                continue
            for k in _kids(tree.FindNode(rf"{_BI}\{name}\Input\BDBANK2")):
                els = k.Elements
                have = set()
                if els.Dimension >= 2:
                    for r in range(els.RowCount(0)):
                        a, b = str(els.Label(0, r)).upper(), str(els.Label(1, r)).upper()
                        have |= {(a, b), (b, a)}
                missing = [p for p in allp if (p[0].upper(), p[1].upper()) not in have]
                if missing:
                    est = tree.FindNode(rf"{_BI}\{name}\Input\ESTIMATE\{k.Name}")
                    out.append({"set": name, "key": str(k.Name), "pairs": len(allp), "missing": missing,
                                "estimate": str(est.Value).upper() if est is not None and est.Value else "NO"})
        return out
    except Exception:
        logger.debug("binary_gaps failed", exc_info=True)
        return []


def binary_gap_text(gaps: list[dict]) -> str:
    """The lines a result ends with for binary_gaps' answer; "" when nothing is missing."""
    lines = []
    for g in gaps:
        names = ", ".join(f"{a}-{b}" for a, b in g["missing"][:GAPS_SHOWN])
        more = f" (+{len(g['missing']) - GAPS_SHOWN} more)" if len(g["missing"]) > GAPS_SHOWN else ""
        head = f"{g['set']}: {len(g['missing'])} of {g['pairs']} component pairs have no binary parameters ({names}{more})"
        path = rf"{_BI}\{g['set']}\Input\ESTIMATE\{g['key']}"
        if g["estimate"] == "YES":
            lines.append(f"{head}; ESTIMATE is YES, so the run estimates them with UNIFAC.")
        else:
            lines.append(f"{head} and are computed as ideal. To estimate them with UNIFAC, set {path} to YES; "
                         "or enter measured parameters.")
    return "\n".join(lines)


def get_property_method(manager, session_name: str) -> str:
    """Get the current global property method."""
    return manager.get_node_value(
        session_name, r"\Data\Properties\Specifications\Input\GOPSETNAME"
    )


@dialogs.quiet
def set_property_method(manager, session_name: str, method: str = "NRTL") -> str:
    """Set the global property method (e.g. NRTL, UNIQUAC, PENG-ROB, IDEAL)."""
    result = manager.set_node_value(
        session_name, r"\Data\Properties\Specifications\Input\GOPSETNAME", method
    )
    # Auto-load binary interaction params from databank
    # After setting the property method, Aspen creates parameter nodes but
    # doesn't automatically retrieve databank values (e.g. NRTL-1).
    # App-level Reconcile creates the nodes, then touching the Input node
    # via Reconcile triggers the databank retrieval (the call fails with
    # "not yet implemented" but has the necessary side effect).
    app = manager.get_app(session_name)
    _reconcile_binary_interactions(app)
    gaps = binary_gap_text(binary_gaps(app)) if app is not None and result.startswith("Set ") else ""
    return result + ("\n" + gaps if gaps else "")


_COMP_IN = r"\Data\Components\Specifications\Input"


def _rows(app, folder: str) -> dict:
    """{label: value} of a component table's rows (ANAME, DBNAME); {} when unreadable."""
    try:
        els = app.Tree.FindNode(rf"{_COMP_IN}\{folder}").Elements
        out = {}
        for i in range(els.Count):
            it = els.Item(i)
            if it is not None:
                out[str(dispid.get(it, "Name"))] = dispid.get(it, "Value")
        return out
    except Exception:
        return {}


def _listed(app, type_node) -> dict:
    """{label: (alias ANAME, databank name DBNAME)} of the components listed now."""
    els = type_node.Elements
    labels = [str(dispid.get(it, "Name")) for it in (els.Item(i) for i in range(els.Count)) if it is not None]
    aname, dbname = _rows(app, "ANAME"), _rows(app, "DBNAME")
    return {lab: (aname.get(lab), dbname.get(lab)) for lab in labels}


def _duplicate(listed: dict, component_id: str) -> str | None:
    """The refusal of a component listed already -- ``component_id`` is its label, alias or
    databank name, ignoring case (V15 lists labels upper-case; a second WATER became WATER1,
    which Aspen could not identify, and a long name again the same compound twice); None
    when it is not listed."""
    want = component_id.upper()
    for lab, (aname, dbname) in listed.items():
        if lab.upper() == want:
            return f"Component '{lab}' already exists; not added."
        for what, v in (("alias", aname), ("databank name", dbname)):
            if isinstance(v, str) and v.strip() and v.strip().upper() == want:
                return (f"Component '{component_id}' already exists as {lab} ({what} {v.strip()}); "
                        f"not added -- use {lab}.")
    return None


def _generate_short_id(component_id: str) -> str:
    """Generate a short (<=8 char) component ID from a long name."""
    # Remove common separators, take first 8 chars uppercase
    short = component_id.upper().replace(" ", "").replace("-", "").replace(",", "")
    if len(short) <= 8:
        return short
    # Try abbreviation: take first 8 alphanumeric chars
    return short[:8]


@dialogs.quiet
def add_component(manager, session_name: str, component_id: str) -> str:
    """Add a component to the simulation component list.

    Accepts any component name, synonym, CAS number, or short ID.
    If the name exceeds 8 characters, a short ID is auto-generated and the
    full name is written to ANAME so Aspen resolves it from the databank.
    """
    app = manager.get_app(session_name)
    if app is None:
        return f"No active session named '{session_name}'."
    try:
        component_id = str(component_id).strip()
        needs_aname = len(component_id) > 8
        if needs_aname:
            label = _generate_short_id(component_id)
        else:
            label = component_id

        type_node = app.Tree.FindNode(r"\Data\Components\Specifications\Input\TYPE")
        listed = _listed(app, type_node)
        dup = _duplicate(listed, component_id)
        if dup is not None:
            return dup
        # A long name's short label may be another compound's: made unique (it gets ANAME)
        existing = {lab.upper() for lab in listed}
        if label.upper() in existing:
            base = label[:6] if len(label) > 6 else label
            for suffix in range(1, 100):
                candidate = f"{base}{suffix}"
                if len(candidate) <= 8 and candidate.upper() not in existing:
                    label = candidate
                    break

        tlb = type_node.Elements
        tlb.InsertRow(0, 0)
        tlb.SetLabel(0, 0, False, label)

        if needs_aname:
            aname_node = app.Tree.FindNode(
                rf"\Data\Components\Specifications\Input\ANAME\{label}"
            )
            if aname_node is not None:
                aname_node.Value = component_id

        _reconcile_binary_interactions(app)

        # Read back what Aspen resolved
        resolved = ""
        try:
            aname = app.Tree.FindNode(
                rf"\Data\Components\Specifications\Input\ANAME\{label}"
            )
            dbname = app.Tree.FindNode(
                rf"\Data\Components\Specifications\Input\DBNAME\{label}"
            )
            if aname:
                resolved += f", alias={aname.Value}"
            if dbname:
                resolved += f", dbname={dbname.Value}"
        except Exception:
            logger.debug("Could not read back resolved names for component '%s'", label)

        if needs_aname:
            return f"Component '{label}' added (from '{component_id}'{resolved})."
        return f"Component '{label}' added{resolved}."
    except Exception as exc:
        logger.error("Failed to add component '%s': %s", component_id, exc, exc_info=True)
        return f"Failed to add component '{component_id}': {exc}"


@dialogs.quiet
def remove_component(manager, session_name: str, component_id: str) -> str:
    """Remove a component from the simulation component list by its label ID."""
    app = manager.get_app(session_name)
    if app is None:
        return f"No active session named '{session_name}'."
    try:
        type_node = app.Tree.FindNode(r"\Data\Components\Specifications\Input\TYPE")
        tlb = type_node.Elements
        # Find the component index by label (case-insensitive)
        target_idx = None
        for i in range(tlb.Count):
            if tlb.Item(i).Name.upper() == component_id.upper():
                target_idx = i
                break
        if target_idx is None:
            return f"Component '{component_id}' not found."
        tlb.RemoveRow(0, target_idx)
        _reconcile_binary_interactions(app)
        return f"Component '{component_id}' removed."
    except Exception as exc:
        logger.error("Failed to remove component '%s': %s", component_id, exc, exc_info=True)
        return f"Failed to remove component '{component_id}': {exc}"


# ------------------------------------------------------------------
# Side duty helpers (RadFrac HEATER_DUTY)
# ------------------------------------------------------------------


@dialogs.quiet
def add_side_duty(
    manager, session_name: str, block_name: str, stage: int, duty: float
) -> str:
    """Add or update a side duty (HEATER_DUTY) on a RadFrac stage.

    Uses manager.ensure_node to create the table row if it doesn't exist.

    Args:
        block_name: RadFrac block name (e.g. 'STRIP').
        stage:      Stage number (integer).
        duty:       Heat duty value in current unit (e.g. cal/sec).
    """
    path = rf"\Data\Blocks\{block_name}\Input\HEATER_DUTY\{stage}"
    try:
        node = manager.ensure_node(session_name, path)
        if node is None:
            return (
                f"Failed to create HEATER_DUTY node for block '{block_name}' "
                f"stage {stage}. Is it a RadFrac block?"
            )
        node.Value = duty
        return (
            f"Added HEATER_DUTY on block '{block_name}' "
            f"stage {stage} = {duty}."
        )
    except Exception as exc:
        logger.error("Failed to add side duty on '%s' stage %d: %s", block_name, stage, exc, exc_info=True)
        return f"Failed to add side duty on '{block_name}' stage {stage}: {exc}"


@dialogs.quiet
def remove_side_duty(
    manager, session_name: str, block_name: str, stage: int
) -> str:
    """Remove a side duty entry from a RadFrac stage.

    Args:
        block_name: RadFrac block name.
        stage:      Stage number to remove.
    """
    app = manager.get_app(session_name)
    if app is None:
        return f"No active session named '{session_name}'."
    try:
        duty_node = app.Tree.FindNode(
            rf"\Data\Blocks\{block_name}\Input\HEATER_DUTY"
        )
        if duty_node is None:
            return f"HEATER_DUTY node not found for block '{block_name}'."

        stage_str = str(stage)
        elems = duty_node.Elements
        target_idx = None
        for i in range(elems.Count):
            if elems.Item(i).Name == stage_str:
                target_idx = i
                break
        if target_idx is None:
            return f"No side duty on stage {stage} of block '{block_name}'."

        elems.RemoveRow(0, target_idx)
        return f"Removed side duty on block '{block_name}' stage {stage}."
    except Exception as exc:
        logger.error("Failed to remove side duty on '%s' stage %d: %s", block_name, stage, exc, exc_info=True)
        return f"Failed to remove side duty on '{block_name}' stage {stage}: {exc}"
