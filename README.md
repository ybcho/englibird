# englibook
```python
import os, shutil
print("cwd:", os.getcwd())
print("files:", os.listdir("."))
print("node:", shutil.which("node"))


```

```text
cwd: /home/bard
files: ['voca.html', 'vocavoca_3.html', 'vocavoca.html']
node: None


```

```python
voca_server_code = r'''#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
영어 단어장 로컬 서버 및 기출문제 크롤러 (voca_server.py)

기능:
  1. 현재 폴더의 vocavoca_4.html, voca.html 정적 파일 서빙
  2. ./voca 폴더에 추출단어장 txt 저장 (파일명: YYYY-MM-DD.txt, 동일 날짜 시 YYYY-MM-DD_1.txt ...)
  3. ./voca 폴더의 단어장 txt / 기출_YYYY-MM-DD.txt 조회 API 제공
  4. 공개 웹 검색(DuckDuckGo HTML) 및 사용자 정의 공개 사이트(CUSTOM_EXAM_SOURCES)를 크롤링하여
     실제 기출 자료를 ./voca/기출_YYYY-MM-DD.txt 로 저장 (자료 없는 경우 허위 데이터 미생성)

실행 방법:
  python voca_server.py
  브라우저에서 http://127.0.0.1:8000/vocavoca_4.html 또는 http://127.0.0.1:8000/voca.html 접속

선택 설치 패키지 (미설치 시 Python 표준 라이브러리로 자동 동작):
  pip install beautifulsoup4 requests
"""

from __future__ import annotations

import datetime
import html as html_lib
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple

try:
    from bs4 import BeautifulSoup  # type: ignore
    HAS_BS4 = True
except ImportError:
    BeautifulSoup = None
    HAS_BS4 = False

try:
    import requests  # type: ignore
    HAS_REQUESTS = True
except ImportError:
    requests = None
    HAS_REQUESTS = False


HOST = "127.0.0.1"
PORT = int(os.environ.get("VOCA_PORT", "8000"))
BASE_DIR = Path(__file__).resolve().parent
VOCA_DIR = BASE_DIR / "voca"
VOCA_DIR.mkdir(parents=True, exist_ok=True)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)

# 사용자 정의 공개 기출 사이트 설정 슬롯
# robots.txt가 허용하는 공개 사이트의 검색 URL 템플릿을 추가하면 함께 크롤링합니다.
# 예시:
# {
#     "name": "공개 기출 아카이브",
#     "search_url": "https://example.org/search?q={word}",
#     "link_selector": "a.result-link",  # BeautifulSoup 사용 시
#     "snippet_selector": "p.result-snippet",
# }
CUSTOM_EXAM_SOURCES: List[Dict[str, str]] = []

EXAM_KEYWORDS = (
    "기출", "수능", "모의고사", "평가원", "교육청", "EBS", "토익", "TOEIC",
    "TOEFL", "TEPS", "텝스", "편입", "공무원", "문항", "빈칸", "정답", "해설",
    "선지", "출제", "어휘 문제", "past paper", "exam question", "multiple choice",
    "①", "②", "③", "④", "⑤", "(A)", "(B)", "(C)",
)

SKIP_EXTENSIONS = (".pdf", ".hwp", ".hwpx", ".doc", ".docx", ".xls", ".xlsx", ".zip", ".ppt", ".pptx")


def sanitize_field(value: object) -> str:
    """파이프(|) 구분자 및 줄바꿈으로 인한 TXT 파싱 깨짐 방지."""
    s = str(value if value is not None else "")
    s = re.sub(r"[\r\n\t]+", " ", s)
    s = s.replace("|", "¦")
    return s.strip()


def now_kst_or_local() -> datetime.datetime:
    """로컬 현재 시간 반환."""
    return datetime.datetime.now()


def safe_voca_path(filename: str) -> Optional[Path]:
    """경로 트래버설 방지: ./voca 내부의 .txt 파일만 허용."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    if not filename.lower().endswith(".txt"):
        return None
    clean_name = os.path.basename(filename)
    target = (VOCA_DIR / clean_name).resolve()
    voca_resolved = VOCA_DIR.resolve()
    try:
        target.relative_to(voca_resolved)
    except ValueError:
        return None
    return target


def next_dated_filename(date_str: Optional[str] = None, prefix: str = "") -> str:
    """
    동일 날짜 파일이 이미 있으면 _1, _2, ... 일련번호 부여.
    예: 2026-12-26.txt -> 2026-12-26_1.txt -> 2026-12-26_2.txt
    """
    VOCA_DIR.mkdir(parents=True, exist_ok=True)
    if not date_str or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str):
        date_str = now_kst_or_local().strftime("%Y-%m-%d")

    stem = f"{prefix}{date_str}"
    candidate = VOCA_DIR / f"{stem}.txt"
    if not candidate.exists():
        return candidate.name

    seq = 1
    while True:
        candidate = VOCA_DIR / f"{stem}_{seq}.txt"
        if not candidate.exists():
            return candidate.name
        seq += 1


def build_voca_txt(words: List[Dict], filename: str, created_at: str) -> str:
    """표준 추출단어장 TXT 문자열 생성."""
    lines = [
        "# 추출단어장",
        f"# 생성일시: {created_at}",
        f"# 파일명: {filename}",
        f"# 단어수: {len(words)}",
        "# 형식: 번호. [Lv.난이도] 단어 | 발음기호 | 강세표시 | 오디오URL | 뜻 | 용례 | 빈도",
        "-" * 60,
    ]
    for idx, item in enumerate(words, start=1):
        lv = sanitize_field(item.get("level", 3))
        word = sanitize_field(item.get("word", ""))
        phonetic = sanitize_field(item.get("phonetic", "")) or "-"
        accent = sanitize_field(item.get("accentText", "") or item.get("accent", "")) or "-"
        audio = sanitize_field(item.get("audioUrl", "") or item.get("audio", "")) or "-"
        meaning = sanitize_field(item.get("meaning", "")) or "-"
        example = sanitize_field(item.get("example", "")) or "-"
        count = sanitize_field(item.get("count", 1))
        lines.append(
            f"{idx}. [Lv.{lv}] {word} | {phonetic} | {accent} | {audio} | {meaning} | {example} | {count}"
        )
    return "\n".join(lines) + "\n"


def list_voca_files() -> Dict[str, List[Dict]]:
    """./voca 폴더 내 단어장 txt 파일과 기출_*.txt 파일 목록 조회."""
    VOCA_DIR.mkdir(parents=True, exist_ok=True)
    voca_files: List[Dict] = []
    exam_files: List[Dict] = []

    for path in sorted(VOCA_DIR.glob("*.txt")):
        stat = path.stat()
        mtime_str = datetime.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        name = path.name
        info = {
            "name": name,
            "size": stat.st_size,
            "modified_at": mtime_str,
        }
        if name.startswith("기출_"):
            m = re.match(r"^기출_(\d{4}-\d{2}-\d{2})(?:_(\d+))?\.txt$", name)
            info["date"] = m.group(1) if m else ""
            info["seq"] = int(m.group(2)) if (m and m.group(2)) else 0
            exam_files.append(info)
        else:
            m = re.match(r"^(\d{4}-\d{2}-\d{2})(?:_(\d+))?\.txt$", name)
            info["date"] = m.group(1) if m else ""
            info["seq"] = int(m.group(2)) if (m and m.group(2)) else 0
            voca_files.append(info)

    return {"voca_files": voca_files, "exam_files": exam_files}


def parse_exam_blocks(text: str, filename: str = "") -> List[Dict]:
    """기출_YYYY-MM-DD.txt 내용을 블록 구조 리스트로 파싱."""
    items: List[Dict] = []
    raw_blocks = [b.strip() for b in re.split(r"(?m)^===\s*$", text) if b.strip()]
    for block in raw_blocks:
        if block.startswith("#"):
            # 헤더 영역 무시 (블록 내부에 주석만 있는 경우)
            non_comment = [ln for ln in block.splitlines() if not ln.strip().startswith("#")]
            if not non_comment:
                continue
            block = "\n".join(non_comment).strip()
        if not block:
            continue

        record: Dict[str, str] = {"file": filename}
        current_key: Optional[str] = None
        for line in block.splitlines():
            m = re.match(r"^(WORD|SOURCE|URL|TITLE|DATE|QUESTION|ANSWER)\s*:\s*(.*)$", line)
            if m:
                current_key = m.group(1).lower()
                record[current_key] = m.group(2).strip()
            elif current_key in ("question", "answer"):
                record[current_key] = (record.get(current_key, "") + "\n" + line).strip()

        if record.get("word") and record.get("question"):
            items.append(record)
    return items


def format_exam_file(entries: List[Dict], filename: str, collected_at: str) -> str:
    """기출_YYYY-MM-DD.txt 파일 문자열 생성."""
    lines = [
        "# 기출문제 아카이브",
        f"# 수집일시: {collected_at}",
        f"# 파일명: {filename}",
        f"# 문항수: {len(entries)}",
        "# 형식: WORD / SOURCE / URL / TITLE / DATE / QUESTION / ANSWER (구분자: ===)",
        "",
    ]
    for e in entries:
        lines.append("===")
        lines.append(f"WORD: {e.get('word', '').strip()}")
        lines.append(f"SOURCE: {e.get('source', '').strip() or '웹 검색'}")
        lines.append(f"URL: {e.get('url', '').strip()}")
        lines.append(f"TITLE: {re.sub(r'[\\r\\n]+', ' ', e.get('title', '').strip())}")
        lines.append(f"DATE: {e.get('date', '').strip() or collected_at[:10]}")
        q_text = (e.get("question", "") or "").strip()
        lines.append(f"QUESTION: {q_text}")
        a_text = (e.get("answer", "") or "").strip()
        lines.append(f"ANSWER: {a_text}")
    lines.append("===")
    return "\n".join(lines) + "\n"


def save_exam_entries_for_date(new_entries: List[Dict], date_str: Optional[str] = None) -> Tuple[str, int]:
    """
    수집된 기출 자료를 ./voca/기출_YYYY-MM-DD.txt 에 병합 저장 (URL + WORD + TITLE 기준 중복 제거).
    자료가 0건이면 빈 파일을 만들지 않고 ("", 0) 반환.
    """
    if not new_entries:
        return ("", 0)

    VOCA_DIR.mkdir(parents=True, exist_ok=True)
    now = now_kst_or_local()
    if not date_str or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str):
        date_str = now.strftime("%Y-%m-%d")

    filename = f"기출_{date_str}.txt"
    target = VOCA_DIR / filename
    existing: List[Dict] = []
    if target.exists():
        existing = parse_exam_blocks(target.read_text(encoding="utf-8", errors="ignore"), filename)

    seen = set()
    merged: List[Dict] = []
    for item in existing + new_entries:
        key = (
            item.get("word", "").strip().lower(),
            item.get("url", "").strip().lower(),
            item.get("title", "").strip().lower()[:60],
            item.get("question", "").strip()[:80],
        )
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)

    added_count = max(0, len(merged) - len(existing))
    content = format_exam_file(merged, filename, now.strftime("%Y-%m-%d %H:%M:%S"))
    target.write_text(content, encoding="utf-8")
    return (filename, added_count)


# ------------------------------------------------------------
# 크롤링 유틸리티 (BeautifulSoup 우선, 표준 html.parser 폴백)
# ------------------------------------------------------------
def http_fetch_text(url: str, timeout: int = 8) -> Tuple[str, str]:
    """URL HTML을 UTF-8/자동 디코딩으로 가져오기. (final_url, html_text) 반환."""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    }
    if HAS_REQUESTS:
        resp = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
        resp.raise_for_status()
        ctype = resp.headers.get("Content-Type", "")
        if "html" not in ctype.lower() and "text" not in ctype.lower():
            return (resp.url, "")
        resp.encoding = resp.apparent_encoding or resp.encoding or "utf-8"
        return (resp.url, resp.text)

    req = urllib.request.Request(url, headers=headers)
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        ctype = resp.headers.get("Content-Type", "")
        if "html" not in ctype.lower() and "text" not in ctype.lower():
            return (resp.geturl(), "")
        raw = resp.read(1_500_000)  # 최대 1.5MB
        charset_match = re.search(r"charset=([\w\-]+)", ctype, re.I)
        enc = charset_match.group(1) if charset_match else "utf-8"
        try:
            return (resp.geturl(), raw.decode(enc, errors="replace"))
        except LookupError:
            return (resp.geturl(), raw.decode("utf-8", errors="replace"))


def strip_html_to_text(raw_html: str) -> str:
    """HTML에서 스크립트/스타일을 제거하고 읽기 좋은 본문 텍스트 추출."""
    if HAS_BS4:
        soup = BeautifulSoup(raw_html, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
            tag.decompose()
        text = soup.get_text("\n")
    else:
        cleaned = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw_html, flags=re.S | re.I)
        cleaned = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", cleaned, flags=re.I)
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        text = html_lib.unescape(cleaned)

    lines = []
    for ln in text.splitlines():
        ln = re.sub(r"\s+", " ", ln).strip()
        if ln:
            lines.append(ln)
    return "\n".join(lines)


def unpack_ddg_url(href: str) -> str:
    """DuckDuckGo HTML 검색 결과의 리다이렉트 URL에서 실제 대상 URL 추출."""
    if not href:
        return ""
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlparse(href)
    if "duckduckgo.com" in parsed.netloc and "/l/" in parsed.path:
        qs = urllib.parse.parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return urllib.parse.unquote(qs["uddg"][0])
    return href


def parse_ddg_results(raw_html: str) -> List[Dict[str, str]]:
    """DuckDuckGo HTML 검색 결과 페이지에서 (title, url, snippet) 추출."""
    results: List[Dict[str, str]] = []
    if HAS_BS4:
        soup = BeautifulSoup(raw_html, "html.parser")
        for node in soup.select(".result, .web-result"):
            a_tag = node.select_one("a.result__a, h2 a")
            if not a_tag:
                continue
            title = a_tag.get_text(" ", strip=True)
            url = unpack_ddg_url(a_tag.get("href", ""))
            snip_tag = node.select_one(".result__snippet, .result__body")
            snippet = snip_tag.get_text(" ", strip=True) if snip_tag else ""
            if url.startswith("http") and title:
                results.append({"title": title, "url": url, "snippet": snippet})
        return results

    # 표준 라이브러리 정규식 폴백
    link_matches = re.findall(
        r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        raw_html,
        flags=re.S | re.I,
    )
    snip_matches = re.findall(
        r'<(?:a|div)[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div)>',
        raw_html,
        flags=re.S | re.I,
    )
    for i, (href, raw_title) in enumerate(link_matches):
        url = unpack_ddg_url(html_lib.unescape(href))
        title = html_lib.unescape(re.sub(r"<[^>]+>", " ", raw_title)).strip()
        snippet = ""
        if i < len(snip_matches):
            snippet = html_lib.unescape(re.sub(r"<[^>]+>", " ", snip_matches[i])).strip()
        if url.startswith("http") and title:
            results.append({"title": re.sub(r"\s+", " ", title), "url": url, "snippet": re.sub(r"\s+", " ", snippet)})
    return results


def has_exam_relevance(text: str) -> bool:
    """기출 문제/시험 문항 관련 텍스트인지 판별."""
    lower = text.lower()
    return any(kw.lower() in lower for kw in EXAM_KEYWORDS)


def extract_question_context(page_text: str, word: str, max_chars: int = 850) -> str:
    """웹페이지 본문에서 대상 단어가 포함된 기출/문항 구간을 발췌."""
    lines = page_text.splitlines()
    pattern = re.compile(re.escape(word), re.I)
    best_snippet = ""
    best_score = -1

    for idx, line in enumerate(lines):
        if not pattern.search(line):
            continue
        start = max(0, idx - 2)
        end = min(len(lines), idx + 5)
        chunk = "\n".join(lines[start:end]).strip()
        if len(chunk) < 35:
            continue
        score = sum(1 for kw in EXAM_KEYWORDS if kw.lower() in chunk.lower())
        if re.search(r"[①②③④⑤]|\(1\)|\(2\)|\(A\)", chunk):
            score += 2
        if score > best_score:
            best_score = score
            best_snippet = chunk

    if best_score < 1:
        return ""
    return best_snippet[:max_chars].strip()


def crawl_word_exam(word: str, max_results: int = 3) -> Dict:
    """단일 영어 단어에 대한 공개 기출 문제 검색 및 크롤링."""
    clean_word = re.sub(r"[^A-Za-z\-]", "", word).strip().lower()
    if len(clean_word) < 2:
        return {"word": word, "entries": [], "status": "skipped", "note": "유효하지 않은 단어"}

    entries: List[Dict] = []
    errors: List[str] = []
    date_today = now_kst_or_local().strftime("%Y-%m-%d")

    # 1) 사용자 정의 공개 사이트(CUSTOM_EXAM_SOURCES) 크롤링
    for src in CUSTOM_EXAM_SOURCES:
        url_tpl = src.get("search_url", "")
        if not url_tpl:
            continue
        try:
            search_url = url_tpl.format(word=urllib.parse.quote(clean_word))
            final_url, body = http_fetch_text(search_url, timeout=8)
            if not body:
                continue
            plain = strip_html_to_text(body)
            excerpt = extract_question_context(plain, clean_word)
            if excerpt:
                entries.append({
                    "word": clean_word,
                    "source": src.get("name", urllib.parse.urlparse(final_url).netloc),
                    "url": final_url,
                    "title": f"{clean_word} 기출 검색 결과",
                    "date": date_today,
                    "question": excerpt,
                    "answer": "",
                })
        except Exception as exc:
            errors.append(f"{src.get('name', 'custom')}: {exc}")

    # 2) DuckDuckGo HTML 공개 웹 검색 (API 키 불필요)
    query = f'"{clean_word}" (기출 OR 수능 OR 모의고사 OR 토익 OR 공무원 OR 빈칸) 영어'
    ddg_url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)

    search_results: List[Dict[str, str]] = []
    blocked = False
    try:
        _, ddg_html = http_fetch_text(ddg_url, timeout=8)
        if "anomaly" in ddg_html.lower() or "captcha" in ddg_html.lower():
            blocked = True
        else:
            search_results = parse_ddg_results(ddg_html)
    except Exception as exc:
        errors.append(f"search_error: {exc}")

    # 기출 관련도 필터링 및 상위 페이지 발췌
    seen_urls = {e["url"] for e in entries}
    fetched_pages = 0
    for res in search_results:
        if len(entries) >= max_results:
            break
        url = res["url"]
        if url in seen_urls:
            continue
        lower_url = url.lower().split("?")[0]
        if any(lower_url.endswith(ext) for ext in SKIP_EXTENSIONS):
            continue

        combined = f"{res['title']} {res['snippet']}"
        if not has_exam_relevance(combined):
            continue

        domain = urllib.parse.urlparse(url).netloc.replace("www.", "")
        excerpt = ""
        if fetched_pages < 2:
            fetched_pages += 1
            try:
                _, page_html = http_fetch_text(url, timeout=6)
                if page_html:
                    plain = strip_html_to_text(page_html)
                    excerpt = extract_question_context(plain, clean_word)
            except Exception:
                excerpt = ""

        # 본문 발췌가 없어도 스니펫 자체가 기출 맥락과 단어를 모두 포함하면 저장
        if not excerpt:
            snip = res["snippet"].strip()
            if len(snip) >= 25 and clean_word in combined.lower():
                excerpt = snip

        if excerpt:
            seen_urls.add(url)
            entries.append({
                "word": clean_word,
                "source": domain or "웹 검색",
                "url": url,
                "title": res["title"][:120],
                "date": date_today,
                "question": excerpt,
                "answer": "",
            })

    if entries:
        status = "found"
        note = f"{len(entries)}건 수집"
    elif blocked:
        status = "blocked"
        note = "검색 엔진 봇 확인(CAPTCHA) 감지됨 - 잠시 후 재시도하거나 CUSTOM_EXAM_SOURCES 설정 권장"
    elif errors:
        status = "network_error"
        note = f"네트워크/접속 오류 ({errors[0][:80]})"
    else:
        status = "not_found"
        note = "일치하는 공개 기출 자료 없음 (버튼 비활성화 유지)"

    return {"word": clean_word, "entries": entries, "status": status, "note": note}


# ------------------------------------------------------------
# HTTP 요청 핸들러
# ------------------------------------------------------------
class VocaRequestHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def send_json(self, payload: Dict, status: int = 200):
        data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_json_body(self) -> Dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/health":
            files = list_voca_files()
            return self.send_json({
                "ok": True,
                "voca_dir": str(VOCA_DIR),
                "voca_count": len(files["voca_files"]),
                "exam_count": len(files["exam_files"]),
                "bs4": HAS_BS4,
                "requests": HAS_REQUESTS,
                "custom_sources": len(CUSTOM_EXAM_SOURCES),
            })

        if path == "/api/voca/files":
            return self.send_json({"ok": True, **list_voca_files()})

        if path == "/api/voca/file":
            name = (qs.get("name") or [""])[0]
            target = safe_voca_path(name)
            if not target or not target.exists():
                return self.send_json({"ok": False, "error": "파일을 찾을 수 없습니다."}, status=404)
            content = target.read_text(encoding="utf-8", errors="ignore")
            return self.send_json({"ok": True, "name": target.name, "content": content})

        if path == "/api/voca/all":
            listed = list_voca_files()
            voca_payload = []
            for info in listed["voca_files"]:
                p = VOCA_DIR / info["name"]
                if p.exists():
                    voca_payload.append({
                        **info,
                        "content": p.read_text(encoding="utf-8", errors="ignore"),
                    })
            exam_payload = []
            all_exam_entries: List[Dict] = []
            for info in listed["exam_files"]:
                p = VOCA_DIR / info["name"]
                if p.exists():
                    txt = p.read_text(encoding="utf-8", errors="ignore")
                    parsed_items = parse_exam_blocks(txt, info["name"])
                    all_exam_entries.extend(parsed_items)
                    exam_payload.append({
                        **info,
                        "count": len(parsed_items),
                        "content": txt,
                    })
            return self.send_json({
                "ok": True,
                "voca_files": voca_payload,
                "exam_files": exam_payload,
                "exam_entries": all_exam_entries,
            })

        if path == "/api/exam/all":
            listed = list_voca_files()
            all_entries: List[Dict] = []
            for info in listed["exam_files"]:
                p = VOCA_DIR / info["name"]
                if p.exists():
                    all_entries.extend(parse_exam_blocks(p.read_text(encoding="utf-8", errors="ignore"), info["name"]))
            return self.send_json({"ok": True, "exam_files": listed["exam_files"], "entries": all_entries})

        if path == "/":
            self.path = "/voca.html" if (BASE_DIR / "voca.html").exists() else "/vocavoca_4.html"
        return super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self.read_json_body()
        except Exception as exc:
            return self.send_json({"ok": False, "error": f"잘못된 JSON 요청: {exc}"}, status=400)

        if path == "/api/voca/save":
            now = now_kst_or_local()
            date_str = body.get("date") or now.strftime("%Y-%m-%d")
            created_at = now.strftime("%Y-%m-%d %H:%M:%S")
            filename = next_dated_filename(date_str, prefix="")
            target = VOCA_DIR / filename

            words = body.get("words")
            raw_content = body.get("content")
            if isinstance(words, list) and len(words) > 0:
                content = build_voca_txt(words, filename, created_at)
            elif isinstance(raw_content, str) and raw_content.strip():
                # 클라이언트가 만든 원문을 쓰되 파일명/생성일시 헤더 보장
                header_fixed = raw_content.replace("__FILENAME__", filename).replace("__CREATED_AT__", created_at)
                content = header_fixed if header_fixed.endswith("\n") else header_fixed + "\n"
            else:
                return self.send_json({"ok": False, "error": "저장할 단어가 없습니다."}, status=400)

            target.write_text(content, encoding="utf-8")
            return self.send_json({
                "ok": True,
                "filename": filename,
                "path": f"./voca/{filename}",
                "created_at": created_at,
                "content": content,
            })

        if path == "/api/exam/crawl":
            words_raw = body.get("words") or []
            if isinstance(words_raw, str):
                words_raw = [w.strip() for w in words_raw.split(",") if w.strip()]
            words = list(dict.fromkeys([str(w).strip().lower() for w in words_raw if str(w).strip()]))
            if not words:
                return self.send_json({"ok": False, "error": "검색할 단어가 없습니다."}, status=400)

            # 한 번에 과도한 요청 방지 (최대 25단어씩)
            max_batch = min(25, len(words))
            target_words = words[:max_batch]
            date_str = body.get("date") or now_kst_or_local().strftime("%Y-%m-%d")

            all_found: List[Dict] = []
            report: List[Dict] = []
            for idx, w in enumerate(target_words):
                res = crawl_word_exam(w, max_results=3)
                all_found.extend(res["entries"])
                report.append({
                    "word": res["word"],
                    "found_count": len(res["entries"]),
                    "status": res["status"],
                    "note": res["note"],
                })
                if idx < len(target_words) - 1:
                    time.sleep(0.7)  # 대상 서버 예의 및 차단 방지 딜레이

            saved_filename, added_count = save_exam_entries_for_date(all_found, date_str=date_str)
            return self.send_json({
                "ok": True,
                "requested_count": len(target_words),
                "skipped_count": max(0, len(words) - max_batch),
                "found_total": len(all_found),
                "added_count": added_count,
                "saved_file": f"./voca/{saved_filename}" if saved_filename else "",
                "filename": saved_filename,
                "report": report,
            })

        if path == "/api/exam/save_manual":
            word = str(body.get("word", "")).strip().lower()
            question = str(body.get("question", "")).strip()
            if not word or not question:
                return self.send_json({"ok": False, "error": "단어와 문항 내용은 필수입니다."}, status=400)
            date_str = body.get("date") or now_kst_or_local().strftime("%Y-%m-%d")
            entry = {
                "word": word,
                "source": str(body.get("source", "")).strip() or "사용자 등록",
                "url": str(body.get("url", "")).strip(),
                "title": str(body.get("title", "")).strip() or f"{word} 기출 문항",
                "date": date_str,
                "question": question,
                "answer": str(body.get("answer", "")).strip(),
            }
            filename, added = save_exam_entries_for_date([entry], date_str=date_str)
            return self.send_json({
                "ok": True,
                "filename": filename,
                "path": f"./voca/{filename}",
                "added_count": added,
            })

        return self.send_json({"ok": False, "error": "지원하지 않는 API 경로입니다."}, status=404)

    def log_message(self, fmt: str, *args):
        sys.stdout.write(f"[{now_kst_or_local().strftime('%H:%M:%S')}] {fmt % args}\n")


def main():
    VOCA_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), VocaRequestHandler)
    print("=" * 60)
    print("영어 단어장 서버 (voca_server.py) 시작됨")
    print(f" - 추출단어장: http://{HOST}:{PORT}/vocavoca_4.html")
    print(f" - 종합단어장: http://{HOST}:{PORT}/voca.html")
    print(f" - 저장 폴더 : {VOCA_DIR}")
    print(f" - 파서 모듈 : {'BeautifulSoup4' if HAS_BS4 else '내장 html.parser'}")
    print("종료하려면 Ctrl+C를 누르세요.")
    print("=" * 60)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n서버를 종료합니다.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
'''

with open("voca_server.py", "w", encoding="utf-8") as f:
    f.write(voca_server_code)

import py_compile
py_compile.compile("voca_server.py", doraise=True)
print("voca_server.py syntax OK, size:", len(voca_server_code))


```

```text
Traceback (most recent call last):
  File "<xbox-string>", line 774, in <module>
    py_compile.compile("voca_server.py", doraise=True)
  File "py_compile.py", line 150, in compile
    raise py_exc
  File "voca_server.py", line 236
    lines.append(f"TITLE: {re.sub(r'[\\r\\n]+', ' ', e.get('title', '').strip())}")
                                                                                  ^
SyntaxError: f-string expression part cannot include a backslash

During handling of the above exception, another exception occurred:

py_compile.PyCompileError:   File "voca_server.py", line 236
    lines.append(f"TITLE: {re.sub(r'[\\r\\n]+', ' ', e.get('title', '').strip())}")
                                                                                  ^
SyntaxError: f-string expression part cannot include a backslash



```

```python
import py_compile, tempfile, importlib.util, shutil
from pathlib import Path

with open("voca_server.py", "r", encoding="utf-8") as f:
    src = f.read()

old_line = """        lines.append(f"TITLE: {re.sub(r'[\\\\r\\\\n]+', ' ', e.get('title', '').strip())}")"""
new_line = """        clean_title = re.sub(r"[\\r\\n]+", " ", e.get("title", "").strip())
        lines.append(f"TITLE: {clean_title}")"""
assert old_line in src, "old line not found"
src = src.replace(old_line, new_line, 1)

with open("voca_server.py", "w", encoding="utf-8") as f:
    f.write(src)

py_compile.compile("voca_server.py", doraise=True)

# 단위 테스트 (임시 폴더 사용 후 자동 삭제)
spec = importlib.util.spec_from_file_location("voca_server", "voca_server.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)

tmp = Path(tempfile.mkdtemp())
try:
    mod.VOCA_DIR = tmp
    fn1 = mod.next_dated_filename("2026-12-26")
    assert fn1 == "2026-12-26.txt", fn1
    (tmp / fn1).write_text("x", encoding="utf-8")
    fn2 = mod.next_dated_filename("2026-12-26")
    assert fn2 == "2026-12-26_1.txt", fn2
    (tmp / fn2).write_text("x", encoding="utf-8")
    fn3 = mod.next_dated_filename("2026-12-26")
    assert fn3 == "2026-12-26_2.txt", fn3

    txt = mod.build_voca_txt([
        {
            "word": "resilient",
            "level": 3,
            "phonetic": "/rɪˈzɪl.jənt/",
            "accentText": "rɪ · [ˈzɪl] · jənt",
            "audioUrl": "https://example.com/resilient.mp3",
            "meaning": "회복력이 있는 | 탄력적인",
            "example": "She is resilient.",
            "count": 2,
        }
    ], fn1, "2026-12-26 12:45:00")
    assert "¦" in txt and "# 생성일시: 2026-12-26 12:45:00" in txt and "# 파일명: 2026-12-26.txt" in txt

    efn, added = mod.save_exam_entries_for_date([
        {
            "word": "resilient",
            "source": "테스트 출처",
            "url": "https://example.com/q1",
            "title": "2025 수능 기출 변형\n테스트",
            "date": "2026-12-26",
            "question": "다음 빈칸에 들어갈 말로 가장 적절한 것은? ① resilient ② rigid",
            "answer": "①",
        }
    ], date_str="2026-12-26")
    assert efn == "기출_2026-12-26.txt" and added == 1, (efn, added)
    parsed = mod.parse_exam_blocks((tmp / efn).read_text(encoding="utf-8"), efn)
    assert len(parsed) == 1 and parsed[0]["word"] == "resilient" and parsed[0]["answer"] == "①", parsed

    # 중복 병합 방지 체크
    efn2, added2 = mod.save_exam_entries_for_date([
        {
            "word": "resilient",
            "source": "테스트 출처",
            "url": "https://example.com/q1",
            "title": "2025 수능 기출 변형 테스트",
            "date": "2026-12-26",
            "question": "다음 빈칸에 들어갈 말로 가장 적절한 것은? ① resilient ② rigid",
            "answer": "①",
        }
    ], date_str="2026-12-26")
    assert added2 == 0, added2

    # 경로 트래버설 방지 체크
    assert mod.safe_voca_path("../secret.txt") is None
    assert mod.safe_voca_path("2026-12-26.txt") is not None
    assert mod.safe_voca_path("test.py") is None

    print("ALL TESTS PASSED!")
    print("Sample voca txt:\n" + txt)
    print("Sample exam txt:\n" + (tmp / efn).read_text(encoding="utf-8"))
finally:
    shutil.rmtree(tmp, ignore_errors=True)


```

```text
ALL TESTS PASSED!
Sample voca txt:
# 추출단어장
# 생성일시: 2026-12-26 12:45:00
# 파일명: 2026-12-26.txt
# 단어수: 1
# 형식: 번호. [Lv.난이도] 단어 | 발음기호 | 강세표시 | 오디오URL | 뜻 | 용례 | 빈도
------------------------------------------------------------
1. [Lv.3] resilient | /rɪˈzɪl.jənt/ | rɪ · [ˈzɪl] · jənt | https://example.com/resilient.mp3 | 회복력이 있는 ¦ 탄력적인 | She is resilient. | 2

Sample exam txt:
# 기출문제 아카이브
# 수집일시: 2026-12-26 03:45:33
# 파일명: 기출_2026-12-26.txt
# 문항수: 1
# 형식: WORD / SOURCE / URL / TITLE / DATE / QUESTION / ANSWER (구분자: ===)

===
WORD: resilient
SOURCE: 테스트 출처
URL: https://example.com/q1
TITLE: 2025 수능 기출 변형 테스트
DATE: 2026-12-26
QUESTION: 다음 빈칸에 들어갈 말로 가장 적절한 것은? ① resilient ② rigid
ANSWER: ①
===



```

```python
vocavoca_4_html = r'''<!DOCTYPE html>
<html lang="ko" class="dark">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <title>반응형 OCR 추출단어장 생성기 (사점·곡면 자동 보정)</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <script src="https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js"></script>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&family=Noto+Sans+KR:wght@400;500;600;700&display=swap" rel="stylesheet" />
  <script>
    tailwind.config = {
      darkMode: 'class',
      theme: {
        extend: {
          fontFamily: {
            sans: ['"Noto Sans KR"', 'Inter', 'system-ui', 'sans-serif'],
            mono: ['"JetBrains Mono"', 'monospace'],
          }
        }
      }
    };
  </script>
  <style>
    * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
    html, body {
      margin: 0;
      padding: 0;
      background-color: #090d16;
      color: #f1f5f9;
      font-family: 'Noto Sans KR', 'Inter', system-ui, sans-serif;
      min-height: 100dvh;
    }
    .drop-active {
      border-color: #38bdf8 !important;
      background-color: rgba(56, 189, 248, 0.08) !important;
    }
    .cam-guide {
      background-image:
        linear-gradient(to right, rgba(56, 189, 248, 0.22) 1px, transparent 1px),
        linear-gradient(to bottom, rgba(56, 189, 248, 0.22) 1px, transparent 1px);
      background-size: 33.33% 33.33%;
    }
    .no-scrollbar {
      scrollbar-width: none;
      -ms-overflow-style: none;
      -webkit-overflow-scrolling: touch;
    }
    .no-scrollbar::-webkit-scrollbar { display: none; }
    .table-scroll {
      -webkit-overflow-scrolling: touch;
      scrollbar-color: #334155 #0f172a;
      scrollbar-width: thin;
    }
    .table-scroll::-webkit-scrollbar { height: 8px; width: 8px; }
    .table-scroll::-webkit-scrollbar-track { background: #0f172a; }
    .table-scroll::-webkit-scrollbar-thumb { background: #334155; border-radius: 999px; }
    .safe-bottom { padding-bottom: max(1rem, env(safe-area-inset-bottom)); }
  </style>
</head>
<body class="min-h-[100dvh] flex flex-col">

  <!-- 상단 고정 헤더 + 3개 탭 바 -->
  <header class="sticky top-0 z-40 bg-slate-900/95 border-b border-slate-800 backdrop-blur-md">
    <div class="max-w-6xl mx-auto px-3 sm:px-4 pt-2.5 pb-2 flex items-center justify-between gap-2">
      <div class="flex items-center gap-2.5 min-w-0">
        <div class="w-8 h-8 sm:w-9 sm:h-9 shrink-0 rounded-xl bg-gradient-to-br from-cyan-500 to-indigo-600 flex items-center justify-center text-white font-bold text-xs sm:text-sm shadow-lg shadow-cyan-500/20">
          EN
        </div>
        <div class="min-w-0">
          <h1 class="text-sm sm:text-base font-bold text-white leading-tight truncate">추출단어장 생성기</h1>
          <p class="text-[10px] sm:text-[11px] text-slate-400 truncate">사점·곡면 자동 보정 → 텍스트 추출 → 발음·뜻·용례 자동 검색</p>
        </div>
      </div>

      <div class="flex items-center gap-1.5 shrink-0">
        <a href="voca.html" class="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg bg-gradient-to-r from-emerald-600 to-teal-600 hover:from-emerald-500 hover:to-teal-500 text-white text-[11px] sm:text-xs font-bold shadow transition" title="종합 단어장 (voca.html)로 이동">
          <svg class="w-3.5 h-3.5 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" d="M8 7V3m8 4V3m-9 8h10M5 21h14a2 2 0 002-2V7a2 2 0 00-2-2H5a2 2 0 00-2 2v12a2 2 0 002 2z" />
          </svg>
          <span class="hidden sm:inline">종합 단어장</span>
          <span class="sm:hidden">voca</span>
        </a>
        <select id="ocrLangSelect" aria-label="OCR 인식 언어" class="px-2 py-1.5 rounded-lg bg-slate-800 border border-slate-700 text-[11px] sm:text-xs text-slate-200 focus:outline-none focus:border-cyan-500">
          <option value="eng+kor" selected>영+한</option>
          <option value="eng">영어만</option>
        </select>
        <span id="statusPill" class="hidden md:inline-flex items-center gap-1 px-2 py-1 rounded-lg bg-slate-800/80 border border-slate-700 text-[10px] font-mono text-slate-300">대기</span>
      </div>
    </div>

    <nav aria-label="화면 전환 탭" class="max-w-6xl mx-auto px-3 sm:px-4 pb-2">
      <div class="grid grid-cols-3 gap-1.5 bg-slate-950/90 p-1 rounded-xl border border-slate-800">
        <button id="tabBtnImage" type="button" data-tab="image" class="tab-btn flex items-center justify-center gap-1 py-2 px-2 rounded-lg text-xs font-bold bg-gradient-to-r from-cyan-600 to-blue-600 text-white shadow transition">
          <span class="truncate">이미지·보정</span>
        </button>
        <button id="tabBtnText" type="button" data-tab="text" class="tab-btn flex items-center justify-center gap-1 py-2 px-2 rounded-lg text-xs font-semibold text-slate-400 hover:text-white hover:bg-slate-800/70 transition">
          <span class="truncate">추출 텍스트</span>
          <span id="tabBadgeText" class="hidden px-1.5 rounded-full bg-slate-800 text-[10px] font-mono text-cyan-300">0</span>
        </button>
        <button id="tabBtnVocab" type="button" data-tab="vocab" class="tab-btn flex items-center justify-center gap-1 py-2 px-2 rounded-lg text-xs font-semibold text-slate-400 hover:text-white hover:bg-slate-800/70 transition">
          <span class="truncate">추출단어장</span>
          <span id="tabBadgeVocab" class="hidden px-1.5 rounded-full bg-slate-800 text-[10px] font-mono text-emerald-300">0</span>
        </button>
      </div>
    </nav>
  </header>

  <!-- 메인 콘텐츠 -->
  <main class="flex-1 max-w-6xl w-full mx-auto px-3 sm:px-4 py-3 sm:py-4 safe-bottom flex flex-col">

    <!-- ===================================== -->
    <!-- 탭 1: 이미지 확보 · 확대/축소 · 사점/곡면 자동 보정 -->
    <!-- ===================================== -->
    <section id="tabPanelImage" class="tab-panel flex flex-col gap-3 flex-1">

      <!-- 이미지 입력 버튼 -->
      <div class="grid grid-cols-3 gap-2">
        <button id="openCameraBtn" type="button" class="flex items-center justify-center gap-1.5 py-2.5 px-2 rounded-xl bg-gradient-to-r from-indigo-600 to-fuchsia-600 hover:from-indigo-500 hover:to-fuchsia-500 active:scale-[0.98] text-white text-xs sm:text-sm font-bold shadow-lg shadow-indigo-600/20 transition">
          <svg class="w-4 h-4 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" d="M3 9a2 2 0 012-2h.93a2 2 0 001.664-.89l.812-1.22A2 2 0 0110.07 4h3.86a2 2 0 011.664.89l.812 1.22A2 2 0 0018.07 7H19a2 2 0 012 2v9a2 2 0 01-2 2H5a2 2 0 01-2-2V9z"/>
            <path stroke-linecap="round" stroke-linejoin="round" d="M15 13a3 3 0 11-6 0 3 3 0 016 0z"/>
          </svg>
          <span class="truncate">카메라 촬영</span>
        </button>

        <button id="openNativeCamBtn" type="button" class="flex items-center justify-center gap-1.5 py-2.5 px-2 rounded-xl bg-slate-800 hover:bg-slate-700 active:scale-[0.98] text-slate-100 border border-slate-700 text-xs sm:text-sm font-semibold transition" title="스마트폰 기본 카메라 앱 실행">
          <svg class="w-4 h-4 shrink-0 text-cyan-400" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" d="M12 18h.01M8 21h8a2 2 0 002-2V5a2 2 0 00-2-2H8a2 2 0 00-2 2v14a2 2 0 002 2z"/>
          </svg>
          <span class="truncate">기본 카메라</span>
        </button>

        <button id="openFileBtn" type="button" class="flex items-center justify-center gap-1.5 py-2.5 px-2 rounded-xl bg-gradient-to-r from-cyan-600 to-blue-600 hover:from-cyan-500 hover:to-blue-500 active:scale-[0.98] text-white text-xs sm:text-sm font-bold shadow-lg shadow-cyan-600/20 transition">
          <svg class="w-4 h-4 shrink-0" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" d="M4 16l4.586-4.586a2 2 0 012.828 0L16 16m-2-2l1.586-1.586a2 2 0 012.828 0L20 14m-6-6h.01M6 20h12a2 2 0 002-2V6a2 2 0 00-2-2H6a2 2 0 00-2 2v12a2 2 0 002 2z"/>
          </svg>
          <span class="truncate">사진 선택</span>
        </button>

        <input id="fileInput" type="file" accept="image/*" class="hidden" />
        <input id="nativeCameraInput" type="file" accept="image/*" capture="environment" class="hidden" />
      </div>

      <!-- 뷰어 상단 툴바: 화면 전환(영역 조정 / 보정 결과) + 확대/축소 -->
      <div class="flex flex-wrap items-center justify-between gap-2 bg-slate-900 border border-slate-800 rounded-xl px-2.5 py-2">
        <div class="inline-flex bg-slate-950 p-0.5 rounded-lg border border-slate-800">
          <button id="viewEditBtn" type="button" disabled class="px-2.5 py-1 rounded-md text-[11px] sm:text-xs font-bold bg-cyan-600 text-white disabled:opacity-40 transition">영역 조정</button>
          <button id="viewResultBtn" type="button" disabled class="px-2.5 py-1 rounded-md text-[11px] sm:text-xs font-semibold text-slate-400 hover:text-white disabled:opacity-40 transition">보정 결과</button>
        </div>

        <div class="flex items-center gap-1">
          <button id="zoomOutBtn" type="button" disabled aria-label="축소" class="w-7 h-7 sm:w-8 sm:h-8 flex items-center justify-center rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-white border border-slate-700 font-bold text-sm transition">−</button>
          <button id="zoomLabelBtn" type="button" disabled title="100% 맞춤" class="min-w-[48px] px-1.5 h-7 sm:h-8 rounded-lg bg-slate-950 border border-slate-800 text-[11px] font-mono text-cyan-300 disabled:opacity-40 transition">100%</button>
          <button id="zoomInBtn" type="button" disabled aria-label="확대" class="w-7 h-7 sm:w-8 sm:h-8 flex items-center justify-center rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-white border border-slate-700 font-bold text-sm transition">+</button>
          <button id="zoomFitBtn" type="button" disabled class="px-2 h-7 sm:h-8 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 border border-slate-700 text-[11px] font-medium transition">맞춤</button>
        </div>
      </div>

      <!-- 인터랙티브 캔버스 뷰어 (확대/축소 + 이동 + 사점/곡면 드래그) -->
      <div id="dropZone" class="relative rounded-2xl border-2 border-dashed border-slate-700 bg-slate-950 overflow-hidden h-[46dvh] min-h-[270px] sm:h-[50dvh] sm:min-h-[340px] flex items-center justify-center transition">
        <div id="uploadPrompt" class="text-center py-8 px-4 cursor-pointer select-none z-10">
          <div class="w-14 h-14 mx-auto mb-3 rounded-2xl bg-slate-800 flex items-center justify-center text-cyan-400">
            <svg class="w-7 h-7" fill="none" stroke="currentColor" stroke-width="1.8" viewBox="0 0 24 24">
              <path stroke-linecap="round" stroke-linejoin="round" d="M4 16l4.586-4.586a2 2 0 012.828 0L16 16m-2-2l1.586-1.586a2 2 0 012.828 0L20 14m-6-6h.01M6 20h12a2 2 0 002-2V6a2 2 0 00-2-2H6a2 2 0 00-2 2v12a2 2 0 002 2z" />
            </svg>
          </div>
          <p class="text-sm sm:text-base font-semibold text-white mb-1">위 버튼으로 촬영하거나 이미지를 올려주세요</p>
          <p class="text-xs text-slate-400">PC: 드래그 앤 드롭 · Ctrl+V 붙여넣기 지원</p>
        </div>

        <canvas id="editorCanvas" class="hidden absolute inset-0 w-full h-full touch-none select-none cursor-grab active:cursor-grabbing"></canvas>

        <!-- 감지 모드 / 크기 배지 -->
        <span id="detectedModeBadge" class="hidden absolute top-2.5 left-2.5 px-2.5 py-1 rounded-lg bg-slate-900/90 border border-cyan-500/40 text-[11px] font-bold text-cyan-200 backdrop-blur pointer-events-none z-10 shadow"></span>
        <span id="imgInfoBadge" class="hidden absolute top-2.5 right-2.5 px-2 py-0.5 rounded-md bg-slate-900/85 border border-slate-700 text-[10px] font-mono text-slate-300 backdrop-blur pointer-events-none z-10"></span>

        <!-- OCR 진행 오버레이 -->
        <div id="ocrOverlay" class="hidden absolute inset-0 rounded-2xl bg-slate-950/85 backdrop-blur-sm flex flex-col items-center justify-center gap-3 z-20 p-4">
          <div class="w-9 h-9 border-2 border-cyan-400 border-t-transparent rounded-full animate-spin"></div>
          <p id="ocrStatusText" class="text-sm font-semibold text-cyan-200 text-center">OCR 엔진 준비 중...</p>
          <div class="w-60 max-w-full h-2.5 rounded-full bg-slate-800 overflow-hidden">
            <div id="ocrProgressBar" class="h-full bg-gradient-to-r from-cyan-500 to-indigo-500 transition-all duration-200" style="width: 0%"></div>
          </div>
          <span id="ocrProgressPct" class="text-xs font-mono text-slate-300">0%</span>
        </div>
      </div>

      <!-- 사점 인식 / 곡면 인식 자동 전환 패널 -->
      <div class="bg-slate-900 border border-slate-800 rounded-2xl p-3.5 sm:p-4 flex flex-col gap-3">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <span id="modeIndicatorDot" class="w-2.5 h-2.5 rounded-full bg-cyan-400"></span>
            <h2 class="text-xs sm:text-sm font-bold text-white">사점 · 곡면 자동 보정</h2>
          </div>

          <div class="flex items-center gap-2">
            <label class="flex items-center gap-1 text-[11px] text-slate-300 cursor-pointer">
              <input id="showGuideChk" type="checkbox" checked class="accent-cyan-500 w-3.5 h-3.5" />
              <span>수평선</span>
            </label>
            <button id="resetGeoBtn" type="button" disabled class="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-300 border border-slate-700 text-[11px] font-medium transition">초기화</button>
          </div>
        </div>

        <div class="grid grid-cols-3 gap-1.5">
          <button id="modeAutoBtn" type="button" disabled class="geo-mode-btn py-2 px-2 rounded-xl text-xs font-bold bg-gradient-to-r from-fuchsia-600 to-indigo-600 text-white border border-fuchsia-400/50 disabled:opacity-40 transition">
            자동 재인식
          </button>
          <button id="modeQuadBtn" type="button" disabled class="geo-mode-btn py-2 px-2 rounded-xl text-xs font-semibold bg-slate-800 text-slate-200 border border-slate-700 hover:bg-slate-700 disabled:opacity-40 transition">
            사점 (4점)
          </button>
          <button id="modeCurveBtn" type="button" disabled class="geo-mode-btn py-2 px-2 rounded-xl text-xs font-semibold bg-slate-800 text-slate-200 border border-slate-700 hover:bg-slate-700 disabled:opacity-40 transition">
            곡면 (8점)
          </button>
        </div>

        <p id="geoHintText" class="text-[11px] text-slate-400 leading-snug">
          이미지를 넣으면 평면·사다리꼴은 <strong class="text-cyan-300">사점 인식</strong>, 휘어진 책·곡면은 <strong class="text-fuchsia-300">곡면 인식</strong>으로 자동 전환됩니다.
        </p>

        <button id="runOcrBtn" type="button" disabled class="w-full py-3.5 px-4 rounded-xl bg-gradient-to-r from-indigo-600 to-cyan-600 hover:from-indigo-500 hover:to-cyan-500 active:scale-[0.99] disabled:from-slate-800 disabled:to-slate-800 disabled:text-slate-500 text-white font-bold text-sm shadow-lg transition">
          보정된 이미지로 글자 추출 (OCR 실행)
        </button>
      </div>
    </section>

    <!-- ===================================== -->
    <!-- 탭 2: 추출된 텍스트 화면 -->
    <!-- ===================================== -->
    <section id="tabPanelText" class="tab-panel hidden flex flex-col gap-3 flex-1">
      <div class="bg-slate-900 border border-slate-800 rounded-2xl p-3.5 sm:p-4 flex flex-col gap-3 flex-1">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 class="text-sm sm:text-base font-bold text-white">추출된 전체 텍스트</h2>
            <p id="rawTextStats" class="text-[11px] text-slate-400 mt-0.5">아직 추출된 텍스트가 없습니다.</p>
          </div>
          <div class="flex flex-wrap items-center gap-1.5">
            <button id="copyRawBtn" type="button" class="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-xs font-medium transition">복사</button>
            <button id="clearRawBtn" type="button" class="px-3 py-1.5 rounded-lg bg-slate-800 hover:bg-rose-900/40 text-slate-300 hover:text-rose-300 border border-slate-700 text-xs font-medium transition">지우기</button>
          </div>
        </div>

        <textarea id="rawTextArea" placeholder="이미지에서 추출된 텍스트가 여기에 표시됩니다. 직접 영문 텍스트를 붙여넣거나 오타를 고친 뒤 아래 버튼으로 추출단어장을 생성할 수 있습니다." class="w-full flex-1 min-h-[300px] sm:min-h-[400px] rounded-xl bg-slate-950 border border-slate-800 p-3.5 text-xs sm:text-sm text-slate-200 font-mono leading-relaxed focus:outline-none focus:border-cyan-500 resize-y"></textarea>

        <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
          <button id="reparseToVocabBtn" type="button" class="py-3 px-4 rounded-xl bg-slate-800 hover:bg-slate-700 text-cyan-300 border border-cyan-500/40 text-xs sm:text-sm font-bold transition">
            이 텍스트로 추출단어장 생성 · 사전 검색
          </button>
          <button id="goToVocabBtn" type="button" class="py-3 px-4 rounded-xl bg-gradient-to-r from-cyan-600 to-emerald-600 hover:from-cyan-500 hover:to-emerald-500 text-white text-xs sm:text-sm font-bold shadow-lg transition">
            추출단어장 탭으로 이동 →
          </button>
        </div>
      </div>
    </section>

    <!-- ===================================== -->
    <!-- 탭 3: 추출단어장 화면 -->
    <!-- ===================================== -->
    <section id="tabPanelVocab" class="tab-panel hidden flex flex-col gap-3 flex-1 min-w-0">

      <div class="bg-slate-900 border border-slate-800 rounded-2xl p-3 sm:p-4 flex flex-col gap-2.5">

        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-1.5 flex-wrap">
            <h2 class="text-sm sm:text-base font-bold text-white">추출단어장</h2>
            <span id="wordCountBadge" class="px-2 py-0.5 rounded-full bg-cyan-500/15 border border-cyan-500/30 text-[11px] font-mono text-cyan-300">0/0</span>
            <span id="removedTypoBadge" class="hidden px-2 py-0.5 rounded-full bg-rose-500/15 border border-rose-500/30 text-[10px] font-mono text-rose-300"></span>
            <span id="saveModeBadge" class="px-2 py-0.5 rounded-full bg-slate-800 border border-slate-700 text-[10px] text-slate-300">저장: 확인 중</span>
          </div>

          <div class="flex flex-wrap items-center gap-1.5">
            <a href="voca.html" class="px-2.5 py-1.5 rounded-lg bg-teal-600/25 hover:bg-teal-600/40 text-teal-200 border border-teal-500/40 text-[11px] sm:text-xs font-bold transition">
              종합 단어장 (voca.html) →
            </a>
            <button id="recheckDictBtn" type="button" class="px-2.5 py-1.5 rounded-lg bg-fuchsia-600/25 hover:bg-fuchsia-600/40 text-fuchsia-200 border border-fuchsia-500/40 text-[11px] sm:text-xs font-semibold transition">
              사전 다시 조회
            </button>
            <button id="copyWordsBtn" type="button" class="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-200 border border-slate-700 text-[11px] sm:text-xs font-medium transition">복사</button>
            <button id="exportTxtBtn" type="button" class="px-2.5 py-1.5 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-[11px] sm:text-xs font-bold shadow transition" title="./voca 폴더에 년도-날짜.txt 로 저장 (동일 날짜 시 일련번호 부여)">./voca TXT 저장</button>
            <button id="exportCsvBtn" type="button" class="px-2.5 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white text-[11px] sm:text-xs font-semibold transition">CSV</button>
          </div>
        </div>

        <div id="dictProgressWrap" class="hidden flex flex-col gap-1.5 bg-slate-950/90 border border-fuchsia-500/30 rounded-xl px-3 py-2">
          <div class="flex items-center gap-2 text-[11px] text-fuchsia-300">
            <div class="w-3.5 h-3.5 border-2 border-fuchsia-400 border-t-transparent rounded-full animate-spin shrink-0"></div>
            <span id="dictProgressText" class="truncate">단어·발음기호·뜻·용례 자동 검색 및 철자 검수 중...</span>
            <span id="dictProgressCount" class="ml-auto font-mono text-slate-300 shrink-0">0/0</span>
          </div>
          <div class="w-full h-1.5 rounded-full bg-slate-800 overflow-hidden">
            <div id="dictProgressBar" class="h-full bg-gradient-to-r from-fuchsia-500 to-cyan-500 transition-all duration-200" style="width: 0%"></div>
          </div>
        </div>

        <!-- 추출단어장 내 통합 검색 (단어, 발음기호, 뜻, 용례) -->
        <div class="relative pt-2 border-t border-slate-800">
          <svg class="w-4 h-4 text-slate-400 absolute left-3 top-[calc(0.5rem+50%-0.5rem)] pointer-events-none" fill="none" stroke="currentColor" stroke-width="2" viewBox="0 0 24 24">
            <path stroke-linecap="round" stroke-linejoin="round" d="M21 21l-4.35-4.35M17 11A6 6 0 115 11a6 6 0 0112 0z" />
          </svg>
          <input id="searchVocabInput" type="search" placeholder="추출단어장 검색 (단어, 발음기호, 뜻, 용례 통합 검색)" class="w-full pl-9 pr-9 py-2 rounded-lg bg-slate-950 border border-slate-700 text-xs sm:text-sm text-white placeholder-slate-500 focus:outline-none focus:border-cyan-500" />
          <button id="clearSearchBtn" type="button" class="hidden absolute right-2 top-[calc(0.5rem+50%-0.6rem)] px-1.5 py-0.5 rounded text-xs text-slate-400 hover:text-white" aria-label="검색어 지우기">✕</button>
        </div>

        <!-- Lv.1~5 한 줄 좌우 슬라이더 -->
        <div id="levelSlider" class="flex flex-nowrap items-center gap-1.5 overflow-x-auto no-scrollbar pt-2 border-t border-slate-800 select-none cursor-grab active:cursor-grabbing touch-pan-x snap-x">
          <button type="button" data-lv="all" class="lv-filter-btn shrink-0 whitespace-nowrap snap-start px-3.5 py-1.5 rounded-lg text-xs font-semibold bg-cyan-600 text-white border border-cyan-400/60 transition">전체</button>
          <button type="button" data-lv="1" class="lv-filter-btn shrink-0 whitespace-nowrap snap-start px-3.5 py-1.5 rounded-lg text-xs font-medium bg-slate-800/80 text-emerald-300 border border-emerald-500/30 hover:bg-slate-700 transition">Lv.1 기초</button>
          <button type="button" data-lv="2" class="lv-filter-btn shrink-0 whitespace-nowrap snap-start px-3.5 py-1.5 rounded-lg text-xs font-medium bg-slate-800/80 text-sky-300 border border-sky-500/30 hover:bg-slate-700 transition">Lv.2 초급</button>
          <button type="button" data-lv="3" class="lv-filter-btn shrink-0 whitespace-nowrap snap-start px-3.5 py-1.5 rounded-lg text-xs font-medium bg-slate-800/80 text-amber-300 border border-amber-500/30 hover:bg-slate-700 transition">Lv.3 중급</button>
          <button type="button" data-lv="4" class="lv-filter-btn shrink-0 whitespace-nowrap snap-start px-3.5 py-1.5 rounded-lg text-xs font-medium bg-slate-800/80 text-orange-300 border border-orange-500/30 hover:bg-slate-700 transition">Lv.4 고급</button>
          <button type="button" data-lv="5" class="lv-filter-btn shrink-0 whitespace-nowrap snap-start px-3.5 py-1.5 rounded-lg text-xs font-medium bg-slate-800/80 text-rose-300 border border-rose-500/30 hover:bg-slate-700 transition">Lv.5 최상</button>
        </div>

        <div class="flex flex-wrap items-center gap-x-3 gap-y-2 text-[11px] sm:text-xs text-slate-300 pt-2 border-t border-slate-800">
          <label class="flex items-center gap-1">
            <span class="text-slate-400">최소</span>
            <select id="minLenSelect" class="px-1.5 py-1 rounded bg-slate-950 border border-slate-700 text-white font-mono">
              <option value="2" selected>2자</option>
              <option value="3">3자</option>
              <option value="4">4자</option>
            </select>
          </label>

          <label class="flex items-center gap-1.5 cursor-pointer">
            <input id="excludeFuncWordsChk" type="checkbox" checked class="accent-cyan-500 w-3.5 h-3.5" />
            <span>조사·전치사·관사 제외</span>
          </label>

          <label class="flex items-center gap-1.5 cursor-pointer">
            <input id="removeTyposChk" type="checkbox" checked class="accent-rose-500 w-3.5 h-3.5" />
            <span>오타·철자오류 제거</span>
          </label>

          <label class="flex items-center gap-1.5 cursor-pointer">
            <input id="lowercaseChk" type="checkbox" checked class="accent-cyan-500 w-3.5 h-3.5" />
            <span>소문자</span>
          </label>

          <label class="flex items-center gap-1 ml-auto">
            <select id="sortSelect" aria-label="정렬 기준" class="px-2 py-1 rounded bg-slate-950 border border-slate-700 text-white">
              <option value="levelDesc" selected>난이도 높은순</option>
              <option value="levelAsc">난이도 낮은순</option>
              <option value="alpha">알파벳순</option>
              <option value="freq">빈도순</option>
              <option value="order">등장순</option>
            </select>
          </label>
        </div>

        <form id="addWordForm" class="flex items-center gap-2 pt-2 border-t border-slate-800">
          <input id="newWordInput" type="text" inputmode="latin" autocomplete="off" autocapitalize="none" placeholder="영어 단어 추가 (단어·발음기호·뜻·용례 자동 검색)" class="flex-1 min-w-0 px-3 py-2 rounded-lg bg-slate-950 border border-slate-700 text-xs sm:text-sm text-white focus:outline-none focus:border-cyan-500" />
          <button type="submit" class="shrink-0 px-3.5 py-2 rounded-lg bg-cyan-600 hover:bg-cyan-500 text-white text-xs sm:text-sm font-semibold transition">추가</button>
        </form>
      </div>

      <!-- 추출단어장 테이블 (단어 · 발음기호/강세 · 난이도 · 빈도 · 뜻 · 용례 · 삭제) -->
      <div class="bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden flex-1 flex flex-col min-h-[380px]">
        <div id="vocabScrollWrap" class="table-scroll overflow-x-auto overflow-y-auto flex-1 max-h-[65dvh] touch-pan-x touch-pan-y">
          <table class="min-w-full w-max text-left border-collapse text-xs sm:text-sm">
            <thead class="sticky top-0 bg-slate-950 text-slate-400 border-b border-slate-800 z-20">
              <tr>
                <th class="sticky left-0 z-30 bg-slate-950 py-2.5 px-3 border-r border-slate-800/80 whitespace-nowrap">영어 단어</th>
                <th class="py-2.5 px-3 whitespace-nowrap">발음기호 · 액센트</th>
                <th class="py-2.5 px-2 text-center whitespace-nowrap">난이도</th>
                <th class="py-2.5 px-2 text-center whitespace-nowrap">빈도</th>
                <th class="py-2.5 px-3.5 whitespace-nowrap">뜻 (사전 자동 검색)</th>
                <th class="py-2.5 px-3.5 whitespace-nowrap">용례</th>
                <th class="py-2.5 px-2.5 text-center whitespace-nowrap">삭제</th>
              </tr>
            </thead>
            <tbody id="vocabTableBody" class="divide-y divide-slate-800/70">
              <tr>
                <td colspan="7" class="py-16 px-4 text-center text-slate-500 whitespace-normal">
                  이미지·보정 탭에서 촬영 또는 업로드 후 OCR을 실행하면<br />
                  오타가 제거되고 <strong>단어 · 발음기호 · 뜻 · 용례</strong>가 자동 채워진 추출단어장이 표시됩니다.
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>
  </main>

  <!-- 실시간 카메라 촬영 모달 -->
  <div id="cameraModal" class="hidden fixed inset-0 z-50 bg-black/95 flex flex-col justify-between">
    <div class="flex items-center justify-between px-4 py-3 bg-black/70 border-b border-white/10">
      <span class="text-sm font-bold text-white">카메라 촬영</span>
      <div class="flex items-center gap-2">
        <button id="switchCameraBtn" type="button" class="px-3 py-1.5 rounded-lg bg-white/15 hover:bg-white/25 text-white text-xs font-semibold transition">전·후면 전환</button>
        <button id="closeCameraBtn" type="button" class="px-3 py-1.5 rounded-lg bg-rose-600/80 hover:bg-rose-500 text-white text-xs font-semibold transition">닫기</button>
      </div>
    </div>

    <div class="relative flex-1 flex items-center justify-center overflow-hidden bg-black">
      <video id="cameraVideo" playsinline autoplay muted class="w-full h-full object-contain"></video>
      <div class="pointer-events-none absolute inset-6 border border-cyan-400/50 rounded-xl cam-guide"></div>
    </div>

    <div class="py-5 px-4 bg-black/80 border-t border-white/10 flex flex-col items-center gap-2 safe-bottom">
      <button id="capturePhotoBtn" type="button" aria-label="사진 찍기" class="w-16 h-16 rounded-full bg-white border-4 border-cyan-400 shadow-lg active:scale-90 transition flex items-center justify-center">
        <span class="w-12 h-12 rounded-full bg-slate-100 border border-slate-300"></span>
      </button>
      <span class="text-[11px] text-slate-300">문서 모서리나 곡면이 화면 안에 들어오게 촬영하세요</span>
    </div>
  </div>

  <!-- 토스트 알림 -->
  <div id="toast" class="fixed bottom-5 left-1/2 -translate-x-1/2 max-w-[90vw] px-4 py-2.5 rounded-xl bg-slate-800/95 border border-slate-700 text-xs font-medium text-white shadow-2xl opacity-0 pointer-events-none transition-all duration-300 z-[60] text-center"></div>

  <script>
    const FUNCTION_WORDS = new Set([
      'a','an','the',
      'in','on','at','to','for','with','by','from','of','about','as','into','like','through',
      'after','over','between','out','against','during','without','before','under','around',
      'among','upon','above','below','across','behind','beyond','near','off','onto','per',
      'since','toward','towards','until','within','via','beside','besides','despite','except',
      'and','but','or','nor','so','yet','if','because','although','though','while','whereas',
      'unless','whether','than','that','when','where','why','how',
      'i','me','my','mine','you','your','yours','he','him','his','she','her','hers',
      'it','its','we','us','our','ours','they','them','their','theirs',
      'this','that','these','those','who','whom','whose','which','what',
      'am','is','are','was','were','be','been','being',
      'do','does','did','have','has','had','will','would','shall','should','can','could','may','might','must',
      'not','no','yes','there','here','all','any','some','each','every','both','either','neither','much','many','more','most','other','such'
    ]);

    const LEVEL1_WORDS = new Set([
      'time','year','people','way','day','man','thing','woman','life','child','world','school',
      'state','family','student','group','country','problem','hand','part','place','case','week',
      'company','system','program','question','work','number','night','point','home','water','room',
      'mother','area','money','story','fact','month','lot','right','study','book','eye','job',
      'word','business','issue','side','kind','head','house','service','friend','father','power',
      'hour','game','line','end','member','law','car','city','name','team','minute','idea','body',
      'back','parent','face','level','office','door','health','person','art','war','history','party',
      'good','new','first','last','long','great','little','own','old','big','high','small','large',
      'next','early','young','few','public','bad','same','able','make','get','go','know','take',
      'see','come','think','look','want','give','use','find','tell','ask','seem','feel','try',
      'leave','call','keep','let','begin','help','talk','turn','start','show','hear','play','run',
      'move','live','hold','bring','write','sit','stand','lose','pay','meet','read','learn','change'
    ]);

    const VALID_TWO_LETTER = new Set([
      'am','an','as','at','be','by','do','go','he','hi','if','in','is','it','me','my',
      'no','of','oh','ok','on','or','ox','so','to','up','us','we'
    ]);

    const POS_KO = {
      noun: '명', verb: '동', adjective: '형', adverb: '부',
      pronoun: '대', preposition: '전', conjunction: '접', interjection: '감'
    };

    const ACADEMIC_SUFFIXES = /(tion|sion|ment|ness|ity|ance|ence|logy|graphy|ism|ist|eous|ious|able|ible|ative|itive|ical|ular|ize|ise|ify)$/;
    const LEVEL_BADGE_CLS = {
      1: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
      2: 'bg-sky-500/20 text-sky-300 border-sky-500/40',
      3: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
      4: 'bg-orange-500/20 text-orange-300 border-orange-500/40',
      5: 'bg-rose-500/20 text-rose-300 border-rose-500/40'
    };

    const MAX_CANVAS_SIDE = 1900;
    const MIN_ZOOM = 0.5;
    const MAX_ZOOM = 4.0;
    const API_BASE = location.protocol === 'file:' ? 'http://127.0.0.1:8000' : '';

    // 전역 상태
    let sourceImage = null;
    let sourceCanvas = document.createElement('canvas');
    let sourceImageData = null;
    let rectifiedCanvas = document.createElement('canvas');
    let rectifiedDirty = true;

    let geoMode = 'quad';
    let autoDetectedMode = 'quad';
    let autoDetectReason = '';
    let viewMode = 'edit';
    let quadPts = [
      { x: 0.05, y: 0.05 }, { x: 0.95, y: 0.05 },
      { x: 0.95, y: 0.95 }, { x: 0.05, y: 0.95 }
    ];
    let curvePts = {
      top: [
        { x: 0.05, y: 0.08 }, { x: 0.35, y: 0.04 },
        { x: 0.65, y: 0.04 }, { x: 0.95, y: 0.08 }
      ],
      bot: [
        { x: 0.05, y: 0.92 }, { x: 0.35, y: 0.96 },
        { x: 0.65, y: 0.96 }, { x: 0.95, y: 0.92 }
      ]
    };

    let zoom = 1.0;
    let panX = 0;
    let panY = 0;

    const activePointers = new Map();
    let dragHandle = null;
    let panStart = null;
    let pinchStart = null;

    let vocabList = [];
    let selectedLevels = new Set([1, 2, 3, 4, 5]);
    let removedAutoCount = 0;
    let ocrLowConfSet = new Set();
    let lookupRunId = 0;
    let cameraStream = null;
    let currentFacingMode = 'environment';
    let serverAvailable = false;
    let savedVocaDirHandle = null;
    let currentAudio = null;
    const dictCache = new Map();

    const els = {
      tabBtnImage: document.getElementById('tabBtnImage'),
      tabBtnText: document.getElementById('tabBtnText'),
      tabBtnVocab: document.getElementById('tabBtnVocab'),
      tabPanelImage: document.getElementById('tabPanelImage'),
      tabPanelText: document.getElementById('tabPanelText'),
      tabPanelVocab: document.getElementById('tabPanelVocab'),
      tabBadgeText: document.getElementById('tabBadgeText'),
      tabBadgeVocab: document.getElementById('tabBadgeVocab'),
      statusPill: document.getElementById('statusPill'),
      saveModeBadge: document.getElementById('saveModeBadge'),
      ocrLangSelect: document.getElementById('ocrLangSelect'),
      fileInput: document.getElementById('fileInput'),
      nativeCameraInput: document.getElementById('nativeCameraInput'),
      openCameraBtn: document.getElementById('openCameraBtn'),
      openNativeCamBtn: document.getElementById('openNativeCamBtn'),
      openFileBtn: document.getElementById('openFileBtn'),
      viewEditBtn: document.getElementById('viewEditBtn'),
      viewResultBtn: document.getElementById('viewResultBtn'),
      zoomOutBtn: document.getElementById('zoomOutBtn'),
      zoomLabelBtn: document.getElementById('zoomLabelBtn'),
      zoomInBtn: document.getElementById('zoomInBtn'),
      zoomFitBtn: document.getElementById('zoomFitBtn'),
      dropZone: document.getElementById('dropZone'),
      uploadPrompt: document.getElementById('uploadPrompt'),
      editorCanvas: document.getElementById('editorCanvas'),
      detectedModeBadge: document.getElementById('detectedModeBadge'),
      imgInfoBadge: document.getElementById('imgInfoBadge'),
      ocrOverlay: document.getElementById('ocrOverlay'),
      ocrStatusText: document.getElementById('ocrStatusText'),
      ocrProgressBar: document.getElementById('ocrProgressBar'),
      ocrProgressPct: document.getElementById('ocrProgressPct'),
      modeIndicatorDot: document.getElementById('modeIndicatorDot'),
      showGuideChk: document.getElementById('showGuideChk'),
      resetGeoBtn: document.getElementById('resetGeoBtn'),
      modeAutoBtn: document.getElementById('modeAutoBtn'),
      modeQuadBtn: document.getElementById('modeQuadBtn'),
      modeCurveBtn: document.getElementById('modeCurveBtn'),
      geoHintText: document.getElementById('geoHintText'),
      runOcrBtn: document.getElementById('runOcrBtn'),
      cameraModal: document.getElementById('cameraModal'),
      cameraVideo: document.getElementById('cameraVideo'),
      switchCameraBtn: document.getElementById('switchCameraBtn'),
      closeCameraBtn: document.getElementById('closeCameraBtn'),
      capturePhotoBtn: document.getElementById('capturePhotoBtn'),
      rawTextStats: document.getElementById('rawTextStats'),
      copyRawBtn: document.getElementById('copyRawBtn'),
      clearRawBtn: document.getElementById('clearRawBtn'),
      reparseToVocabBtn: document.getElementById('reparseToVocabBtn'),
      goToVocabBtn: document.getElementById('goToVocabBtn'),
      rawTextArea: document.getElementById('rawTextArea'),
      wordCountBadge: document.getElementById('wordCountBadge'),
      removedTypoBadge: document.getElementById('removedTypoBadge'),
      recheckDictBtn: document.getElementById('recheckDictBtn'),
      copyWordsBtn: document.getElementById('copyWordsBtn'),
      exportTxtBtn: document.getElementById('exportTxtBtn'),
      exportCsvBtn: document.getElementById('exportCsvBtn'),
      dictProgressWrap: document.getElementById('dictProgressWrap'),
      dictProgressText: document.getElementById('dictProgressText'),
      dictProgressBar: document.getElementById('dictProgressBar'),
      dictProgressCount: document.getElementById('dictProgressCount'),
      searchVocabInput: document.getElementById('searchVocabInput'),
      clearSearchBtn: document.getElementById('clearSearchBtn'),
      levelSlider: document.getElementById('levelSlider'),
      minLenSelect: document.getElementById('minLenSelect'),
      excludeFuncWordsChk: document.getElementById('excludeFuncWordsChk'),
      removeTyposChk: document.getElementById('removeTyposChk'),
      lowercaseChk: document.getElementById('lowercaseChk'),
      sortSelect: document.getElementById('sortSelect'),
      addWordForm: document.getElementById('addWordForm'),
      newWordInput: document.getElementById('newWordInput'),
      vocabTableBody: document.getElementById('vocabTableBody'),
      toast: document.getElementById('toast')
    };

    let toastTimer = null;
    function showToast(msg) {
      els.toast.textContent = msg;
      els.toast.classList.remove('opacity-0');
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => els.toast.classList.add('opacity-0'), 3200);
    }

    function setStatus(text) { els.statusPill.textContent = text; }
    function clamp(v, min, max) { return Math.max(min, Math.min(max, v)); }

    async function checkServerHealth() {
      try {
        const res = await fetch(`${API_BASE}/api/health`, { method: 'GET' });
        if (res.ok) {
          serverAvailable = true;
          els.saveModeBadge.textContent = '저장: ./voca 서버 자동저장';
          els.saveModeBadge.className = 'px-2 py-0.5 rounded-full bg-emerald-500/15 border border-emerald-500/40 text-[10px] text-emerald-300';
          return;
        }
      } catch {}
      serverAvailable = false;
      const hasFs = typeof window.showDirectoryPicker === 'function';
      els.saveModeBadge.textContent = hasFs ? '저장: 폴더 선택/다운로드' : '저장: 다운로드 (./voca 이동)';
      els.saveModeBadge.className = 'px-2 py-0.5 rounded-full bg-amber-500/15 border border-amber-500/30 text-[10px] text-amber-300';
    }
    checkServerHealth();

    /* ============================
       1. 탭 전환 관리
    ============================ */
    function switchTab(tab) {
      const map = {
        image: [els.tabBtnImage, els.tabPanelImage],
        text: [els.tabBtnText, els.tabPanelText],
        vocab: [els.tabBtnVocab, els.tabPanelVocab]
      };
      Object.entries(map).forEach(([key, [btn, panel]]) => {
        const active = key === tab;
        panel.classList.toggle('hidden', !active);
        btn.className = active
          ? 'tab-btn flex items-center justify-center gap-1 py-2 px-2 rounded-lg text-xs font-bold bg-gradient-to-r from-cyan-600 to-blue-600 text-white shadow transition'
          : 'tab-btn flex items-center justify-center gap-1 py-2 px-2 rounded-lg text-xs font-semibold text-slate-400 hover:text-white hover:bg-slate-800/70 transition';
      });
      if (tab === 'image' && sourceImage) {
        requestAnimationFrame(() => { resizeEditorCanvas(); renderEditor(); });
      }
      window.scrollTo({ top: 0, behavior: 'instant' });
    }

    [els.tabBtnImage, els.tabBtnText, els.tabBtnVocab].forEach(btn => {
      btn.addEventListener('click', () => switchTab(btn.dataset.tab));
    });
    els.goToVocabBtn.addEventListener('click', () => switchTab('vocab'));

    function updateTabBadges() {
      const textLen = els.rawTextArea.value.trim().length;
      if (textLen > 0) {
        const lines = els.rawTextArea.value.trim().split(/\r?\n/).filter(Boolean).length;
        els.tabBadgeText.textContent = lines;
        els.tabBadgeText.classList.remove('hidden');
        els.rawTextStats.textContent = `${textLen.toLocaleString()}자 · ${lines}줄 추출됨`;
      } else {
        els.tabBadgeText.classList.add('hidden');
        els.rawTextStats.textContent = '아직 추출된 텍스트가 없습니다.';
      }
      if (vocabList.length > 0) {
        els.tabBadgeVocab.textContent = vocabList.length;
        els.tabBadgeVocab.classList.remove('hidden');
      } else {
        els.tabBadgeVocab.classList.add('hidden');
      }
    }

    /* ============================
       2. 이미지 로드 & 카메라 촬영
    ============================ */
    function setControlsEnabled(enabled) {
      [
        els.viewEditBtn, els.viewResultBtn,
        els.zoomOutBtn, els.zoomLabelBtn, els.zoomInBtn, els.zoomFitBtn,
        els.resetGeoBtn, els.modeAutoBtn, els.modeQuadBtn, els.modeCurveBtn,
        els.runOcrBtn
      ].forEach(el => { el.disabled = !enabled; });
    }

    function loadImageElement(img) {
      sourceImage = img;
      const origW = img.naturalWidth || img.width;
      const origH = img.naturalHeight || img.height;
      const scale = Math.min(1, MAX_CANVAS_SIDE / Math.max(origW, origH));
      const sw = Math.max(64, Math.round(origW * scale));
      const sh = Math.max(64, Math.round(origH * scale));

      sourceCanvas.width = sw;
      sourceCanvas.height = sh;
      const sCtx = sourceCanvas.getContext('2d', { willReadFrequently: true });
      sCtx.fillStyle = '#ffffff';
      sCtx.fillRect(0, 0, sw, sh);
      sCtx.drawImage(img, 0, 0, sw, sh);
      sourceImageData = sCtx.getImageData(0, 0, sw, sh);

      els.uploadPrompt.classList.add('hidden');
      els.editorCanvas.classList.remove('hidden');
      els.dropZone.classList.remove('border-dashed');
      els.dropZone.classList.add('border-solid', 'border-slate-800');
      setControlsEnabled(true);
      switchTab('image');
      resizeEditorCanvas();
      resetZoom();

      runAutoDetectAndSwitch();
    }

    function loadImageFile(file) {
      if (!file || !file.type.startsWith('image/')) {
        return showToast('이미지 파일만 불러올 수 있습니다.');
      }
      const reader = new FileReader();
      reader.onload = (e) => {
        const img = new Image();
        img.onload = () => loadImageElement(img);
        img.onerror = () => showToast('이미지를 읽을 수 없습니다.');
        img.src = e.target.result;
      };
      reader.readAsDataURL(file);
    }

    els.openFileBtn.addEventListener('click', () => els.fileInput.click());
    els.openNativeCamBtn.addEventListener('click', () => els.nativeCameraInput.click());
    els.fileInput.addEventListener('change', (e) => {
      if (e.target.files[0]) loadImageFile(e.target.files[0]);
      e.target.value = '';
    });
    els.nativeCameraInput.addEventListener('change', (e) => {
      if (e.target.files[0]) loadImageFile(e.target.files[0]);
      e.target.value = '';
    });

    ['dragover', 'drop'].forEach(evt => window.addEventListener(evt, (e) => e.preventDefault()));
    els.dropZone.addEventListener('click', (e) => {
      if (!sourceImage && e.target.closest('#uploadPrompt')) els.fileInput.click();
    });
    ['dragenter', 'dragover'].forEach(evt => {
      els.dropZone.addEventListener(evt, (e) => { e.preventDefault(); els.dropZone.classList.add('drop-active'); });
    });
    ['dragleave', 'drop'].forEach(evt => {
      els.dropZone.addEventListener(evt, (e) => { e.preventDefault(); els.dropZone.classList.remove('drop-active'); });
    });
    els.dropZone.addEventListener('drop', (e) => {
      const file = e.dataTransfer?.files?.[0];
      if (file) loadImageFile(file);
    });
    window.addEventListener('paste', (e) => {
      const items = e.clipboardData?.items;
      if (!items) return;
      for (const item of items) {
        if (item.type.startsWith('image/')) {
          const file = item.getAsFile();
          if (file) loadImageFile(file);
          break;
        }
      }
    });

    function stopCameraStream() {
      if (cameraStream) {
        cameraStream.getTracks().forEach(t => t.stop());
        cameraStream = null;
      }
      els.cameraVideo.srcObject = null;
    }

    async function startCamera(facingMode) {
      stopCameraStream();
      try {
        cameraStream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: { ideal: facingMode }, width: { ideal: 1920 }, height: { ideal: 1080 } },
          audio: false
        });
        els.cameraVideo.srcObject = cameraStream;
        await els.cameraVideo.play();
      } catch (err) {
        console.error(err);
        closeCameraModal();
        showToast('실시간 카메라를 열 수 없어 기본 카메라 앱으로 전환합니다.');
        els.nativeCameraInput.click();
      }
    }

    function openCameraModal() {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        showToast('현재 환경에서는 기본 카메라 앱으로 촬영합니다.');
        els.nativeCameraInput.click();
        return;
      }
      els.cameraModal.classList.remove('hidden');
      startCamera(currentFacingMode);
    }

    function closeCameraModal() {
      stopCameraStream();
      els.cameraModal.classList.add('hidden');
    }

    els.openCameraBtn.addEventListener('click', openCameraModal);
    els.closeCameraBtn.addEventListener('click', closeCameraModal);
    els.switchCameraBtn.addEventListener('click', () => {
      currentFacingMode = currentFacingMode === 'environment' ? 'user' : 'environment';
      startCamera(currentFacingMode);
    });
    els.capturePhotoBtn.addEventListener('click', () => {
      const video = els.cameraVideo;
      if (!video.videoWidth || !video.videoHeight) return showToast('카메라 화면이 아직 준비되지 않았습니다.');
      const cap = document.createElement('canvas');
      cap.width = video.videoWidth;
      cap.height = video.videoHeight;
      cap.getContext('2d').drawImage(video, 0, 0, cap.width, cap.height);
      const dataUrl = cap.toDataURL('image/jpeg', 0.95);
      closeCameraModal();
      const img = new Image();
      img.onload = () => loadImageElement(img);
      img.src = dataUrl;
    });

    /* ============================
       3. 수학 유틸
    ============================ */
    function solveLinearSystem(A, b) {
      const n = b.length;
      const M = A.map((row, i) => [...row, b[i]]);
      for (let col = 0; col < n; col++) {
        let maxRow = col;
        for (let r = col + 1; r < n; r++) {
          if (Math.abs(M[r][col]) > Math.abs(M[maxRow][col])) maxRow = r;
        }
        if (Math.abs(M[maxRow][col]) < 1e-12) return null;
        [M[col], M[maxRow]] = [M[maxRow], M[col]];
        const piv = M[col][col];
        for (let c = col; c <= n; c++) M[col][c] /= piv;
        for (let r = 0; r < n; r++) {
          if (r === col) continue;
          const factor = M[r][col];
          for (let c = col; c <= n; c++) M[r][c] -= factor * M[col][c];
        }
      }
      return M.map(row => row[n]);
    }

    function fitLine(pts, swapXY = false) {
      if (pts.length < 2) return null;
      const runOLS = (arr) => {
        let sx = 0, sy = 0, sxx = 0, sxy = 0;
        for (const p of arr) {
          const x = swapXY ? p.y : p.x;
          const y = swapXY ? p.x : p.y;
          sx += x; sy += y; sxx += x * x; sxy += x * y;
        }
        const n = arr.length;
        const denom = n * sxx - sx * sx;
        if (Math.abs(denom) < 1e-9) return null;
        const m = (n * sxy - sx * sy) / denom;
        const c = (sy - m * sx) / n;
        return { m, c };
      };
      let model = runOLS(pts);
      if (!model) return null;
      if (pts.length >= 6) {
        const res = pts.map(p => {
          const x = swapXY ? p.y : p.x;
          const y = swapXY ? p.x : p.y;
          return { p, err: Math.abs(y - (model.m * x + model.c)) };
        }).sort((a, b) => a.err - b.err);
        const keep = res.slice(0, Math.max(4, Math.floor(res.length * 0.72))).map(r => r.p);
        model = runOLS(keep) || model;
      }
      return { ...model, swapXY };
    }

    function intersectLines(L1, L2) {
      if (!L1 || !L2) return null;
      const denom = 1 - L1.m * L2.m;
      if (Math.abs(denom) < 1e-6) return null;
      const y = (L1.m * L2.c + L1.c) / denom;
      const x = L2.m * y + L2.c;
      if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
      return { x, y };
    }

    function fitQuadratic(pts) {
      if (pts.length < 4) return null;
      let s0 = pts.length, s1 = 0, s2 = 0, s3 = 0, s4 = 0, sy = 0, sxy = 0, sx2y = 0;
      for (const p of pts) {
        const x = p.x, x2 = x * x, y = p.y;
        s1 += x; s2 += x2; s3 += x2 * x; s4 += x2 * x2;
        sy += y; sxy += x * y; sx2y += x2 * y;
      }
      const sol = solveLinearSystem(
        [[s4, s3, s2], [s3, s2, s1], [s2, s1, s0]],
        [sx2y, sxy, sy]
      );
      if (!sol) return null;
      return { a: sol[0], b: sol[1], c: sol[2] };
    }

    function median(arr) {
      if (!arr.length) return 0;
      const s = [...arr].sort((a, b) => a - b);
      const m = Math.floor(s.length / 2);
      return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
    }

    function evalCatmullRom4(pts, u) {
      const p0 = pts[0], p1 = pts[1], p2 = pts[2], p3 = pts[3];
      const pm1 = { x: 2 * p0.x - p1.x, y: 2 * p0.y - p1.y };
      const p4 = { x: 2 * p3.x - p2.x, y: 2 * p3.y - p2.y };
      const segs = [
        [pm1, p0, p1, p2],
        [p0, p1, p2, p3],
        [p1, p2, p3, p4]
      ];
      const scaled = clamp(u, 0, 1) * 3;
      const idx = Math.min(2, Math.floor(scaled));
      const t = scaled - idx;
      const t2 = t * t, t3 = t2 * t;
      const [a, b, c, d] = segs[idx];
      return {
        x: 0.5 * ((2 * b.x) + (-a.x + c.x) * t + (2 * a.x - 5 * b.x + 4 * c.x - d.x) * t2 + (-a.x + 3 * b.x - 3 * c.x + d.x) * t3),
        y: 0.5 * ((2 * b.y) + (-a.y + c.y) * t + (2 * a.y - 5 * b.y + 4 * c.y - d.y) * t2 + (-a.y + 3 * b.y - 3 * c.y + d.y) * t3)
      };
    }

    function computeInverseHomography(outW, outH, srcQuadPx) {
      const dst = [
        [0, 0], [outW - 1, 0], [outW - 1, outH - 1], [0, outH - 1]
      ];
      const A = [], b = [];
      for (let i = 0; i < 4; i++) {
        const [xd, yd] = dst[i];
        const { x: xs, y: ys } = srcQuadPx[i];
        A.push([xd, yd, 1, 0, 0, 0, -xd * xs, -yd * xs]);
        b.push(xs);
        A.push([0, 0, 0, xd, yd, 1, -xd * ys, -yd * ys]);
        b.push(ys);
      }
      const h = solveLinearSystem(A, b);
      return h ? [...h, 1] : null;
    }

    /* ============================
       4. 사점(Quad) / 곡면(Curve) 자동 감지 및 자동 전환
    ============================ */
    function detectDocumentQuadAndBow(gray, dw, dh) {
      let bgSum = 0, bgCnt = 0;
      const border = Math.max(2, Math.floor(Math.min(dw, dh) * 0.04));
      for (let y = 0; y < dh; y++) {
        for (let x = 0; x < dw; x++) {
          if (x < border || x >= dw - border || y < border || y >= dh - border) {
            bgSum += gray[y * dw + x];
            bgCnt++;
          }
        }
      }
      let fgSum = 0, fgCnt = 0;
      for (let y = Math.floor(dh * 0.3); y < Math.floor(dh * 0.7); y++) {
        for (let x = Math.floor(dw * 0.3); x < Math.floor(dw * 0.7); x++) {
          fgSum += gray[y * dw + x];
          fgCnt++;
        }
      }
      const bgMean = bgSum / Math.max(1, bgCnt);
      const fgMean = fgSum / Math.max(1, fgCnt);
      if (Math.abs(fgMean - bgMean) < 20 || fgMean <= bgMean) return null;

      const mw = Math.max(32, Math.floor(dw / 2));
      const mh = Math.max(32, Math.floor(dh / 2));
      const thresh = bgMean + (fgMean - bgMean) * 0.45;
      const mask = new Uint8Array(mw * mh);
      for (let y = 0; y < mh; y++) {
        for (let x = 0; x < mw; x++) {
          const sx = Math.min(dw - 1, x * 2);
          const sy = Math.min(dh - 1, y * 2);
          if (gray[sy * dw + sx] >= thresh) mask[y * mw + x] = 1;
        }
      }

      const visited = new Uint8Array(mw * mh);
      const q = new Int32Array(mw * mh);
      let bestArea = 0, bestLabel = -1;
      const labels = new Int32Array(mw * mh);
      let curLabel = 0;

      for (let i = 0; i < mw * mh; i++) {
        if (!mask[i] || visited[i]) continue;
        curLabel++;
        let head = 0, tail = 0;
        q[tail++] = i;
        visited[i] = 1;
        labels[i] = curLabel;
        while (head < tail) {
          const idx = q[head++];
          const cx = idx % mw, cy = (idx - cx) / mw;
          if (cx > 0 && mask[idx - 1] && !visited[idx - 1]) { visited[idx - 1] = 1; labels[idx - 1] = curLabel; q[tail++] = idx - 1; }
          if (cx < mw - 1 && mask[idx + 1] && !visited[idx + 1]) { visited[idx + 1] = 1; labels[idx + 1] = curLabel; q[tail++] = idx + 1; }
          if (cy > 0 && mask[idx - mw] && !visited[idx - mw]) { visited[idx - mw] = 1; labels[idx - mw] = curLabel; q[tail++] = idx - mw; }
          if (cy < mh - 1 && mask[idx + mw] && !visited[idx + mw]) { visited[idx + mw] = 1; labels[idx + mw] = curLabel; q[tail++] = idx + mw; }
        }
        if (tail > bestArea) { bestArea = tail; bestLabel = curLabel; }
      }

      const areaRatio = bestArea / (mw * mh);
      if (bestLabel === -1 || areaRatio < 0.14 || areaRatio > 0.94) return null;

      const edgePts = [];
      let tl = null, tr = null, br = null, bl = null;
      let minSum = Infinity, maxSum = -Infinity, minDiff = Infinity, maxDiff = -Infinity;

      for (let y = 0; y < mh; y++) {
        for (let x = 0; x < mw; x++) {
          const idx = y * mw + x;
          if (labels[idx] !== bestLabel) continue;
          const isBorder = x === 0 || x === mw - 1 || y === 0 || y === mh - 1 ||
            labels[idx - 1] !== bestLabel || labels[idx + 1] !== bestLabel ||
            labels[idx - mw] !== bestLabel || labels[idx + mw] !== bestLabel;
          if (!isBorder) continue;
          const nx = x / (mw - 1), ny = y / (mh - 1);
          edgePts.push({ x: nx, y: ny });
          const sum = nx + ny, diff = nx - ny;
          if (sum < minSum) { minSum = sum; tl = { x: nx, y: ny }; }
          if (sum > maxSum) { maxSum = sum; br = { x: nx, y: ny }; }
          if (diff > maxDiff) { maxDiff = diff; tr = { x: nx, y: ny }; }
          if (diff < minDiff) { minDiff = diff; bl = { x: nx, y: ny }; }
        }
      }
      if (!tl || !tr || !br || !bl) return null;

      const gatherSidePts = (pA, pB) => {
        const dx = pB.x - pA.x, dy = pB.y - pA.y;
        const len2 = dx * dx + dy * dy;
        const len = Math.sqrt(len2);
        if (len < 0.08) return [];
        const out = [];
        for (const p of edgePts) {
          const t = ((p.x - pA.x) * dx + (p.y - pA.y) * dy) / len2;
          if (t < 0.12 || t > 0.88) continue;
          const perp = ((p.x - pA.x) * (-dy) + (p.y - pA.y) * dx) / len;
          if (Math.abs(perp) < 0.09) out.push({ x: p.x, y: p.y, t, perp });
        }
        return out;
      };

      const topSide = gatherSidePts(tl, tr);
      const rightSide = gatherSidePts(tr, br);
      const botSide = gatherSidePts(bl, br);
      const leftSide = gatherSidePts(tl, bl);

      const topL = fitLine(topSide, false);
      const botL = fitLine(botSide, false);
      const leftL = fitLine(leftSide, true);
      const rightL = fitLine(rightSide, true);
      const iTL = intersectLines(topL, leftL);
      const iTR = intersectLines(topL, rightL);
      const iBR = intersectLines(botL, rightL);
      const iBL = intersectLines(botL, leftL);

      const safeCorner = (p, fallback) => {
        if (!p || p.x < -0.04 || p.x > 1.04 || p.y < -0.04 || p.y > 1.04) return fallback;
        return { x: clamp(p.x, 0.005, 0.995), y: clamp(p.y, 0.005, 0.995) };
      };
      const quad = [
        safeCorner(iTL, tl), safeCorner(iTR, tr),
        safeCorner(iBR, br), safeCorner(iBL, bl)
      ];

      const buildEdgeProfile = (sidePts, pA, pB) => {
        if (sidePts.length < 10) return { bow: 0, pts: null };
        const bins = 7;
        const grouped = Array.from({ length: bins }, () => []);
        for (const p of sidePts) {
          const bi = clamp(Math.floor(p.t * bins), 0, bins - 1);
          grouped[bi].push(p.perp);
        }
        const centers = [];
        for (let i = 0; i < bins; i++) {
          if (grouped[i].length >= 2) {
            centers.push({ x: (i + 0.5) / bins, y: median(grouped[i]) });
          }
        }
        if (centers.length < 5) return { bow: 0, pts: null };
        const qFit = fitQuadratic(centers);
        if (!qFit) return { bow: 0, pts: null };
        const dx = pB.x - pA.x, dy = pB.y - pA.y;
        const len = Math.hypot(dx, dy) || 1;
        const nx = -dy / len, ny = dx / len;
        const sampleAt = (t) => {
          const off = qFit.a * t * t + qFit.b * t + qFit.c;
          return {
            x: clamp(pA.x + dx * t + nx * off, 0.005, 0.995),
            y: clamp(pA.y + dy * t + ny * off, 0.005, 0.995)
          };
        };
        const bow = Math.abs(qFit.a) * 0.25;
        return {
          bow,
          qFit,
          pts: [sampleAt(0), sampleAt(1 / 3), sampleAt(2 / 3), sampleAt(1)]
        };
      };

      const topProf = buildEdgeProfile(topSide, quad[0], quad[1]);
      const botProf = buildEdgeProfile(botSide, quad[3], quad[2]);
      const maxEdgeBow = Math.max(topProf.bow, botProf.bow);

      return { quad, edgeBow: maxEdgeBow, topCurve: topProf.pts, botCurve: botProf.pts };
    }

    function analyzeTextCurvature(gray, dw, dh) {
      const stride = dw + 1;
      const integral = new Float64Array(stride * (dh + 1));
      for (let y = 0; y < dh; y++) {
        let rowSum = 0;
        for (let x = 0; x < dw; x++) {
          rowSum += gray[y * dw + x];
          integral[(y + 1) * stride + (x + 1)] = integral[y * stride + (x + 1)] + rowSum;
        }
      }

      const rad = Math.max(6, Math.round(Math.min(dw, dh) * 0.035));
      const ink = new Uint8Array(dw * dh);
      let inkMinX = dw, inkMaxX = 0, inkMinY = dh, inkMaxY = 0, inkCnt = 0;
      const mX = Math.floor(dw * 0.04), mY = Math.floor(dh * 0.04);

      for (let y = mY; y < dh - mY; y++) {
        const y0 = Math.max(0, y - rad), y1 = Math.min(dh - 1, y + rad);
        for (let x = mX; x < dw - mX; x++) {
          const x0 = Math.max(0, x - rad), x1 = Math.min(dw - 1, x + rad);
          const area = (x1 - x0 + 1) * (y1 - y0 + 1);
          const sum = integral[(y1 + 1) * stride + (x1 + 1)]
            - integral[y0 * stride + (x1 + 1)]
            - integral[(y1 + 1) * stride + x0]
            + integral[y0 * stride + x0];
          const mean = sum / area;
          if (gray[y * dw + x] < mean - 16) {
            ink[y * dw + x] = 1;
            inkCnt++;
            if (x < inkMinX) inkMinX = x;
            if (x > inkMaxX) inkMaxX = x;
            if (y < inkMinY) inkMinY = y;
            if (y > inkMaxY) inkMaxY = y;
          }
        }
      }

      if (inkCnt < 60) return { curved: false, linesCount: 0, textBow: 0, bounds: null, topFit: null, botFit: null };

      const bounds = {
        x0: clamp((inkMinX / dw) - 0.025, 0.01, 0.9),
        y0: clamp((inkMinY / dh) - 0.03, 0.01, 0.9),
        x1: clamp((inkMaxX / dw) + 0.025, 0.1, 0.99),
        y1: clamp((inkMaxY / dh) + 0.03, 0.1, 0.99)
      };

      const gap = clamp(Math.round(dw * 0.026), 3, 10);
      const smear = new Uint8Array(ink);
      for (let y = mY; y < dh - mY; y++) {
        let lastX = -100;
        const off = y * dw;
        for (let x = mX; x < dw - mX; x++) {
          if (ink[off + x]) {
            if (x - lastX <= gap && x - lastX > 1) {
              for (let k = lastX + 1; k < x; k++) smear[off + k] = 1;
            }
            lastX = x;
          }
        }
      }

      const visited = new Uint8Array(dw * dh);
      const q = new Int32Array(dw * dh);
      const lineFits = [];

      for (let i = 0; i < dw * dh; i++) {
        if (!smear[i] || visited[i]) continue;
        let head = 0, tail = 0;
        q[tail++] = i;
        visited[i] = 1;
        let minX = dw, maxX = 0, minY = dh, maxY = 0;
        while (head < tail) {
          const idx = q[head++];
          const cx = idx % dw, cy = (idx - cx) / dw;
          if (cx < minX) minX = cx;
          if (cx > maxX) maxX = cx;
          if (cy < minY) minY = cy;
          if (cy > maxY) maxY = cy;
          if (cx > 0 && smear[idx - 1] && !visited[idx - 1]) { visited[idx - 1] = 1; q[tail++] = idx - 1; }
          if (cx < dw - 1 && smear[idx + 1] && !visited[idx + 1]) { visited[idx + 1] = 1; q[tail++] = idx + 1; }
          if (cy > 0 && smear[idx - dw] && !visited[idx - dw]) { visited[idx - dw] = 1; q[tail++] = idx - dw; }
          if (cy < dh - 1 && smear[idx + dw] && !visited[idx + dw]) { visited[idx + dw] = 1; q[tail++] = idx + dw; }
        }

        const bw = maxX - minX + 1;
        const bh = maxY - minY + 1;
        if (bw < dw * 0.28 || bh < 2 || bh > dh * 0.085) continue;

        const bins = 7;
        const binYs = Array.from({ length: bins }, () => []);
        for (let k = 0; k < tail; k++) {
          const idx = q[k];
          const cx = idx % dw, cy = (idx - cx) / dw;
          const bi = clamp(Math.floor(((cx - minX) / bw) * bins), 0, bins - 1);
          binYs[bi].push(cy / dh);
        }
        const centers = [];
        for (let b = 0; b < bins; b++) {
          if (binYs[b].length >= 2) {
            centers.push({
              x: (minX + (b + 0.5) * (bw / bins)) / dw,
              y: median(binYs[b])
            });
          }
        }
        if (centers.length < 5) continue;

        const lin = fitLine(centers, false);
        const quad = fitQuadratic(centers);
        if (!lin || !quad) continue;

        let linSq = 0, quadSq = 0;
        for (const p of centers) {
          linSq += (p.y - (lin.m * p.x + lin.c)) ** 2;
          quadSq += (p.y - (quad.a * p.x * p.x + quad.b * p.x + quad.c)) ** 2;
        }
        const linRmse = Math.sqrt(linSq / centers.length);
        const quadRmse = Math.sqrt(quadSq / centers.length);
        const xSpan = centers[centers.length - 1].x - centers[0].x;
        const bow = Math.abs(quad.a) * (xSpan * xSpan * 0.25);

        if (quadRmse < 0.015) {
          lineFits.push({
            midY: median(centers.map(c => c.y)),
            bow, signedA: quad.a, linRmse, quadRmse,
            improveRatio: linRmse > 1e-5 ? quadRmse / linRmse : 1,
            quad
          });
        }
      }

      if (lineFits.length === 0) {
        return { curved: false, linesCount: 0, textBow: 0, bounds, topFit: null, botFit: null };
      }

      lineFits.sort((a, b) => a.midY - b.midY);
      const medBow = median(lineFits.map(l => l.bow));
      const medImprove = median(lineFits.map(l => l.improveRatio));
      const curved = medBow >= 0.0085 && medImprove <= 0.68 && lineFits.length >= 2;

      const topLines = lineFits.slice(0, Math.max(1, Math.ceil(lineFits.length / 2)));
      const botLines = lineFits.slice(Math.floor(lineFits.length / 2));
      const avgCoeff = (arr, key) => median(arr.map(l => l.quad[key]));

      return {
        curved,
        linesCount: lineFits.length,
        textBow: medBow,
        bounds,
        topFit: { a: avgCoeff(topLines, 'a'), b: avgCoeff(topLines, 'b') },
        botFit: { a: avgCoeff(botLines, 'a'), b: avgCoeff(botLines, 'b') }
      };
    }

    function runAutoDetectAndSwitch() {
      if (!sourceImage) return;
      const origW = sourceCanvas.width, origH = sourceCanvas.height;
      const scale = Math.min(1, 300 / Math.max(origW, origH));
      const dw = Math.max(60, Math.round(origW * scale));
      const dh = Math.max(60, Math.round(origH * scale));

      const detCanvas = document.createElement('canvas');
      detCanvas.width = dw;
      detCanvas.height = dh;
      const dCtx = detCanvas.getContext('2d', { willReadFrequently: true });
      dCtx.drawImage(sourceCanvas, 0, 0, dw, dh);
      const dData = dCtx.getImageData(0, 0, dw, dh).data;

      const gray = new Float32Array(dw * dh);
      for (let i = 0, p = 0; i < dData.length; i += 4, p++) {
        gray[p] = 0.299 * dData[i] + 0.587 * dData[i + 1] + 0.114 * dData[i + 2];
      }

      const doc = detectDocumentQuadAndBow(gray, dw, dh);
      const textInfo = analyzeTextCurvature(gray, dw, dh);

      if (doc && doc.quad) {
        quadPts = doc.quad;
      } else if (textInfo.bounds) {
        const b = textInfo.bounds;
        quadPts = [
          { x: b.x0, y: b.y0 }, { x: b.x1, y: b.y0 },
          { x: b.x1, y: b.y1 }, { x: b.x0, y: b.y1 }
        ];
      } else {
        quadPts = [
          { x: 0.04, y: 0.04 }, { x: 0.96, y: 0.04 },
          { x: 0.96, y: 0.96 }, { x: 0.04, y: 0.96 }
        ];
      }

      const edgeIsCurved = !!doc && doc.edgeBow >= 0.016;
      const textIsCurved = textInfo.curved;

      if (edgeIsCurved || textIsCurved) {
        autoDetectedMode = 'curve';
        geoMode = 'curve';
        if (edgeIsCurved && doc.topCurve && doc.botCurve) {
          curvePts = { top: doc.topCurve, bot: doc.botCurve };
          autoDetectReason = '문서 외곽 휘어짐 감지';
        } else {
          const [tl, tr, br, bl] = quadPts;
          const makeEdgeFromFit = (pA, pB, fit) => {
            const pts = [];
            for (let i = 0; i < 4; i++) {
              const t = i / 3;
              const bx = pA.x + (pB.x - pA.x) * t;
              const by = pA.y + (pB.y - pA.y) * t;
              const mx = (pA.x + pB.x) / 2;
              const fMid = fit.a * mx * mx + fit.b * mx;
              const fCur = fit.a * bx * bx + fit.b * bx;
              const dy = clamp(fCur - fMid, -0.14, 0.14);
              pts.push({ x: clamp(bx, 0.005, 0.995), y: clamp(by + dy, 0.005, 0.995) });
            }
            return pts;
          };
          curvePts = {
            top: makeEdgeFromFit(tl, tr, textInfo.topFit || { a: 0, b: 0 }),
            bot: makeEdgeFromFit(bl, br, textInfo.botFit || { a: 0, b: 0 })
          };
          autoDetectReason = '텍스트 줄 곡률 감지';
        }
      } else {
        autoDetectedMode = 'quad';
        geoMode = 'quad';
        syncCurveFromQuad();
        autoDetectReason = doc ? '평면·사다리꼴 문서 감지' : '직선 텍스트 배치 감지';
      }

      rectifiedDirty = true;
      updateModeUI();
      if (viewMode === 'result') rebuildRectifiedCanvas();
      renderEditor();

      const label = geoMode === 'curve' ? '곡면 인식' : '사점 인식';
      showToast(`자동 전환: ${label} (${autoDetectReason})`);
    }

    function syncCurveFromQuad() {
      const [tl, tr, br, bl] = quadPts;
      const lerp = (a, b, t) => ({ x: a.x + (b.x - a.x) * t, y: a.y + (b.y - a.y) * t });
      curvePts = {
        top: [0, 1 / 3, 2 / 3, 1].map(t => lerp(tl, tr, t)),
        bot: [0, 1 / 3, 2 / 3, 1].map(t => lerp(bl, br, t))
      };
    }

    function syncQuadFromCurve() {
      quadPts = [
        { ...curvePts.top[0] }, { ...curvePts.top[3] },
        { ...curvePts.bot[3] }, { ...curvePts.bot[0] }
      ];
    }

    function updateModeUI() {
      const isCurve = geoMode === 'curve';
      const activeCls = isCurve
        ? 'geo-mode-btn py-2 px-2 rounded-xl text-xs font-bold bg-fuchsia-600/30 text-fuchsia-200 border border-fuchsia-400/70 shadow transition'
        : 'geo-mode-btn py-2 px-2 rounded-xl text-xs font-bold bg-cyan-600/30 text-cyan-200 border border-cyan-400/70 shadow transition';
      const idleCls = 'geo-mode-btn py-2 px-2 rounded-xl text-xs font-semibold bg-slate-800 text-slate-300 border border-slate-700 hover:bg-slate-700 disabled:opacity-40 transition';

      els.modeQuadBtn.className = geoMode === 'quad' ? activeCls : idleCls;
      els.modeCurveBtn.className = geoMode === 'curve' ? activeCls : idleCls;
      els.modeIndicatorDot.className = isCurve
        ? 'w-2.5 h-2.5 rounded-full bg-fuchsia-400'
        : 'w-2.5 h-2.5 rounded-full bg-cyan-400';

      if (sourceImage) {
        const badgeText = isCurve ? '곡면 보정 (8점)' : '사점 보정 (4점)';
        const prefix = geoMode === autoDetectedMode ? '자동 전환 · ' : '수동 · ';
        els.detectedModeBadge.textContent = `${prefix}${badgeText}`;
        els.detectedModeBadge.className = isCurve
          ? 'absolute top-2.5 left-2.5 px-2.5 py-1 rounded-lg bg-slate-900/90 border border-fuchsia-400/60 text-[11px] font-bold text-fuchsia-200 backdrop-blur pointer-events-none z-10 shadow'
          : 'absolute top-2.5 left-2.5 px-2.5 py-1 rounded-lg bg-slate-900/90 border border-cyan-400/60 text-[11px] font-bold text-cyan-200 backdrop-blur pointer-events-none z-10 shadow';
        els.detectedModeBadge.classList.remove('hidden');

        els.geoHintText.textContent = isCurve
          ? '상·하단 곡선 점 8개를 드래그해 휘어진 글자 줄을 감싸세요. 확대해서 보면 더 정확합니다.'
          : '4개 꼭짓점을 문서 모서리에 맞추세요. 확대(휠/핀치) 후 드래그하면 정밀하게 맞출 수 있습니다.';
      }
    }

    els.modeAutoBtn.addEventListener('click', () => { if (sourceImage) runAutoDetectAndSwitch(); });
    els.modeQuadBtn.addEventListener('click', () => {
      if (!sourceImage || geoMode === 'quad') return;
      syncQuadFromCurve(); geoMode = 'quad'; rectifiedDirty = true; updateModeUI();
      if (viewMode === 'result') rebuildRectifiedCanvas();
      renderEditor();
    });
    els.modeCurveBtn.addEventListener('click', () => {
      if (!sourceImage || geoMode === 'curve') return;
      syncCurveFromQuad(); geoMode = 'curve'; rectifiedDirty = true; updateModeUI();
      if (viewMode === 'result') rebuildRectifiedCanvas();
      renderEditor();
    });
    els.resetGeoBtn.addEventListener('click', () => {
      if (!sourceImage) return;
      resetZoom(); runAutoDetectAndSwitch();
    });

    /* ============================
       5. 사점(Homography) & 곡면(Spline Dewarp)
    ============================ */
    function rebuildRectifiedCanvas() {
      if (!sourceImage || !sourceImageData) return;
      const srcW = sourceCanvas.width;
      const srcH = sourceCanvas.height;
      const srcBuf = sourceImageData.data;

      if (geoMode === 'quad') {
        const pxQuad = quadPts.map(p => ({ x: p.x * (srcW - 1), y: p.y * (srcH - 1) }));
        const wTop = Math.hypot(pxQuad[1].x - pxQuad[0].x, pxQuad[1].y - pxQuad[0].y);
        const wBot = Math.hypot(pxQuad[2].x - pxQuad[3].x, pxQuad[2].y - pxQuad[3].y);
        const hLeft = Math.hypot(pxQuad[3].x - pxQuad[0].x, pxQuad[3].y - pxQuad[0].y);
        const hRight = Math.hypot(pxQuad[2].x - pxQuad[1].x, pxQuad[2].y - pxQuad[1].y);

        let outW = Math.max(80, Math.round(Math.max(wTop, wBot)));
        let outH = Math.max(80, Math.round(Math.max(hLeft, hRight)));
        const down = Math.min(1, MAX_CANVAS_SIDE / Math.max(outW, outH));
        outW = Math.max(80, Math.round(outW * down));
        outH = Math.max(80, Math.round(outH * down));

        const Hinv = computeInverseHomography(outW, outH, pxQuad);
        rectifiedCanvas.width = outW;
        rectifiedCanvas.height = outH;
        const rCtx = rectifiedCanvas.getContext('2d');
        if (!Hinv) {
          rCtx.drawImage(sourceCanvas, 0, 0, outW, outH);
          rectifiedDirty = false;
          return;
        }

        const outImg = rCtx.createImageData(outW, outH);
        const dst = outImg.data;
        const [h0, h1, h2, h3, h4, h5, h6, h7] = Hinv;

        for (let y = 0; y < outH; y++) {
          let rowOff = y * outW * 4;
          for (let x = 0; x < outW; x++) {
            const denom = h6 * x + h7 * y + 1;
            const xs = (h0 * x + h1 * y + h2) / denom;
            const ys = (h3 * x + h4 * y + h5) / denom;
            sampleBilinearWhiteBG(srcBuf, srcW, srcH, xs, ys, dst, rowOff);
            rowOff += 4;
          }
        }
        rCtx.putImageData(outImg, 0, 0);
      } else {
        const topPx = curvePts.top.map(p => ({ x: p.x * (srcW - 1), y: p.y * (srcH - 1) }));
        const botPx = curvePts.bot.map(p => ({ x: p.x * (srcW - 1), y: p.y * (srcH - 1) }));

        const M = 180;
        const topSamples = [], botSamples = [];
        const topArc = new Float64Array(M + 1), botArc = new Float64Array(M + 1);
        for (let i = 0; i <= M; i++) {
          const u = i / M;
          const pt = evalCatmullRom4(topPx, u);
          const pb = evalCatmullRom4(botPx, u);
          topSamples.push(pt); botSamples.push(pb);
          if (i > 0) {
            topArc[i] = topArc[i - 1] + Math.hypot(pt.x - topSamples[i - 1].x, pt.y - topSamples[i - 1].y);
            botArc[i] = botArc[i - 1] + Math.hypot(pb.x - botSamples[i - 1].x, pb.y - botSamples[i - 1].y);
          }
        }

        const topLen = topArc[M], botLen = botArc[M];
        let vDistSum = 0;
        for (let i = 0; i <= 10; i++) {
          const idx = Math.round((i / 10) * M);
          vDistSum += Math.hypot(botSamples[idx].x - topSamples[idx].x, botSamples[idx].y - topSamples[idx].y);
        }
        let outW = Math.max(80, Math.round(Math.max(topLen, botLen)));
        let outH = Math.max(80, Math.round(vDistSum / 11));
        const down = Math.min(1, MAX_CANVAS_SIDE / Math.max(outW, outH));
        outW = Math.max(80, Math.round(outW * down));
        outH = Math.max(80, Math.round(outH * down));

        const buildArcLUT = (samples, arcArr, totalLen) => {
          const lutX = new Float32Array(outW);
          const lutY = new Float32Array(outW);
          let j = 0;
          for (let x = 0; x < outW; x++) {
            const target = (x / Math.max(1, outW - 1)) * totalLen;
            while (j < M - 1 && arcArr[j + 1] < target) j++;
            const segLen = Math.max(1e-6, arcArr[j + 1] - arcArr[j]);
            const f = clamp((target - arcArr[j]) / segLen, 0, 1);
            lutX[x] = samples[j].x + (samples[j + 1].x - samples[j].x) * f;
            lutY[x] = samples[j].y + (samples[j + 1].y - samples[j].y) * f;
          }
          return { lutX, lutY };
        };

        const topLUT = buildArcLUT(topSamples, topArc, topLen);
        const botLUT = buildArcLUT(botSamples, botArc, botLen);

        rectifiedCanvas.width = outW;
        rectifiedCanvas.height = outH;
        const rCtx = rectifiedCanvas.getContext('2d');
        const outImg = rCtx.createImageData(outW, outH);
        const dst = outImg.data;

        for (let y = 0; y < outH; y++) {
          const v = y / Math.max(1, outH - 1);
          const iv = 1 - v;
          let rowOff = y * outW * 4;
          for (let x = 0; x < outW; x++) {
            const xs = iv * topLUT.lutX[x] + v * botLUT.lutX[x];
            const ys = iv * topLUT.lutY[x] + v * botLUT.lutY[x];
            sampleBilinearWhiteBG(srcBuf, srcW, srcH, xs, ys, dst, rowOff);
            rowOff += 4;
          }
        }
        rCtx.putImageData(outImg, 0, 0);
      }

      els.imgInfoBadge.textContent = `${rectifiedCanvas.width}×${rectifiedCanvas.height}`;
      els.imgInfoBadge.classList.remove('hidden');
      rectifiedDirty = false;
    }

    function sampleBilinearWhiteBG(src, srcW, srcH, x, y, dst, dOff) {
      if (x < 0 || y < 0 || x >= srcW - 1 || y >= srcH - 1) {
        dst[dOff] = 255; dst[dOff + 1] = 255; dst[dOff + 2] = 255; dst[dOff + 3] = 255;
        return;
      }
      const x0 = Math.floor(x), y0 = Math.floor(y);
      const fx = x - x0, fy = y - y0;
      const fx1 = 1 - fx, fy1 = 1 - fy;
      const i00 = (y0 * srcW + x0) * 4;
      const i10 = i00 + 4;
      const i01 = i00 + srcW * 4;
      const i11 = i01 + 4;
      const w00 = fx1 * fy1, w10 = fx * fy1, w01 = fx1 * fy, w11 = fx * fy;
      dst[dOff] = src[i00] * w00 + src[i10] * w10 + src[i01] * w01 + src[i11] * w11;
      dst[dOff + 1] = src[i00 + 1] * w00 + src[i10 + 1] * w10 + src[i01 + 1] * w01 + src[i11 + 1] * w11;
      dst[dOff + 2] = src[i00 + 2] * w00 + src[i10 + 2] * w10 + src[i01 + 2] * w01 + src[i11 + 2] * w11;
      dst[dOff + 3] = 255;
    }

    /* ============================
       6. 인터랙티브 캔버스 렌더링 + 줌/이동/드래그
    ============================ */
    let viewW = 1, viewH = 1;
    function resizeEditorCanvas() {
      const rect = els.dropZone.getBoundingClientRect();
      if (rect.width < 10 || rect.height < 10) return;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      viewW = rect.width; viewH = rect.height;
      els.editorCanvas.width = Math.round(viewW * dpr);
      els.editorCanvas.height = Math.round(viewH * dpr);
      const ctx = els.editorCanvas.getContext('2d');
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    }

    const ro = new ResizeObserver(() => {
      if (sourceImage && !els.tabPanelImage.classList.contains('hidden')) {
        resizeEditorCanvas(); renderEditor();
      }
    });
    ro.observe(els.dropZone);

    function getActiveCanvas() {
      if (viewMode === 'result') {
        if (rectifiedDirty) rebuildRectifiedCanvas();
        return rectifiedCanvas;
      }
      return sourceCanvas;
    }

    function getDrawTransform() {
      const c = getActiveCanvas();
      const iw = c.width || 1, ih = c.height || 1;
      const pad = 18;
      const baseScale = Math.min((viewW - pad * 2) / iw, (viewH - pad * 2) / ih);
      const scale = Math.max(0.05, baseScale * zoom);
      const dw = iw * scale, dh = ih * scale;
      const maxPanX = Math.max(60, dw * 0.65);
      const maxPanY = Math.max(60, dh * 0.65);
      panX = clamp(panX, -maxPanX, maxPanX);
      panY = clamp(panY, -maxPanY, maxPanY);
      const ox = viewW / 2 + panX - dw / 2;
      const oy = viewH / 2 + panY - dh / 2;
      return { ox, oy, dw, dh, iw, ih, scale };
    }

    function renderEditor() {
      if (!sourceImage) return;
      const ctx = els.editorCanvas.getContext('2d');
      ctx.clearRect(0, 0, viewW, viewH);

      const c = getActiveCanvas();
      const { ox, oy, dw, dh } = getDrawTransform();

      ctx.save();
      ctx.shadowColor = 'rgba(0,0,0,0.45)';
      ctx.shadowBlur = 16;
      ctx.drawImage(c, ox, oy, dw, dh);
      ctx.restore();

      const toSX = (nx) => ox + nx * dw;
      const toSY = (ny) => oy + ny * dh;

      if (viewMode === 'result') {
        if (els.showGuideChk.checked) {
          ctx.save();
          ctx.strokeStyle = 'rgba(56, 189, 248, 0.38)';
          ctx.lineWidth = 1;
          ctx.setLineDash([4, 4]);
          const step = Math.max(24, Math.min(48, dh / 10));
          for (let y = oy + step; y < oy + dh; y += step) {
            ctx.beginPath(); ctx.moveTo(ox, y); ctx.lineTo(ox + dw, y); ctx.stroke();
          }
          ctx.restore();
        }
        return;
      }

      if (geoMode === 'quad') {
        const sPts = quadPts.map(p => ({ x: toSX(p.x), y: toSY(p.y) }));
        ctx.save();
        ctx.fillStyle = 'rgba(56, 189, 248, 0.10)';
        ctx.strokeStyle = '#38bdf8';
        ctx.lineWidth = 2.2;
        ctx.beginPath();
        ctx.moveTo(sPts[0].x, sPts[0].y);
        for (let i = 1; i < 4; i++) ctx.lineTo(sPts[i].x, sPts[i].y);
        ctx.closePath();
        ctx.fill(); ctx.stroke();

        ctx.strokeStyle = 'rgba(56, 189, 248, 0.35)';
        ctx.lineWidth = 1; ctx.setLineDash([4, 4]);
        for (let k = 1; k <= 2; k++) {
          const t = k / 3;
          ctx.beginPath();
          ctx.moveTo(sPts[0].x + (sPts[3].x - sPts[0].x) * t, sPts[0].y + (sPts[3].y - sPts[0].y) * t);
          ctx.lineTo(sPts[1].x + (sPts[2].x - sPts[1].x) * t, sPts[1].y + (sPts[2].y - sPts[1].y) * t);
          ctx.stroke();
        }
        ctx.restore();

        const labels = ['1', '2', '3', '4'];
        sPts.forEach((p, idx) => drawHandle(ctx, p.x, p.y, '#0ea5e9', labels[idx]));
      } else {
        const N = 40;
        const topLine = [], botLine = [];
        for (let i = 0; i <= N; i++) {
          const u = i / N;
          const pt = evalCatmullRom4(curvePts.top, u);
          const pb = evalCatmullRom4(curvePts.bot, u);
          topLine.push({ x: toSX(pt.x), y: toSY(pt.y) });
          botLine.push({ x: toSX(pb.x), y: toSY(pb.y) });
        }

        ctx.save();
        ctx.fillStyle = 'rgba(217, 70, 239, 0.10)';
        ctx.beginPath();
        ctx.moveTo(topLine[0].x, topLine[0].y);
        for (let i = 1; i <= N; i++) ctx.lineTo(topLine[i].x, topLine[i].y);
        for (let i = N; i >= 0; i--) ctx.lineTo(botLine[i].x, botLine[i].y);
        ctx.closePath();
        ctx.fill();

        ctx.strokeStyle = 'rgba(217, 70, 239, 0.4)';
        ctx.lineWidth = 1; ctx.setLineDash([4, 4]);
        for (let k = 1; k <= 2; k++) {
          const v = k / 3;
          ctx.beginPath();
          for (let i = 0; i <= N; i++) {
            const x = topLine[i].x + (botLine[i].x - topLine[i].x) * v;
            const y = topLine[i].y + (botLine[i].y - topLine[i].y) * v;
            if (i === 0) ctx.moveTo(x, y); else ctx.lineTo(x, y);
          }
          ctx.stroke();
        }
        ctx.setLineDash([]);
        ctx.strokeStyle = '#e879f9'; ctx.lineWidth = 2.4;
        [topLine, botLine].forEach(arr => {
          ctx.beginPath(); ctx.moveTo(arr[0].x, arr[0].y);
          for (let i = 1; i <= N; i++) ctx.lineTo(arr[i].x, arr[i].y);
          ctx.stroke();
        });
        ctx.beginPath();
        ctx.moveTo(topLine[0].x, topLine[0].y); ctx.lineTo(botLine[0].x, botLine[0].y);
        ctx.moveTo(topLine[N].x, topLine[N].y); ctx.lineTo(botLine[N].x, botLine[N].y);
        ctx.stroke();
        ctx.restore();

        curvePts.top.forEach((p, idx) => drawHandle(ctx, toSX(p.x), toSY(p.y), '#d946ef', `T${idx + 1}`));
        curvePts.bot.forEach((p, idx) => drawHandle(ctx, toSX(p.x), toSY(p.y), '#a855f7', `B${idx + 1}`));
      }
    }

    function drawHandle(ctx, x, y, color, label) {
      ctx.save();
      ctx.beginPath(); ctx.arc(x, y, 12, 0, Math.PI * 2);
      ctx.fillStyle = color; ctx.fill();
      ctx.lineWidth = 2.5; ctx.strokeStyle = '#ffffff'; ctx.stroke();
      ctx.fillStyle = '#ffffff';
      ctx.font = 'bold 9px "JetBrains Mono", monospace';
      ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
      ctx.fillText(label, x, y + 0.5);
      ctx.restore();
    }

    function updateZoomLabel() { els.zoomLabelBtn.textContent = `${Math.round(zoom * 100)}%`; }

    function setZoomCentered(newZoom, pivotX = viewW / 2, pivotY = viewH / 2) {
      const target = clamp(newZoom, MIN_ZOOM, MAX_ZOOM);
      const ratio = target / zoom;
      panX = (pivotX - viewW / 2) - (pivotX - viewW / 2 - panX) * ratio;
      panY = (pivotY - viewH / 2) - (pivotY - viewH / 2 - panY) * ratio;
      zoom = target; updateZoomLabel(); renderEditor();
    }

    function resetZoom() { zoom = 1.0; panX = 0; panY = 0; updateZoomLabel(); renderEditor(); }

    els.zoomInBtn.addEventListener('click', () => setZoomCentered(zoom * 1.25));
    els.zoomOutBtn.addEventListener('click', () => setZoomCentered(zoom / 1.25));
    els.zoomFitBtn.addEventListener('click', resetZoom);
    els.zoomLabelBtn.addEventListener('click', resetZoom);

    function setViewMode(mode) {
      viewMode = mode;
      const isEdit = mode === 'edit';
      els.viewEditBtn.className = isEdit
        ? 'px-2.5 py-1 rounded-md text-[11px] sm:text-xs font-bold bg-cyan-600 text-white disabled:opacity-40 transition'
        : 'px-2.5 py-1 rounded-md text-[11px] sm:text-xs font-semibold text-slate-400 hover:text-white disabled:opacity-40 transition';
      els.viewResultBtn.className = !isEdit
        ? 'px-2.5 py-1 rounded-md text-[11px] sm:text-xs font-bold bg-emerald-600 text-white disabled:opacity-40 transition'
        : 'px-2.5 py-1 rounded-md text-[11px] sm:text-xs font-semibold text-slate-400 hover:text-white disabled:opacity-40 transition';
      if (!isEdit && rectifiedDirty) rebuildRectifiedCanvas();
      renderEditor();
    }
    els.viewEditBtn.addEventListener('click', () => setViewMode('edit'));
    els.viewResultBtn.addEventListener('click', () => setViewMode('result'));
    els.showGuideChk.addEventListener('change', renderEditor);

    els.editorCanvas.addEventListener('wheel', (e) => {
      if (!sourceImage) return;
      e.preventDefault();
      const rect = els.editorCanvas.getBoundingClientRect();
      setZoomCentered(zoom * (e.deltaY < 0 ? 1.14 : 1 / 1.14), e.clientX - rect.left, e.clientY - rect.top);
    }, { passive: false });

    function findNearestHandle(sx, sy) {
      if (viewMode !== 'edit') return null;
      const { ox, oy, dw, dh } = getDrawTransform();
      let best = null, bestDist = 28;
      const check = (pt, meta) => {
        const d = Math.hypot(ox + pt.x * dw - sx, oy + pt.y * dh - sy);
        if (d < bestDist) { bestDist = d; best = meta; }
      };
      if (geoMode === 'quad') quadPts.forEach((p, idx) => check(p, { type: 'quad', index: idx }));
      else {
        curvePts.top.forEach((p, idx) => check(p, { type: 'curve', edge: 'top', index: idx }));
        curvePts.bot.forEach((p, idx) => check(p, { type: 'curve', edge: 'bot', index: idx }));
      }
      return best;
    }

    els.editorCanvas.addEventListener('pointerdown', (e) => {
      if (!sourceImage) return;
      els.editorCanvas.setPointerCapture(e.pointerId);
      const rect = els.editorCanvas.getBoundingClientRect();
      const sx = e.clientX - rect.left, sy = e.clientY - rect.top;
      activePointers.set(e.pointerId, { x: sx, y: sy });

      if (activePointers.size === 2) {
        dragHandle = null; panStart = null;
        const pts = Array.from(activePointers.values());
        pinchStart = {
          dist: Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y) || 1,
          midX: (pts[0].x + pts[1].x) / 2, midY: (pts[0].y + pts[1].y) / 2,
          zoom, panX, panY
        };
        return;
      }

      const handle = findNearestHandle(sx, sy);
      if (handle) dragHandle = handle;
      else panStart = { x: sx, y: sy, panX, panY };
    });

    els.editorCanvas.addEventListener('pointermove', (e) => {
      if (!activePointers.has(e.pointerId)) return;
      const rect = els.editorCanvas.getBoundingClientRect();
      const sx = e.clientX - rect.left, sy = e.clientY - rect.top;
      activePointers.set(e.pointerId, { x: sx, y: sy });

      if (activePointers.size === 2 && pinchStart) {
        const pts = Array.from(activePointers.values());
        const dist = Math.hypot(pts[1].x - pts[0].x, pts[1].y - pts[0].y) || 1;
        const midX = (pts[0].x + pts[1].x) / 2, midY = (pts[0].y + pts[1].y) / 2;
        const newZoom = clamp(pinchStart.zoom * (dist / pinchStart.dist), MIN_ZOOM, MAX_ZOOM);
        const ratio = newZoom / pinchStart.zoom;
        panX = (midX - viewW / 2) - (pinchStart.midX - viewW / 2 - pinchStart.panX) * ratio;
        panY = (midY - viewH / 2) - (pinchStart.midY - viewH / 2 - pinchStart.panY) * ratio;
        zoom = newZoom; updateZoomLabel(); renderEditor();
        return;
      }

      if (dragHandle) {
        const { ox, oy, dw, dh } = getDrawTransform();
        const nx = clamp((sx - ox) / dw, 0.002, 0.998);
        const ny = clamp((sy - oy) / dh, 0.002, 0.998);
        if (dragHandle.type === 'quad') quadPts[dragHandle.index] = { x: nx, y: ny };
        else curvePts[dragHandle.edge][dragHandle.index] = { x: nx, y: ny };
        rectifiedDirty = true; renderEditor();
      } else if (panStart) {
        panX = panStart.panX + (sx - panStart.x);
        panY = panStart.panY + (sy - panStart.y);
        renderEditor();
      }
    });

    const releasePointer = (e) => {
      activePointers.delete(e.pointerId);
      if (activePointers.size < 2) pinchStart = null;
      if (activePointers.size === 0) { dragHandle = null; panStart = null; }
    };
    els.editorCanvas.addEventListener('pointerup', releasePointer);
    els.editorCanvas.addEventListener('pointercancel', releasePointer);

    /* ============================
       7. OCR 실행
    ============================ */
    function collectOcrWords(data) {
      if (Array.isArray(data?.words) && data.words.length > 0) return data.words;
      const out = [];
      if (Array.isArray(data?.blocks)) {
        for (const blk of data.blocks) {
          for (const par of blk.paragraphs || []) {
            for (const line of par.lines || []) {
              for (const w of line.words || []) out.push(w);
            }
          }
        }
      }
      return out;
    }

    async function runOCR() {
      if (!sourceImage) return;
      const lang = els.ocrLangSelect.value;

      els.ocrOverlay.classList.remove('hidden');
      els.runOcrBtn.disabled = true;
      els.ocrStatusText.textContent = '사점·곡면 보정 이미지 생성 중...';
      els.ocrProgressBar.style.width = '5%';
      els.ocrProgressPct.textContent = '5%';
      setStatus('보정·OCR 중');

      await new Promise(r => setTimeout(r, 20));
      if (rectifiedDirty) rebuildRectifiedCanvas();

      try {
        const result = await Tesseract.recognize(rectifiedCanvas, lang, {
          logger: (m) => {
            if (m.status === 'recognizing text') {
              const pct = Math.round((m.progress || 0) * 100);
              els.ocrStatusText.textContent = '보정된 이미지에서 글자 추출 중...';
              els.ocrProgressBar.style.width = `${pct}%`;
              els.ocrProgressPct.textContent = `${pct}%`;
            } else if (m.status) {
              els.ocrStatusText.textContent = m.status;
            }
          }
        });

        ocrLowConfSet = new Set();
        const ocrWords = collectOcrWords(result.data);
        const goodSeen = new Set();
        for (const w of ocrWords) {
          const clean = (w.text || '').replace(/[^A-Za-z]/g, '').toLowerCase();
          if (clean && (w.confidence ?? 100) >= 55) goodSeen.add(clean);
        }
        for (const w of ocrWords) {
          const clean = (w.text || '').replace(/[^A-Za-z]/g, '').toLowerCase();
          if (clean && !goodSeen.has(clean) && (w.confidence ?? 100) < 45) ocrLowConfSet.add(clean);
        }

        const rawText = (result.data?.text || '').trim();
        els.rawTextArea.value = rawText;
        updateTabBadges();

        extractEnglishWords(rawText, { useOcrConfidence: true });
        switchTab('text');
        showToast('추출 완료! 추출단어장 탭에서 발음기호·뜻·용례 자동 검색 중입니다.');
        runAutoDictionaryLookup();
      } catch (err) {
        console.error(err);
        showToast('OCR 추출 중 오류가 발생했습니다.');
        setStatus('오류');
      } finally {
        els.ocrOverlay.classList.add('hidden');
        els.runOcrBtn.disabled = false;
      }
    }
    els.runOcrBtn.addEventListener('click', runOCR);

    /* ============================
       8. 추출 텍스트 탭 제어
    ============================ */
    els.rawTextArea.addEventListener('input', updateTabBadges);
    els.copyRawBtn.addEventListener('click', async () => {
      if (!els.rawTextArea.value.trim()) return showToast('복사할 텍스트가 없습니다.');
      try {
        await navigator.clipboard.writeText(els.rawTextArea.value);
        showToast('추출된 텍스트를 복사했습니다.');
      } catch { showToast('클립보드 복사에 실패했습니다.'); }
    });
    els.clearRawBtn.addEventListener('click', () => {
      els.rawTextArea.value = '';
      ocrLowConfSet.clear();
      updateTabBadges();
      showToast('텍스트를 비웠습니다.');
    });
    els.reparseToVocabBtn.addEventListener('click', () => {
      ocrLowConfSet.clear();
      extractEnglishWords(els.rawTextArea.value, { useOcrConfidence: false });
      switchTab('vocab');
      runAutoDictionaryLookup();
    });

    /* ============================
       9. 철자·오타 판별 & 발음/액센트 분석 & 난이도 계산
    ============================ */
    function isLikelyOcrTypo(word) {
      const w = word.toLowerCase();
      if (w.length < 2) return true;
      if (!/[aeiouy]/.test(w)) return true;
      if (/(.)\1\1/.test(w)) return true;
      if (/[^aeiouy]{5,}/.test(w) || /[aeiou]{4,}/.test(w)) return true;
      if (/q(?!u)/.test(w) && !/^(iraq|qat|qatar|faq)$/.test(w)) return true;
      if (w.length === 2 && !VALID_TWO_LETTER.has(w)) return true;
      if (/(vv|jj|qq|xx|zx|qz|qj|jx)/.test(w)) return true;
      return false;
    }

    function estimateWordLevel(word, freq = null) {
      const w = word.toLowerCase();
      if (LEVEL1_WORDS.has(w)) return 1;
      if (typeof freq === 'number' && !Number.isNaN(freq)) {
        if (freq >= 150) return 1;
        if (freq >= 40) return 2;
        if (freq >= 10) return 3;
        if (freq >= 2) return 4;
        return 5;
      }
      let score = w.length <= 4 ? 1 : w.length <= 6 ? 2 : w.length <= 8 ? 3 : w.length <= 10 ? 4 : 5;
      if (w.length >= 7 && ACADEMIC_SUFFIXES.test(w)) score = Math.min(5, score + 1);
      if (w.length >= 6 && /[qxz]/.test(w)) score = Math.min(5, score + 1);
      return Math.max(1, Math.min(5, score));
    }

    function extractAccentInfo(word, phonetic, syllables = null) {
      if (!phonetic) {
        return syllables === 1 ? '1음절 (단일 강세)' : '-';
      }
      const core = phonetic.replace(/^[\/\[\s]+|[\/\]\s]+$/g, '').trim();
      if (!core) return '-';
      const hasPrimary = core.includes('ˈ');
      const hasSecondary = core.includes('ˌ');
      if (!hasPrimary && !hasSecondary) {
        return syllables === 1 ? '1음절' : '강세 기호 없음';
      }
      // '.' 기준 음절 분리, 없으면 ˈ/ˌ 앞에서 분리
      let parts = core.includes('.') ? core.split('.') : core.split(/(?=[ˈˌ])/);
      parts = parts.map(p => p.trim()).filter(Boolean);
      const formatted = parts.map(p => {
        if (p.includes('ˈ')) return `[${p}]`;
        if (p.includes('ˌ')) return `(${p})`;
        return p;
      });
      return formatted.join(' · ');
    }

    function renderAccentBadgesHtml(accentText) {
      if (!accentText || accentText === '-') return '<span class="text-slate-500 text-[11px]">-</span>';
      if (!accentText.includes('[') && !accentText.includes('(')) {
        return `<span class="text-slate-400 text-[10px]">${escapeHtml(accentText)}</span>`;
      }
      return accentText.split(' · ').map(seg => {
        if (seg.startsWith('[') && seg.endsWith(']')) {
          return `<span class="inline-block px-1 py-0.5 rounded bg-amber-500/20 border border-amber-400/50 text-amber-300 font-mono text-[10px] font-bold" title="주강세(Primary Stress)">${escapeHtml(seg.slice(1, -1))}</span>`;
        }
        if (seg.startsWith('(') && seg.endsWith(')')) {
          return `<span class="inline-block px-1 py-0.5 rounded bg-sky-500/15 border border-sky-400/40 text-sky-300 font-mono text-[10px]" title="부강세(Secondary Stress)">${escapeHtml(seg.slice(1, -1))}</span>`;
        }
        return `<span class="text-slate-400 font-mono text-[10px]">${escapeHtml(seg)}</span>`;
      }).join('<span class="text-slate-600 mx-0.5">·</span>');
    }

    function playWordAudio(word, audioUrl = '') {
      if (currentAudio) {
        try { currentAudio.pause(); currentAudio.currentTime = 0; } catch {}
        currentAudio = null;
      }
      if ('speechSynthesis' in window) window.speechSynthesis.cancel();

      const fallbackTTS = () => {
        if (!('speechSynthesis' in window)) {
          return showToast('이 브라우저는 음성 합성을 지원하지 않습니다.');
        }
        const utter = new SpeechSynthesisUtterance(word);
        utter.lang = 'en-US';
        utter.rate = 0.92;
        window.speechSynthesis.speak(utter);
      };

      if (audioUrl && audioUrl !== '-' && /^https?:\/\//i.test(audioUrl)) {
        const audio = new Audio(audioUrl);
        currentAudio = audio;
        audio.play().catch(fallbackTTS);
      } else {
        fallbackTTS();
      }
    }

    function updateRemovedBadge() {
      if (removedAutoCount > 0) {
        els.removedTypoBadge.textContent = `오타 ${removedAutoCount}개 제거`;
        els.removedTypoBadge.classList.remove('hidden');
      } else {
        els.removedTypoBadge.classList.add('hidden');
      }
    }

    function extractEnglishWords(text, { useOcrConfidence = false } = {}) {
      const minLen = parseInt(els.minLenSelect.value, 10) || 2;
      const excludeFunc = els.excludeFuncWordsChk.checked;
      const removeTypos = els.removeTyposChk.checked;
      const toLower = els.lowercaseChk.checked;

      const normalized = text.replace(/([A-Za-z])-\s*\r?\n\s*([A-Za-z])/g, '$1$2');
      const tokens = normalized.match(/[A-Za-z0-9]+/g) || [];
      const map = new Map();
      let order = 0, removed = 0;

      for (const tok of tokens) {
        if (/\d/.test(tok) || tok.length < minLen) continue;
        const lower = tok.toLowerCase();
        if (excludeFunc && FUNCTION_WORDS.has(lower)) continue;
        if (removeTypos && useOcrConfidence && ocrLowConfSet.has(lower)) { removed++; continue; }
        if (removeTypos && isLikelyOcrTypo(tok)) { removed++; continue; }
        if (removeTypos && dictCache.has(lower) && !dictCache.get(lower).valid && !dictCache.get(lower).networkError) { removed++; continue; }

        const key = toLower ? lower : tok;
        if (map.has(key)) {
          map.get(key).count += 1;
        } else {
          const cached = dictCache.get(lower);
          const hasCache = !!cached && !cached.networkError;
          map.set(key, {
            word: key,
            count: 1,
            order: order++,
            level: estimateWordLevel(key, hasCache ? cached.freq : null),
            phonetic: hasCache ? cached.phonetic : '',
            accentText: hasCache ? cached.accentText : '',
            audioUrl: hasCache ? cached.audioUrl : '',
            meaning: hasCache ? cached.meaning : '',
            example: hasCache ? cached.example : '',
            verified: hasCache ? cached.valid : null,
            status: hasCache ? 'done' : 'pending'
          });
        }
      }

      vocabList = Array.from(map.values());
      removedAutoCount = removed;
      updateRemovedBadge();
      updateTabBadges();
      renderTable();
    }

    /* ============================
       10. 사전 자동 연동 (단어 · 발음기호 · 오디오 · 뜻 · 용례)
    ============================ */
    function decodeHtmlEntities(str) {
      const txt = document.createElement('textarea');
      txt.innerHTML = str;
      return txt.value;
    }

    function getLemmaCandidates(lower) {
      const cands = new Set();
      if (lower.length > 4 && lower.endsWith('ies')) cands.add(lower.slice(0, -3) + 'y');
      if (lower.length > 4 && lower.endsWith('es')) cands.add(lower.slice(0, -2));
      if (lower.length > 3 && lower.endsWith('s') && !lower.endsWith('ss')) cands.add(lower.slice(0, -1));
      if (lower.length > 4 && lower.endsWith('ied')) cands.add(lower.slice(0, -3) + 'y');
      if (lower.length > 4 && lower.endsWith('ed')) {
        cands.add(lower.slice(0, -2));
        cands.add(lower.slice(0, -1));
        if (lower.length > 5 && lower[lower.length - 3] === lower[lower.length - 4]) cands.add(lower.slice(0, -3));
      }
      if (lower.length > 5 && lower.endsWith('ing')) {
        cands.add(lower.slice(0, -3));
        cands.add(lower.slice(0, -3) + 'e');
        if (lower.length > 6 && lower[lower.length - 4] === lower[lower.length - 5]) cands.add(lower.slice(0, -4));
      }
      if (lower.length > 4 && lower.endsWith('ly')) cands.add(lower.slice(0, -2));
      if (lower.length > 4 && lower.endsWith('ier')) cands.add(lower.slice(0, -3) + 'y');
      if (lower.length > 4 && lower.endsWith('iest')) cands.add(lower.slice(0, -4) + 'y');
      if (lower.length > 4 && lower.endsWith('er')) cands.add(lower.slice(0, -2));
      if (lower.length > 5 && lower.endsWith('est')) cands.add(lower.slice(0, -3));
      cands.delete(lower);
      return Array.from(cands).filter(c => c.length >= 2).slice(0, 3);
    }

    function parseFreeDictDetails(data) {
      const entries = Array.isArray(data) ? data : [];
      const parts = [];
      const examples = [];
      let phonetic = '';
      let audioUrl = '';

      for (const entry of entries) {
        if (!phonetic && entry.phonetic && String(entry.phonetic).trim()) {
          phonetic = String(entry.phonetic).trim();
        }
        if (Array.isArray(entry.phonetics)) {
          for (const ph of entry.phonetics) {
            if (!phonetic && ph.text && String(ph.text).trim()) phonetic = String(ph.text).trim();
            if (ph.audio && String(ph.audio).trim()) {
              let a = String(ph.audio).trim();
              if (a.startsWith('//')) a = 'https:' + a;
              if (!audioUrl || /-us\.mp3/i.test(a)) audioUrl = a;
            }
          }
        }
        for (const m of entry.meanings || []) {
          const posLabel = POS_KO[m.partOfSpeech] || m.partOfSpeech || '';
          const defs = (m.definitions || []).map(d => (d.definition || '').trim()).filter(Boolean).slice(0, 2);
          if (defs.length > 0 && parts.length < 2) {
            parts.push(`${posLabel ? `[${posLabel}] ` : ''}${defs.join('; ')}`);
          }
          for (const d of m.definitions || []) {
            const ex = (d.example || '').trim();
            if (ex && !examples.includes(ex) && examples.length < 2) examples.push(ex);
          }
        }
      }
      return {
        phonetic,
        audioUrl,
        meaning: parts.join(' | '),
        example: examples.join(' / ')
      };
    }

    async function fetchFreeDict(word) {
      const res = await fetch(`https://api.dictionaryapi.dev/api/v2/entries/en/${encodeURIComponent(word)}`);
      if (res.status === 404) return { ok: false, notFound: true, phonetic: '', audioUrl: '', meaning: '', example: '' };
      if (!res.ok) return { ok: false, notFound: false, phonetic: '', audioUrl: '', meaning: '', example: '' };
      return { ok: true, notFound: false, ...parseFreeDictDetails(await res.json()) };
    }

    async function fetchDatamuseCheck(word) {
      const res = await fetch(`https://api.datamuse.com/words?sp=${encodeURIComponent(word)}&md=fs&max=1`);
      if (!res.ok) return { ok: false, exactMatch: false, freq: null, syllables: null };
      const first = (await res.json())?.[0];
      if (!first || first.word?.toLowerCase() !== word) return { ok: true, exactMatch: false, freq: null, syllables: null };
      const fTag = (first.tags || []).find(t => t.startsWith('f:'));
      const freq = fTag ? parseFloat(fTag.slice(2)) : null;
      const syllables = typeof first.numSyllables === 'number' ? first.numSyllables : null;
      return { ok: true, exactMatch: true, freq: Number.isFinite(freq) ? freq : null, syllables };
    }

    async function fetchKoreanGloss(word) {
      try {
        const res = await fetch(`https://api.mymemory.translated.net/get?q=${encodeURIComponent(word)}&langpair=en|ko`);
        if (!res.ok) return '';
        const data = await res.json();
        const rawMain = decodeHtmlEntities((data?.responseData?.translatedText || '').trim());
        const glosses = [];
        const isCleanKor = (s) => s && !/MYMEMORY WARNING/i.test(s) && /[가-힣]/.test(s) && s.toLowerCase() !== word && s.length <= 40;
        if (isCleanKor(rawMain)) glosses.push(rawMain);
        if (Array.isArray(data?.matches)) {
          for (const m of data.matches) {
            if ((m.quality ?? 0) < 60) continue;
            const tr = decodeHtmlEntities((m.translation || '').trim());
            if (isCleanKor(tr) && !glosses.includes(tr)) glosses.push(tr);
            if (glosses.length >= 3) break;
          }
        }
        return glosses.join(', ');
      } catch { return ''; }
    }

    async function lookupWordFull(word) {
      const lower = word.toLowerCase();
      if (dictCache.has(lower) && !dictCache.get(lower).networkError) return dictCache.get(lower);

      let freeRes = { ok: false, notFound: false, phonetic: '', audioUrl: '', meaning: '', example: '' };
      let dmRes = { ok: false, exactMatch: false, freq: null, syllables: null };
      let netErrCount = 0;

      await Promise.all([
        fetchFreeDict(lower).then(r => { freeRes = r; }).catch(() => { netErrCount++; }),
        fetchDatamuseCheck(lower).then(r => { dmRes = r; }).catch(() => { netErrCount++; })
      ]);

      if (netErrCount === 2) {
        const resObj = {
          valid: true, phonetic: '', accentText: '-', audioUrl: '',
          meaning: '', example: '', freq: null, syllables: null, networkError: true
        };
        dictCache.set(lower, resObj);
        return resObj;
      }

      let valid = true;
      let phonetic = freeRes.phonetic;
      let audioUrl = freeRes.audioUrl;
      let engMeaning = freeRes.meaning;
      let example = freeRes.example;

      if (freeRes.notFound) {
        if (dmRes.ok && !dmRes.exactMatch) {
          valid = false;
        } else if (dmRes.ok && dmRes.exactMatch && dmRes.freq !== null && dmRes.freq < 0.05) {
          valid = false;
        } else if (dmRes.ok && dmRes.exactMatch) {
          for (const lemma of getLemmaCandidates(lower)) {
            try {
              const lRes = await fetchFreeDict(lemma);
              if (lRes.ok) {
                if (!phonetic && lRes.phonetic) phonetic = lRes.phonetic;
                if (!audioUrl && lRes.audioUrl) audioUrl = lRes.audioUrl;
                if (!engMeaning && lRes.meaning) engMeaning = lRes.meaning;
                if (!example && lRes.example) example = lRes.example;
                if (engMeaning) break;
              }
            } catch {}
          }
        }
      }

      const korMeaning = valid ? await fetchKoreanGloss(lower) : '';
      const fullMeaning = [korMeaning, engMeaning].filter(Boolean).join(' · ');
      const accentText = extractAccentInfo(lower, phonetic, dmRes.syllables);

      const result = {
        valid,
        phonetic: phonetic || '',
        accentText: accentText || '-',
        audioUrl: audioUrl || '',
        meaning: fullMeaning || (valid ? '사전 뜻 없음' : ''),
        example: example || '',
        freq: dmRes.freq,
        syllables: dmRes.syllables,
        networkError: false
      };
      dictCache.set(lower, result);
      return result;
    }

    async function runAutoDictionaryLookup({ force = false } = {}) {
      const runId = ++lookupRunId;
      const targets = vocabList.filter(item => force || item.status !== 'done');
      if (targets.length === 0) {
        els.dictProgressWrap.classList.add('hidden');
        setStatus('완료');
        return;
      }

      targets.forEach(t => { t.status = 'loading'; });
      renderTable();

      els.dictProgressWrap.classList.remove('hidden');
      els.dictProgressBar.style.width = '0%';
      els.dictProgressCount.textContent = `0/${targets.length}`;
      setStatus('사전 검색 중');

      const removeTypos = els.removeTyposChk.checked;
      let done = 0, removedHere = 0, cursor = 0;

      const worker = async () => {
        while (cursor < targets.length) {
          if (runId !== lookupRunId) return;
          const item = targets[cursor++];
          els.dictProgressText.textContent = `'${item.word}' 발음기호·뜻·용례 검색 중...`;
          const info = await lookupWordFull(item.word);
          if (runId !== lookupRunId) return;

          if (!info.networkError) {
            item.verified = info.valid;
            item.level = estimateWordLevel(item.word, info.freq);
            item.phonetic = info.phonetic;
            item.accentText = info.accentText;
            item.audioUrl = info.audioUrl;
            item.meaning = info.meaning;
            item.example = info.example;
            item.status = 'done';
            if (!info.valid && removeTypos) {
              vocabList = vocabList.filter(v => v.word !== item.word);
              removedHere++;
              removedAutoCount++;
              updateRemovedBadge();
            }
          } else {
            item.status = 'failed';
            item.meaning = '네트워크 오류 (재조회 필요)';
          }

          done++;
          els.dictProgressBar.style.width = `${Math.round((done / targets.length) * 100)}%`;
          els.dictProgressCount.textContent = `${done}/${targets.length}`;
          updateTabBadges();
          renderTable();
          await new Promise(r => setTimeout(r, 80));
        }
      };

      await Promise.all(Array.from({ length: Math.min(3, targets.length) }, worker));
      if (runId !== lookupRunId) return;
      els.dictProgressWrap.classList.add('hidden');
      setStatus('완료');
      showToast(removedHere > 0 ? `사전 검색 완료 (철자 오류 ${removedHere}개 자동 삭제)` : '단어·발음기호·뜻·용례 검색 완료!');
    }

    els.recheckDictBtn.addEventListener('click', () => {
      dictCache.clear();
      runAutoDictionaryLookup({ force: true });
    });

    /* ============================
       11. 난이도 한 줄 좌우 슬라이더 & 통합 검색
    ============================ */
    function updateLevelFilterButtons() {
      const isAll = selectedLevels.size === 5;
      els.levelSlider.querySelectorAll('.lv-filter-btn').forEach(btn => {
        const lv = btn.dataset.lv;
        if (lv === 'all') {
          btn.className = isAll
            ? 'lv-filter-btn shrink-0 whitespace-nowrap snap-start px-3.5 py-1.5 rounded-lg text-xs font-bold bg-cyan-600 text-white border border-cyan-400/60 transition'
            : 'lv-filter-btn shrink-0 whitespace-nowrap snap-start px-3.5 py-1.5 rounded-lg text-xs font-medium bg-slate-800/80 text-slate-300 border border-slate-700 hover:bg-slate-700 transition';
        } else {
          const num = parseInt(lv, 10);
          const active = !isAll && selectedLevels.has(num);
          btn.className = active
            ? `lv-filter-btn shrink-0 whitespace-nowrap snap-start px-3.5 py-1.5 rounded-lg text-xs font-bold border ring-1 ring-white/70 ${LEVEL_BADGE_CLS[num]} transition`
            : 'lv-filter-btn shrink-0 whitespace-nowrap snap-start px-3.5 py-1.5 rounded-lg text-xs font-medium bg-slate-800/80 text-slate-400 border border-slate-700 hover:bg-slate-700 transition';
        }
      });
    }

    let sliderDragging = false, sliderMoved = false, sliderStartX = 0, sliderStartScroll = 0;
    els.levelSlider.addEventListener('pointerdown', (e) => {
      if (e.pointerType !== 'mouse') return;
      sliderDragging = true; sliderMoved = false; sliderStartX = e.clientX; sliderStartScroll = els.levelSlider.scrollLeft;
    });
    window.addEventListener('pointermove', (e) => {
      if (!sliderDragging) return;
      const dx = e.clientX - sliderStartX;
      if (Math.abs(dx) > 4) sliderMoved = true;
      els.levelSlider.scrollLeft = sliderStartScroll - dx;
    });
    window.addEventListener('pointerup', () => { sliderDragging = false; });
    els.levelSlider.addEventListener('wheel', (e) => {
      if (Math.abs(e.deltaY) > Math.abs(e.deltaX) && els.levelSlider.scrollWidth > els.levelSlider.clientWidth) {
        e.preventDefault();
        els.levelSlider.scrollLeft += e.deltaY;
      }
    }, { passive: false });

    els.levelSlider.querySelectorAll('.lv-filter-btn').forEach(btn => {
      btn.addEventListener('click', (e) => {
        if (sliderMoved) { e.preventDefault(); sliderMoved = false; return; }
        const lv = btn.dataset.lv;
        if (lv === 'all') selectedLevels = new Set([1, 2, 3, 4, 5]);
        else {
          const num = parseInt(lv, 10);
          if (selectedLevels.size === 5) selectedLevels = new Set([num]);
          else if (selectedLevels.has(num)) {
            selectedLevels.delete(num);
            if (selectedLevels.size === 0) selectedLevels = new Set([1, 2, 3, 4, 5]);
          } else selectedLevels.add(num);
        }
        updateLevelFilterButtons();
        renderTable();
      });
    });

    els.searchVocabInput.addEventListener('input', () => {
      els.clearSearchBtn.classList.toggle('hidden', !els.searchVocabInput.value.trim());
      renderTable();
    });
    els.clearSearchBtn.addEventListener('click', () => {
      els.searchVocabInput.value = '';
      els.clearSearchBtn.classList.add('hidden');
      renderTable();
    });

    /* ============================
       12. 추출단어장 필터/정렬/렌더링/./voca 저장
    ============================ */
    [els.minLenSelect, els.excludeFuncWordsChk, els.removeTyposChk, els.lowercaseChk].forEach(el => {
      el.addEventListener('change', () => {
        extractEnglishWords(els.rawTextArea.value, { useOcrConfidence: false });
        if (vocabList.some(v => v.status !== 'done')) runAutoDictionaryLookup();
      });
    });
    els.sortSelect.addEventListener('change', renderTable);

    function getFilteredVocabList() {
      const q = els.searchVocabInput.value.trim().toLowerCase();
      const filtered = vocabList.filter(item => {
        if (!selectedLevels.has(item.level)) return false;
        if (q) {
          const hay = [item.word, item.phonetic, item.accentText, item.meaning, item.example].join(' ').toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });
      const sortMode = els.sortSelect.value;
      if (sortMode === 'levelDesc') filtered.sort((a, b) => b.level - a.level || a.word.localeCompare(b.word));
      else if (sortMode === 'levelAsc') filtered.sort((a, b) => a.level - b.level || a.word.localeCompare(b.word));
      else if (sortMode === 'alpha') filtered.sort((a, b) => a.word.toLowerCase().localeCompare(b.word.toLowerCase()));
      else if (sortMode === 'freq') filtered.sort((a, b) => b.count - a.count || a.word.localeCompare(b.word));
      else filtered.sort((a, b) => a.order - b.order);
      return filtered;
    }

    function renderTable() {
      const sorted = getFilteredVocabList();
      els.wordCountBadge.textContent = `${sorted.length}/${vocabList.length}`;
      if (sorted.length === 0) {
        els.vocabTableBody.innerHTML = `<tr><td colspan="7" class="py-16 px-4 text-center text-slate-500 whitespace-normal">표시할 영어 단어가 없습니다. 이미지를 추출하거나 검색어·필터를 조정해 보세요.</td></tr>`;
        return;
      }

      els.vocabTableBody.innerHTML = '';
      sorted.forEach((item) => {
        const lvCls = LEVEL_BADGE_CLS[item.level] || LEVEL_BADGE_CLS[3];
        let meaningHtml = '', phoneticHtml = '', exampleHtml = '';
        if (item.status === 'loading' || item.status === 'pending') {
          const spin = `<span class="inline-flex items-center gap-1.5 text-fuchsia-300/80 text-xs"><span class="w-3 h-3 border border-fuchsia-400 border-t-transparent rounded-full animate-spin"></span>조회 중</span>`;
          meaningHtml = spin;
          phoneticHtml = `<span class="text-slate-600 text-[11px]">...</span>`;
          exampleHtml = `<span class="text-slate-600 text-[11px]">...</span>`;
        } else if (item.status === 'failed') {
          meaningHtml = `<span class="text-amber-300/80 text-xs">${escapeHtml(item.meaning || '조회 실패')}</span>`;
          phoneticHtml = `<span class="text-slate-500 text-[11px]">-</span>`;
          exampleHtml = `<span class="text-slate-500 text-[11px]">-</span>`;
        } else {
          meaningHtml = `<span class="text-slate-100 select-text">${escapeHtml(item.meaning || '사전 뜻 없음')}</span>`;
          const ph = item.phonetic ? `<div class="font-mono text-[11px] text-emerald-300 select-text">${escapeHtml(item.phonetic)}</div>` : `<div class="text-[11px] text-slate-500">기호 미제공</div>`;
          const ac = `<div class="mt-0.5 flex items-center gap-0.5 flex-wrap">${renderAccentBadgesHtml(item.accentText)}</div>`;
          phoneticHtml = ph + ac;
          exampleHtml = item.example
            ? `<span class="text-slate-300 italic text-xs select-text">${escapeHtml(item.example)}</span>`
            : `<span class="text-slate-500 text-xs">용례 없음</span>`;
        }

        const tr = document.createElement('tr');
        tr.className = 'group hover:bg-slate-800/50 transition';
        tr.innerHTML = `
          <td class="sticky left-0 z-10 bg-slate-900 group-hover:bg-slate-800/95 border-r border-slate-800/80 py-2.5 px-3 whitespace-nowrap">
            <div class="flex items-center gap-1.5">
              <button type="button" data-play-word="${escapeAttr(item.word)}" data-play-audio="${escapeAttr(item.audioUrl || '')}" class="play-btn w-6 h-6 shrink-0 rounded-full bg-cyan-500/20 hover:bg-cyan-500/40 border border-cyan-500/40 text-cyan-300 flex items-center justify-center text-[10px] transition" title="발음 듣기">▶</button>
              <span class="font-mono font-semibold text-cyan-300 select-text">${escapeHtml(item.word)}</span>
            </div>
          </td>
          <td class="py-2.5 px-3 whitespace-nowrap">${phoneticHtml}</td>
          <td class="py-2.5 px-2 text-center whitespace-nowrap">
            <span class="inline-flex items-center justify-center w-6 h-6 rounded-md border text-xs font-mono font-bold ${lvCls}">${item.level}</span>
          </td>
          <td class="py-2.5 px-2 text-center font-mono text-slate-400 whitespace-nowrap">${item.count}</td>
          <td class="py-2.5 px-3.5 max-w-[340px] whitespace-normal">${meaningHtml}</td>
          <td class="py-2.5 px-3.5 max-w-[320px] whitespace-normal">${exampleHtml}</td>
          <td class="py-2.5 px-2.5 text-center whitespace-nowrap">
            <button type="button" data-del="${escapeAttr(item.word)}" class="del-btn text-slate-500 hover:text-rose-400 font-bold px-2 py-0.5 rounded transition" title="삭제">✕</button>
          </td>
        `;
        els.vocabTableBody.appendChild(tr);
      });

      els.vocabTableBody.querySelectorAll('.play-btn').forEach(btn => {
        btn.addEventListener('click', (e) => {
          playWordAudio(e.currentTarget.dataset.playWord, e.currentTarget.dataset.playAudio);
        });
      });

      els.vocabTableBody.querySelectorAll('.del-btn').forEach(btn => {
        btn.addEventListener('click', (e) => {
          vocabList = vocabList.filter(v => v.word !== e.currentTarget.dataset.del);
          updateTabBadges();
          renderTable();
        });
      });
    }

    els.addWordForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      const raw = els.newWordInput.value.trim().replace(/[^A-Za-z]/g, '');
      if (!raw) return showToast('추가할 영어 단어를 입력해 주세요.');
      if (els.removeTyposChk.checked && isLikelyOcrTypo(raw)) return showToast('철자 오류로 보이는 단어는 추가할 수 없습니다.');

      const word = els.lowercaseChk.checked ? raw.toLowerCase() : raw;
      const existing = vocabList.find(v => v.word.toLowerCase() === word.toLowerCase());
      if (existing) {
        existing.count += 1;
        els.newWordInput.value = '';
        renderTable();
        return showToast(`'${word}' 빈도가 증가했습니다.`);
      }

      const entry = {
        word, count: 1, order: vocabList.length, level: estimateWordLevel(word),
        phonetic: '', accentText: '', audioUrl: '', meaning: '', example: '', verified: null, status: 'loading'
      };
      vocabList.push(entry);
      els.newWordInput.value = '';
      updateTabBadges();
      renderTable();

      const info = await lookupWordFull(word);
      if (!info.networkError && !info.valid && els.removeTyposChk.checked) {
        vocabList = vocabList.filter(v => v.word !== word);
        updateTabBadges();
        renderTable();
        return showToast(`'${word}'은(는) 사전에 없는 오타로 판단되어 제외되었습니다.`);
      }
      entry.verified = info.valid;
      entry.level = estimateWordLevel(word, info.freq);
      entry.phonetic = info.phonetic;
      entry.accentText = info.accentText;
      entry.audioUrl = info.audioUrl;
      entry.meaning = info.meaning;
      entry.example = info.example;
      entry.status = info.networkError ? 'failed' : 'done';
      renderTable();
      showToast(`'${word}' 추가 및 발음기호·뜻·용례 연동 완료!`);
    });

    function getDateParts(now = new Date()) {
      const pad = (n) => String(n).padStart(2, '0');
      const dateStr = `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
      const timeStr = `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}`;
      return { dateStr, timeStr, createdAt: `${dateStr} ${timeStr}` };
    }

    function sanitizeTxtField(val) {
      return String(val ?? '').replace(/[\r\n\t]+/g, ' ').replace(/\|/g, '¦').trim() || '-';
    }

    function buildVocaTxtContent(list, filename, createdAt) {
      const lines = [
        '# 추출단어장',
        `# 생성일시: ${createdAt}`,
        `# 파일명: ${filename}`,
        `# 단어수: ${list.length}`,
        '# 형식: 번호. [Lv.난이도] 단어 | 발음기호 | 강세표시 | 오디오URL | 뜻 | 용례 | 빈도',
        '-'.repeat(60)
      ];
      list.forEach((v, i) => {
        lines.push(
          `${i + 1}. [Lv.${v.level}] ${sanitizeTxtField(v.word)} | ${sanitizeTxtField(v.phonetic)} | ${sanitizeTxtField(v.accentText)} | ${sanitizeTxtField(v.audioUrl)} | ${sanitizeTxtField(v.meaning)} | ${sanitizeTxtField(v.example)} | ${v.count}`
        );
      });
      return lines.join('\n') + '\n';
    }

    function getNextLocalSequenceFilename(dateStr) {
      const key = `voca_save_seq_${dateStr}`;
      const current = parseInt(localStorage.getItem(key) || '0', 10);
      const filename = current === 0 ? `${dateStr}.txt` : `${dateStr}_${current}.txt`;
      localStorage.setItem(key, String(current + 1));
      return filename;
    }

    async function saveTxtToVocaFolder() {
      const list = getFilteredVocabList();
      if (list.length === 0) return showToast('저장할 단어가 없습니다.');

      const { dateStr, createdAt } = getDateParts();

      // 1순위: Python 로컬 서버 API (./voca 폴더 직접 쓰기 + 실제 파일 존재 기준 일련번호 부여)
      try {
        const res = await fetch(`${API_BASE}/api/voca/save`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ date: dateStr, words: list })
        });
        if (res.ok) {
          const data = await res.json();
          if (data.ok) {
            serverAvailable = true;
            els.saveModeBadge.textContent = '저장: ./voca 서버 자동저장';
            els.saveModeBadge.className = 'px-2 py-0.5 rounded-full bg-emerald-500/15 border border-emerald-500/40 text-[10px] text-emerald-300';
            showToast(`저장 완료: ./voca/${data.filename}`);
            return;
          }
        }
      } catch {}

      // 2순위: 브라우저 File System Access API (사용자가 voca 폴더를 선택해 직접 저장)
      if (typeof window.showDirectoryPicker === 'function') {
        try {
          if (!savedVocaDirHandle) {
            showToast('저장할 voca 폴더를 선택해 주세요.');
            savedVocaDirHandle = await window.showDirectoryPicker({ mode: 'readwrite' });
          }
          const existingNames = new Set();
          for await (const [name] of savedVocaDirHandle.entries()) existingNames.add(name);
          let filename = `${dateStr}.txt`;
          let seq = 1;
          while (existingNames.has(filename)) {
            filename = `${dateStr}_${seq}.txt`;
            seq++;
          }
          const content = buildVocaTxtContent(list, filename, createdAt);
          const fileHandle = await savedVocaDirHandle.getFileHandle(filename, { create: true });
          const writable = await fileHandle.createWritable();
          await writable.write(content);
          await writable.close();
          showToast(`폴더 직접 저장 완료: ${savedVocaDirHandle.name}/${filename}`);
          return;
        } catch (err) {
          if (err && err.name === 'AbortError') {
            return showToast('폴더 선택이 취소되었습니다.');
          }
          savedVocaDirHandle = null;
        }
      }

      // 3순위: 일반 브라우저 다운로드 폴백 (날짜별 일련번호 부여)
      const filename = getNextLocalSequenceFilename(dateStr);
      const content = buildVocaTxtContent(list, filename, createdAt);
      downloadFile(content, filename, 'text/plain;charset=utf-8', `'${filename}' 다운로드됨 (./voca 폴더에 넣어주세요)`);
    }

    els.copyWordsBtn.addEventListener('click', async () => {
      const list = getFilteredVocabList();
      if (list.length === 0) return showToast('복사할 단어가 없습니다.');
      const text = list.map(v => `[Lv.${v.level}] ${v.word} ${v.phonetic || ''} (${v.accentText || '-'}) - ${v.meaning} | 예문: ${v.example || '-'}`).join('\n');
      try {
        await navigator.clipboard.writeText(text);
        showToast('추출단어장(발음·뜻·용례 포함)을 복사했습니다.');
      } catch { showToast('클립보드 복사에 실패했습니다.'); }
    });

    els.exportTxtBtn.addEventListener('click', saveTxtToVocaFolder);

    els.exportCsvBtn.addEventListener('click', () => {
      const list = getFilteredVocabList();
      if (list.length === 0) return showToast('저장할 단어가 없습니다.');
      const { dateStr } = getDateParts();
      const rows = [['번호', '영어단어', '발음기호', '강세표시', '난이도', '빈도', '뜻', '용례']];
      const q = (s) => `"${String(s || '').replace(/"/g, '""')}"`;
      list.forEach((v, i) => {
        rows.push([i + 1, v.word, q(v.phonetic), q(v.accentText), v.level, v.count, q(v.meaning), q(v.example)]);
      });
      downloadFile('\uFEFF' + rows.map(r => r.join(',')).join('\n'), `${dateStr}_vocab.csv`, 'text/csv;charset=utf-8');
    });

    function downloadFile(content, filename, mimeType, customToast = null) {
      const blob = new Blob([content], { type: mimeType });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url; a.download = filename;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
      showToast(customToast || `'${filename}' 저장 완료!`);
    }

    function escapeHtml(str) {
      return String(str ?? '').replace(/[&<>"']/g, s => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[s]));
    }
    function escapeAttr(str) { return escapeHtml(str); }
  </script>
</body>
</html>
'''

with open("vocavoca_4.html", "w", encoding="utf-8") as f:
    f.write(vocavoca_4_html)

# 기본 구조 무결성 체크
assert vocavoca_4_html.count("<script") == vocavoca_4_html.count("</script>")
assert "추출단어장" in vocavoca_4_html
assert 'href="voca.html"' in vocavoca_4_html
assert "/api/voca/save" in vocavoca_4_html
assert "searchVocabInput" in vocavoca_4_html
print("vocavoca_4.html saved OK! bytes:", len(vocavoca_4_html.encode("utf-8")))


```

```text
vocavoca_4.html saved OK! bytes: 129485


```

```python
import os
print("vocavoca_4.html chars:", len(open("vocavoca_4.html", encoding="utf-8").read()), "bytes:", os.path.getsize("vocavoca_4.html"))

voca_html = r'''<!DOCTYPE html>
<html lang="ko" class="dark">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <title>종합 단어장 (VOCA Archive) - 달력 · 일/주/월/년간 · 발음 · 기출</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <link rel="preconnect" href="https://fonts.googleapis.com" />
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin />
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&family=Noto+Sans+KR:wght@400;500;600;700&display=swap" rel="stylesheet" />
  <script>
    tailwind.config = {
      darkMode: 'class',
      theme: {
        extend: {
          fontFamily: {
            sans: ['"Noto Sans KR"', 'Inter', 'system-ui', 'sans-serif'],
            mono: ['"JetBrains Mono"', 'monospace'],
          }
        }
      }
    };
  </script>
  <style>
    * { box-sizing: border-box; -webkit-tap-highlight-color: transparent; }
    html, body {
      margin: 0; padding: 0;
      background-color: #090d16;
      color: #f1f5f9;
      font-family: 'Noto Sans KR', 'Inter', system-ui, sans-serif;
      min-height: 100dvh;
    }
    .table-scroll {
      -webkit-overflow-scrolling: touch;
      scrollbar-color: #334155 #0f172a;
      scrollbar-width: thin;
    }
    .table-scroll::-webkit-scrollbar { height: 8px; width: 8px; }
    .table-scroll::-webkit-scrollbar-track { background: #0f172a; }
    .table-scroll::-webkit-scrollbar-thumb { background: #334155; border-radius: 999px; }

    @keyframes rowFlash {
      0%, 100% { background-color: rgba(245, 158, 11, 0.08); }
      30%, 70% { background-color: rgba(245, 158, 11, 0.34); }
    }
    .row-highlight {
      animation: rowFlash 1.1s ease-in-out 3;
      outline: 2px solid rgba(251, 191, 36, 0.8);
      outline-offset: -2px;
    }

    .print-only { display: none; }

    /* PDF 저장 및 인쇄 최적화 */
    @media print {
      @page {
        size: A4 landscape;
        margin: 10mm;
      }
      html, body {
        background: #ffffff !important;
        color: #0f172a !important;
        font-size: 10.5px !important;
        min-height: auto !important;
      }
      .no-print { display: none !important; }
      .print-only { display: block !important; }

      /* 기출 팝업 전용 인쇄 모드 */
      body.print-exam-only main,
      body.print-exam-only header,
      body.print-exam-only #dupModal {
        display: none !important;
      }
      body.print-exam-only #examModal {
        position: static !important;
        display: block !important;
        background: #ffffff !important;
        padding: 0 !important;
      }
      body.print-exam-only #examModal > div {
        max-width: 100% !important;
        max-height: none !important;
        border: 1px solid #cbd5e1 !important;
        box-shadow: none !important;
        background: #ffffff !important;
        color: #0f172a !important;
      }

      /* 다크 배경 -> 화이트 테마 인쇄 변환 */
      .print-card,
      main, section, .bg-slate-900, .bg-slate-950, .bg-slate-800 {
        background: #ffffff !important;
        color: #0f172a !important;
        border-color: #cbd5e1 !important;
        box-shadow: none !important;
      }
      .table-scroll {
        overflow: visible !important;
        max-height: none !important;
      }
      table {
        width: 100% !important;
        border-collapse: collapse !important;
        table-layout: auto !important;
      }
      thead { display: table-header-group !important; }
      tr { break-inside: avoid !important; page-break-inside: avoid !important; }
      th, td {
        border: 1px solid #cbd5e1 !important;
        color: #0f172a !important;
        background: #ffffff !important;
        padding: 5px 6px !important;
        position: static !important;
      }
      th {
        background: #f1f5f9 !important;
        font-weight: 700 !important;
      }
      .text-slate-100, .text-slate-200, .text-slate-300, .text-slate-400, .text-slate-500,
      .text-cyan-300, .text-emerald-300, .text-amber-300, .text-fuchsia-300, .text-rose-300, .text-sky-300 {
        color: #0f172a !important;
      }
      .accent-primary-chip {
        border: 1px solid #0f172a !important;
        background: #fef3c7 !important;
        color: #0f172a !important;
        font-weight: 700 !important;
      }
      .accent-secondary-chip {
        border: 1px solid #475569 !important;
        background: #e0f2fe !important;
        color: #0f172a !important;
      }
      .cal-cell {
        min-height: 76px !important;
        border: 1px solid #cbd5e1 !important;
        background: #ffffff !important;
      }
      .cal-file-pill {
        border: 1px solid #94a3b8 !important;
        background: #f1f5f9 !important;
        color: #0f172a !important;
      }
    }
  </style>
</head>
<body class="min-h-[100dvh] flex flex-col">

  <!-- 인쇄 전용 머리글 -->
  <div id="printHeader" class="print-only border-b-2 border-slate-800 pb-2 mb-3">
    <div style="display:flex; justify-content:space-between; align-items:flex-end;">
      <div>
        <h1 id="printTitle" style="font-size:18px; font-weight:700; margin:0; color:#0f172a;">종합 단어장</h1>
        <p id="printSubtitle" style="font-size:11px; color:#334155; margin:2px 0 0;">-</p>
      </div>
      <div style="text-align:right; font-size:10px; color:#475569;">
        <div id="printMeta">-</div>
        <div id="printDate">-</div>
      </div>
    </div>
  </div>

  <!-- 상단 고정 헤더 -->
  <header class="no-print sticky top-0 z-40 bg-slate-900/95 border-b border-slate-800 backdrop-blur-md">
    <div class="max-w-7xl mx-auto px-3 sm:px-4 pt-2.5 pb-2 flex flex-wrap items-center justify-between gap-2">
      <div class="flex items-center gap-2.5 min-w-0">
        <a href="vocavoca_4.html" class="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-slate-200 text-[11px] sm:text-xs font-semibold transition shrink-0" title="추출단어장 (vocavoca_4.html)로 돌아가기">
          ← 추출단어장
        </a>
        <div class="w-8 h-8 shrink-0 rounded-xl bg-gradient-to-br from-emerald-500 to-teal-600 flex items-center justify-center text-white font-bold text-xs shadow-lg shadow-emerald-500/20">
          V
        </div>
        <div class="min-w-0">
          <h1 class="text-sm sm:text-base font-bold text-white leading-tight truncate">종합 단어장 (VOCA Archive)</h1>
          <p class="text-[10px] sm:text-[11px] text-slate-400 truncate">./voca 폴더 · 달력 · 일/주/월/년간 · 중복 이동 · 발음/액센트 · 기출 팝업</p>
        </div>
      </div>

      <div class="flex flex-wrap items-center gap-1.5 shrink-0">
        <span id="connStatusBadge" class="px-2 py-1 rounded-lg bg-slate-800 border border-slate-700 text-[10px] sm:text-[11px] text-slate-300">연결 확인 중...</span>
        <button id="refreshBtn" type="button" class="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-cyan-300 text-[11px] sm:text-xs font-semibold transition">
          새로고침
        </button>
        <button id="pickFolderBtn" type="button" class="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-amber-300 text-[11px] sm:text-xs font-semibold transition" title="로컬 ./voca 폴더 직접 열기 (서버 미실행 시 사용)">
          ./voca 폴더 열기
        </button>
        <input id="fallbackDirInput" type="file" webkitdirectory directory multiple accept=".txt" class="hidden" />
        <button id="printPdfBtn" type="button" class="px-3 py-1.5 rounded-lg bg-gradient-to-r from-indigo-600 to-cyan-600 hover:from-indigo-500 hover:to-cyan-500 text-white text-[11px] sm:text-xs font-bold shadow transition">
          PDF 저장 · 인쇄
        </button>
      </div>
    </div>

    <!-- 메인 뷰 탭 -->
    <nav class="max-w-7xl mx-auto px-3 sm:px-4 pb-2">
      <div class="grid grid-cols-3 gap-1.5 bg-slate-950/90 p-1 rounded-xl border border-slate-800">
        <button id="navCalendarBtn" type="button" data-view="calendar" class="nav-btn py-2 px-2 rounded-lg text-xs font-bold bg-gradient-to-r from-emerald-600 to-teal-600 text-white shadow transition">
          📅 달력 보기
        </button>
        <button id="navVocabBtn" type="button" data-view="vocab" class="nav-btn py-2 px-2 rounded-lg text-xs font-semibold text-slate-400 hover:text-white hover:bg-slate-800/70 transition">
          📚 종합 단어장
        </button>
        <button id="navExamBtn" type="button" data-view="exam" class="nav-btn py-2 px-2 rounded-lg text-xs font-semibold text-slate-400 hover:text-white hover:bg-slate-800/70 transition">
          📝 기출 관리
          <span id="navExamCount" class="ml-1 px-1.5 rounded-full bg-slate-800 text-[10px] font-mono text-fuchsia-300">0</span>
        </button>
      </div>
    </nav>
  </header>

  <main class="flex-1 max-w-7xl w-full mx-auto px-3 sm:px-4 py-3 sm:py-4 flex flex-col gap-3">

    <!-- 서버 미연결/데이터 없음 안내 배너 -->
    <div id="emptyStateBanner" class="no-print hidden bg-amber-500/10 border border-amber-500/40 rounded-2xl p-4 flex flex-wrap items-center justify-between gap-3">
      <div class="text-xs sm:text-sm text-amber-200 leading-relaxed">
        <strong class="block text-amber-100 mb-0.5">아직 불러온 단어장 파일이 없습니다.</strong>
        <code class="px-1 py-0.5 rounded bg-slate-900 text-cyan-300 text-[11px]">python voca_server.py</code> 를 실행한 뒤 새로고침하거나,
        오른쪽 <strong>./voca 폴더 열기</strong> 버튼으로 저장된 txt 파일이 있는 폴더를 직접 선택하세요.
      </div>
      <button id="bannerPickBtn" type="button" class="px-3.5 py-2 rounded-xl bg-amber-500 hover:bg-amber-400 text-slate-950 text-xs font-bold transition shrink-0">
        ./voca 폴더 선택하기
      </button>
    </div>

    <!-- ===================================== -->
    <!-- 뷰 1: 달력 보기 -->
    <!-- ===================================== -->
    <section id="viewCalendar" class="flex flex-col gap-3">
      <div class="print-card bg-slate-900 border border-slate-800 rounded-2xl p-3 sm:p-4 flex flex-col gap-3">
        <div class="no-print flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-1.5">
            <button id="calPrevBtn" type="button" class="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-white border border-slate-700 text-xs font-bold">◀</button>
            <h2 id="calMonthLabel" class="text-base sm:text-lg font-bold text-white min-w-[130px] text-center">2026년 12월</h2>
            <button id="calNextBtn" type="button" class="px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-white border border-slate-700 text-xs font-bold">▶</button>
            <button id="calTodayBtn" type="button" class="ml-1 px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 text-cyan-300 border border-slate-700 text-xs font-semibold">오늘</button>
          </div>

          <div class="flex flex-wrap items-center gap-2 text-[11px] text-slate-400">
            <span class="inline-flex items-center gap-1"><span class="w-2.5 h-2.5 rounded bg-emerald-500/70"></span>단어장 txt 링크</span>
            <span class="inline-flex items-center gap-1"><span class="w-2.5 h-2.5 rounded bg-fuchsia-500/70"></span>기출 파일</span>
          </div>
        </div>

        <!-- 달력 통계 -->
        <div class="grid grid-cols-2 sm:grid-cols-4 gap-2">
          <div class="bg-slate-950 border border-slate-800 rounded-xl px-3 py-2">
            <div class="text-[10px] text-slate-400">이달 학습일</div>
            <div id="calStatDays" class="text-lg font-bold font-mono text-emerald-300">0일</div>
          </div>
          <div class="bg-slate-950 border border-slate-800 rounded-xl px-3 py-2">
            <div class="text-[10px] text-slate-400">이달 파일 수</div>
            <div id="calStatFiles" class="text-lg font-bold font-mono text-cyan-300">0개</div>
          </div>
          <div class="bg-slate-950 border border-slate-800 rounded-xl px-3 py-2">
            <div class="text-[10px] text-slate-400">전체 고유 단어</div>
            <div id="calStatUnique" class="text-lg font-bold font-mono text-white">0개</div>
          </div>
          <div class="bg-slate-950 border border-slate-800 rounded-xl px-3 py-2">
            <div class="text-[10px] text-slate-400">중복 출현 단어</div>
            <div id="calStatDup" class="text-lg font-bold font-mono text-amber-300">0개</div>
          </div>
        </div>

        <!-- 요일 헤더 + 날짜 셀 -->
        <div class="grid grid-cols-7 gap-1 sm:gap-1.5 text-center text-[11px] font-bold">
          <div class="py-1.5 text-rose-400">일</div>
          <div class="py-1.5 text-slate-300">월</div>
          <div class="py-1.5 text-slate-300">화</div>
          <div class="py-1.5 text-slate-300">수</div>
          <div class="py-1.5 text-slate-300">목</div>
          <div class="py-1.5 text-slate-300">금</div>
          <div class="py-1.5 text-sky-400">토</div>
        </div>
        <div id="calendarGrid" class="grid grid-cols-7 gap-1 sm:gap-1.5"></div>
      </div>

      <!-- 전체 파일 목록 (최신순) -->
      <div class="print-card bg-slate-900 border border-slate-800 rounded-2xl p-3 sm:p-4">
        <div class="flex items-center justify-between gap-2 mb-2.5">
          <h3 class="text-sm font-bold text-white">./voca 저장 파일 전체 목록</h3>
          <span id="fileListCountBadge" class="text-[11px] font-mono text-slate-400">0개</span>
        </div>
        <div class="table-scroll overflow-x-auto max-h-[260px]">
          <table class="min-w-full text-left border-collapse text-xs">
            <thead class="sticky top-0 bg-slate-950 text-slate-400 border-b border-slate-800">
              <tr>
                <th class="py-2 px-3">파일명</th>
                <th class="py-2 px-3">날짜</th>
                <th class="py-2 px-3">생성일시</th>
                <th class="py-2 px-3 text-center">단어수</th>
                <th class="py-2 px-3 text-center">구분</th>
                <th class="no-print py-2 px-3 text-right">이동</th>
              </tr>
            </thead>
            <tbody id="allFilesTableBody" class="divide-y divide-slate-800/70"></tbody>
          </table>
        </div>
      </div>
    </section>

    <!-- ===================================== -->
    <!-- 뷰 2: 종합 단어장 (일간 / 주간 / 월간 / 년간 / 선택 파일) -->
    <!-- ===================================== -->
    <section id="viewVocab" class="hidden flex flex-col gap-3 flex-1 min-w-0">

      <div class="print-card bg-slate-900 border border-slate-800 rounded-2xl p-3 sm:p-4 flex flex-col gap-3">
        <!-- 분류 선택 바 -->
        <div class="no-print flex flex-wrap items-center justify-between gap-2">
          <div class="inline-flex flex-wrap bg-slate-950 p-1 rounded-xl border border-slate-800 gap-1">
            <button type="button" data-scope="daily" class="scope-btn px-3 py-1.5 rounded-lg text-xs font-semibold text-slate-400 hover:text-white transition">일간</button>
            <button type="button" data-scope="weekly" class="scope-btn px-3 py-1.5 rounded-lg text-xs font-semibold text-slate-400 hover:text-white transition">주간</button>
            <button type="button" data-scope="monthly" class="scope-btn px-3 py-1.5 rounded-lg text-xs font-semibold text-slate-400 hover:text-white transition">월간</button>
            <button type="button" data-scope="yearly" class="scope-btn px-3 py-1.5 rounded-lg text-xs font-semibold text-slate-400 hover:text-white transition">년간</button>
            <button type="button" data-scope="all" class="scope-btn px-3 py-1.5 rounded-lg text-xs font-semibold text-slate-400 hover:text-white transition">전체</button>
            <button id="scopeFileBtn" type="button" data-scope="file" class="scope-btn hidden px-3 py-1.5 rounded-lg text-xs font-bold bg-amber-500/20 text-amber-200 border border-amber-500/40 transition">선택 파일</button>
          </div>

          <div class="flex flex-wrap items-center gap-1.5">
            <div id="periodControls" class="flex items-center gap-1">
              <button id="periodPrevBtn" type="button" class="px-2 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-bold">◀</button>
              <input id="periodDateInput" type="date" class="px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-xs text-white focus:outline-none focus:border-cyan-500" />
              <input id="periodMonthInput" type="month" class="hidden px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-xs text-white focus:outline-none focus:border-cyan-500" />
              <input id="periodYearInput" type="number" min="2020" max="2099" class="hidden w-20 px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-xs font-mono text-white focus:outline-none focus:border-cyan-500" />
              <button id="periodNextBtn" type="button" class="px-2 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-xs font-bold">▶</button>
            </div>
            <button id="backToCalBtn" type="button" class="hidden px-2.5 py-1.5 rounded-lg bg-slate-800 hover:bg-slate-700 border border-slate-700 text-emerald-300 text-xs font-semibold">← 달력으로</button>
          </div>
        </div>

        <!-- 현재 범위 헤더 & 통계 -->
        <div class="flex flex-wrap items-center justify-between gap-2 border-t border-slate-800 pt-2.5">
          <div>
            <h2 id="vocabScopeTitle" class="text-sm sm:text-base font-bold text-white">전체 종합 단어장</h2>
            <p id="vocabScopeSubtitle" class="text-[11px] text-slate-400 mt-0.5">-</p>
          </div>
          <div class="flex flex-wrap items-center gap-1.5 text-[11px] font-mono">
            <span id="statShownWords" class="px-2 py-1 rounded-lg bg-cyan-500/15 border border-cyan-500/30 text-cyan-300">단어 0</span>
            <span id="statSourceFiles" class="px-2 py-1 rounded-lg bg-slate-800 border border-slate-700 text-slate-200">파일 0</span>
            <span id="statDupWords" class="px-2 py-1 rounded-lg bg-amber-500/15 border border-amber-500/30 text-amber-300">중복 0</span>
            <span id="statExamWords" class="px-2 py-1 rounded-lg bg-fuchsia-500/15 border border-fuchsia-500/30 text-fuchsia-300">기출보유 0</span>
          </div>
        </div>

        <!-- 검색 & 필터 & 억양 & 기출 수집 -->
        <div class="no-print flex flex-wrap items-center gap-2 border-t border-slate-800 pt-2.5">
          <div class="relative flex-1 min-w-[200px]">
            <input id="vocaSearchInput" type="search" placeholder="단어, 발음기호, 뜻, 용례 통합 검색..." class="w-full px-3 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-xs text-white placeholder-slate-500 focus:outline-none focus:border-cyan-500" />
          </div>

          <select id="vocaLevelFilter" class="px-2 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-xs text-white">
            <option value="all">전체 난이도</option>
            <option value="1">Lv.1 기초</option>
            <option value="2">Lv.2 초급</option>
            <option value="3">Lv.3 중급</option>
            <option value="4">Lv.4 고급</option>
            <option value="5">Lv.5 최상</option>
          </select>

          <select id="vocaSortSelect" class="px-2 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-xs text-white">
            <option value="dupDesc" selected>중복 많은순</option>
            <option value="levelDesc">난이도 높은순</option>
            <option value="levelAsc">난이도 낮은순</option>
            <option value="freqDesc">빈도 많은순</option>
            <option value="alpha">알파벳순</option>
            <option value="latest">최신순</option>
          </select>

          <select id="ttsAccentSelect" title="TTS 폴백 발음 억양" class="px-2 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-xs text-cyan-300">
            <option value="en-US">발음 US</option>
            <option value="en-GB">발음 UK</option>
          </select>

          <label class="flex items-center gap-1 text-xs text-amber-300 cursor-pointer whitespace-nowrap">
            <input id="onlyDupChk" type="checkbox" class="accent-amber-500 w-3.5 h-3.5" />
            <span>중복만</span>
          </label>
          <label class="flex items-center gap-1 text-xs text-fuchsia-300 cursor-pointer whitespace-nowrap">
            <input id="onlyExamChk" type="checkbox" class="accent-fuchsia-500 w-3.5 h-3.5" />
            <span>기출만</span>
          </label>

          <button id="crawlVisibleBtn" type="button" class="px-2.5 py-1.5 rounded-lg bg-fuchsia-600/30 hover:bg-fuchsia-600/50 border border-fuchsia-400/50 text-fuchsia-200 text-xs font-bold transition whitespace-nowrap" title="현재 화면 단어들의 기출 문제를 검색·크롤링해 ./voca/기출_날짜.txt 로 저장">
            기출 자동 수집
          </button>
        </div>
      </div>

      <!-- 단어장 테이블 -->
      <div class="print-card bg-slate-900 border border-slate-800 rounded-2xl overflow-hidden flex-1 flex flex-col min-h-[360px]">
        <div class="table-scroll overflow-x-auto overflow-y-auto flex-1 max-h-[68dvh]">
          <table class="min-w-full w-max text-left border-collapse text-xs sm:text-sm">
            <thead class="sticky top-0 bg-slate-950 text-slate-400 border-b border-slate-800 z-20">
              <tr>
                <th class="sticky left-0 z-30 bg-slate-950 py-2.5 px-3 border-r border-slate-800/80 whitespace-nowrap">단어 · 중복 표시</th>
                <th class="py-2.5 px-3 whitespace-nowrap">발음 · 재생</th>
                <th class="py-2.5 px-3 whitespace-nowrap">액센트 (강세)</th>
                <th class="py-2.5 px-2 text-center whitespace-nowrap">Lv</th>
                <th class="py-2.5 px-3.5 whitespace-nowrap">뜻</th>
                <th class="py-2.5 px-3.5 whitespace-nowrap">용례</th>
                <th class="py-2.5 px-2 text-center whitespace-nowrap">빈도</th>
                <th class="no-print py-2.5 px-2.5 text-center whitespace-nowrap">기출 문제</th>
              </tr>
            </thead>
            <tbody id="vocaTableBody" class="divide-y divide-slate-800/70">
              <tr>
                <td colspan="8" class="py-16 px-4 text-center text-slate-500 whitespace-normal">
                  ./voca 폴더의 단어장 파일을 불러오면 여기에 종합 단어장이 표시됩니다.
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </section>

    <!-- ===================================== -->
    <!-- 뷰 3: 기출 관리 & 크롤링 -->
    <!-- ===================================== -->
    <section id="viewExam" class="hidden flex flex-col gap-3">
      <div class="bg-slate-900 border border-slate-800 rounded-2xl p-4 flex flex-col gap-3">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 class="text-sm sm:text-base font-bold text-white">기출 문제 크롤러 · 아카이브 (./voca/기출_YYYY-MM-DD.txt)</h2>
            <p class="text-[11px] text-slate-400 mt-0.5">
              Python 서버(<code class="text-cyan-300">voca_server.py</code>)가 공개 검색/설정 사이트를 크롤링하여 실제 수집된 자료만 저장합니다. 자료가 없는 단어는 버튼이 비활성화됩니다.
            </p>
          </div>
          <button id="crawlAllMissingBtn" type="button" class="px-3.5 py-2 rounded-xl bg-gradient-to-r from-fuchsia-600 to-indigo-600 hover:from-fuchsia-500 hover:to-indigo-500 text-white text-xs font-bold shadow transition">
            기출 미수집 단어 크롤링 (최대 25개)
          </button>
        </div>

        <div class="flex flex-wrap items-center gap-2 border-t border-slate-800 pt-3">
          <input id="manualCrawlWordsInput" type="text" placeholder="특정 단어만 기출 크롤링 (쉼표 구분, 예: resilient, ubiquitous)" class="flex-1 min-w-[220px] px-3 py-2 rounded-lg bg-slate-950 border border-slate-700 text-xs text-white focus:outline-none focus:border-fuchsia-500" />
          <button id="manualCrawlBtn" type="button" class="px-3.5 py-2 rounded-lg bg-fuchsia-600 hover:bg-fuchsia-500 text-white text-xs font-bold transition">선택 단어 수집</button>
        </div>

        <div id="crawlStatusBox" class="hidden rounded-xl bg-slate-950 border border-fuchsia-500/40 p-3 text-xs text-slate-200 max-h-[220px] overflow-y-auto font-mono whitespace-pre-wrap"></div>
      </div>

      <!-- 수집된 기출 파일 및 수동 등록 -->
      <div class="grid grid-cols-1 lg:grid-cols-2 gap-3">
        <div class="bg-slate-900 border border-slate-800 rounded-2xl p-4">
          <h3 class="text-sm font-bold text-white mb-2">저장된 기출 파일 목록</h3>
          <div id="examFilesList" class="flex flex-col gap-2 text-xs text-slate-300">
            <div class="text-slate-500 py-6 text-center">저장된 기출_*.txt 파일이 없습니다.</div>
          </div>
        </div>

        <div class="bg-slate-900 border border-slate-800 rounded-2xl p-4">
          <h3 class="text-sm font-bold text-white mb-2">기출 문항 직접 등록 (기출_날짜.txt 병합 저장)</h3>
          <form id="manualExamForm" class="flex flex-col gap-2 text-xs">
            <div class="grid grid-cols-2 gap-2">
              <input id="mExamWord" type="text" required placeholder="영어 단어 (필수)" class="px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-white focus:outline-none focus:border-fuchsia-500" />
              <input id="mExamSource" type="text" placeholder="출처 (예: 2025 수능 영어)" class="px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-white focus:outline-none focus:border-fuchsia-500" />
            </div>
            <input id="mExamTitle" type="text" placeholder="제목 (예: 빈칸 추론 31번)" class="px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-white focus:outline-none focus:border-fuchsia-500" />
            <input id="mExamUrl" type="url" placeholder="원문 URL (선택)" class="px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-white focus:outline-none focus:border-fuchsia-500" />
            <textarea id="mExamQuestion" rows="3" required placeholder="기출 문항 지문 및 선택지 (필수)" class="px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-white focus:outline-none focus:border-fuchsia-500 resize-y"></textarea>
            <input id="mExamAnswer" type="text" placeholder="정답 / 해설 (선택)" class="px-2.5 py-1.5 rounded-lg bg-slate-950 border border-slate-700 text-white focus:outline-none focus:border-fuchsia-500" />
            <button type="submit" class="py-2 px-3 rounded-lg bg-emerald-600 hover:bg-emerald-500 text-white font-bold transition">./voca/기출_오늘날짜.txt에 저장</button>
          </form>
        </div>
      </div>
    </section>
  </main>

  <!-- 팝업 1: 중복 출현 날짜·파일 이동 모달 -->
  <div id="dupModal" class="no-print hidden fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-3">
    <div class="bg-slate-900 border border-amber-500/50 rounded-2xl w-full max-w-lg max-h-[82dvh] flex flex-col shadow-2xl overflow-hidden">
      <div class="flex items-center justify-between px-4 py-3 border-b border-slate-800 bg-slate-950">
        <div>
          <h3 class="text-sm sm:text-base font-bold text-amber-300 flex items-center gap-1.5">
            <span>🔁</span><span id="dupModalWord">-</span><span class="text-slate-400 font-normal text-xs">중복 출현 목록</span>
          </h3>
          <p id="dupModalSub" class="text-[11px] text-slate-400 mt-0.5">-</p>
        </div>
        <button id="closeDupModalBtn" type="button" class="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-bold">닫기</button>
      </div>
      <div id="dupModalBody" class="p-3 overflow-y-auto flex flex-col gap-2"></div>
    </div>
  </div>

  <!-- 팝업 2: 기출 문제 보기 모달 -->
  <div id="examModal" class="hidden fixed inset-0 z-50 bg-black/75 backdrop-blur-sm flex items-center justify-center p-3">
    <div class="bg-slate-900 border border-fuchsia-500/50 rounded-2xl w-full max-w-3xl max-h-[88dvh] flex flex-col shadow-2xl overflow-hidden">
      <div class="flex items-center justify-between px-4 py-3 border-b border-slate-800 bg-slate-950">
        <div class="min-w-0">
          <h3 class="text-sm sm:text-base font-bold text-fuchsia-300 flex items-center gap-2 flex-wrap">
            <span>📝 기출 문제:</span>
            <span id="examModalWord" class="font-mono text-white">-</span>
            <span id="examModalPhonetic" class="font-mono text-xs text-emerald-300 font-normal"></span>
          </h3>
          <p id="examModalMeaning" class="text-[11px] text-slate-400 mt-0.5 truncate">-</p>
        </div>
        <div class="no-print flex items-center gap-1.5 shrink-0">
          <button id="printExamModalBtn" type="button" class="px-2.5 py-1 rounded-lg bg-indigo-600 hover:bg-indigo-500 text-white text-xs font-bold">기출 PDF 인쇄</button>
          <button id="closeExamModalBtn" type="button" class="px-2.5 py-1 rounded-lg bg-slate-800 hover:bg-slate-700 text-slate-300 text-xs font-bold">닫기</button>
        </div>
      </div>
      <div id="examModalBody" class="p-4 overflow-y-auto flex flex-col gap-3"></div>
    </div>
  </div>

  <!-- 토스트 -->
  <div id="toast" class="no-print fixed bottom-5 left-1/2 -translate-x-1/2 max-w-[90vw] px-4 py-2.5 rounded-xl bg-slate-800/95 border border-slate-700 text-xs font-medium text-white shadow-2xl opacity-0 pointer-events-none transition-all duration-300 z-[70] text-center"></div>

  <script>
    const API_BASE = location.protocol === 'file:' ? 'http://127.0.0.1:8000' : '';
    const LEVEL_BADGE_CLS = {
      1: 'bg-emerald-500/20 text-emerald-300 border-emerald-500/40',
      2: 'bg-sky-500/20 text-sky-300 border-sky-500/40',
      3: 'bg-amber-500/20 text-amber-300 border-amber-500/40',
      4: 'bg-orange-500/20 text-orange-300 border-orange-500/40',
      5: 'bg-rose-500/20 text-rose-300 border-rose-500/40'
    };

    // 전역 상태
    let serverMode = false;
    let vocaFilesData = [];       // [{ name, date, seq, createdAt, words: [...] }]
    let examFilesData = [];       // [{ name, date, count }]
    let examEntriesByWord = new Map(); // lowerWord -> [entries]
    let occurrencesByWord = new Map(); // lowerWord -> [{ file, date, seq, createdAt, count, level }]
    let currentView = 'calendar';
    let currentScope = 'all';     // daily | weekly | monthly | yearly | all | file
    let selectedFileName = '';
    let anchorDate = new Date();
    let calYear = anchorDate.getFullYear();
    let calMonth = anchorDate.getMonth(); // 0-indexed
    let pendingHighlightWord = '';
    let currentAudio = null;

    const els = {
      connStatusBadge: document.getElementById('connStatusBadge'),
      refreshBtn: document.getElementById('refreshBtn'),
      pickFolderBtn: document.getElementById('pickFolderBtn'),
      bannerPickBtn: document.getElementById('bannerPickBtn'),
      fallbackDirInput: document.getElementById('fallbackDirInput'),
      printPdfBtn: document.getElementById('printPdfBtn'),
      emptyStateBanner: document.getElementById('emptyStateBanner'),
      navCalendarBtn: document.getElementById('navCalendarBtn'),
      navVocabBtn: document.getElementById('navVocabBtn'),
      navExamBtn: document.getElementById('navExamBtn'),
      navExamCount: document.getElementById('navExamCount'),
      viewCalendar: document.getElementById('viewCalendar'),
      viewVocab: document.getElementById('viewVocab'),
      viewExam: document.getElementById('viewExam'),
      calPrevBtn: document.getElementById('calPrevBtn'),
      calNextBtn: document.getElementById('calNextBtn'),
      calTodayBtn: document.getElementById('calTodayBtn'),
      calMonthLabel: document.getElementById('calMonthLabel'),
      calStatDays: document.getElementById('calStatDays'),
      calStatFiles: document.getElementById('calStatFiles'),
      calStatUnique: document.getElementById('calStatUnique'),
      calStatDup: document.getElementById('calStatDup'),
      calendarGrid: document.getElementById('calendarGrid'),
      fileListCountBadge: document.getElementById('fileListCountBadge'),
      allFilesTableBody: document.getElementById('allFilesTableBody'),
      scopeFileBtn: document.getElementById('scopeFileBtn'),
      periodControls: document.getElementById('periodControls'),
      periodPrevBtn: document.getElementById('periodPrevBtn'),
      periodNextBtn: document.getElementById('periodNextBtn'),
      periodDateInput: document.getElementById('periodDateInput'),
      periodMonthInput: document.getElementById('periodMonthInput'),
      periodYearInput: document.getElementById('periodYearInput'),
      backToCalBtn: document.getElementById('backToCalBtn'),
      vocabScopeTitle: document.getElementById('vocabScopeTitle'),
      vocabScopeSubtitle: document.getElementById('vocabScopeSubtitle'),
      statShownWords: document.getElementById('statShownWords'),
      statSourceFiles: document.getElementById('statSourceFiles'),
      statDupWords: document.getElementById('statDupWords'),
      statExamWords: document.getElementById('statExamWords'),
      vocaSearchInput: document.getElementById('vocaSearchInput'),
      vocaLevelFilter: document.getElementById('vocaLevelFilter'),
      vocaSortSelect: document.getElementById('vocaSortSelect'),
      ttsAccentSelect: document.getElementById('ttsAccentSelect'),
      onlyDupChk: document.getElementById('onlyDupChk'),
      onlyExamChk: document.getElementById('onlyExamChk'),
      crawlVisibleBtn: document.getElementById('crawlVisibleBtn'),
      vocaTableBody: document.getElementById('vocaTableBody'),
      crawlAllMissingBtn: document.getElementById('crawlAllMissingBtn'),
      manualCrawlWordsInput: document.getElementById('manualCrawlWordsInput'),
      manualCrawlBtn: document.getElementById('manualCrawlBtn'),
      crawlStatusBox: document.getElementById('crawlStatusBox'),
      examFilesList: document.getElementById('examFilesList'),
      manualExamForm: document.getElementById('manualExamForm'),
      mExamWord: document.getElementById('mExamWord'),
      mExamSource: document.getElementById('mExamSource'),
      mExamTitle: document.getElementById('mExamTitle'),
      mExamUrl: document.getElementById('mExamUrl'),
      mExamQuestion: document.getElementById('mExamQuestion'),
      mExamAnswer: document.getElementById('mExamAnswer'),
      dupModal: document.getElementById('dupModal'),
      dupModalWord: document.getElementById('dupModalWord'),
      dupModalSub: document.getElementById('dupModalSub'),
      dupModalBody: document.getElementById('dupModalBody'),
      closeDupModalBtn: document.getElementById('closeDupModalBtn'),
      examModal: document.getElementById('examModal'),
      examModalWord: document.getElementById('examModalWord'),
      examModalPhonetic: document.getElementById('examModalPhonetic'),
      examModalMeaning: document.getElementById('examModalMeaning'),
      examModalBody: document.getElementById('examModalBody'),
      printExamModalBtn: document.getElementById('printExamModalBtn'),
      closeExamModalBtn: document.getElementById('closeExamModalBtn'),
      printTitle: document.getElementById('printTitle'),
      printSubtitle: document.getElementById('printSubtitle'),
      printMeta: document.getElementById('printMeta'),
      printDate: document.getElementById('printDate'),
      toast: document.getElementById('toast')
    };

    let toastTimer = null;
    function showToast(msg) {
      els.toast.textContent = msg;
      els.toast.classList.remove('opacity-0');
      clearTimeout(toastTimer);
      toastTimer = setTimeout(() => els.toast.classList.add('opacity-0'), 3500);
    }

    function escapeHtml(str) {
      return String(str ?? '').replace(/[&<>"']/g, s => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[s]));
    }
    function escapeAttr(str) { return escapeHtml(str); }

    function formatDateYMD(d) {
      const p = (n) => String(n).padStart(2, '0');
      return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
    }

    /* ============================
       1. TXT 파서 (추출단어장 신규/구 포맷 & 기출_YYYY-MM-DD.txt)
    ============================ */
    function cleanField(v) {
      const s = String(v ?? '').replace(/¦/g, '|').trim();
      return s === '-' ? '' : s;
    }

    function parseVocaTxt(text, filename, fallbackModified = '') {
      let createdAt = fallbackModified;
      let fileDate = '';
      let seq = 0;

      const nameMatch = filename.match(/^(\d{4}-\d{2}-\d{2})(?:_(\d+))?\.txt$/);
      if (nameMatch) {
        fileDate = nameMatch[1];
        seq = nameMatch[2] ? parseInt(nameMatch[2], 10) : 0;
      }

      const words = [];
      const lines = text.split(/\r?\n/);
      for (const rawLine of lines) {
        const line = rawLine.trim();
        if (!line) continue;
        if (line.startsWith('#')) {
          const dtM = line.match(/^#\s*생성일시\s*:\s*(\d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2}(?::\d{2})?)?)/);
          if (dtM) {
            createdAt = dtM[1];
            if (!fileDate) fileDate = dtM[1].slice(0, 10);
          }
          continue;
        }
        if (/^-{3,}$/.test(line)) continue;

        // 신규 파이프 포맷: 번호. [Lv.3] word | phonetic | accent | audioUrl | meaning | example | count
        if (line.includes('|')) {
          const m = line.match(/^(?:\d+\.\s*)?\[(?:Lv\.?)?(\d)\]\s*([^|]+)\|(.*)$/i);
          if (m) {
            const level = Math.max(1, Math.min(5, parseInt(m[1], 10) || 3));
            const word = m[2].trim();
            const rest = m[3].split('|');
            if (word) {
              const phonetic = cleanField(rest[0]);
              const accentText = cleanField(rest[1]) || deriveAccentText(phonetic);
              const audioUrl = cleanField(rest[2]);
              const meaning = cleanField(rest[3]);
              const example = cleanField(rest[4]);
              const count = parseInt(cleanField(rest[5]) || '1', 10) || 1;
              words.push({ word, lower: word.toLowerCase(), level, phonetic, accentText, audioUrl, meaning, example, count });
              continue;
            }
          }
        }

        // 구 포맷 호환: 1. [3] word : meaning (2) 또는 1. [Lv.3] word - meaning
        const legacy = line.match(/^(?:\d+\.\s*)?\[(?:Lv\.?)?(\d)\]\s*([A-Za-z\-]+)\s*[:\-]\s*(.+?)(?:\s*\((\d+)\))?$/i);
        if (legacy) {
          const word = legacy[2].trim();
          words.push({
            word, lower: word.toLowerCase(),
            level: Math.max(1, Math.min(5, parseInt(legacy[1], 10) || 3)),
            phonetic: '', accentText: '', audioUrl: '',
            meaning: cleanField(legacy[3]), example: '',
            count: parseInt(legacy[4] || '1', 10) || 1
          });
        }
      }

      if (!fileDate && createdAt && /^\d{4}-\d{2}-\d{2}/.test(createdAt)) {
        fileDate = createdAt.slice(0, 10);
      }
      if (!fileDate) fileDate = formatDateYMD(new Date());

      return { name: filename, date: fileDate, seq, createdAt: createdAt || fileDate, words };
    }

    function parseExamTxt(text, filename) {
      const entries = [];
      const blocks = text.split(/^===\s*$/m).map(b => b.trim()).filter(Boolean);
      for (const blk of blocks) {
        const lines = blk.split(/\r?\n/).filter(l => !l.trim().startsWith('#'));
        const rec = { file: filename };
        let key = '';
        for (const line of lines) {
          const m = line.match(/^(WORD|SOURCE|URL|TITLE|DATE|QUESTION|ANSWER)\s*:\s*(.*)$/);
          if (m) {
            key = m[1].toLowerCase();
            rec[key] = m[2].trim();
          } else if (key === 'question' || key === 'answer') {
            rec[key] = ((rec[key] || '') + '\n' + line).trim();
          }
        }
        if (rec.word && rec.question) entries.push(rec);
      }
      return entries;
    }

    function deriveAccentText(phonetic) {
      if (!phonetic) return '';
      const core = phonetic.replace(/^[\/\[\s]+|[\/\]\s]+$/g, '').trim();
      if (!core || (!core.includes('ˈ') && !core.includes('ˌ'))) return '';
      const parts = (core.includes('.') ? core.split('.') : core.split(/(?=[ˈˌ])/)).map(p => p.trim()).filter(Boolean);
      return parts.map(p => p.includes('ˈ') ? `[${p}]` : p.includes('ˌ') ? `(${p})` : p).join(' · ');
    }

    function renderAccentView(phonetic, accentText) {
      const txt = accentText || deriveAccentText(phonetic);
      if (!txt) {
        if (phonetic && !phonetic.includes('ˈ') && !phonetic.includes('ˌ')) {
          return `<span class="text-[11px] text-slate-400">단일 음절 / 기호 없음</span>`;
        }
        return `<span class="text-[11px] text-slate-500">강세 정보 없음</span>`;
      }
      if (!txt.includes('[') && !txt.includes('(')) {
        return `<span class="text-[11px] text-slate-400">${escapeHtml(txt)}</span>`;
      }
      const segments = txt.split(' · ');
      const chips = segments.map(seg => {
        if (seg.startsWith('[') && seg.endsWith(']')) {
          return `<span class="accent-primary-chip inline-flex flex-col items-center px-1.5 py-0.5 rounded bg-amber-500/20 border border-amber-400/60 text-amber-200 font-mono text-[11px] font-bold" title="주강세 (Primary Stress)">
            <span class="text-[8px] leading-none text-amber-300">●</span>
            <span>${escapeHtml(seg.slice(1, -1))}</span>
          </span>`;
        }
        if (seg.startsWith('(') && seg.endsWith(')')) {
          return `<span class="accent-secondary-chip inline-flex flex-col items-center px-1.5 py-0.5 rounded bg-sky-500/15 border border-sky-400/40 text-sky-200 font-mono text-[11px]" title="부강세 (Secondary Stress)">
            <span class="text-[8px] leading-none text-sky-300">◐</span>
            <span>${escapeHtml(seg.slice(1, -1))}</span>
          </span>`;
        }
        return `<span class="inline-flex flex-col items-center px-1 py-0.5 text-slate-400 font-mono text-[11px]">
          <span class="text-[8px] leading-none text-slate-600">·</span>
          <span>${escapeHtml(seg)}</span>
        </span>`;
      }).join('');
      return `<div class="flex items-end gap-1 flex-wrap">${chips}</div>`;
    }

    /* ============================
       2. 인덱스 구축 (중복 출현 · 기출 매칭)
    ============================ */
    function rebuildIndexes() {
      occurrencesByWord = new Map();
      // 정렬: 날짜 최신순, 파일 일련번호 오름차순
      vocaFilesData.sort((a, b) => b.date.localeCompare(a.date) || b.seq - a.seq || a.name.localeCompare(b.name));

      for (const fileObj of vocaFilesData) {
        for (const w of fileObj.words) {
          if (!occurrencesByWord.has(w.lower)) occurrencesByWord.set(w.lower, []);
          occurrencesByWord.get(w.lower).push({
            file: fileObj.name,
            date: fileObj.date,
            seq: fileObj.seq,
            createdAt: fileObj.createdAt,
            count: w.count,
            level: w.level,
            meaning: w.meaning,
            phonetic: w.phonetic
          });
        }
      }

      els.emptyStateBanner.classList.toggle('hidden', vocaFilesData.length > 0 || examFilesData.length > 0);
      els.navExamCount.textContent = Array.from(examEntriesByWord.values()).reduce((a, b) => a + b.length, 0);
    }

    function applyLoadedPayload(vFiles, eFiles, eEntries, modeLabel, isServer) {
      serverMode = isServer;
      vocaFilesData = vFiles;
      examFilesData = eFiles;
      examEntriesByWord = new Map();
      for (const e of eEntries) {
        const lw = String(e.word || '').trim().toLowerCase();
        if (!lw) continue;
        if (!examEntriesByWord.has(lw)) examEntriesByWord.set(lw, []);
        examEntriesByWord.get(lw).push(e);
      }

      els.connStatusBadge.textContent = modeLabel;
      els.connStatusBadge.className = isServer
        ? 'px-2 py-1 rounded-lg bg-emerald-500/15 border border-emerald-500/40 text-[10px] sm:text-[11px] text-emerald-300 font-semibold'
        : 'px-2 py-1 rounded-lg bg-amber-500/15 border border-amber-500/40 text-[10px] sm:text-[11px] text-amber-300 font-semibold';

      rebuildIndexes();
      renderAllViews();
    }

    async function loadFromServer({ silent = false } = {}) {
      try {
        const res = await fetch(`${API_BASE}/api/voca/all`);
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data = await res.json();
        if (!data.ok) throw new Error('응답 오류');

        const vFiles = (data.voca_files || []).map(f => parseVocaTxt(f.content || '', f.name, f.modified_at || ''));
        const eFiles = data.exam_files || [];
        const eEntries = data.exam_entries || [];
        applyLoadedPayload(vFiles, eFiles, eEntries, `서버 연결됨 (./voca · ${vFiles.length}개)`, true);
        if (!silent) showToast(`./voca 불러오기 완료 (단어장 ${vFiles.length}개, 기출파일 ${eFiles.length}개)`);
        return true;
      } catch {
        serverMode = false;
        els.connStatusBadge.textContent = '로컬 모드 (서버 미연결)';
        els.connStatusBadge.className = 'px-2 py-1 rounded-lg bg-slate-800 border border-slate-700 text-[10px] sm:text-[11px] text-amber-300';
        els.emptyStateBanner.classList.toggle('hidden', vocaFilesData.length > 0);
        return false;
      }
    }

    async function openLocalVocaFolder() {
      if (typeof window.showDirectoryPicker === 'function') {
        try {
          const dirHandle = await window.showDirectoryPicker({ mode: 'read' });
          const vFiles = [];
          const eFiles = [];
          const eEntries = [];

          for await (const [name, handle] of dirHandle.entries()) {
            if (handle.kind !== 'file' || !name.toLowerCase().endsWith('.txt')) continue;
            const file = await handle.getFile();
            const text = await file.text();
            const modStr = formatDateYMD(new Date(file.lastModified));
            if (name.startsWith('기출_')) {
              const parsed = parseExamTxt(text, name);
              eEntries.push(...parsed);
              const dm = name.match(/^기출_(\d{4}-\d{2}-\d{2})/);
              eFiles.push({ name, date: dm ? dm[1] : modStr, count: parsed.length });
            } else {
              vFiles.push(parseVocaTxt(text, name, modStr));
            }
          }
          applyLoadedPayload(vFiles, eFiles, eEntries, `로컬 폴더: ${dirHandle.name} (${vFiles.length}개)`, false);
          showToast(`'${dirHandle.name}' 폴더 로드 완료 (단어장 ${vFiles.length}개, 기출문항 ${eEntries.length}건)`);
          return;
        } catch (err) {
          if (err && err.name === 'AbortError') return;
        }
      }
      els.fallbackDirInput.click();
    }

    els.fallbackDirInput.addEventListener('change', async (e) => {
      const files = Array.from(e.target.files || []).filter(f => f.name.toLowerCase().endsWith('.txt'));
      if (files.length === 0) return showToast('선택한 폴더에 .txt 파일이 없습니다.');
      const vFiles = [];
      const eFiles = [];
      const eEntries = [];
      for (const f of files) {
        const text = await f.text();
        const modStr = formatDateYMD(new Date(f.lastModified));
        if (f.name.startsWith('기출_')) {
          const parsed = parseExamTxt(text, f.name);
          eEntries.push(...parsed);
          const dm = f.name.match(/^기출_(\d{4}-\d{2}-\d{2})/);
          eFiles.push({ name: f.name, date: dm ? dm[1] : modStr, count: parsed.length });
        } else {
          vFiles.push(parseVocaTxt(text, f.name, modStr));
        }
      }
      applyLoadedPayload(vFiles, eFiles, eEntries, `로컬 선택 (${vFiles.length}개)`, false);
      showToast(`폴더 로드 완료 (단어장 ${vFiles.length}개, 기출문항 ${eEntries.length}건)`);
      e.target.value = '';
    });

    els.refreshBtn.addEventListener('click', () => loadFromServer({ silent: false }));
    els.pickFolderBtn.addEventListener('click', openLocalVocaFolder);
    els.bannerPickBtn.addEventListener('click', openLocalVocaFolder);

    /* ============================
       3. 발음 듣기 (오디오 URL 우선 + TTS 폴백)
    ============================ */
    function playPronunciation(word, audioUrl = '') {
      if (currentAudio) {
        try { currentAudio.pause(); currentAudio.currentTime = 0; } catch {}
        currentAudio = null;
      }
      if ('speechSynthesis' in window) window.speechSynthesis.cancel();

      const fallbackTTS = () => {
        if (!('speechSynthesis' in window)) return showToast('브라우저 음성 합성을 지원하지 않습니다.');
        const utter = new SpeechSynthesisUtterance(word);
        utter.lang = els.ttsAccentSelect.value || 'en-US';
        utter.rate = 0.92;
        window.speechSynthesis.speak(utter);
      };

      if (audioUrl && /^https?:\/\//i.test(audioUrl)) {
        const audio = new Audio(audioUrl);
        currentAudio = audio;
        audio.play().catch(fallbackTTS);
      } else {
        fallbackTTS();
      }
    }

    /* ============================
       4. 뷰 전환 & 인쇄 헤더 동기화
    ============================ */
    function switchView(view) {
      currentView = view;
      els.viewCalendar.classList.toggle('hidden', view !== 'calendar');
      els.viewVocab.classList.toggle('hidden', view !== 'vocab');
      els.viewExam.classList.toggle('hidden', view !== 'exam');

      document.querySelectorAll('.nav-btn').forEach(btn => {
        const active = btn.dataset.view === view;
        btn.className = active
          ? 'nav-btn py-2 px-2 rounded-lg text-xs font-bold bg-gradient-to-r from-emerald-600 to-teal-600 text-white shadow transition'
          : 'nav-btn py-2 px-2 rounded-lg text-xs font-semibold text-slate-400 hover:text-white hover:bg-slate-800/70 transition';
      });
      updatePrintHeader();
      if (view === 'calendar') renderCalendar();
      if (view === 'vocab') renderVocabView();
      if (view === 'exam') renderExamView();
    }

    document.querySelectorAll('.nav-btn').forEach(btn => {
      btn.addEventListener('click', () => switchView(btn.dataset.view));
    });

    function updatePrintHeader() {
      const nowStr = new Date().toLocaleString('ko-KR');
      els.printDate.textContent = `인쇄 일시: ${nowStr}`;
      if (currentView === 'calendar') {
        els.printTitle.textContent = `단어장 학습 달력 - ${calYear}년 ${calMonth + 1}월`;
        els.printSubtitle.textContent = `학습일: ${els.calStatDays.textContent} / 파일 수: ${els.calStatFiles.textContent}`;
        els.printMeta.textContent = `고유 단어: ${els.calStatUnique.textContent} / 중복 단어: ${els.calStatDup.textContent}`;
      } else if (currentView === 'vocab') {
        els.printTitle.textContent = els.vocabScopeTitle.textContent;
        els.printSubtitle.textContent = els.vocabScopeSubtitle.textContent;
        els.printMeta.textContent = `${els.statShownWords.textContent} · ${els.statSourceFiles.textContent} · ${els.statDupWords.textContent}`;
      } else {
        els.printTitle.textContent = '기출 문제 아카이브 현황';
        els.printSubtitle.textContent = `./voca/기출_*.txt 목록`;
        els.printMeta.textContent = `기출 파일 ${examFilesData.length}개`;
      }
    }

    els.printPdfBtn.addEventListener('click', () => {
      updatePrintHeader();
      document.body.classList.remove('print-exam-only');
      window.print();
    });

    /* ============================
       5. 달력 뷰 렌더링
    ============================ */
    function renderCalendar() {
      els.calMonthLabel.textContent = `${calYear}년 ${calMonth + 1}월`;
      const monthPrefix = `${calYear}-${String(calMonth + 1).padStart(2, '0')}`;

      // 날짜별 파일 그룹
      const filesByDate = new Map();
      const monthDays = new Set();
      let monthFilesCount = 0;

      for (const f of vocaFilesData) {
        if (!filesByDate.has(f.date)) filesByDate.set(f.date, []);
        filesByDate.get(f.date).push(f);
        if (f.date.startsWith(monthPrefix)) {
          monthDays.add(f.date);
          monthFilesCount++;
        }
      }
      // 같은 날 파일은 기본 파일(seq=0) -> _1 -> _2 순
      for (const arr of filesByDate.values()) {
        arr.sort((a, b) => a.seq - b.seq || a.name.localeCompare(b.name));
      }

      const examDates = new Set(examFilesData.map(e => e.date).filter(Boolean));
      const dupTotal = Array.from(occurrencesByWord.values()).filter(arr => new Set(arr.map(x => x.file)).size >= 2).length;

      els.calStatDays.textContent = `${monthDays.size}일`;
      els.calStatFiles.textContent = `${monthFilesCount}개`;
      els.calStatUnique.textContent = `${occurrencesByWord.size}개`;
      els.calStatDup.textContent = `${dupTotal}개`;

      const firstDay = new Date(calYear, calMonth, 1).getDay();
      const lastDate = new Date(calYear, calMonth + 1, 0).getDate();
      const todayStr = formatDateYMD(new Date());

      let html = '';
      for (let i = 0; i < firstDay; i++) {
        html += `<div class="cal-cell rounded-xl bg-slate-950/40 border border-slate-800/40 min-h-[82px] sm:min-h-[100px]"></div>`;
      }
      for (let d = 1; d <= lastDate; d++) {
        const ymd = `${calYear}-${String(calMonth + 1).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
        const dayFiles = filesByDate.get(ymd) || [];
        const hasExam = examDates.has(ymd);
        const isToday = ymd === todayStr;
        const dow = (firstDay + d - 1) % 7;
        const dayColor = dow === 0 ? 'text-rose-400' : dow === 6 ? 'text-sky-400' : 'text-slate-200';

        const pills = dayFiles.map(f => {
          const shortLbl = f.seq === 0 ? `기본 (${f.words.length})` : `#${f.seq} (${f.words.length})`;
          return `<button type="button" data-open-file="${escapeAttr(f.name)}" title="${escapeAttr(f.name)} · 생성: ${escapeAttr(f.createdAt)} · ${f.words.length}단어"
            class="cal-file-pill w-full text-left px-1.5 py-0.5 rounded-md bg-emerald-500/20 hover:bg-emerald-500/40 border border-emerald-500/40 text-emerald-200 text-[10px] font-mono truncate transition">
            📄 ${escapeHtml(shortLbl)}
          </button>`;
        }).join('');

        const examBadge = hasExam
          ? `<button type="button" data-goto-exam="1" title="기출_${escapeAttr(ymd)}.txt 저장됨" class="w-full text-left px-1.5 py-0.5 rounded-md bg-fuchsia-500/20 hover:bg-fuchsia-500/40 border border-fuchsia-500/40 text-fuchsia-200 text-[10px] font-bold truncate">📝 기출</button>`
          : '';

        html += `
          <div class="cal-cell rounded-xl bg-slate-950 border ${isToday ? 'border-cyan-400 ring-1 ring-cyan-400/50' : dayFiles.length ? 'border-emerald-500/40' : 'border-slate-800'} min-h-[82px] sm:min-h-[100px] p-1.5 flex flex-col gap-1">
            <div class="flex items-center justify-between">
              <span class="text-[11px] font-bold ${dayColor}">${d}</span>
              ${isToday ? '<span class="no-print text-[9px] px-1 rounded bg-cyan-500/25 text-cyan-200">오늘</span>' : ''}
            </div>
            <div class="flex flex-col gap-1 overflow-y-auto">${pills}${examBadge}</div>
          </div>`;
      }
      els.calendarGrid.innerHTML = html;

      els.calendarGrid.querySelectorAll('[data-open-file]').forEach(btn => {
        btn.addEventListener('click', (e) => openFileView(e.currentTarget.dataset.openFile));
      });
      els.calendarGrid.querySelectorAll('[data-goto-exam]').forEach(btn => {
        btn.addEventListener('click', () => switchView('exam'));
      });

      // 하단 전체 파일 테이블
      els.fileListCountBadge.textContent = `${vocaFilesData.length + examFilesData.length}개`;
      const rows = [];
      for (const f of vocaFilesData) {
        rows.push(`
          <tr class="hover:bg-slate-800/50 transition">
            <td class="py-2 px-3 font-mono text-cyan-300">${escapeHtml(f.name)}</td>
            <td class="py-2 px-3 font-mono text-slate-300">${escapeHtml(f.date)}</td>
            <td class="py-2 px-3 text-slate-400">${escapeHtml(f.createdAt)}</td>
            <td class="py-2 px-3 text-center font-mono text-white">${f.words.length}</td>
            <td class="py-2 px-3 text-center"><span class="px-1.5 py-0.5 rounded bg-emerald-500/20 text-emerald-300 text-[10px] font-bold">단어장</span></td>
            <td class="no-print py-2 px-3 text-right"><button type="button" data-open-file="${escapeAttr(f.name)}" class="px-2.5 py-1 rounded-lg bg-cyan-600/30 hover:bg-cyan-600/50 text-cyan-200 text-[11px] font-bold">열기 →</button></td>
          </tr>`);
      }
      for (const ef of examFilesData) {
        rows.push(`
          <tr class="hover:bg-slate-800/50 transition">
            <td class="py-2 px-3 font-mono text-fuchsia-300">${escapeHtml(ef.name)}</td>
            <td class="py-2 px-3 font-mono text-slate-300">${escapeHtml(ef.date || '-')}</td>
            <td class="py-2 px-3 text-slate-400">${escapeHtml(ef.modified_at || '-')}</td>
            <td class="py-2 px-3 text-center font-mono text-white">${ef.count ?? '-'}문항</td>
            <td class="py-2 px-3 text-center"><span class="px-1.5 py-0.5 rounded bg-fuchsia-500/20 text-fuchsia-300 text-[10px] font-bold">기출</span></td>
            <td class="no-print py-2 px-3 text-right"><button type="button" data-goto-exam="1" class="px-2.5 py-1 rounded-lg bg-fuchsia-600/30 hover:bg-fuchsia-600/50 text-fuchsia-200 text-[11px] font-bold">보기 →</button></td>
          </tr>`);
      }
      els.allFilesTableBody.innerHTML = rows.length
        ? rows.join('')
        : `<tr><td colspan="6" class="py-8 text-center text-slate-500">불러온 파일이 없습니다.</td></tr>`;

      els.allFilesTableBody.querySelectorAll('[data-open-file]').forEach(btn => {
        btn.addEventListener('click', (e) => openFileView(e.currentTarget.dataset.openFile));
      });
      els.allFilesTableBody.querySelectorAll('[data-goto-exam]').forEach(btn => {
        btn.addEventListener('click', () => switchView('exam'));
      });
      updatePrintHeader();
    }

    els.calPrevBtn.addEventListener('click', () => {
      calMonth--; if (calMonth < 0) { calMonth = 11; calYear--; } renderCalendar();
    });
    els.calNextBtn.addEventListener('click', () => {
      calMonth++; if (calMonth > 11) { calMonth = 0; calYear++; } renderCalendar();
    });
    els.calTodayBtn.addEventListener('click', () => {
      const now = new Date(); calYear = now.getFullYear(); calMonth = now.getMonth(); renderCalendar();
    });

    /* ============================
       6. 종합 단어장 분류 (일간/주간/월간/년간/전체/선택 파일)
    ============================ */
    function getWeekRange(dateObj) {
      // 월요일 ~ 일요일
      const d = new Date(dateObj.getFullYear(), dateObj.getMonth(), dateObj.getDate());
      const day = d.getDay();
      const diffToMon = (day === 0 ? -6 : 1 - day);
      const mon = new Date(d); mon.setDate(d.getDate() + diffToMon);
      const sun = new Date(mon); sun.setDate(mon.getDate() + 6);
      return { start: formatDateYMD(mon), end: formatDateYMD(sun) };
    }

    function syncPeriodInputs() {
      const ymd = formatDateYMD(anchorDate);
      const ym = ymd.slice(0, 7);
      const y = String(anchorDate.getFullYear());
      els.periodDateInput.value = ymd;
      els.periodMonthInput.value = ym;
      els.periodYearInput.value = y;

      const showDate = currentScope === 'daily' || currentScope === 'weekly';
      els.periodDateInput.classList.toggle('hidden', !showDate);
      els.periodMonthInput.classList.toggle('hidden', currentScope !== 'monthly');
      els.periodYearInput.classList.toggle('hidden', currentScope !== 'yearly');
      els.periodControls.classList.toggle('hidden', currentScope === 'all' || currentScope === 'file');
      els.backToCalBtn.classList.toggle('hidden', currentScope !== 'file');
      els.scopeFileBtn.classList.toggle('hidden', currentScope !== 'file');
      if (currentScope === 'file') els.scopeFileBtn.textContent = selectedFileName || '선택 파일';

      document.querySelectorAll('.scope-btn').forEach(btn => {
        const active = btn.dataset.scope === currentScope;
        if (btn.dataset.scope === 'file') {
          btn.className = active
            ? 'scope-btn px-3 py-1.5 rounded-lg text-xs font-bold bg-amber-500/25 text-amber-200 border border-amber-400/70 transition'
            : 'scope-btn hidden';
        } else {
          btn.className = active
            ? 'scope-btn px-3 py-1.5 rounded-lg text-xs font-bold bg-cyan-600 text-white shadow transition'
            : 'scope-btn px-3 py-1.5 rounded-lg text-xs font-semibold text-slate-400 hover:text-white transition';
        }
      });
    }

    function getScopedFilesAndLabel() {
      const ymd = formatDateYMD(anchorDate);
      if (currentScope === 'file') {
        const found = vocaFilesData.find(f => f.name === selectedFileName);
        return {
          files: found ? [found] : [],
          title: `파일 단어장: ${selectedFileName}`,
          subtitle: found ? `날짜: ${found.date} · 생성일시: ${found.createdAt}` : '파일을 찾을 수 없습니다.'
        };
      }
      if (currentScope === 'daily') {
        const files = vocaFilesData.filter(f => f.date === ymd);
        return { files, title: `일간 단어장 (${ymd})`, subtitle: `해당 날짜 파일: ${files.map(f => f.name).join(', ') || '없음'}` };
      }
      if (currentScope === 'weekly') {
        const { start, end } = getWeekRange(anchorDate);
        const files = vocaFilesData.filter(f => f.date >= start && f.date <= end);
        return { files, title: `주간 단어장`, subtitle: `기간: ${start} (월) ~ ${end} (일) · 파일 ${files.length}개` };
      }
      if (currentScope === 'monthly') {
        const ym = ymd.slice(0, 7);
        const files = vocaFilesData.filter(f => f.date.startsWith(ym));
        return { files, title: `월간 단어장 (${anchorDate.getFullYear()}년 ${anchorDate.getMonth() + 1}월)`, subtitle: `${ym}-01 ~ 말일 · 파일 ${files.length}개` };
      }
      if (currentScope === 'yearly') {
        const y = String(anchorDate.getFullYear());
        const files = vocaFilesData.filter(f => f.date.startsWith(y));
        return { files, title: `년간 단어장 (${y}년)`, subtitle: `${y}년 전체 · 파일 ${files.length}개` };
      }
      return { files: [...vocaFilesData], title: '전체 종합 단어장', subtitle: `./voca 폴더 전체 ${vocaFilesData.length}개 파일 통합` };
    }

    function openFileView(filename, highlightWord = '') {
      selectedFileName = filename;
      currentScope = 'file';
      pendingHighlightWord = highlightWord.toLowerCase();
      // 이동 시 필터 때문에 단어가 숨겨지지 않도록 초기화
      if (highlightWord) {
        els.vocaSearchInput.value = '';
        els.vocaLevelFilter.value = 'all';
        els.onlyDupChk.checked = false;
        els.onlyExamChk.checked = false;
      }
      switchView('vocab');
    }

    document.querySelectorAll('.scope-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        currentScope = btn.dataset.scope;
        syncPeriodInputs();
        renderVocabView();
      });
    });

    els.backToCalBtn.addEventListener('click', () => switchView('calendar'));

    els.periodDateInput.addEventListener('change', (e) => {
      if (e.target.value) {
        const [y, m, d] = e.target.value.split('-').map(Number);
        anchorDate = new Date(y, m - 1, d);
        renderVocabView();
      }
    });
    els.periodMonthInput.addEventListener('change', (e) => {
      if (e.target.value) {
        const [y, m] = e.target.value.split('-').map(Number);
        anchorDate = new Date(y, m - 1, 1);
        renderVocabView();
      }
    });
    els.periodYearInput.addEventListener('change', (e) => {
      const y = parseInt(e.target.value, 10);
      if (y >= 2020 && y <= 2099) {
        anchorDate = new Date(y, 0, 1);
        renderVocabView();
      }
    });

    function shiftPeriod(dir) {
      if (currentScope === 'daily') anchorDate.setDate(anchorDate.getDate() + dir);
      else if (currentScope === 'weekly') anchorDate.setDate(anchorDate.getDate() + dir * 7);
      else if (currentScope === 'monthly') anchorDate.setMonth(anchorDate.getMonth() + dir);
      else if (currentScope === 'yearly') anchorDate.setFullYear(anchorDate.getFullYear() + dir);
      syncPeriodInputs();
      renderVocabView();
    }
    els.periodPrevBtn.addEventListener('click', () => shiftPeriod(-1));
    els.periodNextBtn.addEventListener('click', () => shiftPeriod(1));

    [els.vocaSearchInput, els.vocaLevelFilter, els.vocaSortSelect, els.onlyDupChk, els.onlyExamChk].forEach(el => {
      el.addEventListener('input', renderVocabView);
      el.addEventListener('change', renderVocabView);
    });

    let lastRenderedWords = [];
    function renderVocabView() {
      syncPeriodInputs();
      const { files, title, subtitle } = getScopedFilesAndLabel();
      els.vocabScopeTitle.textContent = title;
      els.vocabScopeSubtitle.textContent = subtitle;

      // 단어 병합 집계
      const map = new Map();
      for (const f of files) {
        for (const w of f.words) {
          if (!map.has(w.lower)) {
            const occs = occurrencesByWord.get(w.lower) || [];
            const distinctFiles = new Set(occs.map(o => o.file)).size;
            const examList = examEntriesByWord.get(w.lower) || [];
            map.set(w.lower, {
              word: w.word,
              lower: w.lower,
              level: w.level,
              phonetic: w.phonetic,
              accentText: w.accentText || deriveAccentText(w.phonetic),
              audioUrl: w.audioUrl,
              meaning: w.meaning,
              example: w.example,
              totalCount: w.count,
              latestDate: f.date,
              dupFileCount: distinctFiles,
              examCount: examList.length
            });
          } else {
            const cur = map.get(w.lower);
            cur.totalCount += w.count;
            cur.level = Math.max(cur.level, w.level);
            if (!cur.phonetic && w.phonetic) cur.phonetic = w.phonetic;
            if (!cur.accentText && (w.accentText || w.phonetic)) cur.accentText = w.accentText || deriveAccentText(w.phonetic);
            if (!cur.audioUrl && w.audioUrl) cur.audioUrl = w.audioUrl;
            if ((!cur.meaning || cur.meaning === '사전 뜻 없음') && w.meaning) cur.meaning = w.meaning;
            if (!cur.example && w.example) cur.example = w.example;
            if (f.date > cur.latestDate) cur.latestDate = f.date;
          }
        }
      }

      const allAgg = Array.from(map.values());
      const q = els.vocaSearchInput.value.trim().toLowerCase();
      const lvFilter = els.vocaLevelFilter.value;
      const onlyDup = els.onlyDupChk.checked;
      const onlyExam = els.onlyExamChk.checked;

      let filtered = allAgg.filter(item => {
        if (lvFilter !== 'all' && String(item.level) !== lvFilter) return false;
        if (onlyDup && item.dupFileCount < 2) return false;
        if (onlyExam && item.examCount === 0) return false;
        if (q) {
          const hay = [item.word, item.phonetic, item.accentText, item.meaning, item.example].join(' ').toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });

      const sortMode = els.vocaSortSelect.value;
      if (sortMode === 'dupDesc') filtered.sort((a, b) => b.dupFileCount - a.dupFileCount || b.totalCount - a.totalCount || a.word.localeCompare(b.word));
      else if (sortMode === 'levelDesc') filtered.sort((a, b) => b.level - a.level || a.word.localeCompare(b.word));
      else if (sortMode === 'levelAsc') filtered.sort((a, b) => a.level - b.level || a.word.localeCompare(b.word));
      else if (sortMode === 'freqDesc') filtered.sort((a, b) => b.totalCount - a.totalCount || a.word.localeCompare(b.word));
      else if (sortMode === 'latest') filtered.sort((a, b) => b.latestDate.localeCompare(a.latestDate) || a.word.localeCompare(b.word));
      else filtered.sort((a, b) => a.lower.localeCompare(b.lower));

      lastRenderedWords = filtered;
      const dupCnt = allAgg.filter(x => x.dupFileCount >= 2).length;
      const examCnt = allAgg.filter(x => x.examCount > 0).length;

      els.statShownWords.textContent = `단어 ${filtered.length}/${allAgg.length}`;
      els.statSourceFiles.textContent = `파일 ${files.length}`;
      els.statDupWords.textContent = `중복 ${dupCnt}`;
      els.statExamWords.textContent = `기출보유 ${examCnt}`;

      if (filtered.length === 0) {
        els.vocaTableBody.innerHTML = `<tr><td colspan="8" class="py-16 px-4 text-center text-slate-500 whitespace-normal">이 기간·조건에 해당하는 단어가 없습니다.</td></tr>`;
        updatePrintHeader();
        return;
      }

      els.vocaTableBody.innerHTML = filtered.map(item => {
        const lvCls = LEVEL_BADGE_CLS[item.level] || LEVEL_BADGE_CLS[3];
        const isHighlighted = pendingHighlightWord && item.lower === pendingHighlightWord;

        // 중복 아이콘 배지 (클릭 시 중복 날짜 txt 팝업 오픈)
        let dupBadgeHtml = '';
        if (item.dupFileCount >= 2) {
          const isHot = item.dupFileCount >= 3;
          const icon = isHot ? '🔥' : '🔁';
          const cls = isHot
            ? 'bg-rose-500/20 border-rose-400/60 text-rose-200 hover:bg-rose-500/35'
            : 'bg-amber-500/20 border-amber-400/60 text-amber-200 hover:bg-amber-500/35';
          dupBadgeHtml = `<button type="button" data-dup-word="${escapeAttr(item.lower)}" title="여러 날짜 파일(${item.dupFileCount}개)에 중복 출현 · 클릭하여 해당 단어장으로 이동"
            class="dup-btn inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-full border text-[10px] font-bold transition ${cls}">
            <span>${icon}</span><span>×${item.dupFileCount}</span>
          </button>`;
        }

        // 기출 버튼 (자료 없으면 비활성화 disabled!)
        const examBtnHtml = item.examCount > 0
          ? `<button type="button" data-exam-word="${escapeAttr(item.lower)}" class="exam-btn px-2.5 py-1 rounded-lg bg-fuchsia-600/30 hover:bg-fuchsia-600/50 border border-fuchsia-400/60 text-fuchsia-200 text-[11px] font-bold transition whitespace-nowrap">기출 ${item.examCount}</button>`
          : `<button type="button" disabled title="수집된 기출 자료 없음 (기출 자동 수집 또는 수동 등록 필요)" class="px-2.5 py-1 rounded-lg bg-slate-800/70 border border-slate-700 text-slate-500 text-[11px] font-medium cursor-not-allowed whitespace-nowrap">자료 없음</button>`;

        return `
          <tr id="row-${escapeAttr(item.lower)}" class="group hover:bg-slate-800/50 transition ${isHighlighted ? 'row-highlight' : ''}">
            <td class="sticky left-0 z-10 bg-slate-900 group-hover:bg-slate-800/95 border-r border-slate-800/80 py-2.5 px-3 whitespace-nowrap">
              <div class="flex items-center gap-1.5">
                <span class="font-mono font-bold text-cyan-300 select-text">${escapeHtml(item.word)}</span>
                ${dupBadgeHtml}
              </div>
            </td>
            <td class="py-2.5 px-3 whitespace-nowrap">
              <div class="flex items-center gap-1.5">
                <button type="button" data-play-word="${escapeAttr(item.word)}" data-play-audio="${escapeAttr(item.audioUrl || '')}"
                  class="no-print play-btn w-6 h-6 shrink-0 rounded-full bg-cyan-500/20 hover:bg-cyan-500/40 border border-cyan-500/40 text-cyan-300 flex items-center justify-center text-[10px] transition" title="발음 듣기">▶</button>
                <span class="font-mono text-xs text-emerald-300 select-text">${escapeHtml(item.phonetic || '기호 미제공')}</span>
              </div>
            </td>
            <td class="py-2.5 px-3 whitespace-nowrap">${renderAccentView(item.phonetic, item.accentText)}</td>
            <td class="py-2.5 px-2 text-center whitespace-nowrap">
              <span class="inline-flex items-center justify-center w-6 h-6 rounded-md border text-xs font-mono font-bold ${lvCls}">${item.level}</span>
            </td>
            <td class="py-2.5 px-3.5 max-w-[300px] whitespace-normal text-slate-100 select-text">${escapeHtml(item.meaning || '-')}</td>
            <td class="py-2.5 px-3.5 max-w-[300px] whitespace-normal text-slate-300 italic text-xs select-text">${escapeHtml(item.example || '-')}</td>
            <td class="py-2.5 px-2 text-center font-mono text-slate-300 whitespace-nowrap">${item.totalCount}</td>
            <td class="no-print py-2.5 px-2.5 text-center whitespace-nowrap">${examBtnHtml}</td>
          </tr>`;
      }).join('');

      els.vocaTableBody.querySelectorAll('.play-btn').forEach(btn => {
        btn.addEventListener('click', (e) => playPronunciation(e.currentTarget.dataset.playWord, e.currentTarget.dataset.playAudio));
      });
      els.vocaTableBody.querySelectorAll('.dup-btn').forEach(btn => {
        btn.addEventListener('click', (e) => openDupModal(e.currentTarget.dataset.dupWord));
      });
      els.vocaTableBody.querySelectorAll('.exam-btn').forEach(btn => {
        btn.addEventListener('click', (e) => openExamModal(e.currentTarget.dataset.examWord));
      });

      if (pendingHighlightWord) {
        const targetRow = document.getElementById(`row-${pendingHighlightWord}`);
        if (targetRow) {
          setTimeout(() => targetRow.scrollIntoView({ behavior: 'smooth', block: 'center' }), 80);
        }
        pendingHighlightWord = '';
      }
      updatePrintHeader();
    }

    /* ============================
       7. 중복 단어 날짜 txt 이동 모달
    ============================ */
    function openDupModal(lowerWord) {
      const occs = occurrencesByWord.get(lowerWord) || [];
      if (occs.length === 0) return;

      // 파일별 그룹핑 (같은 파일 안에 2회 등장한 경우 중복 라인 방지)
      const byFile = new Map();
      for (const o of occs) {
        if (!byFile.has(o.file)) byFile.set(o.file, { ...o });
        else byFile.get(o.file).count += o.count;
      }
      const list = Array.from(byFile.values()).sort((a, b) => b.date.localeCompare(a.date) || b.seq - a.seq);

      els.dupModalWord.textContent = lowerWord;
      els.dupModalSub.textContent = `총 ${list.length}개 단어장 파일에 중복 출현했습니다. 클릭하면 해당 날짜 단어장으로 이동합니다.`;

      els.dupModalBody.innerHTML = list.map(o => `
        <button type="button" data-jump-file="${escapeAttr(o.file)}" data-jump-word="${escapeAttr(lowerWord)}"
          class="w-full text-left p-3 rounded-xl bg-slate-950 hover:bg-slate-800 border border-slate-800 hover:border-amber-400/60 flex items-center justify-between gap-2 transition">
          <div class="min-w-0">
            <div class="font-mono text-xs font-bold text-cyan-300 truncate">${escapeHtml(o.file)}</div>
            <div class="text-[11px] text-slate-400 mt-0.5">날짜: ${escapeHtml(o.date)} · 생성: ${escapeHtml(o.createdAt)} · 파일 내 빈도: ${o.count}회</div>
          </div>
          <span class="shrink-0 px-2.5 py-1 rounded-lg bg-amber-500/20 border border-amber-400/40 text-amber-200 text-[11px] font-bold">이동 →</span>
        </button>`).join('');

      els.dupModalBody.querySelectorAll('[data-jump-file]').forEach(btn => {
        btn.addEventListener('click', (e) => {
          const fn = e.currentTarget.dataset.jumpFile;
          const wd = e.currentTarget.dataset.jumpWord;
          els.dupModal.classList.add('hidden');
          openFileView(fn, wd);
        });
      });

      els.dupModal.classList.remove('hidden');
    }
    els.closeDupModalBtn.addEventListener('click', () => els.dupModal.classList.add('hidden'));
    els.dupModal.addEventListener('click', (e) => { if (e.target === els.dupModal) els.dupModal.classList.add('hidden'); });

    /* ============================
       8. 기출 문제 팝업 모달
    ============================ */
    function openExamModal(lowerWord) {
      const entries = examEntriesByWord.get(lowerWord) || [];
      if (entries.length === 0) return;

      const occ = (occurrencesByWord.get(lowerWord) || [])[0] || {};
      els.examModalWord.textContent = lowerWord;
      els.examModalPhonetic.textContent = occ.phonetic || '';
      els.examModalMeaning.textContent = occ.meaning || '';

      els.examModalBody.innerHTML = entries.map((e, idx) => {
        const safeUrl = e.url && /^https?:\/\//i.test(e.url) ? e.url : '';
        const ansHtml = e.answer
          ? `<div class="mt-2 p-2.5 rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-xs text-emerald-200 whitespace-pre-wrap"><strong>정답/해설:</strong> ${escapeHtml(e.answer)}</div>`
          : '';
        return `
          <article class="p-3.5 rounded-xl bg-slate-950 border border-slate-800 flex flex-col gap-2">
            <div class="flex flex-wrap items-center justify-between gap-2 text-[11px]">
              <div class="flex items-center gap-1.5 flex-wrap">
                <span class="px-2 py-0.5 rounded bg-fuchsia-500/20 border border-fuchsia-400/40 text-fuchsia-200 font-bold">#${idx + 1}</span>
                <span class="text-cyan-300 font-semibold">${escapeHtml(e.source || '웹 검색')}</span>
                <span class="text-slate-500">· ${escapeHtml(e.file || '')} (${escapeHtml(e.date || '')})</span>
              </div>
              ${safeUrl ? `<a href="${escapeAttr(safeUrl)}" target="_blank" rel="noopener noreferrer" class="no-print text-sky-400 hover:underline font-semibold">원문 링크 ↗</a>` : ''}
            </div>
            ${e.title ? `<h4 class="text-xs sm:text-sm font-bold text-white">${escapeHtml(e.title)}</h4>` : ''}
            <div class="text-xs sm:text-sm text-slate-200 leading-relaxed whitespace-pre-wrap select-text border-t border-slate-800/70 pt-2">${escapeHtml(e.question)}</div>
            ${ansHtml}
          </article>`;
      }).join('');

      els.examModal.classList.remove('hidden');
    }

    els.closeExamModalBtn.addEventListener('click', () => {
      document.body.classList.remove('print-exam-only');
      els.examModal.classList.add('hidden');
    });
    els.examModal.addEventListener('click', (e) => {
      if (e.target === els.examModal) {
        document.body.classList.remove('print-exam-only');
        els.examModal.classList.add('hidden');
      }
    });
    els.printExamModalBtn.addEventListener('click', () => {
      document.body.classList.add('print-exam-only');
      window.print();
      setTimeout(() => document.body.classList.remove('print-exam-only'), 500);
    });

    /* ============================
       9. 기출 관리 뷰 & 크롤링 API 연동
    ============================ */
    function renderExamView() {
      if (examFilesData.length === 0) {
        els.examFilesList.innerHTML = `<div class="text-slate-500 py-6 text-center">저장된 기출_*.txt 파일이 없습니다.</div>`;
        return;
      }
      els.examFilesList.innerHTML = examFilesData.map(ef => `
        <div class="p-3 rounded-xl bg-slate-950 border border-slate-800 flex items-center justify-between gap-2">
          <div class="min-w-0">
            <div class="font-mono text-xs font-bold text-fuchsia-300 truncate">${escapeHtml(ef.name)}</div>
            <div class="text-[11px] text-slate-400">날짜: ${escapeHtml(ef.date || '-')} · 문항수: ${ef.count ?? 0}건</div>
          </div>
          <span class="px-2 py-0.5 rounded bg-fuchsia-500/20 text-fuchsia-200 text-[10px] font-bold">./voca</span>
        </div>`).join('');
    }

    async function runExamCrawl(words) {
      if (!words || words.length === 0) return showToast('크롤링할 단어가 없습니다.');
      if (!serverMode) {
        switchView('exam');
        els.crawlStatusBox.classList.remove('hidden');
        els.crawlStatusBox.textContent = '기출 자동 크롤링은 Python 서버(python voca_server.py) 실행 상태에서만 동작합니다.\n서버 실행 후 페이지를 새로고침해 주세요.';
        return showToast('voca_server.py 서버 연결이 필요합니다.');
      }

      switchView('exam');
      els.crawlStatusBox.classList.remove('hidden');
      els.crawlStatusBox.textContent = `크롤링 시작: ${words.slice(0, 25).join(', ')}\n잠시만 기다려 주세요 (단어당 검색·본문 발췌 진행 중)...`;

      try {
        const res = await fetch(`${API_BASE}/api/exam/crawl`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ words: words.slice(0, 25), date: formatDateYMD(new Date()) })
        });
        const data = await res.json();
        if (!data.ok) throw new Error(data.error || '크롤링 실패');

        const lines = [
          `완료: 요청 ${data.requested_count}개 / 수집 ${data.found_total}건 / 신규 추가 ${data.added_count}건`,
          data.saved_file ? `저장 파일: ${data.saved_file}` : '저장 파일: 수집된 기출 자료가 없어 빈 파일을 생성하지 않았습니다.',
          '---'
        ];
        for (const r of (data.report || [])) {
          lines.push(`[${r.status}] ${r.word} - ${r.note}`);
        }
        els.crawlStatusBox.textContent = lines.join('\n');
        await loadFromServer({ silent: true });
        showToast(data.saved_file ? `기출 수집 완료! (${data.saved_file})` : '기출 자료가 발견되지 않았습니다 (버튼 비활성 유지)');
      } catch (err) {
        els.crawlStatusBox.textContent = `오류 발생: ${err.message}`;
        showToast('기출 크롤링 중 오류가 발생했습니다.');
      }
    }

    els.crawlVisibleBtn.addEventListener('click', () => {
      const words = lastRenderedWords.map(w => w.lower);
      runExamCrawl(words);
    });
    els.crawlAllMissingBtn.addEventListener('click', () => {
      const missing = Array.from(occurrencesByWord.keys()).filter(w => !examEntriesByWord.has(w));
      runExamCrawl(missing);
    });
    els.manualCrawlBtn.addEventListener('click', () => {
      const words = els.manualCrawlWordsInput.value.split(/[,\s]+/).map(s => s.trim()).filter(Boolean);
      runExamCrawl(words);
    });

    els.manualExamForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!serverMode) return showToast('수동 기출 저장을 위해 python voca_server.py 서버를 실행해 주세요.');
      const payload = {
        word: els.mExamWord.value.trim(),
        source: els.mExamSource.value.trim(),
        title: els.mExamTitle.value.trim(),
        url: els.mExamUrl.value.trim(),
        question: els.mExamQuestion.value.trim(),
        answer: els.mExamAnswer.value.trim(),
        date: formatDateYMD(new Date())
      };
      try {
        const res = await fetch(`${API_BASE}/api/exam/save_manual`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
        const data = await res.json();
        if (!data.ok) throw new Error(data.error || '저장 실패');
        els.manualExamForm.reset();
        await loadFromServer({ silent: true });
        showToast(`저장 완료: ${data.path}`);
      } catch (err) {
        showToast(`저장 오류: ${err.message}`);
      }
    });

    function renderAllViews() {
      renderCalendar();
      renderVocabView();
      renderExamView();
    }

    // 초기화
    (async () => {
      syncPeriodInputs();
      await loadFromServer({ silent: true });
      renderAllViews();
    })();
  </script>
</body>
</html>
'''

with open("voca.html", "w", encoding="utf-8") as f:
    f.write(voca_html)

assert voca_html.count("<script") == voca_html.count("</script>")
assert "renderAccentView" in voca_html
assert "openDupModal" in voca_html
assert "openExamModal" in voca_html
assert "print-exam-only" in voca_html
assert "disabled" in voca_html
print("voca.html saved OK! bytes:", len(voca_html.encode("utf-8")))


```

```text
vocavoca_4.html chars: 125626 bytes: 129485
voca.html saved OK! bytes: 84965


```

요청하신 기능을 반영해 기존 `vocavoca_4.html`을 수정하고, 종합 단어장 **`voca.html`** 및 로컬 `./voca` 파일 입출력·기출 크롤링을 담당하는 `voca_server.py`를 생성·검증하여 저장했습니다. (첨부해주신 `vocavoca_4.html`의 사점·곡면 자동 보정, 확대/축소, 카메라 촬영, OCR, 오타 제거, 난이도 필터 기능은 그대로 유지했습니다.)

> 참고: 파일명 `기출_날짜,txt`는 확장자 오타로 판단해 `기출_YYYY-MM-DD.txt`로 저장·인식하도록 구현했습니다.

---

### 저장된 파일 및 폴더 구조

* **`vocavoca_4.html`** (수정)
* **이름 변경 및 연결 버튼**: `영어 단어장` 탭·제목·이동 버튼을 `추출단어장`으로 변경하고, 상단 헤더와 추출단어장 바에 `voca.html` 이동 버튼(`종합 단어장`)을 추가했습니다.
* **검색 항목 확장 (사전 자동 조회 + 단어장 내 검색)**: Dictionary API(`phonetic`, `phonetics[].audio`, `meanings[].definitions[].example`)와 Datamuse(`md=fs`)·MyMemory를 연동해 **단어·발음기호·액센트(강세)·오디오 URL·뜻·용례**를 자동 조회하며, 상단 통합 검색창에서 네 항목 전체를 실시간 검색할 수 있습니다.
* **`./voca` TXT 저장 규칙**: 생성 날짜·시간 헤더와 함께 `YYYY-MM-DD.txt`로 저장하며, 같은 날짜 파일이 이미 있으면 `YYYY-MM-DD_1.txt`, `YYYY-MM-DD_2.txt` 순으로 일련번호가 붙습니다.
* 1순위: `voca_server.py` 실행 중일 때 `POST /api/voca/save`로 `./voca/`에 직접 저장
* 2순위: 서버 미실행 시 브라우저 `showDirectoryPicker()`로 `voca` 폴더를 선택해 기존 파일 기준 일련번호 계산 후 직접 저장
* 3순위: 모바일/Safari 등 미지원 환경에서는 `localStorage` 날짜별 카운터를 적용해 일반 다운로드 폴백




* **`voca.html`** (신규)
* **달력 뷰**: `./voca/*.txt` 파일을 읽어 월간 달력에 날짜별 파일 링크 배지(일련번호·단어수)와 기출 파일(`기출_*.txt`) 배지를 표시합니다. 링크를 누르면 해당 파일 상세 단어장으로 바로 열립니다.
* **종합 단어장 분류**: **`일간` / `주간`(월~일) / `월간` / `년간` / `전체` / `선택 파일`** 단위로 단어를 집계합니다.
* **중복 단어 표시 및 이동**: 2개 이상 파일에 등장한 단어는 **`🔁 ×2`** / **`🔥 ×3+`** 아이콘 배지가 붙고, 클릭 시 중복 출현 날짜·파일 팝업이 떠서 원하는 날짜의 txt 단어장으로 이동해 해당 행을 자동 스크롤·하이라이트합니다.
* **발음 재생 & 액센트 별도 표시**: 각 단어의 **`▶` 발음 듣기 버튼**(원어민 오디오 URL 우선 재생, 실패 시 Web Speech API `US`/`UK` 폴백)과 주강세(`ˈ`, `●`)·부강세(`ˌ`, `◐`) 음절을 시각적으로 분리한 **액센트(강세) 컬럼**을 제공합니다.
* **기출 문제 팝업 & 비활성화**: `./voca/기출_*.txt`에 매칭 자료가 있으면 **`기출 N`** 버튼이 활성화되어 별도 팝업으로 문항·출처·원문 링크·정답/해설을 표시하고, 자료가 없으면 `자료 없음`으로 비활성화(`disabled`)됩니다.
* **화면별 PDF 저장·인쇄**: `@media print` A4 가로 레이아웃과 흰 배경 변환 스타일이 적용되어 달력, 일/주/월/년간 단어장, 선택 파일 상세, 기출 문제 팝업 각각을 **PDF 저장·인쇄**할 수 있습니다.


* **`voca_server.py`** (신규 · 문법 검증 및 단위 테스트 통과)
* 정적 파일 서빙 + `./voca` 읽기/쓰기 API + 공개 웹 검색(DuckDuckGo HTML) 및 `CUSTOM_EXAM_SOURCES` 기반 기출 크롤러를 제공합니다. (`beautifulsoup4`, `requests` 미설치 시 표준 라이브러리로 자동 동작)
* 실제 기출 문항이 수집된 경우에만 `./voca/기출_YYYY-MM-DD.txt`에 병합 저장하며, 검색 엔진 봇 차단(CAPTCHA)이나 자료 미발견 시 허위 데이터를 만들지 않고 빈 결과로 보고합니다.



---

### 실행 방법

세 파일을 같은 폴더에 둔 뒤 아래 명령을 실행하면 `./voca` 폴더가 자동 생성됩니다.

```bash
# 선택 설치 (없어도 Python 표준 라이브러리로 동작)
pip install beautifulsoup4 requests

# 서버 실행
python voca_server.py

```

* 추출단어장: `[http://127.0.0.1:8000/vocavoca_4.html](http://127.0.0.1:8000/vocavoca_4.html)`
* 종합 단어장: `[http://127.0.0.1:8000/voca.html](http://127.0.0.1:8000/voca.html)`

> **커스텀 기출 사이트 추가:** `voca_server.py` 상단의 `CUSTOM_EXAM_SOURCES` 리스트에 `robots.txt`가 허용하는 공개 기출 사이트 검색 URL(`[https://example.org/search?q=](https://example.org/search?q=){word}`)을 추가하면 함께 크롤링됩니다.

---

### 1. Python 코드 (`voca_server.py` 전체)

```python
#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
영어 단어장 로컬 서버 및 기출문제 크롤러 (voca_server.py)

기능:
  1. 현재 폴더의 vocavoca_4.html, voca.html 정적 파일 서빙
  2. ./voca 폴더에 추출단어장 txt 저장 (파일명: YYYY-MM-DD.txt, 동일 날짜 시 YYYY-MM-DD_1.txt ...)
  3. ./voca 폴더의 단어장 txt / 기출_YYYY-MM-DD.txt 조회 API 제공
  4. 공개 웹 검색(DuckDuckGo HTML) 및 사용자 정의 공개 사이트(CUSTOM_EXAM_SOURCES)를 크롤링하여
     실제 기출 자료를 ./voca/기출_YYYY-MM-DD.txt 로 저장 (자료 없는 경우 허위 데이터 미생성)

실행 방법:
  python voca_server.py
  브라우저에서 http://127.0.0.1:8000/vocavoca_4.html 또는 http://127.0.0.1:8000/voca.html 접속

선택 설치 패키지 (미설치 시 Python 표준 라이브러리로 자동 동작):
  pip install beautifulsoup4 requests
"""

from __future__ import annotations

import datetime
import html as html_lib
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from http import HTTPStatus
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Dict, List, Optional, Tuple

try:
    from bs4 import BeautifulSoup  # type: ignore
    HAS_BS4 = True
except ImportError:
    BeautifulSoup = None
    HAS_BS4 = False

try:
    import requests  # type: ignore
    HAS_REQUESTS = True
except ImportError:
    requests = None
    HAS_REQUESTS = False


HOST = "127.0.0.1"
PORT = int(os.environ.get("VOCA_PORT", "8000"))
BASE_DIR = Path(__file__).resolve().parent
VOCA_DIR = BASE_DIR / "voca"
VOCA_DIR.mkdir(parents=True, exist_ok=True)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/125.0.0.0 Safari/537.36"
)

# 사용자 정의 공개 기출 사이트 설정 슬롯
# robots.txt가 허용하는 공개 사이트의 검색 URL 템플릿을 추가하면 함께 크롤링합니다.
# 예시:
# {
#     "name": "공개 기출 아카이브",
#     "search_url": "https://example.org/search?q={word}",
#     "link_selector": "a.result-link",  # BeautifulSoup 사용 시
#     "snippet_selector": "p.result-snippet",
# }
CUSTOM_EXAM_SOURCES: List[Dict[str, str]] = []

EXAM_KEYWORDS = (
    "기출", "수능", "모의고사", "평가원", "교육청", "EBS", "토익", "TOEIC",
    "TOEFL", "TEPS", "텝스", "편입", "공무원", "문항", "빈칸", "정답", "해설",
    "선지", "출제", "어휘 문제", "past paper", "exam question", "multiple choice",
    "①", "②", "③", "④", "⑤", "(A)", "(B)", "(C)",
)

SKIP_EXTENSIONS = (".pdf", ".hwp", ".hwpx", ".doc", ".docx", ".xls", ".xlsx", ".zip", ".ppt", ".pptx")


def sanitize_field(value: object) -> str:
    """파이프(|) 구분자 및 줄바꿈으로 인한 TXT 파싱 깨짐 방지."""
    s = str(value if value is not None else "")
    s = re.sub(r"[\r\n\t]+", " ", s)
    s = s.replace("|", "¦")
    return s.strip()


def now_kst_or_local() -> datetime.datetime:
    """로컬 현재 시간 반환."""
    return datetime.datetime.now()


def safe_voca_path(filename: str) -> Optional[Path]:
    """경로 트래버설 방지: ./voca 내부의 .txt 파일만 허용."""
    if not filename or "/" in filename or "\\" in filename or ".." in filename:
        return None
    if not filename.lower().endswith(".txt"):
        return None
    clean_name = os.path.basename(filename)
    target = (VOCA_DIR / clean_name).resolve()
    voca_resolved = VOCA_DIR.resolve()
    try:
        target.relative_to(voca_resolved)
    except ValueError:
        return None
    return target


def next_dated_filename(date_str: Optional[str] = None, prefix: str = "") -> str:
    """
    동일 날짜 파일이 이미 있으면 _1, _2, ... 일련번호 부여.
    예: 2026-12-26.txt -> 2026-12-26_1.txt -> 2026-12-26_2.txt
    """
    VOCA_DIR.mkdir(parents=True, exist_ok=True)
    if not date_str or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str):
        date_str = now_kst_or_local().strftime("%Y-%m-%d")

    stem = f"{prefix}{date_str}"
    candidate = VOCA_DIR / f"{stem}.txt"
    if not candidate.exists():
        return candidate.name

    seq = 1
    while True:
        candidate = VOCA_DIR / f"{stem}_{seq}.txt"
        if not candidate.exists():
            return candidate.name
        seq += 1


def build_voca_txt(words: List[Dict], filename: str, created_at: str) -> str:
    """표준 추출단어장 TXT 문자열 생성."""
    lines = [
        "# 추출단어장",
        f"# 생성일시: {created_at}",
        f"# 파일명: {filename}",
        f"# 단어수: {len(words)}",
        "# 형식: 번호. [Lv.난이도] 단어 | 발음기호 | 강세표시 | 오디오URL | 뜻 | 용례 | 빈도",
        "-" * 60,
    ]
    for idx, item in enumerate(words, start=1):
        lv = sanitize_field(item.get("level", 3))
        word = sanitize_field(item.get("word", ""))
        phonetic = sanitize_field(item.get("phonetic", "")) or "-"
        accent = sanitize_field(item.get("accentText", "") or item.get("accent", "")) or "-"
        audio = sanitize_field(item.get("audioUrl", "") or item.get("audio", "")) or "-"
        meaning = sanitize_field(item.get("meaning", "")) or "-"
        example = sanitize_field(item.get("example", "")) or "-"
        count = sanitize_field(item.get("count", 1))
        lines.append(
            f"{idx}. [Lv.{lv}] {word} | {phonetic} | {accent} | {audio} | {meaning} | {example} | {count}"
        )
    return "\n".join(lines) + "\n"


def list_voca_files() -> Dict[str, List[Dict]]:
    """./voca 폴더 내 단어장 txt 파일과 기출_*.txt 파일 목록 조회."""
    VOCA_DIR.mkdir(parents=True, exist_ok=True)
    voca_files: List[Dict] = []
    exam_files: List[Dict] = []

    for path in sorted(VOCA_DIR.glob("*.txt")):
        stat = path.stat()
        mtime_str = datetime.datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        name = path.name
        info = {
            "name": name,
            "size": stat.st_size,
            "modified_at": mtime_str,
        }
        if name.startswith("기출_"):
            m = re.match(r"^기출_(\d{4}-\d{2}-\d{2})(?:_(\d+))?\.txt$", name)
            info["date"] = m.group(1) if m else ""
            info["seq"] = int(m.group(2)) if (m and m.group(2)) else 0
            exam_files.append(info)
        else:
            m = re.match(r"^(\d{4}-\d{2}-\d{2})(?:_(\d+))?\.txt$", name)
            info["date"] = m.group(1) if m else ""
            info["seq"] = int(m.group(2)) if (m and m.group(2)) else 0
            voca_files.append(info)

    return {"voca_files": voca_files, "exam_files": exam_files}


def parse_exam_blocks(text: str, filename: str = "") -> List[Dict]:
    """기출_YYYY-MM-DD.txt 내용을 블록 구조 리스트로 파싱."""
    items: List[Dict] = []
    raw_blocks = [b.strip() for b in re.split(r"(?m)^===\s*$", text) if b.strip()]
    for block in raw_blocks:
        if block.startswith("#"):
            non_comment = [ln for ln in block.splitlines() if not ln.strip().startswith("#")]
            if not non_comment:
                continue
            block = "\n".join(non_comment).strip()
        if not block:
            continue

        record: Dict[str, str] = {"file": filename}
        current_key: Optional[str] = None
        for line in block.splitlines():
            m = re.match(r"^(WORD|SOURCE|URL|TITLE|DATE|QUESTION|ANSWER)\s*:\s*(.*)$", line)
            if m:
                current_key = m.group(1).lower()
                record[current_key] = m.group(2).strip()
            elif current_key in ("question", "answer"):
                record[current_key] = (record.get(current_key, "") + "\n" + line).strip()

        if record.get("word") and record.get("question"):
            items.append(record)
    return items


def format_exam_file(entries: List[Dict], filename: str, collected_at: str) -> str:
    """기출_YYYY-MM-DD.txt 파일 문자열 생성."""
    lines = [
        "# 기출문제 아카이브",
        f"# 수집일시: {collected_at}",
        f"# 파일명: {filename}",
        f"# 문항수: {len(entries)}",
        "# 형식: WORD / SOURCE / URL / TITLE / DATE / QUESTION / ANSWER (구분자: ===)",
        "",
    ]
    for e in entries:
        lines.append("===")
        lines.append(f"WORD: {e.get('word', '').strip()}")
        lines.append(f"SOURCE: {e.get('source', '').strip() or '웹 검색'}")
        lines.append(f"URL: {e.get('url', '').strip()}")
        clean_title = re.sub(r"[\r\n]+", " ", e.get("title", "").strip())
        lines.append(f"TITLE: {clean_title}")
        lines.append(f"DATE: {e.get('date', '').strip() or collected_at[:10]}")
        q_text = (e.get("question", "") or "").strip()
        lines.append(f"QUESTION: {q_text}")
        a_text = (e.get("answer", "") or "").strip()
        lines.append(f"ANSWER: {a_text}")
    lines.append("===")
    return "\n".join(lines) + "\n"


def save_exam_entries_for_date(new_entries: List[Dict], date_str: Optional[str] = None) -> Tuple[str, int]:
    """
    수집된 기출 자료를 ./voca/기출_YYYY-MM-DD.txt 에 병합 저장 (URL + WORD + TITLE 기준 중복 제거).
    자료가 0건이면 빈 파일을 만들지 않고 ("", 0) 반환.
    """
    if not new_entries:
        return ("", 0)

    VOCA_DIR.mkdir(parents=True, exist_ok=True)
    now = now_kst_or_local()
    if not date_str or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str):
        date_str = now.strftime("%Y-%m-%d")

    filename = f"기출_{date_str}.txt"
    target = VOCA_DIR / filename
    existing: List[Dict] = []
    if target.exists():
        existing = parse_exam_blocks(target.read_text(encoding="utf-8", errors="ignore"), filename)

    seen = set()
    merged: List[Dict] = []
    for item in existing + new_entries:
        key = (
            item.get("word", "").strip().lower(),
            item.get("url", "").strip().lower(),
            item.get("title", "").strip().lower()[:60],
            item.get("question", "").strip()[:80],
        )
        if key in seen:
            continue
        seen.add(key)
        merged.append(item)

    added_count = max(0, len(merged) - len(existing))
    content = format_exam_file(merged, filename, now.strftime("%Y-%m-%d %H:%M:%S"))
    target.write_text(content, encoding="utf-8")
    return (filename, added_count)


# ------------------------------------------------------------
# 크롤링 유틸리티 (BeautifulSoup 우선, 표준 html.parser 폴백)
# ------------------------------------------------------------
def http_fetch_text(url: str, timeout: int = 8) -> Tuple[str, str]:
    """URL HTML을 UTF-8/자동 디코딩으로 가져오기. (final_url, html_text) 반환."""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7",
    }
    if HAS_REQUESTS:
        resp = requests.get(url, headers=headers, timeout=timeout, allow_redirects=True)
        resp.raise_for_status()
        ctype = resp.headers.get("Content-Type", "")
        if "html" not in ctype.lower() and "text" not in ctype.lower():
            return (resp.url, "")
        resp.encoding = resp.apparent_encoding or resp.encoding or "utf-8"
        return (resp.url, resp.text)

    req = urllib.request.Request(url, headers=headers)
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        ctype = resp.headers.get("Content-Type", "")
        if "html" not in ctype.lower() and "text" not in ctype.lower():
            return (resp.geturl(), "")
        raw = resp.read(1_500_000)
        charset_match = re.search(r"charset=([\w\-]+)", ctype, re.I)
        enc = charset_match.group(1) if charset_match else "utf-8"
        try:
            return (resp.geturl(), raw.decode(enc, errors="replace"))
        except LookupError:
            return (resp.geturl(), raw.decode("utf-8", errors="replace"))


def strip_html_to_text(raw_html: str) -> str:
    """HTML에서 스크립트/스타일을 제거하고 읽기 좋은 본문 텍스트 추출."""
    if HAS_BS4:
        soup = BeautifulSoup(raw_html, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg", "header", "footer", "nav"]):
            tag.decompose()
        text = soup.get_text("\n")
    else:
        cleaned = re.sub(r"<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", raw_html, flags=re.S | re.I)
        cleaned = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", cleaned, flags=re.I)
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        text = html_lib.unescape(cleaned)

    lines = []
    for ln in text.splitlines():
        ln = re.sub(r"\s+", " ", ln).strip()
        if ln:
            lines.append(ln)
    return "\n".join(lines)


def unpack_ddg_url(href: str) -> str:
    """DuckDuckGo HTML 검색 결과의 리다이렉트 URL에서 실제 대상 URL 추출."""
    if not href:
        return ""
    if href.startswith("//"):
        href = "https:" + href
    parsed = urllib.parse.urlparse(href)
    if "duckduckgo.com" in parsed.netloc and "/l/" in parsed.path:
        qs = urllib.parse.parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return urllib.parse.unquote(qs["uddg"][0])
    return href


def parse_ddg_results(raw_html: str) -> List[Dict[str, str]]:
    """DuckDuckGo HTML 검색 결과 페이지에서 (title, url, snippet) 추출."""
    results: List[Dict[str, str]] = []
    if HAS_BS4:
        soup = BeautifulSoup(raw_html, "html.parser")
        for node in soup.select(".result, .web-result"):
            a_tag = node.select_one("a.result__a, h2 a")
            if not a_tag:
                continue
            title = a_tag.get_text(" ", strip=True)
            url = unpack_ddg_url(a_tag.get("href", ""))
            snip_tag = node.select_one(".result__snippet, .result__body")
            snippet = snip_tag.get_text(" ", strip=True) if snip_tag else ""
            if url.startswith("http") and title:
                results.append({"title": title, "url": url, "snippet": snippet})
        return results

    link_matches = re.findall(
        r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
        raw_html,
        flags=re.S | re.I,
    )
    snip_matches = re.findall(
        r'<(?:a|div)[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</(?:a|div)>',
        raw_html,
        flags=re.S | re.I,
    )
    for i, (href, raw_title) in enumerate(link_matches):
        url = unpack_ddg_url(html_lib.unescape(href))
        title = html_lib.unescape(re.sub(r"<[^>]+>", " ", raw_title)).strip()
        snippet = ""
        if i < len(snip_matches):
            snippet = html_lib.unescape(re.sub(r"<[^>]+>", " ", snip_matches[i])).strip()
        if url.startswith("http") and title:
            results.append({"title": re.sub(r"\s+", " ", title), "url": url, "snippet": re.sub(r"\s+", " ", snippet)})
    return results


def has_exam_relevance(text: str) -> bool:
    """기출 문제/시험 문항 관련 텍스트인지 판별."""
    lower = text.lower()
    return any(kw.lower() in lower for kw in EXAM_KEYWORDS)


def extract_question_context(page_text: str, word: str, max_chars: int = 850) -> str:
    """웹페이지 본문에서 대상 단어가 포함된 기출/문항 구간을 발췌."""
    lines = page_text.splitlines()
    pattern = re.compile(re.escape(word), re.I)
    best_snippet = ""
    best_score = -1

    for idx, line in enumerate(lines):
        if not pattern.search(line):
            continue
        start = max(0, idx - 2)
        end = min(len(lines), idx + 5)
        chunk = "\n".join(lines[start:end]).strip()
        if len(chunk) < 35:
            continue
        score = sum(1 for kw in EXAM_KEYWORDS if kw.lower() in chunk.lower())
        if re.search(r"[①②③④⑤]|\(1\)|\(2\)|\(A\)", chunk):
            score += 2
        if score > best_score:
            best_score = score
            best_snippet = chunk

    if best_score < 1:
        return ""
    return best_snippet[:max_chars].strip()


def crawl_word_exam(word: str, max_results: int = 3) -> Dict:
    """단일 영어 단어에 대한 공개 기출 문제 검색 및 크롤링."""
    clean_word = re.sub(r"[^A-Za-z\-]", "", word).strip().lower()
    if len(clean_word) < 2:
        return {"word": word, "entries": [], "status": "skipped", "note": "유효하지 않은 단어"}

    entries: List[Dict] = []
    errors: List[str] = []
    date_today = now_kst_or_local().strftime("%Y-%m-%d")

    # 1) 사용자 정의 공개 사이트(CUSTOM_EXAM_SOURCES) 크롤링
    for src in CUSTOM_EXAM_SOURCES:
        url_tpl = src.get("search_url", "")
        if not url_tpl:
            continue
        try:
            search_url = url_tpl.format(word=urllib.parse.quote(clean_word))
            final_url, body = http_fetch_text(search_url, timeout=8)
            if not body:
                continue
            plain = strip_html_to_text(body)
            excerpt = extract_question_context(plain, clean_word)
            if excerpt:
                entries.append({
                    "word": clean_word,
                    "source": src.get("name", urllib.parse.urlparse(final_url).netloc),
                    "url": final_url,
                    "title": f"{clean_word} 기출 검색 결과",
                    "date": date_today,
                    "question": excerpt,
                    "answer": "",
                })
        except Exception as exc:
            errors.append(f"{src.get('name', 'custom')}: {exc}")

    # 2) DuckDuckGo HTML 공개 웹 검색 (API 키 불필요)
    query = f'"{clean_word}" (기출 OR 수능 OR 모의고사 OR 토익 OR 공무원 OR 빈칸) 영어'
    ddg_url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)

    search_results: List[Dict[str, str]] = []
    blocked = False
    try:
        _, ddg_html = http_fetch_text(ddg_url, timeout=8)
        if "anomaly" in ddg_html.lower() or "captcha" in ddg_html.lower():
            blocked = True
        else:
            search_results = parse_ddg_results(ddg_html)
    except Exception as exc:
        errors.append(f"search_error: {exc}")

    seen_urls = {e["url"] for e in entries}
    fetched_pages = 0
    for res in search_results:
        if len(entries) >= max_results:
            break
        url = res["url"]
        if url in seen_urls:
            continue
        lower_url = url.lower().split("?")[0]
        if any(lower_url.endswith(ext) for ext in SKIP_EXTENSIONS):
            continue

        combined = f"{res['title']} {res['snippet']}"
        if not has_exam_relevance(combined):
            continue

        domain = urllib.parse.urlparse(url).netloc.replace("www.", "")
        excerpt = ""
        if fetched_pages < 2:
            fetched_pages += 1
            try:
                _, page_html = http_fetch_text(url, timeout=6)
                if page_html:
                    plain = strip_html_to_text(page_html)
                    excerpt = extract_question_context(plain, clean_word)
            except Exception:
                excerpt = ""

        if not excerpt:
            snip = res["snippet"].strip()
            if len(snip) >= 25 and clean_word in combined.lower():
                excerpt = snip

        if excerpt:
            seen_urls.add(url)
            entries.append({
                "word": clean_word,
                "source": domain or "웹 검색",
                "url": url,
                "title": res["title"][:120],
                "date": date_today,
                "question": excerpt,
                "answer": "",
            })

    if entries:
        status = "found"
        note = f"{len(entries)}건 수집"
    elif blocked:
        status = "blocked"
        note = "검색 엔진 봇 확인(CAPTCHA) 감지됨 - 잠시 후 재시도하거나 CUSTOM_EXAM_SOURCES 설정 권장"
    elif errors:
        status = "network_error"
        note = f"네트워크/접속 오류 ({errors[0][:80]})"
    else:
        status = "not_found"
        note = "일치하는 공개 기출 자료 없음 (버튼 비활성화 유지)"

    return {"word": clean_word, "entries": entries, "status": status, "note": note}


# ------------------------------------------------------------
# HTTP 요청 핸들러
# ------------------------------------------------------------
class VocaRequestHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def end_headers(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_OPTIONS(self):
        self.send_response(HTTPStatus.NO_CONTENT)
        self.end_headers()

    def send_json(self, payload: Dict, status: int = 200):
        data = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_json_body(self) -> Dict:
        length = int(self.headers.get("Content-Length", "0") or 0)
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if path == "/api/health":
            files = list_voca_files()
            return self.send_json({
                "ok": True,
                "voca_dir": str(VOCA_DIR),
                "voca_count": len(files["voca_files"]),
                "exam_count": len(files["exam_files"]),
                "bs4": HAS_BS4,
                "requests": HAS_REQUESTS,
                "custom_sources": len(CUSTOM_EXAM_SOURCES),
            })

        if path == "/api/voca/files":
            return self.send_json({"ok": True, **list_voca_files()})

        if path == "/api/voca/file":
            name = (qs.get("name") or [""])[0]
            target = safe_voca_path(name)
            if not target or not target.exists():
                return self.send_json({"ok": False, "error": "파일을 찾을 수 없습니다."}, status=404)
            content = target.read_text(encoding="utf-8", errors="ignore")
            return self.send_json({"ok": True, "name": target.name, "content": content})

        if path == "/api/voca/all":
            listed = list_voca_files()
            voca_payload = []
            for info in listed["voca_files"]:
                p = VOCA_DIR / info["name"]
                if p.exists():
                    voca_payload.append({
                        **info,
                        "content": p.read_text(encoding="utf-8", errors="ignore"),
                    })
            exam_payload = []
            all_exam_entries: List[Dict] = []
            for info in listed["exam_files"]:
                p = VOCA_DIR / info["name"]
                if p.exists():
                    txt = p.read_text(encoding="utf-8", errors="ignore")
                    parsed_items = parse_exam_blocks(txt, info["name"])
                    all_exam_entries.extend(parsed_items)
                    exam_payload.append({
                        **info,
                        "count": len(parsed_items),
                        "content": txt,
                    })
            return self.send_json({
                "ok": True,
                "voca_files": voca_payload,
                "exam_files": exam_payload,
                "exam_entries": all_exam_entries,
            })

        if path == "/api/exam/all":
            listed = list_voca_files()
            all_entries: List[Dict] = []
            for info in listed["exam_files"]:
                p = VOCA_DIR / info["name"]
                if p.exists():
                    all_entries.extend(parse_exam_blocks(p.read_text(encoding="utf-8", errors="ignore"), info["name"]))
            return self.send_json({"ok": True, "exam_files": listed["exam_files"], "entries": all_entries})

        if path == "/":
            self.path = "/voca.html" if (BASE_DIR / "voca.html").exists() else "/vocavoca_4.html"
        return super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        try:
            body = self.read_json_body()
        except Exception as exc:
            return self.send_json({"ok": False, "error": f"잘못된 JSON 요청: {exc}"}, status=400)

        if path == "/api/voca/save":
            now = now_kst_or_local()
            date_str = body.get("date") or now.strftime("%Y-%m-%d")
            created_at = now.strftime("%Y-%m-%d %H:%M:%S")
            filename = next_dated_filename(date_str, prefix="")
            target = VOCA_DIR / filename

            words = body.get("words")
            raw_content = body.get("content")
            if isinstance(words, list) and len(words) > 0:
                content = build_voca_txt(words, filename, created_at)
            elif isinstance(raw_content, str) and raw_content.strip():
                header_fixed = raw_content.replace("__FILENAME__", filename).replace("__CREATED_AT__", created_at)
                content = header_fixed if header_fixed.endswith("\n") else header_fixed + "\n"
            else:
                return self.send_json({"ok": False, "error": "저장할 단어가 없습니다."}, status=400)

            target.write_text(content, encoding="utf-8")
            return self.send_json({
                "ok": True,
                "filename": filename,
                "path": f"./voca/{filename}",
                "created_at": created_at,
                "content": content,
            })

        if path == "/api/exam/crawl":
            words_raw = body.get("words") or []
            if isinstance(words_raw, str):
                words_raw = [w.strip() for w in words_raw.split(",") if w.strip()]
            words = list(dict.fromkeys([str(w).strip().lower() for w in words_raw if str(w).strip()]))
            if not words:
                return self.send_json({"ok": False, "error": "검색할 단어가 없습니다."}, status=400)

            max_batch = min(25, len(words))
            target_words = words[:max_batch]
            date_str = body.get("date") or now_kst_or_local().strftime("%Y-%m-%d")

            all_found: List[Dict] = []
            report: List[Dict] = []
            for idx, w in enumerate(target_words):
                res = crawl_word_exam(w, max_results=3)
                all_found.extend(res["entries"])
                report.append({
                    "word": res["word"],
                    "found_count": len(res["entries"]),
                    "status": res["status"],
                    "note": res["note"],
                })
                if idx < len(target_words) - 1:
                    time.sleep(0.7)

            saved_filename, added_count = save_exam_entries_for_date(all_found, date_str=date_str)
            return self.send_json({
                "ok": True,
                "requested_count": len(target_words),
                "skipped_count": max(0, len(words) - max_batch),
                "found_total": len(all_found),
                "added_count": added_count,
                "saved_file": f"./voca/{saved_filename}" if saved_filename else "",
                "filename": saved_filename,
                "report": report,
            })

        if path == "/api/exam/save_manual":
            word = str(body.get("word", "")).strip().lower()
            question = str(body.get("question", "")).strip()
            if not word or not question:
                return self.send_json({"ok": False, "error": "단어와 문항 내용은 필수입니다."}, status=400)
            date_str = body.get("date") or now_kst_or_local().strftime("%Y-%m-%d")
            entry = {
                "word": word,
                "source": str(body.get("source", "")).strip() or "사용자 등록",
                "url": str(body.get("url", "")).strip(),
                "title": str(body.get("title", "")).strip() or f"{word} 기출 문항",
                "date": date_str,
                "question": question,
                "answer": str(body.get("answer", "")).strip(),
            }
            filename, added = save_exam_entries_for_date([entry], date_str=date_str)
            return self.send_json({
                "ok": True,
                "filename": filename,
                "path": f"./voca/{filename}",
                "added_count": added,
            })

        return self.send_json({"ok": False, "error": "지원하지 않는 API 경로입니다."}, status=404)

    def log_message(self, fmt: str, *args):
        sys.stdout.write(f"[{now_kst_or_local().strftime('%H:%M:%S')}] {fmt % args}\n")


def main():
    VOCA_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), VocaRequestHandler)
    print("=" * 60)
    print("영어 단어장 서버 (voca_server.py) 시작됨")
    print(f" - 추출단어장: http://{HOST}:{PORT}/vocavoca_4.html")
    print(f" - 종합단어장: http://{HOST}:{PORT}/voca.html")
    print(f" - 저장 폴더 : {VOCA_DIR}")
    print(f" - 파서 모듈 : {'BeautifulSoup4' if HAS_BS4 else '내장 html.parser'}")
    print("종료하려면 Ctrl+C를 누르세요.")
    print("=" * 60)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n서버를 종료합니다.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

```

---

### 2. HTML 코드 핵심 요약 및 저장 파일 안내

두 HTML 파일은 분량이 커서(수정된 `vocavoca_4.html`: 약 129KB, 신규 `voca.html`: 약 85KB) 위에서 생성·저장된 전체 파일을 바로 다운로드해 사용하실 수 있으며, 핵심 변경·구현 로직은 아래와 같습니다.

#### `vocavoca_4.html` 주요 변경 코드

* **사전 검색 확장 (발음기호 · 오디오 URL · 뜻 · 용례)** 및 **강세 음절 분리**:

```javascript
function extractAccentInfo(word, phonetic, syllables = null) {
  if (!phonetic) return syllables === 1 ? '1음절 (단일 강세)' : '-';
  const core = phonetic.replace(/^[\/\[\s]+|[\/\]\s]+$/g, '').trim();
  if (!core) return '-';
  if (!core.includes('ˈ') && !core.includes('ˌ')) {
    return syllables === 1 ? '1음절' : '강세 기호 없음';
  }
  const parts = (core.includes('.') ? core.split('.') : core.split(/(?=[ˈˌ])/))
    .map(p => p.trim()).filter(Boolean);
  return parts.map(p => p.includes('ˈ') ? `[${p}]` : p.includes('ˌ') ? `(${p})` : p).join(' · ');
}

```

* **`./voca` 폴더 TXT 저장 (생성일시 + 날짜별 일련번호)**:

```javascript
function buildVocaTxtContent(list, filename, createdAt) {
  const lines = [
    '# 추출단어장',
    `# 생성일시: ${createdAt}`,
    `# 파일명: ${filename}`,
    `# 단어수: ${list.length}`,
    '# 형식: 번호. [Lv.난이도] 단어 | 발음기호 | 강세표시 | 오디오URL | 뜻 | 용례 | 빈도',
    '-'.repeat(60)
  ];
  list.forEach((v, i) => {
    lines.push(
      `${i + 1}. [Lv.${v.level}] ${sanitizeTxtField(v.word)} | ${sanitizeTxtField(v.phonetic)} | ${sanitizeTxtField(v.accentText)} | ${sanitizeTxtField(v.audioUrl)} | ${sanitizeTxtField(v.meaning)} | ${sanitizeTxtField(v.example)} | ${v.count}`
    );
  });
  return lines.join('\n') + '\n';
}

```

* **추출단어장 저장 TXT 예시** (`./voca/2026-12-26.txt`):

```text
# 추출단어장
# 생성일시: 2026-12-26 12:45:00
# 파일명: 2026-12-26.txt
# 단어수: 1
# 형식: 번호. [Lv.난이도] 단어 | 발음기호 | 강세표시 | 오디오URL | 뜻 | 용례 | 빈도
------------------------------------------------------------
1. [Lv.3] resilient | /rɪˈzɪl.jənt/ | rɪ · [ˈzɪl] · jənt | https://example.com/resilient.mp3 | 회복력이 있는 ¦ 탄력적인 | She is resilient. | 2

```

#### `voca.html` 주요 구현 구조

* **기출 파일 포맷** (`./voca/기출_2026-12-26.txt`, 여러 줄 객관식·지문 보존):

```text
# 기출문제 아카이브
# 수집일시: 2026-12-26 12:50:00
# 파일명: 기출_2026-12-26.txt
# 문항수: 1
# 형식: WORD / SOURCE / URL / TITLE / DATE / QUESTION / ANSWER (구분자: ===)

===
WORD: resilient
SOURCE: 테스트 출처
URL: https://example.com/q1
TITLE: 2025 수능 기출 변형 테스트
DATE: 2026-12-26
QUESTION: 다음 빈칸에 들어갈 말로 가장 적절한 것은? ① resilient ② rigid
ANSWER: ①
===

```

* **액센트(강세) 별도 시각 표시 (`renderAccentView`)**: 주강세 `[ˈ...]`는 앰버 하이라이트+`●`, 부강세 `(ˌ...)`는 스카이 하이라이트+`◐`로 분리 렌더링합니다.
* **인쇄/PDF CSS (`@media print`)**: A4 가로(`landscape`) + 화이트 배경 고대비 테이블 전환, `body.print-exam-only`로 기출 팝업만 단독 인쇄합니다.
* **중복 단어 이동 (`openDupModal`)**: 중복 아이콘(`🔁 ×2`, `🔥 ×3+`) 클릭 → 파일별 출현 모달 → **`이동 →`** 클릭 시 필터를 자동 초기화하고 해당 `YYYY-MM-DD.txt` 단어장 화면으로 이동해 대상 단어를 3회 점멸 강조합니다.

세 파일 모두 `py_compile` 및 구조·단위 테스트(동일 날짜 일련번호 증가, `|` 문자 `¦` 치환, 기출 파싱·중복 병합 방지, 경로 트래버설 차단, HTML `<script>` 태그 짝 검사)를 통과했습니다. 기출 크롤링 대상으로 연동하고 싶은 특정 공개 기출 사이트 URL이 있다면 알려주시면 `CUSTOM_EXAM_SOURCES` 설정까지 맞춰 드리겠습니다.
