---
title: AI Astrologer
emoji: 🪐
colorFrom: indigo
colorTo: purple
sdk: gradio
sdk_version: 6.3.0
python_version: "3.12"
app_file: app.py
pinned: false
---

# AI Astrologer

[Open the Astrologer Space](https://huggingface.co/spaces/abhishekahirvar/ai_astrologer)

Open **Birth chart**, enter the birth date, time in IST and birthplace, then select **Generate birth chart**. Explore the Rasi chart, planets, nakshatras, strength, dasha timeline and divisions in the report. Open **Vedic reading** or **KP reading** to ask a focused question in English, Hindi or Hinglish. **Reading settings** contains the model picker and response style. Python calculates both charts. The Guru interprets selected facts from the chosen system. Treat readings as traditional interpretations, especially for health and financial questions.

| Try this | Expected behavior |
| --- | --- |
| “10th cusp sub-lord?” in KP | Read the stored cusp locally without a model call. |
| “Meri shaadi kab hogi?” | Select marriage indicators and return a concise Hinglish interpretation. |
| “Tell me everything” in a new chat | Ask for a topic before sharing chart data. |

Lite answers have an 80-word limit and Pro answers have a 140-word limit. Three fixed suggestions appear separately. Topic selection covers career, marriage, wealth, health, education and foreign travel.

## Run locally

Use Python 3.12 in the project root. Start either the Gradio interface or the independent FastAPI service.

```sh
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -c 'from app import demo, custom_css; demo.launch(server_name="127.0.0.1", share=False, css=custom_css)'
```

For the API, run `python -m uvicorn fastapi_app:app --host 127.0.0.1 --port 8000` and open [interactive docs](http://127.0.0.1:8000/docs).

1. Check `GET /api/v1/health` for provider configuration.
2. Send `name`, `gender`, `birth_date` (YYYY-MM-DD), `birth_time` (HH:MM) and `birth_place` to `POST /api/v1/chart/generate`. The default timezone is Asia/Kolkata. Place lookup requires internet.
3. Pass the returned object as `chart_data` to `POST /api/v1/ai/predict` with `question`, `is_kp_mode` and `bot_mode` (`lite` or `pro`).

## Configuration and privacy

For Gradio, set `OPENROUTER_API_KEY` in a private local `.env` or in Hugging Face Space secrets. Auto routes to a free model. The local picker can also show paid models when explicitly enabled. On Hugging Face the server accepts only free OpenRouter models. Missing credentials still allow exact lookups and topic clarification.

The separate local FastAPI service reads `KEY` for OpenAI from the environment or `.env`. Keep keys out of Git. Place names go to the geocoder. Interpretation requests send the question and selected chart facts and, for follow-ups, recent conversation context to the provider. Avoid identifying details in questions.

## Verify the backend

```sh
python -m pip install 'pytest>=8,<9' pytest-asyncio
python -m pytest -q tests
LIVE_GEOCODING=1 python -m pytest -q tests/backend/test_backend.py
```

Run with provider credentials unset for offline checks. The last command explicitly checks New Delhi against the live geocoder. Optional provider and VedAstro integrations require their own dependencies or credentials.

Start with `backend/astrology.py` for chart generation, `backend/guru.py` for local lookups and topic selection, and `backend/ai.py` for request construction and answer limits.
