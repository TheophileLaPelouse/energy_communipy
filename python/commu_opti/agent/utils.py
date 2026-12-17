import json
from typing import Any, Dict, List, Union
import numpy as np


JSONValue = Union[Dict[str, "JSONValue"], List["JSONValue"], str, int, float, bool, None]


def _coerce_scalar(value: Any) -> Any:
    """Convert a single string value to its natural Python type."""
    if not isinstance(value, str):
        return value
    stripped = value.strip()
    if not stripped:
        return value
    lowered = stripped.lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    if lowered in ("null", "none"):
        return None
    try:
        return int(stripped)
    except ValueError:
        pass
    try:
        number = float(stripped)
        # Avoid silently turning labels like "inf" or "nan" into floats
        if number in (float("inf"), float("-inf")) or number != number:
            return value
        return number
    except ValueError:
        pass
    return value


def _coerce(value: Any) -> Any:
    """Iteratively convert string values to their natural Python types."""
    root = _coerce_scalar(value)
    if not isinstance(root, (dict, list)):
        return root

    # Build a new container for each source container, walking the tree with a stack.
    new_root = {} if isinstance(root, dict) else []
    stack = [(root, new_root)]
    while stack:
        source, target = stack.pop()
        if isinstance(source, dict):
            for key, item in source.items():
                coerced = _coerce_scalar(item)
                if isinstance(coerced, (dict, list)):
                    child = {} if isinstance(coerced, dict) else []
                    target[key] = child
                    stack.append((coerced, child))
                else:
                    target[key] = coerced
        else:
            for item in source:
                coerced = _coerce_scalar(item)
                if isinstance(coerced, (dict, list)):
                    child = {} if isinstance(coerced, dict) else []
                    target.append(child)
                    stack.append((coerced, child))
                else:
                    target.append(coerced)
    return new_root


def json_loader(json_string: Union[str, Dict, List]) -> JSONValue:
    try:
        if isinstance(json_string, (dict, list)):
            return _coerce(json_string)
        return _coerce(json.loads(json_string))
    except Exception as e:
        print(f"Error while loading json string : {json_string}")
        print(e)
        return None


def json_safe(value: Any) -> Any:
    """Convert a value into a JSON-serializable form.

    Handles:
    - pyo Param/Var objects (extract_values -> dict)
    - dicts with tuple keys (converted to "i,j" string keys)
    - sets (converted to lists)
    - numpy scalars/arrays (converted to float/int/list)
    """
    

    # pyo Param/Var: extract values
    if hasattr(value, "extract_values"):
        value = value.extract_values()

    if isinstance(value, dict):
        new = {}
        for k, v in value.items():
            # tuple keys -> "i,j" string keys
            if isinstance(k, tuple):
                k = ",".join(str(x) for x in k)
            new[json_safe(k)] = json_safe(v)
        return new
    if isinstance(value, (set, frozenset)):
        return [json_safe(v) for v in value]
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, np.ndarray):
        return [json_safe(v) for v in value.tolist()]
    if isinstance(value, np.generic):
        return value.item()
    return value


def restore_tuple_keys(value: Any) -> Any:
    """Convert "i,j" string keys back to (i, j) tuples (recursively)."""
    if isinstance(value, dict):
        new = {}
        for k, v in value.items():
            if isinstance(k, str) and "," in k:
                parts = k.split(",")
                try:
                    key = tuple(int(p) for p in parts)
                    if len(key) == 1:
                        key = key[0]
                except ValueError:
                    key = k
            else:
                key = k
            new[key] = restore_tuple_keys(v)
        return new
    if isinstance(value, list):
        return [restore_tuple_keys(v) for v in value]
    return value

if __name__ == '__main__' : 
    js = '{"register": {"member_id": 0}}'
    print(json_loader(js))