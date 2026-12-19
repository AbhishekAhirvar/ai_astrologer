import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from backend import ai, guru
from backend.astrology import generate_vedic_chart


@pytest.fixture(scope="module")
def chart():
    return generate_vedic_chart("Private Name", 1995, 7, 12, 4, 10, "Delhi", 28.61, 77.2,
                                include_reading=True)


@pytest.mark.parametrize("question,topic,lang", [
    ("Meri shaadi kab hogi?", "marriage", 2),
    ("नौकरी कब मिलेगी?", "career", 1),
    ("Paisa kab aayega?", "wealth", 2),
    ("How is my health?", "health", 0),
    ("विदेश जाने के योग?", "travel", 1),
    ("मेरी पढ़ाई?", "education", 1),
    ("Will I study abroad?", "foreign_education", 0),
    ("Richard wants a reading", "general", 0),
    ("Job and marriage?", "general", 0),
])
def test_routing(question, topic, lang):
    assert guru.detect_question_type(question) == topic
    assert guru.language(question) == lang


def test_fixed_suggestions():
    for topic, localized in guru.SUGGESTIONS.items():
        for lang, questions in enumerate(localized):
            assert len(set(questions)) == 3
            for q in questions:
                assert guru.language(q) == lang
                if topic != "general":
                    assert guru.suggestions(q) == list(questions)


@pytest.mark.asyncio
async def test_ambiguous_stays_local(chart):
    with patch.object(ai, "get_openai_client") as client:
        answer = await ai.get_astrology_prediction(chart, "Tell me everything", "test")
        assert answer == guru.CLARIFY[0]
        assert [part async for part in ai.get_astrology_prediction_stream(
            chart, "और बताओ", "test")] == [guru.CLARIFY[1]]
        client.assert_not_called()


def test_compact_and_scoped(chart):
    assert chart.shadbala and chart.complete_dasha
    facts = guru.select_facts(chart, "career", False, False)
    assert facts["focus"] == [2, 6, 10, 11] and facts["periods"]
    assert all(row[2] in facts["focus"] or row[3] for row in facts["rows"])
    assert all(len(row) == 4 for row in guru.select_facts(chart, "job", False, True)["rows"])
    assert "cusps" not in facts
    assert ai.prepare(chart.model_dump(), "job", False, "pro") == ai.prepare(chart, "job", False, "pro")
    for private in ("Private Name", "Delhi", "1995-07-12", "latitude", "timeline", "vargas"):
        assert private not in ai.prepare(chart, "job", False, "pro")[1]["input"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,limit", [("lite", 80), ("pro", 140)])
async def test_one_request_and_bounded_answer(chart, mode, limit):
    response = SimpleNamespace(output_text="A clear message. Anything else? " + "word " * 200)
    with patch.object(ai, "get_openai_client") as factory:
        client = factory.return_value.__aenter__.return_value
        client.responses.create = AsyncMock(return_value=response)
        answer = await ai.get_astrology_prediction(chart, "career", "test", bot_mode=mode)
        assert len(answer.split()) == limit and "?" not in answer
        assert client.responses.create.await_count == 1
        kwargs = client.responses.create.call_args.kwargs
        assert json.loads(kwargs["input"])["facts"]["topic"] == "career"
        assert str(limit) in kwargs["instructions"]


@pytest.mark.asyncio
async def test_stream_filters_followup_and_respects_cap(chart):
    with patch.object(ai, "get_openai_client") as factory:
        client = factory.return_value.__aenter__.return_value
        stream = AsyncMock()
        stream.__aiter__.return_value = [
            SimpleNamespace(type="response.output_text.delta", delta=t)
            for t in ["A cle", "ar message. What", " next? ", "word " * 120]
        ]
        client.responses.create = AsyncMock(return_value=stream)
        answer = "".join([part async for part in ai.get_astrology_prediction_stream(
            chart, "Meri naukri", "test", bot_mode="lite")])
        assert answer.startswith("A clear message. word")
        assert "?" not in answer and len(answer.split()) == 80
        assert client.responses.create.await_count == 1


def test_kp_computed_separately(chart):
    assert len(chart.kp_data.cusps) == 12
    assert chart.kp_data.planets["moon"].longitude != chart.planets["moon"].abs_pos
    for info in chart.kp_data.planets.values():
        assert info.house in info.significators
    for topic, houses in guru.HOUSES.items():
        facts = guru.select_facts(chart, topic, True, True)
        assert list(facts["cusps"]) == list(houses)
        assert all(set(row[3]).issubset(houses) for row in facts["rows"])
        assert facts["periods"] and facts["rows"]
        assert "shadbala" not in str(facts).lower()
    no_kp = chart.model_copy(update={"kp_data": None})
    assert ai.prepare(no_kp, "career", True, "pro") == (guru.MISSING[0], None)


@pytest.mark.asyncio
async def test_explicit_lookups(chart):
    with patch.object(ai, "get_openai_client") as client:
        for question, kp, value in [
            ("Who is the sub-lord of my 10th house?", True, chart.kp_data.cusps[10].sub_lord),
            ("Shani kis bhav mein hai?", False, chart.planets["saturn"].house),
            ("चंद्र किस भाव में है?", True, chart.kp_data.planets["moon"].house),
            ("What sign is Venus in?", False, chart.planets["venus"].sign),
        ]:
            answer = await ai.get_astrology_prediction(chart, question, "test", is_kp_mode=kp)
            assert str(value) in answer
        client.assert_not_called()


def test_api_round_trip():
    from fastapi.testclient import TestClient
    from fastapi_app import app
    from astro_api.v1.config import get_settings, Settings

    app.dependency_overrides[get_settings] = lambda: Settings(KEY="")
    try:
        with patch("astro_api.v1.routers.chart.get_location_data", return_value=(28.61, 77.2, "Delhi")):
            client = TestClient(app)
            response = client.post("/api/v1/chart/generate", json={
                "name": "Sample", "birth_date": "1995-07-12", "birth_time": "04:10",
                "birth_place": "Delhi", "gender": "Other",
            })
        assert response.status_code == 200
        chart_data = response.json()
        assert chart_data["shadbala"] and chart_data["complete_dasha"]
        with patch.object(ai, "get_openai_client") as factory:
            response = client.post("/api/v1/ai/predict", json={
                "chart_data": chart_data, "is_kp_mode": True, "question": "10th cusp sub-lord?",
            })
            assert chart_data["kp_data"]["cusps"]["10"]["sub_lord"] in response.json()["answer"]
            factory.assert_not_called()
            app.dependency_overrides[get_settings] = lambda: Settings(KEY="fake")
            model = factory.return_value.__aenter__.return_value
            model.responses.create = AsyncMock(return_value=SimpleNamespace(output_text="उत्तर। और क्या?"))
            response = client.post("/api/v1/ai/predict", json={
                "chart_data": chart_data, "bot_mode": "lite", "question": "नौकरी कब मिलेगी?",
            })
            assert response.json() == {"answer": "उत्तर।", "suggestions": guru.suggestions("नौकरी कब मिलेगी?")}
            assert model.responses.create.await_count == 1
    finally:
        app.dependency_overrides.pop(get_settings)


@pytest.mark.parametrize("kp", [False, True])
@pytest.mark.asyncio
async def test_typed_followup_after_button(chart, kp):
    history = [
        {"role": "user", "content": [{"type": "text", "text": "What career suits me?"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "Consider teaching."}]},
        {"role": "user", "content": "Why?"},
        {"role": "assistant", "content": "You enjoy explaining things."},
    ]
    with patch.object(ai, "get_openai_client") as factory:
        stream = AsyncMock()
        stream.__aiter__.return_value = [
            SimpleNamespace(type="response.output_text.delta", delta="Explore a trial class.")
        ]
        create = AsyncMock(return_value=stream)
        factory.return_value.__aenter__.return_value.responses.create = create
        result = [chunk async for chunk in ai.get_astrology_prediction_stream(
            chart, "How do I start?", "test", history=history, is_kp_mode=kp)]
    assert result == ["Explore a trial class."]
    data = json.loads(create.call_args.kwargs["input"])
    assert data["question"] == "How do I start?"
    assert data["facts"]["topic"] == "career"
    assert data["history"][1]["content"] == "Consider teaching."
    assert ("cusps" in data["facts"]) == kp
    assert guru.suggestions("Why?", history) == guru.suggestions("career")


def test_context_switch_and_bounded_followups(chart):
    history = [{"role": "user", "content": "career"}, {"role": "assistant", "content": "Earlier answer."}]
    history += [{"role": "user", "content": "Why?"}, {"role": "assistant", "content": "More detail."}] * 3
    _, request = ai.prepare(chart, "और बताओ", False, "pro", history=history)
    data = json.loads(request["input"])
    assert len(data["history"]) == 4 and data["facts"]["topic"] == "career"
    _, request = ai.prepare(chart, "What about marriage?", False, "pro", history=history)
    assert json.loads(request["input"])["facts"]["topic"] == "marriage"
    assert ai.prepare(chart, "Why?", False, "pro", history=[])[0] == guru.CLARIFY[0]


def test_followup_after_local_lookup(chart):
    history = [{"role": "user", "content": "What sign is Venus in?"},
               {"role": "assistant", "content": chart.planets["venus"].sign}]
    _, request = ai.prepare(chart, "What does that mean?", False, "lite", history=history)
    assert json.loads(request["input"])["facts"]["rows"]


@pytest.mark.asyncio
async def test_chat_stream_shows_partial_words_and_finalizes(chart):
    with patch.object(ai, "get_openai_client") as factory:
        stream = AsyncMock()
        stream.__aiter__.return_value = [
            SimpleNamespace(type="response.reasoning_text.delta", delta="private reasoning"),
            *[SimpleNamespace(type="response.output_text.delta", delta=part)
              for part in ["Con", "sider", " teach", "ing.", " What", " next? ", "word " * 100]],
        ]
        create = AsyncMock(return_value=stream)
        factory.return_value.__aenter__.return_value.responses.create = create
        replies = ai.get_astrology_prediction_stream(
            chart, "career", "sk-or-test", bot_mode="lite", model="openrouter/free", snapshots=True)
        assert await anext(replies) == "Con"
        updates = [text async for text in replies]
        assert updates[:3] == ["Consider", "Consider teach", "Consider teaching."]
        assert updates[-1].startswith("Consider teaching. word")
        assert "What" not in updates[-1] and len(updates[-1].split()) == 80
        assert create.call_args.kwargs["stream"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("requested", ["openai/paid", "gpt-5-nano", None])
async def test_space_cannot_stream_a_paid_model(chart, monkeypatch, requested):
    monkeypatch.setenv("SPACE_ID", "owner/space")
    with patch.object(ai, "get_openai_client") as factory:
        stream = AsyncMock()
        stream.__aiter__.return_value = [SimpleNamespace(type="response.output_text.delta", delta="Answer.")]
        create = AsyncMock(return_value=stream)
        factory.return_value.__aenter__.return_value.responses.create = create
        chunks = [s async for s in ai.get_astrology_prediction_stream(
            chart, "career", "sk-or-test", model=requested)]
        assert chunks == ["Answer."]
        assert create.call_args.kwargs["model"] == "openrouter/free"


@pytest.mark.asyncio
async def test_space_never_uses_paid_fallback(chart, monkeypatch):
    monkeypatch.setenv("SPACE_ID", "owner/space")
    with patch.object(ai, "get_openai_client") as factory:
        for key in ("", "other-provider"):
            assert [s async for s in ai.get_astrology_prediction_stream(chart, "career", key)]
            assert await ai.get_astrology_prediction(chart, "career", key)
        factory.assert_not_called()
        create = AsyncMock(return_value=SimpleNamespace(output_text="Answer."))
        factory.return_value.__aenter__.return_value.responses.create = create
        assert await ai.get_astrology_prediction(chart, "career", "sk-or-test") == "Answer."
        assert create.call_args.kwargs["model"] == "openrouter/free"
