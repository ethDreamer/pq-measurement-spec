"""Keep the inline CL publication decision in sync with its tested Python source."""
import argparse
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
START = "<!-- BEGIN GENERATED CL PUBLICATION CLOSURE -->"
END = "<!-- END GENERATED CL PUBLICATION CLOSURE -->"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if the excerpt is out of date")
    args = parser.parse_args()

    source_path = ROOT / "tools/reference/cl_lifecycle.py"
    source = source_path.read_text(encoding="utf-8")
    functions = [
        node for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef) and node.name == "publication_at_opportunity"
    ]
    if len(functions) != 1:
        raise SystemExit("Expected one publication_at_opportunity definition in cl_lifecycle.py")
    function = functions[0]
    excerpt = ast.get_source_segment(source, function)
    link = f"../tools/reference/cl_lifecycle.py#L{function.lineno}"
    block = (
        f"\n\nTested reference decision [`publication_at_opportunity`]({link}).\n\n"
        f"```python\n{excerpt}\n```\n\n"
    )

    path = ROOT / "spec/cl.md"
    doc = path.read_text(encoding="utf-8")
    begin, end = doc.find(START), doc.find(END)
    if doc.count(START) != 1 or doc.count(END) != 1 or begin >= end:
        raise SystemExit("Expected one ordered pair of CL publication excerpt markers in spec/cl.md")
    rendered = doc[:begin + len(START)] + block + doc[end:]
    if rendered == doc:
        return
    if args.check:
        raise SystemExit("CL publication excerpt drift: run python tools/build_cl_publication_excerpt.py")
    path.write_text(rendered, encoding="utf-8")


if __name__ == "__main__":
    main()
