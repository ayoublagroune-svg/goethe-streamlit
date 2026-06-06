import csv
import hashlib
import html
import io
import json
import os
import random
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.pdfbase import pdfdoc
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

try:
    from openai import OpenAI
except ImportError:
    OpenAI = None


APP_TITLE = "Goethe-Zertifikat B2 Trainer"
QUESTIONS_PATH = Path(__file__).with_name("questions.json")
AI_ENABLED = False
AI_DEFAULT_MODEL = "gpt-4.1-mini"
AI_MAX_CALLS_PER_SESSION = 10
AI_INPUT_CHAR_LIMIT = 6000
AI_OUTPUT_TOKEN_LIMIT = 1600


def _md5_compat(*args, **kwargs):
    kwargs.pop("usedforsecurity", None)
    return hashlib.md5(*args, **kwargs)


pdfdoc.md5 = _md5_compat

MODULE_META = {
    "lesen": {
        "label": "Lesen",
        "short": "Lesen",
        "duration": 65 * 60,
        "expected": 30,
        "kind": "mcq",
        "parts": 5,
    },
    "hoeren": {
        "label": "Hören",
        "short": "Hören",
        "duration": 40 * 60,
        "expected": 30,
        "kind": "mcq",
        "parts": 4,
    },
    "schreiben": {
        "label": "Schreiben",
        "short": "Schreiben",
        "duration": 75 * 60,
        "expected": 2,
        "kind": "writing",
        "parts": 2,
    },
    "sprechen": {
        "label": "Sprechen",
        "short": "Sprechen",
        "duration": 15 * 60,
        "expected": 2,
        "kind": "speaking",
        "parts": 2,
    },
}

EXAM_ORDER = list(MODULE_META)


def env_bool(name, default=False):
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def get_secret(name, default=None):
    try:
        return st.secrets.get(name, default)
    except Exception:
        return default


def openai_api_key():
    return get_secret("OPENAI_API_KEY") or os.environ.get("OPENAI_API_KEY")


def ai_model():
    return get_secret("OPENAI_MODEL") or os.environ.get("OPENAI_MODEL", AI_DEFAULT_MODEL)


def ai_uses_reasoning_tokens():
    model = ai_model().lower()
    return model.startswith("gpt-5") or model.startswith("o")


def ai_is_enabled():
    return bool(st.session_state.get("ai_enabled", AI_ENABLED))


def ai_is_configured():
    return bool(openai_api_key())


def truncate_for_ai(text, limit=AI_INPUT_CHAR_LIMIT):
    text = (text or "").strip()
    if len(text) <= limit:
        return text
    return text[:limit] + "\n\n[Text gekürzt, um API-Kosten zu begrenzen.]"


def ai_cache_key(prompt, max_tokens):
    raw = f"{ai_model()}::{max_tokens}::{truncate_for_ai(prompt)}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def call_ai(prompt, max_tokens=AI_OUTPUT_TOKEN_LIMIT):
    if not ai_is_enabled():
        return "KI-Modus ist deaktiviert. Aktivieren Sie ihn in der Seitenleiste."
    if not ai_is_configured():
        return "Keine OpenAI-API-Key konfiguriert. Die App funktioniert weiter ohne KI."
    if OpenAI is None:
        return "OpenAI SDK fehlt. Bitte installieren Sie die Abhängigkeiten aus requirements.txt."

    cache_key = ai_cache_key(prompt, max_tokens)
    if cache_key in st.session_state.ai_cache:
        return st.session_state.ai_cache[cache_key]
    if st.session_state.ai_call_count >= AI_MAX_CALLS_PER_SESSION:
        return f"Limit erreicht: maximal {AI_MAX_CALLS_PER_SESSION} KI-Aufrufe pro Session."

    client = OpenAI(api_key=openai_api_key())
    try:
        request = {
            "model": ai_model(),
            "input": [{"role": "user", "content": truncate_for_ai(prompt)}],
            "max_output_tokens": max_tokens,
        }
        if ai_uses_reasoning_tokens():
            request["reasoning"] = {"effort": "minimal"}
        response = client.responses.create(**request)
    except Exception as exc:
        if "insufficient_quota" in str(exc):
            return "OpenAI-Quota unzureichend. Bitte Credits oder Billing im OpenAI-Konto aktivieren."
        return f"OpenAI-Fehler: {exc}"

    st.session_state.ai_call_count += 1
    if getattr(response, "status", None) == "incomplete":
        return "KI-Antwort unvollständig. Bitte erneut versuchen."
    output = response.output_text or "Keine KI-Antwort erhalten."
    st.session_state.ai_cache[cache_key] = output
    return output


def load_questions():
    with QUESTIONS_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def init_state():
    defaults = {
        "page": "home",
        "answers": {},
        "writing_answers": {},
        "speaking_notes": {},
        "speaking_transcripts": {},
        "active_modules": EXAM_ORDER.copy(),
        "module_index": 0,
        "module_started_at": None,
        "attempt_started_at": None,
        "attempt_question_ids": [],
        "writing_task_ids": [],
        "speaking_task_ids": [],
        "history": [],
        "result_saved": False,
        "error_counts": {},
        "errors_saved": False,
        "ai_outputs": {},
        "ai_cache": {},
        "ai_call_count": 0,
        "ai_enabled": env_bool("AI_ENABLED", AI_ENABLED),
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def set_page(page):
    st.session_state.page = page


def questions_by_module(questions, module):
    return [q for q in questions if q["module"] == module and q["type"] == "mcq"]


def tasks_by_module(questions, module):
    return [q for q in questions if q["module"] == module and q["type"] in {"writing", "speaking"}]


def interleave_by_part_and_theme(items):
    groups = defaultdict(list)
    for item in items:
        groups[(item.get("part"), item.get("theme"))].append(item)
    for group in groups.values():
        random.shuffle(group)
    keys = list(groups)
    random.shuffle(keys)
    ordered = []
    while keys:
        next_keys = []
        for key in keys:
            if groups[key]:
                ordered.append(groups[key].pop())
            if groups[key]:
                next_keys.append(key)
        keys = next_keys
    return ordered


def signature_for_question(question):
    raw = f"{question.get('module')}::{question.get('part')}::{question.get('theme')}::{question.get('question')}::{question.get('text')}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()


def select_attempt_question_ids(all_questions, modules):
    selected = []
    for module in modules:
        meta = MODULE_META[module]
        if meta["kind"] != "mcq":
            continue
        pool = questions_by_module(all_questions, module)
        by_part = defaultdict(list)
        for item in pool:
            by_part[item.get("part")].append(item)

        parts = sorted(part for part in by_part if part is not None)
        if not parts:
            continue

        base = meta["expected"] // len(parts)
        remainder = meta["expected"] % len(parts)
        selected_items = []
        for index, part in enumerate(parts):
            target = base + (1 if index < remainder else 0)
            candidates = random.sample(by_part[part], len(by_part[part]))
            part_items = []
            seen_signatures = set()
            for item in candidates:
                signature = signature_for_question(item)
                if signature in seen_signatures:
                    continue
                part_items.append(item)
                seen_signatures.add(signature)
                if len(part_items) >= target:
                    break
            if len(part_items) < target:
                selected_ids = {item["id"] for item in part_items}
                part_items.extend(item for item in candidates if item["id"] not in selected_ids)
            selected_items.extend(part_items[:target])

        selected.extend(item["id"] for item in selected_items)
    return selected


def select_task_ids(all_questions, module):
    tasks = tasks_by_module(all_questions, module)
    by_part = defaultdict(list)
    for task in tasks:
        by_part[task["part"]].append(task)
    selected = []
    for part in sorted(by_part):
        selected.append(random.choice(by_part[part])["id"])
    return selected


def current_attempt_questions(all_questions):
    ids = st.session_state.get("attempt_question_ids", [])
    if not ids:
        ids = select_attempt_question_ids(all_questions, st.session_state.active_modules)
        st.session_state.attempt_question_ids = ids
    by_id = {item["id"]: item for item in all_questions}
    return [by_id[item_id] for item_id in ids if item_id in by_id]


def current_tasks(all_questions, module):
    state_key = "writing_task_ids" if module == "schreiben" else "speaking_task_ids"
    ids = st.session_state.get(state_key, [])
    if not ids:
        ids = select_task_ids(all_questions, module)
        st.session_state[state_key] = ids
    by_id = {item["id"]: item for item in all_questions}
    return [by_id[item_id] for item_id in ids if item_id in by_id]


def reset_attempt(modules, all_questions):
    st.session_state.answers = {}
    st.session_state.writing_answers = {}
    st.session_state.speaking_notes = {}
    st.session_state.speaking_transcripts = {}
    st.session_state.active_modules = modules
    st.session_state.attempt_question_ids = select_attempt_question_ids(all_questions, modules)
    st.session_state.writing_task_ids = select_task_ids(all_questions, "schreiben") if "schreiben" in modules else []
    st.session_state.speaking_task_ids = select_task_ids(all_questions, "sprechen") if "sprechen" in modules else []
    st.session_state.module_index = 0
    st.session_state.module_started_at = time.time()
    st.session_state.attempt_started_at = datetime.now().isoformat(timespec="seconds")
    st.session_state.result_saved = False
    st.session_state.errors_saved = False
    set_page("test")


def format_seconds(seconds):
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


def estimate_result(percent):
    if percent >= 80:
        return "sehr gut"
    if percent >= 70:
        return "gut"
    if percent >= 60:
        return "bestanden"
    return "noch nicht bestanden"


def score_attempt(questions):
    scored = []
    for q in questions:
        user_answer = st.session_state.answers.get(q["id"])
        correct = user_answer == q["answer"]
        scored.append({**q, "user_answer": user_answer, "correct": correct})

    total = len(scored)
    correct_count = sum(item["correct"] for item in scored)
    percent = round(correct_count / total * 100, 1) if total else 0
    by_module = []
    for module, meta in MODULE_META.items():
        module_items = [item for item in scored if item["module"] == module]
        if not module_items:
            continue
        ok = sum(item["correct"] for item in module_items)
        pct = round(ok / len(module_items) * 100, 1)
        by_module.append(
            {
                "module": module,
                "Modul": meta["short"],
                "richtige Antworten": ok,
                "Items": len(module_items),
                "Score": pct,
                "Ergebnis": estimate_result(pct),
            }
        )
    weak_themes = Counter(item["theme"] for item in scored if not item["correct"])
    return {
        "items": scored,
        "total": total,
        "correct": correct_count,
        "incorrect": total - correct_count,
        "percent": percent,
        "result": estimate_result(percent),
        "by_module": by_module,
        "weak_themes": weak_themes,
    }


def build_report_payload(questions):
    score = score_attempt(questions)
    return {
        "date": datetime.now().isoformat(timespec="seconds"),
        "score": score["percent"],
        "ergebnis": score["result"],
        "richtige_antworten": score["correct"],
        "falsche_antworten": score["incorrect"],
        "details_module": score["by_module"],
        "themen_wiederholen": score["weak_themes"].most_common(),
        "antworten": [
            {
                "id": item["id"],
                "module": item["module"],
                "part": item["part"],
                "theme": item["theme"],
                "question": item["question"],
                "user_answer": item["user_answer"],
                "answer": item["answer"],
                "correct": item["correct"],
            }
            for item in score["items"]
        ],
        "schreiben": st.session_state.writing_answers,
        "sprechen": st.session_state.speaking_notes,
        "sprechen_transkripte": st.session_state.speaking_transcripts,
    }


def csv_bytes(payload):
    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=["id", "module", "part", "theme", "question", "user_answer", "answer", "correct"],
    )
    writer.writeheader()
    writer.writerows(payload["antworten"])
    return output.getvalue().encode("utf-8")


def pdf_bytes(payload):
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=36, leftMargin=36, topMargin=36, bottomMargin=36)
    styles = getSampleStyleSheet()
    story = [
        Paragraph(APP_TITLE, styles["Title"]),
        Paragraph(f"Datum: {payload['date']}", styles["Normal"]),
        Paragraph(f"Score: {payload['score']} % - Ergebnis: {payload['ergebnis']}", styles["Heading2"]),
        Paragraph("Dieser Score ist eine Trainingsschätzung und ersetzt keine offizielle Goethe-Bewertung.", styles["Italic"]),
        Spacer(1, 12),
        Paragraph("Module", styles["Heading2"]),
    ]
    rows = [["Modul", "Score", "Ergebnis"]]
    rows += [[row["Modul"], f"{row['Score']} %", row["Ergebnis"]] for row in payload["details_module"]]
    table = Table(rows, hAlign="LEFT")
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#dbeafe")),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                ("PADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story += [table, Spacer(1, 12), Paragraph("Korrektur", styles["Heading2"])]
    for item in payload["antworten"]:
        result = "Richtig" if item["correct"] else "Falsch"
        story.append(Paragraph(f"{item['id']} - {item['module']} - {result}", styles["Heading3"]))
        story.append(Paragraph(f"Aufgabe: {item['question']}", styles["Normal"]))
        story.append(Paragraph(f"Ihre Antwort: {item['user_answer'] or 'Keine'} | Lösung: {item['answer']}", styles["Normal"]))
        story.append(Spacer(1, 8))
    doc.build(story)
    return buffer.getvalue()


def render_header():
    st.markdown(
        """
        <style>
        .block-container {padding-top: 2rem; padding-bottom: 3rem;}
        div[data-testid="stMetric"] {
            background: white;
            border: 1px solid #e2e8f0;
            border-radius: 8px;
            padding: 14px 16px;
        }
        .badge {
            display: inline-block;
            padding: 0.25rem 0.6rem;
            border-radius: 999px;
            background: #dbeafe;
            color: #1d4ed8;
            font-weight: 700;
            font-size: 0.85rem;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def render_ai_controls():
    with st.sidebar:
        st.subheader("KI-Modus")
        st.session_state.ai_enabled = st.checkbox(
            "KI aktivieren",
            value=st.session_state.get("ai_enabled", AI_ENABLED),
            help="Standardmäßig aus. KI wird nur über explizite Buttons aufgerufen.",
        )
        if ai_is_enabled() and ai_is_configured():
            remaining = max(0, AI_MAX_CALLS_PER_SESSION - st.session_state.ai_call_count)
            st.caption(f"Modell: {ai_model()} - {remaining} Aufruf(e) übrig.")
        elif ai_is_enabled():
            st.caption("KI aktiv, aber kein API-Key konfiguriert.")
        else:
            st.caption("KI aus. Die lokale Aufgabenbank funktioniert ohne Kosten.")


def render_home(questions):
    st.title(APP_TITLE)
    st.markdown('<span class="badge">Goethe-Zertifikat B2</span>', unsafe_allow_html=True)
    st.write("Trainieren Sie mit originalen B2-Aufgaben für Lesen, Hören, Schreiben und Sprechen. Die App orientiert sich am Goethe-B2-Aufbau, ist aber kein offizielles Goethe-Angebot und kopiert keine offiziellen Themen.")
    st.caption("KI-Erklärungen liefern Bedeutung, Sprachregeln und Tipps auf Deutsch und Arabisch, wenn der KI-Modus aktiv ist.")

    counts = Counter(item["module"] for item in questions)
    cols = st.columns(4)
    for col, module in zip(cols, EXAM_ORDER):
        with col:
            st.metric(MODULE_META[module]["label"], counts[module], f"{MODULE_META[module]['parts']} Teil(e)")

    st.divider()
    c1, c2 = st.columns(2)
    with c1:
        if st.button("Komplette Prüfung starten", type="primary", use_container_width=True):
            reset_attempt(EXAM_ORDER.copy(), questions)
            st.rerun()
        if st.button("Meine Ergebnisse", use_container_width=True):
            set_page("results")
            st.rerun()
    with c2:
        if st.button("Nach Modul trainieren", use_container_width=True):
            set_page("training")
            st.rerun()
        if st.button("Prüfungsformat", use_container_width=True):
            set_page("about")
            st.rerun()


def render_training(questions):
    st.title("Nach Modul trainieren")
    labels = {meta["label"]: key for key, meta in MODULE_META.items()}
    choice = st.selectbox("Modul", list(labels))
    if st.button("Training starten", type="primary"):
        reset_attempt([labels[choice]], questions)
        st.rerun()
    if st.button("Zurück"):
        set_page("home")
        st.rerun()


def render_timer(module_key):
    meta = MODULE_META[module_key]
    if st.session_state.module_started_at is None:
        st.session_state.module_started_at = time.time()
    elapsed = time.time() - st.session_state.module_started_at
    remaining = meta["duration"] - elapsed
    progress = min(1.0, max(0.0, elapsed / meta["duration"]))
    c1, c2 = st.columns([1, 3])
    with c1:
        st.metric("Restzeit", format_seconds(remaining))
    with c2:
        st.progress(progress, text=f"{meta['label']} - {round(progress * 100)} % der Zeit")
    return remaining <= 0


def advance_module():
    if st.session_state.module_index + 1 >= len(st.session_state.active_modules):
        set_page("correction")
        return
    st.session_state.module_index += 1
    st.session_state.module_started_at = time.time()


def render_audio(question):
    text = html.escape(json.dumps(question["text"], ensure_ascii=False), quote=True)
    element_id = f"audio_{question['id']}"
    components.html(
        f"""
        <div id="{element_id}" style="display:flex;gap:10px;align-items:center;margin:8px 0 14px 0;">
          <button type="button" style="background:#2563eb;color:white;border:0;border-radius:6px;padding:10px 14px;font-weight:700;cursor:pointer;"
            onclick="window.speechSynthesis.cancel(); const u = new SpeechSynthesisUtterance({text}); u.lang='de-DE'; u.rate=0.9; window.speechSynthesis.speak(u);">
            Audio hören
          </button>
          <button type="button" style="background:#e2e8f0;color:#0f172a;border:0;border-radius:6px;padding:10px 14px;font-weight:700;cursor:pointer;"
            onclick="window.speechSynthesis.cancel();">Stop</button>
          <span style="color:#475569;font-size:14px;">Browser-Sprachausgabe für Training.</span>
        </div>
        """,
        height=62,
    )


def render_mcq_module(module_key, questions, expired):
    module_questions = questions_by_module(questions, module_key)
    for index, q in enumerate(module_questions, start=1):
        with st.container(border=True):
            st.subheader(f"Aufgabe {index}")
            st.caption(f"Teil {q['part']} | Thema: {q['theme'].replace('_', ' ')}")
            st.write(q["instruction"])
            if module_key == "hoeren":
                render_audio(q)
                st.caption("Die Transkription sehen Sie erst in der Korrektur.")
            else:
                st.write(q["text"])
            st.write(q["question"])
            options = [f"{key}. {value}" for key, value in q["choices"].items()]
            current = st.session_state.answers.get(q["id"])
            index_value = list(q["choices"]).index(current) if current in q["choices"] else None
            selected = st.radio(
                "Ihre Antwort",
                options,
                index=index_value,
                key=f"answer_{q['id']}",
                disabled=expired,
            )
            if selected and not expired:
                st.session_state.answers[q["id"]] = selected.split(".", 1)[0]


def answer_explanation_prompt(item):
    choices = "\n".join(f"{key}. {value}" for key, value in item["choices"].items())
    user_answer = item.get("user_answer") or "Keine Antwort"
    return f"""
Du bist Sprachcoach für Goethe-Zertifikat B2.
Erkläre diese Aufgabe zweisprachig: zuerst Deutsch, danach Arabisch in klassischem Arabisch.
Schreibe klar, prüfungsnah und nicht zu lang.

Modul: {item['module']}
Teil: {item['part']}
Thema: {item['theme']}

Text oder Transkription:
{item['text']}

Frage:
{item['question']}

Antwortoptionen:
{choices}

Antwort des Kandidaten: {user_answer}
Richtige Antwort: {item['answer']} - {item['choices'][item['answer']]}

Gib:
1. Bedeutung der richtigen Antwort: Was sagt sie in einfachen Worten?
2. Warum ist sie richtig?
3. Warum passen die anderen Optionen nicht?
4. Sprachregel oder Prüfungsstrategie, die man hier lernen soll.
5. Zwei bis drei konkrete Tipps für ähnliche Goethe-B2-Aufgaben.

Nutze Überschriften:
Deutsch
العربية
Maximal 450 Wörter.
"""


def writing_feedback_prompt(task, answer):
    return f"""
Du bist Prüfer und Sprachcoach für Goethe-Zertifikat B2 Schreiben.
Antworte zweisprachig: zuerst Deutsch, danach Arabisch in klassischem Arabisch.
Bewerte nicht offiziell, sondern gib präzises Training-Feedback.

Aufgabe:
{task['prompt']}

Antwort:
{answer}

Gib:
1. geschätztes Niveau und kurze Begründung,
2. Inhalt: Aufgabenbezug, Vollständigkeit und Wirkung,
3. Kohärenz: Aufbau, Absätze, Konnektoren, roter Faden,
4. Wortschatz: Register, Variation, treffende B2-Ausdrücke,
5. Strukturen: Satzbau, Nebensätze, Nominalisierungen, Redemittel,
6. Korrektheit: Grammatik, Kasus, Verbformen, Zeichensetzung,
7. wichtigste Fehler mit Korrekturen,
8. verbesserte B2-Version,
9. drei konkrete Tipps für die nächste Produktion.
Nutze klare Überschriften: Deutsch / العربية. Maximal 650 Wörter.
"""


def speaking_feedback_prompt(task, transcript, notes):
    return f"""
Du bist Prüfer und Sprachcoach für Goethe-Zertifikat B2 Sprechen.
Antworte zweisprachig: zuerst Deutsch, danach Arabisch in klassischem Arabisch.
Bewerte nicht offiziell, sondern gib präzises Training-Feedback.
Wenn die Transkription offensichtlich unvollständig oder durch Browser-Spracherkennung fehlerhaft ist,
sag das ausdrücklich und bewerte vorsichtig.

Aufgabe:
{task['prompt']}

Notizen des Kandidaten:
{notes}

Transkription oder Mitschrift:
{transcript}

Gib:
1. geschätztes Niveau und kurze Begründung,
2. Inhalt und Aufgabenbezug,
3. Aufbau: Einleitung, Argumente, Beispiele, Schluss oder Interaktion,
4. Wortschatz und Redemittel für Vortrag/Diskussion,
5. Strukturen und Korrektheit,
6. Flüssigkeit anhand der Transkription nur vorsichtig einschätzen,
7. konkrete Korrekturen und bessere Formulierungen,
8. drei Tipps für die nächste mündliche Produktion.
Nutze klare Überschriften: Deutsch / العربية. Maximal 650 Wörter.
"""


def writing_rubric_text():
    return """
**Bewertungsschwerpunkte (Training, nicht offiziell)**

- **Inhalt:** Sind alle Punkte der Aufgabe beantwortet? Ist die Absicht klar?
- **Kohärenz:** Gibt es Einleitung, geordnete Argumente, passende Übergänge und Schluss?
- **Wortschatz:** Ist der Ausdruck präzise, abwechslungsreich und dem Register angemessen?
- **Strukturen:** Werden B2-Strukturen wie Nebensätze, Infinitivgruppen, Passiv oder Konnektoren sinnvoll genutzt?
- **Korrektheit:** Sind Grammatik, Wortstellung, Kasus, Verbformen und Zeichensetzung zuverlässig?

**معايير التدريب وليست تقييما رسميا**

- **المضمون:** هل تمت الإجابة عن كل نقاط المهمة بوضوح؟
- **الترابط:** هل يوجد تنظيم منطقي وروابط مناسبة وخاتمة؟
- **المفردات:** هل التعبير دقيق ومتنوع ومناسب للسياق الرسمي أو شبه الرسمي؟
- **التراكيب:** هل تُستعمل تراكيب مستوى B2 مثل الجمل التابعة والروابط والبناء للمجهول عند الحاجة؟
- **الصحة اللغوية:** هل القواعد وترتيب الكلمات والتصريف وعلامات الترقيم سليمة؟
"""


def speaking_rubric_text():
    return """
**Bewertungsschwerpunkte (Training, nicht offiziell)**

- **Inhalt und Aufgabe:** Thema treffen, Beispiele geben, Position begründen.
- **Aufbau:** Vortrag klar gliedern; in der Diskussion auf Beiträge reagieren.
- **Wortschatz und Redemittel:** differenziert zustimmen, widersprechen, nachfragen, zusammenfassen.
- **Strukturen und Korrektheit:** verständliche Satzverbindungen, möglichst sichere Formen.
- **Aussprache und Flüssigkeit:** natürliches Tempo, klare Betonung, Reparaturen ohne lange Pausen.

**معايير التدريب وليست تقييما رسميا**

- **المضمون:** معالجة الموضوع مع أمثلة وموقف واضح.
- **البناء:** تنظيم العرض والتفاعل مع كلام الشريك في المناقشة.
- **المفردات والعبارات:** الموافقة والاعتراض وطلب التوضيح والتلخيص بصيغ متنوعة.
- **التراكيب والصحة:** ربط الجمل واستعمال قواعد سليمة قدر الإمكان.
- **النطق والطلاقة:** سرعة طبيعية ونبر واضح وقدرة على تصحيح الكلام دون توقف طويل.
"""


def render_speaking_recorder(task, target_seconds):
    element_id = f"speaking_recorder_{task['id']}"
    target_label = f"{target_seconds // 60}:{target_seconds % 60:02d}"
    components.html(
        f"""
        <div id="{element_id}" style="font-family: system-ui, -apple-system, Segoe UI, sans-serif; border:1px solid #dbe3ef; border-radius:8px; padding:14px; background:#f8fafc;">
          <div style="display:flex; gap:10px; align-items:center; flex-wrap:wrap; margin-bottom:10px;">
            <button type="button" data-start style="background:#0f766e;color:white;border:0;border-radius:6px;padding:9px 12px;font-weight:700;cursor:pointer;">Aufnahme starten</button>
            <button type="button" data-stop disabled style="background:#e2e8f0;color:#0f172a;border:0;border-radius:6px;padding:9px 12px;font-weight:700;cursor:pointer;">Stoppen</button>
            <button type="button" data-transcript style="background:#2563eb;color:white;border:0;border-radius:6px;padding:9px 12px;font-weight:700;cursor:pointer;">Live-Transkription starten</button>
            <button type="button" data-copy style="background:#e2e8f0;color:#0f172a;border:0;border-radius:6px;padding:9px 12px;font-weight:700;cursor:pointer;">Transkript kopieren</button>
            <strong data-timer style="font-size:18px;color:#0f172a;">00:00</strong>
            <span style="color:#64748b;">Zielzeit: {target_label}</span>
          </div>
          <div data-status style="color:#475569; margin-bottom:10px;">Mikrofonaufnahme bleibt lokal im Browser. Transkription nutzt, falls verfügbar, die Spracherkennung des Browsers.</div>
          <audio data-audio controls style="width:100%; display:none; margin:8px 0;"></audio>
          <textarea data-output placeholder="Live-Transkription erscheint hier. Danach kopieren und unten in das Feld einfügen, wenn Sie KI-Feedback möchten." style="width:100%; min-height:130px; box-sizing:border-box; border:1px solid #cbd5e1; border-radius:6px; padding:10px; font-size:14px;"></textarea>
        </div>
        <script>
        (() => {{
          const root = document.getElementById("{element_id}");
          const startBtn = root.querySelector("[data-start]");
          const stopBtn = root.querySelector("[data-stop]");
          const transcriptBtn = root.querySelector("[data-transcript]");
          const copyBtn = root.querySelector("[data-copy]");
          const timer = root.querySelector("[data-timer]");
          const status = root.querySelector("[data-status]");
          const audio = root.querySelector("[data-audio]");
          const output = root.querySelector("[data-output]");
          let stream = null;
          let recorder = null;
          let chunks = [];
          let startTime = null;
          let timerHandle = null;
          let recognition = null;
          let recognizing = false;
          const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

          function setStatus(text) {{
            status.textContent = text;
          }}

          function updateTimer() {{
            if (!startTime) return;
            const elapsed = Math.floor((Date.now() - startTime) / 1000);
            const minutes = String(Math.floor(elapsed / 60)).padStart(2, "0");
            const seconds = String(elapsed % 60).padStart(2, "0");
            timer.textContent = `${{minutes}}:${{seconds}}`;
          }}

          function stopRecognition() {{
            if (recognition && recognizing) {{
              try {{ recognition.stop(); }} catch (err) {{}}
            }}
            recognizing = false;
            transcriptBtn.textContent = "Live-Transkription starten";
          }}

          startBtn.addEventListener("click", async () => {{
            try {{
              stream = await navigator.mediaDevices.getUserMedia({{ audio: true }});
              chunks = [];
              recorder = new MediaRecorder(stream);
              recorder.ondataavailable = event => {{
                if (event.data && event.data.size > 0) chunks.push(event.data);
              }};
              recorder.onstop = () => {{
                const blob = new Blob(chunks, {{ type: recorder.mimeType || "audio/webm" }});
                audio.src = URL.createObjectURL(blob);
                audio.style.display = "block";
                stream.getTracks().forEach(track => track.stop());
                clearInterval(timerHandle);
                stopRecognition();
                startBtn.disabled = false;
                stopBtn.disabled = true;
                setStatus("Aufnahme beendet. Sie können die Aufnahme abspielen und das Transkript unten kopieren.");
              }};
              recorder.start();
              startTime = Date.now();
              updateTimer();
              timerHandle = setInterval(updateTimer, 500);
              startBtn.disabled = true;
              stopBtn.disabled = false;
              setStatus("Aufnahme läuft. Sprechen Sie frei, nicht ablesen.");
            }} catch (err) {{
              setStatus("Mikrofon nicht verfügbar oder Berechtigung abgelehnt.");
            }}
          }});

          stopBtn.addEventListener("click", () => {{
            if (recorder && recorder.state !== "inactive") recorder.stop();
          }});

          transcriptBtn.addEventListener("click", () => {{
            if (!SpeechRecognition) {{
              setStatus("Live-Transkription wird von diesem Browser nicht unterstützt. Audioaufnahme funktioniert trotzdem.");
              return;
            }}
            if (recognizing) {{
              stopRecognition();
              setStatus("Live-Transkription gestoppt.");
              return;
            }}
            recognition = new SpeechRecognition();
            recognition.lang = "de-DE";
            recognition.continuous = true;
            recognition.interimResults = true;
            let finalText = output.value || "";
            recognition.onresult = event => {{
              let interim = "";
              for (let i = event.resultIndex; i < event.results.length; i++) {{
                const text = event.results[i][0].transcript;
                if (event.results[i].isFinal) {{
                  finalText += text + " ";
                }} else {{
                  interim += text;
                }}
              }}
              output.value = finalText + (interim ? "\\n[" + interim + "]" : "");
            }};
            recognition.onerror = () => setStatus("Transkription gestoppt oder vom Browser blockiert.");
            recognition.onend = () => {{
              recognizing = false;
              transcriptBtn.textContent = "Live-Transkription starten";
            }};
            recognition.start();
            recognizing = true;
            transcriptBtn.textContent = "Live-Transkription stoppen";
            setStatus("Live-Transkription läuft. Sie ist nur eine Browser-Hilfe und kann Fehler enthalten.");
          }});

          copyBtn.addEventListener("click", async () => {{
            try {{
              await navigator.clipboard.writeText(output.value);
              setStatus("Transkript kopiert. Fügen Sie es unten in das Transkript-Feld ein, wenn Sie KI-Feedback möchten.");
            }} catch (err) {{
              output.select();
              document.execCommand("copy");
              setStatus("Transkript markiert/kopiert. Falls nötig, manuell kopieren.");
            }}
          }});
        }})();
        </script>
        """,
        height=360,
    )


def render_writing_module(tasks, expired):
    st.info("Goethe B2 Schreiben: Teil 1 Forumsbeitrag mit Meinung und Begründung, Teil 2 formelle Nachricht im beruflichen Kontext.")
    with st.expander("Bewertungskriterien / معايير التقييم", expanded=True):
        st.markdown(writing_rubric_text())
    for task in tasks:
        with st.container(border=True):
            st.subheader(f"Aufgabe {task['part']}: {task['title']}")
            st.write(task["prompt"])
            st.caption(task["expected"])
            value = st.text_area(
                "Ihre Antwort",
                value=st.session_state.writing_answers.get(task["id"], ""),
                key=f"writing_{task['id']}",
                height=190,
                disabled=expired,
            )
            if not expired:
                st.session_state.writing_answers[task["id"]] = value
            st.metric("Wörter", len(value.split()))
            ai_key = f"writing_feedback_{task['id']}"
            if st.button("Mit KI korrigieren", key=f"ai_{task['id']}", disabled=not value.strip()):
                with st.spinner("KI-Korrektur läuft..."):
                    st.session_state.ai_outputs[ai_key] = call_ai(writing_feedback_prompt(task, value))
            if ai_key in st.session_state.ai_outputs:
                st.markdown(st.session_state.ai_outputs[ai_key])


def render_speaking_module(tasks, expired):
    st.info("Goethe B2 Sprechen: Vortrag mit Vorbereitung und Nachfragen, danach Diskussion mit Argumentenaustausch.")
    with st.expander("Vorbereitung, Kriterien und Tipps / التحضير والمعايير والنصائح", expanded=True):
        st.markdown(speaking_rubric_text())
        st.write("Tipp: Schreiben Sie keine ganzen Sätze zum Ablesen. Notieren Sie Stichwörter, Beispiele und Redemittel für Rückfragen.")
        st.write("نصيحة: لا تكتب نصا كاملا للقراءة. دوّن كلمات مفتاحية وأمثلة وعبارات للرد على الأسئلة.")
    for task in tasks:
        with st.container(border=True):
            st.subheader(f"Teil {task['part']}: {task['title']}")
            st.write(task["prompt"])
            st.caption(task.get("expected", ""))
            target_seconds = 240 if task["part"] == 1 else 300
            render_speaking_recorder(task, target_seconds)
            notes = st.text_area(
                "Notizen zur Vorbereitung",
                value=st.session_state.speaking_notes.get(task["id"], ""),
                key=f"speaking_{task['id']}",
                height=150,
                disabled=expired,
            )
            if not expired:
                st.session_state.speaking_notes[task["id"]] = notes
            transcript = st.text_area(
                "Transkription / Mitschrift für optionales KI-Feedback",
                value=st.session_state.speaking_transcripts.get(task["id"], ""),
                key=f"speaking_transcript_{task['id']}",
                height=150,
                disabled=expired,
                help="Die Browser-Transkription oben kopieren und hier einfügen. Ohne KI bleibt alles lokal.",
            )
            if not expired:
                st.session_state.speaking_transcripts[task["id"]] = transcript
            ai_key = f"speaking_feedback_{task['id']}"
            if st.button("Mündliche Produktion mit KI auswerten", key=f"ai_speaking_{task['id']}", disabled=not transcript.strip()):
                with st.spinner("KI-Feedback läuft..."):
                    st.session_state.ai_outputs[ai_key] = call_ai(speaking_feedback_prompt(task, transcript, notes))
            if ai_key in st.session_state.ai_outputs:
                st.markdown(st.session_state.ai_outputs[ai_key])


def render_test(all_questions):
    module_key = st.session_state.active_modules[st.session_state.module_index]
    meta = MODULE_META[module_key]
    st.title(meta["label"])
    st.caption(f"Modul {st.session_state.module_index + 1} / {len(st.session_state.active_modules)}")
    expired = render_timer(module_key)
    if expired:
        st.warning("Zeit abgelaufen: Antworten sind gesperrt.")

    if meta["kind"] == "mcq":
        render_mcq_module(module_key, current_attempt_questions(all_questions), expired)
    elif meta["kind"] == "writing":
        render_writing_module(current_tasks(all_questions, "schreiben"), expired)
    else:
        render_speaking_module(current_tasks(all_questions, "sprechen"), expired)

    st.divider()
    c1, c2 = st.columns(2)
    with c1:
        if st.button("Startseite"):
            set_page("home")
            st.rerun()
    with c2:
        label = "Beenden und korrigieren" if st.session_state.module_index + 1 >= len(st.session_state.active_modules) else "Nächstes Modul"
        if st.button(label, type="primary", use_container_width=True):
            advance_module()
            st.rerun()


def render_dashboard(score):
    c1, c2, c3, c4 = st.columns(4)
    with c1:
        st.metric("Score", f"{score['percent']} %")
    with c2:
        st.metric("Ergebnis", score["result"])
    with c3:
        st.metric("Richtig", score["correct"])
    with c4:
        st.metric("Falsch", score["incorrect"])

    st.caption("Goethe B2 ist modular. In der echten Prüfung wird jedes Modul separat bewertet; diese App ist ein Training.")
    df = pd.DataFrame(score["by_module"])
    if not df.empty:
        col1, col2 = st.columns(2)
        with col1:
            radar = go.Figure(data=go.Scatterpolar(r=df["Score"], theta=df["Modul"], fill="toself", name="Score"))
            radar.update_layout(polar=dict(radialaxis=dict(visible=True, range=[0, 100])), showlegend=False)
            st.plotly_chart(radar, use_container_width=True)
        with col2:
            st.plotly_chart(px.bar(df, x="Modul", y="Score", color="Ergebnis", range_y=[0, 100]), use_container_width=True)
    if score["weak_themes"]:
        theme_df = pd.DataFrame(score["weak_themes"].most_common(), columns=["Thema", "Fehler"])
        st.plotly_chart(px.bar(theme_df, x="Thema", y="Fehler", title="Fehler nach Thema"), use_container_width=True)


def save_history_once(payload):
    if st.session_state.result_saved:
        return
    st.session_state.history.append({"date": payload["date"], "score": payload["score"], "ergebnis": payload["ergebnis"], "details": payload["details_module"]})
    st.session_state.result_saved = True


def save_error_counts_once(score):
    if st.session_state.errors_saved:
        return
    counts = Counter(st.session_state.error_counts)
    counts.update(item["theme"] for item in score["items"] if not item["correct"])
    st.session_state.error_counts = dict(counts)
    st.session_state.errors_saved = True


def render_correction(questions):
    st.title("Korrektur")
    score = score_attempt(questions)
    payload = build_report_payload(questions)
    save_history_once(payload)
    save_error_counts_once(score)
    render_dashboard(score)

    if score["weak_themes"]:
        st.subheader("Wiederholen")
        for index, (theme, count) in enumerate(score["weak_themes"].most_common(6), start=1):
            st.write(f"{index}. {theme.replace('_', ' ')} ({count} Fehler)")

    st.subheader("Details")
    for index, item in enumerate(score["items"], start=1):
        status = "Richtig" if item["correct"] else "Falsch"
        with st.expander(f"Aufgabe {index} - {status} - {item['theme'].replace('_', ' ')}", expanded=not item["correct"]):
            if item["module"] == "hoeren":
                st.write(f"**Transkription:** {item['text']}")
            else:
                st.write(f"**Text:** {item['text']}")
            st.write(f"**Frage:** {item['question']}")
            for key, value in item["choices"].items():
                st.write(f"{key}. {value}")
            st.write(f"**Ihre Antwort:** {item['user_answer'] or 'Keine Antwort'}")
            st.write(f"**Lösung:** {item['answer']} - {item['choices'][item['answer']]}")
            st.caption("Für eine ausführliche Erklärung nutzen Sie den KI-Modus.")
            ai_key = f"answer_explanation_{item['id']}"
            if st.button("KI-Erklärung: Bedeutung, Regel und Tipps", key=f"ai_explain_{item['id']}"):
                with st.spinner("KI-Erklärung wird erzeugt..."):
                    st.session_state.ai_outputs[ai_key] = call_ai(answer_explanation_prompt(item), max_tokens=1200)
            if ai_key in st.session_state.ai_outputs:
                st.markdown(st.session_state.ai_outputs[ai_key])

    st.subheader("Export")
    c1, c2, c3 = st.columns(3)
    with c1:
        st.download_button("PDF", pdf_bytes(payload), "goethe_b2_report.pdf", "application/pdf", use_container_width=True)
    with c2:
        st.download_button("CSV", csv_bytes(payload), "goethe_b2_report.csv", "text/csv", use_container_width=True)
    with c3:
        st.download_button("JSON", json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"), "goethe_b2_report.json", "application/json", use_container_width=True)

    if st.button("Zurück zur Startseite"):
        set_page("home")
        st.rerun()


def render_results():
    st.title("Meine Ergebnisse")
    if not st.session_state.history:
        st.info("Noch keine abgeschlossene Prüfung.")
    else:
        df = pd.DataFrame(st.session_state.history)
        st.dataframe(df[["date", "score", "ergebnis"]], use_container_width=True)
        st.plotly_chart(px.line(df, x="date", y="score", markers=True, title="Fortschritt"), use_container_width=True)
    if st.button("Zurück"):
        set_page("home")
        st.rerun()


def render_about():
    st.title("Prüfungsformat Goethe B2")
    st.write("Diese App orientiert sich am öffentlich bekannten Aufbau des Goethe-Zertifikats B2, verwendet aber ausschließlich eigene Trainingsaufgaben.")
    st.write("- Lesen: 5 Teile, 65 Minuten, ungefähr 30 Items")
    st.write("- Hören: 4 Teile, 40 Minuten, ungefähr 30 Items")
    st.write("- Schreiben: 2 Aufgaben, 75 Minuten")
    st.write("- Sprechen: 2 Aufgaben, circa 15 Minuten plus Vorbereitung")
    st.write("- KI-Modus: optionale Erklärungen zu Bedeutung, Sprachregel und Tipps auf Deutsch und Arabisch")
    st.caption("Keine offizielle Goethe-Prüfung, kein offizielles Goethe-Material und keine Garantie für echte Prüfungsthemen. Offizielle Muster und Übungsmaterialien finden Sie beim Goethe-Institut.")
    if st.button("Zurück"):
        set_page("home")
        st.rerun()


def main():
    st.set_page_config(page_title=APP_TITLE, page_icon="B2", layout="wide")
    init_state()
    render_header()
    render_ai_controls()
    questions = load_questions()

    page = st.session_state.page
    if page == "home":
        render_home(questions)
    elif page == "training":
        render_training(questions)
    elif page == "test":
        render_test(questions)
    elif page == "correction":
        render_correction(current_attempt_questions(questions))
    elif page == "results":
        render_results()
    elif page == "about":
        render_about()


if __name__ == "__main__":
    main()
