"""Frozen holdout: boltons clamp; reads source as text, only mindiff executes it."""
import argparse
import ast
import asyncio
import json
from pathlib import Path

from mindiff import NotAskable, build_bench, check
from mindiff.claims import BadProperty

parser = argparse.ArgumentParser()
parser.add_argument('source_dir', type=Path, help='directory containing the frozen source files')
SOURCE = parser.parse_args().source_dir / 'boltons_mathutils.py'
# Fixed before running: correct versus incorrect claims for ordinary ordered bounds.
CASES = [
    ('x < lower and lower <= upper', 'result == lower', True),
    ('x < lower and lower <= upper', 'result == x', False),
    ('x > upper and lower <= upper', 'result == upper', True),
    ('x > upper and lower <= upper', 'result == x', False),
    ('lower <= x <= upper', 'result == x', True),
    ('lower <= x <= upper', 'result == lower', False),
    ('upper < lower', 'raised == "ValueError"', True),
    ('upper < lower', 'raised == ""', False),
]

async def main():
    text = SOURCE.read_text(encoding='utf-8')
    tree = ast.parse(text)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'clamp')
    source = ast.get_source_segment(text, node)
    bench = await build_bench(source, 'clamp')
    for when, expect, truth in CASES:
        try:
            result = check(bench, when, expect)
            print(json.dumps({'when': when, 'expect': expect, 'truth': truth, **{k: result[k] for k in ('status', 'matched', 'broken', 'examples') if k in result}}, ensure_ascii=False))
        except (NotAskable, BadProperty) as error:
            print(json.dumps({'when': when, 'expect': expect, 'truth': truth, 'error': str(error)}, ensure_ascii=False))

if __name__ == '__main__':
    asyncio.run(main())
