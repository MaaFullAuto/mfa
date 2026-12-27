"""Instantiate private MaaCore task graphs without modifying upstream resources."""

import json
import re
from functools import cache
from pathlib import Path

GRAPHS = Path(__file__).parent
EDGES = {"next", "sub", "onErrorNext", "exceededNext", "reduceOtherTimes"}


@cache
def _load(name):
    if not re.fullmatch(r"[a-z-]+", name):
        raise ValueError("无效的任务图片段名")
    return json.loads((GRAPHS / f"{name}.json").read_bytes())


def graph(name, prefix, bindings=None, aliases=None):
    """Return a new dict with fully qualified keys and references."""
    bindings, aliases = bindings or {}, aliases or {}

    def qualify(key):
        return f"{prefix}@{aliases.get(key, key)}"

    def edge(key):
        return qualify(key[1:]) if key.startswith("@") else key

    def bind(value):
        if isinstance(value, list):
            return [bind(v) for v in value]
        if isinstance(value, dict):
            return {k: bind(v) for k, v in value.items()}
        if isinstance(value, str) and value.startswith("$" + "{") and value.endswith("}"):
            return bindings[value[2:-1]]
        return value

    result = {}
    for key, raw in _load(name).items():
        node = bind(raw)
        if base := node.pop("$inherit", None):
            node.setdefault("baseTask", base)
            if template := _load("task-templates").get(base):
                node.setdefault("template", template)
        if "baseTask" in node:
            node["baseTask"] = edge(node["baseTask"])
        for label in node.keys() & EDGES:
            node[label] = [edge(v) for v in node[label]]
        result[qualify(key)] = node
    return result


def custom(*names, graph=None, templates=None, capture=False):
    result = {"tasks": [{"type": "Custom", "params": {"task_names": list(names)}}]}
    if graph:
        result["graph"] = graph
    if templates:
        result["templates"] = templates
    if capture:
        result["capture"] = True
    return result
