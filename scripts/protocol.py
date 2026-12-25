"""Write src/protocol.ts, the window's view of backend/thera/protocol.py.

scripts/protocol          write the file
scripts/protocol --check  fail when the file is out of date (scripts/check lint)
"""

import sys
from pathlib import Path
from typing import Any

import msgspec

from thera import protocol

TARGET = Path(__file__).parent.parent / "src/protocol.ts"
HEADER = """\
// Written by scripts/protocol from backend/thera/protocol.py. Change that file instead.

"""
PRIMITIVES = {"string": "string", "integer": "number", "number": "number", "boolean": "boolean"}


def type_of(schema: dict[str, Any]) -> str:
    match schema:
        case {"$ref": ref}:
            return str(ref).rpartition("/")[2]
        case {"enum": values}:
            return " | ".join(f'"{value}"' for value in sorted(values))
        case {"anyOf": options}:
            return " | ".join(type_of(option) for option in options)
        case {"type": "array", "items": items}:
            inner = type_of(items)
            return f"({inner})[]" if " " in inner else f"{inner}[]"
        case {"type": "object", "additionalProperties": dict(values), "propertyNames": names}:
            return f"Record<{type_of(names)}, {type_of(values)}>"
        case {"type": "null"}:
            return "null"
        case {"type": str(name)} if name in PRIMITIVES:
            return PRIMITIVES[name]
        case {}:
            return "unknown"
    raise ValueError(f"no TypeScript for {schema}")


def interface(name: str, schema: dict[str, Any], *, complete: bool) -> str:
    """`complete` marks what the backend sends: there, defaults are always filled in."""
    lines = []
    for field, kind in schema["properties"].items():
        optional = "" if complete or field in schema["required"] else "?"
        lines.append(f"  {field}{optional}: {type_of(kind)};\n")
    return f"export interface {name} {{\n{''.join(lines)}}}\n"


def render() -> str:
    parts = [HEADER]
    for title, union in (("Command", protocol.Command), ("BackendEvent", protocol.Event)):
        (root,), components = msgspec.json.schema_components([union], ref_template="#/{name}")
        parts += [
            interface(name, schema, complete=title == "BackendEvent")
            for name, schema in sorted(components.items())
        ]
        members = sorted(type_of(option) for option in root["anyOf"])
        parts.append(f"export type {title} =\n  | {'\n  | '.join(members)};\n")
    return "\n".join(parts).replace("\n\n\n", "\n\n")


def main() -> str | None:
    """The complaint to exit with, if any."""
    text = render()
    if "--check" not in sys.argv:
        TARGET.write_text(text)
    elif TARGET.read_text() != text:
        return "src/protocol.ts is out of date: run scripts/protocol"
    return None


if __name__ == "__main__":
    sys.exit(main())
