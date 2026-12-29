# Testing

Use Python 3.12, the same version configured for the Space and GitHub Actions.

```bash
python -m pip install -r requirements-dev.txt
python -m pip check
MPLBACKEND=Agg GRADIO_ANALYTICS_ENABLED=False python -m pytest -q -ra tests
```

The offline suite exercises chart calculations, compact Guru payloads and follow-ups, FastAPI routes, and the Gradio report callback. The report test substitutes only the location lookup. Swiss Ephemeris and image rendering run on a sample chart with the same name and two different birth dates. This catches reports that overwrite one another and cached files that disappear before a browser reads them.

## Separate service checks

Run this separately to check the live geocoder. This sends the test lookup for New Delhi to the configured geocoding service.

```bash
LIVE_GEOCODING=1 python -m pytest -q tests/backend/test_backend.py::test_backend_integration
```

Provider experiments and the optional VedAstro example run separately from the offline suite. Some experiments compare prompts or produce output files and depend on credentials. The offline tests use provider mocks to validate application behavior. They do not establish interpretation accuracy or live model availability.

## Demo

- In Gradio, use a sample name and birth date, enter a 24-hour time in IST, and look up New Delhi. The place lookup requires network access.
- Open KP reading and ask “10th cusp sub-lord?” The answer comes from the computed chart and works without a model key.
- Ask a focused interpretation question only if the configured provider is available.
- Open a second chart and return to the first report in a separate browser session. The first chart’s images remain available until their artifacts expire.
