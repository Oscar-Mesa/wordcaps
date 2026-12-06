"""Subtitle documents and Wordcaps rendering services."""

import json
import math
import os
import re
import subprocess
from dataclasses import dataclass
from fractions import Fraction
from html import escape, unescape
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory, TemporaryFile
from threading import Event
from time import monotonic

from wordcaps.models import Cue as RenderCue
from wordcaps.models import Word
from wordcaps.render import OverlayRenderer
from wordcaps.style import load_style

ROOT = Path(__file__).resolve().parent
HIDDEN = subprocess.CREATE_NO_WINDOW
PREVIEW_FPS = 30

TIME = r"\d{2,}:\d{2}:\d{2}[,.]\d{3}"
TIMING = re.compile(rf"^\s*({TIME})\s*-->\s*({TIME})(?:\s.*)?$")
TAGS = re.compile(r"</?(?:font|i|b|u)\b[^>]*>", re.IGNORECASE)


def parse_time(value):
    value = value.strip().replace(",", ".")
    if ":" not in value:
        return round(float(value) * 1000)
    hours, minutes, seconds = value.split(":")
    return round((int(hours) * 3600 + int(minutes) * 60 + float(seconds)) * 1000)


def srt_time(value):
    seconds, ms = divmod(value, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{ms:03d}"


def estimate_words(text, start, end):
    words = text.split()
    if end - start < len(words):
        raise ValueError("The interval is too short for the number of words.")
    weights = [max(1, sum(char.isalnum() for char in word)) for word in words]
    total = sum(weights)
    remaining = end - start - len(words)
    elapsed = 0
    result = []
    for index, (word, weight) in enumerate(zip(words, weights, strict=False)):
        first = start + index + remaining * elapsed // total
        elapsed += weight
        last = start + index + 1 + remaining * elapsed // total
        result.append((word, first, last))
    return result


@dataclass
class Cue:
    words: list
    lines: list

    @property
    def start(self):
        return self.words[0][1]

    @property
    def end(self):
        return self.words[-1][2]

    @property
    def text(self):
        boundaries = {*self.lines}
        return "".join(
            ("" if index == 0 else "\n" if index in boundaries else " ") + word
            for index, (word, _, _) in enumerate(self.words)
        )


def line_breaks(text):
    count = 0
    breaks = []
    for line in text.splitlines()[:-1]:
        count += len(line.split())
        breaks.append(count)
    return sorted({index for index in breaks if 0 < index < len(text.split())})


def read_cues(path):
    content = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        data = json.loads(content)
        return [
            Cue(
                [
                    (word, round(start * 1000), round(end * 1000))
                    for word, start, end in cue["words"]
                ],
                (cue.get("lines") or [0])[1:],
            )
            for cue in data["cues"]
            if cue["words"]
        ], data.get("language") or "es"
    cues = []
    for block in re.split(r"\n[ \t]*\n", content.strip()):
        rows = block.splitlines()
        if rows and rows[0].strip().isdigit():
            rows.pop(0)
        match = TIMING.fullmatch(rows[0]) if rows else None
        if not match:
            raise ValueError("An SRT cue has an invalid timestamp.")
        start, end = map(parse_time, match.groups())
        text = unescape(TAGS.sub("", "\n".join(rows[1:]))).strip()
        if text:
            cues.append(Cue(estimate_words(text, start, end), line_breaks(text)))
    return cues, "es"


def edit_cue(cue, text, start, end):
    words = text.split()
    if not words or start < 0 or end <= start:
        raise ValueError("Enter a caption and a valid time range.")
    if len(words) == len(cue.words) and start == cue.start and end == cue.end:
        updated = [
            (word, first, last) for word, (_, first, last) in zip(words, cue.words, strict=False)
        ]
    else:
        updated = estimate_words(text, start, end)
    return Cue(updated, line_breaks(text))


def render_srt(cues, color=None):
    blocks = []
    for cue in cues:
        if not color:
            blocks.append((cue.start, cue.end, escape(cue.text, quote=False)))
            continue
        spans = list(re.finditer(r"\S+", cue.text))
        for index, ((_, start, end), span) in enumerate(zip(cue.words, spans, strict=False)):
            if index + 1 < len(cue.words):
                end = cue.words[index + 1][1]
            if end <= start:
                continue
            before, active, after = (
                escape(piece, quote=False)
                for piece in (cue.text[: span.start()], span.group(), cue.text[span.end() :])
            )
            blocks.append((start, end, f'{before}<font color="{color}">{active}</font>{after}'))
    return "".join(
        f"{index}\n{srt_time(start)} --> {srt_time(end)}\n{text}\n\n"
        for index, (start, end, text) in enumerate(sorted(blocks), 1)
    )


def render_json(cues, language):
    return (
        json.dumps(
            {
                "wordcaps": 1,
                "language": language,
                "cues": [
                    {
                        "words": [
                            [word, start / 1000, end / 1000] for word, start, end in cue.words
                        ],
                        **({"lines": [0, *cue.lines]} if cue.lines else {}),
                    }
                    for cue in cues
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n"
    )


def project_metadata(path):
    if path.suffix.lower() != ".json":
        return None
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    metadata = data.get("editor")
    if isinstance(metadata, dict) and metadata.get("version") == 1:
        return metadata
    return None


def project_video(path, metadata):
    value = metadata.get("video")
    if not isinstance(value, str) or not value:
        return None
    return (path.parent / Path(value)).resolve()


def save_project(path, cues, language, video, appearance, position, *, recovery_of=None):
    data = json.loads(render_json(cues, language))
    if video is not None:
        try:
            video = os.path.relpath(video, path.parent)
        except ValueError:
            video = str(video.resolve())
    data["editor"] = {
        "version": 1,
        "video": video,
        "appearance": appearance,
        "playhead_ms": position,
    }
    if recovery_of is not None:
        data["editor"]["recovery_of"] = str(recovery_of.resolve())
    temporary = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            prefix=".wordcaps-",
            suffix=".tmp",
            dir=path.parent,
            delete=False,
        ) as stream:
            temporary = Path(stream.name)
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def media_info(path):
    result = subprocess.run(
        [
            str(ROOT / "bin" / "ffprobe.exe"),
            "-v",
            "error",
            "-show_streams",
            "-show_format",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        check=True,
        creationflags=HIDDEN,
    )
    data = json.loads(result.stdout)
    video = next((item for item in data["streams"] if item["codec_type"] == "video"), None)
    if not video:
        raise ValueError("The file contains no video.")
    width, height = video["width"], video["height"]
    if any(
        abs(int(item.get("rotation", 0))) % 180 == 90 for item in video.get("side_data_list", [])
    ):
        width, height = height, width
    rate = video.get("avg_frame_rate")
    if not rate or rate == "0/0":
        rate = video.get("r_frame_rate")
    fps = Fraction(rate) if rate and rate != "0/0" else Fraction(30)
    duration = float(video.get("duration") or data["format"]["duration"])
    if fps <= 0 or duration <= 0:
        raise ValueError("The video needs a valid duration and frame rate.")
    return width, height, duration, fps


@dataclass(frozen=True)
class VisualStyle:
    font: str
    size: float
    stroke: float
    baseline: float
    highlight: str

    def overrides(self):
        return {
            "font": self.font,
            "size": self.size,
            "stroke": self.stroke,
            "baseline": self.baseline,
            "highlight": self.highlight,
        }


def preview_renderer(cues, width, height, scene_style, fps=PREVIEW_FPS):
    captions = [
        RenderCue(
            [Word(word, start / 1000, end / 1000) for word, start, end in cue.words],
            [0, *cue.lines] if cue.lines else None,
        )
        for cue in cues
    ]
    return OverlayRenderer(
        captions, load_style("reel", scene_style.overrides()), width, height, float(fps)
    )


def run_wordcaps(arguments, on_line):
    env = {
        **os.environ,
        "PATH": str(ROOT / "bin") + os.pathsep + os.environ["PATH"],
        "WORDCAPS_MODELS": str(ROOT / "models"),
        "TMP": str(ROOT / "tmp"),
        "TEMP": str(ROOT / "tmp"),
        "PYTHONIOENCODING": "utf-8",
        "WORDCAPS_REQUIRE_VULKAN": "1",
    }
    command = [str(ROOT / "venv" / "Scripts" / "wordcaps.exe"), *arguments]
    lines = []
    with subprocess.Popen(
        command,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
        creationflags=HIDDEN,
    ) as process:
        for line in process.stdout:
            line = line.strip()
            if line:
                lines.append(line)
                on_line(line)
        if process.wait():
            raise ValueError("\n".join(lines[-12:]) or "Wordcaps exited with an error.")


def transcribe_media(source, model, language, on_line):
    with TemporaryDirectory(dir=ROOT / "tmp") as temporary:
        output = Path(temporary) / "captions.json"
        run_wordcaps(
            [
                "transcribe",
                str(source),
                "-o",
                str(output),
                "--backend",
                "whisper.cpp",
                "--model",
                model,
                "--lang",
                language,
            ],
            on_line,
        )
        return read_cues(output)


class ExportCancelled(Exception):
    """The user stopped the render before it committed an output file."""


def check_cancelled(cancel):
    if cancel.is_set():
        raise ExportCancelled()


def export_video(video, output, cues, scene_style, on_line, cancel: Event, *, transparent):
    check_cancelled(cancel)
    width, height, duration, fps = media_info(video)
    renderer = preview_renderer(cues, width, height, scene_style, fps)
    count = math.ceil(duration * fps)
    frames = [
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgba",
        "-s",
        f"{width}x{height}",
        "-framerate",
        str(fps),
        "-i",
        "pipe:0",
    ]
    with TemporaryDirectory(prefix="wordcaps-", dir=output.parent) as temporary:
        render = Path(temporary) / output.name
        cmd = [
            str(ROOT / "bin" / "ffmpeg.exe"),
            "-hide_banner",
            "-v",
            "error",
            "-y",
            "-filter_threads",
            "2",
            "-filter_complex_threads",
            "2",
        ]
        if transparent:
            cmd += [
                *frames,
                "-c:v",
                "prores_ks",
                "-profile:v",
                "4444",
                "-threads:v",
                "2",
                "-pix_fmt",
                "yuva444p10le",
                "-vendor",
                "apl0",
            ]
        else:
            cmd += [
                "-threads",
                "2",
                "-i",
                str(video),
                *frames,
                "-filter_complex",
                "[0:v][1:v]overlay=0:0:eof_action=pass:format=auto[v]",
                "-map",
                "[v]",
                "-map",
                "0:a?",
                "-c:v",
                "h264_amf",
                "-quality",
                "balanced",
                "-rc",
                "cqp",
                "-qp_i",
                "18",
                "-qp_p",
                "18",
                "-pix_fmt",
                "nv12",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-movflags",
                "+faststart",
            ]
        with (
            TemporaryFile(dir=ROOT / "tmp") as errors,
            subprocess.Popen(
                [*cmd, str(render)],
                stdin=subprocess.PIPE,
                stderr=errors,
                creationflags=HIDDEN | subprocess.BELOW_NORMAL_PRIORITY_CLASS,
            ) as process,
        ):
            try:
                last = 0.0
                try:
                    for index, frame in enumerate(renderer.frames(count)):
                        check_cancelled(cancel)
                        process.stdin.write(frame)
                        now = monotonic()
                        if now - last > 0.25 or index + 1 == count:
                            percent = min(99, (index + 1) * 100 // count)
                            on_line(f"overlay {percent}%")
                            last = now
                    process.stdin.close()
                except BrokenPipeError:
                    pass
                while process.poll() is None:
                    if cancel.wait(0.08):
                        raise ExportCancelled()
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait()
            if process.returncode:
                errors.seek(0)
                raise ValueError(
                    errors.read().decode(errors="replace").strip()[-2400:]
                    or "FFmpeg exited with an error."
                )
        check_cancelled(cancel)
        os.replace(render, output)
        on_line("overlay 100%")


def insert_cues(existing, incoming, position):
    """Place imported cues at the playhead, preserving relative timing."""
    offset = position - min(cue.start for cue in incoming)
    adjusted = [
        Cue(
            [(word, start + offset, end + offset) for word, start, end in cue.words],
            cue.lines.copy(),
        )
        for cue in incoming
    ]
    for added in adjusted:
        if any(added.start < cue.end and added.end > cue.start for cue in existing):
            raise ValueError("The new captions overlap existing ones. Place the playhead in a gap.")
    merged = sorted([*existing, *adjusted], key=lambda cue: cue.start)
    return merged, next(index for index, cue in enumerate(merged) if cue is adjusted[0])


def new_cue_slot(cues, position, duration):
    """Start at the exact playhead position and stop before the next caption."""
    if any(cue.start <= position < cue.end for cue in cues):
        raise ValueError("The playhead is inside another caption. Place it in a gap.")
    next_start = min((cue.start for cue in cues if cue.start > position), default=duration)
    end = min(position + 1500, next_start, duration)
    if end - position < 80:
        raise ValueError("There is no room at that point. Zoom in and choose a gap.")
    return position, end


def retime_cue(cues, index, start, end):
    cue = cues[index]
    if end <= start or start < 0:
        raise ValueError("The caption needs a valid time range.")
    others = [item for n, item in enumerate(cues) if n != index]
    if any(start < other.end and end > other.start for other in others):
        raise ValueError("The caption overlaps another one. Drag it into a gap.")
    scale = (end - start) / (cue.end - cue.start)
    words = [
        (
            word,
            start + round((first - cue.start) * scale),
            start + round((last - cue.start) * scale),
        )
        for word, first, last in cue.words
    ]
    updated = Cue(words, cue.lines.copy())
    merged = sorted([*others, updated], key=lambda item: item.start)
    return merged, next(n for n, item in enumerate(merged) if item is updated)
