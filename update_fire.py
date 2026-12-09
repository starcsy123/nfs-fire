import os
import re
import json
import base64
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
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

ARTICLE_SELECTORS = [
    "#article-view-content-div",  # NDSoft (FPN-소방방재신문, 다수 지방지)
    "#dic_area",
    "#articeBody",
    "#articleBodyContents",
    "#newsEndContents",
    ".article_view",
    ".article-body",
    ".article_body",
    ".article_txt",
    ".article-txt",
    ".news_body",
    ".view_txt",
    ".view_con",
    ".story-news",
    "article",
]

STRICT_ROUNDUP_PATTERN = re.compile(
    r"(?:\[?\s*사건\s*[·ㆍ,/]?\s*사고\s*\]?|간추린|주요\s*뉴스|이\s*시각|뉴스\s*브리핑|오늘의\s*뉴스|"
    r"아침\s*뉴스|저녁\s*뉴스|뉴스\s*종합|종합\s*뉴스|한눈에|뉴스\s*픽|포토\s*뉴스|카드\s*뉴스|"
    r"주말\s*사건|밤사이\s*사건|단신\s*모음|뉴스\s*광장|뉴스\s*특보\s*모음)"
)

NON_FIRE_MIX_PATTERN = re.compile(
    r"(?:음주운전|절도|폭행|사기|보이스피싱|마약|살인|성범죄|익사|추락사|실종|변사|교통사고)"
)

SOFT_MULTI_FIRE_PATTERN = re.compile(
    r"(?:밤사이|주말\s*사이|휴일\s*사이|전국\s*곳곳|도내\s*곳곳|곳곳서\s*화재|잇단\s*화재|화재\s*잇따라)"
)

MINOR_SELF_EXTINGUISH_PATTERN = re.compile(
    r"(?:자체\s*진화|자체적으로\s*진화|스스로\s*진화|"
    r"소화기로\s*(?:초기\s*|자체\s*)?진화|"
    r"(?:재산\s*)?피해(?:를)?\s*최소화|"
    r"큰\s*피해(?:를)?\s*막|대형\s*화재(?:를)?\s*막|"
    r"경미한\s*피해|단순\s*그을음|재산\s*피해\s*없|"
    r"주택용\s*소방시설.*(?:빛|효과|덕분|초기\s*진화|자체\s*진화))"
)

FIRE_STATION_PR_PATTERN = re.compile(
    r"소방서.*(?:초기\s*진화|신속\s*대응|자체\s*진화|큰\s*피해\s*막|빛났다|덕분)"
)

MAJOR_ESCALATION_PATTERN = re.compile(
    r"(?:전소|반소|진화\s*실패|진화를\s*시도했으나|시도하다|불길이\s*번져|확산)"
)

DATE_ONLY_NOTE_PATTERN = re.compile(
    r"^(?:\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}월\s*\d{1,2}일|\d{1,2}일)$"
)

BYLINE_PREFIX_PATTERN = re.compile(
    r"(?:입력|수정|승인|등록|발행|송고|작성|업데이트|기사제공|보도|기준|게재)\s*[:：]?\s*$"
)

SIDO_PREFIX_MAP = [
    ("서울", "서울"), ("부산", "부산"), ("대구", "대구"), ("인천", "인천"),
    ("광주", "광주"), ("대전", "대전"), ("울산", "울산"), ("세종", "세종"),
    ("경기", "경기"), ("강원", "강원"),
    ("충청북", "충북"), ("충북", "충북"),
    ("충청남", "충남"), ("충남", "충남"),
    ("전라북", "전북"), ("전북", "전북"),
    ("전라남", "전남"), ("전남", "전남"),
    ("경상북", "경북"), ("경북", "경북"),
    ("경상남", "경남"), ("경남", "경남"),
    ("제주", "제주"),
]

# 시·도명이 생략된 지역 기사에서 시·군·구명만으로 시·도를 자동 역추론하기 위한 매핑
SIGUNGU_TO_SIDO = {
    # 대전연구소 관할 (충남·충북·평택·안성·무주 등)
    "천안": "충청남도", "공주": "충청남도", "보령": "충청남도", "아산": "충청남도",
    "서산": "충청남도", "논산": "충청남도", "계룡": "충청남도", "당진": "충청남도",
    "금산": "충청남도", "부여": "충청남도", "서천": "충청남도", "청양": "충청남도",
    "홍성": "충청남도", "예산": "충청남도", "태안": "충청남도",
    "청주": "충청북도", "충주": "충청북도", "제천": "충청북도", "보은": "충청북도",
    "옥천": "충청북도", "영동": "충청북도", "증평": "충청북도", "진천": "충청북도",
    "괴산": "충청북도", "음성": "충청북도", "단양": "충청북도",
    "무주": "전북특별자치도",
    # 수도권 (경기·인천)
    "수원": "경기도", "성남": "경기도", "의정부": "경기도", "안양": "경기도",
    "부천": "경기도", "광명": "경기도", "평택": "경기도", "동두천": "경기도",
    "안산": "경기도", "고양": "경기도", "과천": "경기도", "구리": "경기도",
    "남양주": "경기도", "오산": "경기도", "시흥": "경기도", "군포": "경기도",
    "의왕": "경기도", "하남": "경기도", "용인": "경기도", "파주": "경기도",
    "이천": "경기도", "안성": "경기도", "김포": "경기도", "화성": "경기도",
    "여주": "경기도", "양평": "경기도", "가평": "경기도", "연천": "경기도", "포천": "경기도",
    "양주": "경기도",
    "부평": "인천광역시", "계양": "인천광역시", "남동구": "인천광역시", "미추홀": "인천광역시",
    "연수구": "인천광역시", "강화": "인천광역시", "옹진": "인천광역시",
    # 강원
    "춘천": "강원특별자치도", "원주": "강원특별자치도", "강릉": "강원특별자치도",
    "동해": "강원특별자치도", "태백": "강원특별자치도", "속초": "강원특별자치도",
    "삼척": "강원특별자치도", "홍천": "강원특별자치도", "횡성": "강원특별자치도",
    "영월": "강원특별자치도", "평창": "강원특별자치도", "정선": "강원특별자치도",
    "철원": "강원특별자치도", "화천": "강원특별자치도", "양구": "강원특별자치도",
    "인제": "강원특별자치도", "양양": "강원특별자치도",
    # 영남 (경북·경남)
    "포항": "경상북도", "경주": "경상북도", "김천": "경상북도", "안동": "경상북도",
    "구미": "경상북도", "영주": "경상북도", "영천": "경상북도", "상주": "경상북도",
    "문경": "경상북도", "경산": "경상북도", "군위": "대구광역시", "의성": "경상북도",
    "청송": "경상북도", "영양": "경상북도", "영덕": "경상북도", "청도": "경상북도",
    "고령": "경상북도", "성주": "경상북도", "칠곡": "경상북도", "예천": "경상북도",
    "봉화": "경상북도", "울진": "경상북도", "울릉": "경상북도", "달성": "대구광역시",
    "창원": "경상남도", "진주": "경상남도", "통영": "경상남도", "사천": "경상남도",
    "김해": "경상남도", "밀양": "경상남도", "거제": "경상남도", "양산": "경상남도",
    "의령": "경상남도", "함안": "경상남도", "창녕": "경상남도", "하동": "경상남도",
    "산청": "경상남도", "함양": "경상남도", "거창": "경상남도", "합천": "경상남도",
    "기장": "부산광역시", "울주": "울산광역시",
    # 호남 (전북·전남)
    "전주": "전북특별자치도", "군산": "전북특별자치도", "익산": "전북특별자치도",
    "정읍": "전북특별자치도", "남원": "전북특별자치도", "김제": "전북특별자치도",
    "완주": "전북특별자치도", "진안": "전북특별자치도", "장수": "전북특별자치도",
    "임실": "전북특별자치도", "순창": "전북특별자치도", "고창": "전북특별자치도",
    "부안": "전북특별자치도",
    "목포": "전라남도", "여수": "전라남도", "순천": "전라남도", "나주": "전라남도",
    "광양": "전라남도", "담양": "전라남도", "곡성": "전라남도", "구례": "전라남도",
    "고흥": "전라남도", "보성": "전라남도", "화순": "전라남도", "장흥": "전라남도",
    "강진": "전라남도", "해남": "전라남도", "영암": "전라남도", "무안": "전라남도",
    "함평": "전라남도", "영광": "전라남도", "장성": "전라남도", "완도": "전라남도",
    "진도": "전라남도", "신안": "전라남도",
    # 제주
    "서귀포": "제주특별자치도",
}

REGION_GROUPS = [
    {"서울", "인천", "경기"},
    {"부산", "울산", "경남"},
    {"대구", "경북"},
    {"광주", "전남"},
    {"대전", "세종", "충남"},
]

FACILITY_CATEGORIES = {
    "학교": re.compile(r"(?:고등학교|고교|중학교|초등학교|초교|대학교|대학|학교|유치원|어린이집|학원|기숙사)"),
    "창고공장": re.compile(r"(?:창고|공장|물류센터|물류|제조|작업장|사업장|폐기물|자원순환|비닐하우스)"),
    "주거": re.compile(r"(?:아파트|빌라|주택|단독주택|다세대|다가구|원룸|오피스텔|연립|고시원|주상복합|가정집)"),
    "차량": re.compile(r"(?:차량|승용차|화물차|트럭|버스|택시|전기차|SUV|오토바이|이륜차|굴착기|지게차|휴게소\s*주차장)"),
    "축사": re.compile(r"(?:축사|돈사|계사|우사|양계장|돼지|소\s*농장|농장)"),
    "상가음식": re.compile(r"(?:상가|식당|음식점|카페|커피|주점|마트|편의점|시장|전통시장|어판장|수산시장|활어회센터|회센터|횟집|공판장|점포|미용실|노래방|PC방|사우나|목욕탕)"),
    "의료복지": re.compile(r"(?:병원(?!\s*(?:이송|으로|에\s*이송|후송|치료))|의원|요양원|요양병원|치과|약국|복지관)"),
    "숙박": re.compile(r"(?:호텔|모텔|펜션|리조트|여관|숙박|민박)"),
    "선박": re.compile(r"(?:선박|어선|요트|화물선|여객선|보트)"),
}

TOKEN_STOPWORDS = {
    "서울", "서울시", "서울특별시", "부산", "부산시", "부산광역시", "대구", "대구시", "대구광역시",
    "인천", "인천시", "인천광역시", "광주", "광주시", "광주광역시", "대전", "대전시", "대전광역시",
    "울산", "울산시", "울산광역시", "세종", "세종시", "세종특별자치시",
    "경기", "경기도", "강원", "강원도", "강원특별자치도",
    "충북", "충청북도", "충남", "충청남도",
    "전북", "전라북도", "전북특별자치도", "전남", "전라남도",
    "경북", "경상북도", "경남", "경상남도", "제주", "제주도", "제주특별자치도",
    "화재", "불이", "불나", "불길", "진화", "완진", "초진", "사망", "부상", "대피",
    "소방", "소방당국", "소방서", "경찰", "당국", "관계자", "주민",
    "발생", "발생해", "발생했다", "발생함", "발생했으나", "발화", "신고",
    "원인", "추정", "추정되는", "피해", "재산", "재산피해", "인명", "인명피해",
    "없어", "없음", "없었다", "없었습니다", "없는", "조사", "조사중", "파악", "파악중",
    "미상", "상세지역", "시간대", "시각", "지역", "일대", "일원", "곳곳", "새벽", "오전", "오후",
    "만에", "꺼졌", "꺼졌습니다", "진화됐", "진화됐습니다", "전소", "반소", "일부", "소실",
    "규모", "만원", "억원", "설치된", "잇따라", "잇단", "관련", "현장", "정확한", "경위", "불명",
}

PARTICLE_SUFFIX_PATTERN = re.compile(r"(?:에서|으로|까지|부터|에게|서|로|에|은|는|이|가|을|를|의|와|과|도)$")

EVAC_PR_PATTERN = re.compile(
    r"(?:대형\s*참사(?:를)?\s*막|큰\s*(?:참사|화재|피해)(?:를)?\s*막|"
    r"신속(?:한)?\s*(?:대응|대피|조치)|극적\s*(?:탈출|구조|대피)|"
    r"긴급\s*대피시켜|대피\s*작전|대피\s*유도|탈출기|구사일생|화마\s*뚫고|"
    r"인명\s*피해(?:를)?\s*막|해상\s*피해(?:를)?\s*막|빛난\s*(?:대응|활약)|"
    r"^(?:[가-힣]{0,5}(?:해경|해양경찰|소방서|소방본부|경찰서|지자체))[,:\s].*(?:대피|탈출|구조|막았|대응))"
)

AFTERMATH_EMOTIONAL_PATTERN = re.compile(
    r"(?:망연자실|눈물바다|울음바다|눈물\s*훔|잿더미|폐허로|삶의\s*터전|생계\s*막막|"
    r"피해\s*복구|복구\s*안간힘|복구\s*총력|성금|온정|합동\s*감식|원인\s*규명\s*착수|"
    r"날벼락|아수라장|화마\s*할퀸|참혹한\s*현장)"
)

CORE_FIRE_KEYWORD_PATTERN = re.compile(r"(?:화재|불이|불나|불길|전소|반소|진화|완진|초진|발화)")

LEGAL_FOLLOWUP_PATTERN = re.compile(
    r"(?:[123]심|항소심|상고심|대법원|고등법원|지방법원|재판부|공판|결심|선고|구형|판결|"
    r"징역\s*\d+|금고\s*\d+|집행유예|벌금\s*\d+|실형|"
    r"불구속\s*기소|구속\s*기소|재판에\s*넘겨|중대재해처벌법|업무상\s*과실치사|"
    r"손해배상|국가배상|\d+주기|추모식|위령제|국정조사|청문회|참사\s*유족|화재\s*유족)"
)

FIRE_CTX_PATTERN = re.compile(r"(?:화재|불이|불나|발화|참사|숨진|사망|전소|반소|진화|완진)")
BUILDING_AGE_PATTERN = re.compile(r"(?:준공|개관|설립|지어진|건축|완공|연식|출고|허가|등록|개업)")
PAST_RELATIVE_FIRE_PATTERN = re.compile(r"(?:지난해|작년|재작년|지난달|석\s*달\s*전|두\s*달\s*전|한\s*달\s*전|수개월\s*전|몇\s*달\s*전)")

LANDMARK_TOKEN_PATTERN = re.compile(
    r"^[가-힣A-Za-z0-9]{2,}(?:항|포구|시장|어판장|회센터|공단|산단|산업단지|마을|아파트|빌라|오피스텔|타워|빌딩|초교|초등학교|중학교|고교|고등학교|대학교|병원|요양원|사찰|터널|역|IC|JC)$"
)
DONG_TOKEN_PATTERN = re.compile(r"^[가-힣]{2,}(?:동|읍|면|리)$")
GENERIC_LANDMARKS = {
    "전통시장", "수산시장", "어판장", "활어회센터", "회센터", "공판장", "산업단지",
    "단독주택", "공동주택", "주상복합", "초등학교", "중학교", "고등학교", "대학교", "요양병원"
}
GENERIC_LANDMARK_PREFIXES = {
    "중앙", "신흥", "평화", "용산", "남부", "북부", "동부", "서부", "신촌",
    "송정", "대신", "대흥", "태평", "문화", "삼성", "현대", "대림", "주공"
}


def _resolve_md_date(month, day):
    year = NOW_KST.year
    if month > NOW_KST.month + 1:
        year -= 1
    try:
        return datetime(year, month, day, tzinfo=KST).date()
    except ValueError:
        return None


def has_old_fire_date_evidence(text):
    """문장 내 실제 발화일자가 72시간 이전 과거 시점으로 명시되어 있는지 크로스체크."""
    if not text:
        return False

    cutoff_date = CUTOFF_KST.date()
    now_date = NOW_KST.date()
    allowed_months = {cutoff_date.month, now_date.month}

    found_old_date = False
    found_recent_date = False

    for sent in re.split(r"(?<=[.!?다])\s+", text[:1600]):
        if not FIRE_CTX_PATTERN.search(sent):
            continue

        if PAST_RELATIVE_FIRE_PATTERN.search(sent):
            found_old_date = True

        for m_prev in re.finditer(r"지난\s*(\d{1,2})\s*월", sent):
            if int(m_prev.group(1)) not in allowed_months:
                found_old_date = True

        for m_y in re.finditer(r"(20\d{2})\s*년(?:\s*(\d{1,2})\s*월(?:\s*(\d{1,2})\s*일)?)?", sent):
            if BUILDING_AGE_PATTERN.search(sent[m_y.end():m_y.end() + 14]):
                continue
            y = int(m_y.group(1))
            mo = int(m_y.group(2)) if m_y.group(2) else None
            da = int(m_y.group(3)) if m_y.group(3) else None
            if y < cutoff_date.year:
                found_old_date = True
            elif mo and da:
                try:
                    d = datetime(y, mo, da, tzinfo=KST).date()
                    if d < cutoff_date:
                        found_old_date = True
                    elif cutoff_date <= d <= now_date:
                        found_recent_date = True
                except ValueError:
                    pass
            elif mo and (y, mo) < (cutoff_date.year, cutoff_date.month):
                found_old_date = True

        for m_md in re.finditer(r"(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일", sent):
            if BYLINE_PREFIX_PATTERN.search(sent[max(0, m_md.start() - 16):m_md.start()]):
                continue
            d = _resolve_md_date(int(m_md.group(1)), int(m_md.group(2)))
            if not d:
                continue
            if d < cutoff_date:
                found_old_date = True
            elif cutoff_date <= d <= now_date:
                found_recent_date = True

        if re.search(r"(?:오늘|어제|그제|밤사이)", sent):
            found_recent_date = True

    return found_old_date and not found_recent_date


def has_recent_ignition_anchor(text):
    """발생 시각(시:분)이 없을 때, 기사 본문에 72시간 내 실제 발화 근거가 있는지 확인."""
    if not text:
        return False
    cutoff_date = CUTOFF_KST.date()
    now_date = NOW_KST.date()
    recent_days = {(cutoff_date + timedelta(days=i)).day for i in range((now_date - cutoff_date).days + 1)}

    for sent in re.split(r"(?<=[.!?다])\s+", text[:1400]):
        if not FIRE_CTX_PATTERN.search(sent):
            continue
        if re.search(r"(?:오늘|어제|그제|당일|밤사이)", sent):
            return True
        for m_md in re.finditer(r"(?<!\d)(\d{1,2})\s*월\s*(\d{1,2})\s*일", sent):
            if BYLINE_PREFIX_PATTERN.search(sent[max(0, m_md.start() - 16):m_md.start()]):
                continue
            d = _resolve_md_date(int(m_md.group(1)), int(m_md.group(2)))
            if d and cutoff_date <= d <= now_date:
                return True
        for m_d in re.finditer(r"(?<!\d)(\d{1,2})\s*일\s*(?:오전|오후|새벽|아침|낮|저녁|밤|\d{1,2}\s*시)", sent):
            if int(m_d.group(1)) in recent_days:
                return True
    return False


def is_past_or_followup_item(item, extra_body=""):
    text = " ".join([
        item.get("title", ""),
        item.get("newsTitle", ""),
        item.get("summary", ""),
        item.get("_content", ""),
        extra_body or "",
    ])
    if LEGAL_FOLLOWUP_PATTERN.search(text):
        return True
    if has_old_fire_date_evidence(text):
        return True
    return False


def is_roundup_article(title):
    t = (title or "").strip()
    if not t:
        return True
    if STRICT_ROUNDUP_PATTERN.search(t):
        return True
    if NON_FIRE_MIX_PATTERN.search(t):
        return True
    if EVAC_PR_PATTERN.search(t):
        return True
    if AFTERMATH_EMOTIONAL_PATTERN.search(t):
        return True
    if LEGAL_FOLLOWUP_PATTERN.search(t):
        return True
    return False


def is_soft_multi_fire(title):
    return bool(SOFT_MULTI_FIRE_PATTERN.search(title or ""))


def is_minor_self_extinguished(item):
    if int(item.get("deaths", 0)) > 0 or int(item.get("injuries", 0)) > 0:
        return False
    damage_manwon = int(item.get("propertyDamageManwon", 0))
    if damage_manwon >= 300:
        return False

    title_text = f"{item.get('title', '')} {item.get('newsTitle', '')}"
    combined = f"{title_text} {item.get('propertyDamageText', '')} {item.get('summary', '')}"

    if MAJOR_ESCALATION_PATTERN.search(combined):
        return False

    if MINOR_SELF_EXTINGUISH_PATTERN.search(combined):
        return True

    if damage_manwon == 0 and FIRE_STATION_PR_PATTERN.search(title_text):
        return True

    return False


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


def parse_flexible_datetime(raw):
    if not raw:
        return None
    s = raw.strip()
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=KST)
        return dt.astimezone(KST)
    except Exception:
        pass
    m = re.search(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})\s+(\d{1,2}):(\d{2})", s)
    if m:
        try:
            return datetime(
                int(m.group(1)), int(m.group(2)), int(m.group(3)),
                int(m.group(4)), int(m.group(5)), 0, tzinfo=KST
            )
        except Exception:
            pass
    m_compact = re.fullmatch(r"(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})\d{0,2}", s)
    if m_compact:
        try:
            return datetime(
                int(m_compact.group(1)), int(m_compact.group(2)), int(m_compact.group(3)),
                int(m_compact.group(4)), int(m_compact.group(5)), 0, tzinfo=KST
            )
        except Exception:
            pass
    return None


def extract_article_pubdate_from_soup(soup, raw_html=""):
    meta_specs = [
        ("property", "article:published_time"),
        ("property", "og:regDate"),
        ("name", "pubdate"),
        ("name", "publish_date"),
        ("name", "date"),
    ]
    for attr, val in meta_specs:
        tag = soup.find("meta", attrs={attr: val})
        if tag and tag.get("content"):
            dt = parse_flexible_datetime(tag["content"])
            if dt:
                return dt

    if raw_html:
        m_ld = re.search(r'"datePublished"\s*:\s*"([^"]+)"', raw_html)
        if m_ld:
            dt = parse_flexible_datetime(m_ld.group(1))
            if dt:
                return dt
        m_byline = re.search(r"(?:입력|승인|등록|발행)\s*[:：]?\s*(\d{4}[-./]\d{1,2}[-./]\d{1,2}\s+\d{1,2}:\d{2})", raw_html)
        if m_byline:
            dt = parse_flexible_datetime(m_byline.group(1))
            if dt:
                return dt
    return None


def decode_google_news_url(gnews_url):
    if not gnews_url or "news.google.com" not in gnews_url:
        return gnews_url
    m = re.search(r"/(?:articles|read)/([^?/#]+)", gnews_url)
    if not m:
        return gnews_url
    article_id = m.group(1)

    try:
        padded = article_id + "=" * (-len(article_id) % 4)
        decoded_bytes = base64.urlsafe_b64decode(padded)
        decoded_str = decoded_bytes.decode("latin1", errors="ignore")
        if "AU_yqL" not in decoded_str:
            url_match = re.search(r"(https?://[^\s\x00-\x1f\"'<>\\]+)", decoded_str)
            if url_match:
                return url_match.group(1)
    except Exception:
        pass

    try:
        page_resp = requests.get(
            f"https://news.google.com/articles/{article_id}?hl=ko&gl=KR&ceid=KR:ko",
            headers=HEADERS,
            timeout=5
        )
        if page_resp.status_code != 200:
            return gnews_url
        soup = BeautifulSoup(page_resp.text, "html.parser")
        data_el = soup.select_one("c-wiz > div[data-n-a-sg][data-n-a-ts]") or soup.find(attrs={"data-n-a-sg": True, "data-n-a-ts": True})
        if not data_el:
            return gnews_url
        sg = data_el.get("data-n-a-sg")
        ts = data_el.get("data-n-a-ts")
        if not sg or not ts:
            return gnews_url

        inner_payload = json.dumps(["garturlreq", [["ko", "KR", ["FINANCE_TOP_INDICES", "WEB_TEST_1_0_0"], None, None, 1, 1, "KR:ko", None, 180, None, None, None, None, None, 0, None, None, [1608992183, 723341000]], "ko", "KR", 1, [2, 3, 4, 8], 1, 0, "655000234", 0, 0, None, 0], article_id, int(ts), sg])
        req_body = {"f.req": json.dumps([[["Fbv4je", inner_payload, None, "generic"]]])}
        batch_resp = requests.post(
            "https://news.google.com/_/DotsSplashUi/data/batchexecute",
            headers={**HEADERS, "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
            data=req_body,
            timeout=5
        )
        if batch_resp.status_code == 200:
            found_urls = re.findall(r'\\"garturlres\\",\\"(https?://[^\\"]+)\\"', batch_resp.text)
            if found_urls:
                return found_urls[0]
    except Exception:
        pass

    return gnews_url


def fetch_article_body_and_pubdate(url):
    if not url or "news.google.com" in url:
        return "", None
    try:
        resp = requests.get(url, headers=HEADERS, timeout=6)
        if resp.status_code != 200:
            return "", None
        resp.encoding = resp.apparent_encoding or "utf-8"
        raw_html = resp.text
        soup = BeautifulSoup(raw_html, "html.parser")
        pub_dt = extract_article_pubdate_from_soup(soup, raw_html)

        for tag in soup(["script", "style", "noscript", "header", "footer", "nav", "aside", "figure", "figcaption"]):
            tag.decompose()

        body_text = ""
        for sel in ARTICLE_SELECTORS:
            node = soup.select_one(sel)
            if node:
                candidate_text = " ".join(node.get_text(separator=" ").split())
                if len(candidate_text) >= 80:
                    body_text = candidate_text
                    break

        if not body_text:
            body_text = " ".join((soup.body or soup).get_text(separator=" ").split())

        return body_text[:2000], pub_dt
    except Exception:
        return "", None


def extract_time_hints(text):
    if not text:
        return []
    patterns = [
        r"(?:오늘|어제|그제|전날|당일|\d{1,2}월\s*\d{1,2}일|(?<!\d)\d{1,2}일|\d{4}[-./]\d{1,2}[-./]\d{1,2})\s*(?:\([^)]{1,6}\))?\s*(?:오전|오후|새벽|아침|낮|저녁|밤)?\s*\d{1,2}\s*시\s*(?:\d{1,2}\s*분|반)?",
        r"(?:오전|오후|새벽|아침|낮|저녁|밤)\s*\d{1,2}\s*시\s*(?:\d{1,2}\s*분|반)?(?:\s*(?:쯤|께|경|무렵))?",
        r"\b\d{1,2}:\d{2}\b",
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


def resolve_korean_hour(ampm, hour_int):
    if hour_int < 0 or hour_int > 24:
        return None
    if hour_int == 24:
        return 0
    if ampm in ("오후", "낮", "저녁", "밤"):
        if ampm == "밤" and hour_int == 12:
            return 0
        if 1 <= hour_int <= 11:
            return hour_int + 12
        return hour_int
    if ampm in ("오전", "새벽", "아침"):
        if hour_int == 12:
            return 0
        return hour_int
    return hour_int


def resolve_anchor_date(date_token, anchor_dt):
    base_date = anchor_dt.date()
    if not date_token:
        return base_date, False

    t = date_token.strip()
    if t in ("오늘", "당일"):
        return base_date, True
    if t in ("어제", "전날"):
        return base_date - timedelta(days=1), True
    if t in ("그제", "이틀 전"):
        return base_date - timedelta(days=2), True

    m_ymd = re.match(r"(\d{4})[-./](\d{1,2})[-./](\d{1,2})", t)
    if m_ymd:
        try:
            return datetime(int(m_ymd.group(1)), int(m_ymd.group(2)), int(m_ymd.group(3))).date(), True
        except ValueError:
            return base_date, False

    m_md = re.match(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일", t)
    if m_md:
        month, day = int(m_md.group(1)), int(m_md.group(2))
        year = base_date.year
        if month == 12 and base_date.month == 1:
            year -= 1
        try:
            return datetime(year, month, day).date(), True
        except ValueError:
            return base_date, False

    m_d = re.match(r"(\d{1,2})\s*일", t)
    if m_d:
        day = int(m_d.group(1))
        year, month = base_date.year, base_date.month
        if day > base_date.day + 1:
            if month == 1:
                year -= 1
                month = 12
            else:
                month -= 1
        try:
            return datetime(year, month, day).date(), True
        except ValueError:
            return base_date, False

    return base_date, False


def extract_verified_ignition_time(text, pub_dt):
    if not text or not pub_dt:
        return None

    snippet = text[:1400]
    sentences = re.split(r"(?<=[.!?다])\s+", snippet)

    ignition_ctx = re.compile(r"(?:불이|불나|화재|발화|신고|불길|연기|폭발|접수|발생)")
    extinguish_ctx = re.compile(r"(?:진화|완진|꺼졌|잡혔|초진)")

    dt_pattern = re.compile(
        r"(?:(?P<date>오늘|어제|그제|전날|당일|\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}\s*월\s*\d{1,2}\s*일|(?<!\d)\d{1,2}\s*일)\s*(?:\([^)]{1,8}\))?\s*)?"
        r"(?P<ampm>오전|오후|새벽|아침|낮|저녁|밤)?\s*"
        r"(?:"
        r"(?P<hour>\d{1,2})\s*시\s*(?:(?P<min>\d{1,2})\s*분|(?P<half>반))?"
        r"|"
        r"(?<!\d)(?P<hour_c>[0-2]?\d)\s*:\s*(?P<min_c>[0-5]\d)(?!\d)"
        r")"
    )

    scored_candidates = []

    for sent_idx, sent in enumerate(sentences):
        has_ign = bool(ignition_ctx.search(sent))
        for m in dt_pattern.finditer(sent):
            prefix_near = sent[max(0, m.start() - 18):m.start()]
            if BYLINE_PREFIX_PATTERN.search(prefix_near):
                continue

            after_slice = sent[m.end():m.end() + 18]
            if after_slice.startswith("간"):
                continue

            date_tok = m.group("date")
            ampm = m.group("ampm")

            if m.group("hour") is not None:
                hour_raw = int(m.group("hour"))
                has_min = m.group("min") is not None or m.group("half") is not None
                minute = 30 if m.group("half") else (int(m.group("min")) if m.group("min") else 0)
                if not has_min and not ampm:
                    continue
            else:
                hour_raw = int(m.group("hour_c"))
                minute = int(m.group("min_c"))
                has_min = True
                if not has_ign and not ampm:
                    continue

            hour = resolve_korean_hour(ampm, hour_raw)
            if hour is None or hour > 23 or minute < 0 or minute > 59:
                continue

            if not date_tok:
                prefix = sent[:m.start()]
                d_prev = re.findall(r"(오늘|어제|그제|전날|당일|\d{4}[-./]\d{1,2}[-./]\d{1,2}|\d{1,2}\s*월\s*\d{1,2}\s*일|(?<!\d)\d{1,2}\s*일)", prefix)
                if d_prev:
                    date_tok = d_prev[-1]

            resolved_date, has_explicit_date = resolve_anchor_date(date_tok, pub_dt)
            candidate_dt = datetime(
                resolved_date.year, resolved_date.month, resolved_date.day,
                hour, minute, 0, tzinfo=KST
            )

            if candidate_dt > pub_dt + timedelta(minutes=15):
                if not has_explicit_date:
                    candidate_dt -= timedelta(days=1)
                if candidate_dt > pub_dt + timedelta(minutes=15):
                    continue

            if (pub_dt - candidate_dt).total_seconds() > 5 * 86400:
                continue

            score = 0
            if has_ign:
                score += 6
            if has_min:
                score += 3
            if has_explicit_date:
                score += 2
            if sent_idx <= 2:
                score += 2
            if extinguish_ctx.search(after_slice) and not ignition_ctx.search(after_slice):
                score -= 6

            if score >= 3:
                scored_candidates.append((score, -sent_idx, candidate_dt.isoformat()))

    if not scored_candidates:
        return None
    scored_candidates.sort(reverse=True)
    return scored_candidates[0][2]


def extract_time_of_day_note(text):
    if not text:
        return None
    for sent in re.split(r"(?<=[.!?다])\s+", text[:900]):
        if re.search(r"(?:불이|불나|화재|발화|신고|발생)", sent):
            m = re.search(r"(새벽|오전|오후|아침|낮|저녁|밤)", sent)
            if m:
                return f"{m.group(1)} 시간대"
    return None


def fetch_news():
    items = []
    seen_titles = set()
    fire_keywords = ["화재", "불이 나", "불나", "전소", "진화", "완진", "발화", "화상", "연기 흡입"]

    direct_feeds = [
        ("연합뉴스", "https://www.yna.co.kr/rss/society.xml"),
        ("연합뉴스", "https://www.yna.co.kr/rss/local.xml"),
        ("뉴시스", "https://www.newsis.com/RSS/sokbo.xml"),
        ("뉴시스", "https://www.newsis.com/RSS/society.xml"),
        ("뉴시스", "https://www.newsis.com/RSS/metropolitan.xml"),
        ("뉴시스", "https://www.newsis.com/RSS/country.xml"),
        ("SBS", "https://news.sbs.co.kr/news/SectionRssFeed.do?sectionId=03&plink=RSSREADER"),
        ("MBC", "https://imnews.imbc.com/rss/news/news_00.xml"),
        ("KBS", "https://news.kbs.co.kr/api/v1/rss/society"),
        ("노컷뉴스", "https://rss.nocutnews.co.kr/nocutnews.xml"),
        ("매일경제", "https://www.mk.co.kr/rss/50400012/"),
        ("동아일보", "https://rss.donga.com/national.xml"),
        ("경향신문", "https://www.khan.co.kr/rss/rssdata/society_news.xml"),
    ]

    for source_name, feed_url in direct_feeds:
        try:
            resp = requests.get(feed_url, headers=HEADERS, timeout=10)
            if resp.status_code != 200:
                continue
            root = ET.fromstring(resp.content)
            for item in root.findall("./channel/item"):
                title = clean_html(item.findtext("title", ""))
                desc = clean_html(item.findtext("description", ""))
                link = item.findtext("link", "").strip()
                if not title or not link or title in seen_titles:
                    continue
                if is_roundup_article(title):
                    continue
                if not any(k in title or k in desc for k in fire_keywords):
                    continue
                seen_titles.add(title)
                body, meta_pub = fetch_article_body_and_pubdate(link)
                has_body = len(body) >= 100
                content = body if has_body else desc
                pub_raw = item.findtext("pubDate", "").strip()
                pub_kst = parse_pubdate_kst(pub_raw) or meta_pub
                parsed_ign = extract_verified_ignition_time(content, pub_kst) if has_body else None
                items.append({
                    "title": title,
                    "link": link,
                    "pubDate": pub_kst.strftime("%Y-%m-%d %H:%M KST") if pub_kst else pub_raw,
                    "source": source_name,
                    "content": content,
                    "timeHints": extract_time_hints(f"{title} {content}"),
                    "parsedIgnitionTime": parsed_ign,
                    "hasBody": has_body,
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
        '("대전" OR "세종" OR "충남" OR "충북" OR "천안" OR "청주" OR "아산" OR "서산" OR "당진") "화재" when:3d',
        '("부산" OR "경남" OR "울산" OR "창원" OR "김해" OR "양산") "화재" when:3d',
        '("대구" OR "경북" OR "포항" OR "구미" OR "경주" OR "안동") "화재" when:3d',
        '("광주" OR "전남" OR "전북" OR "전주" OR "여수" OR "순천" OR "익산") "화재" when:3d',
        '("강원" OR "춘천" OR "원주" OR "강릉" OR "제주" OR "서귀포") "화재" when:3d',
        '("서울" OR "인천" OR "경기" OR "수원" OR "화성" OR "평택" OR "안성") "화재" when:3d',
    ]

    gnews_raw = []
    for q in google_queries:
        url = f"https://news.google.com/rss/search?q={quote(q)}&hl=ko&gl=KR&ceid=KR:ko"
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
            for item in root.findall("./channel/item")[:22]:
                title = clean_html(item.findtext("title", ""))
                raw_link = item.findtext("link", "").strip()
                if not title or not raw_link or title in seen_titles:
                    continue
                if is_roundup_article(title):
                    continue
                seen_titles.add(title)
                gnews_raw.append({
                    "title": title,
                    "raw_link": raw_link,
                    "desc": clean_html(item.findtext("description", "")),
                    "pub_raw": item.findtext("pubDate", "").strip(),
                    "source": item.findtext("source", "언론사").strip(),
                })
        except Exception as e:
            print(f"Google RSS warning [{q}]: {e}")

    def process_gnews(entry, should_decode):
        pub_kst = parse_pubdate_kst(entry["pub_raw"])
        final_link = entry["raw_link"]
        body = ""
        meta_pub = None
        if should_decode:
            decoded = decode_google_news_url(entry["raw_link"])
            if decoded and "news.google.com" not in decoded:
                final_link = decoded
                body, meta_pub = fetch_article_body_and_pubdate(decoded)
        if not pub_kst and meta_pub:
            pub_kst = meta_pub
        has_body = len(body) >= 100
        content = body if has_body else entry["desc"]
        parsed_ign = extract_verified_ignition_time(content, pub_kst) if has_body else None
        return {
            "title": entry["title"],
            "link": final_link,
            "pubDate": pub_kst.strftime("%Y-%m-%d %H:%M KST") if pub_kst else entry["pub_raw"],
            "source": entry["source"],
            "content": content,
            "timeHints": extract_time_hints(f"{entry['title']} {content}"),
            "parsedIgnitionTime": parsed_ign,
            "hasBody": has_body,
        }

    with ThreadPoolExecutor(max_workers=8) as ex:
        futures = [ex.submit(process_gnews, entry, i < 130) for i, entry in enumerate(gnews_raw)]
        for f in futures:
            try:
                items.append(f.result())
            except Exception:
                pass

    items.sort(key=lambda x: (
        1 if is_soft_multi_fire(x["title"]) else 0,
        0 if x["hasBody"] else 1,
        0 if x["parsedIgnitionTime"] else 1
    ))

    indexed_items = []
    for idx, item in enumerate(items[:180]):
        indexed_items.append({
            "idx": idx,
            "title": item["title"],
            "pubDate": item["pubDate"],
            "source": item["source"],
            "content": item["content"],
            "timeHints": item["timeHints"],
            "parsedIgnitionTime": item["parsedIgnitionTime"],
            "_hasBody": item["hasBody"],
            "_link": item["link"]
        })

    body_ok = sum(1 for x in indexed_items if x["_hasBody"])
    parsed_ok = sum(1 for x in indexed_items if x["parsedIgnitionTime"])
    print(f"Total candidates: {len(indexed_items)} (body={body_ok}, parsedTime={parsed_ok})")
    return indexed_items


def call_gemini_for_chunk(chunk_items, candidates):
    prompt_payload = [
        {
            "idx": it["idx"],
            "title": it["title"],
            "pubDate": it["pubDate"],
            "source": it["source"],
            "content": it["content"],
            "timeHints": it["timeHints"],
            "parsedIgnitionTime": it["parsedIgnitionTime"]
        }
        for it in chunk_items
    ]

    prompt = f"""
너는 대한민국 국립과학수사연구원 화재 브리핑 검증 AI야.
현재 시각은 {NOW_KST.strftime('%Y-%m-%d %H:%M')} (KST)이고, 허용되는 실제 화재 발생 범위는 {CUTOFF_KST.strftime('%Y-%m-%d %H:%M')} ~ {NOW_KST.strftime('%Y-%m-%d %H:%M')} (최근 72시간)이야.

아래 뉴스 목록에서 **실제 대한민국에서 최근 72시간 이내에 발생한 주요 화재 사건**을 빠짐없이 골라 JSON 배열로 정리해 줘.

[검증 규칙]
1. **위치 확인 및 시·군·구 기반 시·도 보완**:
   - 기사에 "충남", "충북" 같은 시/도 표기가 생략되고 **"천안", "청주", "아산", "수원", "포항" 등 시/군/구명만 있어도 반드시 해당하는 시/도(`충청남도`, `충청북도`, `경기도`, `경상북도` 등)를 채워 넣어.**
   - 대한민국 어느 지역인지 전혀 확인할 수 없는 기사만 제외해.
   - 교통사고·범죄·기타 사건이 함께 묶여 있는 "사건사고 종합", "밤사이 사건사고", "간추린 뉴스", "주요뉴스" 형태의 기사는 **무조건 제외**해.
   - 개별 화재 1건만 다룬 화재 단독 기사를 최우선으로 선별해.
2. **자체진화·초기진화 경미 사건 및 소방서 홍보성 기사 제외**:
   - 거주자·점주·관계자가 소화기나 주택용 소방시설(감지기·소화기)로 **자체 진화·초기 진화하여 인명피해가 없고 재산피해도 없거나 극히 미미한 사건**(예: "피해 최소화", "큰 피해를 막음", "단순 그을음", "OO소방서 신속 대응·소화기 덕분")은 **제외**해.
   - 단, 자체 진화 중이라도 **사망·부상(화상·연기 흡입 등) 인명피해가 1명 이상** 발생했거나, **재산피해가 300만 원 이상·전소·반소** 등 실질적인 피해가 발생한 사건은 반드시 포함해.
3. **과거 사건 및 비대상 제외**:
   - **기사 보도일(`pubDate`)이 최근이라도 실제 화재 발생일이 72시간 이전인 과거 화재**(재판·1심·항소심·징역·선고·기소·중대재해처벌법·배상·추모·원인규명 결과 발표·과거 화재 회고 등)는 **절대 포함하지 마.**
   - 본문에서 **실제 화재가 최근 72시간 내에 발생했다는 날짜/시각 근거가 확인되지 않으면** 보도일을 `ignitionDate`로 대체하지 말고 해당 기사를 제외해.
   - 단순 산불(임야 화재), 해외 화재, 화재 예방 캠페인·훈련 기사는 제외해.
   - "망연자실", "눈물", "잿더미", "삶의 터전", "피해 복구", "합동감식", "긴급 대피", "참사 막았다" 등 상인 반응·감성 르포·기관 홍보·사후 복구 기사는 제외하고, **화재 발생 및 피해 사실 자체를 다룬 순수 화재 보도**만 선별해.
4. **발생 일자·시각 초정밀 추출 (`ignitionTime` / `ignitionDate` / `timeNote`)**:
   - **"오늘", "어제", "전날" 같은 상대 날짜는 절대 현재 시각({NOW_KST.strftime('%Y-%m-%d')}) 기준이 아니라, 반드시 해당 기사의 `pubDate`(보도일시)를 기준으로 계산해.**
   - `parsedIgnitionTime` 값이 제공되어 있으면 본문(`content`)에서 직접 검증한 발생 시각이므로, 본문 내용과 모순이 없는 한 최우선으로 활용해.
   - 진화/완진 시각이 아니라 **화재 발생·신고 접수 시각**을 넣어.
   - 발생 시각은 절대 `pubDate`(보도 시각)보다 미래일 수 없어.
   - 본문이나 `timeHints`에 구체적인 시·분이 없으면 **절대 `pubDate` 시각이나 `00:00`을 임의로 넣지 말고** `ignitionTime`을 `null`로 두고, `ignitionDate`에 확인된 날짜(`"YYYY-MM-DD"`)를 적어.
   - **`timeNote`에는 절대 날짜(`2026-12-07` 등)를 반복해서 적지 말고**, `"시각 미상"` 또는 시간대(`"새벽 시간대"`, `"오전 시간대"`, `"오후 시간대"`, `"밤 시간대"`)만 적어.
5. **중복 기사 통합 및 제목 표준화 (`title`, `sourceIdx`, `relatedSourceIdxs`)**:
   - 같은 화재 사건(같은 지역·같은 시설·같은 시간대)을 다룬 기사가 여러 개면 1건으로 합치되, **같은 시·도라도 시설(예: 창고 vs 고등학교)이나 구·군·시각이 다른 별개 사건은 절대 하나로 합치지 마.**
   - `title`은 언론사 자극적 제목을 그대로 쓰지 말고, 반드시 **`"[시/군/구] [대상물/장소] 화재"` 형태의 간결하고 건조한 사건명**(예: `"동해시 묵호항 어판장 화재"`, `"음성군 사무실 신축 공사현장 화재"`)으로 작성해. 따옴표나 감정적 표현은 절대 넣지 마.
   - `sourceIdx`에는 `"화재"`, `"불"`, `"진화"`, `"전소"` 등 핵심 화재 키워드가 포함된 가장 객관적인 스트레이트 기사의 `idx`를 정수로 넣어줘.
   - 같은 화재 사건을 다룬 나머지 단독 기사가 더 있다면 그 `idx`들을 최대 2개까지 `relatedSourceIdxs` 정수 배열로 함께 넣어줘. (없으면 `[]`)
6. `sido`에는 시/도만 적고, `sigungu`에는 시/도를 중복 반복하지 말고 시/군/구 및 상세지역만 적어.
7. 사망자(deaths), 부상자(injuries)는 정수(없으면 0), 재산피해액(propertyDamageManwon)은 만원 단위 정수(미상이면 0)로 작성해.
8. 마크다운 코드블록 없이 순수 JSON 배열만 출력해:

[
  {{
    "id": "고유문자열",
    "sourceIdx": 0,
    "relatedSourceIdxs": [1, 2],
    "title": "사건 제목",
    "sido": "시/도 (예: 서울특별시, 경기도, 경상북도)",
    "sigungu": "시/군/구 및 상세지역 (예: 용인시 처인구)",
    "ignitionTime": "YYYY-MM-DDTHH:MM:00+09:00",
    "ignitionDate": "YYYY-MM-DD",
    "timeNote": "시각 미상 또는 시간대(날짜 입력 금지)",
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
                if isinstance(parsed, dict):
                    for key in ("incidents", "items", "data", "results"):
                        if isinstance(parsed.get(key), list):
                            parsed = parsed[key]
                            break
                if not isinstance(parsed, list):
                    parsed = []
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
        if is_roundup_article(src.get("title", "")):
            continue

        item["newsUrl"] = src["_link"]
        item["newsSource"] = src["source"]
        item["newsTitle"] = src["title"]
        item["_pubDate"] = src.get("pubDate", "")
        item["_content"] = src.get("content", "")

        parsed_times = []
        if src.get("parsedIgnitionTime"):
            parsed_times.append(src["parsedIgnitionTime"])

        related = []
        seen_urls = {src["_link"]}
        raw_rel = item.get("relatedSourceIdxs") or []
        if isinstance(raw_rel, list):
            for r_idx in raw_rel:
                try:
                    r_int = int(r_idx)
                except (TypeError, ValueError):
                    continue
                r_src = by_idx.get(r_int)
                if not r_src or not r_src.get("_link"):
                    continue
                if r_src["_link"] in seen_urls or is_roundup_article(r_src.get("title", "")):
                    continue
                seen_urls.add(r_src["_link"])
                if r_src.get("parsedIgnitionTime"):
                    parsed_times.append(r_src["parsedIgnitionTime"])
                related.append({
                    "url": r_src["_link"],
                    "source": r_src["source"],
                    "title": r_src["title"]
                })
                if len(related) >= 2:
                    break

        if parsed_times:
            item["timeVerified"] = True
            if not item.get("ignitionTime"):
                item["ignitionTime"] = parsed_times[0]
            else:
                try:
                    g_dt = datetime.fromisoformat(item["ignitionTime"])
                    p_dt = datetime.fromisoformat(parsed_times[0])
                    if g_dt.tzinfo is None:
                        g_dt = g_dt.replace(tzinfo=KST)
                    if abs((g_dt - p_dt).total_seconds()) > 3 * 3600:
                        item["ignitionTime"] = parsed_times[0]
                except Exception:
                    item["ignitionTime"] = parsed_times[0]
        else:
            item["timeVerified"] = bool(src.get("_hasBody") and item.get("ignitionTime"))

        item["relatedNews"] = related
        item.pop("relatedSourceIdxs", None)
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


def normalize_sido(sido):
    s = re.sub(r"\s+", "", sido or "")
    for prefix, canonical in SIDO_PREFIX_MAP:
        if s.startswith(prefix):
            return canonical
    return ""


def infer_sido_from_sigungu_or_title(item):
    """sido가 누락되었을 때 sigungu·제목·요약의 시·군·구명으로 시·도를 자동 복원."""
    search_space = " ".join([
        item.get("sido", ""),
        item.get("sigungu", ""),
        item.get("title", ""),
        item.get("newsTitle", ""),
        item.get("summary", ""),
    ])
    for city_key, full_sido in SIGUNGU_TO_SIDO.items():
        if city_key in search_space:
            return full_sido
    return ""


def is_same_region_group(sido_a, sido_b):
    if not sido_a or not sido_b:
        return False
    if sido_a == sido_b:
        return True
    return any(sido_a in g and sido_b in g for g in REGION_GROUPS)


def is_vague_sigungu(sigungu):
    s = re.sub(r"\s+", "", sigungu or "")
    if not s:
        return True
    vague_keywords = [
        "미상", "불명", "상세", "일대", "일원", "전역", "곳곳", "시내", "군내",
        "대구시", "부산시", "광주시", "대전시", "울산시", "서울시", "인천시"
    ]
    return any(k in s for k in vague_keywords)


def extract_primary_sigungu(sigungu):
    if is_vague_sigungu(sigungu):
        return ""
    parts = [p for p in re.split(r"\s+", (sigungu or "").strip()) if p]
    for p in parts:
        if p in TOKEN_STOPWORDS or normalize_sido(p):
            continue
        return p
    return ""


def extract_facility_categories(item):
    title_text = f"{item.get('title', '')} {item.get('newsTitle', '')}"
    cats = {name for name, pat in FACILITY_CATEGORIES.items() if pat.search(title_text)}
    if cats:
        return cats
    summary_text = item.get("summary", "")
    return {name for name, pat in FACILITY_CATEGORIES.items() if pat.search(summary_text)}


def is_vague_damage_text(text):
    t = re.sub(r"\s+", "", text or "")
    return not t or any(k in t for k in ["미상", "조사중", "파악중", "불명", "알수없음"])


def sanitize_time_note(item):
    if item.get("ignitionTime"):
        item["timeNote"] = ""
        return
    note = (item.get("timeNote") or "").strip()
    ign_date = (item.get("ignitionDate") or "").strip()
    if (
        not note
        or note == ign_date
        or DATE_ONLY_NOTE_PATTERN.fullmatch(note)
        or (ign_date and ign_date in note and not re.search(r"(새벽|오전|오후|아침|낮|저녁|밤|주말|미상)", note))
    ):
        item["timeNote"] = "시각 미상"
    else:
        item["timeNote"] = note


def clean_incident_fields(item):
    sido = (item.get("sido") or "").strip()
    if not normalize_sido(sido):
        inferred = infer_sido_from_sigungu_or_title(item)
        if inferred:
            sido = inferred

    sigungu = (item.get("sigungu") or "").strip()

    if sido and sigungu.startswith(sido):
        trimmed = sigungu[len(sido):].strip()
        if trimmed:
            sigungu = trimmed

    if not sigungu or re.fullmatch(r"(?:미상|불명|알\s*수\s*없음|상세\s*지역\s*미상)", sigungu):
        sigungu = "상세지역 미상"

    item["sido"] = sido
    item["sigungu"] = sigungu

    dmg_text = (item.get("propertyDamageText") or "").strip()
    if not dmg_text or dmg_text in ("미상", "불명", "피해 미상", "알 수 없음"):
        item["propertyDamageText"] = "재산피해 조사 중"

    sanitize_time_note(item)


def enrich_missing_times(incidents):
    targets = [it for it in incidents if not it.get("ignitionTime") or not it.get("timeVerified")]
    if not targets:
        return incidents

    def enrich_one(item):
        if is_past_or_followup_item(item):
            item["_dropOld"] = True
            return False

        urls = []
        if item.get("newsUrl"):
            urls.append(item["newsUrl"])
        for rel in item.get("relatedNews", []):
            if isinstance(rel, dict) and rel.get("url"):
                urls.append(rel["url"])

        fallback_anchor = NOW_KST
        ign_date = (item.get("ignitionDate") or "")[:10]
        if len(ign_date) == 10:
            try:
                d_end = datetime.strptime(ign_date, "%Y-%m-%d").replace(hour=23, minute=59, tzinfo=KST)
                fallback_anchor = min(d_end, NOW_KST)
            except Exception:
                pass

        fetched_any_body = False
        has_recent_anchor = False

        for raw_url in urls:
            target_url = decode_google_news_url(raw_url) if "news.google.com" in raw_url else raw_url
            if not target_url or "news.google.com" in target_url:
                continue
            body, meta_pub = fetch_article_body_and_pubdate(target_url)
            if len(body) < 80:
                continue

            fetched_any_body = True
            if is_past_or_followup_item(item, extra_body=body):
                item["_dropOld"] = True
                return False

            if has_recent_ignition_anchor(f"{item.get('title', '')} {body}"):
                has_recent_anchor = True

            anchor = meta_pub or fallback_anchor
            parsed_iso = extract_verified_ignition_time(body, anchor)
            if parsed_iso:
                try:
                    dt = datetime.fromisoformat(parsed_iso)
                    if dt.tzinfo is None:
                        dt = dt.replace(tzinfo=KST)
                    else:
                        dt = dt.astimezone(KST)
                    if CUTOFF_KST <= dt <= NOW_KST:
                        item["ignitionTime"] = dt.isoformat()
                        item["ignitionDate"] = dt.strftime("%Y-%m-%d")
                        item["timeVerified"] = True
                        item["timeNote"] = ""
                        return True
                except Exception:
                    pass

            if not item.get("timeNote") or item.get("timeNote") == "시각 미상":
                tod = extract_time_of_day_note(body)
                if tod:
                    item["timeNote"] = tod

        if fetched_any_body and not item.get("ignitionTime") and not has_recent_anchor:
            item["_dropOld"] = True

        return False

    recovered = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        for ok in ex.map(enrich_one, targets):
            if ok:
                recovered += 1

    for it in incidents:
        sanitize_time_note(it)
    dropped = sum(1 for it in incidents if it.get("_dropOld"))
    print(f"Enriched & crosschecked: recovered={recovered}/{len(targets)}, dropped_old={dropped}")
    return incidents


def filter_72h(incidents):
    valid = []
    for item in incidents:
        if item.get("_dropOld"):
            continue
        if is_roundup_article(item.get("title", "")) or (item.get("newsTitle") and is_roundup_article(item.get("newsTitle", ""))):
            continue
        if is_past_or_followup_item(item):
            continue
        clean_incident_fields(item)
        if not normalize_sido(item.get("sido", "")):
            continue
        if is_minor_self_extinguished(item):
            continue
        if "relatedNews" not in item or not isinstance(item["relatedNews"], list):
            item["relatedNews"] = []

        pub_dt = parse_pubdate_kst_from_local(item.get("_pubDate", ""))

        ign_str = item.get("ignitionTime")
        if ign_str:
            try:
                dt = datetime.fromisoformat(ign_str)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=KST)
                else:
                    dt = dt.astimezone(KST)

                if pub_dt and dt > pub_dt + timedelta(minutes=15):
                    shifted = dt - timedelta(days=1)
                    if shifted <= pub_dt + timedelta(minutes=15) and CUTOFF_KST <= shifted <= NOW_KST:
                        dt = shifted
                    else:
                        item["ignitionTime"] = None
                        dt = None

                if dt is not None:
                    if CUTOFF_KST <= dt <= NOW_KST:
                        item["ignitionTime"] = dt.isoformat()
                        item["ignitionDate"] = dt.strftime("%Y-%m-%d")
                        item["timeNote"] = ""
                        valid.append(item)
                    continue
            except Exception:
                pass

        ign_date_str = item.get("ignitionDate")
        if ign_date_str:
            try:
                d = datetime.strptime(ign_date_str[:10], "%Y-%m-%d").replace(tzinfo=KST)
                day_end = d + timedelta(hours=23, minutes=59)
                if d <= NOW_KST and day_end >= CUTOFF_KST:
                    body_txt = item.get("_content", "")
                    if body_txt and not has_recent_ignition_anchor(f"{item.get('title', '')} {body_txt}"):
                        continue
                    item["ignitionTime"] = None
                    sanitize_time_note(item)
                    valid.append(item)
                    continue
            except Exception:
                pass

    for item in valid:
        item.pop("_pubDate", None)
        item.pop("_content", None)
        item.pop("_dropOld", None)
    return valid


def extract_content_tokens(text):
    raw_words = re.findall(r"[가-힣A-Za-z0-9]{2,}", text or "")
    tokens = set()
    for w in raw_words:
        if w.isdigit():
            continue
        stem = PARTICLE_SUFFIX_PATTERN.sub("", w) if len(w) >= 3 else w
        if len(stem) < 2:
            stem = w
        if stem in TOKEN_STOPWORDS or w in TOKEN_STOPWORDS:
            continue
        tokens.add(stem)
    return tokens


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


def extract_landmark_tokens(item):
    text = f"{item.get('sigungu', '')} {item.get('title', '')} {item.get('summary', '')}"
    raw_words = re.findall(r"[가-힣A-Za-z0-9]{2,}", text)
    landmarks = set()
    for w in raw_words:
        stem = PARTICLE_SUFFIX_PATTERN.sub("", w) if len(w) >= 3 else w
        if stem in TOKEN_STOPWORDS or stem in GENERIC_LANDMARKS or normalize_sido(stem):
            continue
        if LANDMARK_TOKEN_PATTERN.match(stem) or DONG_TOKEN_PATTERN.match(stem):
            landmarks.add(stem)
    return landmarks


def extract_gu_token(sigungu):
    for p in re.split(r"\s+", (sigungu or "").strip()):
        if len(p) >= 2 and p.endswith("구") and p not in ("상세지역", "지구"):
            return p
    return ""


def is_duplicate_incident(a, b):
    sido_a = normalize_sido(a.get("sido", ""))
    sido_b = normalize_sido(b.get("sido", ""))

    dt_a, has_time_a = parse_dt_safe(a)
    dt_b, has_time_b = parse_dt_safe(b)

    diff_hours = None
    if dt_a and dt_b:
        if has_time_a and has_time_b:
            diff_hours = abs((dt_a - dt_b).total_seconds()) / 3600.0
            if diff_hours > 48:
                return False
        else:
            if abs((dt_a.date() - dt_b.date()).days) > 2:
                return False

    cats_a = extract_facility_categories(a)
    cats_b = extract_facility_categories(b)
    if cats_a and cats_b and cats_a.isdisjoint(cats_b):
        return False

    # 1. 같은 시·도 내 48시간 이내 고유 지명·랜드마크(예: 묵호항, 묵호진동) 겹침
    if sido_a and sido_a == sido_b:
        lm_a = extract_landmark_tokens(a)
        lm_b = extract_landmark_tokens(b)
        if lm_a & lm_b:
            return True
        if any(
            x[:2] == y[:2] and x[:2] not in GENERIC_LANDMARK_PREFIXES
            for x in lm_a for y in lm_b
            if len(x) >= 3 and len(y) >= 3
        ):
            return True

    title_tokens_a = extract_content_tokens(f"{a.get('sigungu', '')} {a.get('title', '')}")
    title_tokens_b = extract_content_tokens(f"{b.get('sigungu', '')} {b.get('title', '')}")
    title_overlap = title_tokens_a & title_tokens_b

    tokens_a = extract_content_tokens(
        f"{a.get('sigungu', '')} {a.get('title', '')} {a.get('propertyDamageText', '')} {a.get('summary', '')}"
    )
    tokens_b = extract_content_tokens(
        f"{b.get('sigungu', '')} {b.get('title', '')} {b.get('propertyDamageText', '')} {b.get('summary', '')}"
    )
    overlap = tokens_a & tokens_b

    prim_sig_a = extract_primary_sigungu(a.get("sigungu", ""))
    prim_sig_b = extract_primary_sigungu(b.get("sigungu", ""))
    vague_a = not prim_sig_a
    vague_b = not prim_sig_b

    # 2. 같은 시·군·구 + 같은 특정 시설군(시장/어판장, 공장/창고 등) + 36시간 이내
    if sido_a and sido_a == sido_b and not vague_a and not vague_b and prim_sig_a[:2] == prim_sig_b[:2]:
        gu_a = extract_gu_token(a.get("sigungu", ""))
        gu_b = extract_gu_token(b.get("sigungu", ""))
        same_gu_ok = not (gu_a and gu_b and gu_a != gu_b)
        specific_cats = (cats_a & cats_b) - {"주거", "차량"}
        if same_gu_ok and specific_cats and (diff_hours is None or diff_hours <= 36):
            return True

    if diff_hours is not None and diff_hours > 3:
        return bool(sido_a and sido_a == sido_b and len(title_overlap) >= 2)

    if not vague_a and not vague_b and prim_sig_a[:2] != prim_sig_b[:2]:
        if not (sido_a == sido_b and len(title_overlap) >= 2):
            return False

    dmg_a = int(a.get("propertyDamageManwon", 0))
    dmg_b = int(b.get("propertyDamageManwon", 0))
    same_damage = dmg_a > 0 and dmg_a == dmg_b

    if sido_a and sido_b and sido_a != sido_b:
        cross_mentioned = (
            sido_a in f"{b.get('sigungu', '')} {b.get('title', '')}"
            or sido_b in f"{a.get('sigungu', '')} {a.get('title', '')}"
        )
        if not (is_same_region_group(sido_a, sido_b) and (vague_a or vague_b or cross_mentioned)):
            return False
        return len(overlap) >= 2 and len(title_overlap) >= 1

    if vague_a or vague_b:
        if same_damage and (len(overlap) >= 1 or bool(cats_a & cats_b)):
            return True
        if len(overlap) >= 2 and len(title_overlap) >= 1:
            return True
        if len(overlap) >= 3:
            return True
        return False

    if same_damage and (len(overlap) >= 1 or bool(cats_a & cats_b)):
        return True
    if len(title_overlap) >= 2:
        return True
    if len(overlap) >= 2:
        return True
    if len(title_overlap) >= 1 and bool(cats_a & cats_b):
        return True

    return False


def primary_score(item):
    raw_title = item.get("newsTitle") or item.get("title", "")
    score = 0
    if not is_soft_multi_fire(raw_title):
        score += 4
    if CORE_FIRE_KEYWORD_PATTERN.search(raw_title):
        score += 4
    if not re.search(r"['\"‘’“”…]", raw_title):
        score += 3
    if AFTERMATH_EMOTIONAL_PATTERN.search(raw_title) or EVAC_PR_PATTERN.search(raw_title):
        score -= 8
    if item.get("timeVerified") and item.get("ignitionTime"):
        score += 5
    elif item.get("ignitionTime"):
        score += 2
    if not is_vague_sigungu(item.get("sigungu", "")):
        score += 2
    if int(item.get("propertyDamageManwon", 0)) > 0:
        score += 2
    elif not is_vague_damage_text(item.get("propertyDamageText", "")):
        score += 1
    return score


def collect_related_news(base, other):
    main_url = base.get("newsUrl", "")
    main_source = base.get("newsSource", "")
    candidates = []

    def add_cand(url, source, title=""):
        if not url or url == main_url:
            return
        if is_roundup_article(title):
            return
        candidates.append({"url": url, "source": source or "언론사", "title": title or ""})

    for src_item in (base, other):
        if src_item.get("newsUrl") and src_item.get("newsUrl") != main_url:
            add_cand(src_item.get("newsUrl"), src_item.get("newsSource"), src_item.get("newsTitle") or src_item.get("title", ""))
        for rel in src_item.get("relatedNews", []):
            if isinstance(rel, dict):
                add_cand(rel.get("url"), rel.get("source"), rel.get("title", ""))

    seen_urls = {main_url}
    diff_source = []
    same_source = []
    for c in candidates:
        if c["url"] in seen_urls:
            continue
        seen_urls.add(c["url"])
        if c["source"] != main_source and not any(x["source"] == c["source"] for x in diff_source):
            diff_source.append(c)
        else:
            same_source.append(c)

    return (diff_source + same_source)[:2]


def choose_better_incident(prev, curr):
    if primary_score(curr) >= primary_score(prev):
        base, other = dict(curr), dict(prev)
    else:
        base, other = dict(prev), dict(curr)

    if is_vague_sigungu(base.get("sigungu", "")) and not is_vague_sigungu(other.get("sigungu", "")):
        base["sigungu"] = other["sigungu"]

    if is_vague_damage_text(base.get("propertyDamageText", "")) and not is_vague_damage_text(other.get("propertyDamageText", "")):
        base["propertyDamageText"] = other["propertyDamageText"]

    if other.get("timeVerified") and other.get("ignitionTime") and not base.get("timeVerified"):
        base["ignitionTime"] = other["ignitionTime"]
        base["ignitionDate"] = other.get("ignitionDate")
        base["timeVerified"] = True
    elif not base.get("ignitionTime") and other.get("ignitionTime"):
        base["ignitionTime"] = other["ignitionTime"]
        base["ignitionDate"] = other.get("ignitionDate")

    if base.get("ignitionTime") and other.get("ignitionTime"):
        dt_base, _ = parse_dt_safe(base)
        dt_other, _ = parse_dt_safe(other)
        if dt_base and dt_other and dt_other < dt_base:
            base["ignitionTime"] = other["ignitionTime"]
            base["ignitionDate"] = other.get("ignitionDate")

    if (not base.get("timeNote") or "미상" in base.get("timeNote", "")) and other.get("timeNote") and "미상" not in other.get("timeNote", ""):
        base["timeNote"] = other["timeNote"]

    base["deaths"] = max(int(prev.get("deaths", 0)), int(curr.get("deaths", 0)))
    base["injuries"] = max(int(prev.get("injuries", 0)), int(curr.get("injuries", 0)))
    base["propertyDamageManwon"] = max(
        int(prev.get("propertyDamageManwon", 0)),
        int(curr.get("propertyDamageManwon", 0))
    )

    if len((base.get("summary") or "").strip()) < 15 and len((other.get("summary") or "").strip()) >= 15:
        base["summary"] = other["summary"]

    base["relatedNews"] = collect_related_news(base, other)
    sanitize_time_note(base)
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
    combined = filter_72h(list(existing_list)) + list(new_list)
    deduped = deduplicate_incidents(combined)
    return filter_72h(deduped)


def is_potentially_same_incident(a, b):
    """장소와 일시가 유사해 동일 사건인지 AI 재검증이 필요한 쌍인지 판별."""
    dt_a, has_time_a = parse_dt_safe(a)
    dt_b, has_time_b = parse_dt_safe(b)

    if dt_a and dt_b:
        if has_time_a and has_time_b:
            if abs((dt_a - dt_b).total_seconds()) > 48 * 3600:
                return False
        else:
            if abs((dt_a.date() - dt_b.date()).days) > 2:
                return False

    sido_a = normalize_sido(a.get("sido", ""))
    sido_b = normalize_sido(b.get("sido", ""))
    prim_a = extract_primary_sigungu(a.get("sigungu", ""))
    prim_b = extract_primary_sigungu(b.get("sigungu", ""))

    tokens_a = extract_content_tokens(f"{a.get('sigungu', '')} {a.get('title', '')} {a.get('summary', '')}")
    tokens_b = extract_content_tokens(f"{b.get('sigungu', '')} {b.get('title', '')} {b.get('summary', '')}")
    shared_tokens = tokens_a & tokens_b

    if sido_a and sido_a == sido_b:
        if not prim_a or not prim_b or prim_a[:2] == prim_b[:2]:
            return True
        cats_a = extract_facility_categories(a)
        cats_b = extract_facility_categories(b)
        if bool(cats_a & cats_b) or len(shared_tokens) >= 1:
            return True
        if (int(a.get("deaths", 0)) > 0 and a.get("deaths") == b.get("deaths")) or (
            int(a.get("injuries", 0)) > 0 and a.get("injuries") == b.get("injuries")
        ):
            return True
        return False

    if sido_a and sido_b and is_same_region_group(sido_a, sido_b):
        if (not prim_a or not prim_b) and len(shared_tokens) >= 1:
            return True

    return False


def recheck_duplicates_with_gemini(incidents):
    """장소·일시가 유사한 후보군만 추려 Gemini로 동일 사건 여부를 2차 검증 후 병합."""
    if len(incidents) < 2:
        return incidents

    suspicious_indices = set()
    for i in range(len(incidents)):
        for j in range(i + 1, len(incidents)):
            if is_potentially_same_incident(incidents[i], incidents[j]):
                suspicious_indices.add(i)
                suspicious_indices.add(j)

    if not suspicious_indices:
        return incidents

    check_payload = [
        {
            "idx": idx,
            "title": incidents[idx].get("title", ""),
            "sido": incidents[idx].get("sido", ""),
            "sigungu": incidents[idx].get("sigungu", ""),
            "ignitionTime": incidents[idx].get("ignitionTime") or incidents[idx].get("ignitionDate") or "",
            "deaths": incidents[idx].get("deaths", 0),
            "injuries": incidents[idx].get("injuries", 0),
            "propertyDamageText": incidents[idx].get("propertyDamageText", ""),
            "summary": incidents[idx].get("summary", ""),
        }
        for idx in sorted(suspicious_indices)
    ]

    prompt = f"""
너는 대한민국 화재 사건 중복 판별 검증 AI야.
아래 화재 목록에는 발생 지역과 일시가 비슷한 사건들이 들어 있어.
실제로 **물리적으로 동일한 하나의 화재 사건**을 다르게 표현한 항목들을 찾아 `idx`끼리 묶어 줘.

[판별 기준]
1. 같은 화재라도 언론사마다 장소·시설 표현이 다를 수 있어 (예: "어판장" vs "활어회센터" vs "바닷가 수산시장", "공장" vs "제조업체 작업장").
2. 같은 항구·산단·건물인데 인접 시·군명이 잘못 기재되었거나(예: 동해시 묵호항 vs 삼척시 묵호항), 초기 속보와 낮 브리핑 기사의 시각이 몇 시간 차이 나더라도 실제 같은 화재면 반드시 하나로 묶어.
3. 반대로 같은 시·군·구에서 같은 날 났더라도 시설 종류나 동네가 명확히 다른 별개 사건(예: 아파트 화재 vs 차량 화재, 서로 다른 읍·면의 주택 화재)은 절대 묶지 마.
4. 2개 이상이 중복된 그룹만 2차원 정수 배열로 출력해. 중복이 없으면 `[]`만 출력해.
예시: [[0, 3, 5], [2, 4]]

목록:
{json.dumps(check_payload, ensure_ascii=False)}
"""

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.0
        }
    }

    groups = None
    fence = chr(96) * 3
    try:
        candidates = get_candidate_models()
        for model_name in candidates:
            endpoint = f"https://generativelanguage.googleapis.com/v1beta/{model_name}:generateContent?key={GEMINI_API_KEY}"
            try:
                resp = requests.post(endpoint, json=payload, timeout=60)
                if resp.status_code == 200:
                    text = resp.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
                    text = re.sub(rf"^{fence}(?:json)?\s*|\s*{fence}$", "", text)
                    parsed = json.loads(text)
                    if isinstance(parsed, dict):
                        for key in ("groups", "duplicates", "merged", "items"):
                            if isinstance(parsed.get(key), list):
                                parsed = parsed[key]
                                break
                    if isinstance(parsed, list):
                        groups = parsed
                        break
            except Exception as e:
                print(f"Recheck warning [{model_name}]: {e}")
    except Exception as e:
        print(f"Recheck skipped: {e}")
        return incidents

    if not groups:
        return incidents

    parent = {i: i for i in range(len(incidents))}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(x, y):
        rx, ry = find(x), find(y)
        if rx != ry:
            if rx < ry:
                parent[ry] = rx
            else:
                parent[rx] = ry

    for group in groups:
        if not isinstance(group, list):
            continue
        valid_idxs = []
        for x in group:
            try:
                xi = int(x)
                if xi in suspicious_indices:
                    valid_idxs.append(xi)
            except (TypeError, ValueError):
                continue
        for k in range(1, len(valid_idxs)):
            union(valid_idxs[0], valid_idxs[k])

    grouped = {}
    for i in range(len(incidents)):
        grouped.setdefault(find(i), []).append(incidents[i])

    merged_result = []
    for group_items in grouped.values():
        acc = group_items[0]
        for other in group_items[1:]:
            acc = choose_better_incident(acc, other)
        merged_result.append(acc)

    print(f"AI 2nd-pass dedup: {len(incidents)} -> {len(merged_result)} (checked={len(suspicious_indices)})")
    return merged_result


def main():
    existing_incidents = load_existing_incidents()
    news_items = fetch_news()
    raw_incidents = analyze_with_gemini(news_items)
    new_verified = deduplicate_incidents(filter_72h(raw_incidents))
    final_incidents = merge_incidents(existing_incidents, new_verified)
    final_incidents = enrich_missing_times(final_incidents)
    final_incidents = filter_72h(final_incidents)
    final_incidents = deduplicate_incidents(final_incidents)
    final_incidents = recheck_duplicates_with_gemini(final_incidents)
    final_incidents = filter_72h(final_incidents)

    output = {
        "updatedAt": NOW_KST.strftime("%Y-%m-%d %H:%M"),
        "incidents": final_incidents
    }
    with open("data.json", "w", encoding="utf-8") as f:
        json.dump(output, f, ensure_ascii=False, indent=2)
    print(f"Merged: existing={len(existing_incidents)}, new={len(new_verified)}, final={len(final_incidents)}")


if __name__ == "__main__":
    main()
