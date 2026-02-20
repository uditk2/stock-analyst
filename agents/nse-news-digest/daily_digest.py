#!/usr/bin/env python3
"""Daily NSE + Business News digest generator.

Workflow:
1. Launch headed Chromium (under xvfb in scheduled runs) and browse sources carefully.
2. Discover/download NSE XML feed.
3. Collect business headlines from TOI, Economic Times, and Hindustan Times.
4. Produce concise key insights.
5. Generate PDF and send to Telegram.
"""

from __future__ import annotations

import html
import json
import random
import re
import sqlite3
import subprocess
import sys
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable
import xml.etree.ElementTree as ET

from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
from weasyprint import HTML


BASE_DIR = Path(__file__).resolve().parent
RUNS_DIR = BASE_DIR / "runs"
RUNS_DIR.mkdir(parents=True, exist_ok=True)

IST_OFFSET = "+05:30"
UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
)

CONFIG_PATH = BASE_DIR / "news_config.json"

NSE_ENTRY_URLS = [
    "https://www.nseindia.com/",
    "https://www.nseindia.com/rss-feed",
]

NSE_XML_CANDIDATES = [
    "https://nsearchives.nseindia.com/content/RSS/Online_announcements.xml",
    "https://nsearchives.nseindia.com/content/RSS/Corporate_announcements.xml",
    "https://nsearchives.nseindia.com/content/RSS/Market_events.xml",
]

DEFAULT_CONFIG = {
    "news_sources": [
        {
            "name": "Times of India",
            "url": "https://timesofindia.indiatimes.com/business",
            "domain": "timesofindia.indiatimes.com",
            "category": "business",
            "enabled": True,
        },
        {
            "name": "Economic Times",
            "url": "https://economictimes.indiatimes.com/markets",
            "domain": "economictimes.indiatimes.com",
            "category": "business",
            "enabled": True,
        },
        {
            "name": "Hindustan Times",
            "url": "https://www.hindustantimes.com/business",
            "domain": "www.hindustantimes.com",
            "category": "business",
            "enabled": True,
        },
        {
            "name": "Reuters World",
            "url": "https://www.reuters.com/world/",
            "domain": "www.reuters.com",
            "category": "geopolitical",
            "enabled": True,
        },
        {
            "name": "Al Jazeera World",
            "url": "https://www.aljazeera.com/news/",
            "domain": "www.aljazeera.com",
            "category": "geopolitical",
            "enabled": True,
        },
        {
            "name": "Reuters Commodities",
            "url": "https://www.reuters.com/markets/commodities/",
            "domain": "www.reuters.com",
            "category": "commodities",
            "enabled": True,
        },
        {
            "name": "Economic Times Commodities",
            "url": "https://economictimes.indiatimes.com/markets/commodities",
            "domain": "economictimes.indiatimes.com",
            "category": "commodities",
            "enabled": True,
        },
    ],
    "report_sections": [
        {"title": "Business News", "category": "business"},
        {"title": "Geopolitical News", "category": "geopolitical"},
        {"title": "Commodity News", "category": "commodities"},
    ],
    "themes": {
        "Markets": ["nifty", "sensex", "stocks", "share", "market", "trading", "index"],
        "Earnings": ["profit", "loss", "results", "q1", "q2", "q3", "q4", "earnings"],
        "Macro Policy": ["rbi", "inflation", "gdp", "fiscal", "budget", "repo", "policy"],
        "Deals & IPO": ["ipo", "stake", "acquisition", "merger", "deal", "listing"],
        "Commodities & FX": ["oil", "crude", "gold", "rupee", "dollar", "commodity"],
        "Geopolitics": ["war", "sanctions", "election", "diplomatic", "china", "us", "middle east"],
        "Technology & AI": ["ai", "artificial intelligence", "semiconductor", "tech", "cloud"],
    },
    "overlap_keywords": ["ipo", "rbi", "earnings", "inflation", "nifty", "rupee", "oil", "gold", "sanctions"],
}


@dataclass
class Headline:
    source: str
    title: str
    url: str
    category: str


def load_config() -> dict[str, Any]:
    """Load configurable source/topic settings from disk."""
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if not CONFIG_PATH.exists():
        return cfg
    try:
        custom = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if isinstance(custom, dict):
            for key in ("news_sources", "report_sections", "themes", "overlap_keywords"):
                if key in custom and custom[key]:
                    cfg[key] = custom[key]
    except Exception:
        # Keep defaults if config file is malformed.
        pass
    return cfg


def now_ist_str() -> str:
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")


def sleep_human(min_s: float = 1.2, max_s: float = 2.8) -> None:
    time.sleep(random.uniform(min_s, max_s))


def clean_text(text: str) -> str:
    t = re.sub(r"\s+", " ", text or "").strip()
    return html.unescape(t)


def dedupe_headlines(items: Iterable[Headline], limit: int = 25) -> list[Headline]:
    out: list[Headline] = []
    seen: set[str] = set()
    for item in items:
        key = item.title.lower()
        if len(key) < 30:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
        if len(out) >= limit:
            break
    return out


def extract_links_from_html(source: str, domain: str, category: str, html_content: str) -> list[Headline]:
    # Simple regex-based anchor extraction to avoid extra dependencies.
    anchors = re.findall(r'<a[^>]+href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html_content, flags=re.I | re.S)
    candidates: list[Headline] = []
    for href, inner in anchors:
        title = clean_text(re.sub(r"<[^>]+>", " ", inner))
        if len(title) < 35:
            continue
        if any(skip in title.lower() for skip in ["subscribe", "sign in", "advert", "cookie", "privacy"]):
            continue
        if href.startswith("/"):
            href = f"https://{domain}{href}"
        if not href.startswith("http"):
            continue
        if domain not in href:
            continue
        candidates.append(Headline(source=source, title=title, url=href, category=category))
    return dedupe_headlines(candidates)


def parse_nse_xml(xml_text: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []

    def split_description(desc: str) -> tuple[str, str]:
        """Split NSE description into summary and subject."""
        if "|SUBJECT:" in desc:
            left, right = desc.split("|SUBJECT:", 1)
            return clean_text(left), clean_text(right)
        return clean_text(desc), ""

    def normalize_title(title: str, summary: str) -> str:
        """Replace generic titles with a more specific lead."""
        generic = {"announcement", "latest announcements", "nse news - latest announcements"}
        cleaned = clean_text(title)
        if cleaned.lower() not in generic:
            return cleaned
        # Try to infer entity from summary prefix.
        m = re.match(r"^([A-Za-z0-9 .,&()'/-]{3,80}) has informed", summary, flags=re.I)
        if m:
            return clean_text(m.group(1))
        return cleaned

    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError:
        # Some feeds include leading junk, fallback to basic title extraction.
        titles = re.findall(r"<title>(.*?)</title>", xml_text, flags=re.I | re.S)
        links = re.findall(r"<link>(.*?)</link>", xml_text, flags=re.I | re.S)
        descriptions = re.findall(r"<description>(.*?)</description>", xml_text, flags=re.I | re.S)
        pub_dates = re.findall(r"<pubDate>(.*?)</pubDate>", xml_text, flags=re.I | re.S)
        for i, title in enumerate(titles[:25]):
            link = links[i] if i < len(links) else ""
            desc = clean_text(descriptions[i]) if i < len(descriptions) else ""
            summary, subject = split_description(desc)
            norm_title = normalize_title(title, summary)
            pub_date = clean_text(pub_dates[i]) if i < len(pub_dates) else ""
            entries.append(
                {
                    "title": norm_title,
                    "link": clean_text(link),
                    "pubDate": pub_date,
                    "summary": summary,
                    "subject": subject,
                }
            )
        return entries

    # Handles both RSS and Atom-like forms.
    for item in root.findall(".//item")[:40]:
        raw_title = clean_text(item.findtext("title", default=""))
        link = clean_text(item.findtext("link", default=""))
        desc = clean_text(item.findtext("description", default=""))
        pub_date = clean_text(item.findtext("pubDate", default=""))
        summary, subject = split_description(desc)
        title = normalize_title(raw_title, summary)
        if title:
            entries.append(
                {
                    "title": title,
                    "link": link,
                    "pubDate": pub_date,
                    "summary": summary,
                    "subject": subject,
                }
            )

    if not entries:
        for entry in root.findall(".//entry")[:40]:
            raw_title = clean_text(entry.findtext("title", default=""))
            link_el = entry.find("link")
            link = clean_text(link_el.get("href", "")) if link_el is not None else ""
            desc = clean_text(entry.findtext("summary", default=""))
            pub_date = clean_text(entry.findtext("updated", default=""))
            summary, subject = split_description(desc)
            title = normalize_title(raw_title, summary)
            if title:
                entries.append(
                    {
                        "title": title,
                        "link": link,
                        "pubDate": pub_date,
                        "summary": summary,
                        "subject": subject,
                    }
                )

    return entries


def make_insights(
    news_by_source: dict[str, list[Headline]],
    nse_items: list[dict[str, str]],
    config: dict[str, Any],
) -> list[str]:
    all_titles = [h.title for items in news_by_source.values() for h in items]
    theme_counts: dict[str, int] = defaultdict(int)
    themes = config.get("themes", {})

    for title in all_titles:
        t = title.lower()
        for theme, words in themes.items():
            if any(w in t for w in words):
                theme_counts[theme] += 1

    ranked = sorted(theme_counts.items(), key=lambda x: x[1], reverse=True)

    insights: list[str] = []
    if ranked:
        top_theme, top_count = ranked[0]
        insights.append(
            f"Top business narrative today is '{top_theme}' with {top_count} headline mentions across TOI/ET/HT."
        )

    if len(ranked) > 1:
        second_theme, second_count = ranked[1]
        insights.append(
            f"Secondary focus is '{second_theme}' ({second_count} mentions), indicating broad multi-sector coverage."
        )

    src_counts = {k: len(v) for k, v in news_by_source.items()}
    insights.append(
        "Headline capture counts: "
        + ", ".join(f"{k}={v}" for k, v in src_counts.items())
        + "."
    )
    category_counts: dict[str, int] = defaultdict(int)
    for items in news_by_source.values():
        for item in items:
            category_counts[item.category] += 1
    if category_counts:
        insights.append(
            "Category mix: "
            + ", ".join(f"{k}={v}" for k, v in category_counts.items())
            + "."
        )

    if nse_items:
        nse_preview = "; ".join(item["title"] for item in nse_items[:2])
        insights.append(
            f"NSE XML feed returned {len(nse_items)} announcement entries; top items include: {nse_preview}."
        )
    else:
        insights.append("NSE XML announcements could not be parsed today; rerun recommended with fresh session headers.")

    overlap_keywords = config.get("overlap_keywords", [])
    overlap_hits = {
        kw: sum(1 for t in all_titles if kw in t.lower())
        for kw in overlap_keywords
    }
    overlap_hits = {k: v for k, v in overlap_hits.items() if v > 0}
    if overlap_hits:
        joined = ", ".join(f"{k}={v}" for k, v in sorted(overlap_hits.items(), key=lambda x: x[1], reverse=True))
        insights.append(f"Cross-source recurring keywords: {joined}.")

    return insights[:6]


def render_pdf(
    run_dir: Path,
    news_by_source: dict[str, list[Headline]],
    nse_items: list[dict[str, str]],
    insights: list[str],
    config: dict[str, Any],
) -> Path:
    generated_at = now_ist_str()
    nse_xml_path = run_dir / "nse_announcements.xml"

    def headlines_html(items: list[Headline]) -> str:
        if not items:
            return "<li>No headlines captured</li>"
        return "\n".join(
            f"<li><a href='{html.escape(i.url)}'>{html.escape(i.title)}</a></li>" for i in items[:12]
        )

    nse_rows = "\n".join(
        (
            "<tr>"
            f"<td><strong>{html.escape(item['title'])}</strong></td>"
            f"<td>{html.escape(item.get('subject', '')) or '-'}</td>"
            f"<td>{html.escape(item.get('summary', '')) or '-'}</td>"
            f"<td>{html.escape(item.get('pubDate', ''))}</td>"
            f"<td>{('<a href=\"' + html.escape(item.get('link', '')) + '\">Open</a>') if item.get('link') else '-'}</td>"
            "</tr>"
        )
        for item in nse_items[:20]
    ) or "<tr><td colspan='5'>No NSE entries available</td></tr>"

    insights_html = "\n".join(f"<li>{html.escape(x)}</li>" for x in insights)

    by_category: dict[str, list[Headline]] = defaultdict(list)
    for items in news_by_source.values():
        for item in items:
            by_category[item.category].append(item)
    for cat, items in by_category.items():
        by_category[cat] = dedupe_headlines(items, limit=40)

    def section_html(title: str, category: str) -> str:
        cat_items = by_category.get(category, [])
        if not cat_items:
            return f"<h2>{html.escape(title)}</h2><ul><li>No headlines captured</li></ul>"

        grouped: dict[str, list[Headline]] = defaultdict(list)
        for h in cat_items:
            grouped[h.source].append(h)

        chunks = [f"<h2>{html.escape(title)}</h2>"]
        for source_name, items in grouped.items():
            chunks.append(f"<h3>{html.escape(source_name)}</h3>")
            chunks.append(f"<ul>{headlines_html(items)}</ul>")
        return "\n".join(chunks)

    sections = config.get("report_sections", [])
    news_sections_html = "\n".join(
        section_html(sec.get("title", sec.get("category", "News")), sec.get("category", ""))
        for sec in sections
    )

    html_doc = f"""
<!DOCTYPE html>
<html>
<head>
  <meta charset="utf-8" />
  <style>
    @page {{ size: A4; margin: 16mm; }}
    body {{ font-family: Arial, sans-serif; color: #111827; line-height: 1.5; }}
    h1 {{ color: #0f766e; border-bottom: 2px solid #99f6e4; padding-bottom: 6px; margin-bottom: 8px; }}
    h2 {{ color: #115e59; margin-top: 20px; border-bottom: 1px solid #d1d5db; padding-bottom: 4px; }}
    .meta {{ color: #4b5563; font-size: 12px; margin-bottom: 12px; }}
    ul {{ margin-top: 6px; }}
    li {{ margin: 6px 0; font-size: 12px; }}
    table {{ border-collapse: collapse; width: 100%; font-size: 11px; }}
    th, td {{ border: 1px solid #d1d5db; padding: 6px; vertical-align: top; text-align: left; }}
    th {{ background: #f3f4f6; }}
    .small {{ font-size: 11px; color: #4b5563; }}
    a {{ color: #1d4ed8; text-decoration: none; }}
  </style>
</head>
<body>
  <h1>Daily Market News Digest</h1>
  <div class="meta">Generated: {html.escape(generated_at)} | Timezone: IST | Agent: nse-news-digest</div>

  <h2>Key Insights</h2>
  <ul>{insights_html}</ul>

  <h2>NSE Daily XML Snapshot</h2>
  <div class="small">Saved XML: {html.escape(str(nse_xml_path))}</div>
  <table>
    <thead><tr><th>Company / Entity</th><th>Subject</th><th>Details</th><th>Published</th><th>Link</th></tr></thead>
    <tbody>{nse_rows}</tbody>
  </table>

  {news_sections_html}
</body>
</html>
"""

    pdf_path = run_dir / "daily_market_news_digest.pdf"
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
        raise RuntimeError("Missing Telegram credentials in connector DB")
    return token, chat_id


def send_pdf_to_telegram(pdf_path: Path, caption: str) -> None:
    token, chat_id = get_telegram_credentials()
    cmd = [
        "curl",
        "-sS",
        "-X",
        "POST",
        f"https://api.telegram.org/bot{token}/sendDocument",
        "-F",
        f"chat_id={chat_id}",
        "-F",
        f"document=@{pdf_path}",
        "-F",
        f"caption={caption}",
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise RuntimeError(f"Telegram send failed: {result.stderr.strip()}")
    if '"ok":true' not in result.stdout:
        raise RuntimeError(f"Telegram API error: {result.stdout[:300]}")


def extract_nse_xml(page, run_dir: Path) -> tuple[str, list[dict[str, str]], str]:
    xml_candidates: list[str] = []
    last_err = ""

    # Warm-up and discovery through official pages.
    for url in NSE_ENTRY_URLS:
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            sleep_human(2.0, 3.5)
            html_content = page.content()
            links = re.findall(r'href=["\']([^"\']+\.xml)["\']', html_content, flags=re.I)
            for link in links:
                link = link.strip()
                if link.startswith("/"):
                    link = f"https://www.nseindia.com{link}"
                if link.startswith("http"):
                    xml_candidates.append(link)
        except Exception as e:
            last_err = str(e)

    xml_candidates.extend(NSE_XML_CANDIDATES)

    # Preserve order while removing duplicates.
    seen: set[str] = set()
    deduped: list[str] = []
    for x in xml_candidates:
        if x not in seen:
            seen.add(x)
            deduped.append(x)

    for xml_url in deduped:
        try:
            page.goto(xml_url, wait_until="domcontentloaded", timeout=45000)
            sleep_human(1.5, 2.8)
            content = page.content()
            # page.content() wraps XML in html/body sometimes; also try direct text.
            if "<rss" in content.lower() or "<?xml" in content.lower() or "<item>" in content.lower():
                xml_text = content
            else:
                xml_text = page.inner_text("body")

            # normalize extracted body-only XML
            if "<rss" in xml_text.lower() and "<?xml" not in xml_text.lower():
                xml_text = "<?xml version='1.0' encoding='UTF-8'?>\n" + xml_text

            items = parse_nse_xml(xml_text)
            if items:
                xml_path = run_dir / "nse_announcements.xml"
                xml_path.write_text(xml_text, encoding="utf-8")
                return xml_text, items, xml_url
        except Exception as e:
            last_err = str(e)
            continue

    raise RuntimeError(f"Unable to fetch NSE XML feed. Last error: {last_err}")


def collect_headlines(page, source_config: list[dict[str, Any]]) -> dict[str, list[Headline]]:
    out: dict[str, list[Headline]] = {}
    for src in source_config:
        if not src.get("enabled", True):
            continue
        name = src.get("name", "Unknown")
        url = src.get("url", "")
        domain = src.get("domain", "")
        category = src.get("category", "business")
        if not url or not domain:
            out[name] = []
            continue
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=60000)
            sleep_human(2.0, 4.0)
            content = page.content()
            out[name] = extract_links_from_html(name, domain, category, content)
        except Exception:
            out[name] = []
    return out


def serialize_headlines(news_by_source: dict[str, list[Headline]]) -> dict[str, list[dict[str, str]]]:
    out: dict[str, list[dict[str, str]]] = {}
    for source, items in news_by_source.items():
        out[source] = [
            {
                "source": h.source,
                "title": h.title,
                "url": h.url,
                "category": h.category,
            }
            for h in items
        ]
    return out


def main() -> int:
    now = datetime.now().astimezone()
    run_stamp = now.strftime("%Y%m%d_%H%M%S")
    run_dir = RUNS_DIR / run_stamp
    run_dir.mkdir(parents=True, exist_ok=True)
    log_path = run_dir / "run.log"

    def log(msg: str) -> None:
        line = f"[{datetime.now().isoformat()}] {msg}"
        print(line, flush=True)
        with log_path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")

    config = load_config()
    source_config = config.get("news_sources", [])
    log("Starting daily digest job")
    log(f"Loaded config from {CONFIG_PATH if CONFIG_PATH.exists() else 'built-in defaults'}")

    pw = None
    browser = None
    try:
        pw = sync_playwright().start()
        browser = pw.chromium.launch(
            headless=False,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
            ],
        )
        context = browser.new_context(
            user_agent=UA,
            viewport={"width": 1440, "height": 900},
            locale="en-IN",
            timezone_id="Asia/Kolkata",
            ignore_https_errors=True,
        )
        page = context.new_page()

        log("Fetching NSE XML feed")
        nse_xml_text, nse_items, nse_xml_url = extract_nse_xml(page, run_dir)
        log(f"NSE XML source: {nse_xml_url}")
        log(f"NSE items parsed: {len(nse_items)}")

        log("Collecting configured headlines (business + geopolitical + commodities)")
        news_by_source = collect_headlines(page, source_config)
        for source_name, items in news_by_source.items():
            log(f"{source_name}: {len(items)} headlines")

        category_counts: dict[str, int] = defaultdict(int)
        for items in news_by_source.values():
            for item in items:
                category_counts[item.category] += 1

        payload = {
            "generated_at": now_ist_str(),
            "nse_xml_url": nse_xml_url,
            "nse_items_count": len(nse_items),
            "source_counts": {k: len(v) for k, v in news_by_source.items()},
            "category_counts": dict(category_counts),
            "config_path": str(CONFIG_PATH),
        }
        (run_dir / "metadata.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
        (run_dir / "headlines.json").write_text(
            json.dumps(serialize_headlines(news_by_source), indent=2),
            encoding="utf-8",
        )
        (run_dir / "nse_items.json").write_text(
            json.dumps(nse_items, indent=2),
            encoding="utf-8",
        )

        insights = make_insights(news_by_source, nse_items, config)
        pdf_path = render_pdf(run_dir, news_by_source, nse_items, insights, config)
        log(f"PDF generated: {pdf_path} ({pdf_path.stat().st_size} bytes)")

        caption = f"📈 Daily NSE + Business + Geopolitics + Commodities Digest ({now.strftime('%Y-%m-%d')})"
        send_pdf_to_telegram(pdf_path, caption)
        log("Telegram delivery: success")

        # Notify orchestrator for observability.
        subprocess.run(
            [
                "python3",
                "/home/azureuser/capabilities/agent-framework/orchestrator_client.py",
                "send",
                "--from",
                "nse-news-digest",
                "--to",
                "master",
                "--message",
                f"Daily digest sent. PDF: {pdf_path}",
            ],
            capture_output=True,
            timeout=15,
        )

        # Keep recent run directories only.
        runs = sorted([p for p in RUNS_DIR.iterdir() if p.is_dir()])
        for old in runs[:-21]:
            for child in old.rglob("*"):
                if child.is_file():
                    child.unlink(missing_ok=True)
            for child in sorted(old.rglob("*"), reverse=True):
                if child.is_dir():
                    child.rmdir()
            old.rmdir()

        return 0

    except PlaywrightTimeoutError as e:
        log(f"Playwright timeout: {e}")
        return 2
    except Exception as e:
        log(f"Job failed: {e}")
        subprocess.run(
            [
                "python3",
                "/home/azureuser/capabilities/agent-framework/orchestrator_client.py",
                "send",
                "--from",
                "nse-news-digest",
                "--to",
                "telegram",
                "--message",
                f"❌ nse-news-digest failed: {str(e)[:250]}",
            ],
            capture_output=True,
            timeout=15,
        )
        return 1
    finally:
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        if pw:
            try:
                pw.stop()
            except Exception:
                pass


if __name__ == "__main__":
    sys.exit(main())
