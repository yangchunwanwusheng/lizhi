"""Three-source frozen holdout. Reads source as text; execution goes through mindiff."""
import argparse
import ast
import asyncio
import json
from pathlib import Path

from mindiff import NotAskable, build_bench, check, extend, perform, plan
from mindiff.claims import BadProperty

parser = argparse.ArgumentParser()
parser.add_argument('source_dir', type=Path, help='directory containing the frozen source files')
ROOT = parser.parse_args().source_dir
# Chosen before the first run. True/False labels refer to the displayed concrete input.
CASES = [
    ('django.py', 'capfirst', 'x', ['', 'hello', 'Already', 'a b'], [
        ('x == ""', 'result == ""', True), ('x == ""', 'result == "A"', False),
        ('x == "hello"', 'result == "Hello"', True), ('x == "hello"', 'result == "hello"', False),
    ]),
    ('toolz.py', 'identity', 'x', [0, 5, '', 'hello'], [
        ('x == 0', 'result == 0', True), ('x == 0', 'result == 1', False),
        ('x == "hello"', 'result == "hello"', True), ('x == "hello"', 'result == "HELLO"', False),
    ]),
    ('click.py', '_posixify', 'name', ['', 'Foo Bar', 'A  B', 'Mix'], [
        ('name == ""', 'result == ""', True), ('name == ""', 'result == "-"', False),
        ('name == "Foo Bar"', 'result == "foo-bar"', True), ('name == "Foo Bar"', 'result == "Foo Bar"', False),
    ]),
]

async def main():
    for file, entry, param, inputs, cases in CASES:
        text = (ROOT / file).read_text(encoding='utf-8')
        tree = ast.parse(text)
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == entry)
        source = ast.get_source_segment(text, node)  # decorator omitted: test underlying pure function only
        try:
            bench = await build_bench(source, entry)
            rows = [plan(bench, {'args': {param: value}}) for value in inputs]
            found = await perform(bench, rows)
            bench = extend(bench, found)
            print(json.dumps({'file': file, 'entry': entry, 'planned': len(inputs), 'accepted': len(found['scenarios']), 'why': found['why']}, ensure_ascii=False))
            for when, expect, truth in cases:
                try:
                    result = check(bench, 'mine and ' + when, expect)
                    print(json.dumps({'file': file, 'when': when, 'expect': expect, 'truth': truth, **{k: result[k] for k in ('status', 'matched', 'broken')}}, ensure_ascii=False))
                except (NotAskable, BadProperty) as e:
                    print(json.dumps({'file': file, 'when': when, 'expect': expect, 'truth': truth, 'error': str(e)}, ensure_ascii=False))
        except (NotAskable, BadProperty) as e:
            print(json.dumps({'file': file, 'entry': entry, 'error': str(e)}, ensure_ascii=False))

if __name__ == '__main__':
    asyncio.run(main())
