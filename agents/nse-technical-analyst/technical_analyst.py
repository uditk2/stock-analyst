#!/usr/bin/env python3
"""NSE Technical Analyst

Ingests latest news digest artifacts, estimates stock impact + sentiment,
intersects with NSE F&O list, analyzes 5m/1mo and 2y technicals,
and sends PDF report to Telegram.
"""

from __future__ import annotations

import html
import json
import re
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from io import StringIO
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import numpy as np
import pandas as pd
import requests
import yfinance as yf
from weasyprint import HTML
try:
    from pypdf import PdfReader
except Exception:  # pragma: no cover - optional runtime dependency fallback
    PdfReader = None

BASE_DIR = Path(__file__).resolve().parent
RUNS_DIR = BASE_DIR / "runs"
RUNS_DIR.mkdir(parents=True, exist_ok=True)
PATTERN_PATH = BASE_DIR / "patterns" / "workable_patterns.json"

DIGEST_RUNS_DIR = Path("/home/azureuser/capabilities/agent-framework/agents/nse-news-digest/runs")

FO_URLS = [
    "https://archives.nseindia.com/content/fo/fo_mktlots.csv",
    "https://nsearchives.nseindia.com/content/fo/fo_mktlots.csv",
]
EQUITY_LIST_URLS = [
    "https://archives.nseindia.com/content/equities/EQUITY_L.csv",
    "https://nsearchives.nseindia.com/content/equities/EQUITY_L.csv",
]

POSITIVE_WORDS = {
    "dividend", "approval", "wins", "award", "launch", "acquisition", "partnership", "order",
    "allotment", "profit", "upgrade", "commissioning", "record date", "investor presentation",
    "expansion", "buyback", "bonus", "contract", "new branches"
}
NEGATIVE_WORDS = {
    "insolvency", "default", "loss", "downgrade", "penalty", "fraud", "decline", "delay",
    "warning", "resignation", "shutdown", "investigation", "nclat", "nclt", "dispute",
    "sell-off", "bearish", "litigation", "negative"
}

MAX_SYMBOLS = 15


@dataclass
class ImpactEvent:
    symbol: str
    source: str
    title: str
    category: str
    link: str
    sentiment: str
    sentiment_score: int
    key_metrics: list[str]


class RunLogger:
    def __init__(self, path: Path):
        self.path = path

    def log(self, msg: str) -> None:
        line = f"[{datetime.now(timezone.utc).isoformat()}] {msg}"
        print(line, flush=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")


def clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def strip_html_content(raw: str) -> str:
    txt = re.sub(r"(?is)<script.*?>.*?</script>", " ", raw or "")
    txt = re.sub(r"(?is)<style.*?>.*?</style>", " ", txt)
    txt = re.sub(r"(?i)</?(br|p|div|li|tr|h1|h2|h3|h4|h5|h6)[^>]*>", "\n", txt)
    txt = re.sub(r"(?is)<[^>]+>", " ", txt)
    return clean_text(html.unescape(txt))


def fetch_announcement_text(url: str, logger: RunLogger) -> str:
    if not url or not url.lower().startswith(("http://", "https://")):
        return ""
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept": "*/*",
    }
    try:
        resp = requests.get(url, headers=headers, timeout=20)
        resp.raise_for_status()
        ctype = (resp.headers.get("Content-Type", "") or "").lower()
        is_pdf = "pdf" in ctype or url.lower().split("?")[0].endswith(".pdf")
        if is_pdf:
            if PdfReader is None:
                logger.log("pypdf unavailable; skipping PDF metric extraction")
                return ""
            reader = PdfReader(BytesIO(resp.content))
            parts: list[str] = []
            for page in reader.pages[:6]:
                parts.append(page.extract_text() or "")
                if sum(len(p) for p in parts) >= 30000:
                    break
            return clean_text(" ".join(parts))[:30000]

        text = resp.text if resp.text else resp.content.decode("utf-8", errors="ignore")
        return strip_html_content(text)[:30000]
    except Exception as e:
        logger.log(f"NSE doc fetch parse failed for {url}: {e}")
        return ""


def extract_key_metrics(text: str) -> list[str]:
    t = clean_text(text)
    if not t:
        return []
    out: list[str] = []

    def add_metric(label: str, value: str) -> None:
        item = f"{label}: {clean_text(value)}"
        if item not in out:
            out.append(item[:180])

    amount = r"(?:₹|rs\.?|inr)\s*[0-9][0-9,]*(?:\.\d+)?\s*(?:crore|cr|lakh|lakhs|mn|million|bn|billion|thousand)?"
    pct = r"[0-9]+(?:\.[0-9]+)?\s*%"

    pattern_map = [
        ("Order/Contract", rf"(?:order|contract|deal|work order)[^.:\n]{{0,90}}?{amount}"),
        ("Revenue/Sales", rf"(?:revenue|sales|turnover|income)[^.:\n]{{0,90}}?{amount}"),
        ("Net Profit/Loss", rf"(?:net profit|profit after tax|pat|net loss|loss after tax)[^.:\n]{{0,90}}?{amount}"),
        ("EBITDA", rf"(?:ebitda|operating profit)[^.:\n]{{0,90}}?{amount}"),
        ("Dividend", rf"(?:dividend|interim dividend|final dividend)[^.:\n]{{0,90}}?(?:{amount}|{pct})"),
        ("Capex", rf"(?:capex|capital expenditure|investment)[^.:\n]{{0,90}}?{amount}"),
        ("Record Date", r"(?:record date)[^.:\n]{0,80}(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2,4})"),
        ("Board Meeting", r"(?:board meeting)[^.:\n]{0,100}(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{2,4})"),
        ("Promoter Holding", rf"(?:promoter holding|promoter stake|shareholding)[^.:\n]{{0,80}}?{pct}"),
    ]
    for label, pat in pattern_map:
        for m in re.finditer(pat, t, flags=re.IGNORECASE):
            add_metric(label, m.group(0))
            if len(out) >= 8:
                return out

    for m in re.finditer(rf"(?:margin|guidance|growth|stake|holding|coupon|yield|rate)[^.:\n]{{0,45}}?{pct}", t, flags=re.IGNORECASE):
        add_metric("Percent Metric", m.group(0))
        if len(out) >= 8:
            break
    return out[:8]


def normalize_company_name(name: str) -> str:
    s = clean_text(name).lower()
    s = re.sub(r"\b(limited|ltd|private|pvt|inc|company|co)\b", "", s)
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


def flatten_columns(df: pd.DataFrame) -> pd.DataFrame:
    if isinstance(df.columns, pd.MultiIndex):
        df = df.copy()
        df.columns = [str(c[0]) for c in df.columns]
    return df


def rsi14(series: pd.Series) -> pd.Series:
    delta = series.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.rolling(14).mean()
    avg_loss = loss.rolling(14).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    rsi = 100 - (100 / (1 + rs))
    return rsi


def ema(series: pd.Series, span: int) -> pd.Series:
    return series.ewm(span=span, adjust=False).mean()


def macd(series: pd.Series) -> tuple[pd.Series, pd.Series, pd.Series]:
    ema12 = ema(series, 12)
    ema26 = ema(series, 26)
    line = ema12 - ema26
    signal = line.ewm(span=9, adjust=False).mean()
    hist = line - signal
    return line, signal, hist


def atr14(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            (high - low).abs(),
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    return tr.rolling(14).mean()


def mfi14(high: pd.Series, low: pd.Series, close: pd.Series, volume: pd.Series) -> pd.Series:
    typical_price = (high + low + close) / 3.0
    money_flow = typical_price * volume.fillna(0.0)
    direction = typical_price.diff()
    positive = money_flow.where(direction > 0, 0.0)
    negative = money_flow.where(direction < 0, 0.0).abs()
    pos_sum = positive.rolling(14).sum()
    neg_sum = negative.rolling(14).sum().replace(0, np.nan)
    ratio = pos_sum / neg_sum
    return 100 - (100 / (1 + ratio))


def stoch_k14(high: pd.Series, low: pd.Series, close: pd.Series) -> pd.Series:
    hh = high.rolling(14).max()
    ll = low.rolling(14).min()
    den = (hh - ll).replace(0, np.nan)
    return ((close - ll) / den) * 100.0


def msi25(high: pd.Series, low: pd.Series) -> pd.Series:
    """Mass Index (MSI) using standard EMA9 + EMA9 of range and 25-period sum."""
    hl_range = (high - low).abs()
    ex1 = hl_range.ewm(span=9, adjust=False).mean()
    ex2 = ex1.ewm(span=9, adjust=False).mean().replace(0, np.nan)
    ratio = ex1 / ex2
    return ratio.rolling(25).sum()


def wedge_features(daily: pd.DataFrame, lookback: int = 40) -> dict[str, float]:
    d = daily.tail(lookback).copy()
    if len(d) < max(lookback // 2, 20):
        return {
            "slope_high": 0.0,
            "slope_low": 0.0,
            "spread_start": 0.0,
            "spread_end": 0.0,
            "convergence_ratio": 1.0,
        }
    x = np.arange(len(d), dtype=float)
    highs = d["High"].astype(float).to_numpy()
    lows = d["Low"].astype(float).to_numpy()
    slope_high, intercept_high = np.polyfit(x, highs, 1)
    slope_low, intercept_low = np.polyfit(x, lows, 1)
    spread_start = (slope_high * 0 + intercept_high) - (slope_low * 0 + intercept_low)
    spread_end = (slope_high * (len(x) - 1) + intercept_high) - (slope_low * (len(x) - 1) + intercept_low)
    den = max(abs(spread_start), 1e-6)
    convergence_ratio = spread_end / den
    return {
        "slope_high": float(slope_high),
        "slope_low": float(slope_low),
        "spread_start": float(spread_start),
        "spread_end": float(spread_end),
        "convergence_ratio": float(convergence_ratio),
    }


def _clip100(x: float) -> float:
    return float(max(0.0, min(100.0, x)))


def _score_hammer(open_: float, high_: float, low_: float, close_: float, near_low_factor: float) -> float:
    body = abs(close_ - open_)
    upper = high_ - max(close_, open_)
    lower = min(close_, open_) - low_
    body = max(body, 1e-6)
    lower_ratio = lower / body
    upper_ratio = upper / body
    score = (min(lower_ratio / 2.5, 1.0) * 70.0) + (max(0.0, 1.0 - upper_ratio) * 20.0) + (near_low_factor * 10.0)
    return _clip100(score)


def plot_candles(ax, df: pd.DataFrame, title: str, max_points: int = 1800) -> None:
    data = df.tail(max_points).copy()
    data = data.dropna(subset=["Open", "High", "Low", "Close"])
    if data.empty:
        ax.set_title(title + " (No data)")
        return

    x = np.arange(len(data))
    o = data["Open"].astype(float).to_numpy()
    h = data["High"].astype(float).to_numpy()
    l = data["Low"].astype(float).to_numpy()
    c = data["Close"].astype(float).to_numpy()

    up = "#16a34a"
    down = "#dc2626"
    body_w = 0.55 if len(data) < 500 else 0.35

    for i in range(len(data)):
        color = up if c[i] >= o[i] else down
        ax.vlines(x[i], l[i], h[i], color=color, linewidth=0.45, alpha=0.9)
        lower = min(o[i], c[i])
        height = max(abs(c[i] - o[i]), 1e-4)
        ax.add_patch(Rectangle((x[i] - body_w / 2, lower), body_w, height, facecolor=color, edgecolor=color, alpha=0.85))

    n_ticks = min(8, len(data))
    tick_pos = np.linspace(0, len(data) - 1, n_ticks, dtype=int)
    labels = [str(pd.to_datetime(data.index[i]).strftime("%d-%b %H:%M")) for i in tick_pos]
    ax.set_xticks(tick_pos)
    ax.set_xticklabels(labels, rotation=25, fontsize=8)
    ax.set_title(title)
    ax.grid(alpha=0.18)


def safe_request_csv(urls: list[str], logger: RunLogger) -> pd.DataFrame:
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        ),
        "Accept": "text/csv,*/*",
    }
    session = requests.Session()
    session.headers.update(headers)

    # Warm-up for NSE endpoints.
    for warmup in ["https://www.nseindia.com", "https://www.nseindia.com/market-data/live-equity-market"]:
        try:
            session.get(warmup, timeout=12)
        except Exception:
            pass

    last_err = ""
    for url in urls:
        try:
            resp = session.get(url, timeout=20)
            resp.raise_for_status()
            text = resp.text
            if "<html" in text[:200].lower():
                raise RuntimeError("Got HTML instead of CSV")
            df = pd.read_csv(StringIO(text))
            logger.log(f"Loaded CSV from {url} ({len(df)} rows)")
            return df
        except Exception as e:
            last_err = f"{url}: {e}"
            continue
    raise RuntimeError(f"Could not load CSV. Last error: {last_err}")


def load_fo_symbols(logger: RunLogger) -> set[str]:
    fo_df = safe_request_csv(FO_URLS, logger)
    cols = {c.strip().upper(): c for c in fo_df.columns}
    symbol_col = cols.get("SYMBOL")
    if not symbol_col:
        raise RuntimeError("F&O CSV missing SYMBOL column")
    return {str(x).strip().upper() for x in fo_df[symbol_col].dropna().tolist() if str(x).strip()}


def load_equity_company_map(logger: RunLogger) -> dict[str, str]:
    eq_df = safe_request_csv(EQUITY_LIST_URLS, logger)
    cols = {c.strip().upper(): c for c in eq_df.columns}
    symbol_col = cols.get("SYMBOL")
    name_col = cols.get("NAME OF COMPANY")
    if not symbol_col or not name_col:
        raise RuntimeError("Equity CSV missing expected columns")

    mapping: dict[str, str] = {}
    for _, row in eq_df.iterrows():
        symbol = str(row[symbol_col]).strip().upper()
        name = str(row[name_col]).strip()
        if not symbol or symbol == "NAN":
            continue
        norm = normalize_company_name(name)
        if norm:
            mapping[norm] = symbol
    return mapping


def sentiment_score(text: str) -> int:
    t = text.lower()
    pos = sum(1 for w in POSITIVE_WORDS if w in t)
    neg = sum(1 for w in NEGATIVE_WORDS if w in t)
    return pos - neg


def sentiment_label(score: int) -> str:
    if score > 0:
        return "Positive"
    if score < 0:
        return "Negative"
    return "Neutral"


def load_latest_digest(run_logger: RunLogger) -> tuple[Path, dict[str, Any], list[dict[str, Any]]]:
    if not DIGEST_RUNS_DIR.exists():
        raise RuntimeError("nse-news-digest runs folder not found")
    runs = sorted([p for p in DIGEST_RUNS_DIR.iterdir() if p.is_dir()])
    if not runs:
        raise RuntimeError("No nse-news-digest runs available")

    latest = runs[-1]
    headlines_file = latest / "headlines.json"
    nse_items_file = latest / "nse_items.json"

    if not headlines_file.exists() or not nse_items_file.exists():
        raise RuntimeError(
            f"Latest digest run {latest.name} missing headlines.json or nse_items.json. "
            "Run nse-news-digest once after latest update."
        )

    headlines = json.loads(headlines_file.read_text(encoding="utf-8"))
    nse_items = json.loads(nse_items_file.read_text(encoding="utf-8"))
    run_logger.log(f"Ingesting digest run: {latest.name}")
    return latest, headlines, nse_items


def find_symbols_in_text(text: str, fo_symbols: set[str]) -> set[str]:
    tokens = set(re.findall(r"\b[A-Z][A-Z0-9]{1,14}\b", (text or "").upper()))
    return {t for t in tokens if t in fo_symbols}


def extract_impacts(
    headlines: dict[str, list[dict[str, Any]]],
    nse_items: list[dict[str, Any]],
    fo_symbols: set[str],
    company_map: dict[str, str],
    logger: RunLogger,
) -> list[ImpactEvent]:
    out: list[ImpactEvent] = []
    nse_metric_cache: dict[str, list[str]] = {}
    nse_text_cache: dict[str, str] = {}

    # Prefetch every NSE link once so all announcement documents are analyzed.
    unique_links = []
    seen = set()
    for item in nse_items:
        link = clean_text(item.get("link", ""))
        if link and link not in seen:
            seen.add(link)
            unique_links.append(link)

    for idx, link in enumerate(unique_links, 1):
        announcement_text = fetch_announcement_text(link, logger)
        nse_text_cache[link] = announcement_text
        nse_metric_cache[link] = extract_key_metrics(announcement_text)
        if idx % 10 == 0 or idx == len(unique_links):
            logger.log(f"NSE doc analysis progress: {idx}/{len(unique_links)} links")
        # Keep request pace moderate for source friendliness.
        time.sleep(0.08)

    # 1) NSE structured items
    for item in nse_items:
        company = clean_text(item.get("title", ""))
        summary = clean_text(item.get("summary", ""))
        subject = clean_text(item.get("subject", ""))
        text = f"{company} {subject} {summary}".strip()
        score = sentiment_score(text)
        symbol = company_map.get(normalize_company_name(company), "")
        if not symbol:
            # Try token extraction if company title includes ticker-like token.
            symbols = find_symbols_in_text(text, fo_symbols)
            symbol = next(iter(symbols), "") if symbols else ""
        if symbol and symbol in fo_symbols:
            link = clean_text(item.get("link", ""))
            announcement_text = nse_text_cache.get(link, "")
            base_metrics = nse_metric_cache.get(link, [])
            merged_metrics = extract_key_metrics(f"{subject} {summary} {announcement_text}")
            key_metrics = (base_metrics + [m for m in merged_metrics if m not in base_metrics])[:8]
            out.append(
                ImpactEvent(
                    symbol=symbol,
                    source="NSE Announcements",
                    title=f"{company}: {subject or summary[:80]}",
                    category="nse",
                    link=link,
                    sentiment=sentiment_label(score),
                    sentiment_score=score,
                    key_metrics=key_metrics,
                )
            )

    # 2) External headlines
    for source, items in headlines.items():
        for h in items:
            title = clean_text(h.get("title", ""))
            category = clean_text(h.get("category", "business"))
            link = clean_text(h.get("url", ""))
            if not title:
                continue
            symbols = find_symbols_in_text(title, fo_symbols)

            # Best-effort company-name mapping for title prefix.
            if not symbols:
                title_prefix = re.split(r"[:\-|–]", title, maxsplit=1)[0]
                mapped = company_map.get(normalize_company_name(title_prefix), "")
                if mapped and mapped in fo_symbols:
                    symbols.add(mapped)

            if not symbols:
                continue

            score = sentiment_score(title)
            for sym in symbols:
                out.append(
                    ImpactEvent(
                        symbol=sym,
                        source=source,
                        title=title,
                        category=category,
                        link=link,
                        sentiment=sentiment_label(score),
                        sentiment_score=score,
                        key_metrics=[],
                    )
                )

    return out


def aggregate_impacts(events: list[ImpactEvent]) -> dict[str, dict[str, Any]]:
    agg: dict[str, dict[str, Any]] = {}
    for e in events:
        a = agg.setdefault(
            e.symbol,
            {
                "symbol": e.symbol,
                "events": [],
                "positive": 0,
                "negative": 0,
                "neutral": 0,
                "net_score": 0,
                "categories": set(),
            },
        )
        a["events"].append(e)
        a["net_score"] += e.sentiment_score
        a["categories"].add(e.category)
        if e.sentiment == "Positive":
            a["positive"] += 1
        elif e.sentiment == "Negative":
            a["negative"] += 1
        else:
            a["neutral"] += 1

    for symbol, data in agg.items():
        data["categories"] = sorted(data["categories"])
        if data["positive"] > data["negative"]:
            data["overall_sentiment"] = "Positive"
        elif data["negative"] > data["positive"]:
            data["overall_sentiment"] = "Negative"
        else:
            data["overall_sentiment"] = "Neutral"
        # Highest absolute catalyst events first.
        data["events"] = sorted(data["events"], key=lambda x: abs(x.sentiment_score), reverse=True)
    return agg


def serialize_impacts(impacts: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for symbol, item in impacts.items():
        events = [
            {
                "symbol": e.symbol,
                "source": e.source,
                "title": e.title,
                "category": e.category,
                "link": e.link,
                "sentiment": e.sentiment,
                "sentiment_score": e.sentiment_score,
                "key_metrics": e.key_metrics,
            }
            for e in item.get("events", [])
        ]
        out[symbol] = {
            "symbol": symbol,
            "positive": int(item.get("positive", 0)),
            "negative": int(item.get("negative", 0)),
            "neutral": int(item.get("neutral", 0)),
            "net_score": int(item.get("net_score", 0)),
            "overall_sentiment": str(item.get("overall_sentiment", "Neutral")),
            "categories": list(item.get("categories", [])),
            "events": events,
        }
    return out


def fetch_ohlc(symbol: str, logger: RunLogger) -> tuple[pd.DataFrame, pd.DataFrame]:
    ticker = f"{symbol}.NS"
    daily = yf.download(ticker, period="2y", interval="1d", progress=False, auto_adjust=False, threads=False)
    intraday = yf.download(ticker, period="1mo", interval="5m", progress=False, auto_adjust=False, threads=False)
    daily = flatten_columns(daily)
    intraday = flatten_columns(intraday)
    if daily.empty:
        raise RuntimeError(f"No daily data for {ticker}")
    if intraday.empty:
        logger.log(f"No 5m intraday data for {ticker}; using daily fallback chart")
    return daily, intraday


def score_patterns(metrics: dict[str, Any], daily: pd.DataFrame) -> dict[str, float]:
    out: dict[str, float] = {}

    close = float(metrics["close"])
    roll_hi = max(float(metrics["roll_high_252"]), 1e-6)
    roll_lo = max(float(metrics["roll_low_252"]), 1e-6)
    sma20 = float(metrics["sma20"])
    sma50 = float(metrics["sma50"])
    ema20 = float(metrics["ema20"])
    ema50 = float(metrics["ema50"])
    rsi = float(metrics["rsi14"])
    range_pos = float(metrics["range_position_pct"])

    # Existing rule family scores.
    out["BREAKOUT_52W"] = _clip100((close / roll_hi) * 100.0)
    out["BREAKDOWN_52W"] = _clip100((roll_lo / max(close, 1e-6)) * 100.0)
    out["SMA20_ABOVE_SMA50"] = _clip100(50.0 + ((sma20 - sma50) / max(close, 1e-6)) * 900.0)
    out["SMA20_BELOW_SMA50"] = _clip100(50.0 + ((sma50 - sma20) / max(close, 1e-6)) * 900.0)
    out["RSI_OVERBOUGHT"] = _clip100((rsi - 50.0) * 2.0)
    out["RSI_OVERSOLD"] = _clip100((50.0 - rsi) * 2.0)
    out["RANGE_TOP_ZONE"] = _clip100((range_pos - 50.0) * 2.0)
    out["RANGE_BOTTOM_ZONE"] = _clip100((50.0 - range_pos) * 2.0)

    # Candle-pattern family.
    last = daily.tail(1).iloc[0]
    rolling_low20 = float(daily["Low"].tail(20).min()) if len(daily) >= 20 else float(daily["Low"].min())
    near_low_factor = 1.0 if float(last["Low"]) <= rolling_low20 * 1.03 else 0.6
    out["HAMMER"] = _score_hammer(float(last["Open"]), float(last["High"]), float(last["Low"]), float(last["Close"]), near_low_factor)

    body = abs(float(last["Close"]) - float(last["Open"]))
    upper = float(last["High"]) - max(float(last["Close"]), float(last["Open"]))
    lower = min(float(last["Close"]), float(last["Open"])) - float(last["Low"])
    body = max(body, 1e-6)
    inv_score = (min((upper / body) / 2.5, 1.0) * 70.0) + (max(0.0, 1.0 - (lower / body)) * 20.0) + (near_low_factor * 10.0)
    out["INVERTED_HAMMER"] = _clip100(inv_score)

    # Double hammer: at least two hammer-like candles near the local lows in last 10 sessions.
    last10 = daily.tail(10).copy()
    hammer_idx = []
    lows = []
    for i, row in last10.iterrows():
        hs = _score_hammer(float(row["Open"]), float(row["High"]), float(row["Low"]), float(row["Close"]), 1.0)
        if hs >= 72:
            hammer_idx.append(i)
            lows.append(float(row["Low"]))
    if len(lows) >= 2:
        low_a, low_b = lows[-1], lows[-2]
        dist = abs(low_a - low_b) / max((low_a + low_b) / 2.0, 1e-6)
        similarity = _clip100((1.0 - min(dist / 0.03, 1.0)) * 100.0)
        out["DOUBLE_HAMMER"] = _clip100(40.0 + similarity * 0.6)
    else:
        out["DOUBLE_HAMMER"] = 0.0

    # Dead-cat bounce heuristic.
    c = daily["Close"].astype(float)
    drop20 = float((c.iloc[-1] / c.iloc[-21]) - 1.0) if len(c) > 21 else 0.0
    bounce5 = float((c.iloc[-1] / c.iloc[-6]) - 1.0) if len(c) > 6 else 0.0
    drop_score = _clip100((abs(min(drop20, 0.0)) / 0.25) * 100.0)
    bounce_score = _clip100((max(bounce5, 0.0) / 0.12) * 100.0)
    below_ema_score = 100.0 if close < ema20 and close < ema50 else 45.0
    dcb_score = (drop_score * 0.45) + (bounce_score * 0.35) + (below_ema_score * 0.20)
    if not (drop20 <= -0.08 and bounce5 >= 0.01):
        dcb_score *= 0.55
    out["DEAD_CAT_BOUNCE"] = _clip100(dcb_score)

    # Engulfing candles.
    if len(daily) >= 2:
        prev = daily.iloc[-2]
        curr = daily.iloc[-1]
        prev_o, prev_c = float(prev["Open"]), float(prev["Close"])
        curr_o, curr_c = float(curr["Open"]), float(curr["Close"])
        prev_body = abs(prev_c - prev_o)
        curr_body = abs(curr_c - curr_o)
        body_ratio = curr_body / max(prev_body, 1e-6)

        bull_cond = prev_c < prev_o and curr_c > curr_o and curr_o <= prev_c and curr_c >= prev_o
        bear_cond = prev_c > prev_o and curr_c < curr_o and curr_o >= prev_c and curr_c <= prev_o
        out["BULLISH_ENGULFING"] = _clip100((70.0 if bull_cond else 15.0) + min(body_ratio * 15.0, 30.0))
        out["BEARISH_ENGULFING"] = _clip100((70.0 if bear_cond else 15.0) + min(body_ratio * 15.0, 30.0))
    else:
        out["BULLISH_ENGULFING"] = 0.0
        out["BEARISH_ENGULFING"] = 0.0

    # Wedge family.
    wf = wedge_features(daily, 40)
    slope_high = float(wf["slope_high"])
    slope_low = float(wf["slope_low"])
    conv_ratio = float(wf["convergence_ratio"])
    converging = conv_ratio < 0.92

    falling_base = 25.0
    if slope_high < 0 and slope_low < 0 and abs(slope_high) > abs(slope_low):
        falling_base = 72.0
    if converging:
        falling_base += 16.0
    if close > ema20:
        falling_base += 8.0
    out["FALLING_WEDGE"] = _clip100(falling_base)

    rising_base = 25.0
    if slope_high > 0 and slope_low > 0 and abs(slope_low) > abs(slope_high):
        rising_base = 72.0
    if converging:
        rising_base += 16.0
    if close < ema20:
        rising_base += 8.0
    out["RISING_WEDGE"] = _clip100(rising_base)

    return out


def detect_patterns(metrics: dict[str, Any], daily: pd.DataFrame) -> tuple[list[str], dict[str, float], str, float]:
    scores = score_patterns(metrics, daily)
    triggered = [pid for pid, score in scores.items() if score >= 70.0]
    if not scores:
        return [], {}, "", 0.0
    closest_pid = max(scores, key=scores.get)
    return triggered, scores, closest_pid, float(scores[closest_pid])


def pattern_score_meaning(score: float) -> str:
    if score >= 85:
        return "Very strong alignment with this pattern's rule set."
    if score >= 70:
        return "Strong alignment; pattern signal is actionable but still needs confirmation."
    if score >= 55:
        return "Moderate alignment; setup is forming but not fully mature."
    if score >= 40:
        return "Weak alignment; early or mixed signal."
    return "Low alignment; pattern fit is currently poor."


def closest_pattern_context(pattern_id: str, metrics: dict[str, Any]) -> str:
    close = float(metrics.get("close", 0.0))
    ema20_val = float(metrics.get("ema20", 0.0))
    ema50_val = float(metrics.get("ema50", 0.0))
    rsi = float(metrics.get("rsi14", 50.0))
    range_pos = float(metrics.get("range_position_pct", 50.0))
    roll_hi = float(metrics.get("roll_high_252", 0.0))
    roll_lo = float(metrics.get("roll_low_252", 0.0))

    if pattern_id == "BREAKOUT_52W":
        return f"Close {close:.2f} is being compared to 52W high {roll_hi:.2f}."
    if pattern_id == "BREAKDOWN_52W":
        return f"Close {close:.2f} is being compared to 52W low {roll_lo:.2f}."
    if pattern_id in {"SMA20_ABOVE_SMA50", "SMA20_BELOW_SMA50"}:
        return f"Trend stack check with EMA20 {ema20_val:.2f} and EMA50 {ema50_val:.2f}."
    if pattern_id in {"RSI_OVERBOUGHT", "RSI_OVERSOLD"}:
        return f"Momentum context uses RSI14 {rsi:.2f}."
    if pattern_id in {"RANGE_TOP_ZONE", "RANGE_BOTTOM_ZONE"}:
        return f"Price is at {range_pos:.2f}% within its 2-year range."
    if pattern_id == "DEAD_CAT_BOUNCE":
        return f"Relief-bounce heuristic checks trend weakness with close {close:.2f} below/near EMAs."
    if pattern_id in {"HAMMER", "INVERTED_HAMMER", "DOUBLE_HAMMER"}:
        return "Candlestick shape and recent local-low behavior drive this score."
    if pattern_id in {"BULLISH_ENGULFING", "BEARISH_ENGULFING"}:
        return "Last two candles are tested for engulfing body structure and body-strength ratio."
    if pattern_id in {"FALLING_WEDGE", "RISING_WEDGE"}:
        return "Recent high/low trendline slopes and convergence are used to detect wedge compression."
    return "Score is derived from technical rule matching across trend, momentum, and pattern structure."


def _clip(x: float, lo: float, hi: float) -> float:
    return float(max(lo, min(hi, x)))


def _pattern_bias_sign(pattern_repo: dict[str, dict[str, Any]], pattern_id: str) -> int:
    p = pattern_repo.get(pattern_id, {})
    bias = str(p.get("bias", "neutral")).lower()
    if bias == "positive":
        return 1
    if bias == "negative":
        return -1
    return 0


def compute_trade_decision(
    symbol: str,
    impact: dict[str, Any],
    tech: dict[str, Any],
    pattern_repo: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    close = float(tech.get("close", 0.0))
    ema20 = float(tech.get("ema20", 0.0))
    ema50 = float(tech.get("ema50", 0.0))
    rsi = float(tech.get("rsi14", 50.0))
    range_pos = float(tech.get("range_position_pct", 50.0))
    net = float(impact.get("net_score", 0.0))
    pos = float(impact.get("positive", 0.0))
    neg = float(impact.get("negative", 0.0))
    neu = float(impact.get("neutral", 0.0))
    events = int(pos + neg + neu)

    # 1) News component.
    news_score = _clip((net * 8.0) + ((pos - neg) * 4.0), -35.0, 35.0)

    # 2) Trend component.
    trend_score = 0.0
    if close > ema20 > ema50:
        trend_score = 18.0
    elif close < ema20 < ema50:
        trend_score = -18.0
    else:
        if close and ema20:
            trend_score += _clip(((close - ema20) / max(close, 1e-6)) * 220.0, -8.0, 8.0)
        if close and ema50:
            trend_score += _clip(((ema20 - ema50) / max(close, 1e-6)) * 170.0, -6.0, 6.0)

    # 3) Momentum component.
    momentum_score = 0.0
    if rsi <= 30:
        momentum_score = 6.0
    elif rsi >= 70:
        momentum_score = -6.0
    elif rsi >= 55:
        momentum_score = 2.0
    elif rsi <= 45:
        momentum_score = -2.0

    # 4) Range-position component.
    range_score = 0.0
    if range_pos <= 15:
        range_score = 7.0
    elif range_pos >= 85:
        range_score = -7.0

    # 5) Pattern components.
    closest_id = str(tech.get("closest_pattern_id", ""))
    closest_score = float(tech.get("closest_pattern_score", 0.0))
    closest_sign = _pattern_bias_sign(pattern_repo, closest_id)
    closest_component = _clip((closest_score - 50.0) * 0.34 * closest_sign, -18.0, 18.0)

    pattern_scores = tech.get("pattern_scores", {}) or {}
    triggered = [pid for pid, score in pattern_scores.items() if float(score) >= 70.0]
    trig_component = 0.0
    trig_count = 0
    for pid in triggered[:4]:
        s = float(pattern_scores.get(pid, 0.0))
        sign = _pattern_bias_sign(pattern_repo, pid)
        trig_component += _clip(((s - 70.0) / 4.5) * sign, -4.0, 4.0)
        trig_count += 1
    trig_component = _clip(trig_component, -12.0, 12.0)

    total = news_score + trend_score + momentum_score + range_score + closest_component + trig_component
    total = _clip(total, -100.0, 100.0)
    abs_total = abs(total)
    confidence = int(_clip(40.0 + abs_total * 1.2 + min(events, 8) * 2.0, 40.0, 95.0))

    if total >= 18:
        action = "Buy"
    elif total >= 8:
        action = "Watch (Bullish)"
    elif total <= -18:
        action = "Sell"
    elif total <= -8:
        action = "Watch (Bearish)"
    else:
        action = "Hold"

    reasoning = [
        f"Final call for {symbol}: {action} (confidence {confidence}%, score {total:.2f}).",
        f"News contribution {news_score:.2f}: net sentiment={net:.2f}, events=+{int(pos)}/-{int(neg)}/0{int(neu)}.",
        f"Trend contribution {trend_score:.2f}: close={close:.2f}, EMA20={ema20:.2f}, EMA50={ema50:.2f}.",
        f"Momentum contribution {momentum_score:.2f}: RSI14={rsi:.2f}.",
        f"Range contribution {range_score:.2f}: 2Y range position={range_pos:.2f}%.",
        f"Closest pattern contribution {closest_component:.2f}: {closest_id or 'N/A'} score={closest_score:.2f}, bias_sign={closest_sign}.",
        f"Triggered-pattern contribution {trig_component:.2f}: triggers={trig_count}.",
        "Note: this is a model-derived directional bias, not investment advice.",
    ]

    return {
        "action_call": action,
        "action_confidence_pct": confidence,
        "decision_score": round(total, 2),
        "decision_components": {
            "news": round(news_score, 2),
            "trend": round(trend_score, 2),
            "momentum": round(momentum_score, 2),
            "range": round(range_score, 2),
            "closest_pattern": round(closest_component, 2),
            "triggered_patterns": round(trig_component, 2),
        },
        "decision_reasoning": reasoning,
    }


def analyze_symbol(symbol: str, logger: RunLogger, chart_dir: Path) -> dict[str, Any]:
    daily, intraday = fetch_ohlc(symbol, logger)
    close = daily["Close"].astype(float)
    high = daily["High"].astype(float)
    low = daily["Low"].astype(float)
    open_ = daily["Open"].astype(float)
    volume = daily["Volume"].astype(float) if "Volume" in daily.columns else pd.Series(index=daily.index, dtype=float)

    close_last = float(close.iloc[-1])
    high_2y = float(high.max())
    low_2y = float(low.min())
    range_size = max(high_2y - low_2y, 1e-9)
    range_position_pct = ((close_last - low_2y) / range_size) * 100.0
    sma20 = float(close.rolling(20).mean().iloc[-1])
    sma50 = float(close.rolling(50).mean().iloc[-1])
    rsi_val = float(rsi14(close).iloc[-1]) if not np.isnan(rsi14(close).iloc[-1]) else 50.0
    ema20_val = float(ema(close, 20).iloc[-1])
    ema50_val = float(ema(close, 50).iloc[-1])
    macd_line, macd_sig, macd_hist = macd(close)
    macd_val = float(macd_line.iloc[-1]) if not macd_line.empty else 0.0
    macd_signal_val = float(macd_sig.iloc[-1]) if not macd_sig.empty else 0.0
    macd_hist_val = float(macd_hist.iloc[-1]) if not macd_hist.empty else 0.0
    atr_val = float(atr14(high, low, close).iloc[-1]) if len(daily) >= 14 else 0.0
    mfi_series = mfi14(high, low, close, volume)
    mfi_val = float(mfi_series.iloc[-1]) if not mfi_series.empty and not np.isnan(mfi_series.iloc[-1]) else 50.0
    stoch_series = stoch_k14(high, low, close)
    stoch_val = float(stoch_series.iloc[-1]) if not stoch_series.empty and not np.isnan(stoch_series.iloc[-1]) else 50.0
    msi_series = msi25(high, low)
    msi_val = float(msi_series.iloc[-1]) if not msi_series.empty and not np.isnan(msi_series.iloc[-1]) else 25.0

    month_ref = close.iloc[-21] if len(close) > 21 else close.iloc[0]
    month_return_pct = ((close_last / float(month_ref)) - 1.0) * 100.0 if month_ref else 0.0
    wf = wedge_features(daily, 40)

    metrics = {
        "symbol": symbol,
        "close": round(close_last, 2),
        "high_2y": round(high_2y, 2),
        "low_2y": round(low_2y, 2),
        "range_position_pct": round(range_position_pct, 2),
        "sma20": round(sma20, 2),
        "sma50": round(sma50, 2),
        "ema20": round(ema20_val, 2),
        "ema50": round(ema50_val, 2),
        "rsi14": round(rsi_val, 2),
        "mfi14": round(mfi_val, 2),
        "stoch_k14": round(stoch_val, 2),
        "msi25": round(msi_val, 2),
        "macd": round(macd_val, 3),
        "macd_signal": round(macd_signal_val, 3),
        "macd_hist": round(macd_hist_val, 3),
        "atr14": round(atr_val, 3),
        "month_return_pct": round(month_return_pct, 2),
        "roll_high_252": float(close.rolling(252).max().iloc[-1]) if len(close) >= 252 else high_2y,
        "roll_low_252": float(close.rolling(252).min().iloc[-1]) if len(close) >= 252 else low_2y,
        "wedge_slope_high": round(float(wf["slope_high"]), 6),
        "wedge_slope_low": round(float(wf["slope_low"]), 6),
        "wedge_convergence_ratio": round(float(wf["convergence_ratio"]), 4),
    }

    pattern_ids, pattern_scores, closest_pid, closest_score = detect_patterns(metrics, daily)

    # Plot: 1) 5m candlestick 2) 2Y daily context 3) dedicated pattern diagnostics
    fig, axes = plt.subplots(3, 1, figsize=(12, 11), constrained_layout=True)

    if not intraday.empty and {"Open", "High", "Low", "Close"}.issubset(set(intraday.columns)):
        plot_candles(axes[0], intraday, f"{symbol} - 5m Candlestick (1 Month)")
    else:
        plot_candles(axes[0], daily.tail(60), f"{symbol} - Daily Candlestick Fallback (Last 60 Sessions)")

    plot_candles(axes[1], daily.tail(180), f"{symbol} - Daily Candlestick (2Y Context, last 180 sessions)")
    x2 = np.arange(len(daily.tail(180)))
    close_180 = close.tail(180).to_numpy()
    ema20_180 = ema(close, 20).tail(180).to_numpy()
    ema50_180 = ema(close, 50).tail(180).to_numpy()
    axes[1].plot(x2, close_180, color="#0f766e", linewidth=1.0, alpha=0.7, label="Close")
    axes[1].plot(x2, ema20_180, color="#1d4ed8", linewidth=1.0, alpha=0.8, label="EMA20")
    axes[1].plot(x2, ema50_180, color="#7c3aed", linewidth=1.0, alpha=0.8, label="EMA50")
    axes[1].axhline(high_2y, color="#16a34a", linestyle="--", linewidth=1.0, label="2Y High")
    axes[1].axhline(low_2y, color="#dc2626", linestyle="--", linewidth=1.0, label="2Y Low")
    axes[1].axhline(close_last, color="#111827", linestyle=":", linewidth=1.0, label="Current")
    axes[1].legend(loc="upper left", fontsize=8)

    # Pattern diagnostics panel (last 60 sessions): close + wedge trendlines + hammer markers.
    pdwin = daily.tail(60).copy()
    px = np.arange(len(pdwin))
    close_60 = pdwin["Close"].astype(float).to_numpy()
    axes[2].plot(px, close_60, color="#0f172a", linewidth=1.0, label="Close")

    wedge_win = pdwin.tail(40)
    wx = np.arange(len(wedge_win), dtype=float)
    if len(wedge_win) >= 20:
        hi = wedge_win["High"].astype(float).to_numpy()
        lo = wedge_win["Low"].astype(float).to_numpy()
        m_hi, b_hi = np.polyfit(wx, hi, 1)
        m_lo, b_lo = np.polyfit(wx, lo, 1)
        x_offset = len(pdwin) - len(wedge_win)
        wx_plot = wx + x_offset
        axes[2].plot(wx_plot, m_hi * wx + b_hi, color="#2563eb", linestyle="--", linewidth=1.0, label="Wedge High TL")
        axes[2].plot(wx_plot, m_lo * wx + b_lo, color="#dc2626", linestyle="--", linewidth=1.0, label="Wedge Low TL")

    hammer_x = []
    hammer_y = []
    for i, (_, row) in enumerate(pdwin.iterrows()):
        hs = _score_hammer(float(row["Open"]), float(row["High"]), float(row["Low"]), float(row["Close"]), 1.0)
        if hs >= 72:
            hammer_x.append(i)
            hammer_y.append(float(row["Low"]))
    if hammer_x:
        axes[2].scatter(hammer_x, hammer_y, color="#16a34a", s=18, marker="^", label="Hammer-like")

    axes[2].set_title(f"{symbol} - Pattern Diagnostics (Wedge + Hammer markers, last 60 sessions)")
    axes[2].grid(alpha=0.2)
    axes[2].legend(loc="upper left", fontsize=8)

    chart_path = chart_dir / f"{symbol}.png"
    fig.savefig(chart_path, dpi=130)
    plt.close(fig)

    metrics["pattern_ids"] = pattern_ids
    metrics["pattern_scores"] = {k: round(v, 2) for k, v in pattern_scores.items()}
    metrics["closest_pattern_id"] = closest_pid
    metrics["closest_pattern_score"] = round(closest_score, 2)
    metrics["closest_pattern_score_meaning"] = pattern_score_meaning(closest_score)
    metrics["closest_pattern_context"] = closest_pattern_context(closest_pid, metrics)
    metrics["chart_path"] = str(chart_path)
    return metrics


def load_pattern_repo() -> dict[str, dict[str, Any]]:
    raw = json.loads(PATTERN_PATH.read_text(encoding="utf-8"))
    return {p["id"]: p for p in raw}


def generate_pdf(
    run_dir: Path,
    digest_run_dir: Path,
    selected_symbols: list[str],
    impacts: dict[str, dict[str, Any]],
    technicals: dict[str, dict[str, Any]],
    pattern_repo: dict[str, dict[str, Any]],
) -> Path:
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    summary_rows = []
    for symbol in selected_symbols:
        imp = impacts[symbol]
        tech = technicals.get(symbol, {})
        closest_pattern = tech.get("closest_pattern_id", "") or "N/A"
        closest_score = tech.get("closest_pattern_score", "-")
        action_call = tech.get("action_call", "Hold")
        action_conf = tech.get("action_confidence_pct", "-")
        summary_rows.append(
            "<tr>"
            f"<td>{html.escape(symbol)}</td>"
            f"<td>{html.escape(imp['overall_sentiment'])}</td>"
            f"<td>{imp['positive']}/{imp['negative']}/{imp['neutral']}</td>"
            f"<td>{tech.get('range_position_pct', '-')}%</td>"
            f"<td>{tech.get('month_return_pct', '-')}%</td>"
            f"<td>{html.escape(str(action_call))} ({action_conf}%)</td>"
            f"<td>{html.escape(str(closest_pattern))} ({closest_score})</td>"
            "</tr>"
        )
    summary_table = "\n".join(summary_rows) if summary_rows else "<tr><td colspan='7'>No impacted F&O symbols found.</td></tr>"

    detail_blocks = []
    for symbol in selected_symbols:
        imp = impacts[symbol]
        tech = technicals.get(symbol, {})
        events = imp["events"][:5]
        catalyst_items = []
        for e in events:
            metrics_html = ""
            if e.key_metrics:
                safe_metrics = ", ".join(html.escape(m) for m in e.key_metrics[:4])
                metrics_html = f"<div class='metric-note'><strong>Doc Metrics:</strong> {safe_metrics}</div>"
            catalyst_items.append(
                f"<li><strong>{html.escape(e.source)}</strong>: {html.escape(e.title)} "
                f"(<em>{html.escape(e.sentiment)}</em>){metrics_html}</li>"
            )
        catalysts = "".join(catalyst_items) or "<li>No major catalysts captured.</li>"

        patterns = tech.get("pattern_ids", [])
        pattern_lines = []
        for pid in patterns:
            p = pattern_repo.get(pid, {"name": pid, "bias": "neutral", "description": ""})
            score = tech.get("pattern_scores", {}).get(pid, "-")
            pattern_lines.append(
                f"<li><strong>{html.escape(p['name'])}</strong> [{html.escape(p.get('bias','neutral'))}] - "
                f"{html.escape(p.get('description',''))} (score: {score})</li>"
            )
        pattern_html = "".join(pattern_lines) or "<li>No supported pattern trigger detected.</li>"

        closest_id = tech.get("closest_pattern_id", "")
        closest = pattern_repo.get(closest_id, {"name": closest_id, "bias": "neutral", "description": ""})
        closest_name = closest.get("name", "").strip() or "N/A"
        score_meaning = tech.get("closest_pattern_score_meaning", "")
        score_context = tech.get("closest_pattern_context", "")
        action_call = tech.get("action_call", "Hold")
        action_conf = tech.get("action_confidence_pct", "-")
        decision_score = tech.get("decision_score", "-")
        decision_components = tech.get("decision_components", {}) or {}
        decision_reasoning = tech.get("decision_reasoning", []) or []
        decision_components_html = (
            f"news {decision_components.get('news','-')}, trend {decision_components.get('trend','-')}, "
            f"momentum {decision_components.get('momentum','-')}, range {decision_components.get('range','-')}, "
            f"closest_pattern {decision_components.get('closest_pattern','-')}, triggered_patterns {decision_components.get('triggered_patterns','-')}"
        )
        decision_reasoning_html = "".join(f"<li>{html.escape(str(r))}</li>" for r in decision_reasoning)
        closest_html = (
            f"<p class='metrics'><strong>Closest Pattern:</strong> "
            f"{html.escape(closest_name)} "
            f"[{html.escape(closest.get('bias','neutral'))}] "
            f"(score: {tech.get('closest_pattern_score','-')})</p>"
            f"<p class='metrics'><strong>What this score means:</strong> {html.escape(str(score_meaning))}</p>"
            f"<p class='metrics'><strong>Why it matched:</strong> {html.escape(str(score_context))}</p>"
        )

        chart_rel = Path(tech.get("chart_path", "")).name if tech.get("chart_path") else ""
        chart_html = (
            f"<img src='charts/{html.escape(chart_rel)}' alt='{html.escape(symbol)} chart'/>"
            if chart_rel else ""
        )

        detail_blocks.append(
            f"""
            <div class='card'>
              <h3>{html.escape(symbol)}</h3>
              <p class='metrics'>
                Close: {tech.get('close','-')} | 2Y High/Low: {tech.get('high_2y','-')} / {tech.get('low_2y','-')} |
                Range Position: {tech.get('range_position_pct','-')}% | RSI14: {tech.get('rsi14','-')}
              </p>
              <p class='metrics'>SMA20: {tech.get('sma20','-')} | SMA50: {tech.get('sma50','-')} | EMA20: {tech.get('ema20','-')} | EMA50: {tech.get('ema50','-')}</p>
              <p class='metrics'>MACD: {tech.get('macd','-')} | Signal: {tech.get('macd_signal','-')} | Hist: {tech.get('macd_hist','-')} | ATR14: {tech.get('atr14','-')}</p>
              <p class='metrics'>MFI14: {tech.get('mfi14','-')} | MSI25: {tech.get('msi25','-')} | Stoch%K14: {tech.get('stoch_k14','-')} | 1M Return: {tech.get('month_return_pct','-')}%</p>
              <p class='metrics'><strong>Action Call:</strong> {html.escape(str(action_call))} (confidence: {action_conf}%, score: {decision_score})</p>
              <p class='metrics'><strong>Decision Components:</strong> {html.escape(decision_components_html)}</p>
              {closest_html}
              <h4>News Catalysts</h4>
              <ul>{catalysts}</ul>
              <h4>Decision Reasoning</h4>
              <ul>{decision_reasoning_html or '<li>No detailed reasoning generated.</li>'}</ul>
              <h4>Pattern Signals</h4>
              <ul>{pattern_html}</ul>
              {chart_html}
            </div>
            """
        )

    html_doc = f"""
<!DOCTYPE html>
<html>
<head>
  <meta charset='utf-8'/>
  <style>
    @page {{ size: A4; margin: 15mm; }}
    body {{ font-family: Arial, sans-serif; color: #0f172a; line-height: 1.45; }}
    h1 {{ color: #0f766e; border-bottom: 2px solid #99f6e4; padding-bottom: 6px; }}
    h2 {{ color: #115e59; margin-top: 18px; border-bottom: 1px solid #d1d5db; padding-bottom: 4px; }}
    h3 {{ color: #1e293b; margin-bottom: 4px; }}
    h4 {{ color: #334155; margin-bottom: 4px; }}
    .meta {{ font-size: 11px; color: #475569; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 11px; }}
    th, td {{ border: 1px solid #cbd5e1; padding: 6px; text-align: left; vertical-align: top; }}
    th {{ background: #f1f5f9; }}
    .card {{ page-break-inside: avoid; border: 1px solid #e2e8f0; border-radius: 6px; padding: 10px; margin: 10px 0; }}
    .metrics {{ font-size: 11px; color: #334155; }}
    ul {{ margin-top: 4px; }}
    li {{ margin: 4px 0; font-size: 11px; }}
    .metric-note {{ margin-top: 4px; color: #334155; font-size: 10px; }}
    img {{ width: 100%; margin-top: 8px; border: 1px solid #cbd5e1; }}
  </style>
</head>
<body>
  <h1>NSE Technical Impact Report</h1>
  <p class='meta'>Generated: {generated_at}</p>
  <p class='meta'>Input digest run: {html.escape(digest_run_dir.name)} | Pattern repository: {html.escape(str(PATTERN_PATH))}</p>

  <h2>Executive Summary</h2>
  <p>News-to-stock impact analysis was performed on latest digest items, then intersected with NSE F&O symbols.
  Technical checks include 1-month 5m candlestick context, 2-year range positioning, SMA/EMA, RSI, MSI, MFI, MACD, ATR, stochastic and rule-based/closest-pattern detection.</p>

  <h2>Impacted F&O Intersection</h2>
  <table>
    <thead>
      <tr><th>Symbol</th><th>Overall Sentiment</th><th>Pos/Neg/Neu Events</th><th>2Y Range Position</th><th>1M Return</th><th>Action (Confidence)</th><th>Closest Pattern</th></tr>
    </thead>
    <tbody>{summary_table}</tbody>
  </table>

  <h2>Detailed Technical Cards</h2>
  {''.join(detail_blocks)}
</body>
</html>
"""

    pdf_path = run_dir / "nse_technical_impact_report.pdf"
    HTML(string=html_doc, base_url=str(run_dir)).write_pdf(str(pdf_path))
    return pdf_path


def get_telegram_credentials() -> tuple[str, str]:
    db_path = Path("/home/azureuser/connector/conversations/connector.db")
    with sqlite3.connect(str(db_path)) as conn:
        token_row = conn.execute("SELECT value FROM credentials WHERE key='TELEGRAM_BOT_TOKEN'").fetchone()
        chat_row = conn.execute("SELECT chat_id FROM sessions LIMIT 1").fetchone()
    token = token_row[0] if token_row else ""
    chat_id = str(chat_row[0]) if chat_row else ""
    if not token or not chat_id:
        raise RuntimeError("Missing Telegram bot token/chat id in connector DB")
    return token, chat_id


def send_pdf_to_telegram(pdf_path: Path, caption: str) -> None:
    token, chat_id = get_telegram_credentials()
    cmd = [
        "curl", "-sS", "-X", "POST",
        f"https://api.telegram.org/bot{token}/sendDocument",
        "-F", f"chat_id={chat_id}",
        "-F", f"document=@{pdf_path}",
        "-F", f"caption={caption}",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise RuntimeError(f"Telegram send failed: {result.stderr.strip()}")
    if '"ok":true' not in result.stdout:
        raise RuntimeError(f"Telegram API error: {result.stdout[:300]}")


def keep_recent_runs(max_runs: int = 21) -> None:
    runs = sorted([p for p in RUNS_DIR.iterdir() if p.is_dir()])
    for old in runs[:-max_runs]:
        for file in sorted(old.rglob("*"), reverse=True):
            if file.is_file():
                file.unlink(missing_ok=True)
        for d in sorted(old.rglob("*"), reverse=True):
            if d.is_dir():
                d.rmdir()
        old.rmdir()


def main() -> int:
    run_stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = RUNS_DIR / run_stamp
    chart_dir = run_dir / "charts"
    run_dir.mkdir(parents=True, exist_ok=True)
    chart_dir.mkdir(parents=True, exist_ok=True)
    logger = RunLogger(run_dir / "run.log")

    try:
        logger.log("Starting nse-technical-analyst")
        digest_run_dir, headlines, nse_items = load_latest_digest(logger)

        fo_symbols = load_fo_symbols(logger)
        logger.log(f"F&O symbols loaded: {len(fo_symbols)}")

        company_map = load_equity_company_map(logger)
        logger.log(f"Equity company map loaded: {len(company_map)}")

        events = extract_impacts(headlines, nse_items, fo_symbols, company_map, logger)
        logger.log(f"Impact events extracted: {len(events)}")

        impacts = aggregate_impacts(events)
        intersect_symbols = list(impacts.keys())
        logger.log(f"Impacted F&O intersection symbols: {len(intersect_symbols)}")

        if not intersect_symbols:
            raise RuntimeError("No impacted F&O stocks identified from current news set")

        # Rank by absolute net score and total event count.
        ranked = sorted(
            intersect_symbols,
            key=lambda s: (abs(impacts[s]["net_score"]), len(impacts[s]["events"])),
            reverse=True,
        )
        selected = ranked[:MAX_SYMBOLS]
        logger.log(f"Selected symbols for technical analysis: {', '.join(selected)}")

        technicals: dict[str, dict[str, Any]] = {}
        for symbol in selected:
            try:
                technicals[symbol] = analyze_symbol(symbol, logger, chart_dir)
            except Exception as e:
                logger.log(f"Skipped {symbol}: {e}")

        selected = [s for s in selected if s in technicals]
        if not selected:
            raise RuntimeError("No symbols had usable OHLC data for technical analysis")

        pattern_repo = load_pattern_repo()
        for symbol in selected:
            decision = compute_trade_decision(symbol, impacts[symbol], technicals[symbol], pattern_repo)
            technicals[symbol].update(decision)
        pdf_path = generate_pdf(run_dir, digest_run_dir, selected, impacts, technicals, pattern_repo)
        logger.log(f"PDF generated: {pdf_path} ({pdf_path.stat().st_size} bytes)")

        report_data = {
            "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "digest_run": digest_run_dir.name,
            "impacted_symbols": len(intersect_symbols),
            "analyzed_symbols": selected,
            "fo_symbol_count": len(fo_symbols),
            "pattern_repo": pattern_repo,
            "impacts": serialize_impacts({s: impacts[s] for s in selected}),
            "technicals": {s: technicals[s] for s in selected},
        }
        (run_dir / "report_data.json").write_text(json.dumps(report_data, indent=2), encoding="utf-8")

        summary = {
            "digest_run": digest_run_dir.name,
            "impacted_symbols": len(intersect_symbols),
            "analyzed_symbols": selected,
            "fo_symbol_count": len(fo_symbols),
        }
        (run_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")

        caption = f"📊 NSE Technical Impact Report ({datetime.now().strftime('%Y-%m-%d')})"
        send_pdf_to_telegram(pdf_path, caption)
        logger.log("Telegram delivery: success")

        subprocess.run(
            [
                "python3",
                "/home/azureuser/capabilities/agent-framework/orchestrator_client.py",
                "send",
                "--from",
                "nse-technical-analyst",
                "--to",
                "master",
                "--message",
                f"Technical report sent. Run={run_stamp} symbols={len(selected)}",
            ],
            capture_output=True,
            timeout=20,
        )

        keep_recent_runs(21)
        return 0

    except Exception as e:
        logger.log(f"FAILED: {e}")
        subprocess.run(
            [
                "python3",
                "/home/azureuser/capabilities/agent-framework/orchestrator_client.py",
                "send",
                "--from",
                "nse-technical-analyst",
                "--to",
                "telegram",
                "--message",
                f"❌ nse-technical-analyst failed: {str(e)[:250]}",
            ],
            capture_output=True,
            timeout=20,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())
