"""Run any server tool from the command line, with fresh code, without waiting for the MCP server to reload.

    python run_tool.py --list
    python run_tool.py scatter_objects target_plugin=NoiseLand.esp worldspace=NoiseLand seed=2
    python run_tool.py render_worldspace --file args.json

Arguments are key=value pairs (values are JSON, else plain strings), a JSON object, or a JSON file. Output is the
tool's result as JSON. Each run imports the
current source, so new or edited tools work at once (the live MCP tool list still needs a server restart).
"""
import argparse
import inspect
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
for p in (ROOT, ROOT / 'esplib' / 'src'):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))


def tool_functions(server):
    """{name: function} of the public functions defined in server.py (the MCP tools and their helpers)."""
    return {n: f for n, f in vars(server).items()
            if inspect.isfunction(f) and f.__module__ == server.__name__ and not n.startswith('_')}


def parse_args(items, file=None):
    """Tool parameters from a JSON object, a JSON file, or key=value pairs (values are JSON, else plain strings)."""
    if file:
        return json.loads(Path(file).read_text(encoding='utf-8'))
    if len(items) == 1 and items[0].lstrip().startswith('{'):
        return json.loads(items[0])
    out = {}
    for item in items:
        key, sep, value = item.partition('=')
        if not sep:
            raise ValueError(f"expected key=value or a JSON object, got {item!r}")
        try:
            out[key] = json.loads(value)
        except json.JSONDecodeError:
            out[key] = value
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('tool', nargs='?')
    ap.add_argument('args', nargs='*', help='a JSON object, or key=value pairs')
    ap.add_argument('--file', help='read the JSON parameters from a file instead')
    ap.add_argument('--list', action='store_true', help='list available tools')
    opts = ap.parse_args(argv)
    import server
    tools = tool_functions(server)
    if opts.list or not opts.tool:
        print('\n'.join(sorted(tools)))
        return 0
    if opts.tool not in tools:
        print(f"unknown tool {opts.tool!r}; try --list", file=sys.stderr)
        return 2
    result = tools[opts.tool](**parse_args(opts.args, opts.file))
    print(json.dumps(result, indent=2, default=str))
    return 1 if isinstance(result, dict) and result.get('error') else 0


if __name__ == '__main__':
    sys.exit(main())
