import os
import re
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from urllib.parse import quote
import requests
from bs4 import BeautifulSoup

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
KST = timezone(timedelta(hours=9))
NOW_KST = datetime.now(KST)
CUTOFF_KST = NOW_KST - timedelta(hours=72)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
}


def get_candidate_models():
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}"
    resp = requests.get(url, timeout=20)
    resp.raise_for_status()
    models = resp.json().get("models", [])

    exclude_words = ["tts", "image", "audio", "video", "embedding", "robotics", "computer-use", "thinking", "learnlm", "transcribe", "nano"]
    valid = [
        m["name"] for m in models
        if "generateContent" in m.get("supportedGenerationMethods", [])
        and "gemini" in m["name"].lower()
        and not any(ex in m["name"].lower() for ex in exclude_words)
    ]

    priority = [
        "models/gemini-3.5-flash-lite",
        "models/gemini-3.5-flash",
        "models/gemini-3.1-flash-lite",
        "models/gemini-flash-lite-latest",
        "models/gemini-flash-latest",
    ]
    ordered = [m for m in priority if m in valid]
    ordered += [m for m in valid if m not in ordered]
    return ordered


def clean_html(raw_text):
    if not raw_text:
        return ""
    soup = BeautifulSoup(raw_text, "html.parser")
    return " ".join(soup.get_text(separator=" ").split())


def fetch_direct_article_body(url):
    if "news.google.com" in url:
        return ""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=6)
        if resp.status_code != 200:
            return ""
        resp.encoding = resp.apparent_encoding or "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "header", "footer", "nav", "aside"]):
            tag.decompose()
        text = " ".join(soup.get_text(separator=" ").split())
        return text[:1000]
    except Exception:
        return ""


def fetch_news():
    items = []
    seen_titles = set()
    fire_keywords = ["화재", "불이 나", "불나", "전소", "진화", "완진", "발화", "화상", "연기 흡입"]

    direct_feeds = [
        ("연합뉴스", "https://www.yna.co.kr/rss/society.xml"),
        ("연합뉴스", "https://www.yna.co.kr/rss/local.xml"),
        ("SBS", "https://news.sbs.co.kr/news/SectionRssFeed.do?sectionId=03&plink=RSSREADER"),
        ("매일경제", "https://www.mk.co.kr/rss/50400012/"),
        ("동아일보", "https://rss.donga.com/national.xml"),
        ("경향신문", "https://www.khan.co.kr/rss/rssdata/society_news.xml"),
    ]

    for source_name, feed_url in direct_feeds:
        try:
            resp = requests.get(feed_url, headers=HEADERS, timeout=12)
            if resp.status_code != 200:
                continue
            root = ET.fromstring(resp.content)
            for item in root.findall("./channel/item"):
                title = clean_html(item.findtext("title", ""))
                desc = clean_html(item.findtext("description", ""))
                if not title or title in seen_titles:
                    continue
                if not any(k in title or k in desc for k in fire_keywords):
                    continue
                seen_titles.add(title)
                link = item.findtext("link", "").strip()
                body = fetch_direct_article_body(link)
                items.append({
                    "title": title,
                    "link": link,
                    "pubDate": item.findtext("pubDate", "").strip(),
                    "source": source_name,
                    "content": body if len(body) >= 120 else desc
                })
        except Exception as e:
            print(f"Feed warning [{source_name}]: {e}")

    google_queries = [
        '("화재" "진화" OR "완진") when:3d',
        '("화재" "사망" OR "부상" OR "화상") when:3d',
        '("공장" OR "창고" OR "주택" OR "아파트") "화재" when:3d',
    ]
    for q in google_queries:
        url = f"https://news.google.com/rss/search?q={quote(q)}&hl=ko&gl=KR&ceid=KR:ko"
