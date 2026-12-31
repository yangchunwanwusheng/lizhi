import asyncio

import pytest

from mindiff import build_bench, check


@pytest.mark.parametrize(('claim', 'status'), [
    ('result == 1.0000001', 'refuted'),
    ('result != 1.0000001', 'insensitive'),
    ('result in [1.0000001]', 'refuted'),
])
def test_precise_float_claims_are_not_approximated(claim, status):
    source = 'def measure(x):\n    if x:\n        return 1.0\n    return 2.0\n'
    bench = asyncio.run(build_bench(source, 'measure'))
    assert check(bench, 'True', claim)['status'] == status


@pytest.mark.parametrize(('actual', 'expected', 'equal'), [
    ([1.0], [1.0000001], False),
    ({'value': 1.0}, {'value': 1.0000001}, False),
    (1.0, 1, True),
    (1000000.0, 1000000.5, False),
])
def test_float_comparisons_follow_python_for_nested_values(actual, expected, equal):
    from mindiff.safe import same
    assert same(actual, expected) is equal

def test_unread_input_cannot_create_a_counterexample_for_an_impossible_premise():
    source = '''
def bound(value, minimum, maximum):
    if maximum < minimum:
        raise ValueError("invalid bounds")
    return max(minimum, min(value, maximum))
'''
    bench = asyncio.run(build_bench(source, 'bound'))
    result = check(bench, 'minimum <= value <= maximum', 'result == value')
    assert result['status'] != 'refuted', result.get('examples')
