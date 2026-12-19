"""Deterministic routing and compact views of precomputed chart facts."""
import json
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import swisseph as swe

from backend.kp_significators import PLANET_CODES, SIGN_CODES

IST = ZoneInfo("Asia/Kolkata")
HOUSES = {
    "career": (2, 6, 10, 11), "marriage": (2, 7, 11),
    "wealth": (2, 6, 11), "health": (1, 5, 11),
    "education": (4, 5, 9), "travel": (3, 9, 12),
}
# Each phrase is a complete word or phrase, so "rich" cannot match "richard".
TERMS = {
    "career": "careers|career|job|jobs|work|profession|business|employment|promotion|naukri|naukari|kaam|vyapar|karobar|नौकरी|नोकरी|करियर|कैरियर|व्यवसाय|काम|प्रमोशन|व्यापार",
    "marriage": "marriage|marital|marry|married|spouse|wife|husband|partner|wedding|shaadi|shadi|vivah|rishta|jeevansathi|शादी|विवाह|जीवनसाथी|रिश्ता|पति|पत्नी",
    "wealth": "money|finances|wealth|rich|income|finance|financial|millionaire|property|salary|trading|lottery|savings|paisa|paise|dhan|kamai|aamdani|धन|पैसा|पैसे|कमाई|आय|वित्त|संपत्ति",
    "health": "health|disease|illness|body|medical|sehat|swasthya|tabiyat|स्वास्थ्य|सेहत|बीमारी|तबीयत",
    "education": "study|studying|studies|education|college|degree|exam|exams|padhai|padai|shiksha|पढ़ाई|पढ़ाई|पढाई|शिक्षा|परीक्षा",
    "travel": "travel|travelling|traveling|abroad|overseas|foreign|relocation|videsh|yatra|विदेश|विदेशी|यात्रा",
}
HINDI_LATIN = set((
    "mera meri mere mujhe kaise kya kab kyun hai hain kaisa hogi hoga milegi milega "
    "lagegi ke ka ki mein aur naukri naukari kaam vyapar karobar shaadi shadi vivah "
    "rishta jeevansathi paisa paise dhan kamai aamdani sehat swasthya tabiyat padhai "
    "padai shiksha videsh yatra"
).split())

# Three fixed, self-contained prompts per topic. Each routes without chat history.
SUGGESTIONS = {
    "career": (
        ("Which career suits me?", "Job or business?", "What affects my promotion?"),
        ("मेरे लिए कौन सा करियर सही है?", "नौकरी या व्यापार?", "प्रमोशन पर क्या असर है?"),
        ("Mere liye kaunsa career?", "Naukri ya vyapar?", "Meri promotion ke yog?")),
    "marriage": (
        ("What supports marriage?", "What is my spouse like?", "Marriage timing indicators?"),
        ("विवाह में क्या सहायक है?", "जीवनसाथी कैसे होंगे?", "शादी के समय के संकेत?"),
        ("Shaadi ke yog kya hain?", "Mera jeevansathi kaisa hoga?", "Shaadi kab hogi?")),
    "wealth": (
        ("What supports income?", "What affects savings?", "Wealth timing indicators?"),
        ("आय कैसे बढ़ेगी?", "धन कैसे बचाऊँ?", "कमाई के समय के संकेत?"),
        ("Meri kamai kaise badhegi?", "Paise kaise bachau?", "Dhan ke yog kab hain?")),
    "health": (
        ("Health and daily habits?", "Health and rest?", "What supports health?"),
        ("सेहत और दिनचर्या?", "सेहत और आराम?", "स्वास्थ्य के लिए क्या सहायक है?"),
        ("Sehat aur routine?", "Sehat aur aaram?", "Sehat ke liye kya karun?")),
    "education": (
        ("Which studies suit me?", "Higher education prospects?", "What supports exam preparation?"),
        ("कौन सी पढ़ाई सही है?", "उच्च शिक्षा के योग?", "परीक्षा में क्या सहायक है?"),
        ("Kaunsi padhai sahi hai?", "Higher education ke yog?", "Exam ki taiyari kaise karun?")),
    "foreign_education": (
        ("Study abroad prospects?", "Foreign education timing?", "Overseas studies obstacles?"),
        ("विदेश में पढ़ाई के योग?", "विदेश में शिक्षा कब?", "विदेश में पढ़ाई की बाधाएँ?"),
        ("Videsh mein padhai ke yog?", "Foreign education kab hogi?", "Videsh mein padhai ki rukavat?")),
    "travel": (
        ("Travel abroad?", "Relocation prospects?", "Travel timing indicators?"),
        ("विदेश यात्रा के योग?", "विदेश में बसने के योग?", "यात्रा कब होगी?"),
        ("Videsh yatra ke yog?", "Videsh mein basne ke yog?", "Yatra kab hogi?")),
    "general": (
        ("My career outlook?", "Marriage prospects?", "What supports wealth?"),
        ("करियर के संकेत?", "विवाह के योग?", "धन के योग?"),
        ("Mera career kaisa hoga?", "Shaadi ke yog?", "Dhan ke yog?")),
}
LANGUAGES = ("English", "Hindi", "Hinglish")
CLARIFY = (
    "Please choose one topic: career, marriage, wealth, health, education or foreign travel.",
    "एक विषय चुनें: करियर, विवाह, धन, स्वास्थ्य, शिक्षा या विदेश यात्रा।",
    "Ek topic chunein: career, shaadi, paisa, sehat, padhai ya videsh yatra.",
)
MISSING = (
    "This chart lacks the required indicators. Please regenerate it.",
    "ज़रूरी संकेत उपलब्ध नहीं हैं। कृपया कुंडली दोबारा बनाएँ।",
    "Zaroori chart data nahi mila. Kundli dobara banayein.",
)


def words(query):
    return set(re.findall(r"[a-z]+|[\u0900-\u0963\u0966-\u097f]+", query.casefold()))


def language(query):
    if re.search(r"[\u0900-\u0963]", query):
        return 1
    return 2 if words(query) & HINDI_LATIN else 0


def detect_question_type(query):
    tokens = words(query)
    topics = {key for key, terms in TERMS.items() if tokens.intersection(terms.split("|"))}
    # A study-abroad question is one education topic with travel indicators.
    if topics == {"education", "travel"}:
        return "foreign_education"
    return topics.pop() if len(topics) == 1 else "general"


def get_focus_houses(topic):
    if topic == "foreign_education":
        return sorted(set(HOUSES["education"] + HOUSES["travel"]))
    return list(HOUSES.get(topic, ()))


def conversation_context(query, history):
    """Resolve the topic locally and retain only two recent exchanges for the model."""
    topic_query = query
    needs_topic = detect_question_type(query) == "general"
    recent = []
    for message in reversed(history or []):
        if not isinstance(message, dict) or message.get("role") not in ("user", "assistant"):
            continue
        role = message["role"]
        content = message.get("content")
        if isinstance(content, list):  # Gradio 6 text blocks
            content = " ".join(block["text"] for block in content
                               if isinstance(block, dict) and isinstance(block.get("text"), str))
        if not isinstance(content, str) or not content.strip():
            continue
        text = content.strip()[:500 if role == "user" else 1000]
        if role == "assistant" and (text.startswith("⚠") or text in CLARIFY + MISSING):
            continue
        if len(recent) < 4:
            recent.append({"role": role, "content": text})
        if needs_topic and role == "user" and (detect_question_type(text) != "general" or lookup(text)):
            topic_query = text
            needs_topic = False
        if len(recent) == 4 and not needs_topic:
            break
    return topic_query, recent[::-1]


def suggestions(query, history=None):
    topic_query, _ = conversation_context(query, history)
    topic = detect_question_type(topic_query)
    return list(SUGGESTIONS[topic][language(query)])


def code(name):
    return PLANET_CODES.get(name.capitalize(), "?")


def india_date(jd):
    y, m, d, hour = swe.revjul(jd)
    return (datetime(y, m, d, tzinfo=ZoneInfo("UTC")) + timedelta(hours=hour)).astimezone(IST).date().isoformat()


def periods(chart, kp):
    if kp and chart.kp_data:
        state = chart.kp_data.dasha
        pairs = [(p.get("lord"), p.get("end_date_jd")) for p in (state.maha_dasha, state.antar_dasha)]
    elif not kp and chart.complete_dasha:
        state = chart.complete_dasha.current_state
        pairs = [(p.lord, p.end_jd) for p in (state.maha_dasha, state.antar_dasha)]
    else:
        return []
    today = datetime.now(IST).date().isoformat()
    dates = []
    for name, end in pairs:
        if not isinstance(end, (int, float)) or not 2000000 < end < 3000000:
            break
        if not isinstance(name, str) or code(name) == "?":
            break
        date = india_date(end)
        if date < today:
            break
        dates.append([code(name), date])
    return dates


def select_facts(chart, query, kp, lite, *, allow_general=False):
    topic = detect_question_type(query)
    focus = get_focus_houses(topic)
    if not focus and allow_general:
        focus = list(range(1, 13))
    if not focus:
        return {}
    facts = {"topic": topic, "focus": focus}
    rows = []
    if kp:
        if not chart.kp_data:
            return {}
        cusps = chart.kp_data.cusps
        facts["cusps"] = {n: code(cusps[n].sub_lord) for n in focus if n in cusps}
        if not facts["cusps"]:
            return {}
        for name, info in (chart.kp_data.planets or {}).items():
            if info.significators is None:
                return {}  # A legacy KP export without calculated significations.
            relevant = sorted(set(info.significators).intersection(focus))
            if relevant or code(name) in facts["cusps"].values():
                rows.append([code(name), code(info.star_lord), code(info.sub_lord), relevant])
    else:
        scores = chart.shadbala.total_shadbala if chart.shadbala else {}
        for name, planet in chart.planets.items():
            rules = [int(n) for n in re.findall(r"\d+", planet.rules_houses or "") if int(n) in focus]
            if code(name) == "?" or (not rules and planet.house not in focus):
                continue
            row = [code(name), SIGN_CODES.get(planet.sign_num, "?"), planet.house, rules]
            strength = scores.get(name.capitalize())
            if not lite and strength is not None:
                row.append(round(strength))
            rows.append(row)
    if not rows:
        return {}
    facts["rows"] = sorted(rows)
    timing = periods(chart, kp)
    if timing:
        facts["periods"] = timing
    return facts


def payload(chart, query, kp, lite):
    return json.dumps(select_facts(chart, query, kp, lite), separators=(",", ":"))


PLANETS = {
    "sun": ("surya", "सूर्य"), "moon": ("chandra", "चंद्र", "चन्द्र"),
    "mars": ("mangal", "मंगल"), "mercury": ("budh", "बुध"),
    "jupiter": ("guru", "गुरु", "बृहस्पति"), "venus": ("shukra", "शुक्र"),
    "saturn": ("shani", "शनि"), "rahu": ("rahu", "राहु"), "ketu": ("ketu", "केतु"),
}


def lookup(query):
    """Recognize narrow requests only. Avoid turning a reading into a bare fact."""
    text = query.casefold()
    tokens = words(query)
    if tokens.intersection({"why", "meaning", "means", "mean", "interpret", "effect", "affect",
                            "impact", "will", "matlab", "asar", "प्रभाव", "अर्थ", "मतलब", "असर"}):
        return None
    numbers = re.findall(r"(?<!\d)(\d{1,2})(?:st|nd|rd|th|वां|वें|वे|वाँ)?(?!\d)", text)
    if len(numbers) == 1 and 1 <= int(numbers[0]) <= 12 and tokens.intersection(
            {"house", "cusp", "bhav", "bhava", "भाव", "कसप", "घर"}):
        if re.search(r"sub[ -]?lord|सब[ -]?लॉर्ड|उपनक्षत्र", text):
            return "cusp", int(numbers[0])
        if tokens.intersection({"lord", "ruler", "swami", "स्वामी"}):
            return "ruler", int(numbers[0])
    names = [name for name, aliases in PLANETS.items() if name in tokens or tokens.intersection(aliases)]
    if len(names) != 1 or numbers:
        return None
    fields = {
        "house": {"house", "bhav", "bhava", "भाव", "घर"},
        "sign": {"sign", "rashi", "राशि"},
        "strength": {"shadbala", "षड्बल"},
        "nakshatra": {"nakshatra", "नक्षत्र"},
        "significators": {"signifies", "signify", "significators"},
    }
    if re.search(r"sub[ -]?lord|सब[ -]?लॉर्ड", text):
        return "sub", names[0]
    matches = [key for key, aliases in fields.items() if tokens.intersection(aliases)]
    return (matches[0], names[0]) if len(matches) == 1 else None


def exact_answer(chart, query, kp, request):
    field, key = request
    lang = language(query)
    value = None
    if field == "cusp" and kp and chart.kp_data:
        cusp = chart.kp_data.cusps.get(key)
        value = cusp.sub_lord if cusp else None
    elif field == "ruler" and not kp:
        value = next((p.name for p in chart.planets.values()
                      if str(key) in re.findall(r"\d+", p.rules_houses or "")), None)
    elif kp and chart.kp_data:
        planet = (chart.kp_data.planets or {}).get(key)
        if planet:
            value = {"house": planet.house, "sub": planet.sub_lord,
                     "significators": ", ".join(map(str, planet.significators or []))}.get(field)
    elif not kp:
        planet = chart.planets.get(key)
        if planet:
            value = {"house": planet.house, "sign": planet.sign,
                     "nakshatra": planet.nakshatra.nakshatra if planet.nakshatra else None,
                     "strength": chart.shadbala.total_shadbala.get(key.capitalize()) if chart.shadbala else None}.get(field)
    if value is None or value == "":
        return MISSING[lang]
    labels = {
        "cusp": ("cusp sub-lord", "कस्प सब-लॉर्ड"), "ruler": ("house ruler", "भाव स्वामी"),
        "house": ("house", "भाव"), "sign": ("sign", "राशि"), "strength": ("Shadbala (virupas)", "षड्बल (विरूप)"),
        "nakshatra": ("nakshatra", "नक्षत्र"), "sub": ("sub-lord", "सब-लॉर्ड"),
        "significators": ("signified houses", "सूचित भाव"),
    }
    label = labels[field][lang == 1]
    subject = str(key).capitalize()
    if lang == 1:
        subject = PLANETS[key][1] if key in PLANETS else subject
        if str(value).lower() in PLANETS:
            value = PLANETS[str(value).lower()][1]
    if isinstance(key, int):
        subject = ("House " if lang == 0 else "भाव " if lang == 1 else "Bhav ") + str(key)
    return f"{subject} · {label} — {value}."
