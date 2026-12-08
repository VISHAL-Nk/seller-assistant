import asyncio

from conftest import seed

from scripts.eval_pricing import evaluate


def test_eval_runs_on_seeded_catalogue(mongo, settings):
    asyncio.run(seed(mongo))
    report = asyncio.run(evaluate(mongo, settings, sample=100))
    assert report["all"]["products"] > 10
    assert report["comparables"]["with_band"] > 0
    assert 0 <= report["comparables"]["in_p10_p90_percent"] <= 100
