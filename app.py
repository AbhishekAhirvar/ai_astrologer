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
from pathlib import Path
from dotenv import dotenv_values
from openai import AuthenticationError, RateLimitError, APITimeoutError
from datetime import datetime

# Table generation logic moved to backend.table_renderer

user_requests = defaultdict(list)
MAX_REQUESTS_PER_MINUTE = 10
CHARTS_DIR = "./generated_charts"
REPORT_CACHE = {}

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
    """Delete files in directory older than max_age_seconds or just clear it"""
    if not os.path.exists(directory):
        return
    
    now = time.time()
    for filename in os.listdir(directory):
        file_path = os.path.join(directory, filename)
        try:
            if os.path.isfile(file_path):
                # For now, let's just clear everything to be sure "purana delete ho jaye"
                # If you want to keep files for a while, use: if now - os.path.getmtime(file_path) > max_age_seconds:
                os.remove(file_path)
        except Exception as e:
            logger.error(f"Error deleting {file_path}: {e}")

async def generate_report(name, gender, dob_date, dob_time, place_name):
    """Generate birth chart with all tables (Async + Cached)"""
    if not all([name, dob_date, dob_time, place_name]):
        return "⚠️ All fields are required!", None, None, None, None, None, None, None
    
    cache_key = get_report_cache_key(name, dob_date, dob_time, place_name, gender)
    if cache_key in REPORT_CACHE:
        # Validate cache: check if file paths still exist (important for HF Spaces)
        cached_result = REPORT_CACHE[cache_key]
        # cached_result = (summary_text, table_path, nak_table_path, d1_img, chart, d9_img, shadbala_img, dasha_html_content)
        files_to_check = [cached_result[1], cached_result[2], cached_result[3], cached_result[5], cached_result[6]]
        files_exist = all(f and os.path.exists(f) for f in files_to_check if f)
        
        if files_exist:
            logger.info("Serving cached report")
            return cached_result
        else:
            logger.warning("Cached files no longer exist")
            del REPORT_CACHE[cache_key]  # Remove stale cache

    logger.info("Generating chart report")
    cleanup_old_charts(CHARTS_DIR)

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
        if not dob_dt: return "❌ Invalid Date format.", None, None, None, None, None, None, None
        year, month, day = dob_dt.year, dob_dt.month, dob_dt.day
        dob_date = dob_dt.strftime("%Y-%m-%d")

        # Time parsing
        time_parts = dob_time.split(":")
        hour, minute = int(time_parts[0]), int(time_parts[1])
        
        # Async Location Lookup
        loc_data = await get_location_data(place_name)
        if not loc_data:
            return f"❌ Location '{place_name}' not found.", None, None, None, None, None, None, None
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
        
        # Blocking chart rendering
        chart_images = await asyncio.to_thread(generate_all_charts, chart, person_name=name, output_dir=CHARTS_DIR)
        
        timestamp = int(time.time())
        table_path = os.path.join(CHARTS_DIR, f"{name}_planetary_table_{timestamp}.png")
        nak_table_path = os.path.join(CHARTS_DIR, f"{name}_nakshatra_detailed_{timestamp}.png")
        
        await asyncio.to_thread(create_planetary_table_image, chart, table_path)
        await asyncio.to_thread(create_detailed_nakshatra_table, chart, nak_table_path)

        # Both the report and chat consume the same precomputed values.
        shadbala_img, _ = await asyncio.to_thread(create_shadbala_plots, chart, CHARTS_DIR)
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

        summary_text = f"## 🌟 Birth Chart: {name_val}\n**👤 Gender:** {gender}\n**📍 Location:** {address}\n**📅 Date/Time:** {dob_date} at {dob_time}\n---\n### 🌙 MOON NAKSHATRA\n**Nakshatra:** {getattr(moon_naks, 'nakshatra', 'N/A')}\n**Lord:** {getattr(moon_naks, 'lord', 'N/A')}"
        
        d1_img = chart_images.get('D1')
        
        # Pre-generate D9 for faster initial display
        chart_json = get_chart_json(chart)
        d9_img = await asyncio.to_thread(generate_single_varga, chart_json, "D9", person_name=name_val, output_dir=CHARTS_DIR)
        
        result = (summary_text, table_path, nak_table_path, d1_img, chart, d9_img, shadbala_img, dasha_html_content)
        REPORT_CACHE[cache_key] = result
        return result

    except Exception as e:
        logger.exception(f"Error in generate_report: {e}")
        return f"⚠️ Error: {str(e)}", None, None, None, None, None, None, None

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



# Custom CSS for proper textbox rendering
custom_css = """
th, td {
    padding: 8px !important; 
}

#dasha-timeline .dasha-panel {
    padding: 12px;
    background: var(--background-fill-primary);
    border: 1px solid var(--border-color-primary);
    border-radius: 8px;
}
#dasha-timeline h3 {
    color: var(--body-text-color);
    margin: 0 0 10px;
}
#dasha-timeline .dasha-scroll {
    overflow-x: auto;
}
#dasha-timeline .dasha-scroll + h3 {
    margin-top: 22px;
}
#dasha-timeline table {
    width: 100%;
    border-collapse: collapse;
    font-variant-numeric: tabular-nums;
}
#dasha-timeline th, #dasha-timeline td {
    color: var(--body-text-color);
    background: var(--background-fill-primary);
    border: 1px solid var(--border-color-primary);
    text-align: left;
    white-space: nowrap;
}
#dasha-timeline th {
    background: var(--background-fill-secondary);
    font-weight: 600;
}
#dasha-timeline .dasha-lord {
    color: #b93822;
    font-weight: 600;
}
.dark #dasha-timeline .dasha-lord {
    color: #ff9985;
}
"""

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


with gr.Blocks(title="Vedic Astrology AI", fill_height=False) as demo:
    
    chart_state = gr.State(None)
    
    gr.HTML("""
    <div style='text-align: center; padding: 20px;'>
        <h1>🌟 Vedic Astrology AI</h1>
        <p>Birth Charts • Nakshatras • Divisional Charts • AI Predictions</p>
        <p style='font-size: 12px; color: #666;'>Vedic and KP astrology (2026 Responses API)</p>
    </div>
    """)
    
    with gr.Tabs():
        
        # TAB 1: Chart Generator
        with gr.Tab("📊 Birth Chart Generator"):
            gr.Markdown("### Enter Birth Details")
            
            with gr.Group():
                with gr.Row():
                    name = gr.Textbox(label="Name", placeholder="John Doe", scale=2)
                    gender = gr.Radio(["Male", "Female", "Other"], label="Gender", value="Male", scale=1)
                
                with gr.Row():
                    dob_date = gr.Textbox(label="Birth Date", placeholder="YYYY-MM-DD", value=datetime.now().strftime("%Y-%m-%d"))
                    dob_time = gr.Textbox(label="Birth Time", placeholder="HH:MM", value=datetime.now().strftime("%H:%M"))
                
                place_name = gr.Textbox(label="Birth Place", placeholder="New Delhi, India", value="New Delhi")
            
            generate_btn = gr.Button("🔮 Generate Chart", variant="primary", size="lg")
            
            chart_summary = gr.Markdown()
            
            # Charts in TABS
            with gr.Tabs():
                with gr.Tab("📋 Planetary Positions"):
                    planetary_table_img = gr.Image(label="Planetary Positions Table", height=450)
                
                with gr.Tab("🌙 Nakshatra Analysis"):
                    nakshatra_detailed_img = gr.Image(label="Detailed Nakshatra Analysis", height=500)
                
                with gr.Tab("🎯 D1 - Rasi Chart"):
                    d1_chart = gr.Image(label="D1 Birth Chart", height=500)
                
                with gr.Tab("💪 Shadbala Strength"):
                    shadbala_chart_img = gr.Image(label="Shadbala Bar Chart", height=500)
                    
                with gr.Tab("⏳ Dasha Timeline"):
                    dasha_html = gr.HTML(label="Vimshottari Dasha Analysis", elem_id="dasha-timeline")
                
                with gr.Tab("💠 Divisional Charts (Vargas)"):
                    with gr.Group():
                        varga_select = gr.Dropdown(
                            label="Select Varga Chart",
                            choices=[
                                "D1 Rasi", "Moon Chart", "Sun Chart", "Arudha Lagna",
                                "D2 Hora", "D3 Drekkana", "D4 Chaturthamsa", 
                                "D5 Panchamsa", "D6 Shashtamsa", "D7 Saptamsa", "D8 Ashtamsa",
                                "D9 Navamsa", "D10 Dasamsa", "D11 Rudramsa", "D12 Dwadasamsa",
                                "D16 Shodasamsa", "D20 Vimsamsa", "D24 Siddhamsa", 
                                "D27 Nakshatramsa", "D30 Trimsamsa", "D40 Khavedamsa", 
                                "D45 Akshavedamsa", "D60 Shashtyamsa"
                            ],
                            value="D9 Navamsa"
                        )
                    varga_chart_img = gr.Image(label="Varga Chart", height=500)
        
        # TAB 2: Vedic AI Chat
        with gr.Tab("🕉️ Vedic AI Chat"):
            # Bot Mode Selector
            gr.Markdown("### 🤖 AI Mode Selection")
            with gr.Group():
                vedic_bot_mode = gr.Radio(
                    choices=["PRO (Accuracy)", "LITE (Tokens)", "LEGACY (Classic)"],
                    value="PRO (Accuracy)",
                    label="Bot Mode",
                    info="PRO: Maximum accuracy | LITE: Token-optimized | LEGACY: Classic behavior"
                )
                vedic_model_select = model_picker()
            
            with gr.Row():
                # SIDEBAR (Left)
                with gr.Column(scale=1):
                    gr.Markdown("### ❓ Vedic Quick Questions")
                    vedic_examples = [
                        "💡 Will higher education help me?",
                        "🎉 Will party lifestyle help me?",
                        "🧭 Friends or family: who helps me?",
                        "💍 Will marriage bring me happiness?",
                        "🧘‍ Will monk life benefit me?",
                        "✈️ Can travel improve my life?",
                        "📈 Will I succeed in stock trading?",
                        "⭐ Will I become famous?",
                        "💰 Will I become a millionaire?",
                        "👤 Describe my future spouse?",
                        "👨‍👧 Relationship with my father?",
                        "🎟️ Can I win the lottery?",
                        "🔍 Special yogas in my chart?",
                        "💼 Best career path for me?",
                        "🌏 Will I get foreign education?"
                    ]
                    
                    vedic_q_btns = []
                    for ex in vedic_examples:
                        vedic_q_btns.append(gr.Button(ex, variant="ghost", size="sm"))

                # MAIN CHAT (Right)
                with gr.Column(scale=3):
                    gr.Markdown("### 🕉️ Expert Vedic Astrologer")
                    v_chatbot = gr.Chatbot(label="Vedic Astrology Chat", height=500)
                    
                    with gr.Column() as v_suggestion_row:
                        v_s_btn1 = gr.Button("", visible=False, size="sm")
                        v_s_btn2 = gr.Button("", visible=False, size="sm")
                        v_s_btn3 = gr.Button("", visible=False, size="sm")
                    
                    with gr.Group():
                        v_msg = gr.Textbox(label="Ask Vedic Astrology", placeholder="Ask any question about your life...", scale=7)

        # TAB 3: KP AI Chat
        with gr.Tab("🧭 KP AI Chat"):
            # Bot Mode Selector
            gr.Markdown("### 🤖 AI Mode Selection")
            with gr.Group():
                kp_bot_mode = gr.Radio(
                    choices=["PRO (Accuracy)", "LITE (Tokens)", "LEGACY (Classic)"],
                    value="PRO (Accuracy)",
                    label="Bot Mode",
                    info="PRO: Maximum accuracy | LITE: Token-optimized | LEGACY: Classic behavior"
                )
                kp_model_select = model_picker()
            
            with gr.Row():
                # SIDEBAR (Left)
                with gr.Column(scale=1):
                    gr.Markdown("### 🔭 KP Quick Questions")
                    kp_examples = [
                        "🎯 Who is the sub-lord of my 10th house?",
                        "💼 Which planets are significators for my career?",
                        "🌟 What are my ruling planets right now?",
                        "💍 KP analysis: When will I get married?",
                        "📈 Which house cusp signifies business success?",
                        "🌏 Will I travel abroad according to KP?",
                        "🏦 Financial significators in my chart?",
                        "🛡️ My strongest house significator?",
                        "🔍 Sub-lord of my 7th house (Marriage)?",
                        "📉 Career obstacles in KP chart?"
                    ]
                    
                    kp_q_btns = []
                    for ex in kp_examples:
                        kp_q_btns.append(gr.Button(ex, variant="ghost", size="sm"))

                # MAIN CHAT (Right)
                with gr.Column(scale=3):
                    gr.Markdown("### 🔭 Expert KP Astrologer")
                    kp_chatbot = gr.Chatbot(label="KP Astrology Chat", height=500)
                    
                    with gr.Column() as kp_suggestion_row:
                        kp_s_btn1 = gr.Button("", visible=False, size="sm")
                        kp_s_btn2 = gr.Button("", visible=False, size="sm")
                        kp_s_btn3 = gr.Button("", visible=False, size="sm")
                    
                    with gr.Group():
                        kp_msg = gr.Textbox(label="Ask KP Astrology", placeholder="Ask using Krishnamurti Paddhati rules...", scale=7)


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
