#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
./voca 로컬 자동 입출력 서버 + robots.txt 준수 기출 수집 스크립트 (표준 라이브러리 전용)
실행:
  python voca_crawler.py
  → http://127.0.0.1:8765/vocavoca_3.html
  → http://127.0.0.1:8765/voca.html
"""

import argparse
import html as html_lib
import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import datetime
from html.parser import HTMLParser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
VOCA_DIR = BASE_DIR / "voca"
VOCA_DIR.mkdir(parents=True, exist_ok=True)


def now_parts():
    now = datetime.now()
    return now.strftime("%Y-%m-%d"), now.strftime("%Y-%m-%d %H:%M:%S")


def safe_voca_file(name: str):
    if not name or Path(name).name != name or not name.lower().endswith(".txt"):
        return None
    target = (VOCA_DIR / name).resolve()
    if target.parent != VOCA_DIR.resolve():
        return None
    return target


def next_vocab_filename(date_str: str) -> str:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date_str):
        date_str, _ = now_parts()
    base = f"{date_str}.txt"
    if not (VOCA_DIR / base).exists():
        return base
    seq = 1
    while (VOCA_DIR / f"{date_str}_{seq}.txt").exists():
        seq += 1
    return f"{date_str}_{seq}.txt"


def is_safe_public_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            return False
    return True


def allowed_by_robots(url: str, user_agent: str = "VocaCrawler/1.0") -> bool:
    parsed = urllib.parse.urlparse(url)
    robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
    rp = urllib.robotparser.RobotFileParser()
    try:
        req = urllib.request.Request(robots_url, headers={"User-Agent": user_agent})
        with urllib.request.urlopen(req, timeout=8) as resp:
            lines = resp.read().decode("utf-8", errors="ignore").splitlines()
        rp.parse(lines)
        return rp.can_fetch(user_agent, url)
    except Exception:
        # robots.txt가 없거나 응답 불가(404 등)인 경우 보수적으로 허용하되 필요 시 False로 변경 가능
        return True


class TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__()
        self._skip = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript"):
            self._skip = False
        if tag in ("p", "div", "br", "li", "h1", "h2", "h3", "h4", "td"):
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip and data.strip():
            self.parts.append(data)


def append_exam_file(filename: str, content: str, append: bool = True) -> Path:
    target = safe_voca_file(filename)
    if not target:
        raise ValueError("잘못된 파일명입니다.")
    if append and target.exists():
        old_text = target.read_text(encoding="utf-8", errors="ignore")
        parts = re.split(r"={5,}", content, maxsplit=1)
        body = parts[1].lstrip() if len(parts) > 1 else content
        final_text = old_text.rstrip() + "\n" + body
    else:
        final_text = content
    target.write_text(final_text, encoding="utf-8")
    return target


def crawl_url_for_words(url: str, words: list):
    if not is_safe_public_url(url):
        raise ValueError("허용되지 않은 URL입니다(공개 http/https 주소만 허용).")
    ua = "VocaCrawler/1.0"
    if not allowed_by_robots(url, ua):
        raise PermissionError("대상 사이트의 robots.txt 정책상 크롤링이 허용되지 않습니다.")

    req = urllib.request.Request(url, headers={"User-Agent": ua})
    with urllib.request.urlopen(req, timeout=15) as resp:
        raw = resp.read().decode("utf-8", errors="ignore")

    parser = TextExtractor()
    parser.feed(raw)
    text = html_lib.unescape(" ".join(parser.parts))
    sentences = [
        re.sub(r"\s+", " ", s).strip()
        for s in re.split(r"(?<=[.!?])\s+|\n+", text)
        if 20 <= len(s.strip()) <= 450
    ]

    date_str, dt_str = now_parts()
    blocks = [
        "# 기출문제",
        f"생성일시: {dt_str}",
        f"날짜: {date_str}",
        f"출처유형: url-crawl ({url})",
        "========================================",
        "",
    ]
    count = 0
    for w in words[:30]:
        clean_w = re.sub(r"[^A-Za-z-]", "", w).lower()
        if not clean_w:
            continue
        pat = re.compile(rf"\b{re.escape(clean_w)}(?:s|es|ed|ing|d)?\b", re.IGNORECASE)
        matched = [s for s in sentences if pat.search(s)][:2]
        for sent in matched:
            count += 1
            blocks.extend([
                f"[Q{count}] {clean_w}",
                f"출처: 웹 수집 ({urllib.parse.urlparse(url).netloc})",
                "유형: 예문·문맥 발췌",
                f"문제: 다음 문장에서 '{clean_w}'의 문맥상 의미를 확인하세요.",
                f"지문: {sent}",
                f"정답: {clean_w}",
                "해설: 지정한 공개 페이지에서 추출한 실제 문맥 문장입니다.",
                f"링크: {url}",
                "----------------------------------------",
                "",
            ])

    if count == 0:
        return None, 0, "해당 단어가 포함된 문장을 페이지에서 찾지 못했습니다."

    filename = f"기출_{date_str}.txt"
    append_exam_file(filename, "\n".join(blocks), append=True)
    return filename, count, f"{len(words[:30])}개 단어 검사 완료"


def generate_dict_practice(words: list):
    date_str, dt_str = now_parts()
    blocks = [
        "# 기출문제",
        f"생성일시: {dt_str}",
        f"날짜: {date_str}",
        "출처유형: dict-practice (사전 기반 연습문제 · 실제 기출 아님)",
        "========================================",
        "",
    ]
    count = 0
    for w in words[:20]:
        clean_w = re.sub(r"[^A-Za-z-]", "", w).lower()
        if not clean_w:
            continue
        api_url = f"https://api.dictionaryapi.dev/api/v2/entries/en/{urllib.parse.quote(clean_w)}"
        try:
            with urllib.request.urlopen(api_url, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        except Exception:
            continue

        meaning, example = "", ""
        for entry in data if isinstance(data, list) else []:
            for m in entry.get("meanings", []):
                pos = m.get("partOfSpeech", "")
                for d in m.get("definitions", []):
                    if not meaning and d.get("definition"):
                        meaning = f"[{pos}] {d['definition']}"
                    if not example and d.get("example"):
                        example = re.sub(r"\s+", " ", d["example"]).strip()
        if not meaning and not example:
            continue

        count += 1
        blank_ex = re.sub(rf"\b{re.escape(clean_w)}(?:s|es|ed|ing|d)?\b", "________", example, flags=re.I) if example else ""
        blocks.extend([
            f"[Q{count}] {clean_w}",
            "출처: [연습-사전기반] Free Dictionary API (실제 기출 아님)",
            "유형: 어휘·문맥 확인 연습",
            f"문제: {'다음 빈칸에 들어갈 알맞은 단어와 의미를 확인하세요.' if blank_ex else '다음 단어의 정의를 확인하세요.'}",
            *( [f"지문: {blank_ex}"] if blank_ex else [] ),
            f"정답: {clean_w}",
            f"해설: {meaning}" + (f"\n원문: {example}" if example else ""),
            "링크:",
            "----------------------------------------",
            "",
        ])

    if count == 0:
        return None, 0, "사전 API에서 예문/정의를 찾지 못했습니다."

    filename = f"기출_{date_str}.txt"
    append_exam_file(filename, "\n".join(blocks), append=True)
    return filename, count, "사전 기반 연습문제 생성 완료 (실제 기출 아님)"


class VocaHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(BASE_DIR), **kwargs)

    def _send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path == "/api/health":
            return self._send_json({"ok": True, "vocaDir": str(VOCA_DIR)})

        if parsed.path == "/api/files":
            files = []
            for p in sorted(VOCA_DIR.glob("*.txt")):
                ftype = "exam" if p.name.startswith(("기출_", "기출-", "exam_")) else "vocab"
                files.append({"name": p.name, "type": ftype, "size": p.stat().st_size})
            return self._send_json({"ok": True, "files": files})

        if parsed.path == "/api/file":
            qs = urllib.parse.parse_qs(parsed.query)
            name = (qs.get("name") or [""])[0]
            target = safe_voca_file(name)
            if not target or not target.exists():
                return self._send_json({"ok": False, "error": "파일 없음"}, status=404)
            data = target.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return

        return super().do_GET()

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        try:
            body = self._read_json()
        except Exception:
            return self._send_json({"ok": False, "error": "JSON 파싱 실패"}, status=400)

        if parsed.path == "/api/save-vocab":
            date_str = str(body.get("date") or now_parts()[0])
            content = str(body.get("content") or "")
            filename = next_vocab_filename(date_str)
            content = content.replace("파일명: AUTO_NAME", f"파일명: {filename}")
            (VOCA_DIR / filename).write_text(content, encoding="utf-8")
            return self._send_json({"ok": True, "filename": filename})

        if parsed.path == "/api/save-exam":
            date_str = str(body.get("date") or now_parts()[0])
            filename = str(body.get("filename") or f"기출_{date_str}.txt")
            if not filename.startswith("기출_"):
                filename = f"기출_{date_str}.txt"
            content = str(body.get("content") or "")
            append = bool(body.get("append", True))
            try:
                append_exam_file(filename, content, append=append)
                return self._send_json({"ok": True, "filename": filename})
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, status=400)

        if parsed.path == "/api/crawl":
            mode = body.get("mode", "url")
            words = body.get("words") or []
            url = str(body.get("url") or "").strip()
            try:
                if mode == "dict-practice":
                    fname, cnt, msg = generate_dict_practice(words)
                else:
                    if not url:
                        return self._send_json({"ok": False, "error": "URL을 입력하세요."}, status=400)
                    fname, cnt, msg = crawl_url_for_words(url, words)
                if not fname:
                    return self._send_json({"ok": False, "error": msg}, status=404)
                return self._send_json({"ok": True, "filename": fname, "count": cnt, "message": msg})
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, status=400)

        return self._send_json({"ok": False, "error": "알 수 없는 경로"}, status=404)


def main():
    ap = argparse.ArgumentParser(description="./voca 로컬 서버 및 기출 수집 도구")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--crawl-url", help="CLI로 지정 URL 즉시 수집")
    ap.add_argument("--words", default="", help="쉼표 구분 단어 목록")
    ap.add_argument("--dict-practice", action="store_true", help="사전 기반 연습문제 즉시 생성")
    args = ap.parse_args()

    if args.crawl_url or args.dict_practice:
        words = [w.strip() for w in args.words.split(",") if w.strip()]
        if args.dict_practice:
            fname, cnt, msg = generate_dict_practice(words)
        else:
            fname, cnt, msg = crawl_url_for_words(args.crawl_url, words)
        print(f"결과: {fname} ({cnt}문항) - {msg}")
        return

    server = ThreadingHTTPServer(("127.0.0.1", args.port), VocaHandler)
    print(f"로컬 서버 시작: http://127.0.0.1:{args.port}/voca.html")
    print(f"추출단어장:     http://127.0.0.1:{args.port}/vocavoca_3.html")
    print(f"저장 폴더:      {VOCA_DIR}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n서버 종료")


if __name__ == "__main__":
    main()