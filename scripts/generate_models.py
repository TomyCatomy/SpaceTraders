"""Generate ``models/api.py`` from the SpaceTraders OpenAPI spec.

The live server publishes its spec at https://api.spacetraders.io/v2/documentation/json. A copy is kept in
``spec/openapi.json`` so generation is reproducible; pass ``--fetch`` to refresh it first.

Before handing the spec to datamodel-code-generator it is rewritten so the generated classes get readable names:

* inline request bodies become ``<OperationId>Request`` (e.g. ``NavigateShipRequest``);
* inline response payloads (the ``data`` field of the envelope, or the whole body when there is no envelope)
  become ``<OperationId>Response`` (e.g. ``NavigateShipResponse``);
* inline objects and enums nested in any schema become ``<Parent><Field>`` (e.g. ``ShipModuleSymbol``);
* primitive aliases such as ``WaypointSymbol`` are inlined, so fields are plain ``str``/``int``/``float``.

Usage (from the repository root):  python scripts/generate_models.py [--fetch]
"""

import argparse
import json
import re
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC_PATH = ROOT / "spec" / "openapi.json"
OUTPUT_PATH = ROOT / "models" / "api.py"
SPEC_URL = "https://api.spacetraders.io/v2/documentation/json"
METHODS = ("get", "post", "put", "patch", "delete")
PRIMITIVES = ("string", "number", "integer", "boolean")
HEADER = "Generated from spec/openapi.json by scripts/generate_models.py. Do not edit."


def pascal(text: str) -> str:
    parts = re.split(r"[^0-9a-zA-Z]+", text)
    return "".join(p[:1].upper() + p[1:] for p in parts if p)


def singular(name: str) -> str:
    if name.endswith("ies"):
        return name[:-3] + "y"
    if name.endswith("s") and not name.endswith("ss"):
        return name[:-1]
    return name


class Hoister:
    def __init__(self, spec: dict):
        self.spec = spec
        self.schemas: dict = spec["components"]["schemas"]

    def add(self, name: str, schema: dict) -> dict:
        if name in self.schemas:
            raise SystemExit(f"Generated schema name {name!r} collides with an existing schema")
        self.schemas[name] = schema
        self.walk(name, schema)
        return {"$ref": f"#/components/schemas/{name}"}

    def needs_name(self, schema: dict) -> bool:
        return "enum" in schema or (schema.get("type") == "object" and "properties" in schema)

    def child(self, name: str, schema: dict) -> dict:
        if not isinstance(schema, dict) or "$ref" in schema:
            return schema
        if self.needs_name(schema):
            return self.add(name, schema)
        self.walk(name, schema)
        return schema

    def walk(self, name: str, schema: dict) -> None:
        """Hoist the inline children of an already named schema."""
        for field, sub in list(schema.get("properties", {}).items()):
            schema["properties"][field] = self.child(name + pascal(field), sub)
        if isinstance(schema.get("items"), dict):
            schema["items"] = self.child(singular(name), schema["items"])
        if isinstance(schema.get("additionalProperties"), dict):
            schema["additionalProperties"] = self.child(name + "Value", schema["additionalProperties"])
        for key in ("allOf", "anyOf", "oneOf"):
            if key in schema:
                schema[key] = [self.child(f"{name}{i}", s) for i, s in enumerate(schema[key])]

    def run(self) -> None:
        for name, schema in list(self.schemas.items()):
            self.walk(name, schema)

        for path, ops in self.spec["paths"].items():
            for method, op in ops.items():
                if method not in METHODS:
                    continue
                base = pascal(op["operationId"])
                body = op.get("requestBody", {}).get("content", {}).get("application/json")
                if body:
                    body["schema"] = self.child(base + "Request", body["schema"])
                for status, response in op.get("responses", {}).items():
                    content = response.get("content", {}).get("application/json")
                    if not content or not status.startswith("2"):
                        continue
                    schema = content["schema"]
                    props = schema.get("properties", {})
                    data = props.get("data")
                    if data is not None and data.get("type") == "array":
                        data["items"] = self.child(base + "Item", data["items"])
                    elif data is not None:
                        props["data"] = self.child(base + "Response", data)
                    elif props:
                        content["schema"] = self.child(base + "Response", schema)


def inline_primitive_aliases(spec: dict) -> None:
    schemas = spec["components"]["schemas"]
    aliases = {name: schema for name, schema in schemas.items()
               if schema.get("type") in PRIMITIVES and "enum" not in schema}

    def replace(node):
        if isinstance(node, dict):
            ref = node.get("$ref", "")
            name = ref.rsplit("/", 1)[-1]
            if ref.startswith("#/components/schemas/") and name in aliases:
                merged = dict(aliases[name])
                merged.update({k: v for k, v in node.items() if k != "$ref"})
                return merged
            return {k: replace(v) for k, v in node.items()}
        if isinstance(node, list):
            return [replace(v) for v in node]
        return node

    for name in aliases:
        del schemas[name]
    spec["paths"] = replace(spec["paths"])
    spec["components"]["schemas"] = replace(schemas)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fetch", action="store_true", help=f"download the spec from {SPEC_URL} first")
    args = parser.parse_args()

    if args.fetch:
        with urllib.request.urlopen(SPEC_URL) as response:
            SPEC_PATH.write_text(json.dumps(json.load(response), indent=2) + "\n")

    spec = json.loads(SPEC_PATH.read_text())
    inline_primitive_aliases(spec)
    Hoister(spec).run()

    with tempfile.TemporaryDirectory() as tmp:
        prepared = Path(tmp) / "openapi.json"
        prepared.write_text(json.dumps(spec))
        subprocess.run([
            sys.executable, "-m", "datamodel_code_generator",
            "--input", str(prepared),
            "--input-file-type", "openapi",
            "--openapi-scopes", "schemas",
            "--output", str(OUTPUT_PATH),
            "--output-model-type", "pydantic_v2.BaseModel",
            "--target-python-version", "3.11",
            "--output-datetime-class", "datetime",
            "--use-standard-collections",
            "--use-union-operator",
            "--use-schema-description",
            "--use-field-description",
            "--field-constraints",
            "--use-double-quotes",
            "--disable-timestamp",
            "--formatters", "ruff-format", "ruff-check",
            "--custom-file-header", f'"""{HEADER}"""',
        ], check=True)


if __name__ == "__main__":
    main()
