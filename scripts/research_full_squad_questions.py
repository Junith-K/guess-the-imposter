#!/usr/bin/env python3
"""Research question prompts from Full Squad videos without archiving transcripts.

The script:
1. Enumerates videos and Shorts from the Full Squad channel.
2. Keeps titles related to imposter/liar/faking games.
3. Reads English caption data in memory.
4. Selects at most one short question prompt from each video.
5. Writes the prompt, timestamp, title, and source URL to a text report.

Raw captions are never written to disk.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from yt_dlp import YoutubeDL


DEFAULT_CHANNEL = "https://www.youtube.com/@FullSquad"
TITLE_PATTERN = re.compile(
    r"impost|who.?s lying|guess(?:ing)? (?:the )?liar|who.?s faking|faking it",
    re.IGNORECASE,
)
QUESTION_PATTERN = re.compile(
    r"(?:^|(?<=[.!?])\s+)"
    r"((?:what|which|who|where|when|why|how|would|could|do|did|have|is|are|"
    r"can|should)\b[^?]{8,180}\?)",
    re.IGNORECASE,
)
META_PATTERNS = (
    "who is the imposter",
    "who's the imposter",
    "who was the imposter",
    "guess the imposter",
    "what's your question",
    "what is your question",
    "do you know the question",
    "are you the imposter",
    "is that your answer",
    "what did you put",
    "what are you saying",
    "why would you say that",
    "how about you",
    "what is that",
    "what do you think",
    "factor meals",
)
FILLER_QUESTIONS = {
    "what?",
    "why?",
    "who?",
    "where?",
    "when?",
    "how?",
    "are you?",
    "did you?",
    "do you?",
    "is it?",
    "what happened?",
    "what do you mean?",
}


@dataclass(frozen=True)
class Video:
    video_id: str
    title: str
    kind: str
    duration: int | None

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}"


@dataclass(frozen=True)
class Finding:
    video: Video
    question: str | None
    timestamp_seconds: int | None


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", default=DEFAULT_CHANNEL)
    parser.add_argument("--max-videos", type=int, default=200)
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument(
        "--exclude-report",
        type=Path,
        help="Skip video IDs already present in an earlier research report.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("research/full_squad_question_patterns.txt"),
    )
    return parser.parse_args()


def quiet_options(**overrides: Any) -> dict[str, Any]:
    options: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "socket_timeout": 20,
        "retries": 2,
    }
    options.update(overrides)
    return options


def enumerate_tab(channel: str, tab: str) -> list[Video]:
    url = f"{channel.rstrip('/')}/{tab}"
    options = quiet_options(extract_flat=True, playlistend=2500)
    with YoutubeDL(options) as ydl:
        data = ydl.extract_info(url, download=False) or {}

    videos: list[Video] = []
    for entry in data.get("entries") or []:
        if not entry:
            continue
        video_id = entry.get("id")
        title = (entry.get("title") or "").strip()
        if not video_id or not title or not TITLE_PATTERN.search(title):
            continue
        duration = entry.get("duration")
        videos.append(
            Video(
                video_id=video_id,
                title=title,
                kind=tab,
                duration=int(duration) if duration else None,
            )
        )
    return videos


def enumerate_videos(channel: str) -> list[Video]:
    long_form = enumerate_tab(channel, "videos")
    shorts = enumerate_tab(channel, "shorts")

    # Long-form episodes generally contain clearer host-read prompts. Mix them
    # with Shorts rather than allowing the much larger Shorts tab to dominate.
    ordered: list[Video] = []
    long_index = short_index = 0
    while long_index < len(long_form) or short_index < len(shorts):
        if long_index < len(long_form):
            ordered.append(long_form[long_index])
            long_index += 1
        for _ in range(4):
            if short_index < len(shorts):
                ordered.append(shorts[short_index])
                short_index += 1

    unique: list[Video] = []
    seen: set[str] = set()
    for video in ordered:
        if video.video_id not in seen:
            seen.add(video.video_id)
            unique.append(video)
    return unique


def caption_track(info: dict[str, Any]) -> dict[str, Any] | None:
    available = info.get("subtitles") or {}
    automatic = info.get("automatic_captions") or {}
    tracks = (
        available.get("en-orig")
        or available.get("en")
        or automatic.get("en-orig")
        or automatic.get("en")
        or []
    )
    for extension in ("json3", "vtt"):
        for track in tracks:
            if track.get("ext") == extension and track.get("url"):
                return track
    return None


def json3_text(payload: dict[str, Any]) -> tuple[str, list[tuple[int, int, int]]]:
    chunks: list[str] = []
    spans: list[tuple[int, int, int]] = []
    offset = 0
    for event in payload.get("events") or []:
        text = "".join(
            segment.get("utf8", "") for segment in event.get("segs") or []
        )
        text = text.replace("\n", " ").strip()
        if text:
            if chunks:
                offset += 1
            start = offset
            chunks.append(text)
            offset += len(text)
            spans.append((start, offset, int(event.get("tStartMs", 0)) // 1000))
    return " ".join(chunks), spans


def normalize_question(question: str) -> str:
    question = re.sub(r"\s+", " ", question).strip(" -–—\">")
    question = re.sub(r"^(?:and|okay|all right|so|then)\s*,?\s+", "", question, flags=re.I)
    return question[:1].upper() + question[1:]


def question_score(question: str, full_text: str) -> int:
    lowered = question.lower()
    words = re.findall(r"[a-z']+", lowered)
    if not 5 <= len(words) <= 24:
        return -100
    if any(marker in question for marker in (">>", "[", "]")):
        return -100
    letters = [character for character in question if character.isalpha()]
    if letters and sum(character.isupper() for character in letters) / len(letters) > 0.45:
        return -100
    if lowered in FILLER_QUESTIONS:
        return -100
    if any(pattern in lowered for pattern in META_PATTERNS):
        return -100

    score = 0
    personal = bool(
        re.search(r"\b(you|your|yours|you've|you'd|you’ll|you'll)\b", lowered)
    )
    ranked = bool(
        re.search(
            r"\b(best|worst|most|least|favorite|rather|first|last|ever)\b",
            lowered,
        )
    )
    if personal:
        score += 4
    if 7 <= len(words) <= 16:
        score += 3
    if lowered.startswith(("what", "which", "who", "where", "how", "would")):
        score += 2
    if ranked:
        score += 2
    if not personal and not ranked and not lowered.startswith(("how many", "how much")):
        score -= 3

    position = full_text.lower().find(lowered)
    if position >= 0:
        preceding = full_text[max(0, position - 100) : position].lower()
        if "question" in preceding:
            score += 6
    return score


def timestamp_for_offset(
    offset: int, spans: list[tuple[int, int, int]]
) -> int | None:
    for start, end, timestamp in spans:
        if start <= offset < end:
            return timestamp
    earlier = [timestamp for start, _, timestamp in spans if start <= offset]
    return earlier[-1] if earlier else None


def extract_question(
    text: str, spans: list[tuple[int, int, int]]
) -> tuple[str | None, int | None]:
    # Preserve character offsets so a matched prompt maps back to the correct
    # caption event and timestamp.
    text = text.strip()
    candidates: list[tuple[int, int, str, int | None]] = []
    for index, match in enumerate(QUESTION_PATTERN.finditer(text)):
        question = normalize_question(match.group(1))
        candidates.append(
            (
                question_score(question, text),
                -index,
                question,
                timestamp_for_offset(match.start(1), spans),
            )
        )
    candidates = [candidate for candidate in candidates if candidate[0] >= 3]
    if not candidates:
        return None, None
    best = max(candidates)
    return best[2], best[3]


def research_video(video: Video) -> Finding | None:
    options = quiet_options(skip_download=True)
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(video.url, download=False)
        if not info:
            return None
        track = caption_track(info)
        if not track or track.get("ext") != "json3":
            return None
        response = ydl.urlopen(track["url"])
        payload = json.loads(response.read().decode("utf-8"))
    text, spans = json3_text(payload)
    question, timestamp = extract_question(text, spans)
    return Finding(
        video=video,
        question=question,
        timestamp_seconds=timestamp,
    )


def safely_research_video(video: Video) -> Finding | None:
    try:
        return research_video(video)
    except Exception as error:  # One unavailable caption must not abort the run.
        print(f"skip {video.video_id}: {error}", file=sys.stderr)
        return None


def collect_findings(
    videos: list[Video], target: int, workers: int
) -> list[Finding]:
    findings: list[Finding] = []
    checked = 0
    worker_count = max(1, workers)
    batch_size = worker_count * 4

    # Small ordered batches let the script stop promptly once it has inspected
    # the requested number of caption tracks.
    with ThreadPoolExecutor(max_workers=worker_count) as executor:
        for start in range(0, len(videos), batch_size):
            batch = videos[start : start + batch_size]
            results = list(executor.map(safely_research_video, batch))
            checked += len(batch)
            for finding in results:
                if finding:
                    findings.append(finding)
                    clean = "prompt" if finding.question else "no clean prompt"
                    print(
                        f"[{len(findings):03d}/{target}] {clean}: "
                        f"{finding.video.title}",
                        file=sys.stderr,
                    )
                    if len(findings) >= target:
                        break
            if len(findings) >= target:
                break
            print(
                f"checked {checked}/{len(videos)} matching sources",
                file=sys.stderr,
            )

    return findings[:target]


def write_report(
    output: Path, findings: list[Finding], total_matches: int
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# Full Squad question-pattern research",
        "",
        (
            "This report represents caption tracks that were inspected in memory. "
            "It contains at most one short prompt candidate per source video and "
            "does not contain or archive full transcripts."
        ),
        (
            "Candidates are research notes only. The production question bank should "
            "use newly written, paraphrased pairs rather than copying these lines."
        ),
        "",
        f"Matching channel videos discovered: {total_matches}",
        f"Caption tracks inspected: {len(findings)}",
        f"Clean prompt candidates retained: {sum(bool(item.question) for item in findings)}",
        "",
    ]
    for index, finding in enumerate(findings, start=1):
        timestamp = finding.timestamp_seconds or 0
        minutes, seconds = divmod(timestamp, 60)
        source_url = f"{finding.video.url}&t={timestamp}s"
        lines.extend(
            [
                f"{index:03d}. {finding.question or '[No clean standalone prompt retained]'}",
                f"     Title: {finding.video.title}",
                f"     Timestamp: {minutes:02d}:{seconds:02d}",
                f"     Source: {source_url}",
                "",
            ]
        )
    output.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def main() -> int:
    args = parse_args()
    if args.max_videos < 1:
        raise SystemExit("--max-videos must be at least 1")
    videos = enumerate_videos(args.channel)
    if args.exclude_report and args.exclude_report.exists():
        excluded_ids = set(
            re.findall(
                r"youtube\.com/watch\?v=([A-Za-z0-9_-]{11})",
                args.exclude_report.read_text(encoding="utf-8"),
            )
        )
        videos = [video for video in videos if video.video_id not in excluded_ids]
        print(
            f"excluded {len(excluded_ids)} previously researched videos",
            file=sys.stderr,
        )
    print(f"discovered {len(videos)} matching videos", file=sys.stderr)
    findings = collect_findings(videos, args.max_videos, args.workers)
    write_report(args.output, findings, len(videos))
    print(f"wrote {len(findings)} findings to {args.output}")
    return 0 if len(findings) >= args.max_videos else 2


if __name__ == "__main__":
    raise SystemExit(main())
