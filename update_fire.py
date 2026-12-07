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
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
            for item in root.findall("./channel/item")[:15]:
                title = clean_html(item.findtext("title", ""))
                if not title or title in seen_titles:
                    continue
                seen_titles.add(title)
                items.append({
                    "title": title,
                    "link": item.findtext("link", "").strip(),
                    "pubDate": item.findtext("pubDate", "").strip(),
                    "source": item.findtext("source", "언론사").strip(),
                    "content": clean_html(item.findtext("description", ""))
                })
        except Exception as e:
            print(f"Google RSS warning [{q}]: {e}")

    print(f"Total collected fire news candidates: {len(items)}")
    return items[:70]


def analyze_with_gemini(news_items):
    if not news_items:
        return []
    candidates = get_candidate_models()
    prompt = f"""
너는 대한민국 국립과학수사연구원 화재 브리핑 검증 AI야.
현재 시각은 {NOW_KST.strftime('%Y-%m-%d %H:%M')} (KST)이고, 허용되는 실제 화재 발생 범위는 {CUTOFF_KST.strftime('%Y-%m-%d %H:%M')} ~ {NOW_KST.strftime('%Y-%m-%d %H:%M')} (최근 72시간)이야.

아래 뉴스 목록에서 **실제 대한민국에서 최근 72시간 이내에 발생한 화재 사건**만 골라 JSON 배열로 정리해 줘.

[검증 규칙]
1. **과거 사건 철저 제외**: 기사 본문(content)이나 제목에 "지난달", "지난 11월", "앞서", "미담", "표창", "재판", "기소" 등 72시간 이전 과거 화재를 뒤늦게 다룬 기사는 **무조건 제외**해.
2. 단순 산불(임야 화재), 해외 화재, 화재 예방 캠페인·훈련 기사는 제외해.
3. 실제 발화 시각(ignitionTime)은 content(본문/요약)에 적힌 발화 일시를 최우선으로 반영하고, 본문에 구체적 시각이 없으면 pubDate(보도일시) 기준으로 최근 72시간 이내 실제 속보 화재임이 명확할 때만 반영해. ISO 8601 형식(예: "2026-12-06T01:59:00+09:00")으로 작성해.
4. 같은 화재 사건을 다룬 중복 기사는 1건으로 합치고, 구글 뉴스 링크보다 **언론사 직접 링크(yna.co.kr, sbs.co.kr 등)**가 있으면 그것을 우선 사용해.
5. 사망자(deaths), 부상자(injuries)는 정수(없으면 0), 재산피해액(propertyDamageManwon)은 만원 단위 정수(미상이면 0)로 작성해.
6. 마크다운 코드블록 없이 순수 JSON 배열만 출력해:

[
  {{
    "id": "고유문자열",
    "title": "사건 제목",
    "sido": "시/도 (예: 서울특별시, 경기도, 경상북도)",
    "sigungu": "시/군/구 및 상세지역 (예: 용인시 처인구)",
    "ignitionTime": "YYYY-MM-DDTHH:MM:00+09:00",
    "deaths": 0,
    "injuries": 0,
    "propertyDamageManwon": 0,
    "propertyDamageText": "피해 요약",
    "summary": "1~2줄 핵심 요약",
    "newsUrl": "기사 링크",
    "newsSource": "언론사명"
  }}
]

뉴스 목록:
{json.dumps(news_items, ensure_ascii=False)}
"""
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.0
        }
    }

    fence = chr(96) * 3
    last_error = None
    for model_name in candidates:
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/{model_name}:generateContent?key={GEMINI_API_KEY}"
        print(f"Trying model: {model_name}")
        try:
            resp = requests.post(endpoint, json=payload, timeout=120)
            if resp.status_code == 200:
                print(f"Success with model: {model_name}")
                text = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                text = re.sub(rf"^{fence}(?:json)?\s*|\s*{fence}$", "", text)
                return json.loads(text)
            else:
                print(f"Failed ({resp.status_code}) with {model_name}: {resp.text[:200]}")
                last_error = f"{model_name} -> {resp.status_code}"
        except requests.exceptions.RequestException as e:
            print(f"Request error with {model_name}: {e}")
            last_error = f"{model_name} -> {e}"

    raise RuntimeError(f"모든 모델 호출 실패. 마지막 오류: {last_error}")


def filter_72h(incidents):
    valid = []
    for item in incidents:
        try:
            dt = datetime.fromisoformat(item["ignitionTime"])
            if CUTOFF_KST <= dt <= NOW_KST:
                valid.append(item)
        except Exception:
            continue
    return valid


def main():
    news_items = fetch_news()
    raw_incidents = analyze_with_gemini(news_items)
    verified_incidents = filter_72h(raw_incidents)

    output = {
        "updatedAt": NOW_KST.strftime("%Y-%m-%d %H:%M"),
        "incidents": verified_incidents
    }
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"Saved {len(verified_incidents)} incidents to data.json")


if __name__ == "__main__":
    main()
