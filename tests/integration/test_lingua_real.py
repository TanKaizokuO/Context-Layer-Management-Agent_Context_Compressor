"""The real LLMLingua-2 model on one dev transcript. Run with `make test-lingua`."""

from pathlib import Path

import pytest

from ctxlayer.compressors import base
from ctxlayer.eval import dataset
from ctxlayer.tokens import TiktokenCounter
from ctxlayer.types import Budget

pytestmark = pytest.mark.lingua

SCENARIO = Path(__file__).resolve().parents[2] / "bench/scenarios/dev/dev-spring-kyoto-trip.json"


def test_a_dev_transcript_compresses_to_a_quarter() -> None:
    counter = TiktokenCounter()
    transcript = dataset.render(dataset.load_scenario(SCENARIO)).transcript
    budget = counter.count(transcript.render()) // 4
    compressor = base.spec_for("lingua").factory(base.Resources(counter))

    result = compressor.compress(transcript, Budget(budget))

    assert 0 < result.output_tokens <= budget, (result.output_tokens, budget, result.meta)
    assert result.warnings == ()
    ids = [line.split(" ", 1)[0][1:] for line in result.text.split("\n") if line.startswith("[t")]
    source_ids = [turn.id for turn in transcript.turns]
    assert ids and ids == [turn_id for turn_id in source_ids if turn_id in set(ids)]
