"""Run with pytest --junitxml=report.xml. These IDs belong to this demo only."""


def test_minimum(record_testsuite_property):
    record_testsuite_property("receipt_id", "delivery-58-attempt-1")
    record_testsuite_property("run_snapshot", "shipping-v1-tests-v1-py312")
    assert free_shipping(100)


def free_shipping(amount):
    return amount >= 100
