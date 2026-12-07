import os
import re
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime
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

    exclude_words = [
        "tts", "image", "audio", "video", "embedding",
        "robotics", "computer-use", "thinking", "learnlm", "transcribe", "nano"
    ]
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


def parse_pubdate_kst(pub_date_str):
    if not pub_date_str:
        return None
    try:
        dt = parsedate_to_datetime(pub_date_str)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt.astimezone(KST)
    except Exception:
        return None


def extract_time_hints(text):
    if not text:
        return []
    patterns = [
        r"(?:오늘|어제|그제|전날|당일|\d{1,2}월\s*\d{1,2}일|\d{4}[-./]\d{1,2}[-./]\d{1,2})\s*(?:오전|오후|새벽|밤|낮)?\s*\d{1,2}\s*시\s*(?:\d{1,2}\s*분|반)?",
        r"(?:오전|오후|새벽|밤|낮)\s*\d{1,2}\s*시\s*(?:\d{1,2}\s*분|반)?(?:\s*(?:쯤|께|경|무렵))?",
        r"\b\d{1,2}:\d{2}\b",
        r"(?:오늘|어제|그제)\s*(?:오전|오후|새벽|밤|낮|초반|중반|말)?",
    ]
    found = []
    seen = set()
    for pat in patterns:
        for m in re.findall(pat, text):
            cleaned = " ".join(m.split())
            if cleaned and cleaned not in seen:
                seen.add(cleaned)
                found.append(cleaned)
            if len(found) >= 8:
                return found
    return found


def fetch_direct_article_body(url):
    if not url or "news.google.com" in url:
        return ""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=7)
        if resp.status_code != 200:
            return ""
        resp.encoding = resp.apparent_encoding or "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "header", "footer", "nav", "aside"]):
            tag.decompose()
        text = " ".join(soup.get_text(separator=" ").split())
        return text[:1400]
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
                link = item.findtext("link", "").strip()
                if not title or not link or title in seen_titles:
                    continue
                if not any(k in title or k in desc for k in fire_keywords):
                    continue
                seen_titles.add(title)
                body = fetch_direct_article_body(link)
                content = body if len(body) >= 120 else desc
                pub_raw = item.findtext("pubDate", "").strip()
                pub_kst = parse_pubdate_kst(pub_raw)
                items.append({
                    "title": title,
                    "link": link,
                    "pubDate": pub_kst.strftime("%Y-%m-%d %H:%M KST") if pub_kst else pub_raw,
                    "source": source_name,
                    "content": content,
                    "timeHints": extract_time_hints(f"{title} {content}")
                })
        except Exception as e:
            print(f"Feed warning [{source_name}]: {e}")

    google_queries = [
        '("화재" "진화" OR "완진") when:3d',
        '("화재" "사망" OR "부상" OR "화상") when:3d',
        '("공장" OR "창고" OR "제조" OR "물류") "화재" when:3d',
        '("주택" OR "아파트" OR "빌라" OR "상가") "화재" when:3d',
        '("차량" OR "전기차" OR "배터리" OR "축사") "화재" when:3d',
        '("부산" OR "경남" OR "울산" OR "광주" OR "전남" OR "전북") "화재" when:3d',
    ]

    for q in google_queries:
        url = f"https://news.google.com/rss/search?q={quote(q)}&hl=ko&gl=KR&ceid=KR:ko"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
            for item in root.findall("./channel/item")[:20]:
                title = clean_html(item.findtext("title", ""))
                link = item.findtext("link", "").strip()
                if not title or not link or title in seen_titles:
                    continue
                seen_titles.add(title)
                desc = clean_html(item.findtext("description", ""))
                pub_raw = item.findtext("pubDate", "").strip()
                pub_kst = parse_pubdate_kst(pub_raw)
                items.append({
                    "title": title,
                    "link": link,
                    "pubDate": pub_kst.strftime("%Y-%m-%d %H:%M KST") if pub_kst else pub_raw,
                    "source": item.findtext("source", "언론사").strip(),
                    "content": desc,
                    "timeHints": extract_time_hints(f"{title} {desc}")
                })
        except Exception as e:
            print(f"Google RSS warning [{q}]: {e}")

    indexed_items = []
    for idx, item in enumerate(items[:140]):
        indexed_items.append({
            "idx": idx,
            "title": item["title"],
            "pubDate": item["pubDate"],
            "source": item["source"],
            "content": item["content"],
            "timeHints": item["timeHints"],
            "_link": item["link"]
        })

    print(f"Total collected fire news candidates: {len(indexed_items)}")
    return indexed_items


def analyze_with_gemini(news_items):
    if not news_items:
        return []
    candidates = get_candidate_models()

    prompt_payload = [
        {
            "idx": it["idx"],
            "title": it["title"],
            "pubDate": it["pubDate"],
            "source": it["source"],
            "content": it["content"],
            "timeHints": it["timeHints"]
        }
        for it in news_items
    ]

    prompt = f"""
너는 대한민국 국립과학수사연구원 화재 브리핑 검증 AI야.
현재 시각은 {NOW_KST.strftime('%Y-%m-%d %H:%M')} (KST)이고, 허용되는 실제 화재 발생 범위는 {CUTOFF_KST.strftime('%Y-%m-%d %H:%M')} ~ {NOW_KST.strftime('%Y-%m-%d %H:%M')} (최근 72시간)이야.

아래 뉴스 목록에서 **실제 대한민국에서 최근 72시간 이내에 발생한 화재 사건**만 골라 JSON 배열로 정리해 줘.

[검증 규칙]
1. **과거 사건 철저 제외**: 본문(content)이나 제목에 "지난달", "지난 11월", "앞서", "미담", "표창", "재판", "기소" 등 72시간 이전 과거 화재를 뒤늦게 다룬 기사는 **무조건 제외**해.
2. 단순 산불(임야 화재), 해외 화재, 화재 예방 캠페인·훈련 기사는 제외해.
3. **발화 날짜·시각 추출 (`ignitionTime` / `ignitionDate` / `timeNote`)**:
   - `content`와 `timeHints`를 꼼꼼히 대조해 화재 발생·신고 시각을 찾아내.
   - 본문이나 `timeHints`에 **구체적인 시·분(예: `오전 1시 59분`, `14시 20분`, `21:15`, `오후 3시 반` → 15:30)**이 명시되어 있으면, `pubDate`(보도일시)와 현재 시각({NOW_KST.strftime('%Y-%m-%d %H:%M')} KST)을 기준으로 정확한 날짜와 시·분을 계산해 `ignitionTime`에 `"YYYY-MM-DDTHH:MM:00+09:00"` 형식으로 넣어.
   - 예를 들어 기사가 2026-12-07에 보도되었고 본문에 "어제 오후 10시 15분께"라고 되어 있으면 `2026-12-06T22:15:00+09:00`으로 계산해.
   - 본문이나 `timeHints`에 구체적인 시·분이 없고 날짜나 시간대(예: "오늘 오전", "어제 낮")만 있거나 시각이 전혀 없으면, **절대 `00:00`으로 임의 채우지 말고** `ignitionTime`을 `null`로 두어.
   - 대신 `ignitionDate`에는 확인된 날짜(`"YYYY-MM-DD"`, 모르면 `null`)를 적고, `timeNote`에는 `"시각 미상"` 또는 본문에서 확인된 시간대 단서(예: `"오전 중 추정"`, `"발화 시각 미상"`)를 적어.
4. 같은 화재 사건을 다룬 중복 기사는 1건으로 합치고, 해당 사건과 **정확히 일치하는 대표 기사 1개의 `idx`를 `sourceIdx`에 정수**로 넣어줘.
5. 사망자(deaths), 부상자(injuries)는 정수(없으면 0), 재산피해액(propertyDamageManwon)은 만원 단위 정수(미상이면 0)로 작성해.
6. 마크다운 코드블록 없이 순수 JSON 배열만 출력해:

[
  {{
    "id": "고유문자열",
    "sourceIdx": 0,
    "title": "사건 제목",
    "sido": "시/도 (예: 서울특별시, 경기도, 경상북도)",
    "sigungu": "시/군/구 및 상세지역 (예: 용인시 처인구)",
    "ignitionTime": "YYYY-MM-DDTHH:MM:00+09:00",
    "ignitionDate": "YYYY-MM-DD",
    "timeNote": "발화 시각 비고",
    "deaths": 0,
    "injuries": 0,
    "propertyDamageManwon": 0,
    "propertyDamageText": "피해 요약",
    "summary": "1~2줄 핵심 요약"
  }}
]

뉴스 목록:
{json.dumps(prompt_payload, ensure_ascii=False)}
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
                parsed = json.loads(text)
                return attach_verified_sources(parsed, news_items)
            else:
                print(f"Failed ({resp.status_code}) with {model_name}: {resp.text[:200]}")
                last_error = f"{model_name} -> {resp.status_code}"
        except requests.exceptions.RequestException as e:
            print(f"Request error with {model_name}: {e}")
            last_error = f"{model_name} -> {e}"

    raise RuntimeError(f"모든 모델 호출 실패. 마지막 오류: {last_error}")


def attach_verified_sources(parsed_incidents, news_items):
    by_idx = {it["idx"]: it for it in news_items}
    attached = []
    for item in parsed_incidents:
        try:
            src_idx = int(item.get("sourceIdx", -1))
        except (TypeError, ValueError):
            continue
        src = by_idx.get(src_idx)
        if not src or not src.get("_link"):
            continue
        item["newsUrl"] = src["_link"]
        item["newsSource"] = src["source"]
        item["_pubDate"] = src.get("pubDate", "")
        attached.append(item)
    return attached


def parse_local_pubdate_str(pub_str):
    if not pub_str:
        return None
    m = re.match(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2})", pub_str.strip())
    if m:
        try:
            return datetime.strptime(m.group(1), "%Y-%m-%d %H:%M").replace(tzinfo=KST)
        except Exception:
            pass
    return parse_pubdate_kst(pub_str)


def filter_72h(incidents):
    valid = []
    for item in incidents:
        ign_str = item.get("ignitionTime")
        if ign_str:
            try:
                dt = datetime.fromisoformat(ign_str)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=KST)
                else:
                    dt = dt.astimezone(KST)
                if CUTOFF_KST <= dt <= NOW_KST:
                    item["ignitionTime"] = dt.isoformat()
                    valid.append(item)
                continue
            except Exception:
                pass

        ign_date_str = item.get("ignitionDate")
        pub_dt = parse_local_pubdate_str(item.get("_pubDate", ""))
        if ign_date_str:
            try:
                d = datetime.strptime(ign_date_str[:10], "%Y-%m-%d").replace(tzinfo=KST)
                day_end = d + timedelta(hours=23, minutes=59)
                if d <= NOW_KST and day_end >= CUTOFF_KST:
                    item["ignitionTime"] = None
                    valid.append(item)
                    continue
            except Exception:
                pass

        if pub_dt and CUTOFF_KST <= pub_dt <= NOW_KST:
            item["ignitionTime"] = None
            if not item.get("ignitionDate"):
                item["ignitionDate"] = pub_dt.strftime("%Y-%m-%d")
            if not item.get("timeNote"):
                item["timeNote"] = "시각 미상"
            valid.append(item)

    for item in valid:
        item.pop("_pubDate", None)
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
