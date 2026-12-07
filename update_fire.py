import os
import re
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from urllib.parse import quote
import requests
from bs4 import BeautifulSoup
from googlenewsdecoder import gnewsdecoder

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


def fetch_article_body(google_link):
    """구글 뉴스 링크를 실제 언론사 URL로 디코딩하고 본문 텍스트를 추출"""
    real_url = google_link
    try:
        decoded = gnewsdecoder(google_link, interval=0.3)
        if decoded.get("status") and decoded.get("decoded_url"):
            real_url = decoded["decoded_url"]
    except Exception:
        pass

    try:
        resp = requests.get(real_url, headers=HEADERS, timeout=8)
        if resp.status_code != 200:
            return real_url, ""
        resp.encoding = resp.apparent_encoding or "utf-8"
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "header", "footer", "nav", "aside"]):
            tag.decompose()
        text = " ".join(soup.get_text(separator=" ").split())
        return real_url, text[:1200]
    except Exception:
        return real_url, ""


def fetch_google_news_rss():
    queries = [
        '("화재" "진화" OR "완진") when:3d',
        '("화재" "사망" OR "부상" OR "화상" OR "연기 흡입") when:3d',
        '("주택" OR "아파트" OR "빌라" OR "상가") "화재" when:3d',
        '("공장" OR "창고" OR "축사" OR "식당") "화재" when:3d',
        '("차량" OR "전기차" OR "배터리") "화재" when:3d',
    ]

    seen_titles = set()
    raw_items = []

    for q in queries:
        url = f"https://news.google.com/rss/search?q={quote(q)}&hl=ko&gl=KR&ceid=KR:ko"
        try:
            resp = requests.get(url, timeout=20)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
            for item in root.findall("./channel/item")[:15]:
                title = item.findtext("title", "").strip()
                if not title or title in seen_titles:
                    continue
                seen_titles.add(title)
                raw_items.append({
                    "title": title,
                    "link": item.findtext("link", "").strip(),
                    "pubDate": item.findtext("pubDate", "").strip(),
                    "source": item.findtext("source", "언론사").strip()
                })
        except Exception as e:
            print(f"RSS warning [{q}]: {e}")

    # 실제 본문 크롤링 (본문을 읽지 못한 기사는 발화일시 검증 불가하므로 제외)
    verified_items = []
    for item in raw_items[:55]:
        real_url, body = fetch_article_body(item["link"])
        if len(body) >= 120:
            item["link"] = real_url
            item["body"] = body
            verified_items.append(item)

    print(f"RSS fetched: {len(raw_items)}, Body verified: {len(verified_items)}")
    return verified_items


def analyze_with_gemini(news_items):
    candidates = get_candidate_models()
    prompt = f"""
너는 대한민국 국립과학수사연구원 화재 브리핑 검증 AI야.
현재 시각은 {NOW_KST.strftime('%Y-%m-%d %H:%M')} (KST)이고, 허용되는 실제 화재 발생 범위는 {CUTOFF_KST.strftime('%Y-%m-%d %H:%M')} ~ {NOW_KST.strftime('%Y-%m-%d %H:%M')} (최근 72시간)이야.

아래 뉴스 목록(제목 + 보도일시 + 실제 기사 본문)을 꼼꼼히 읽고, **실제 발화 일시가 본문에서 확실하게 확인되고 최근 72시간 이내에 대한민국에서 발생한 화재 사건**만 JSON 배열로 추출해 줘.

[엄격한 검증 규칙]
1. **보도일시(pubDate)가 아니라 반드시 기사 본문(body)에 적힌 '실제 화재 발생 일시'**를 찾아야 해.
   - 예: 본문에 "지난달 24일", "지난 11월 24일" 등 72시간 이전 날짜가 적혀 있다면 **무조건 제외**해.
   - 본문에 실제 발화 날짜/시각을 확인할 수 있는 근거가 없거나 모호하면 **추측하지 말고 무조건 제외**해.
2. 단순 산불(임야 화재), 해외 화재, 과거 사건 회고/미담(예: 뒤늦게 알려진 소방관 미담 등), 화재 예방 캠페인·훈련 기사는 제외해.
3. 같은 화재 사건을 다룬 중복 기사는 1건으로 합치고, 가장 정확한 1개의 기사 링크를 사용해.
4. `dateEvidence` 필드에 본문에서 찾은 발화 일시 근거 문구(예: "6일 오전 1시 59분께 불이 나")를 그대로 적어줘.
5. `ignitionTime`은 ISO 8601 형식(예: "2026-12-06T01:59:00+09:00")으로 작성해.
6. 사망자(deaths), 부상자(injuries)는 정수(없으면 0), 재산피해액(propertyDamageManwon)은 만원 단위 정수(미상이면 0)로 작성해.
7. 마크다운 코드블록 없이 순수 JSON 배열만 출력해:

[
  {{
    "id": "고유문자열",
    "title": "사건 제목",
    "sido": "시/도 (예: 서울특별시, 경기도, 경상북도)",
    "sigungu": "시/군/구 및 상세지역 (예: 용인시 처인구)",
    "ignitionTime": "YYYY-MM-DDTHH:MM:00+09:00",
    "dateEvidence": "본문 속 발화일시 근거 문구",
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

    last_error = None
    for model_name in candidates:
        endpoint = f"https://generativelanguage.googleapis.com/v1beta/{model_name}:generateContent?key={GEMINI_API_KEY}"
        print(f"Trying model: {model_name}")
        try:
            resp = requests.post(endpoint, json=payload, timeout=120)
            if resp.status_code == 200:
                print(f"Success with model: {model_name}")
                text = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
                return json.loads(text)
            else:
                print(f"Failed ({resp.status_code}) with {model_name}: {resp.text[:200]}")
                last_error = f"{model_name} -> {resp.status_code}"
        except requests.exceptions.RequestException as e:
            print(f"Request error with {model_name}: {e}")
            last_error = f"{model_name} -> {e}"

    raise RuntimeError(f"모든 모델 호출 실패. 마지막 오류: {last_error}")


def filter_strict_72h(incidents):
    """파이썬 단계에서 실제 발화시각이 72시간 이내이고 근거가 있는 사건만 최종 통과"""
    valid = []
    for item in incidents:
        try:
            if not item.get("dateEvidence"):
                continue
            dt = datetime.fromisoformat(item["ignitionTime"])
            if CUTOFF_KST <= dt <= NOW_KST:
                valid.append(item)
            else:
                print(f"Dropped out-of-range incident: {item.get('title')} ({item.get('ignitionTime')})")
        except Exception as e:
            print(f"Dropped invalid date incident: {item.get('title')} ({e})")
    return valid


def main():
    news_items = fetch_google_news_rss()
    raw_incidents = analyze_with_gemini(news_items)
    verified_incidents = filter_strict_72h(raw_incidents)

    output = {
        "updatedAt": NOW_KST.strftime("%Y-%m-%d %H:%M"),
        "incidents": verified_incidents
    }
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"Saved {len(verified_incidents)} strictly verified incidents to data.json")


if __name__ == "__main__":
    main()
