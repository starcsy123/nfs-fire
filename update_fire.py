import os
import re
import json
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from urllib.parse import quote
import requests

GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
KST = timezone(timedelta(hours=9))
NOW_KST = datetime.now(KST)


def get_available_model():
    url = f"https://generativelanguage.googleapis.com/v1beta/models?key={GEMINI_API_KEY}"
    resp = requests.get(url, timeout=20)
    resp.raise_for_status()
    models = resp.json().get("models", [])

    # 특수 목적 모델(음성, 이미지, 임베딩 등) 제외
    exclude_words = ["tts", "image", "audio", "video", "embedding", "robotics", "computer-use", "thinking"]
    valid = [
        m["name"] for m in models
        if "generateContent" in m.get("supportedGenerationMethods", [])
        and "gemini" in m["name"]
        and not any(ex in m["name"].lower() for ex in exclude_words)
    ]

    # 1순위: 정확한 기본 모델명 우선 탐색
    preferred_exact = [
        "models/gemini-2.5-flash",
        "models/gemini-flash-latest",
        "models/gemini-2.0-flash",
        "models/gemini-2.5-pro",
        "models/gemini-1.5-flash",
    ]
    for exact in preferred_exact:
        if exact in valid:
            print(f"Selected model: {exact}")
            return exact

    # 2순위: flash가 포함된 일반 텍스트 모델
    for name in valid:
        if "flash" in name and "lite" not in name:
            print(f"Selected model: {name}")
            return name

    # 3순위: 남은 사용 가능 모델 중 첫 번째
    if valid:
        print(f"Selected fallback model: {valid[0]}")
        return valid[0]

    raise RuntimeError("사용 가능한 텍스트용 Gemini 모델을 찾을 수 없습니다.")


def fetch_google_news_rss():
    query = quote('("화재" OR "불이 나") when:3d')
    url = f"https://news.google.com/rss/search?q={query}&hl=ko&gl=KR&ceid=KR:ko"
    resp = requests.get(url, timeout=20)
    resp.raise_for_status()

    root = ET.fromstring(resp.content)
    items = []
    for item in root.findall("./channel/item")[:45]:
        title = item.findtext("title", "").strip()
        link = item.findtext("link", "").strip()
        pub_date = item.findtext("pubDate", "").strip()
        source = item.findtext("source", "언론사").strip()
        items.append({
            "title": title,
            "link": link,
            "pubDate": pub_date,
            "source": source
        })
    return items


def analyze_with_gemini(news_items):
    model_name = get_available_model()
    prompt = f"""
너는 대한민국 국립과학수사연구원 화재 브리핑 담당 AI야.
현재 시각은 {NOW_KST.strftime('%Y-%m-%d %H:%M')} (KST)이야.
아래 구글 뉴스 목록에서 **실제 대한민국에서 발생한 화재 사건**만 골라내어 JSON 배열로 정리해 줘.

규칙:
1. 단순 산불(임야 화재), 해외 화재, 과거 사건 회고, 화재 예방 캠페인·훈련 기사는 제외해.
2. 같은 화재 사건을 다룬 중복 기사는 1건으로 합치고, 가장 공신력 있는 기사 1개의 링크를 사용해.
3. 실제 발화 시각(ignitionTime)은 기사 제목/발행일시를 바탕으로 추론하되, ISO 8601 형식(예: "2026-12-06T12:30:00+09:00")으로 작성해.
4. 사망자(deaths), 부상자(injuries)는 정수(없으면 0)로 작성해.
5. 재산피해액(propertyDamageManwon)은 만원 단위 정수(예: 1억2천만원 -> 12000, 미상이면 0)로 작성하고, propertyDamageText에 사람이 읽기 좋은 요약(예: "소방서 추산 600만 원" 또는 "피해 규모 조사 중")을 적어줘.
6. 반드시 아래 JSON 배열 형식만 출력해 (마크다운 코드블록 없이 순수 JSON만):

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
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/{model_name}:generateContent?key={GEMINI_API_KEY}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.1
        }
    }
    resp = requests.post(endpoint, json=payload, timeout=60)
    resp.raise_for_status()
    text = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    return json.loads(text)


def main():
    news_items = fetch_google_news_rss()
    incidents = analyze_with_gemini(news_items)
    output = {
        "updatedAt": NOW_KST.strftime("%Y-%m-%d %H:%M"),
        "incidents": incidents
    }
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"Saved {len(incidents)} incidents to data.json")


if __name__ == "__main__":
    main()
