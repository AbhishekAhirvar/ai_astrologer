from unittest.mock import patch

import pytest

from backend import ai, guru


@pytest.mark.asyncio
@pytest.mark.parametrize("kp", [True, False])
@pytest.mark.parametrize("query", ["Tell me everything", "नौकरी और शादी", "job aur shaadi"])
async def test_ambiguous_question_never_calls_provider(query, kp):
    with patch.object(ai, "get_openai_client") as provider:
        text = await ai.get_astrology_prediction({}, query, "dummy", is_kp_mode=kp)
        chunks = [s async for s in ai.get_astrology_prediction_stream(
            {}, query, "dummy", is_kp_mode=kp)]
    assert text == "".join(chunks) == guru.CLARIFY[guru.language(query)]
    provider.assert_not_called()


@pytest.mark.parametrize("mode,limit", [("lite", 80), ("pro", 140)])
def test_hindi_limit_and_no_generated_followup(mode, limit):
    answer = ai.Answer(mode)
    assert answer.limit == limit
    assert len(guru.suggestions("नौकरी कब मिलेगी?")) == 3
    assert answer.feed("और जानना चाहते हैं? ") == ""
    result = answer.feed("काम " * (limit + 20), final=True)
    assert len(result.split()) == limit and "?" not in result
    assert answer.feed("extra", final=True) == ""
