#!/usr/bin/env python3
"""
./voca 폴더의 단어장 .txt를 스캔하여:
1) ./voca/index.json 자동 생성
2) 로컬 기출 아카이브(./exam_archive 내 .txt/.pdf)에서 매칭 문항 추출
3) (--use-dict-cloze 옵션 시) Free Dictionary API 공개 예문 기반 빈칸 연습 문항 보조 생성
4) ./voca/기출_YYYY-MM-DD.txt 파일 저장

사용 예시:
  python crawl_gichul.py --voca-dir ./voca --archive-dir ./exam_archive --use-dict-cloze
"""
import argparse
import json
import os
import re
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path


DATE_RE = re.compile(r"(20\d{2})[-_.\s]?(\d{2})[-_.\s]?(\d{2})")
WORD_LINE_RE = re.compile(r"^\d+[\.\)\]]\s+")


def is_exam_file(name: str) -> bool:
    return name.startswith("기출_") or name.lower().startswith(("exam_", "gichul_"))


def extract_date(name: str) -> str:
    m = DATE_RE.search(name)
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}" if m else datetime.now().strftime("%Y-%m-%d")


def parse_words(txt_path: Path) -> list[str]:
    words = []
    seen = set()
    for raw in txt_path.read_text(encoding="utf-8-sig", errors="ignore").splitlines():
        line = WORD_LINE_RE.sub("", raw.strip())
        if not line or line.startswith(("#", "//")):
            continue
        first = re.split(r"[\t|:\-/]", line, maxsplit=1)[0]
        first = re.sub(r"[\[\(].*?[\]\)]", "", first).strip().lower()
        key = re.sub(r"^[^a-z]+|[^a-z'\-]+$", "", first)
        if len(key) >= 2 and re.match(r"^[a-z]", key) and key not in seen:
            seen.add(key)
            words.append(key)
    return words


def load_archive_chunks(archive_dir: Path | None) -> list[tuple[str, str]]:
    """로컬에 보관한 공식 기출 TXT/PDF에서 문항 후보 블록 로드"""
    if not archive_dir or not archive_dir.exists():
        return []
    chunks = []
    for p in sorted(archive_dir.rglob("*")):
        text = ""
        if p.suffix.lower() == ".txt":
            text = p.read_text(encoding="utf-8-sig", errors="ignore")
        elif p.suffix.lower() == ".pdf":
            try:
                from pypdf import PdfReader  # pip install pypdf
                reader = PdfReader(str(p))
                text = "\n".join((page.extract_text() or "") for page in reader.pages)
            except Exception as e:
                print(f"[경고] PDF 읽기 실패 ({p.name}): {e}")
                continue
        if not text:
            continue
        # 문제 번호(예: 21., [21]) 기준으로 간이 분할
        parts = re.split(r"\n(?=(?:\[?\d{1,3}\]?[\.\)]\s+))", text)
        for part in parts:
            cleaned = part.strip()
            if 40 <= len(cleaned) <= 2200:
                chunks.append((p.name, cleaned))
    return chunks


def fetch_dict_example(word: str) -> tuple[str, str] | None:
    url = f"https://api.dictionaryapi.dev/api/v2/entries/en/{urllib.parse.quote(word)}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "EngliBookVocaHelper/1.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        for meaning in data[0].get("meanings", []):
            for d in meaning.get("definitions", []):
                ex = d.get("example", "").strip()
                defn = d.get("definition", "").strip()
                if ex and re.search(rf"\b{re.escape(word)}\b", ex, re.I):
                    return ex, defn
    except Exception:
        return None
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--voca-dir", default="./voca")
    ap.add_argument("--archive-dir", default="./exam_archive")
    ap.add_argument("--use-dict-cloze", action="store_true")
    args = ap.parse_args()

    voca_dir = Path(args.voca_dir)
    voca_dir.mkdir(parents=True, exist_ok=True)
    archive_chunks = load_archive_chunks(Path(args.archive_dir))

    voca_files = sorted(
        p for p in voca_dir.iterdir()
        if p.is_file() and p.suffix.lower() == ".txt" and not is_exam_file(p.name)
    )

    for vf in voca_files:
        date_key = extract_date(vf.name)
        words = parse_words(vf)
        blocks = []

        for w in words:
            pattern = re.compile(rf"\b{re.escape(w)}\b", re.I)
            matched = [(src, txt) for src, txt in archive_chunks if pattern.search(txt)]

            if matched:
                for src, txt in matched[:2]:
                    blocks.append(
                        f"[WORD] {w}\n"
                        f"[SOURCE] 로컬 기출 아카이브 ({src})\n"
                        f"[DATE] {date_key}\n"
                        f"[QUESTION] {txt}\n"
                        f"[EXPLANATION] 공식 아카이브 파일({src})에서 '{w}' 포함 문항을 자동 추출했습니다."
                    )
            elif args.use_dict_cloze:
                res = fetch_dict_example(w)
                if res:
                    ex, defn = res
                    cloze = re.sub(rf"\b{re.escape(w)}\b", "_____", ex, flags=re.I)
                    blocks.append(
                        f"[WORD] {w}\n"
                        f"[SOURCE] Free Dictionary API 예문 빈칸 학습\n"
                        f"[DATE] {date_key}\n"
                        f"[QUESTION] 빈칸에 알맞은 단어를 고르세요:\n{cloze}\n"
                        f"[ANSWER] {w}\n"
                        f"[EXPLANATION] 영영 뜻: {defn}"
                    )
                time.sleep(0.25)  # polite rate limiting

        if blocks:
            out_path = voca_dir / f"기출_{date_key}.txt"
            out_path.write_text("\n---\n".join(blocks) + "\n", encoding="utf-8")
            print(f"[저장] {out_path} ({len(blocks)}문항)")

    # ./voca/index.json 갱신
    all_txt = sorted(p.name for p in voca_dir.iterdir() if p.is_file() and p.suffix.lower() == ".txt")
    idx_path = voca_dir / "index.json"
    idx_path.write_text(json.dumps({"files": all_txt}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[갱신] {idx_path} (총 {len(all_txt)}개 파일)")


if __name__ == "__main__":
    main()
