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
        ("MBC", "https://imnews.imbc.com/rss/news/news_00.xml"),
        ("KBS", "https://news.kbs.co.kr/api/v1/rss/society"),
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
        '"화재" when:3d',
        '("화재" "진화" OR "완진" OR "대피") when:3d',
        '("화재" "사망" OR "부상" OR "화상" OR "소방") when:3d',
        '("공장" OR "창고" OR "제조" OR "물류") "화재" when:3d',
        '("주택" OR "아파트" OR "빌라" OR "상가") "화재" when:3d',
        '("차량" OR "전기차" OR "배터리" OR "축사") "화재" when:3d',
        '("부산" OR "경남" OR "울산" OR "광주" OR "전남" OR "전북") "화재" when:3d',
        '("대구" OR "경북" OR "대전" OR "충남" OR "충북" OR "강원" OR "제주") "화재" when:3d',
    ]

    for q in google_queries:
        url = f"https://news.google.com/rss/search?q={quote(q)}&hl=ko&gl=KR&ceid=KR:ko"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
            for item in root.findall("./channel/item")[:25]:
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
    for idx, item in enumerate(items[:180]):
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


def call_gemini_for_chunk(chunk_items, candidates):
    prompt_payload = [
        {
            "idx": it["idx"],
            "title": it["title"],
            "pubDate": it["pubDate"],
            "source": it["source"],
            "content": it["content"],
            "timeHints": it["timeHints"]
        }
        for it in chunk_items
    ]

    prompt = f"""
너는 대한민국 국립과학수사연구원 화재 브리핑 검증 AI야.
현재 시각은 {NOW_KST.strftime('%Y-%m-%d %H:%M')} (KST)이고, 허용되는 실제 화재 발생 범위는 {CUTOFF_KST.strftime('%Y-%m-%d %H:%M')} ~ {NOW_KST.strftime('%Y-%m-%d %H:%M')} (최근 72시간)이야.

아래 뉴스 목록에서 **실제 대한민국에서 최근 72시간 이내에 발생한 화재 사건**을 빠짐없이 골라 JSON 배열로 정리해 줘.

[검증 규칙]
1. **과거 사건 제외**: 본문(content)이나 제목에 "지난달", "지난 11월", "앞서", "미담", "표창", "재판", "기소" 등 72시간 이전 과거 화재를 뒤늦게 다룬 기사는 제외해.
2. 단순 산불(임야 화재), 해외 화재, 화재 예방 캠페인·훈련 기사는 제외해.
3. **발화 날짜·시각 추출 (`ignitionTime` / `ignitionDate` / `timeNote`)**:
   - `content`와 `timeHints`를 대조해 화재 발생·신고 시각을 찾아내.
   - 본문이나 `timeHints`에 **구체적인 시·분(예: `오전 1시 59분`, `14시 20분`, `21:15`, `오후 3시 반` → 15:30)**이 있으면, `pubDate`(보도일시)와 현재 시각({NOW_KST.strftime('%Y-%m-%d %H:%M')} KST)을 기준으로 정확한 날짜와 시·분을 계산해 `ignitionTime`에 `"YYYY-MM-DDTHH:MM:00+09:00"` 형식으로 넣어.
   - 구체적인 시·분이 없고 날짜나 시간대(예: "오늘 오전", "어제 낮")만 있거나 시각이 전혀 없으면, **절대 `00:00`으로 임의 채우지 말고** `ignitionTime`을 `null`로 두고 `ignitionDate`에 확인된 날짜(`"YYYY-MM-DD"`, 모르면 `pubDate`의 날짜)를, `timeNote`에 `"시각 미상"` 또는 시간대(예: `"오전 시간대"`)를 적어.
4. 같은 화재 사건을 다룬 중복 기사는 **반드시 1건으로 합치고**, 해당 사건과 **정확히 일치하는 대표 기사 1개의 `idx`를 `sourceIdx`에 정수**로 넣어줘. (서로 다른 지역·시간·시설의 별개 사건은 하나로 합치지 마.)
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
                return attach_verified_sources(parsed, chunk_items)
            else:
                print(f"Failed ({resp.status_code}) with {model_name}: {resp.text[:200]}")
                last_error = f"{model_name} -> {resp.status_code}"
        except requests.exceptions.RequestException as e:
            print(f"Request error with {model_name}: {e}")
            last_error = f"{model_name} -> {e}"

    raise RuntimeError(f"모든 모델 호출 실패. 마지막 오류: {last_error}")


def analyze_with_gemini(news_items):
    if not news_items:
        return []
    candidates = get_candidate_models()
    chunk_size = 60
    all_parsed = []
    for start in range(0, len(news_items), chunk_size):
        chunk = news_items[start:start + chunk_size]
        print(f"Analyzing chunk {start // chunk_size + 1} ({len(chunk)} items)...")
        chunk_result = call_gemini_for_chunk(chunk, candidates)
        all_parsed.extend(chunk_result)
    return all_parsed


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


def parse_pubdate_kst_from_local(pub_str):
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
        pub_dt = parse_pubdate_kst_from_local(item.get("_pubDate", ""))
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


def normalize_sido(sido):
    s = re.sub(r"\s+", "", sido or "")
    for suffix in ["특별시", "광역시", "특별자치시", "특별자치도", "도"]:
        if s.endswith(suffix) and len(s) > len(suffix):
            s = s[: -len(suffix)]
    return s[:2]


def is_vague_sigungu(sigungu):
    s = re.sub(r"\s+", "", sigungu or "")
    if not s:
        return True
    vague_keywords = ["미상", "불명", "상세", "일대", "전역", "시내", "군내", "대구시", "부산시", "광주시", "대전시", "울산시", "서울시", "인천시"]
    return any(k in s for k in vague_keywords)


def extract_content_tokens(text):
    cleaned = re.sub(
        r"(화재|불이|불나|진화|완진|사망|부상|대피|소방|경찰|당국|발생|원인|추정|피해|억|만원|명|층|동|호|시|군|구|읍|면|리|시간대|시각|미상|상세지역|인명피해|없음)",
        " ",
        text or ""
    )
    return set(re.findall(r"[가-힣A-Za-z0-9]{2,}", cleaned))


def parse_dt_safe(item):
    ign_time = item.get("ignitionTime") or ""
    if ign_time:
        try:
            dt = datetime.fromisoformat(ign_time)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=KST)
            return dt.astimezone(KST), True
        except Exception:
            pass
    ign_date = (item.get("ignitionDate") or "")[:10]
    if len(ign_date) == 10:
        try:
            dt = datetime.strptime(ign_date, "%Y-%m-%d").replace(tzinfo=KST)
            return dt, False
        except Exception:
            pass
    return None, False


def is_duplicate_incident(a, b):
    sido_a = normalize_sido(a.get("sido", ""))
    sido_b = normalize_sido(b.get("sido", ""))
    if sido_a and sido_b and sido_a != sido_b:
        return False

    dt_a, has_time_a = parse_dt_safe(a)
    dt_b, has_time_b = parse_dt_safe(b)

    if dt_a and dt_b:
        if has_time_a and has_time_b:
            # 둘 다 구체적 시각이 있으면 12시간 이상 차이나면 별개 사건으로 간주
            if abs((dt_a - dt_b).total_seconds()) > 12 * 3600:
                return False
        else:
            # 날짜만 있거나 시간대가 모호한 경우 2일 이상 차이나면 별개 사건으로 간주
            if abs((dt_a.date() - dt_b.date()).days) > 2:
                return False

    sig_a = re.sub(r"\s+", "", a.get("sigungu", ""))
    sig_b = re.sub(r"\s+", "", b.get("sigungu", ""))
    vague_a = is_vague_sigungu(sig_a)
    vague_b = is_vague_sigungu(sig_b)

    tokens_a = extract_content_tokens(f"{a.get('sigungu', '')} {a.get('title', '')} {a.get('propertyDamageText', '')} {a.get('summary', '')}")
    tokens_b = extract_content_tokens(f"{b.get('sigungu', '')} {b.get('title', '')} {b.get('propertyDamageText', '')} {b.get('summary', '')}")
    overlap = tokens_a & tokens_b

    # 시군구 둘 다 명확히 다르면(예: 남구 vs 달서구) 별개 사건 가능성 높으므로 3개 이상 겹칠 때만 동일 사건 처리
    if not vague_a and not vague_b and sig_a[:3] != sig_b[:3]:
        return len(overlap) >= 3

    # 한쪽이 시/미상/상세지역미상이거나 시군구 앞부분이 같을 때:
    # 핵심 키워드(장소·시설·지명·피해액 등)가 2개 이상 겹치면 동일 사건으로 간주
    if len(overlap) >= 2:
        return True

    # 제목 정규화 문자열 포함 관계 확인
    norm_a = re.sub(r"[^가-힣0-9]", "", a.get("title", ""))
    norm_b = re.sub(r"[^가-힣0-9]", "", b.get("title", ""))
    if norm_a and norm_b and (norm_a in norm_b or norm_b in norm_a):
        return True

    return False


def choose_better_incident(prev, curr):
    # 구체 시각·구체 시군구·큰 피해 수치·상세 요약을 우선으로 병합
    prev_has_time = bool(prev.get("ignitionTime"))
    curr_has_time = bool(curr.get("ignitionTime"))
    base = dict(curr if curr_has_time or not prev_has_time else prev)
    other = dict(prev if base is not curr else curr)

    if is_vague_sigungu(base.get("sigungu", "")) and not is_vague_sigungu(other.get("sigungu", "")):
        base["sigungu"] = other["sigungu"]

    if not base.get("ignitionTime") and other.get("ignitionTime"):
        base["ignitionTime"] = other["ignitionTime"]
    if not base.get("ignitionDate") and other.get("ignitionDate"):
        base["ignitionDate"] = other["ignitionDate"]
    if (not base.get("timeNote") or "미상" in base.get("timeNote", "")) and other.get("timeNote") and "미상" not in other.get("timeNote", ""):
        base["timeNote"] = other["timeNote"]

    base["deaths"] = max(int(prev.get("deaths", 0)), int(curr.get("deaths", 0)))
    base["injuries"] = max(int(prev.get("injuries", 0)), int(curr.get("injuries", 0)))
    base["propertyDamageManwon"] = max(
        int(prev.get("propertyDamageManwon", 0)),
        int(curr.get("propertyDamageManwon", 0))
    )
    if len(other.get("summary", "")) > len(base.get("summary", "")):
        base["summary"] = other["summary"]
    return base


def deduplicate_incidents(items):
    unique_list = []
    for item in items:
        matched_idx = None
        for idx, existing in enumerate(unique_list):
            if is_duplicate_incident(existing, item):
                matched_idx = idx
                break
        if matched_idx is not None:
            unique_list[matched_idx] = choose_better_incident(unique_list[matched_idx], item)
        else:
            unique_list.append(item)
    return unique_list


def load_existing_incidents():
    if not os.path.exists("data.json"):
        return []
    try:
        with open("data.json", "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("incidents", [])
    except Exception:
        return []


def merge_incidents(existing_list, new_list):
    combined = list(existing_list) + list(new_list)
    deduped = deduplicate_incidents(combined)
    return filter_72h(deduped)


def main():
    existing_incidents = load_existing_incidents()
    news_items = fetch_news()
    raw_incidents = analyze_with_gemini(news_items)
    new_verified = deduplicate_incidents(filter_72h(raw_incidents))
    final_incidents = merge_incidents(existing_incidents, new_verified)

    output = {
        "updatedAt": NOW_KST.strftime("%Y-%m-%d %H:%M"),
        "incidents": final_incidents
    }
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"Merged: existing={len(existing_incidents)}, new={len(new_verified)}, final={len(final_incidents)}")


if __name__ == "__main__":
    main()
