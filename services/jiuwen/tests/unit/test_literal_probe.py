from workflows.literal_probe import literal_probe


def test_conditional_results_do_not_claim_which_implementation_is_bound():
    source = {"id": "src", "source_type": "repository", "path": "format.py",
              "excerpt": "def trim(s): return s.strip('az')\ndef prefix(s): return s.removeprefix('az')\nroute = registry[region]"}
    question = "当前实例上 route('azpizza') 的结果是什么？"
    note = literal_probe(question, source)
    assert "trim('azpizza') = 'pi'" in note
    assert "prefix('azpizza') = 'pizza'" in note
    assert "registry[region]" in note
    assert literal_probe(question, dict(source, repository_role="reference_project")) == ""
    assert literal_probe("另一个入口 other('azpizza')", source) == ""


def test_unsupported_expressions_are_left_to_the_interviewer():
    source = {"id": "src", "source_type": "repository", "path": "test.py",
              "excerpt": "def route(x): return x.replace('a', 'b').strip()"}
    assert literal_probe("route('aba')", source) == ""
    assert literal_probe("route(load())", source) == ""


def test_fixed_base_conversions_keep_their_distinct_results():
    source = {"id": "src", "source_type": "repository", "path": "ticket.py",
              "excerpt": "def hex_id(s): return int(s, 16)\ndef dec_id(s): return int(s, 10)\nparse = config[tenant]"}
    note = literal_probe("parse('21')", source)
    assert "hex_id('21') = 33" in note and "dec_id('21') = 21" in note
    assert literal_probe("parse('21')", dict(source, excerpt="from project import parser as int\n" + source["excerpt"])) == ""


def test_overlapping_prefixes_are_counted_only_for_the_exact_bounded_loop():
    snippet = "def count(x): return sum(x.startswith('aba', j) for j in range(len(x)))"
    source = {"id": "src", "source_type": "repository", "path": "count.py", "excerpt": snippet}
    assert "= 2" in literal_probe("count('ababa')", source)
    for other in ("len = project_length\n" + snippet, snippet.replace("len(x)", "3"),
                  snippet.replace("for j", "for x"), snippet.replace("len(x)))", "len(x)) if j > 0)")):
        assert literal_probe("count('ababa')", dict(source, excerpt=other)) == ""
