"""Render the selected executable rules in the specification."""
import argparse
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def symbol_name(node):
    if isinstance(node, ast.FunctionDef):
        return node.name
    if isinstance(node, ast.Assign) and len(node.targets) == 1:
        target = node.targets[0]
        if isinstance(target, ast.Name):
            return target.id
    return None


def render_excerpt(document, marker, source_file, *symbols):
    source = (ROOT / source_file).read_text(encoding="utf-8")
    nodes = ast.parse(source).body
    code, links = [], []
    for symbol in symbols:
        matches = [node for node in nodes if symbol_name(node) == symbol]
        if len(matches) != 1:
            raise SystemExit(f"Expected one {symbol} definition in {source_file}")
        node = matches[0]
        code.append(ast.get_source_segment(source, node))
        links.append(f"[`{symbol}`](../{source_file}#L{node.lineno})")

    path = ROOT / document
    doc = path.read_text(encoding="utf-8")
    start = f"<!-- BEGIN GENERATED {marker} -->"
    stop = f"<!-- END GENERATED {marker} -->"
    begin, end = doc.find(start), doc.find(stop)
    if doc.count(start) != 1 or doc.count(stop) != 1 or begin >= end:
        raise SystemExit(f"Expected one ordered pair of {marker} excerpt markers in {document}")

    source_links = " and ".join(links)
    excerpt = "\n\n\n".join(code)
    block = f"\n\nTested reference decision {source_links}.\n\n```python\n{excerpt}\n```\n\n"
    return path, doc, doc[:begin + len(start)] + block + doc[end:]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if an excerpt is out of date")
    args = parser.parse_args()

    excerpts = (
        render_excerpt(
            "spec/cl.md", "CL PUBLICATION CLOSURE", "tools/reference/cl_lifecycle.py",
            "publication_at_opportunity",
        ),
        render_excerpt(
            "spec/common.md", "OTLP ERROR TYPE", "tools/otlp.py", "PROCESSING_FAILURES", "FAILURES", "error_type",
        ),
    )
    for path, current, rendered in excerpts:
        if current == rendered:
            continue
        if args.check:
            raise SystemExit(
                f"Excerpt drift in {path.relative_to(ROOT)}: run python tools/build_spec_excerpts.py"
            )
        path.write_text(rendered, encoding="utf-8")


if __name__ == "__main__":
    main()
