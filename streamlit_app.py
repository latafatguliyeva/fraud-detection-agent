"""
PaySim fraud desk: unusual-activity analysis of the PaySim ledger (course project, shown on the Project tab).

Local Streamlit app. It is not a Dataiku webapp and it is not a BirBank tool.
Chat with built-in questions → a short answer → a report (KPIs, charts, table).

    .venv/bin/streamlit run streamlit_app.py
"""

import hashlib
import hmac
import inspect
import json
import time
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

ROOT = Path(__file__).resolve().parent
import sys
sys.path.insert(0, str(ROOT / "lib" / "python"))

from paysim_analyst import __version__  # noqa: E402
from paysim_analyst.course import COURSE, DATASET_URL, MEMBERS, TEAM, TERM, UNIVERSITY  # noqa: E402
from paysim_analyst.llm import status_line  # noqa: E402
from paysim_analyst.insights import findings as sample_findings, sample_insights  # noqa: E402
from paysim_analyst.questions import START_CHIPS  # noqa: E402
from paysim_analyst.rules import ENGINE_ROUTES, DRAIN_LEFT_MAX, DRAIN_TYPES, OUT_TYPES, BURST_MIN, PUBLISHED_ROWS, RULES, RULE_BY_ID, TRANSFER_DAY_MIN, TYPES  # noqa: E402
from paysim_analyst.metrics import confusion, engine_scores  # noqa: E402
from paysim_analyst.turn import run_turn  # noqa: E402

BURGUNDY = "#A84858"
TEAL = "#306070"
ACCENT = BURGUNDY
HOT = BURGUNDY
INK = TEAL
SOFT = "#8FB3BF"   # light teal for "all rows" next to burgundy; checked for colour-blind separation
MUTED = "#6d5c63"
LOGO = ROOT / "assets" / "ada-logo.png"
BOT = ROOT / "assets" / "bot.png"
BRAND_MARK = (
    '<svg viewBox="0 0 48 48" width="44" height="44" aria-hidden="true">'
    '<path d="M24 3 L42 10 V23 C42 34 34.5 41.5 24 45 C13.5 41.5 6 34 6 23 V10 Z" fill="#A84858"/>'
    '<path d="M24 7.5 L38 13 V23 C38 31.6 32.3 37.6 24 40.6 C15.7 37.6 10 31.6 10 23 V13 Z" fill="#8d3a4a"/>'
    '<polyline points="11,25 17.5,25 20.5,18 24.5,31 28,21 30.5,25 37,25" fill="none" stroke="#fff" '
    'stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/></svg>'
)

WELCOME = (
    "Hi. I am the **fraud analyst** for the **PaySim** ledger: 6.3 million synthetic mobile-money transactions.\n\n"
    "Tell me what you want from this ledger in your own words. "
    "Ask for any figure (for example *the average TRANSFER amount* or *how many rows cleaning removed*) "
    "and I answer with the exact number, then open a report in this thread: the size, the types, "
    "unusually large amounts, frequent transfers, how PySpark cleaned the file, or a random sample of rows.\n\n"
    "A matching row is **potentially unusual**, not confirmed fraud. "
    "This desk runs on your computer. Nothing is uploaded."
)

EVIDENCE = [
    ("src/spark_analysis.py", "Spark", "python"),
    ("src/profile_local.py", "Local preview", "python"),
    ("streamlit_app.py", "This desk", "python"),
    ("lib/python/paysim_analyst/questions.py", "Reports", "python"),
    ("lib/python/paysim_analyst/answers.py", "Answers", "python"),
    ("lib/python/paysim_analyst/rules.py", "Rules", "python"),
    ("lib/python/paysim_analyst/graph.py", "Graph", "python"),
    ("lib/python/paysim_analyst/orchestrator.py", "Orchestrator", "python"),
    ("lib/python/paysim_analyst/extractor.py", "Extractor", "python"),
    ("lib/python/paysim_analyst/responder.py", "Responder", "python"),
    ("lib/python/paysim_analyst/turn.py", "Turn", "python"),
    ("lib/python/paysim_analyst/sampling.py", "Sampling", "python"),
    ("src/mapreduce_analysis.py", "MapReduce", "python"),
    ("src/mapreduce/mr_flag.py", "MapReduce · flag job", "python"),
    ("run_analysis.sh", "Run Spark", "bash"),
    ("run_desk.sh", "Open desk", "bash"),
]

STORE = ROOT / "data" / "chats" / "store.json"
RESULTS = ROOT / "data" / "output" / "results.json"
MR_RESULTS = ROOT / "data" / "output" / "mapreduce_results.json"

st.set_page_config(page_title="PaySim · Fraud desk",
                   page_icon=str(BOT) if BOT.exists() else ":material/smart_toy:",
                   layout="wide", initial_sidebar_state="expanded")


def agent_avatar():
    try:
        from PIL import Image
        mark = Image.open(BOT).convert("RGBA")
        mark.thumbnail((192, 192))
        return mark
    except Exception:
        return ":material/smart_toy:"


AVATAR = agent_avatar()


def _has(fn, name):
    try:
        return name in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


_BTN = inspect.signature(st.button).parameters
_DL = inspect.signature(st.download_button).parameters


def ui_button(label, key, *, primary=False, stretch=False, on_click=None, args=None):
    kw = {"key": key, "on_click": on_click, "args": args, "type": "primary" if primary else "secondary"}
    if stretch:
        if "width" in _BTN:
            kw["width"] = "stretch"
        else:
            kw["use_container_width"] = True
    return st.button(label, **kw)


def ui_download(label, data, file_name, key, *, primary=False):
    kw = {"data": data, "file_name": file_name, "mime": "text/csv" if file_name.endswith(".csv") else "application/json",
          "key": key, "type": "primary" if primary else "secondary"}
    if "width" in _DL:
        kw["width"] = "stretch"
    else:
        kw["use_container_width"] = True
    return st.download_button(label, **kw)


st.markdown("""
<style>
  @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
  :root {
    --ink: #1e2430; --ink-2: #3d3140; --muted: #6d5c63; --faint: #a08b92;
    --line: #eadfe2; --line-2: #e0cfd4; --bg: #f6f1ee; --panel: #ffffff; --subtle: #fff8f6;
    --accent: #A84858; --accent-2: #306070; --accent-soft: #f8e6ea; --teal-soft: #e5f1f4;
    --ok: #15803d; --ok-soft: #ecfdf3; --warn: #b45309; --warn-soft: #fffbeb; --bad: #b91c1c; --bad-soft: #fef2f2;
  }
  html, body, .stApp, [data-testid="stSidebar"], button, input, textarea {
      font-family: 'Inter', -apple-system, 'Segoe UI', Roboto, sans-serif !important;}
  .stApp {background:
      radial-gradient(900px 280px at 0% -10%, rgba(168,72,88,.16), transparent 60%),
      radial-gradient(800px 260px at 100% 0%, rgba(48,96,112,.16), transparent 55%),
      var(--bg);}
  .tnum {font-variant-numeric: tabular-nums;}
  #MainMenu, footer, [data-testid="stToolbarActions"], [data-testid="stMainMenu"], [data-testid="stAppDeployButton"],
  [data-testid="stDecoration"], [data-testid="stStatusWidget"] {visibility: hidden;}
  [data-testid="stExpandSidebarButton"] {visibility: visible !important; background: var(--panel) !important;
      border: 1px solid var(--line-2) !important; border-radius: 6px !important;}
  header[data-testid="stHeader"] {background: transparent;}
  .block-container {max-width: 1120px; padding-top: 2rem; padding-bottom: 7rem;}
  h1, h2, h3, h4 {letter-spacing: -.01em;}
  .topbar {display: flex; align-items: center; gap: 14px; padding: 14px 16px; margin-bottom: 18px;
      border-radius: 14px; border: 1px solid var(--line);
      background: linear-gradient(100deg, #fff 0%, #fdecef 42%, #e7f3f6 100%);}
  .topbar h1 {font-size: 1.25rem; font-weight: 650; color: var(--ink); margin: 0; padding: 0;}
  .topbar p {margin: 2px 0 0; color: var(--muted); font-size: .85rem;}
  .topbar .meta {margin-left: auto; display: flex; gap: 8px; flex-wrap: wrap; justify-content: flex-end;}
  .pill {display: inline-flex; align-items: center; gap: 6px; font-size: .76rem; color: var(--accent-2);
      background: var(--teal-soft); border: 1px solid #c5dde3; border-radius: 999px; padding: 4px 10px;
      white-space: nowrap;}
  .dot {width: 7px; height: 7px; border-radius: 50%; display: inline-block; background: var(--faint);}
  .dot.ok {background: #16a34a;} .dot.warn {background: #d97706;} .dot.bad {background: #dc2626;}
  [data-testid="stSidebar"] {background: linear-gradient(180deg, #fff 0%, #fff6f4 40%, #f3f8f9 100%);
      border-right: 1px solid var(--line);}
  [data-testid="stSidebar"] h3 {font-size: .7rem; text-transform: uppercase; letter-spacing: .07em; font-weight: 600;
      color: var(--muted); margin: 20px 0 6px;}
  .side-brand {display: flex; align-items: center; gap: 10px; margin: 2px 0 14px;}
  .side-logo {display: grid; place-items: center; width: 44px; flex: 0 0 44px;}
  .side-brand {padding: 6px 2px 14px; border-bottom: 1px solid var(--line); margin-bottom: 16px !important;}
  .side-brand b {font-size: 1.05rem !important;}
  .side-brand b {display: block; font-size: .92rem; color: var(--ink); font-weight: 650;}
  .side-brand span {font-size: .74rem; color: var(--muted);}
  .req-card {border: 1px solid var(--line); border-radius: 8px; font-size: .82rem; overflow: hidden;}
  .req-row {display: flex; justify-content: space-between; gap: 10px; padding: 7px 10px;}
  .req-row + .req-row {border-top: 1px solid var(--line);}
  .req-row span:first-child {color: var(--muted);}
  .req-row span:last-child {font-weight: 550; color: var(--ink); text-align: right;}
  .steps-guide {padding-left: 18px; margin: 0; font-size: .82rem; color: var(--ink-2);}
  .steps-guide li {margin-bottom: 4px;}
  .chat-group {font-size: .7rem; color: var(--faint); margin: 10px 0 2px 2px; font-weight: 600;
      text-transform: uppercase; letter-spacing: .05em;}
  .st-key-questions button, .st-key-history button {justify-content: flex-start !important; text-align: left;
      border-radius: 6px !important; padding: 5px 10px !important; min-height: 32px; font-weight: 450 !important;
      box-shadow: none !important;}
  .st-key-questions button p, .st-key-history button p {white-space: nowrap; overflow: hidden;
      text-overflow: ellipsis; font-size: .84rem;}
  .stButton button, .stDownloadButton button {border-radius: 6px; font-weight: 550; box-shadow: none; min-height: 36px;}
  [data-testid="stBaseButton-primary"] {background: var(--accent) !important; border: 1px solid var(--accent) !important;
      color: #fff !important;}
  [data-testid="stBaseButton-primary"]:hover {background: #8d3a4a !important; border-color: #8d3a4a !important;}
  [data-testid="stBaseButton-secondary"] {background: var(--panel); border: 1px solid var(--line-2); color: var(--ink-2);}
  [data-testid="stBaseButton-secondary"]:hover {border-color: var(--accent); color: var(--accent);}
  [data-testid="stChatInput"] {border-radius: 16px !important; border: 1px solid var(--line-2) !important;
      background: var(--panel) !important; padding: 6px 6px 6px 10px !important;
      box-shadow: 0 6px 20px rgba(16,24,40,.07), 0 1px 2px rgba(16,24,40,.05) !important;}
  [data-testid="stChatInput"]:focus-within {border-color: var(--accent) !important;
      box-shadow: 0 0 0 4px rgba(168,72,88,.16), 0 6px 20px rgba(16,24,40,.07) !important;}
  [data-testid="stChatInput"] > div, [data-testid="stChatInput"] [data-baseweb="textarea"],
  [data-testid="stChatInput"] [data-baseweb="base-input"] {background: transparent !important; border: none !important;
      box-shadow: none !important;}
  [data-testid="stChatInputTextArea"] {background: transparent !important; color: var(--ink) !important;
      font-size: .95rem !important; caret-color: var(--accent);}
  [data-testid="stChatInput"] [data-testid="InputInstructions"] {display: none;}
  [data-testid="stChatInputSubmitButton"] {width: 38px !important; height: 38px !important; min-width: 38px;
      border-radius: 12px !important; background: var(--accent) !important; color: #fff !important;
      display: grid !important; place-items: center;}
  [data-testid="stBottom"] [data-testid="stBottomBlockContainer"] {padding-top: 8px !important; padding-bottom: 18px !important;}
  [data-testid="stBottom"], [data-testid="stBottom"] > div {background: var(--bg) !important;}
  [data-testid="stBottom"]::before {content: ""; position: absolute; left: 0; right: 0; top: -28px; height: 28px;
      background: linear-gradient(to bottom, rgba(246,241,238,0), var(--bg)); pointer-events: none;}
  .stApp:has([data-testid="stTabs"] button[data-baseweb="tab"]:nth-child(2)[aria-selected="true"]) [data-testid="stBottom"] {
      display: none !important;}
  [data-testid="stElementContainer"]:has(.msg-marker) {display: none;}
  [data-testid="stElementContainer"]:has(iframe[height="0"]) {display: none;}
  .msg-time {color: var(--faint); font-size: .68rem; margin-top: 4px; font-variant-numeric: tabular-nums;}
  .usage-card {--u: #16a34a; border: 1px solid var(--line); border-radius: 8px; padding: 10px 11px 8px; font-size: .8rem;
      font-variant-numeric: tabular-nums;}
  .usage-card.warn {--u: #d97706;} .usage-card.bad {--u: #dc2626;}
  .u-head {display: flex; justify-content: space-between; gap: 8px; color: var(--ink-2); font-weight: 550;}
  .u-head span:last-child {color: var(--muted); font-weight: 450;}
  .u-bar {height: 6px; border-radius: 3px; background: var(--line); margin: 8px 0 8px; overflow: hidden;}
  .u-fill {height: 100%; border-radius: 3px; background: var(--u);}
  .u-row {display: flex; justify-content: space-between; padding: 3px 0; color: var(--muted);}
  .u-row span:last-child {color: var(--ink-2);}
  [data-testid="stElementContainer"]:has([data-testid="stChatMessage"]) {width: 100% !important; max-width: 100% !important;}
  [data-testid="stChatMessage"] {display: flex !important; flex-direction: row !important; background: transparent;
      padding: 0; gap: 14px; margin: 4px 0 18px; align-items: flex-start; width: 100% !important;
      max-width: 100% !important; justify-content: flex-start;}
  [data-testid="stChatMessageContent"] {padding: 2px 0 0; margin: 0 !important; color: var(--ink); font-size: .93rem;}
  [data-testid="stChatMessage"]:has(.msg-agent) [data-testid="stChatMessageContent"] {
      flex: 1 1 auto !important; width: auto !important; min-width: 220px !important; max-width: none !important;}
  [data-testid="stChatMessage"]:has(.msg-agent) [data-testid="stMarkdownContainer"],
  [data-testid="stChatMessage"]:has(.msg-agent) [data-testid="stMarkdownContainer"] p {
      white-space: normal !important; word-break: normal !important; writing-mode: horizontal-tb !important;
      width: auto !important; max-width: 100% !important;}
  [data-testid="stChatMessage"]:has(.msg-wide) [data-testid="stChatMessageContent"] {flex: 1 1 auto !important; max-width: none !important;}
  [data-testid="stChatMessage"]:has(.msg-user) {flex-direction: row-reverse !important;}
  [data-testid="stChatMessage"]:has(.msg-user) [data-testid="stChatMessageContent"] {flex: 0 1 auto !important;
      width: fit-content !important; max-width: 70% !important; min-width: 0 !important; background: #f8e6ea;
      border-radius: 8px; padding: 9px 14px; margin-left: 0 !important; margin-right: 0 !important;}
  [data-testid="stChatMessageAvatarUser"], [data-testid="stChatMessageAvatarCustom"] {width: 32px; height: 32px; border-radius: 6px;}
  [data-testid="stChatMessage"]:has(.msg-agent) > img {
      width: 84px !important; height: 84px !important; min-width: 84px !important; object-fit: contain !important;
      border: none !important; border-radius: 0 !important; background: transparent !important; flex: 0 0 84px !important;}
  .st-key-chips {margin-left: 98px; width: calc(100% - 98px) !important;}
  .st-key-chips button p {white-space: nowrap; overflow: hidden; text-overflow: ellipsis;}
  .st-key-chips button {border-radius: 6px !important; border: 1px solid var(--line-2) !important;
      background: var(--panel) !important; color: var(--ink-2) !important; font-size: .82rem !important;
      font-weight: 500 !important; min-height: 32px !important;}
  .st-key-chips button:hover {border-color: var(--accent) !important; color: var(--accent) !important;}
  .report-head {display: flex; flex-direction: column; gap: 2px; margin: 4px 0 2px;}
  .report-head .eyebrow {font-size: .7rem; text-transform: uppercase; letter-spacing: .07em; color: var(--muted); font-weight: 600;}
  .report-head h3 {font-size: 1.08rem; font-weight: 650; color: var(--ink); margin: 0; padding: 0;}
  .report-meta {display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px;}
  .kpis {display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin: 14px 0 6px;}
  .kpi {background: var(--panel); border: 1px solid var(--line); border-radius: 12px; padding: 12px 14px;}
  .kpis .kpi:nth-child(4n+1) {background: linear-gradient(180deg, #fdecef, #fff); border-top: 3px solid #A84858;}
  .kpis .kpi:nth-child(4n+2) {background: linear-gradient(180deg, #e7f3f6, #fff); border-top: 3px solid #306070;}
  .kpis .kpi:nth-child(4n+3) {background: linear-gradient(180deg, #fff6e8, #fff); border-top: 3px solid #C4A35A;}
  .kpis .kpi:nth-child(4n+4) {background: linear-gradient(180deg, #eef2f8, #fff); border-top: 3px solid #1E3A4C;}
  .kpi .label {font-size: .72rem; text-transform: uppercase; letter-spacing: .06em; color: var(--muted); font-weight: 600;}
  .kpi .value {font-size: 1.45rem; font-weight: 650; color: var(--ink); margin-top: 4px; line-height: 1.15;
      font-variant-numeric: tabular-nums;}
  .kpi .sub {font-size: .78rem; color: var(--muted); margin-top: 2px;}
  .kpi.primary {border-top: 3px solid var(--accent); padding-top: 10px;}
  @media (max-width: 760px) {.kpis {grid-template-columns: repeat(2, minmax(0, 1fr));} .topbar {flex-wrap: wrap;}}
  .section-title {font-size: .82rem; font-weight: 600; color: var(--ink); margin: 8px 0 2px;}
  .section-sub {font-size: .76rem; color: var(--muted); margin: 0 0 6px;}
  .findings {margin: 4px 0 8px; padding: 0; list-style: none;}
  .findings li {font-size: .88rem; color: var(--ink-2); padding: 7px 0 7px 14px; border-left: 2px solid var(--line-2); margin: 4px 0;}
  .findings li.warn {border-left-color: #d97706; background: var(--warn-soft); padding-right: 10px;}
  .funnel {display: flex; flex-wrap: wrap; align-items: center; gap: 8px; font-size: .8rem; color: var(--muted);
      margin-top: 4px; font-variant-numeric: tabular-nums;}
  .funnel b {color: var(--ink); font-weight: 600;}
  table.qc {width: 100%; border-collapse: collapse; font-size: .84rem; margin: 4px 0;}
  table.qc td {padding: 8px 8px; border-top: 1px solid var(--line); vertical-align: top; color: var(--ink-2);}
  table.qc tr:first-child td {border-top: none;}
  .badge {display: inline-flex; align-items: center; gap: 5px; font-size: .72rem; font-weight: 600; border-radius: 4px; padding: 2px 7px;}
  .badge.ok {color: var(--ok); background: var(--ok-soft);} .badge.warn {color: var(--warn); background: var(--warn-soft);}
  .badge.bad {color: var(--bad); background: var(--bad-soft);}
  [data-testid="stTabs"] [data-baseweb="tab-list"] {gap: 8px; border-bottom: none; background: #fff;
      border: 1px solid var(--line); border-radius: 12px; padding: 4px; width: fit-content;}
  [data-testid="stTabs"] button[data-baseweb="tab"] {border-radius: 9px; padding: 8px 18px; font-weight: 600;}
  [data-testid="stTabs"] button[aria-selected="true"] {background: #A84858 !important; color: #fff !important;}
  .path {display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0 4px;}
  .path .step {font-size: .72rem; color: var(--accent-2); background: var(--teal-soft);
      border-radius: 999px; padding: 3px 8px;}
  .path .step b {color: var(--accent); font-weight: 650; margin-right: 4px;}
  .hero {padding: 10px 0 8px;}
  .hero .eyebrow {font-size: .72rem; text-transform: uppercase; letter-spacing: .07em; color: var(--muted); font-weight: 600;}
  .hero h1 {margin: 6px 0 6px; padding: 0; color: var(--ink); font-size: 1.7rem; line-height: 1.25; font-weight: 700;}
  .hero p {margin: 0; color: var(--muted);}
  .toc {display: flex; flex-wrap: wrap; gap: 8px; margin: 18px 0 8px; padding: 10px; background: var(--panel);
      border: 1px solid var(--line); border-radius: 12px;}
  .toc a {display: inline-flex; align-items: center; gap: 8px; padding: 6px 12px; border-radius: 999px;
      color: var(--ink-2) !important; text-decoration: none !important; font-size: .86rem; background: var(--subtle);}
  .toc a:hover {background: var(--accent-soft); color: var(--accent) !important;}
  .toc a b {display: inline-grid; place-items: center; width: 20px; height: 20px; border-radius: 50%;
      background: var(--accent); color: #fff; font-size: .7rem;}
  .chapter {display: flex; align-items: center; gap: 14px; margin: 46px 0 4px; padding-top: 26px;
      border-top: 2px solid var(--line-2); scroll-margin-top: 70px;}
  .chapter .num {display: grid; place-items: center; width: 38px; height: 38px; flex: 0 0 38px; border-radius: 50%;
      background: var(--accent); color: #fff; font-weight: 700; font-size: 1.05rem;}
  .chapter h2 {margin: 0 !important; padding: 0 !important; font-size: 1.55rem !important; font-weight: 700 !important;
      color: var(--ink) !important;}
  .lead {font-size: 1rem; line-height: 1.6; color: var(--ink-2); margin: 10px 0 14px; max-width: 900px;}
  .note {font-size: .84rem; color: var(--muted); margin-top: 10px;}
  .flow {display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; margin: 16px 0 4px;}
  .flow div {background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 12px; position: relative;}
  .flow b {display: block; color: var(--accent); font-size: .9rem;}
  .flow span {display: block; font-size: .8rem; color: var(--muted); margin-top: 4px;}
  .rule-card span b {display: inline; font-size: inherit; margin: 0;}
  .rule-card small {display: block; font-size: .7rem; text-transform: uppercase; letter-spacing: .08em; opacity: .85;}
  .rule-card em {display: block; font-style: normal; font-size: .8rem; margin-top: 10px; opacity: .9;
      border-top: 1px solid rgba(255,255,255,.25); padding-top: 8px;}
  .verdict {display: flex; flex-direction: column; gap: 2px; padding: 12px 16px; border-radius: 10px; margin: 8px 0 4px;}
  .verdict b {font-size: 1rem;} .verdict span {font-size: .88rem; color: var(--ink-2);}
  .verdict.bad {background: var(--bad-soft); border: 1px solid #f5c2c2;} .verdict.bad b {color: var(--bad);}
  .verdict.ok {background: var(--ok-soft); border: 1px solid #b7e4c7;} .verdict.ok b {color: var(--ok);}
  .team {display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 10px; margin-top: 12px;}
  .team div {background: var(--panel); border: 1px solid var(--line); border-radius: 10px; padding: 12px;}
  .team b {display: block; color: var(--ink); font-size: .9rem;} .team span {font-size: .8rem; color: var(--muted);}
  @media (max-width: 760px) {.flow, .team {grid-template-columns: 1fr 1fr;}}
  .rule-grid {display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 10px; margin: 8px 0 16px;}
  .rule-card {border-radius: 12px; padding: 16px; color: #fff; min-height: 150px;}
  .rule-card b {display: block; font-size: 1rem; margin-bottom: 6px;}
  .rule-card span {display: block; font-size: .84rem; line-height: 1.4; color: rgba(255,255,255,.92);}
  .rule-card.rose {background: linear-gradient(160deg, #C45A6A, #8d3a4a);}
  .rule-card.teal {background: linear-gradient(160deg, #3E7C8E, #244E5C);}
  .rule-card.navy {background: linear-gradient(160deg, #3E5670, #1E3A4C);}
  .rule-card.plum {background: linear-gradient(160deg, #6E5A86, #463A5C);}
  .rule-card.green {background: linear-gradient(160deg, #3F8566, #275A43);}
  .rule-card.indigo {background: linear-gradient(160deg, #4F5E94, #333F6B);}
  .rule-card.amber {background: linear-gradient(160deg, #A9843F, #75592A);}
  .rule-grid.three {grid-template-columns: repeat(3, minmax(0, 1fr));}
  .rule-card i {display: inline-block; font-style: normal; font-size: .68rem; background: rgba(255,255,255,.18);
      border-radius: 999px; padding: 2px 8px; margin-bottom: 6px;}
  @media (max-width: 1100px) {.rule-grid {grid-template-columns: repeat(2, minmax(0, 1fr));}}
  @media (max-width: 760px) {.rule-grid {grid-template-columns: 1fr;}}
  .rule-box {border: 1px solid var(--line); border-left: 4px solid var(--tone); border-radius: 10px; margin: 12px 0;
      background: var(--panel); overflow: hidden;}
  .rule-top {padding: 12px 16px; background: var(--subtle); border-bottom: 1px solid var(--line);}
  .rule-top b {display: block; font-size: 1rem; color: var(--ink);}
  .rule-top span {font-size: .86rem; color: var(--muted);}
  .rule-row {display: grid; grid-template-columns: 150px 1fr; gap: 14px; padding: 10px 16px; font-size: .88rem;
      color: var(--ink-2); border-top: 1px solid var(--line);}
  .rule-row:first-of-type {border-top: none;}
  .rule-row > span {font-size: .72rem; text-transform: uppercase; letter-spacing: .05em; color: var(--muted);
      font-weight: 600; padding-top: 2px;}
  .rule-code {margin: 8px 0 0; padding: 8px 10px; background: var(--subtle); border: 1px solid var(--line);
      border-radius: 6px; font-family: ui-monospace, Menlo, monospace; font-size: .78rem; color: var(--ink);}
  @media (max-width: 760px) {.rule-row {grid-template-columns: 1fr; gap: 4px;}}
  [data-testid="stDataFrame"] {border: 1px solid var(--line); border-radius: 8px;}
  .vega-embed details, .vega-embed .vega-actions {display: none !important;}
  [data-testid="stVerticalBlockBorderWrapper"]:has(> div > [class*="st-key-report_"]),
  [data-testid="stVerticalBlockBorderWrapper"]:has(> [class*="st-key-report_"]) {
      background: var(--panel); border: 1px solid var(--line) !important; border-radius: 12px !important;
      padding: 22px 26px 18px !important; margin-top: 10px; box-shadow: 0 1px 3px rgba(16,24,40,.05);}
  [class*="st-key-report_"] {gap: 1.1rem !important;}
  [class*="st-key-report_"] [data-testid="stHorizontalBlock"] {gap: 2rem !important;}
  [class*="st-key-report_"] .section-title {margin-top: 10px;}
  [class*="st-key-report_"] [data-testid="stElementToolbar"] {top: -34px;}
  .st-key-chips {margin-top: 6px;}
  .st-key-chips [data-testid="stHorizontalBlock"] {gap: 10px !important; flex-wrap: wrap;}
  .st-key-chips [data-testid="stColumn"] {flex: 0 1 auto !important; width: auto !important; min-width: 0 !important;}
  table.qc code {font-size: .76rem; background: var(--subtle); padding: 1px 4px; border-radius: 4px; white-space: normal;}
  table.qc.mix td.tick {text-align: center; font-weight: 700; color: var(--ink); width: 70px;}
  table.qc.mix td.tick.off {color: var(--muted); font-weight: 400;}
  table.qc.mix th {text-align: center;}
  table.qc.mix tr.none td {background: var(--subtle);}
  .scroll-x {overflow-x: auto;}
  .engine {display: flex; flex-direction: column; align-items: stretch; gap: 0; margin: 8px 0 12px;}
  .eng-step {border: 1px solid var(--line); border-left: 5px solid #6b8f9c; border-radius: 10px; padding: 12px 16px;
      background: var(--panel);}
  .eng-step.alert {border-left-color: #A84858; background: #fdf3f4;}
  .eng-head {display: flex; justify-content: space-between; gap: 10px; align-items: center;}
  .eng-head b {color: var(--ink);}
  .eng-tag {font-size: .7rem; font-weight: 700; letter-spacing: .06em; padding: 2px 10px; border-radius: 999px;
      background: #e6eef1; color: #2f5866;}
  .eng-step.alert .eng-tag {background: #A84858; color: #fff;}
  .eng-step p {margin: 6px 0; font-size: .88rem; color: var(--ink-2);}
  .eng-count {display: flex; gap: 22px; font-size: .84rem; color: var(--muted);}
  .eng-count b {color: var(--ink);}
  .eng-arrow {text-align: center; color: var(--muted); font-size: .8rem; padding: 4px 0;}
  .muted {color: var(--muted); font-size: .8rem;}
  table.qc.obs td {vertical-align: middle;}
  table.qc.mix td.tick {width: 44px;}
  table.qc.score tr.best td {background: #eef6f1;}
  .learn-grid {display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 10px; margin: 8px 0;}
  .learn-card {border: 1px solid var(--line); border-left: 4px solid #2f7a55; border-radius: 10px; padding: 14px 16px;
      background: var(--panel);}
  .learn-card small {display: block; font-size: .7rem; letter-spacing: .06em; text-transform: uppercase; color: var(--muted);}
  .learn-card b {display: block; margin: 2px 0 6px; color: var(--ink);}
  .learn-card ul {margin: 0 0 8px 18px; padding: 0; font-size: .88rem;}
  .learn-card em {font-style: normal; font-size: .78rem; color: var(--muted);}
  table.qc.score td.key {font-weight: 700; color: var(--ink); background: var(--subtle);}
  table.qc.score tr.none td {color: var(--muted);}
  table.qc.cm td {text-align: center; padding: 14px 8px; font-size: .78rem; color: var(--muted);}
  table.qc.cm td b {font-size: 1.15rem; color: var(--ink);}
  table.qc.cm th {text-align: center;}
  table.qc.cm td.fn {background: #fbeaec;} table.qc.cm td.tp {background: #e8f3ee;}
  table.qc.cm td.fp {background: #fdf6e3;}
  table.qc td.num {text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums;}
  table.qc th {text-align: left; font-size: .72rem; text-transform: uppercase; letter-spacing: .05em; color: var(--muted);
      font-weight: 600; padding: 6px 8px;}
</style>
""", unsafe_allow_html=True)


def bubble(role, wide=False):
    msg = st.chat_message(role, avatar=AVATAR if role == "assistant" else ":material/person:")
    cls = "msg-agent" if role == "assistant" else "msg-user"
    msg.markdown(f'<span class="msg-marker {cls}{" msg-wide" if wide else ""}"></span>', unsafe_allow_html=True)
    return msg


def esc(value):
    return (str(value).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def money(value):
    number = abs(float(value or 0))
    sign = "-" if float(value or 0) < 0 else ""
    for div, suffix in ((1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "k")):
        if number >= div:
            return f"{sign}{number / div:.2f}{suffix}"
    return f"{sign}{number:,.0f}"


def load_results():
    if not RESULTS.exists():
        return None
    try:
        data = json.loads(RESULTS.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    if "kpis" not in data or "by_type" not in data:
        return None
    return data


def fresh():
    return {
        "messages": [{"role": "assistant", "content": WELCOME, "report": None}],
        "chips": list(START_CHIPS),
        "active": None,
        "asked": [],
        "history": [],
        "queued": None,
        "chat_id": f"c{time.time_ns()}",
    }


def save():
    """The thread stays in this browser session only. It is not written to disk."""
    return


ss = st.session_state
if "messages" not in ss:
    for key, value in fresh().items():
        ss[key] = value
if "chat_id" not in ss:
    ss.chat_id = fresh()["chat_id"]
if "language" not in ss:
    ss.language = "en"
if "usage" not in ss:
    ss.usage = {"in": 0, "out": 0, "cost": 0.0, "calls": 0, "turns": 0, "seconds": 0.0}


def queue(text):
    ss.queued = text


def new_chat():
    if any(m.get("role") == "user" for m in ss.messages):
        title = next(m["content"] for m in ss.messages if m.get("role") == "user")[:48]
        ss.history.insert(0, {"title": title, "messages": ss.messages, "chips": ss.chips,
                              "active": ss.active, "asked": ss.asked, "chat_id": ss.chat_id})
        ss.history = ss.history[:12]
    blank = fresh()
    ss.messages, ss.chips, ss.active, ss.asked = blank["messages"], blank["chips"], None, []
    ss.chat_id = blank["chat_id"]
    ss.usage = {"in": 0, "out": 0, "cost": 0.0, "calls": 0, "turns": 0, "seconds": 0.0}
    ss.queued = None
    save()


def open_history(index):
    item = ss.history.pop(index)
    if any(m.get("role") == "user" for m in ss.messages):
        title = next(m["content"] for m in ss.messages if m.get("role") == "user")[:48]
        ss.history.insert(0, {"title": title, "messages": ss.messages, "chips": ss.chips,
                              "active": ss.active, "asked": list(ss.asked), "chat_id": ss.chat_id})
    ss.messages = item["messages"]
    ss.chat_id = item.get("chat_id") or fresh()["chat_id"]
    ss.chips = item.get("chips") or list(START_CHIPS)
    ss.active = item.get("active")
    ss.asked = item.get("asked") or []
    ss.history = ss.history[:12]
    save()


def section(title, sub=None):
    st.markdown(
        f'<div class="section-title">{title}</div>' + (f'<div class="section-sub">{sub}</div>' if sub else ""),
        unsafe_allow_html=True)


def kpi_cards(items):
    st.markdown('<div class="kpis">' + "".join(
        f'<div class="kpi{" primary" if primary else ""}"><div class="label">{esc(label)}</div>'
        f'<div class="value">{esc(value)}</div><div class="sub">{esc(sub)}</div></div>'
        for label, value, sub, primary in items) + "</div>", unsafe_allow_html=True)


def _chart(chart, height):
    return chart.properties(height=height, padding={"left": 12, "right": 12, "top": 6, "bottom": 4}).configure(
        background="transparent").configure_axis(
        labelColor=MUTED, titleColor=MUTED, gridColor="rgba(128,128,128,.18)", domain=False,
        tickColor="rgba(0,0,0,0)", labelFontSize=11, titleFontSize=11, titlePadding=8).configure_view(strokeWidth=0)


def hbar(frame, cat, val, label=lambda v: f"{v:,.0f}", fmt=",.0f", title="Value", sort="-x"):
    data = frame.copy()
    data["_txt"] = data[val].map(label)
    top = float(data[val].max() or 1)
    base = alt.Chart(data).encode(
        y=alt.Y(f"{cat}:N", sort=sort, title=None, axis=alt.Axis(labelLimit=180)),
        x=alt.X(f"{val}:Q", title=None, scale=alt.Scale(domain=[0, top * 1.28], nice=False),
                axis=alt.Axis(tickCount=4, format=fmt)),
        tooltip=[alt.Tooltip(f"{cat}:N", title=cat.capitalize()), alt.Tooltip("_txt:N", title=title)])
    bars = base.mark_bar(cornerRadiusEnd=4, height={"band": 0.68}, color=INK)
    text = base.mark_text(align="left", dx=6, fontSize=11, color=MUTED).encode(text="_txt:N")
    return _chart(bars + text, max(120, 28 * len(data)))


def columns(frame, x, y, x_title, color_field=None, hot_value=None):
    if color_field:
        color = alt.condition(alt.datum[color_field] == hot_value, alt.value(HOT), alt.value(INK))
    else:
        color = alt.value(INK)
    chart = alt.Chart(frame).mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
        x=alt.X(f"{x}:O", title=x_title, sort=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y(f"{y}:Q", title=None, axis=alt.Axis(tickCount=4, format=",.0f")),
        color=color,
        tooltip=[alt.Tooltip(f"{x}:O", title=x_title), alt.Tooltip(f"{y}:Q", title="Transactions", format=",")])
    return _chart(chart, 220)


def rate_line(frame, x, x_title):
    data = frame.copy()
    data["rate"] = data.apply(lambda r: (r["unusual"] / r["count"]) if r["count"] else 0, axis=1)
    data["label"] = data["rate"].map(lambda v: f"{v:.2%}")
    chart = alt.Chart(data).mark_line(color=HOT, strokeWidth=2, point=alt.OverlayMarkDef(size=40, color=HOT)).encode(
        x=alt.X(f"{x}:O", title=x_title, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("rate:Q", title=None, axis=alt.Axis(tickCount=4, format="%")),
        tooltip=[alt.Tooltip(f"{x}:O", title=x_title), alt.Tooltip("label:N", title="Potentially unusual")])
    return _chart(chart, 200)


def render_dashboard(results):
    """Mini insights dashboard: the ledger broken down by type, hour, day and amount. Every value is from Spark."""
    k = results["kpis"]
    report_head("Insights dashboard", ["By type · hour · day · amount", "From the Spark results"])
    rate = k["unusual_txns"] / k["transactions"] if k["transactions"] else 0
    caught = k["label_overlap"] / k["dataset_fraud_rows"] if k["dataset_fraud_rows"] else 0
    blind = (k.get("label_overlap_blind") or 0) / k["dataset_fraud_rows"] if k["dataset_fraud_rows"] else 0
    kpi_cards([
        ("Transactions", f"{k['transactions']:,}", "after cleaning", True),
        ("Value moved", money(k["amount"]), "synthetic currency", False),
        ("Potentially unusual", f"{rate:.2%}", f"{k['unusual_txns']:,} rows", False),
        ("Fraud engine recall", f"{(engine_scores(results) or {}).get('recall', 0):.1%}",
         f"precision {(engine_scores(results) or {}).get('precision', 0):.1%} · test days", False),
    ])
    types = type_frame(results)
    total_n, total_a = float(types["count"].sum() or 1), float(types["amount"].sum() or 1)
    types["share_rows"] = types["count"] / total_n
    types["share_value"] = types["amount"] / total_a
    types["unusual_rate"] = types.apply(lambda r: r["unusual"] / r["count"] if r["count"] else 0, axis=1)
    pct = lambda v: f"{v:.1%}"  # noqa: E731
    c1, c2 = st.columns(2, gap="large")
    with c1:
        section("Share of transactions, by type")
        st.altair_chart(hbar(types, "type", "share_rows", pct, ".0%", "Share of rows"), use_container_width=True)
    with c2:
        section("Share of value moved, by type")
        st.altair_chart(hbar(types, "type", "share_value", pct, ".0%", "Share of value"), use_container_width=True)
    c1, c2 = st.columns(2, gap="large")
    with c1:
        section("Share potentially unusual, by type")
        st.altair_chart(hbar(types, "type", "unusual_rate", lambda v: f"{v:.2%}", ".0%", "Potentially unusual"),
                        use_container_width=True)
    with c2:
        section("isFraud rows and rule hits, by type", "PaySim only labels TRANSFER and CASH_OUT")
        fraud = types[types["fraud"] > 0][["type", "fraud", "overlap_blind", "overlap"]]
        if len(fraud):
            names = ["isFraud rows", "Caught by Rules 1–3", "Flagged by any rule"]
            long = fraud.melt(id_vars="type", var_name="series", value_name="rows")
            long["series"] = long["series"].map(dict(zip(["fraud", "overlap_blind", "overlap"], names)))
            long["label"] = long["rows"].map(lambda v: f"{v:,}")
            chart = alt.Chart(long).mark_bar(cornerRadiusEnd=4, height={"band": 0.8}).encode(
                y=alt.Y("type:N", title=None), yOffset=alt.YOffset("series:N", sort=names),
                x=alt.X("rows:Q", title=None, axis=alt.Axis(tickCount=4, format=",.0f")),
                color=alt.Color("series:N", scale=alt.Scale(domain=names, range=[SOFT, "#1E3A4C", HOT]),
                                legend=alt.Legend(title=None, orient="top")),
                tooltip=["type:N", "series:N", alt.Tooltip("label:N", title="Rows")])
            st.altair_chart(_chart(chart, 210), use_container_width=True)
    hourly = pd.DataFrame(results["hourly"])
    c1, c2 = st.columns(2, gap="large")
    with c1:
        section("Transactions by simulated hour", "Busiest hour highlighted")
        st.altair_chart(columns(hourly, "hour", "count", "Hour", "hour", int(results["signals"].get("peak_hour") or 0)),
                        use_container_width=True)
    with c2:
        section("Share potentially unusual, by hour")
        st.altair_chart(rate_line(hourly, "hour", "Hour"), use_container_width=True)
    hist = pd.DataFrame(results.get("histogram") or [])
    if len(hist):
        hist["rate"] = hist.apply(lambda r: r["unusual"] / r["count"] if r["count"] else 0, axis=1)
        c1, c2 = st.columns(2, gap="large")
        with c1:
            section("Transactions by amount")
            st.altair_chart(hbar(hist, "label", "count", sort=list(hist["label"]), title="Transactions"),
                            use_container_width=True)
        with c2:
            section("Share potentially unusual, by amount")
            st.altair_chart(hbar(hist, "label", "rate", lambda v: f"{v:.1%}", ".0%", "Potentially unusual",
                                 sort=list(hist["label"])), use_container_width=True)


IN_PROJECT = [False]   # True while the Project tab renders: chapters carry the headings, not report heads


def report_head(title, pills):
    if IN_PROJECT[0]:
        return
    st.markdown(
        '<div class="report-head"><span class="eyebrow">PaySim · Unusual activity</span>'
        f'<h3>{esc(title)}</h3><div class="report-meta">'
        + "".join(f'<span class="pill">{esc(p)}</span>' for p in pills) + "</div></div>",
        unsafe_allow_html=True)


def findings(results):
    k, s, meta = results["kpis"], results["signals"], results["meta"]
    items = []
    if meta.get("partial"):
        items.append(("warn", f"Partial extract: <b>{k['transactions']:,}</b> cleaned rows. "
                              f"The published PaySim file has <b>{PUBLISHED_ROWS:,}</b>. "
                              "These figures describe only the rows on this machine."))
    if s.get("top_count_type") and s.get("top_amount_type") and s["top_count_type"] != s["top_amount_type"]:
        items.append(("", f"<b>{esc(s['top_count_type'])}</b> contributes the most transactions. "
                         f"<b>{esc(s['top_amount_type'])}</b> carries the most value."))
    rate = (k["unusual_txns"] / k["transactions"]) if k["transactions"] else 0
    items.append(("", f"<b>{k['unusual_txns']:,}</b> transactions ({rate:.2%}) match at least one rule."))
    items.append(("", f"Of <b>{k['dataset_fraud_rows']:,}</b> rows labeled isFraud, "
                     f"<b>{k['label_overlap']:,}</b> also match a rule. The rules are a review screen, not a fraud decision."))
    if s.get("merchant_receivers_in_top5", 0) >= 3:
        items.append(("", "The busiest receivers are mostly merchant accounts (ids starting with M). "
                         "The frequency rules watch senders, because a busy merchant is normal in PaySim."))
    if s.get("peak_hour_count"):
        items.append(("", f"The busiest simulated hour is <b>{int(s['peak_hour']):02d}:00</b> "
                         f"({s['peak_hour_count']:,} transactions). The quietest is {int(s['quiet_hour']):02d}:00."))
    st.markdown('<ul class="findings">' + "".join(
        f'<li class="{level}">{text}</li>' for level, text in items) + "</ul>", unsafe_allow_html=True)


def type_frame(results):
    return pd.DataFrame(results["by_type"])


def render_overview(results, key):
    k, meta = results["kpis"], results["meta"]
    engine = "Spark · local" if meta.get("engine") == "spark" else "Pandas preview · local"
    pills = [engine, "3 predefined rules", meta.get("generated_at") or ""]
    if meta.get("partial"):
        pills.insert(0, "Partial file")
    report_head("PaySim unusual activity", [p for p in pills if p])
    rate = (k["unusual_txns"] / k["transactions"]) if k["transactions"] else 0
    kpi_cards([
        ("Transactions", f"{k['transactions']:,}", "rows kept after cleaning", True),
        ("Value moved", money(k["amount"]), "currency units, synthetic", False),
        ("Potentially unusual", f"{k['unusual_txns']:,}", f"{rate:.2%} of kept rows", False),
        ("Receivers", f"{k['destinations']:,}", f"{k.get('unusual_receivers', 0):,} with an unusual row", False),
    ])
    c1, c2 = st.columns(2)
    flagged_csv = ROOT / "data" / "output" / "flagged_sample.csv"
    if RESULTS.exists():
        with c1:
            ui_download("Results JSON", RESULTS.read_bytes(), "paysim_results.json", f"dl_json_{key}", primary=True)
    if flagged_csv.exists():
        with c2:
            ui_download("Flagged sample", flagged_csv.read_bytes(), "flagged_sample.csv", f"dl_csv_{key}")
    section("Key findings")
    findings(results)
    daily = pd.DataFrame(results["daily"])
    if len(daily):
        c1, c2 = st.columns(2, gap="large")
        with c1:
            section("Transactions by simulated day")
            st.altair_chart(columns(daily, "day", "count", "Day"), use_container_width=True)
        with c2:
            section("Share potentially unusual, by day")
            st.altair_chart(rate_line(daily, "day", "Day"), use_container_width=True)
    section("Transaction types", "Bar length is the number of rows")
    types = type_frame(results)
    if len(types):
        st.altair_chart(hbar(types, "type", "count"), use_container_width=True)
    section("Rules")
    bits = []
    for row in results["rules"]:
        title = RULE_BY_ID.get(row["id"], {}).get("title", row["id"])
        who = "senders" if row["id"] == "large_amount" else "receiving accounts"
        bits.append((title, f"{row['transactions']:,}", f"{row['accounts']:,} {who}", False))
    if bits:
        kpi_cards(bits)
    st.markdown(
        f'<div class="funnel"><span>Read <b>{meta.get("rows_raw", 0):,}</b></span><span>→</span>'
        f'<span>Kept <b>{k["transactions"]:,}</b></span><span>→</span>'
        f'<span>Potentially unusual <b>{k["unusual_txns"]:,}</b></span>'
        f'<span style="margin-left:auto">Prepared in {meta.get("runtime_sec", 0)} s</span></div>',
        unsafe_allow_html=True)


def render_types(results):
    report_head("Amounts, types, and frequency", ["PaySim type codes", "Simulated hour = step"])
    findings(results)
    types = type_frame(results)
    if len(types):
        show = types.copy()
        total_n = show["count"].sum() or 1
        total_a = show["amount"].sum() or 1
        show["share of rows"] = show["count"] / total_n
        show["share of value"] = show["amount"] / total_a
        section("By type")
        st.dataframe(show[["type", "count", "share of rows", "amount", "share of value", "median", "p95", "p99", "max"]],
                     hide_index=True, use_container_width=True,
                     column_config={
                         "share of rows": st.column_config.NumberColumn(format="%.1%"),
                         "share of value": st.column_config.NumberColumn(format="%.1%"),
                         "amount": st.column_config.NumberColumn(format="%.0f"),
                         "median": st.column_config.NumberColumn(format="%.0f"),
                         "p95": st.column_config.NumberColumn(format="%.0f"),
                         "p99": st.column_config.NumberColumn(format="%.0f"),
                         "max": st.column_config.NumberColumn(format="%.0f"),
                     })
    hourly = pd.DataFrame(results["hourly"])
    if len(hourly):
        peak = int(results["signals"].get("peak_hour") or 0)
        section("Transactions by simulated hour", "The highlighted bar is the busiest hour in this extract")
        st.altair_chart(columns(hourly, "hour", "count", "Hour", "hour", peak), use_container_width=True)
    dests = pd.DataFrame(results.get("top_destinations") or [])
    customers = pd.DataFrame(results.get("top_customer_receivers") or [])
    c1, c2 = st.columns(2)
    with c1:
        section("Busiest customer receivers", "Ranked by incoming transactions (ids starting with C)")
        if len(customers):
            st.altair_chart(hbar(customers, "account", "txns"), use_container_width=True)
    with c2:
        section("Busiest receivers overall", "Ids starting with M are merchants")
        if len(dests):
            st.altair_chart(hbar(dests, "account", "txns"), use_container_width=True)


def render_large(results):
    report_head("Unusually large amounts", ["Above the type's 99th percentile"])
    rows = {row["id"]: row for row in results["rules"]}
    large = rows.get("large_amount") or {}
    kpi_cards([
        ("Large-amount rows", f"{large.get('transactions', 0):,}", "strictly above the type percentile", True),
        ("Value in those rows", money(large.get("amount")), "currency units", False),
        ("Senders", f"{large.get('accounts', 0):,}", "distinct origin accounts", False),
        ("Also labeled isFraud", f"{large.get('label_overlap', 0):,}", "comparison only", False),
    ])
    section("99th percentile by type", "A payment is compared with payments, a transfer with transfers")
    types = type_frame(results)
    if len(types):
        st.dataframe(types[["type", "count", "median", "p95", "p99", "max", "large"]], hide_index=True,
                     use_container_width=True,
                     column_config={"median": st.column_config.NumberColumn(format="%.0f"),
                                    "p95": st.column_config.NumberColumn(format="%.0f"),
                                    "p99": st.column_config.NumberColumn(format="%.0f"),
                                    "max": st.column_config.NumberColumn(format="%.0f")})
    hist = pd.DataFrame(results.get("histogram") or [])
    if len(hist):
        section("Amount bins", "Gray is every row. The red-brown series is potentially unusual.")
        long = hist.melt(id_vars="label", value_vars=["count", "unusual"], var_name="series", value_name="rows")
        long["series"] = long["series"].map({"count": "All rows", "unusual": "Potentially unusual"})
        chart = alt.Chart(long).mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
            x=alt.X("label:N", sort=list(hist["label"]), title=None, axis=alt.Axis(labelAngle=0)),
            y=alt.Y("rows:Q", title=None, axis=alt.Axis(format=",.0f")),
            color=alt.Color("series:N", scale=alt.Scale(domain=["All rows", "Potentially unusual"], range=[SOFT, HOT]),
                            legend=alt.Legend(title=None, orient="top")),
            xOffset="series:N",
            tooltip=["label:N", "series:N", alt.Tooltip("rows:Q", format=",")])
        st.altair_chart(_chart(chart, 240), use_container_width=True)


def render_frequent(results):
    report_head("Frequent transfers and bursts", ["Receiver rules", "Merchants are not flagged for volume"])
    rows = {row["id"]: row for row in results["rules"]}
    burst, freq = rows.get("burst") or {}, rows.get("frequent_transfer") or {}
    k, signals = results.get("kpis") or {}, results.get("signals") or {}
    origins, once = int(k.get("origins") or 0), int(k.get("senders_once") or 0)
    st.markdown(
        '<ul class="findings"><li>Almost every sender in PaySim appears once: '
        f'<b>{once:,}</b> of <b>{origins:,}</b> senders ({once / origins if origins else 0:.2%}) have a single row. '
        'A "same sender, many rows" rule could never fire, so both frequency rules watch the customer account '
        'that <b>receives</b> the money.</li>'
        f'<li>The busiest customer account received <b>{int(signals.get("max_in_hour") or 0)}</b> transactions in one '
        f'simulated hour and <b>{int(signals.get("max_transfers_day") or 0)}</b> transfers in one simulated day.</li></ul>',
        unsafe_allow_html=True)
    kpi_cards([
        ("Burst rows", f"{burst.get('transactions', 0):,}", "3+ into one account in an hour", True),
        ("Burst accounts", f"{burst.get('accounts', 0):,}", "distinct receiving accounts", False),
        ("Frequent-transfer rows", f"{freq.get('transactions', 0):,}", "5+ transfers into one account in a day", False),
        ("Frequent-transfer accounts", f"{freq.get('accounts', 0):,}", "distinct receiving accounts", False),
    ])
    customers = pd.DataFrame(results.get("top_customer_receivers") or [])
    transfers = pd.DataFrame(results.get("top_transfer_receivers") or [])
    c1, c2 = st.columns(2)
    with c1:
        section("Busiest customer receivers", "Incoming transactions over the whole month, any type")
        if len(customers):
            st.altair_chart(hbar(customers, "account", "txns"), use_container_width=True)
    with c2:
        section("Busiest transfer receivers", "Incoming TRANSFER rows over the whole month")
        if len(transfers):
            st.altair_chart(hbar(transfers, "account", "txns"), use_container_width=True)
        else:
            st.caption("No TRANSFER rows into customer accounts.")


def render_labels(results):
    k, meta, cleaning = results["kpis"], results["meta"], results.get("cleaning") or {}
    report_head("Rule hits beside the dataset label", ["Rules 1–3 set blind", "Rules 4–5 from observing fraud",
                                                       "Scored on the test days"])
    fraud = k["dataset_fraud_rows"] or 0
    overlap = k["label_overlap"] or 0
    share = overlap / fraud if fraud else 0
    kpi_cards([
        ("isFraud rows", f"{fraud:,}", "label already in the file", True),
        ("Caught by Rules 1–3", f"{k.get('label_overlap_blind', 0):,}",
         f"{(k.get('label_overlap_blind') or 0) / fraud if fraud else 0:.1%}, fixed before looking", False),
        ("Caught by the fraud engine", f"{(engine_scores(results) or {}).get('tp', 0):,}",
         f"recall {(engine_scores(results) or {}).get('recall', 0):.2%} on the test days", False),
        ("Ledger breaks", f"{k['ledger_breaks']:,}", "origin balance vs amount, data quality", False),
    ])
    render_label_gap(results)
    if IN_PROJECT[0]:
        return                                          # the cleaning chapter already shows data quality
    published = "ok" if meta.get("matches_published_rows") else "warn"
    size_detail = (f"{k['transactions']:,} kept rows. Published PaySim size is {PUBLISHED_ROWS:,}."
                   if not meta.get("matches_published_rows") else "Row count matches the published file.")
    rows = [
        (published, "File size", size_detail),
        ("ok", "Missing accounts", f"{cleaning.get('missing_account', 0):,} dropped"),
        ("ok", "Bad step or type", f"{cleaning.get('bad_step', 0) + cleaning.get('bad_type', 0):,} dropped"),
        ("ok", "Non-positive amount", f"{cleaning.get('non_positive_amount', 0):,} dropped"),
        ("ok", "Exact duplicates", f"{cleaning.get('duplicates', 0):,} dropped"),
        ("warn" if k["ledger_breaks"] else "ok", "Origin ledger",
         f"{k['ledger_breaks']:,} rows break the expected balance arithmetic. Reported as quality, not flagged."),
    ]
    st.markdown('<table class="qc">' + "".join(
        f'<tr><td><span class="badge {level}">{"Pass" if level == "ok" else "Check"}</span></td>'
        f'<td><b>{esc(name)}</b></td><td>{esc(detail)}</td></tr>'
        for level, name, detail in rows) + "</table>", unsafe_allow_html=True)


def share_text(share, total):
    """Small shares as a readable count ("1 row") instead of 0.000%."""
    if share >= 0.00001 or not total:
        return f"{share:.3%}"
    return f"{round(share * total):,} row" + ("" if round(share * total) == 1 else "s")


def alarms(n):
    return f"{n:,} false alarm" + ("" if n == 1 else "s")


ENGINE_USE = {"account_drain": "Yes · check A", "pass_through": "Yes · check B"}
BLIND = ["large_amount", "burst", "frequent_transfer"]


def render_label_gap(results):
    """Chapter 5: why simple rules were not enough, what fraud looks like, the engine, its final metrics."""
    k = results["kpis"]
    fraud, n = k["dataset_fraud_rows"] or 0, k["transactions"] or 1
    base = confusion(results, BLIND, "test")            # the baseline, on the same test days as the engine
    if not base or not (base["tp"] + base["fn"]):
        base = confusion(results, BLIND) or {"tp": 0, "fn": 0, "fp": 0, "precision": 0, "recall": 0}

    section("Step 1 · Size and repetition are not enough",
            "Rules 1–3 were set before looking at isFraud. They are the baseline: they flag unusual activity, "
            "but not this fraud.")
    st.markdown(
        '<ul class="findings">'
        f'<li>On the test days, Rules 1–3 flag {base["tp"] + base["fp"]:,} transactions but catch only '
        f'<b>{base["tp"]:,} of {base["tp"] + base["fn"]:,}</b> labeled frauds (recall {base["recall"]:.0%}); only '
        f'{base["precision"]:.2%} of their flags are fraud. PaySim fraud is not unusually large or repeated, so we '
        'looked at what it does look like.</li></ul>', unsafe_allow_html=True)

    obs = results.get("observations") or {}
    if obs.get("rules"):
        where = "of the training days (odd days)" if obs.get("split") == "train" else "of the whole ledger"
        section("Step 2 · What fraud looks like",
                f"We compared the {obs.get('fraud_rows', 0):,} fraud rows with the {obs.get('normal_rows', 0):,} "
                f"normal rows {where}. Strong, clean differences became the engine's checks. The test days (even "
                "days) were not looked at.")
        body = ""
        for o in obs["rules"]:
            rule = RULE_BY_ID.get(o["id"], {})
            lift = o["fraud_share"] / o["normal_share"] if o["normal_share"] else float("inf")
            body += (f'<tr><td><b>{esc(rule.get("title", o["id"]))}</b><br><span class="muted">'
                     f'{esc(rule.get("plain", ""))}</span></td>'
                     f'<td class="num">{o["fraud_share"]:.1%}</td>'
                     f'<td class="num">{share_text(o["normal_share"], obs.get("normal_rows", 0))}</td>'
                     f'<td class="num">{"∞" if lift == float("inf") else f"{lift:,.0f}×"}</td>'
                     f'<td>{esc(ENGINE_USE.get(o["id"], ""))}</td></tr>')
        st.markdown('<table class="qc obs"><tr><th>Observation</th><th style="text-align:right">of fraud rows</th>'
                    '<th style="text-align:right">of normal rows</th><th style="text-align:right">ratio</th>'
                    '<th>In the engine?</th></tr>' + body + "</table>", unsafe_allow_html=True)

    eng = results.get("fraud_engine") or {}
    c = engine_scores(results)
    if not c:
        st.caption("This results file was made before the train/test split. Run ./run_analysis.sh again to score "
                   "the engine on the test days.")
        return
    routes = (eng.get("by_split") or {}).get("test") or {}
    section("Step 3 · The fraud engine",
            "Every transaction goes through the same steps, top to bottom, and leaves at the first step that decides. "
            "Counts are for the test days.")
    flow = ""
    for i, route in enumerate(ENGINE_ROUTES):
        r = routes.get(route["id"]) or {"rows": 0, "fraud": 0}
        alert = route["decision"] == "alert"
        flow += (f'<div class="eng-step {"alert" if alert else "clear"}"><div class="eng-head"><b>{esc(route["step"])}</b>'
                 f'<span class="eng-tag">{"FRAUD ALERT" if alert else "CLEAR"}</span></div>'
                 f'<p>{esc(route["text"])}</p><div class="eng-count"><span><b>{r["rows"]:,}</b> transactions</span>'
                 f'<span><b>{r["fraud"]:,}</b> of them isFraud</span></div></div>')
        if i < len(ENGINE_ROUTES) - 1:
            flow += '<div class="eng-arrow">↓ otherwise</div>'
    st.markdown(f'<div class="engine">{flow}</div>', unsafe_allow_html=True)
    with st.expander("The engine as code", icon=":material/code:"):
        st.code('route = (\n'
                '    "cleared_type"   if type not in (TRANSFER, CASH_OUT) else\n'
                f'    "alert_drain"    if oldbalanceOrg > 0 and 0 <= oldbalanceOrg - amount <= {DRAIN_LEFT_MAX} * oldbalanceOrg else\n'
                '    "alert_pass"     if (step, amount) occurs as both a TRANSFER and a CASH_OUT else\n'
                '    "cleared_checks"\n)\n'
                'fraud_alert = route.startswith("alert")', language="python")

    section("Step 4 · Final metrics, on the test days",
            f"One decision per transaction (alert or clear) for the {c['n']:,} transactions of the even days, which "
            "were not used to choose the checks, compared with isFraud.")
    left, right = st.columns([1, 1.3], gap="large")
    with left:
        st.markdown(
            '<table class="qc cm"><tr><th></th><th>Alert</th><th>Clear</th></tr>'
            f'<tr><th>isFraud = 1</th><td class="tp">TP · caught<br><b>{c["tp"]:,}</b></td>'
            f'<td class="fn">FN · missed<br><b>{c["fn"]:,}</b></td></tr>'
            f'<tr><th>isFraud = 0</th><td class="fp">FP · false alarm<br><b>{c["fp"]:,}</b></td>'
            f'<td class="tn">TN<br><b>{c["tn"]:,}</b></td></tr></table>', unsafe_allow_html=True)
    with right:
        kpi_cards([
            ("Precision", f"{c['precision']:.1%}", "of alerts are real fraud", True),
            ("Recall", f"{c['recall']:.2%}", "of fraud is caught", False),
            ("F1", f"{c['f1']:.3f}", "precision–recall balance", False),
            ("FNR", f"{c['fnr']:.2%}", f"{c['fn']:,} frauds missed", False),
        ])
        kpi_cards([
            ("F2", f"{c['f2']:.3f}", "recall counted twice", False),
            ("FPR", f"{c['fpr']:.3%}", alarms(c["fp"]), False),
            ("Accuracy", f"{c['accuracy']:.2%}", "misleading with rare fraud", False),
        ])
    train, every = engine_scores(results, "train"), engine_scores(results, None)
    if train and every:
        st.markdown(
            '<table class="qc"><tr><th>Days</th><th style="text-align:right">Transactions</th>'
            '<th style="text-align:right">Precision</th><th style="text-align:right">Recall</th>'
            '<th style="text-align:right">F1</th></tr>'
            + "".join(f'<tr><td>{label}</td><td class="num">{m["n"]:,}</td><td class="num">{m["precision"]:.1%}</td>'
                      f'<td class="num">{m["recall"]:.2%}</td><td class="num">{m["f1"]:.3f}</td></tr>'
                      for label, m in (("<b>Test · even days (the score)</b>", c),
                                       ("Training · odd days (rules chosen here)", train),
                                       ("All days", every)))
            + "</table>", unsafe_allow_html=True)
        st.caption("If the test score were much lower than the training score, the checks would be fitted to the "
                   "days they were chosen on. Similar scores mean they carry over to days they never saw.")
    with st.expander("What each measure means", icon=":material/help:"):
        st.markdown(
            '<ul class="findings">'
            '<li><b>TP</b> fraud we alerted · <b>FN</b> fraud we cleared (missed) · <b>FP</b> normal transaction '
            'we alerted (false alarm) · <b>TN</b> normal transaction we cleared.</li>'
            '<li><b>Precision</b> = TP / (TP + FP) · <b>Recall</b> = TP / (TP + FN) · <b>FNR</b> = 1 − recall · '
            '<b>FPR</b> = FP / (FP + TN).</li>'
            '<li><b>F1</b> weighs precision and recall equally; <b>F2</b> weighs recall twice, because for a bank a '
            'missed fraud costs more than a false alarm.</li>'
            f'<li><b>Accuracy</b> is high for any engine here: only {fraud / n:.2%} of transactions are fraud, so '
            'clearing everything would already score above 99.8%.</li></ul>', unsafe_allow_html=True)
    st.markdown(
        '<ul class="findings">'
        f'<li><b>About {c["precision"] * 10:.0f} in 10 alerts are real fraud</b> and only {c["fn"]:,} of '
        f'{c["tp"] + c["fn"]:,} test-day frauds slip through (FNR {c["fnr"]:.2%}). Missed fraud is what a bank fears most, so the engine is '
        'tuned for recall and accepts some false alarms.</li></ul>', unsafe_allow_html=True)

    section("Step 5 · Can these scores be trusted?", "These are the checks we ran.")
    st.markdown(
        '<ul class="findings">'
        '<li><b>Scored on unseen days.</b> The checks were chosen by looking at fraud on the odd simulated days. '
        'The scores above come only from the even days. We alternate days rather than take the first half, '
        'because PaySim\'s normal traffic almost stops after day 17 while fraud continues, which would leave a '
        'test set that is mostly fraud.</li>'
        '<li><b>No label leak.</b> The engine only uses what a bank knows when the payment happens: type, amount, '
        'the sender\'s balance before, and other payments in the same hour. It never reads isFraud or PaySim\'s '
        'isFlaggedFraud.</li>'
        f'<li><b>No exact matching.</b> Check A allows the sender to keep up to {DRAIN_LEFT_MAX:.1%} of the balance '
        'instead of matching it to the cent. The exact version scored a perfect 100% precision, which only happens '
        'on simulated data; the margin gives up some precision for a check that would survive real data.</li>'
        '<li><b>Computed twice.</b> A separate pandas script recomputed every check on the raw CSV and matched Spark '
        'exactly.</li>'
        '<li class="warn"><b>Still a simulator.</b> PaySim scripts fraud as "empty the account, pass the money '
        'through a mule, cash out". Real fraud is more varied, so expect lower scores on real bank data.</li></ul>',
        unsafe_allow_html=True)

    p99 = (results.get("thresholds") or {}).get("p99_by_type") or {}
    missed, wrong = eng.get("missed") or [], eng.get("false_alarms") or []
    if missed or wrong:
        section("Where the engine is wrong", "Real transactions from the test days of the Spark output.")
        t1, t2 = st.tabs([f"Missed fraud ({c['fn']:,})", f"False alarms (sample of {len(wrong)})"])
        with t1:
            if missed:
                rule_table(missed, p99, f"eng_missed_{IN_PROJECT[0]}", height=300)
        with t2:
            if wrong:
                rule_table(wrong, p99, f"eng_fp_{IN_PROJECT[0]}", height=300)


def observed_conclusion(results):
    c = engine_scores(results)
    if not c:
        return ""
    return (f'<li><b>A two-check fraud engine catches almost all labeled fraud</b>: every transaction passes a type '
            f'check, then "account almost emptied", then "pass-through". Final result on the test days, which were '
            f'not used to choose the checks: precision {c["precision"]:.1%}, '
            f'recall {c["recall"]:.2%}, F1 {c["f1"]:.3f}, FNR {c["fnr"]:.2%}. It follows how PaySim scripts fraud, so '
            'real bank data would score lower.</li>')


def _sample(results, rule=None):
    rows = results.get("flagged") or []
    if rule and rule != "all":
        rows = [row for row in rows if rule in (row.get("rules") or [])]
    return rows


RULE_SHORT = {rule["id"]: f"Rule {i}" for i, rule in enumerate(RULES, 1)}
RULE_HELP = {"large_amount": "Large amount", "burst": "Burst into one account in one hour",
             "frequent_transfer": "5+ transfers into one account in a day", "account_drain": "Sender's whole balance moved out",
             "pass_through": "Same amount transferred and cashed out in the same hour"}


def why_flagged(row, p99):
    """Plain reason for each rule that fired on one row (or why none fired)."""
    line = float(p99.get(row["type"], 0))
    other = "CASH_OUT" if row["type"] == "TRANSFER" else "TRANSFER"
    reasons = {
        "large_amount": lambda: f"Rule 1: {row['amount']:,.0f} is above the {row['type']} line {line:,.0f}",
        "burst": lambda: f"Rule 2: receiver got {row['nInHour']} transactions in this hour",
        "frequent_transfer": lambda: f"Rule 3: receiver got {row['transfersInDay']} transfers this day",
        "account_drain": lambda: (f"Rule 4: sender had {row['oldbalanceOrg']:,.0f} and kept "
                                  f"{max(row['oldbalanceOrg'] - row['amount'], 0):,.0f}"),
        "pass_through": lambda: f"Rule 5: a {other} of the same amount happened in the same hour",
    }
    out = [reasons[r]() for r in RULE_SHORT if r in row["rules"]]
    if not out:
        out.append(f"No rule: {row['amount']:,.0f} is below the {row['type']} line {line:,.0f}; receiver got "
                   f"{row['nInHour']} in this hour"
                   + (f"; sender kept {row['oldbalanceOrg'] - row['amount']:,.0f} of {row['oldbalanceOrg']:,.0f}"
                      if row.get("oldbalanceOrg") else "; sender balance was 0"))
    return " · ".join(out)


def rule_table(rows, p99, key, height=360):
    frame = pd.DataFrame(rows)
    frame["when"] = frame.apply(lambda r: f"Day {int(r['day'])} · {int(r['hour']):02d}:00", axis=1)
    for rid, name in RULE_SHORT.items():
        frame[name] = frame["rules"].map(lambda names, rid=rid: rid in names)
    frame["why"] = frame.apply(lambda r: why_flagged(r, p99), axis=1)
    frame["isFraud"] = frame["datasetFraudLabel"].astype(bool)
    config = {
        "when": st.column_config.TextColumn("When"),
        "type": st.column_config.TextColumn("Type"),
        "amount": st.column_config.NumberColumn("Amount", format="localized"),
        "nameDest": st.column_config.TextColumn("Receiver", width="small"),
        "isFraud": st.column_config.CheckboxColumn("isFraud", help="The dataset's own label"),
        "why": st.column_config.TextColumn("Why", width="large"),
    }
    config.update({name: st.column_config.CheckboxColumn(name.replace("Rule ", "R"), help=RULE_HELP.get(rid))
                   for rid, name in RULE_SHORT.items()})
    st.dataframe(frame[["when", "type", "amount", *RULE_SHORT.values(), "isFraud", "why", "nameDest"]],
                 hide_index=True, use_container_width=True, height=height, key=key, column_config=config)


def render_rule_breakdown(results, key):
    """Which rule (or rule combination) flagged which transactions, with the isFraud label next to it."""
    p99 = ((results or {}).get("thresholds") or {}).get("p99_by_type") or {}
    mix = (results or {}).get("rule_mix") or []
    if mix:
        section("Which rules flagged how many transactions",
                "Every combination of rules that occurs, counted by Spark over all rows. ✓ = the rule fired.")
        combos = {}
        for m in mix:                                    # merge training and test days
            combo = tuple(bool(m.get(r)) for r in RULE_SHORT)
            row = combos.setdefault(combo, {"rows": 0, "fraud": 0})
            row["rows"] += m["rows"]
            row["fraud"] += m["fraud"]
        items = sorted(combos.items(), key=lambda kv: (not any(kv[0]), -kv[1]["rows"]))
        tick = lambda v: '<td class="tick">✓</td>' if v else '<td class="tick off">·</td>'  # noqa: E731
        body = ""
        for combo, m in items:
            names = [name for on, name in zip(combo, RULE_SHORT.values()) if on]
            label = "No rule" if not names else names[0] + " only" if len(names) == 1 else " + ".join(names)
            cls = ' class="none"' if not names else ""
            body += (f'<tr{cls}><td><b>{label}</b></td>{"".join(tick(v) for v in combo)}'
                     f'<td class="num">{m["rows"]:,}</td><td class="num">{m["fraud"]:,}</td>'
                     f'<td class="num">{m["fraud"] / m["rows"] if m["rows"] else 0:.2%}</td></tr>')
        heads = "".join(f"<th>{name.replace('Rule ', 'R')}</th>" for name in RULE_SHORT.values())
        st.markdown('<div class="scroll-x mix-wrap"><table class="qc mix"><tr><th style="text-align:left">Flagged by</th>'
                    + heads + '<th style="text-align:right">Transactions</th><th style="text-align:right">of them '
                    'isFraud</th><th style="text-align:right">isFraud rate</th></tr>' + body + "</table></div>",
                    unsafe_allow_html=True)
        st.caption("The last row is everything no rule flagged. Each transaction appears in exactly one row.")
    rows = (results or {}).get("flagged") or []
    if not rows:
        return
    section("Flagged transactions, rule by rule",
            "Real rows from the Spark output. The Why column shows the numbers that made each rule fire.")
    c1, c2 = st.columns([3, 1], gap="large")
    with c1:
        pick = st.radio("Show", ["All", *RULE_SHORT.values()], horizontal=True, key=f"mixpick_{key}")
    with c2:
        only = st.toggle("Only rows marked isFraud", key=f"mixfraud_{key}")
    rid = {v: k for k, v in RULE_SHORT.items()}.get(pick)
    rows = [r for r in rows if (not rid or rid in r["rules"]) and (not only or r["datasetFraudLabel"])]
    if not rows:
        st.caption("No sample rows match.")
        return
    st.caption(f"{len(rows):,} rows shown (a sample: the largest amounts, the biggest bursts and repeats, "
               "emptied accounts, pass-throughs, and flagged rows that carry the isFraud label).")
    rule_table(rows, p99, f"mixtable_{key}")


def render_flagged(results, key):
    report_head("Flagged sample", ["Highest amounts, plus bursts and repeated transfers"])
    rule = st.selectbox("Rule", ["all", *[r["id"] for r in RULES]],
                        format_func=lambda r: "All rules" if r == "all" else RULE_BY_ID.get(r, {}).get("title", r),
                        key=f"rule_{key}")
    kind = st.selectbox("Type", ["all"] + sorted({row["type"] for row in results.get("flagged") or []}),
                        key=f"type_{key}")
    query = st.text_input("Account", placeholder="Search an account id", key=f"q_{key}")
    rows = _sample(results, rule)
    if kind != "all":
        rows = [row for row in rows if row["type"] == kind]
    if query.strip():
        needle = query.strip().lower()
        rows = [row for row in rows if needle in f"{row['nameOrig']} {row['nameDest']}".lower()]
    frame = pd.DataFrame(rows)
    if not len(frame):
        st.caption("No sample rows match that filter.")
        return
    frame["when"] = frame.apply(lambda r: f"D{int(r['day']):02d} · {int(r['hour']):02d}:00", axis=1)
    frame["rules"] = frame["rules"].map(lambda names: ", ".join(RULE_BY_ID.get(n, {}).get("title", n) for n in names))
    st.caption(f"{len(frame):,} rows in this sample. Counts in the other reports are from the whole extract.")
    st.dataframe(frame[["when", "type", "amount", "nameOrig", "nameDest", "rules", "datasetFraudLabel"]],
                 hide_index=True, use_container_width=True,
                 column_config={"amount": st.column_config.NumberColumn(format="%.2f"),
                                "datasetFraudLabel": st.column_config.NumberColumn("isFraud label", format="%d")})


CLEAN_STEPS = [
    ("missing_account", "Missing account id", "nameOrig or nameDest is empty",
     'filter(col("nameOrig").isNotNull() & col("nameDest").isNotNull())'),
    ("bad_step", "Bad step", "step is empty or outside 1–744 (31 days × 24 hours)",
     'filter(col("step").between(1, 744))'),
    ("bad_type", "Unknown type", "type is not CASH_IN, CASH_OUT, DEBIT, PAYMENT or TRANSFER",
     'filter(col("type").isin(TYPES))'),
    ("non_positive_amount", "Zero or negative amount", "a payment of 0 or less is not a real transaction",
     'filter(col("amount") > 0)'),
    ("duplicates", "Exact duplicates", "the same row twice is counted once",
     "dropDuplicates()"),
]


def render_cleaning(results):
    """How PySpark read, cleaned and processed the file. Every count is from the Spark run."""
    meta, c = results.get("meta") or {}, results.get("cleaning") or {}
    engine = "Spark " + str(meta.get("spark_version") or "") if meta.get("engine") == "spark" else "Pandas preview"
    report_head("How PySpark cleaned and processed the data",
                [engine, f"{meta.get('partitions') or '–'} partitions", f"{meta.get('cores') or '–'} local cores"])
    raw, kept = int(c.get("raw") or 0), int(c.get("kept") or 0)
    kpi_cards([
        ("Rows read", f"{raw:,}", f"{(meta.get('file_bytes') or 0) / 1e6:,.0f} MB CSV", True),
        ("Rows removed", f"{raw - kept:,}", f"{(raw - kept) / raw if raw else 0:.4%} of the file", False),
        ("Rows kept", f"{kept:,}", "go into every report", False),
        ("Spark job", f"{meta.get('runtime_sec', 0)} s", f"driver memory {meta.get('driver_memory') or '–'}", False),
    ])
    section("Pipeline", "One Spark job on this computer (local[*]); nothing is uploaded")
    steps = [("Read", "CSV with a fixed schema (no type guessing), split into partitions"),
             ("Clean", "5 filters below, each counted"),
             ("Derive", "day and hour from step; persist in memory and disk"),
             ("Rules", "99th percentile per type, receiver counts per hour / day, 3 joins"),
             ("Aggregate", "totals, types, hours, days, rule hits, isFraud comparison"),
             ("Write", "results.json, flagged_sample.csv, sample_pool.csv")]
    st.markdown('<div class="path">' + "".join(
        f'<span class="step"><b>{i}</b>{esc(name)} · {esc(what)}</span>' for i, (name, what) in enumerate(steps, 1))
        + "</div>", unsafe_allow_html=True)
    section("Cleaning steps", "In order. Each row shows what the filter removed and what was left")
    left, body = raw, ""
    for key, name, why, code in CLEAN_STEPS:
        removed = int(c.get(key) or 0)
        left -= removed
        level = "warn" if removed else "ok"
        body += (f'<tr><td><span class="badge {level}">{removed:,} removed</span></td><td><b>{esc(name)}</b><br>'
                 f'<span style="color:var(--muted)">{esc(why)}</span></td><td><code>{esc(code)}</code></td>'
                 f'<td class="num">{left:,}</td></tr>')
    st.markdown('<table class="qc"><tr><th></th><th>Step</th><th>PySpark</th><th style="text-align:right">Rows left</th></tr>'
                + body + "</table>", unsafe_allow_html=True)
    section("Schema", "Declared up front, so Spark does not scan the file to guess types")
    st.code("step INT              type STRING          amount DOUBLE\n"
            "nameOrig STRING       oldbalanceOrg DOUBLE newbalanceOrig DOUBLE\n"
            "nameDest STRING       oldbalanceDest DOUBLE newbalanceDest DOUBLE\n"
            "isFraud INT           isFlaggedFraud INT", language="text")
    breaks = int((results.get("kpis") or {}).get("ledger_breaks") or 0)
    st.markdown(
        '<ul class="findings"><li>Text columns are trimmed, empty strings become null, and type is upper-cased '
        'before the filters run.</li>'
        f'<li class="warn"><b>{breaks:,}</b> kept rows have a sender balance that does not add up '
        '(old balance − amount ≠ new balance). This is a known PaySim quirk, so these rows are kept and '
        'reported as a data-quality note, not removed.</li></ul>', unsafe_allow_html=True)
    render_spark_vs_mapreduce(results)


def load_mapreduce():
    if not MR_RESULTS.exists():
        return None
    try:
        data = json.loads(MR_RESULTS.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return None if data.get("partial") else data


def render_spark_vs_mapreduce(results):
    """The same pipeline as classic MapReduce jobs, measured on the same file, and why we kept Spark."""
    mr = load_mapreduce()
    if not mr:
        return
    meta, check = results.get("meta") or {}, mr.get("check") or {}
    spark_sec, mr_sec = float(meta.get("runtime_sec") or 0), float(mr.get("total_seconds") or 0)
    section("Why Spark and not MapReduce",
            "We wrote the same pipeline as classic MapReduce jobs and ran both on the full file on this computer.")
    kpi_cards([
        ("Spark", f"{spark_sec:,.0f} s", "1 job, every report included", True),
        ("MapReduce", f"{mr_sec:,.0f} s", f"{len(mr['jobs'])} chained jobs, rules and scores only", False),
        ("Job output written", f"{mr['written_bytes'] / 1e9:,.1f} GB",
         "MapReduce, the full table after every job", False),
        ("Same results", "Yes" if check.get("all") else "No",
         "every count checked against Spark" if check.get("all") else "see the check below", False),
    ])
    body = "".join(
        f'<tr><td><b>{i}</b></td><td><b>{esc(j["name"])}</b><br><span class="muted">{esc(j["what"])}</span></td>'
        f'<td class="num">{j["seconds"]:,.0f} s</td><td class="num">{j["read_bytes"] / 1e6:,.0f} MB</td>'
        f'<td class="num">{j["written_bytes"] / 1e6:,.0f} MB</td></tr>' for i, j in enumerate(mr["jobs"], 1))
    st.markdown('<table class="qc"><tr><th></th><th>MapReduce job</th><th style="text-align:right">Time</th>'
                '<th style="text-align:right">Read</th><th style="text-align:right">Written</th></tr>'
                + body + "</table>", unsafe_allow_html=True)
    st.markdown(
        '<ul class="findings">'
        '<li><b>One program instead of a chain.</b> MapReduce can only group data one way per job, so Rules 2, 3 '
        'and 5 each need their own job, and every job reads, parses and rewrites all rows on disk. Spark plans the '
        'whole pipeline at once: it shuffles only what each grouping needs, keeps the cleaned table cached, and '
        'never writes the full table out between steps.</li>'
        '<li><b>Same answers.</b> Both give the same cleaned rows, the same Rule 1 limits, the same count for '
        'every rule combination and the same fraud-engine scores, so the choice is about speed and effort, not '
        'about results.</li>'
        '<li><b>Less plumbing.</b> Each MapReduce job passes rows as text and parses them again; in '
        'Spark the same steps are a few DataFrame lines with a declared schema.</li>'
        '<li class="warn"><b>A fair caveat.</b> Our MapReduce jobs run in Python with mrjob\'s local runner '
        '(Hadoop\'s model on one machine), while Spark runs on the JVM, so part of the time gap is the language. '
        'The structural difference, six disk-bound jobs against one in-memory plan, holds on a cluster too.</li>'
        '</ul>', unsafe_allow_html=True)
    if check.get("available") and not check.get("all"):
        st.caption("Check against Spark: " + ", ".join(f"{k} {'ok' if check.get(k) else 'differs'}"
                                                      for k in ("cleaning", "p99", "rule_mix", "engine")))
    st.caption(f"MapReduce run {mr.get('generated_at', '')} · {mr.get('runner', '')} · {mr.get('cores', '–')} cores. "
               "Run it with ./run_mapreduce.sh.")


def _rule_example(results, rule_id):
    """One real flagged row for the rule, described in words."""
    rows = [r for r in (results or {}).get("flagged") or [] if rule_id in (r.get("rules") or [])]
    if not rows:
        return ""
    if rule_id == "large_amount":
        r = rows[0]
        p99 = ((results.get("thresholds") or {}).get("p99_by_type") or {}).get(r["type"], 0)
        return (f"Example: a {r['type']} of <b>{r['amount']:,.2f}</b> on day {r['day']} at {r['hour']:02d}:00. "
                f"The 99th percentile for {r['type']} is {p99:,.2f}, so it is flagged.")
    if rule_id == "burst":
        r = max(rows, key=lambda x: x.get("nInHour") or 0)
        return (f"Example: account <b>{esc(r['nameDest'])}</b> received <b>{r['nInHour']}</b> transactions on day "
                f"{r['day']} between {r['hour']:02d}:00 and {r['hour']:02d}:59. All of them are flagged.")
    if rule_id == "pass_through":
        r = rows[0]
        return f"Example: {esc(why_flagged(r, {}).split(' · ')[-1])} — a {r['type']} of <b>{r['amount']:,.2f}</b> on day {r['day']}."
    if rule_id == "account_drain":
        r = rows[0]
        return (f"Example: on day {r['day']} at {r['hour']:02d}:00 a {r['type']} of <b>{r['amount']:,.2f}</b> left an "
                f"account that held exactly {r['oldbalanceOrg']:,.2f}. Its balance after: {r['newbalanceOrig']:,.2f}.")
    r = max(rows, key=lambda x: x.get("transfersInDay") or 0)
    return (f"Example: account <b>{esc(r['nameDest'])}</b> received <b>{r['transfersInDay']}</b> transfers on day "
            f"{r['day']}. All of those transfers are flagged.")


def render_rules(results):
    report_head("The five rules", ["Rules 1–3 set before looking at isFraud", "Rules 4–5 from observing fraud"])
    st.markdown(
        '<ul class="findings"><li>Each rule asks one yes/no question about a transaction. A transaction is '
        '<b>potentially unusual</b> if at least one rule says yes. Rules 1–3 were set without the isFraud column '
        'and are the baseline. Rules 4–5 come from comparing fraud and normal rows on the odd simulated days; they '
        'are the two checks of the fraud engine, which is scored on the even days.</li></ul>',
        unsafe_allow_html=True)
    live = {row["id"]: row for row in (results or {}).get("rules") or []}
    tones = {"large_amount": "#A84858", "burst": "#306070", "frequent_transfer": "#1E3A4C", "account_drain": "#5C4A78",
             "pass_through": "#2F6B4F"}
    for rule in RULES:
        hit = live.get(rule["id"]) or {}
        who = "receiving accounts" if rule["id"] in ("burst", "frequent_transfer") else "senders"
        example = _rule_example(results, rule["id"])
        st.markdown(
            f'<div class="rule-box" style="--tone:{tones.get(rule["id"], "#306070")}">'
            f'<div class="rule-top"><b>{esc(rule["title"])}</b><span>{esc(rule["question"])}</span></div>'
            f'<div class="rule-row"><span>In plain words</span><div>{esc(rule["plain"])}</div></div>'
            f'<div class="rule-row"><span>Exact definition</span><div>{esc(rule["definition"])}'
            f'<div class="rule-code">{"<br>".join(esc(line) for line in rule["code"].splitlines())}</div></div></div>'
            f'<div class="rule-row"><span>Why this threshold</span><div>{esc(rule["why"])}</div></div>'
            + (f'<div class="rule-row"><span>Real example</span><div>{example}</div></div>' if example else "")
            + (f'<div class="rule-row"><span>Result</span><div><b>{hit.get("transactions", 0):,}</b> transactions '
               f'flagged, <b>{hit.get("accounts", 0):,}</b> {who}, <b>{hit.get("label_overlap", 0):,}</b> of them '
               f'also marked isFraud in the file.</div></div>' if hit else "")
            + "</div>", unsafe_allow_html=True)
    p99 = ((results or {}).get("thresholds") or {}).get("p99_by_type") or {}
    if p99:
        section("Rule 1: the 99th-percentile line for each type",
                "A transaction above its type's line is a large amount. The lines are measured on the training days.")
        st.markdown('<table class="qc"><tr><th>Type</th><th style="text-align:right">99th percentile of amount</th></tr>'
                    + "".join(f'<tr><td><b>{esc(t)}</b></td><td class="num">{v:,.2f}</td></tr>'
                              for t, v in p99.items()) + "</table>", unsafe_allow_html=True)
    st.caption("Thresholds live in lib/python/paysim_analyst/rules.py and are imported by the Spark job.")


def render_code():
    report_head("Project code", ["Evidence for the local analysis", f"Library {__version__}"])
    st.markdown("The Spark program is the full job. The preview script is what filled the reports if Java is not installed yet. "
                "This page only asks questions and draws them.")
    tabs = st.tabs([label for _, label, _ in EVIDENCE])
    for tab, (rel, _label, lang) in zip(tabs, EVIDENCE):
        path = ROOT / rel
        with tab:
            if not path.exists():
                st.caption(f"Missing {rel}")
                continue
            text = path.read_text(encoding="utf-8")
            st.caption(f"{rel} · {text.count(chr(10)) + 1} lines")
            kw = {"language": lang}
            if _has(st.code, "line_numbers"):
                kw["line_numbers"] = True
            st.code(text, **kw)


def render_waiting():
    report_head("Ledger not profiled yet", ["Local only", "No upload"])
    st.markdown(
        f"The questions are ready. The counts are not, until a profile exists at `data/output/results.json`.\n\n"
        f"1. Put the PaySim CSV at `data/raw/paysim.csv` "
        f"([dataset]({DATASET_URL})).\n"
        f"2. Preview the rows already on disk: `.venv/bin/python src/profile_local.py`\n"
        f"3. Full job, once Java 17 is installed: `./run_analysis.sh`\n"
        f"4. Ask the question again."
    )


def render_drawn_sample(rows, key, results=None):
    report_head("Ledger sample", ["Drawn on this computer", "isFraud is the file's label"])
    frame = pd.DataFrame(rows or [])
    if not len(frame):
        st.caption("No rows were drawn.")
        return
    marked = int(frame["isFraud"].sum())
    for col in ("rule_large", "rule_burst", "rule_frequent", "rule_drain", "rule_pass", "isFraud"):
        if col in frame:
            frame[col] = frame[col].astype(bool)
    st.caption(f"{len(frame):,} rows. {marked:,} are marked isFraud in the file. "
               "Account ids are not shown.")
    st.dataframe(frame, hide_index=True, use_container_width=True,
                 column_config={"amount": st.column_config.NumberColumn(format="%.2f"),
                                "rule_large": st.column_config.CheckboxColumn("Rule 1", help="Large amount"),
                                "rule_burst": st.column_config.CheckboxColumn("Rule 2", help="Burst into one account in one hour"),
                                "rule_frequent": st.column_config.CheckboxColumn("Rule 3", help="5+ transfers into one account in a day"),
                                "rule_drain": st.column_config.CheckboxColumn("Rule 4", help="Sender's whole balance moved out"),
                                "rule_pass": st.column_config.CheckboxColumn("Rule 5", help="Same amount transferred and cashed out in the hour"),
                                "engine": st.column_config.TextColumn("Engine", help="Fraud engine decision: alert or clear"),
                                "isFraud": st.column_config.CheckboxColumn("isFraud", help="The dataset's own label"),
                                "step": st.column_config.NumberColumn(format="%d")})
    ui_download("Download sample", frame.to_csv(index=False).encode(), "paysim_sample.csv", f"dl_sample_{key}")
    render_sample_insights(rows, results, key)


def render_sample_insights(rows, results, key):
    ins = sample_insights(rows, results)
    if not ins:
        return
    section("Insights about this sample", "Computed by code from the rows above")
    kpi_cards([
        ("Rows", f"{ins['rows']:,}", f"days {ins['days'][0]}–{ins['days'][1]}", True),
        ("Marked isFraud", f"{ins['fraud']:,}", f"{ins['fraud_share']:.1%} of the sample", False),
        ("Total amount", money(ins["amount_total"]), f"median {ins['amount_median']:,.0f}", False),
        ("Above Rule 1 line", f"{ins['large']:,}", f"{ins['large'] / ins['rows']:.0%} of the sample", False),
    ])
    st.markdown('<ul class="findings">' + "".join(f"<li>{t}</li>" for t in sample_findings(ins)) + "</ul>",
                unsafe_allow_html=True)
    types = pd.DataFrame(ins["types"])
    c1, c2 = st.columns(2, gap="large")
    with c1:
        section("Rows by type")
        st.altair_chart(hbar(types, "type", "rows", title="Rows"), use_container_width=True)
    with c2:
        section("Share of the sample's value, by type")
        st.altair_chart(hbar(types, "type", "value_share", lambda v: f"{v:.1%}", ".0%", "Share of value"),
                        use_container_width=True)
    c1, c2 = st.columns(2, gap="large")
    with c1:
        section("Rows by amount")
        bins = pd.DataFrame(ins["bins"])
        st.altair_chart(hbar(bins, "label", "rows", sort=list(bins["label"]), title="Rows"), use_container_width=True)
    with c2:
        section("Rows by simulated hour", "Busiest hour highlighted")
        st.altair_chart(columns(pd.DataFrame(ins["hours"]), "hour", "rows", "Hour", "hour", ins["peak_hour"]),
                        use_container_width=True)


# The Spark that already ran for each report. The chat reads the saved result; it does not run this again.
SPARK_FOR = {
    "overview": '''frame = frame.filter(col("amount") > 0).dropDuplicates()
totals = frame.agg(
    count("*").alias("n"),
    sum("amount").alias("amount"),
    countDistinct("nameOrig").alias("origins"),
)''',
    "types": '''frame.groupBy("type").agg(
    count("*").alias("count"),
    sum("amount").alias("amount"),
    avg("amount").alias("avg"),
)''',
    "large": '''stats = frame.groupBy("type").agg(expr("percentile(amount, 0.99)").alias("p99"))
flagged = frame.join(stats, "type")
flagged = flagged.withColumn("rule_large", col("amount") > col("p99"))''',
    "frequent": '''customer = col("nameDest").startswith("C")      # merchants (M...) are skipped
per_hour = (frame.filter(customer)
            .groupBy("nameDest", "step").agg(count("*").alias("n_in_hour")))
per_day = (frame.filter(customer & (col("type") == "TRANSFER"))
           .groupBy("nameDest", "day")
           .agg(count("*").alias("transfers_in_day")))
flagged = frame.join(per_hour, ["nameDest", "step"], "left").join(per_day, ["nameDest", "day"], "left")
rule_burst = coalesce(col("n_in_hour"), lit(0)) >= 3
rule_frequent = (col("type") == "TRANSFER") & (coalesce(col("transfers_in_day"), lit(0)) >= 5)''',
    "labels": '''yes = lambda cond: sum(when(cond, 1).otherwise(0))
frame.agg(
    yes(col("isFraud") == 1).alias("fraud_n"),
    yes(col("is_unusual") & (col("isFraud") == 1)).alias("overlap"),
)''',
    "flagged": '''large = flagged.filter("rule_large").orderBy(desc("amount")).limit(200)
burst = flagged.filter("rule_burst AND NOT rule_large").limit(80)
freq = flagged.filter("rule_frequent AND NOT rule_large").limit(80)
sample = large.unionByName(burst).unionByName(freq)''',
    "rules": '''rule_large = col("amount") > col("p99")          # inside each type
rule_burst = col("n_in_hour") >= 3               # same receiving account, same step (hour)
rule_frequent = ((col("type") == "TRANSFER")
                 & (col("transfers_in_day") >= 5))  # same receiving account, same day
rule_drain = (col("type").isin(OUTGOING) & (col("oldbalanceOrg") > 0)
              & (abs(col("amount") - col("oldbalanceOrg")) <= 0.01))  # whole balance moved out''',
    "cleaning": '''frame = spark.read.csv("data/raw/paysim.csv", header=True, schema=schema, mode="PERMISSIVE")
frame = frame.withColumn("type", upper(trim(col("type"))))           # normalise text
frame = frame.filter(col("nameOrig").isNotNull() & col("nameDest").isNotNull())
frame = frame.filter(col("step").between(1, 744))                   # 744 hours = 31 days
frame = frame.filter(col("type").isin(TYPES))
frame = frame.filter(col("amount") > 0)
frame = frame.dropDuplicates()
frame = frame.withColumn("day", ((col("step") - 1) / 24).cast("int") + 1)
frame = frame.withColumn("hour", ((col("step") - 1) % 24).cast("int"))
frame = frame.persist(StorageLevel.MEMORY_AND_DISK)''',
    "drawn_sample": '''# One pass over data/raw/paysim.csv. Account ids are not kept.
# The Spark job keeps every isFraud row plus a uniform random sample of the rest
# in data/output/sample_pool.csv. The chat draws from that pool. Account ids are not kept.
pool = (flagged.filter(col("isFraud") == 1)
        .unionByName(flagged.filter(col("isFraud") == 0).sample(fraction=f, seed=4836)))''',
}


def show_job(kind):
    code = SPARK_FOR.get(kind)
    if not code:
        return
    with st.expander("Spark that produced this", icon=":material/code:"):
        st.caption("This already ran on the cleaned ledger. The chat reads the saved result and does not run it again.")
        st.code(code, language="python")


def render_report(kind, results, key, sample=None):
    show_job(kind)
    if kind == "waiting":
        render_waiting()
    elif kind == "dashboard" and results:
        render_dashboard(results)
    elif kind == "overview" and results:
        render_overview(results, key)
    elif kind == "types" and results:
        render_types(results)
    elif kind == "large" and results:
        render_large(results)
    elif kind == "frequent" and results:
        render_frequent(results)
    elif kind == "labels" and results:
        render_labels(results)
    elif kind == "flagged" and results:
        render_flagged(results, key)
    elif kind == "rules":
        render_rules(results)
    elif kind == "cleaning" and results:
        render_cleaning(results)
    elif kind == "code":
        render_code()
    elif kind == "drawn_sample":
        render_drawn_sample(sample, key, results)


def handle(text):
    results = load_results()
    history = [item["content"] for item in ss.messages if item.get("role") == "user"][-6:]
    started = time.perf_counter()
    awaiting = next((m["content"] for m in reversed(ss.messages) if m.get("role") == "assistant"), "")
    if len(ss.messages) <= 1:
        awaiting = ""                                   # only the welcome message so far
    turned = run_turn(text, results, history, ss.active or "", ss.get("language") or "en", awaiting)
    elapsed = round(time.perf_counter() - started, 1)
    ss.language = turned.get("language") or ss.get("language") or "en"
    spent = turned.get("usage") or {}
    ss.usage["in"] += int(spent.get("in") or 0)
    ss.usage["out"] += int(spent.get("out") or 0)
    ss.usage["cost"] += float(spent.get("cost") or 0)
    ss.usage["calls"] += int(spent.get("calls") or 0)
    ss.usage["seconds"] += elapsed
    ss.usage["turns"] += 1
    ss.messages.append({"role": "user", "content": text})
    message = {
        "role": "assistant", "content": turned["reply"], "report": turned["report"],
        "seconds": elapsed,
    }
    if turned.get("sample"):
        message["sample"] = turned["sample"]
    ss.messages.append(message)
    ss.chips = turned["chips"]
    ss.active = turned["title"]
    if turned["title"] and turned["title"] not in ss.asked:
        ss.asked.append(turned["title"])
    save()


CHAPTERS = [("about", "The project"), ("data", "Data & PySpark cleaning"), ("rules", "The rules"),
            ("findings", "What we found"), ("label", "The fraud engine"), ("conclusion", "Conclusions"),
            ("team", "Team")]


def chapter(n, key, title, lead=""):
    st.markdown(
        f'<div class="chapter" id="ch-{key}"><span class="num">{n}</span><h2>{esc(title)}</h2></div>'
        + (f'<p class="lead">{lead}</p>' if lead else ""), unsafe_allow_html=True)


def verdict(flagged, why):
    cls, word = ("bad", "Flagged · potentially unusual") if flagged else ("ok", "Not flagged")
    st.markdown(f'<div class="verdict {cls}"><b>{word}</b><span>{why}</span></div>', unsafe_allow_html=True)


def rule_explainer(results):
    """Simple cards, then an interactive checker for each rule."""
    p99 = ((results or {}).get("thresholds") or {}).get("p99_by_type") or {}
    live = {row["id"]: row for row in (results or {}).get("rules") or []}
    simple = {
        "large_amount": ("Too big for its type",
                         "Every type of transaction has its own normal range. We take the top 1% of each type as "
                         "<b>unusually large</b>. Example: a PAYMENT above "
                         f"{float(p99.get('PAYMENT', 0)):,.0f} is flagged, but a TRANSFER only above "
                         f"{float(p99.get('TRANSFER', 0)):,.0f}."),
        "burst": ("Many payments into one account within one hour",
                  f"If one customer account receives <b>{BURST_MIN} or more</b> transactions in the same hour, all of "
                  "them are flagged. Think of money suddenly pouring into one account."),
        "frequent_transfer": ("Many transfers into one account in one day",
                              f"If one customer account receives <b>{TRANSFER_DAY_MIN} or more TRANSFERs</b> on the "
                              "same day, all of those transfers are flagged. Think of funds being gathered in one "
                              "place."),
        "account_drain": ("The sender's account is (almost) emptied",
                          f"If a TRANSFER or CASH_OUT leaves the sender with <b>{DRAIN_LEFT_MAX:.1%} or less</b> of "
                          "the balance, it is flagged. Think of someone who took over an account and cleared it out."),
        "pass_through": ("Money passes straight through",
                         "If, in the same hour, the <b>same amount</b> is sent by TRANSFER and taken out by "
                         "CASH_OUT, both are flagged. Think of stolen money moved to a mule and withdrawn at once."),
    }
    tones = {"large_amount": "rose", "burst": "teal", "frequent_transfer": "navy", "account_drain": "plum",
             "pass_through": "green"}

    def cards(group):
        out = ""
        for i, rule in enumerate(RULES, 1):
            if bool(rule.get("observed")) != group:
                continue
            head, body = simple[rule["id"]]
            hit = live.get(rule["id"]) or {}
            out += (f'<div class="rule-card {tones[rule["id"]]}"><small>Rule {i}</small><b>{esc(head)}</b>'
                    f'<span>{body}</span><em>{hit.get("transactions", 0):,} transactions flagged</em></div>')
        return out
    section("Rules 1–3 · set before looking at the fraud label",
            "Common-sense checks for unusual size and repetition. They mark unusual activity for review.")
    st.markdown(f'<div class="rule-grid three">{cards(False)}</div>', unsafe_allow_html=True)
    section("Rules 4–5 · found by observing fraud",
            "We compared fraud and normal rows and turned each clear difference into a rule. Rules 4 and 5 are the "
            "two checks of the fraud engine (chapter 5). They were chosen on the odd simulated days only.")
    st.markdown(f'<div class="rule-grid">{cards(True)}</div>', unsafe_allow_html=True)
    st.markdown('<p class="lead">A transaction is <b>potentially unusual</b> when at least one rule flags it. '
                'Try each rule yourself:</p>', unsafe_allow_html=True)

    t1, t2, t3, t4, t5 = st.tabs(["Rule 1 · Large", "Rule 2 · Burst", "Rule 3 · Transfers",
                                  "Rule 4 · Emptied", "Rule 5 · Pass-through"])
    with t1:
        c1, c2 = st.columns(2, gap="large")
        with c1:
            kind = st.selectbox("Transaction type", TYPES, index=TYPES.index("PAYMENT"), key="try_type")
        with c2:
            amount = st.number_input("Amount", min_value=0.0, value=75_000.0, step=5_000.0, key="try_amount")
        line = float(p99.get(kind, 0))
        verdict(amount > line, f"The line for {kind} is {line:,.2f} (its 99th percentile). "
                               f"{amount:,.2f} is {'above' if amount > line else 'not above'} it.")
    with t2:
        c1, c2 = st.columns(2, gap="large")
        with c1:
            n = st.slider("Transactions one account receives in the same hour", 1, 10, 3, key="try_burst")
        with c2:
            merchant = st.toggle("The receiver is a merchant (id starts with M)", key="try_merchant")
        if merchant:
            verdict(False, "Merchants are skipped: a busy shop receiving many payments is normal.")
        else:
            verdict(n >= BURST_MIN, f"{n} in one hour; the rule needs {BURST_MIN} or more.")
    with t3:
        c1, c2 = st.columns(2, gap="large")
        with c1:
            n = st.slider("TRANSFERs one account receives on the same day", 1, 12, 5, key="try_freq")
        with c2:
            kind3 = st.selectbox("Type of this transaction", TYPES, index=TYPES.index("TRANSFER"), key="try_type3")
        if kind3 != "TRANSFER":
            verdict(False, "Rule 3 only looks at TRANSFER transactions.")
        else:
            verdict(n >= TRANSFER_DAY_MIN, f"{n} transfers that day; the rule needs {TRANSFER_DAY_MIN} or more.")
    with t4:
        c1, c2, c3 = st.columns(3, gap="large")
        with c1:
            kind4 = st.selectbox("Transaction type", TYPES, index=TYPES.index("TRANSFER"), key="try_type4")
        with c2:
            bal = st.number_input("Sender's balance before", min_value=0.0, value=250_000.0, step=10_000.0,
                                  key="try_bal")
        with c3:
            amt4 = st.number_input("Amount sent", min_value=0.0, value=250_000.0, step=10_000.0, key="try_amt4")
        if kind4 not in DRAIN_TYPES:
            verdict(False, "Rule 4 only looks at TRANSFER and CASH_OUT.")
        elif bal <= 0:
            verdict(False, "The sender had nothing; there is no balance to empty.")
        else:
            left = bal - amt4
            drained = -0.01 <= left <= DRAIN_LEFT_MAX * bal
            verdict(drained, f"The sender had {bal:,.2f} and sent {amt4:,.2f}. "
                             + (f"{max(left, 0):,.2f} is left, at most {DRAIN_LEFT_MAX:.1%} of the balance "
                                f"({DRAIN_LEFT_MAX * bal:,.2f})." if drained
                                else f"{left:,.2f} is left, more than {DRAIN_LEFT_MAX:.1%} of the balance." if left > 0
                                else "That is more than the balance."))
    with t5:
        c1, c2 = st.columns(2, gap="large")
        with c1:
            kind5 = st.selectbox("Transaction type", TYPES, index=TYPES.index("TRANSFER"), key="try_type5")
        with c2:
            twin = st.toggle("In the same hour there is a TRANSFER and a CASH_OUT of this exact amount",
                             value=True, key="try_twin")
        if kind5 not in OUT_TYPES:
            verdict(False, "Rule 5 only looks at TRANSFER and CASH_OUT.")
        else:
            verdict(twin, "The same amount went in and straight out within the hour." if twin
                    else "No matching second leg in this hour.")

    render_rule_breakdown(results, "project")
    with st.expander("Exact definitions, code and more examples", icon=":material/menu_book:"):
        render_rules(results)


def render_project(results):
    left, right = st.columns([1, 2.4], gap="large")
    with left:
        if LOGO.exists():
            st.image(str(LOGO), use_container_width=True)
    with right:
        st.markdown(
            f'<div class="hero"><div><span class="eyebrow">{esc(COURSE)} · {esc(TERM)} · {esc(TEAM)}</span>'
            '<h1>Finding unusual transactions in 6.3 million payments with Apache Spark</h1>'
            f'<p>{esc(UNIVERSITY)} · Big Data Analytics course project</p></div></div>', unsafe_allow_html=True)
    st.markdown('<nav class="toc">' + "".join(
        f'<a href="#ch-{key}"><b>{i}</b>{esc(title)}</a>' for i, (key, title) in enumerate(CHAPTERS, 1))
        + "</nav>", unsafe_allow_html=True)
    if not results:
        render_waiting()
        return
    IN_PROJECT[0] = True
    try:
        k, meta, c = results["kpis"], results["meta"], results.get("cleaning") or {}

        chapter(1, "about", "The project",
                "Banks process millions of transactions a day; a few of them are unusual: very large, or "
                "repeated too often. Checking them by hand is impossible at this scale. We used <b>Apache Spark</b> "
                "to process a full payments dataset and flag potentially unusual transactions with simple, "
                "explainable rules, then compared them with the dataset's own fraud label.")
        kpi_cards([
            ("Dataset", "PaySim", "synthetic mobile money", True),
            ("Transactions", f"{k['transactions']:,}", f"{len(results.get('daily') or [])} simulated days", False),
            ("File size", f"{(meta.get('file_bytes') or 0) / 1e6:,.0f} MB", "one CSV", False),
            ("Spark job", f"{meta.get('runtime_sec', 0)} s", f"{meta.get('partitions') or '–'} partitions, local", False),
        ])
        st.markdown(
            '<div class="flow">'
            '<div><b>1 · Read</b><span>CSV into Spark with a fixed schema</span></div>'
            '<div><b>2 · Clean</b><span>drop bad and duplicate rows</span></div>'
            '<div><b>3 · Flag</b><span>apply the five rules to every row</span></div>'
            '<div><b>4 · Analyse</b><span>totals, types, hours, fraud label</span></div>'
            '<div><b>5 · Explore</b><span>this report and the chat agent</span></div></div>',
            unsafe_allow_html=True)
        st.markdown(f'<p class="note">Dataset: <a href="{DATASET_URL}">PaySim on Kaggle</a>. It is synthetic, '
                    'so no real customer data was used. The Agent tab answers questions about the same results.</p>',
                    unsafe_allow_html=True)

        chapter(2, "data", "Data & PySpark cleaning",
                f"Spark read <b>{c.get('raw', 0):,}</b> rows and checked each one. Only "
                f"<b>{c.get('raw', 0) - c.get('kept', 0):,}</b> were removed, so the analysis uses "
                f"<b>{c.get('kept', 0):,}</b> transactions.")
        render_cleaning(results)

        chapter(3, "rules", "The rules",
                "Each rule asks one simple yes/no question about a transaction.")
        rule_explainer(results)

        chapter(4, "findings", "What we found",
                f"<b>{k['unusual_txns']:,}</b> transactions ({k['unusual_txns'] / k['transactions']:.2%}) are "
                "potentially unusual. The charts show where they are: by type, by hour and by amount. "
                "Hover over any bar for the exact number.")
        render_dashboard(results)

        chapter(5, "label", "The fraud engine",
                "PaySim marks some transactions as <b>isFraud</b>. We show why simple rules were not enough, what "
                "fraud looks like, the fraud engine built from that, and its final metrics against the label.")
        render_labels(results)

        chapter(6, "conclusion", "Conclusions")
        rules = {row["id"]: row for row in results.get("rules") or []}
        by_type = {row["type"]: row for row in results.get("by_type") or []}
        st.markdown(
            '<ul class="findings">'
            f'<li><b>Spark handles the full file on one laptop</b>: {k["transactions"]:,} rows read, cleaned, '
            f'flagged and summarised in {meta.get("runtime_sec", 0)} seconds.</li>'
            f'<li><b>The data was already clean</b>: only {c.get("raw", 0) - c.get("kept", 0):,} rows had to be removed '
            '(zero or negative amounts).</li>'
            f'<li><b>Size and repetition rules catch about a fifth of the labeled fraud</b>: Rules 1–3 catch '
            f'{k.get("label_overlap_blind", 0):,} of {k["dataset_fraud_rows"]:,} isFraud rows '
            f'({(k.get("label_overlap_blind") or 0) / k["dataset_fraud_rows"]:.0%}), almost all through Rule 1 on large '
            f'CASH_OUTs. Only {by_type.get("TRANSFER", {}).get("overlap_blind", 0):,} of '
            f'{by_type.get("TRANSFER", {}).get("fraud", 0):,} fraudulent TRANSFERs are caught.</li>'
            '<li><b>Frequency had to be measured on receivers</b>: almost every sender appears only once in PaySim, '
            'so "the same sender, many times" never happens. Money arriving repeatedly in one account does.</li>'
            + observed_conclusion(results) +
            '<li class="warn"><b>Potentially unusual is not fraud.</b> The rules produce a list to review, '
            'not a decision.</li></ul>', unsafe_allow_html=True)

        chapter(7, "team", "Team")
        st.markdown('<div class="team">' + "".join(
            f'<div><b>{esc(m["name"])}</b><span>{esc(m["id"])}</span></div>' for m in MEMBERS)
            + f'</div><p class="note">{esc(TEAM)} · {esc(COURSE)} · {esc(TERM)} · {esc(UNIVERSITY)}</p>',
            unsafe_allow_html=True)
    finally:
        IN_PROJECT[0] = False


results = load_results()
meta = (results or {}).get("meta") or {}
kpis = (results or {}).get("kpis") or {}
MAX_CHAT_TOKENS = 300_000


def _kilo(n):
    return f"{n / 1000:.1f}K" if n >= 1000 else str(int(n))


def usage_card():
    u = ss.usage
    tokens = int(u["in"]) + int(u["out"])
    share = tokens / MAX_CHAT_TOKENS
    level = "bad" if share >= 0.8 else "warn" if share >= 0.5 else "ok"
    pct = min(share, 1)
    avg = f"{u['seconds'] / u['turns']:.1f} s" if u["turns"] else "–"
    rows = [
        ("Messages", str(sum(1 for m in ss.messages if m.get("role") == "user"))),
        ("Input tokens", _kilo(u["in"])),
        ("Output tokens", _kilo(u["out"])),
        ("Cost", f"${u['cost']:.4f}"),
        ("Avg response", avg),
    ]
    return (f'<div class="usage-card {level}"><div class="u-head"><span>{pct:.0%} used</span>'
            f'<span>~{_kilo(tokens)} / {_kilo(MAX_CHAT_TOKENS)} tokens</span></div>'
            f'<div class="u-bar"><div class="u-fill" style="width:{pct * 100:.1f}%"></div></div>'
            + "".join(f'<div class="u-row"><span>{esc(a)}</span><span>{esc(b)}</span></div>' for a, b in rows)
            + "</div>")


# username -> "salt:pbkdf2". The password is not stored in plain text.
APP_USERS = {
    "group8": "53568fd3fc1ec70ae176209eaa1f9c1c:cd1e47f19738b806b2892348d1523bcaf51d70a9baddfe1a44348ead4702cba6",
}
MAX_LOGIN_ATTEMPTS = 5
LOCKOUT_SECONDS = 60
SESSION_TIMEOUT_MIN = 30


def check_password(username, password):
    stored = APP_USERS.get((username or "").strip().lower())
    if not stored or ":" not in stored:
        return False
    salt, digest = stored.split(":", 1)
    calc = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 200000).hex()
    return hmac.compare_digest(calc, digest)


def logout():
    for key in list(ss.keys()):
        del ss[key]


def _try_login():
    if ss.get("login_locked_until", 0) > time.time():
        return
    if check_password(ss.get("login_user", ""), ss.get("login_pw", "")):
        ss.auth_user = ss.get("login_user", "").strip().lower()
        ss.just_signed_in = True
        ss.last_seen = time.time()
        ss.login_attempts = 0
        ss.login_error = ""
        return
    ss.login_attempts = ss.get("login_attempts", 0) + 1
    if ss.login_attempts >= MAX_LOGIN_ATTEMPTS:
        ss.login_locked_until = time.time() + LOCKOUT_SECONDS
        ss.login_attempts = 0
    ss.login_error = "Wrong username or password."


def login_mark():
    """Small bot, inlined so it sits in the same row as the title."""
    if not BOT.exists():
        return ""
    import base64
    import io
    from PIL import Image
    mark = Image.open(BOT).convert("RGBA")
    mark.thumbnail((220, 220))
    buf = io.BytesIO()
    mark.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def login_page():
    """Sign-in screen. The bot mark is shown here; the course details stay on the Project tab."""
    st.markdown("""<style>
      [data-testid="stSidebar"], [data-testid="stSidebarCollapsedControl"],
      [data-testid="stExpandSidebarButton"] {display: none !important;}
      .login-brand {display: flex; align-items: center; justify-content: center; gap: 14px; margin: 10vh 0 18px;}
      .login-brand img {width: 92px; height: auto; display: block;}
      .login-brand b {display: block; font-size: 1.35rem; color: var(--ink); line-height: 1.15;}
      .login-brand span {display: block; color: var(--muted); font-size: .9rem; margin-top: 2px;}
    </style>""", unsafe_allow_html=True)
    _, mid, _ = st.columns([1, 1.15, 1])
    with mid:
        src = login_mark()
        img = f'<img src="{src}" alt="">' if src else ""
        st.markdown(
            f'<div class="login-brand">{img}<div><b>PaySim</b><span>Unusual activity desk</span></div></div>',
            unsafe_allow_html=True)
        with st.form("login", border=True):
            st.markdown("#### Sign in")
            st.text_input("Username", key="login_user")
            st.text_input("Password", type="password", key="login_pw")
            kw = {"type": "primary", "on_click": _try_login}
            if "width" in inspect.signature(st.form_submit_button).parameters:
                kw["width"] = "stretch"
            else:
                kw["use_container_width"] = True
            st.form_submit_button("Sign in", **kw)
        locked_for = int(ss.get("login_locked_until", 0) - time.time())
        if locked_for > 0:
            st.error(f"Too many failed attempts. Try again in {locked_for} s.")
        elif ss.get("login_error"):
            st.error(ss.login_error)
        st.caption("Unusual-activity analysis of the PaySim ledger")
    st.stop()


if ss.get("auth_user") and time.time() - ss.get("last_seen", 0) > SESSION_TIMEOUT_MIN * 60:
    logout()
    ss.timed_out = True
if not ss.get("auth_user"):
    if ss.pop("timed_out", False):
        st.toast("Session expired, please sign in again.")
    login_page()
ss.last_seen = time.time()
# First run after sign-in: hide the old login form while the desk is built, instead of showing it faded next to
# the new sidebar. Streamlit marks elements left over from the previous run with data-stale. The element is always
# written (empty otherwise) so everything after it keeps its place from run to run.
st.markdown('<style>[data-stale="true"] {display: none !important;}</style>' if ss.pop("just_signed_in", False)
            else '<style></style>', unsafe_allow_html=True)

# Streamlit pins a chat page to the bottom, so opening the Project tab used to land at its end. Clicking
# Project now scrolls to the top (repeated while the tab's content settles, which also releases the pin);
# clicking Agent goes back to the latest message.
components.html("""<script>
const doc = window.parent.document;
if (!window.parent.__paysimTabScroll) {
  window.parent.__paysimTabScroll = true;
  doc.addEventListener("click", (event) => {
    const tab = event.target.closest('button[data-baseweb="tab"]');
    if (!tab) return;
    const name = tab.innerText.trim();
    if (name !== "Project" && name !== "Agent") return;
    const scroll = () => {
      const box = doc.querySelector('[data-testid="stAppScrollToBottomContainer"]') || doc.scrollingElement;
      if (box) box.scrollTop = name === "Project" ? 0 : box.scrollHeight;
    };
    [0, 40, 120, 250, 450, 700].forEach((ms) => setTimeout(scroll, ms));
  }, true);
}
</script>""", height=0)

with st.sidebar:
    st.markdown(
        f'<div class="side-brand"><div class="side-logo">{BRAND_MARK}</div>'
        '<div><b>Fraud desk</b><span>PaySim unusual-activity analyst</span></div></div>',
        unsafe_allow_html=True)
    ui_button("New question", key="new_q", primary=True, stretch=True, on_click=new_chat)
    ui_button("Log out", key="logout", stretch=True, on_click=logout)
    st.caption(f"Running locally · {status_line()}")
    st.markdown("### This chat")
    st.markdown(usage_card(), unsafe_allow_html=True)
    if ss.history:
        st.markdown("### Earlier")
        with st.container(key="history"):
            for i, item in enumerate(ss.history):
                ui_button(item.get("title") or "Question", key=f"hist_{i}_{item.get('title','')[:12]}",
                          stretch=True, on_click=open_history, args=(i,))
    st.markdown("### This analysis")
    engine = "Spark" if meta.get("engine") == "spark" else ("Pandas preview" if results else "Not run")
    rows = f"{kpis.get('transactions', 0):,}" if results else "not loaded"
    scope = "Partial file" if meta.get("partial") else ("Full file" if results else "—")

    def row(label, value):
        return f'<div class="req-row"><span>{esc(label)}</span><span>{esc(value)}</span></div>'

    st.markdown('<div class="req-card">'
                + row("Dataset", "PaySim")
                + row("Rows kept", rows)
                + row("Scope", scope)
                + row("Engine", engine)
                + row("Spark job", f"{meta.get('runtime_sec', 0)} s · {meta.get('partitions') or '–'} partitions"
                      if results else "—")
                + row("Rules", "7 · see Project tab")
                + "</div>", unsafe_allow_html=True)
    with st.expander("How it works"):
        st.markdown('<ol class="steps-guide">'
                    "<li>Mask identifiers in the message</li>"
                    "<li>Orchestrator checks safety, route, and language</li>"
                    "<li>Extractor turns your words into a report, the exact figures you asked for, "
                    "or a sample size</li>"
                    "<li>Code reads each figure from the Spark results file</li>"
                    "<li>Responder writes the sentence in your language; code fills the numbers</li></ol>",
                    unsafe_allow_html=True)
        st.caption("The model never sees ledger rows and it does not decide fraud. Put OPENAI_API_KEY in the project .env file.")

if results and meta.get("partial"):
    data_pill = f'<span class="pill"><span class="dot warn"></span>Partial extract · {kpis.get("transactions", 0):,} rows</span>'
elif results and meta.get("engine") == "spark":
    data_pill = f'<span class="pill"><span class="dot ok"></span>Spark · local · {kpis.get("transactions", 0):,} rows</span>'
elif results:
    data_pill = f'<span class="pill"><span class="dot warn"></span>Local preview · {kpis.get("transactions", 0):,} rows</span>'
else:
    data_pill = '<span class="pill"><span class="dot bad"></span>Ledger not loaded</span>'

typed = st.chat_input("Ask about the PaySim ledger…")
text = (typed or ss.queued or "").strip()
ss.queued = None

agent_tab, project_tab = st.tabs(["Agent", "Project"])

with agent_tab:
    st.markdown(f"""
    <div class="topbar">
      <div><h1>Unusual activity</h1>
      <p>6.3 million synthetic mobile-money transactions, reviewed from a question on this machine.</p></div>
      <div class="meta">{data_pill}<span class="pill">Local only · nothing is uploaded</span>
      <span class="pill">Potentially unusual · not fraud</span></div>
    </div>
    """, unsafe_allow_html=True)

    latest = max((i for i, m in enumerate(ss.messages) if m.get("report")), default=None)
    for i, message in enumerate(ss.messages):
        report = message.get("report")
        mkey = f"{ss.chat_id}_{i}"
        show = bool(report) and (i == latest or ss.get(f"open_{mkey}", False))
        with bubble(message["role"], wide=show):
            st.markdown(message["content"])
            if message.get("role") == "assistant" and message.get("seconds") is not None:
                st.markdown(f'<div class="msg-time">{message["seconds"]:.1f}s</div>', unsafe_allow_html=True)
            if report and i != latest:
                st.toggle("Show this report", key=f"open_{mkey}")
            if show:
                box_kw = {"border": True}
                if _has(st.container, "key"):
                    box_kw["key"] = f"report_{mkey}"
                with st.container(**box_kw):
                    render_report(report, results, mkey, message.get("sample"))

    if text:
        with bubble("user"):
            st.markdown(text)
        thinking = st.empty()
        with thinking.container():
            with bubble("assistant"):
                with st.spinner("Thinking…"):
                    handle(text)
        thinking.empty()
        st.rerun()

    if ss.chips:
        chip_box = st.container(key="chips") if _has(st.container, "key") else st.container()
        with chip_box:
            cols = st.columns(len(ss.chips))
            for col, chip in zip(cols, ss.chips):
                with col:
                    ui_button(chip, key=f"chip_{chip}", on_click=queue, args=(chip,))

with project_tab:
    render_project(results)
