import matplotlib

# The web server renders static charts in request workers.
matplotlib.use("Agg")

import gradio as gr
import asyncio
import hashlib
from backend.location import get_location_data
from backend.astrology import generate_vedic_chart
from backend.ai import get_astrology_prediction_stream
from backend.openrouter_models import AUTO_CHOICE, FREE_MODEL, model_choices, space_mode
from backend.guru import suggestions as fixed_suggestions, IST
from backend.chart_renderer import generate_all_charts, generate_single_varga, get_chart_json
from backend.shadbala_renderer import create_shadbala_plots
from backend.dasha_renderer import create_dasha_html

from backend.table_renderer import create_planetary_table_image, create_detailed_nakshatra_table
from backend.logger import logger
import time
from collections import defaultdict
from PIL import Image, ImageDraw, ImageFont
import os
import shutil
from tempfile import mkdtemp
from pathlib import Path
from dotenv import dotenv_values
from openai import AuthenticationError, RateLimitError, APITimeoutError
from datetime import datetime

# Table generation logic moved to backend.table_renderer

user_requests = defaultdict(list)
MAX_REQUESTS_PER_MINUTE = 10
CHARTS_DIR = "./generated_charts"
REPORT_CACHE = {}
MAX_CACHED_REPORTS = 128

def get_report_cache_key(name, dob, tob, place, gender):
    key = (name, dob, tob, place, gender, datetime.now(IST).date())
    return hashlib.sha256(repr(key).encode()).hexdigest()

def check_rate_limit(identifier="default"):
    now = time.time()
    user_requests[identifier] = [t for t in user_requests[identifier] if now - t < 60]
    if len(user_requests[identifier]) >= MAX_REQUESTS_PER_MINUTE:
        return False
    user_requests[identifier].append(now)
    return True

def cleanup_old_charts(directory, max_age_seconds=3600):
    """Remove expired report artifacts while keeping recently generated images available."""
    root = Path(directory)
    if not root.is_dir():
        return

    cutoff = time.time() - max_age_seconds
    for path in root.iterdir():
        try:
            if path.is_symlink() or path.stat().st_mtime >= cutoff:
                continue
            if path.is_dir() and path.name.startswith("report-"):
                shutil.rmtree(path)
            elif path.is_file() and path.suffix == ".png":
                path.unlink()
        except FileNotFoundError:
            # Another report request may already have removed the artifact.
            continue
        except OSError:
            logger.warning("Could not remove an expired chart artifact", exc_info=True)


def report_images_exist(result):
    # Planet and nakshatra tables plus D1 and D9 are required. Shadbala is optional.
    required_images = (result[1], result[2], result[3], result[5])
    if result[6]:
        required_images += (result[6],)
    return all(path and Path(path).is_file() for path in required_images)


async def generate_report(name, gender, dob_date, dob_time, place_name):
    """Generate birth chart with all tables (Async + Cached)"""
    if not all([name, dob_date, dob_time, place_name]):
        return "Enter your name, birth date, time and birthplace.", None, None, None, None, None, None, None
    
    cleanup_old_charts(CHARTS_DIR)
    cache_key = get_report_cache_key(name, dob_date, dob_time, place_name, gender)
    cached_report = REPORT_CACHE.get(cache_key)
    if cached_report is not None:
        if report_images_exist(cached_report):
            logger.info("Serving cached report")
            return cached_report
        del REPORT_CACHE[cache_key]

    logger.info("Generating chart report")
    report_dir = None
    try:
        # Date parsing logic (kept same as before but inside async)
        dob_dt = None
        formats_to_try = ["%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y/%m/%d", "%d%m%Y", "%Y%m%d"]
        clean_date = dob_date.strip()
        for fmt in formats_to_try:
            try:
                dob_dt = datetime.strptime(clean_date, fmt)
                break
            except ValueError: continue
        if not dob_dt: return "Enter a valid birth date, such as 1995-07-12.", None, None, None, None, None, None, None
        year, month, day = dob_dt.year, dob_dt.month, dob_dt.day
        dob_date = dob_dt.strftime("%Y-%m-%d")

        # Time parsing
        try:
            birth_time = datetime.strptime(dob_time.strip(), "%H:%M")
        except ValueError:
            return ("Enter a 24-hour birth time, such as 14:30.",) + (None,) * 7
        hour, minute = birth_time.hour, birth_time.minute
        
        # Async Location Lookup
        loc_data = await get_location_data(place_name)
        if not loc_data:
            return f"Could not find '{place_name}'. Try the city and country.", None, None, None, None, None, None, None
        lat, lon, address = loc_data

        # Blocking chart gen in thread (Enable All Features)
        chart = await asyncio.to_thread(
            generate_vedic_chart, 
            name, year, month, day, hour, minute, place_name, 
            lat, lon, "Asia/Kolkata", include_reading=True
        )
        if isinstance(chart, dict) or chart.error:
            raise ValueError("Chart calculation failed")
        chart.metadata.gender = gender
        
        # Give each report its own artifact directory, including reports for the same name.
        Path(CHARTS_DIR).mkdir(parents=True, exist_ok=True)
        report_dir = mkdtemp(prefix="report-", dir=CHARTS_DIR)
        chart_images = await asyncio.to_thread(
            generate_all_charts, chart, person_name=name, output_dir=report_dir
        )
        table_path = os.path.join(report_dir, "planetary_table.png")
        nak_table_path = os.path.join(report_dir, "nakshatra_table.png")
        await asyncio.to_thread(create_planetary_table_image, chart, table_path)
        await asyncio.to_thread(create_detailed_nakshatra_table, chart, nak_table_path)

        # Both the report and chat consume the same precomputed values.
        shadbala_img, _ = await asyncio.to_thread(create_shadbala_plots, chart, report_dir)
        dasha_html_content = await asyncio.to_thread(create_dasha_html, chart.complete_dasha)

        # Summary Text
        if hasattr(chart, 'planets'):
            moon_data = chart.planets.get('moon')
            moon_naks = moon_data.nakshatra if moon_data and hasattr(moon_data, 'nakshatra') else {}
            metadata = chart.metadata
            name_val = getattr(metadata, 'name', 'User')
        else: # Dict fallback
            moon_naks = chart['moon'].get('nakshatra', {})
            metadata = chart.get('_metadata', {})
            name_val = metadata.get('name', 'User')

        summary_text = (f"### {name_val}’s chart\n{address} · {dob_date} · {dob_time} IST\n\n"
                        f"**Moon nakshatra** {getattr(moon_naks, 'nakshatra', 'N/A')}  \n"
                        f"**Ruling planet** {getattr(moon_naks, 'lord', 'N/A')}")
        
        result = (
            summary_text, table_path, nak_table_path, chart_images.get("D1"),
            chart, chart_images.get("D9"), shadbala_img, dasha_html_content,
        )
        if not report_images_exist(result):
            raise OSError("The chart report is missing required images")
        REPORT_CACHE[cache_key] = result
        while len(REPORT_CACHE) > MAX_CACHED_REPORTS:
            del REPORT_CACHE[next(iter(REPORT_CACHE))]
        return result

    except Exception:
        if report_dir is not None:
            shutil.rmtree(report_dir, ignore_errors=True)
        logger.exception("Chart report generation failed")
        return ("Could not generate the chart report. Please try again.",) + (None,) * 7


def update_varga_display(chart_data, varga_type):
    """Update varga chart image based on dropdown selection"""
    if not chart_data:
        return None
    
    # Map label to chart key
    mapping = {
        "D1 Rasi": "D1", "Moon Chart": "Moon", "Sun Chart": "Sun", "Arudha Lagna": "Arudha"
    }
    
    chart_code = mapping.get(varga_type)
    if not chart_code:
        # Extract D number from string like "D9 Navamsa" -> "D9"
        chart_code = varga_type.split(' ')[0]
    
    # Handle object or dict
    if hasattr(chart_data, 'metadata'):
        name = getattr(chart_data.metadata, 'name', 'User')
    else:
        name = chart_data.get('_metadata', {}).get('name', 'User')
    
    chart_json = get_chart_json(chart_data)
    img_path = generate_single_varga(chart_json, chart_code, person_name=name, output_dir=CHARTS_DIR)
    return img_path



FRONTEND = Path(__file__).with_name("frontend")
custom_css = (FRONTEND / "workspace.css").read_text()
chart_preview = (FRONTEND / "chart-preview.html").read_text()


def chat_error_message(error):
    if isinstance(error, AuthenticationError):
        return ("⚠️ OpenRouter rejected the API key (401). Create a new key at "
                "https://openrouter.ai/settings/keys and replace OPENROUTER_API_KEY "
                "in the local .env file. Save it and resend your question.")
    if isinstance(error, RateLimitError):
        return "⚠️ OpenRouter rate limit reached. Try another free model or wait for your quota to reset."
    if isinstance(error, APITimeoutError):
        return "⚠️ The model took too long to respond. Retry or select another model."
    if getattr(error, "status_code", None) == 402:
        return "⚠️ OpenRouter requires credits for this request. Check your balance or select a free model."
    return "⚠️ Answer unavailable. Please retry."


def update_models(include_paid, selected, refresh=False):
    choices, available = model_choices(include_paid, refresh)
    if not available:
        gr.Warning("Could not load the OpenRouter catalog. Use Refresh models to retry.")
    if selected not in dict(choices).values():
        selected = FREE_MODEL
    return gr.update(choices=choices, value=selected)


def model_picker():
    with gr.Row():
        paid = gr.Checkbox(label="Include paid models", value=False, visible=not space_mode())
        refresh = gr.Button("Refresh models", size="sm")
    picker = gr.Dropdown(
        choices=[AUTO_CHOICE], value=FREE_MODEL, filterable=True, interactive=True,
        label="OpenRouter model",
        info="Type a provider or model name to search. Auto picks a free model for each request.",
    )
    demo.load(update_models, [paid, picker], picker, api_name=False)
    paid.input(update_models, [paid, picker], picker, api_name=False)
    refresh.click(lambda show, current: update_models(show, current, True),
                  [paid, picker], picker, api_name=False)
    return picker


VARGAS = [
    "D1 Rasi", "Moon Chart", "Sun Chart", "Arudha Lagna",
    "D2 Hora", "D3 Drekkana", "D4 Chaturthamsa",
    "D5 Panchamsa", "D6 Shashtamsa", "D7 Saptamsa", "D8 Ashtamsa",
    "D9 Navamsa", "D10 Dasamsa", "D11 Rudramsa", "D12 Dwadasamsa",
    "D16 Shodasamsa", "D20 Vimsamsa", "D24 Siddhamsa",
    "D27 Nakshatramsa", "D30 Trimsamsa", "D40 Khavedamsa",
    "D45 Akshavedamsa", "D60 Shashtyamsa"
]


def reading_workspace(title, description, questions):
    gr.Markdown(f"## {title}\n{description}", elem_classes="section-title")
    with gr.Row(elem_classes="reading-layout"):
        with gr.Column(scale=2, min_width=265):
            gr.Markdown("### Suggested questions")
            buttons = [gr.Button(q, size="sm", elem_classes="topic-button") for q in questions]
            with gr.Accordion("Reading settings", open=False):
                mode = gr.Radio(
                    choices=[("Detailed", "PRO (Accuracy)"), ("Brief", "LITE (Tokens)"), ("Classic", "LEGACY (Classic)")],
                    value="PRO (Accuracy)", label="Response style",
                )
                model = model_picker()
        with gr.Column(scale=5, min_width=280):
            chat = gr.Chatbot(label=title, height=380, placeholder="Generate your birth chart, then ask a question about it.")
            message = gr.Textbox(label="Your question", placeholder="Ask about your chart…", submit_btn=True)
            followups = [gr.Button("", visible=False, size="sm") for _ in range(3)]
    return mode, model, buttons, chat, message, followups


with gr.Blocks(title="AI Astrologer", fill_height=False) as demo:
    chart_state = gr.State(None)
    gr.HTML('<header class="masthead"><span class="brand-mark" aria-hidden="true"></span>'
            '<h1>AI Astrologer</h1></header>')
    with gr.Tabs(elem_id="workspace-tabs"):
        with gr.Tab("Birth chart"):
            gr.Markdown("## Birth chart\nMap your planetary positions and explore the periods of your life.", elem_classes="section-title")
            with gr.Row(elem_classes="chart-layout"):
                with gr.Column(min_width=270, scale=3, elem_classes="birth-form"):
                    gr.Markdown("### Birth details")
                    name = gr.Textbox(label="Name", placeholder="Enter your name")
                    gender = gr.Radio(["Male", "Female", "Other"], label="Gender", value="Male")
                    with gr.Row():
                        dob_date = gr.Textbox(label="Birth date", placeholder="YYYY-MM-DD", min_width=120)
                        dob_time = gr.Textbox(label="Birth time (IST)", placeholder="HH:MM · 24-hour", min_width=120)
                    place_name = gr.Textbox(label="Birthplace", placeholder="City, country")
                    generate_btn = gr.Button("Generate birth chart", variant="primary", elem_id="generate-chart")
                    chart_summary = gr.Markdown()
                with gr.Column(min_width=290, scale=5):
                    preview = gr.HTML(chart_preview)
                    with gr.Column(visible=False) as report:
                        with gr.Tabs():
                            with gr.Tab("Rasi"):
                                d1_chart = gr.Image(label="D1 birth chart", interactive=False)
                            with gr.Tab("Planets"):
                                planetary_table_img = gr.Image(label="Planetary positions", interactive=False)
                            with gr.Tab("Nakshatras"):
                                nakshatra_detailed_img = gr.Image(label="Nakshatra analysis", interactive=False)
                            with gr.Tab("Strength"):
                                shadbala_chart_img = gr.Image(label="Shadbala strength", interactive=False)
                            with gr.Tab("Dasha timeline"):
                                dasha_html = gr.HTML(elem_id="dasha-timeline")
                            with gr.Tab("Divisions"):
                                varga_select = gr.Dropdown(label="Divisional chart", choices=VARGAS, value="D9 Navamsa")
                                varga_chart_img = gr.Image(label="Varga chart", interactive=False)
        with gr.Tab("Vedic reading"):
            vedic_bot_mode, vedic_model_select, vedic_q_btns, v_chatbot, v_msg, (v_s_btn1, v_s_btn2, v_s_btn3) = reading_workspace(
                "Vedic reading", "Explore your houses, planets and dashas through the Parashara tradition.",
                ["Which career paths suit me?", "What does my chart suggest about marriage?",
                 "Could I study abroad?", "How does my chart describe my finances?"])
        with gr.Tab("KP reading"):
            kp_bot_mode, kp_model_select, kp_q_btns, kp_chatbot, kp_msg, (kp_s_btn1, kp_s_btn2, kp_s_btn3) = reading_workspace(
                "KP reading", "Explore cusp sub-lords and significators through Krishnamurti Paddhati.",
                ["Who is the sub-lord of my 10th house?", "Which planets signify my career?",
                 "What does my seventh house suggest about marriage?", "What indicates foreign travel?"])

    async def handle_chat_input(user_input, history, chart_data, is_kp=False, bot_mode_ui="PRO (Accuracy)", model=FREE_MODEL):
        """Unified chat entry point with streaming and memory"""
        if not chart_data:
            history.append({"role": "user", "content": user_input})
            history.append({"role": "assistant", "content": "⚠️ Please generate a birth chart first!"})
            yield history, "", gr.Button(visible=False), gr.Button(visible=False), gr.Button(visible=False)
            return
        
        if not check_rate_limit():
            history.append({"role": "user", "content": user_input})
            history.append({"role": "assistant", "content": "⚠️ Rate limit exceeded."})
            yield history, "", gr.Button(visible=False), gr.Button(visible=False), gr.Button(visible=False)
            return
        
        config = dotenv_values(Path(__file__).with_name(".env"))
        router_key = (config.get("OPENROUTER_API_KEY", os.getenv("OPENROUTER_API_KEY")) or "").strip()
        if router_key and not router_key.startswith("sk-or-"):
            raise gr.Error("Check OPENROUTER_API_KEY in .env")
        api_key = router_key or (os.getenv("OPENAI_API_KEY") or os.getenv("KEY") or "").strip()
        
        # Parse bot mode from UI
        if "LITE" in bot_mode_ui:
            bot_mode = "lite"
        elif "LEGACY" in bot_mode_ui:
            bot_mode = "legacy"
        else:  # PRO
            bot_mode = "pro"
        
        previous = history.copy()
        history.append({"role": "user", "content": user_input})
        history.append({"role": "assistant", "content": "Waiting for the model…"})
        yield history, "", gr.Button(visible=False), gr.Button(visible=False), gr.Button(visible=False)

        try:
            stream_gen = get_astrology_prediction_stream(
                chart_data, user_input, api_key=api_key, is_kp_mode=is_kp, history=previous,
                bot_mode=bot_mode, model=model or FREE_MODEL, snapshots=True,
            )
            async for text in stream_gen:
                history[-1]["content"] = text
                yield history, gr.skip(), gr.skip(), gr.skip(), gr.skip()
        except Exception as e:
            logger.error("Stream error: %s", type(e).__name__)
            history[-1]["content"] = chat_error_message(e)
            yield history, "", gr.Button(visible=False), gr.Button(visible=False), gr.Button(visible=False)
            return

        suggestions = fixed_suggestions(user_input, previous)
        yield history, "", gr.Button(value=suggestions[0], visible=True), gr.Button(value=suggestions[1], visible=True), gr.Button(value=suggestions[2], visible=True)

    # Wrappers
    async def vedic_chat_handler(u, h, c, bm, m):
        async for res in handle_chat_input(u, h, c, False, bm, m):
            yield res

    async def kp_chat_handler(u, h, c, bm, m):
        async for res in handle_chat_input(u, h, c, True, bm, m):
            yield res

    # VEDIC EVENTS
    v_msg.submit(
        vedic_chat_handler,
        [v_msg, v_chatbot, chart_state, vedic_bot_mode, vedic_model_select], 
        [v_chatbot, v_msg, v_s_btn1, v_s_btn2, v_s_btn3], show_progress="hidden"
    )
    for qb in vedic_q_btns:
        qb.click(
            vedic_chat_handler,
            [qb, v_chatbot, chart_state, vedic_bot_mode, vedic_model_select],
            [v_chatbot, v_msg, v_s_btn1, v_s_btn2, v_s_btn3], show_progress="hidden"
        )
    for sb in [v_s_btn1, v_s_btn2, v_s_btn3]:
        sb.click(
            vedic_chat_handler,
            [sb, v_chatbot, chart_state, vedic_bot_mode, vedic_model_select],
            [v_chatbot, v_msg, v_s_btn1, v_s_btn2, v_s_btn3], show_progress="hidden"
        )

    # KP EVENTS
    kp_msg.submit(
        kp_chat_handler,
        [kp_msg, kp_chatbot, chart_state, kp_bot_mode, kp_model_select], 
        [kp_chatbot, kp_msg, kp_s_btn1, kp_s_btn2, kp_s_btn3], show_progress="hidden"
    )
    for qb in kp_q_btns:
        qb.click(
            kp_chat_handler,
            [qb, kp_chatbot, chart_state, kp_bot_mode, kp_model_select],
            [kp_chatbot, kp_msg, kp_s_btn1, kp_s_btn2, kp_s_btn3], show_progress="hidden"
        )
    for sb in [kp_s_btn1, kp_s_btn2, kp_s_btn3]:
        sb.click(
            kp_chat_handler,
            [sb, kp_chatbot, chart_state, kp_bot_mode, kp_model_select],
            [kp_chatbot, kp_msg, kp_s_btn1, kp_s_btn2, kp_s_btn3], show_progress="hidden"
        )
    
    # Wire generate button
    generate_btn.click(
        generate_report,
        [name, gender, dob_date, dob_time, place_name],
        [chart_summary, planetary_table_img, nakshatra_detailed_img, d1_chart, chart_state, varga_chart_img, shadbala_chart_img, dasha_html],
        show_progress="minimal"
    ).then(
        lambda chart: (gr.update(visible=not bool(chart)), gr.update(visible=bool(chart)), "D9 Navamsa"),
        inputs=[chart_state], outputs=[preview, report, varga_select],
    ).then(
        lambda: ([], [], *(gr.Button("", visible=False) for _ in range(6))),
        outputs=[v_chatbot, kp_chatbot, v_s_btn1, v_s_btn2, v_s_btn3, kp_s_btn1, kp_s_btn2, kp_s_btn3],
    )
    
    # Update varga on dropdown change
    varga_select.change(
        update_varga_display,
        [chart_state, varga_select],
        [varga_chart_img]
    )


if __name__ == "__main__":
    # Clear cache and old files on startup (important for HF Spaces)
    REPORT_CACHE.clear()
    cleanup_old_charts(CHARTS_DIR)
    logger.info("App starting - cache cleared")
    demo.launch(share=False, server_name="0.0.0.0", server_port=7860, css=custom_css)
