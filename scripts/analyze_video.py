#!/usr/bin/env python3
"""Deterministic helpers for the short-video-deconstruction skill."""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any


TEMP_MARKER = ".short-video-deconstruction-workspace"
DEFAULT_MIN_SEGMENT = 0.8
DEFAULT_MAX_SEGMENT = 3.0
DEFAULT_CHUNK_DURATION = 600.0
REQUIRED_HEADINGS = [
    "## 1. 视频基础信息与识别说明",
    "## 2. 这个视频好在哪里？",
    "## 3. 原视频完整逐字稿",
    "## 4. 文案整体结构表",
    "## 5. 黄金3秒与开场钩子",
    "## 6. 中段推进方式",
    "## 7. 结尾设计",
    "## 8. 原视频分镜拆解表",
    "## 9. 综合亮点",
]
VIDEO_PRESENTATION_TYPES = (
    "实验验证型",
    "场景短剧型",
    "对比反差型",
    "反转包袱型",
    "冲突升级型",
    "角色扮演型",
    "模仿戏仿型",
    "对话问答型",
    "独白吐槽型",
    "故事叙事型",
    "悬念揭秘型",
    "挑战任务型",
    "测评演示型",
    "观察纪实型",
    "混剪蒙太奇型",
)
STORYBOARD_HEADER = (
    "| 序号 | 片段时长(s) | 结构 | 画面内容 | 动作/表情 | 参考场景 | "
    "口播/台词/配音/字幕 | 助播配合 | 音乐/音效 |"
)


def choose_output_path(video: Path) -> Path:
    video = video.expanduser()
    base = video.with_name(f"{video.stem}_拆解报告.md")
    if not base.exists():
        return base
    index = 2
    while True:
        candidate = video.with_name(f"{video.stem}_拆解报告_{index}.md")
        if not candidate.exists():
            return candidate
        index += 1


def _ratio(value: str | int | float | None) -> float:
    if value is None:
        return 0.0
    text = str(value)
    if "/" in text:
        numerator, denominator = text.split("/", 1)
        denominator_value = float(denominator)
        return float(numerator) / denominator_value if denominator_value else 0.0
    return float(text)


def parse_ffprobe(payload: dict[str, Any]) -> dict[str, Any]:
    streams = payload.get("streams") or []
    video_stream = next(
        (stream for stream in streams if stream.get("codec_type") == "video"), None
    )
    if video_stream is None:
        raise ValueError("输入文件不包含视频流")
    audio_stream = next(
        (stream for stream in streams if stream.get("codec_type") == "audio"), None
    )
    format_data = payload.get("format") or {}
    duration = float(format_data.get("duration") or video_stream.get("duration") or 0)
    if duration <= 0:
        raise ValueError("无法读取有效的视频时长")
    return {
        "duration": duration,
        "size": int(format_data.get("size") or 0),
        "width": int(video_stream.get("width") or 0),
        "height": int(video_stream.get("height") or 0),
        "fps": _ratio(video_stream.get("r_frame_rate")),
        "video_codec": video_stream.get("codec_name") or "unknown",
        "has_audio": audio_stream is not None,
        "audio_codec": (audio_stream or {}).get("codec_name"),
        "sample_rate": int((audio_stream or {}).get("sample_rate") or 0),
        "channels": int((audio_stream or {}).get("channels") or 0),
    }


def format_timestamp(seconds: float) -> str:
    total_ms = max(0, int(round(seconds * 1000)))
    hours, remainder = divmod(total_ms, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    secs, millis = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{millis:03d}"


def build_segments(
    scene_times: list[float],
    duration: float,
    min_segment: float = 0.8,
    max_segment: float = 5.0,
) -> list[tuple[float, float]]:
    if duration <= 0:
        raise ValueError("视频时长必须大于 0")
    if min_segment <= 0 or max_segment < min_segment:
        raise ValueError("分段参数无效")

    boundaries = [0.0]
    for value in sorted(set(float(item) for item in scene_times)):
        if value <= 0 or value >= duration:
            continue
        if value - boundaries[-1] >= min_segment:
            boundaries.append(value)
    if duration - boundaries[-1] < min_segment and len(boundaries) > 1:
        boundaries.pop()
    boundaries.append(duration)

    expanded = [boundaries[0]]
    for end in boundaries[1:]:
        start = expanded[-1]
        gap = end - start
        if gap > max_segment:
            pieces = math.ceil(gap / max_segment)
            step = gap / pieces
            for index in range(1, pieces):
                expanded.append(round(start + step * index, 6))
        expanded.append(end)

    segments = []
    for start, end in zip(expanded, expanded[1:]):
        if end - start < min_segment and segments:
            previous_start, _ = segments[-1]
            segments[-1] = (previous_start, end)
        else:
            segments.append((start, end))
    return segments


def iter_time_chunks(duration: float, chunk_duration: float = DEFAULT_CHUNK_DURATION) -> list[tuple[float, float]]:
    if duration <= 0 or chunk_duration <= 0:
        raise ValueError("视频时长和分块时长必须大于 0")
    chunks: list[tuple[float, float]] = []
    start = 0.0
    while start < duration:
        length = min(chunk_duration, duration - start)
        chunks.append((round(start, 3), round(length, 3)))
        start += length
    return chunks


def iter_overlapping_audio_chunks(
    duration: float,
    core_duration: float = DEFAULT_CHUNK_DURATION,
    overlap: float = 5.0,
) -> list[tuple[float, float, float, float]]:
    if overlap < 0 or overlap >= core_duration:
        raise ValueError("音频重叠时长必须大于等于 0 且小于核心分块时长")
    chunks = []
    for core_start, core_length in iter_time_chunks(duration, core_duration):
        core_end = core_start + core_length
        extract_start = max(0.0, core_start - overlap)
        extract_end = min(duration, core_end + overlap)
        chunks.append(
            (
                round(core_start, 3),
                round(core_end, 3),
                round(extract_start, 3),
                round(extract_end - extract_start, 3),
            )
        )
    return chunks


def select_segments_for_core(
    segments: list[dict[str, Any]],
    core_start: float,
    core_end: float,
    is_last: bool,
) -> list[dict[str, Any]]:
    selected = []
    for item in segments:
        midpoint = (float(item["start"]) + float(item["end"])) / 2
        inside = core_start <= midpoint < core_end
        if is_last and abs(midpoint - core_end) <= 0.001:
            inside = True
        if inside:
            selected.append(item)
    return selected


def parse_scene_times(log: str) -> list[float]:
    values = re.findall(r"\bpts_time:([0-9]+(?:\.[0-9]+)?)", log)
    return [float(value) for value in values]


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run_command(command: list[str], label: str) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(command, check=True, capture_output=True, text=True)
    except subprocess.CalledProcessError as exc:
        details = (exc.stderr or exc.stdout or str(exc)).strip()
        if len(details) > 2000:
            details = details[-2000:]
        raise RuntimeError(f"{label}失败：{details}") from exc


def extract_audio(
    video: Path,
    output: Path,
    start: float = 0.0,
    duration: float | None = None,
) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [
        shutil.which("ffmpeg") or "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
    ]
    if start > 0:
        command.extend(["-ss", f"{start:.3f}"])
    if duration is not None:
        command.extend(["-t", f"{duration:.3f}"])
    command.extend([
        "-i",
        str(video),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(output),
    ])
    run_command(command, "FFmpeg 音频提取")


def detect_scene_times(
    video: Path,
    threshold: float = 0.30,
    start: float = 0.0,
    duration: float | None = None,
) -> list[float]:
    command = [
        shutil.which("ffmpeg") or "ffmpeg",
        "-hide_banner",
        "-v",
        "info",
    ]
    if start > 0:
        command.extend(["-ss", f"{start:.3f}"])
    if duration is not None:
        command.extend(["-t", f"{duration:.3f}"])
    command.extend([
        "-i",
        str(video),
        "-vf",
        f"select='gt(scene,{threshold:.2f})',showinfo",
        "-an",
        "-f",
        "null",
        "-",
    ])
    completed = run_command(command, "FFmpeg 场景检测")
    return [round(value + start, 6) for value in parse_scene_times(completed.stderr)]


def transcribe_audio(
    audio: Path,
    model_name: str = "Systran/faster-whisper-small",
    offset: float = 0.0,
) -> dict[str, Any]:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError(
            "缺少 faster-whisper。请先运行 scripts/setup_environment.sh"
        ) from exc

    model = WhisperModel(
        model_name,
        device="cpu",
        compute_type="int8",
    )
    iterator, info = model.transcribe(
        str(audio),
        language="zh",
        beam_size=5,
        vad_filter=True,
        word_timestamps=True,
    )
    segments = []
    for segment in iterator:
        text = segment.text.strip()
        avg_logprob = float(getattr(segment, "avg_logprob", 0.0))
        no_speech_prob = float(getattr(segment, "no_speech_prob", 0.0))
        if not text or avg_logprob < -0.9 or no_speech_prob > 0.6:
            text = "[听不清]"
        segments.append(
            {
                "start": round(float(segment.start) + offset, 3),
                "end": round(float(segment.end) + offset, 3),
                "text": text,
                "avg_logprob": round(avg_logprob, 4),
                "no_speech_prob": round(no_speech_prob, 4),
            }
        )
    return {
        "segments": segments,
        "language": info.language,
        "language_probability": float(info.language_probability),
        "duration": float(info.duration),
        "model": model_name,
    }


def extract_keyframes(
    video: Path,
    segments: list[tuple[float, float]],
    frame_dir: Path,
    start_index: int = 1,
) -> list[dict[str, Any]]:
    frame_dir.mkdir(parents=True, exist_ok=True)
    entries: list[dict[str, Any]] = []
    for index, (start, end) in enumerate(segments, start=start_index):
        midpoint = start + (end - start) / 2
        frame_path = _frame_path(frame_dir, index, start, end)
        command = [
            shutil.which("ffmpeg") or "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-ss",
            f"{midpoint:.3f}",
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-q:v",
            "2",
            str(frame_path),
        ]
        run_command(command, f"FFmpeg 关键帧提取（片段 {index}）")
        entries.append(
            {
                "index": index,
                "start": round(start, 3),
                "end": round(end, 3),
                "frame_path": str(frame_path),
            }
        )
    return entries


def _frame_path(frame_dir: Path, index: int, start: float, end: float) -> Path:
    midpoint = start + (end - start) / 2
    return frame_dir / f"{index:04d}_{midpoint:.3f}.jpg"


def build_segment_entries(
    segments: list[tuple[float, float]], workspace: Path
) -> list[dict[str, Any]]:
    frame_dir = workspace / "frames"
    entries: list[dict[str, Any]] = []
    for index, (start, end) in enumerate(segments, start=1):
        rounded_start = round(start, 3)
        rounded_end = round(end, 3)
        entries.append(
            {
                "index": index,
                "start": rounded_start,
                "end": rounded_end,
                "frame_path": str(
                    _frame_path(frame_dir, index, rounded_start, rounded_end)
                ),
            }
        )
    return entries


def transcript_pause_boundaries(
    transcript: list[dict[str, Any]], min_pause: float = 0.6
) -> list[float]:
    boundaries: list[float] = []
    for previous, current in zip(transcript, transcript[1:]):
        if float(current["start"]) - float(previous["end"]) >= min_pause:
            boundaries.append(float(current["start"]))
    return boundaries


def check_system_environment() -> dict[str, Any]:
    missing = [name for name in ("ffmpeg", "ffprobe") if shutil.which(name) is None]
    return {
        "ok": not missing,
        "missing": missing,
        "ffmpeg": shutil.which("ffmpeg"),
        "ffprobe": shutil.which("ffprobe"),
    }


def estimate_temp_bytes(duration: float, width: int, height: int) -> int:
    audio_chunk_bytes = min(duration, DEFAULT_CHUNK_DURATION) * 32_000
    raw_frame_batch_bytes = 20 * max(width, 1) * max(height, 1) * 3
    safety_bytes = 256 * 1024 * 1024
    return int(max(512 * 1024 * 1024, audio_chunk_bytes + raw_frame_batch_bytes + safety_bytes))


def preflight(video: Path) -> dict[str, Any]:
    video = video.expanduser().resolve()
    if not video.exists():
        raise ValueError(f"输入视频不存在：{video}")
    if not video.is_file():
        raise ValueError(f"输入路径不是文件：{video}")
    environment = check_system_environment()
    if not environment["ok"]:
        missing = ", ".join(environment["missing"])
        raise RuntimeError(f"缺少系统依赖：{missing}。可运行：brew install ffmpeg")
    if not video.parent.exists() or not video.parent.is_dir():
        raise ValueError(f"视频目录不存在：{video.parent}")
    if not os_access_writable(video.parent):
        raise PermissionError(f"视频目录不可写：{video.parent}")
    command = [
        environment["ffprobe"],
        "-v",
        "error",
        "-show_entries",
        "format=duration,size:stream=index,codec_type,codec_name,width,height,r_frame_rate,sample_rate,channels",
        "-of",
        "json",
        str(video),
    ]
    completed = run_command(command, "FFprobe 视频检查")
    metadata = parse_ffprobe(json.loads(completed.stdout))
    required_temp_bytes = estimate_temp_bytes(
        metadata["duration"], metadata["width"], metadata["height"]
    )
    free_temp_bytes = shutil.disk_usage(tempfile.gettempdir()).free
    if free_temp_bytes < required_temp_bytes:
        raise RuntimeError(
            "系统临时目录磁盘空间不足："
            f"需要至少 {required_temp_bytes} 字节，可用 {free_temp_bytes} 字节"
        )
    metadata["input_path"] = str(video)
    metadata["output_path"] = str(choose_output_path(video))
    metadata["temp_free_bytes"] = free_temp_bytes
    return metadata


def os_access_writable(path: Path) -> bool:
    import os

    return os.access(path, os.W_OK)


def _timestamp_seconds(value: str) -> float:
    hours, minutes, seconds = value.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def join_transcript_text(transcript: list[dict[str, Any]]) -> str:
    """Join ASR fragments for display while keeping their timed source in the manifest."""
    parts = [str(item.get("text") or "[听不清]").strip() for item in transcript]
    joined = "".join(part for part in parts if part)
    if not joined:
        return "本视频无可识别口播。"
    if joined[-1] not in "。！？!?；;":
        joined += "。"
    return joined


def _normalize_transcript_text(text: str) -> str:
    text = re.sub(
        r"(?:主播|助播|旁白(?:/画外音)?|画外音|说话人\d+)：",
        "",
        text,
    )
    return re.sub(r"[^0-9A-Za-z\u4e00-\u9fff\[\]]+", "", text).lower()


def _apply_transcript_corrections(
    source_text: str, corrections: dict[str, str] | None
) -> tuple[str, list[str]]:
    corrected = source_text
    errors: list[str] = []
    normalized_source_length = max(len(_normalize_transcript_text(source_text)), 1)
    affected_characters = 0
    for original, replacement in (corrections or {}).items():
        if not isinstance(original, str) or not isinstance(replacement, str):
            errors.append("逐字稿纠正映射的原文和修正文必须是文字")
            continue
        if not original.strip() or not replacement.strip() or original == replacement:
            errors.append("逐字稿纠正映射不得为空或保持原文不变")
            continue
        if original not in corrected:
            errors.append(f"逐字稿纠正原文不存在：{original}")
            continue
        occurrences = corrected.count(original)
        if occurrences != 1:
            errors.append(f"逐字稿纠正原文必须唯一定位：{original}")
            continue
        original_length = len(_normalize_transcript_text(original))
        replacement_length = len(_normalize_transcript_text(replacement))
        if original_length > 24 or replacement_length > 24:
            errors.append("逐字稿单项纠正范围过大，禁止整段替换")
            continue
        if original_length and not 0.4 <= replacement_length / original_length <= 2.5:
            errors.append("逐字稿单项纠正长度变化过大")
            continue
        affected_characters += max(original_length, replacement_length)
        corrected = corrected.replace(original, replacement, 1)
    if affected_characters > max(12, math.ceil(normalized_source_length * 0.35)):
        errors.append("逐字稿累计纠正范围过大，禁止大比例改写")
    return corrected, errors


def _presentation_type_errors(section: str) -> list[str]:
    errors: list[str] = []
    type_match = re.search(
        r"(?:\|\s*视频展现类型\s*\|\s*([^|\n]+)|视频展现类型[：:]\s*([^\n]+))",
        section,
    )
    reason_match = re.search(
        r"(?:\|\s*类型判断依据\s*\|\s*([^|\n]+)|类型判断依据[：:]\s*([^\n]+))",
        section,
    )
    if type_match is None:
        errors.append("第一章缺少视频展现类型")
        return errors
    value = next(group.strip() for group in type_match.groups() if group is not None)
    type_alternation = "|".join(re.escape(item) for item in VIDEO_PRESENTATION_TYPES)
    format_match = re.fullmatch(
        rf"\s*({type_alternation})（主）"
        rf"(?:\s*[＋+]\s*({type_alternation})"
        rf"(?:\s*[、,，]\s*({type_alternation}))?（辅）)?\s*",
        value,
    )
    if format_match is None:
        main_markers = re.findall(r"（主）", value)
        if len(main_markers) != 1 or not re.match(
            rf"^\s*(?:{type_alternation})（主）", value
        ):
            errors.append("视频展现类型必须且只能标记一个主类型")
        known = [item for item in VIDEO_PRESENTATION_TYPES if item in value]
        if len(set(known)) > 3:
            errors.append("视频展现类型最多包含两个辅助类型")
        if "复合型" in value or not known or not errors:
            errors.append("视频展现类型必须使用契约规定的类型和格式")
    else:
        selected_types = [item for item in format_match.groups() if item]
        if len(selected_types) != len(set(selected_types)):
            errors.append("视频展现类型的主类型和辅助类型不得重复")
    if reason_match is None:
        errors.append("第一章缺少类型判断依据")
    else:
        reason = next(group.strip() for group in reason_match.groups() if group is not None)
        if len(reason) < 8:
            errors.append("类型判断依据过短，必须结合原视频说明")
    return errors


def validate_report(
    report: str,
    duration: float,
    expected_transcript_segments: int | None = None,
    expected_transcript: list[dict[str, Any]] | None = None,
    transcript_corrections: dict[str, str] | None = None,
    correction_evidence: dict[str, str] | None = None,
    max_storyboard_segments: int | None = None,
    has_audio: bool | None = None,
) -> list[str]:
    errors: list[str] = []
    heading_positions: list[int] = []
    for heading in REQUIRED_HEADINGS:
        matches = list(
            re.finditer(rf"(?m)^{re.escape(heading)}\s*$", report)
        )
        if not matches:
            errors.append(f"缺少固定章节：{heading}")
            heading_positions.append(-1)
        elif len(matches) > 1:
            errors.append(f"固定章节重复：{heading}")
            heading_positions.append(matches[0].start())
        else:
            heading_positions.append(matches[0].start())
    existing_positions = [value for value in heading_positions if value >= 0]
    if existing_positions != sorted(existing_positions):
        errors.append("固定章节顺序不正确")
    numbered_headings = re.findall(r"(?m)^##\s+\d+\.\s*.*$", report)
    unexpected_headings = [
        heading for heading in numbered_headings if heading not in REQUIRED_HEADINGS
    ]
    if unexpected_headings:
        errors.append("报告包含固定九章之外的编号章节")
    if re.search(r"(?m)^#{1,6}\s*.*不确定项\s*$", report):
        errors.append("报告不得设置独立的不确定项章节")

    section_bodies: dict[str, str] = {}
    if len(existing_positions) == len(REQUIRED_HEADINGS) and existing_positions == sorted(
        existing_positions
    ):
        for index, heading in enumerate(REQUIRED_HEADINGS):
            heading_start = heading_positions[index]
            body_start = report.find("\n", heading_start) + 1
            body_end = (
                heading_positions[index + 1]
                if index + 1 < len(REQUIRED_HEADINGS)
                else len(report)
            )
            body = report[body_start:body_end].strip()
            section_bodies[heading] = body
            if not body:
                errors.append(f"章节内容为空：{heading}")

    if STORYBOARD_HEADER not in report:
        errors.append("分镜表缺少固定九列表头")

    first_section = section_bodies.get(REQUIRED_HEADINGS[0], "")
    if first_section:
        errors.extend(_presentation_type_errors(first_section))

    transcript_heading = REQUIRED_HEADINGS[2]
    analysis_text = report
    if transcript_heading in section_bodies:
        transcript_start = heading_positions[2]
        transcript_end = heading_positions[3]
        analysis_text = report[:transcript_start] + report[transcript_end:]
    analysis_text = re.sub(
        r"(?m)^(\|\s*\d+\s*\|(?:[^|\n]*\|){5})[^|\n]*(\|)",
        r"\1\2",
        analysis_text,
    )
    for forbidden in ("复刻", "优化建议", "改进建议", "缺点", "问题清单", "拍摄方案"):
        if forbidden in analysis_text:
            errors.append(f"报告分析部分包含禁用内容：{forbidden}")
    if (
        re.search(r"!\[[^\]]*\]\([^)]*\)", report)
        or re.search(r"<img\b", report, re.IGNORECASE)
        or re.search(
            r"\[[^\]]*\]\([^)]*\.(?:png|jpe?g|gif|webp)(?:[?#][^)]*)?\)",
            report,
            re.IGNORECASE,
        )
    ):
        errors.append("报告不得嵌入或引用图片")
    if any(token in report for token in ("<待分析>", "<待填写>", "TODO", "TBD")):
        errors.append("报告仍包含未填写占位符")

    timestamp_pattern = re.compile(
        r"\[(\d{2}:\d{2}:\d{2}\.\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}\.\d{3})\]"
    )
    transcript_body = section_bodies.get(transcript_heading, "")
    if timestamp_pattern.search(transcript_body) or re.search(
        r"(?<!\d)\d{1,2}:\d{2}:\d{2}(?:\.\d{1,3})?(?!\d)", transcript_body
    ):
        errors.append("最终逐字稿不得显示时间戳")
    transcript_paragraphs = [
        item.strip() for item in re.split(r"\n\s*\n", transcript_body) if item.strip()
    ]
    if len(transcript_paragraphs) != 1 or "\n" in transcript_body.strip():
        errors.append("最终逐字稿必须合并为一个连续段落")
    if re.search(r"(?m)^\s*(?:[-*+]\s+|\d+[.)、]\s*)", transcript_body):
        errors.append("最终逐字稿不得使用列表或逐行片段格式")
    role_labels = set(
        re.findall(r"(主播|助播|旁白(?:/画外音)?|画外音|说话人\d+)：", transcript_body)
    )
    if len(role_labels) == 1:
        errors.append("单人口播不得显示角色标签；多人内容须至少出现两个角色")
    if len(_normalize_transcript_text(transcript_body)) >= 12 and not re.search(
        r"[，。！？；：]", transcript_body
    ):
        errors.append("完整逐字稿必须使用正常中文标点")
    if expected_transcript is not None:
        source_text = join_transcript_text(expected_transcript)
        corrected_text, correction_errors = _apply_transcript_corrections(
            source_text, transcript_corrections
        )
        errors.extend(correction_errors)
        correction_keys = set((transcript_corrections or {}).keys())
        evidence_keys = set((correction_evidence or {}).keys())
        if correction_keys != evidence_keys:
            errors.append("逐字稿每项纠正都必须具有一一对应的证据记录")
        for original, evidence in (correction_evidence or {}).items():
            if not isinstance(evidence, str) or len(evidence.strip()) < 4:
                errors.append(f"逐字稿纠正证据无效：{original}")
        if _normalize_transcript_text(transcript_body) != _normalize_transcript_text(
            corrected_text
        ):
            errors.append("逐字稿存在未经证据映射的改写、删减或补写")
    if has_audio is True and expected_transcript_segments and not transcript_body.strip():
        errors.append("有音轨且有识别结果时必须保留完整逐字稿")

    storyboard_pattern = re.compile(
        r"(\d{2}:\d{2}:\d{2}\.\d{3})–(\d{2}:\d{2}:\d{2}\.\d{3})"
        r"（([0-9]+\.[0-9]{3})s）"
    )
    storyboard_body = section_bodies.get(REQUIRED_HEADINGS[7], "")
    storyboard_rows: list[list[str]] = []
    for line in storyboard_body.splitlines():
        if not line.startswith("|") or line == STORYBOARD_HEADER or re.match(
            r"^\|\s*:?-+", line
        ):
            continue
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells and cells[0].isdigit():
            storyboard_rows.append(cells)
    if not storyboard_rows:
        errors.append("分镜表缺少分镜数据行")
    if max_storyboard_segments is not None and len(storyboard_rows) > max_storyboard_segments:
        errors.append(
            "分镜片段数超过分析清单："
            f"最多 {max_storyboard_segments}，实际 {len(storyboard_rows)}"
        )

    previous_storyboard_end: float | None = None
    for expected_index, cells in enumerate(storyboard_rows, start=1):
        if len(cells) != 9:
            errors.append(f"分镜第 {expected_index} 行不是九列")
            continue
        if int(cells[0]) != expected_index:
            errors.append("分镜序号必须从 1 连续递增")
        match = storyboard_pattern.fullmatch(cells[1])
        if match is None:
            errors.append(f"分镜时间格式不规范：第 {expected_index} 行")
            continue
        start_text, end_text, displayed_duration = match.groups()
        start = _timestamp_seconds(start_text)
        end = _timestamp_seconds(end_text)
        if end < start:
            errors.append("分镜时间范围不是单调递增")
        if start > duration + 0.05 or end > duration + 0.05:
            errors.append("分镜时间范围超过视频时长")
        if abs((end - start) - float(displayed_duration)) > 0.01:
            errors.append(f"分镜标注时长不正确：第 {expected_index} 行")
        if previous_storyboard_end is None:
            if abs(start) > 0.05:
                errors.append("分镜时间线必须从 00:00:00.000 开始")
        elif abs(start - previous_storyboard_end) > 0.05:
            errors.append(f"分镜时间线存在空档或重叠：第 {expected_index} 行")
        previous_storyboard_end = end
    if previous_storyboard_end is not None and abs(previous_storyboard_end - duration) > 0.05:
        errors.append("分镜时间线未覆盖到视频结尾")
    return errors


def render_report_draft(
    metadata: dict[str, Any],
    transcript: list[dict[str, Any]],
    segments: list[dict[str, Any]],
    warnings: list[str],
) -> str:
    audio_status = "有" if metadata.get("has_audio") else "无"
    warning_text = "；".join(warnings) if warnings else "无"
    lines = [
        "# 原视频拆解报告",
        "",
        "## 1. 视频基础信息与识别说明",
        "",
        "| 项目 | 内容 |",
        "| --- | --- |",
        f"| 本地视频 | `{metadata.get('input_path', '')}` |",
        f"| 时长 | {float(metadata.get('duration', 0)):.3f}s |",
        f"| 分辨率 | {metadata.get('width', 0)}×{metadata.get('height', 0)} |",
        f"| 帧率 | {float(metadata.get('fps', 0)):.3f} fps |",
        f"| 视频编码 | {metadata.get('video_codec', 'unknown')} |",
        f"| 音轨 | {audio_status} |",
        f"| 音频编码 | {metadata.get('audio_codec') or '无'} |",
        f"| 识别说明 | {warning_text} |",
        "",
        "- 视频展现类型：<待分析>",
        "- 类型判断依据：<待分析>",
        "",
        "## 2. 这个视频好在哪里？",
        "",
        "<待分析>",
        "",
        "## 3. 原视频完整逐字稿",
        "",
    ]
    if transcript:
        lines.append(join_transcript_text(transcript))
    else:
        lines.append("本视频无可识别口播。")

    lines.extend(
        [
            "",
            "## 4. 文案整体结构表",
            "",
            "<待分析>",
            "",
            "## 5. 黄金3秒与开场钩子",
            "",
            "<待分析>",
            "",
            "## 6. 中段推进方式",
            "",
            "<待分析>",
            "",
            "## 7. 结尾设计",
            "",
            "<待分析>",
            "",
            "## 8. 原视频分镜拆解表",
            "",
            STORYBOARD_HEADER,
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for item in segments:
        start_value = float(item["start"])
        end_value = float(item["end"])
        time_range = (
            f"{format_timestamp(start_value)}–{format_timestamp(end_value)}"
            f"（{end_value - start_value:.3f}s）"
        )
        lines.append(
            f"| {item['index']} | {time_range} | <待分析> | <待分析> | <待分析> | "
            "<待分析> | <待分析> | <待分析> | <待分析> |"
        )
    lines.extend(
        [
            "",
            "## 9. 综合亮点",
            "",
            "<待分析>",
            "",
        ]
    )
    return "\n".join(lines)


def create_workspace() -> Path:
    workspace = Path(tempfile.mkdtemp(prefix="short-video-deconstruction-"))
    (workspace / TEMP_MARKER).write_text("created-by-short-video-deconstruction\n", encoding="utf-8")
    return workspace


def _attach_transcript(
    segments: list[dict[str, Any]], transcript: list[dict[str, Any]]
) -> None:
    for scene in segments:
        scene["transcript"] = [
            item
            for item in transcript
            if float(item["end"]) > float(scene["start"])
            and float(item["start"]) < float(scene["end"])
        ]


def _load_controlled_manifest(manifest_path: Path) -> tuple[dict[str, Any], Path]:
    manifest_path = manifest_path.expanduser().resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    workspace = Path(manifest["workspace"]).expanduser().resolve()
    temp_root = Path(tempfile.gettempdir()).resolve()
    if (
        manifest_path.parent != workspace
        or workspace.parent != temp_root
        or not workspace.name.startswith("short-video-deconstruction-")
        or not (workspace / TEMP_MARKER).is_file()
    ):
        raise ValueError("manifest 不在受控临时工作区")
    frame_dir = (workspace / "frames").resolve()
    for item in manifest.get("segments", []):
        frame_path = Path(item["frame_path"]).expanduser().resolve()
        if frame_path.parent != frame_dir:
            raise ValueError("manifest 包含工作区外的关键帧路径")
    return manifest, workspace


def record_transcript_correction(
    manifest_path: Path, original: str, corrected: str, evidence: str
) -> dict[str, Any]:
    _, workspace = _load_controlled_manifest(manifest_path)
    if not original.strip() or not corrected.strip() or original == corrected:
        raise ValueError("逐字稿纠错的原文和修正文不得为空或相同")
    if len(evidence.strip()) < 4:
        raise ValueError("逐字稿纠错必须记录关键帧可见文字、音频或上下文证据")
    lock_path = workspace / ".manifest-correction.lock"
    with lock_path.open("a", encoding="utf-8") as lock_handle:
        fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
        manifest, _ = _load_controlled_manifest(manifest_path)
        transcription = manifest.setdefault("transcription", {})
        corrections = transcription.setdefault("corrections", {})
        source_text = join_transcript_text(transcription.get("segments", []))
        current_text, current_errors = _apply_transcript_corrections(
            source_text, corrections
        )
        if current_errors:
            raise ValueError("现有逐字稿纠错映射无效：" + "；".join(current_errors))
        if original not in current_text:
            raise ValueError(f"逐字稿纠错原文不存在：{original}")
        corrections[original] = corrected
        transcription.setdefault("correction_evidence", {})[original] = evidence.strip()
        _, correction_errors = _apply_transcript_corrections(source_text, corrections)
        if correction_errors:
            raise ValueError("逐字稿纠错映射无效：" + "；".join(correction_errors))
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=workspace,
            prefix=".manifest-correction.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            json.dump(manifest, temporary, ensure_ascii=False, indent=2)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary_path = Path(temporary.name)
        try:
            os.replace(temporary_path, manifest_path.expanduser().resolve())
        finally:
            temporary_path.unlink(missing_ok=True)
    return {
        "ok": True,
        "original": original,
        "corrected": corrected,
        "evidence": evidence.strip(),
        "corrections": len(corrections),
    }


def extract_keyframe_batch(
    manifest_path: Path, start_index: int, limit: int = 20
) -> dict[str, Any]:
    if start_index < 1 or limit < 1 or limit > 20:
        raise ValueError("关键帧批次要求 start-index >= 1 且 1 <= limit <= 20")
    manifest, workspace = _load_controlled_manifest(manifest_path)
    selected = manifest["segments"][start_index - 1 : start_index - 1 + limit]
    if not selected:
        return {"segments": [], "next_index": None, "remaining": 0}
    tuples = [(float(item["start"]), float(item["end"])) for item in selected]
    entries = extract_keyframes(
        Path(manifest["source_path"]),
        tuples,
        workspace / "frames",
        start_index=start_index,
    )
    try:
        for expected, actual in zip(selected, entries):
            if Path(expected["frame_path"]).resolve() != Path(actual["frame_path"]).resolve():
                raise RuntimeError("生成的关键帧路径与 manifest 不一致")
            actual["transcript"] = expected.get("transcript", [])
    except Exception:
        for actual in entries:
            Path(actual["frame_path"]).unlink(missing_ok=True)
        raise
    next_index = start_index + len(entries)
    total = len(manifest["segments"])
    return {
        "segments": entries,
        "next_index": next_index if next_index <= total else None,
        "remaining": max(0, total - next_index + 1),
    }


def release_keyframe_batch(
    manifest_path: Path, start_index: int, limit: int = 20
) -> dict[str, Any]:
    if start_index < 1 or limit < 1 or limit > 20:
        raise ValueError("关键帧批次要求 start-index >= 1 且 1 <= limit <= 20")
    manifest, workspace = _load_controlled_manifest(manifest_path)
    selected = manifest["segments"][start_index - 1 : start_index - 1 + limit]
    missing_frames = [
        int(item["index"])
        for item in selected
        if not Path(item["frame_path"]).is_file()
    ]
    if missing_frames:
        preview = ", ".join(str(value) for value in missing_frames[:10])
        raise ValueError(f"关键帧尚未生成，不能标记为已查看：{preview}")
    released = 0
    for item in selected:
        frame_path = Path(item["frame_path"])
        if frame_path.exists():
            frame_path.unlink()
            released += 1
    inspected = set(int(value) for value in manifest.get("inspected_indices", []))
    inspected.update(int(item["index"]) for item in selected)
    manifest["inspected_indices"] = sorted(inspected)
    manifest_path = Path(manifest["manifest_path"])
    temporary = workspace / ".analysis_manifest.json.tmp"
    temporary.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    os.replace(temporary, manifest_path)
    return {"released": released, "start_index": start_index, "limit": limit}


def prepare_analysis(
    video: Path,
    model_name: str = "Systran/faster-whisper-small",
    scene_threshold: float = 0.30,
    min_segment: float = 0.8,
    max_segment: float = 3.0,
) -> dict[str, Any]:
    metadata = preflight(video)
    source = Path(metadata["input_path"])
    source_hash_before = file_sha256(source)
    workspace = create_workspace()
    warnings: list[str] = []
    try:
        chunks = iter_time_chunks(float(metadata["duration"]), DEFAULT_CHUNK_DURATION)
        transcript_result: dict[str, Any]
        if metadata["has_audio"]:
            transcript_segments: list[dict[str, Any]] = []
            first_info: dict[str, Any] | None = None
            audio_dir = workspace / "audio"
            audio_dir.mkdir(parents=True, exist_ok=True)
            audio_chunks = iter_overlapping_audio_chunks(
                float(metadata["duration"]), DEFAULT_CHUNK_DURATION, 5.0
            )
            for chunk_index, (
                core_start,
                core_end,
                extract_start,
                extract_length,
            ) in enumerate(audio_chunks, start=1):
                audio_path = audio_dir / f"{chunk_index:04d}.wav"
                extract_audio(
                    source,
                    audio_path,
                    start=extract_start,
                    duration=extract_length,
                )
                chunk_result = transcribe_audio(
                    audio_path,
                    model_name=model_name,
                    offset=extract_start,
                )
                audio_path.unlink(missing_ok=True)
                if first_info is None:
                    first_info = chunk_result
                transcript_segments.extend(
                    select_segments_for_core(
                        chunk_result["segments"],
                        core_start,
                        core_end,
                        is_last=chunk_index == len(audio_chunks),
                    )
                )
            transcript_result = {
                "segments": transcript_segments,
                "language": (first_info or {}).get("language"),
                "language_probability": (first_info or {}).get(
                    "language_probability", 0.0
                ),
                "duration": metadata["duration"],
                "model": model_name,
                "chunks": len(audio_chunks),
            }
            if not transcript_result["segments"]:
                warnings.append("检测到音轨，但未识别到可用口播")
        else:
            transcript_result = {
                "segments": [],
                "language": None,
                "language_probability": 0.0,
                "duration": metadata["duration"],
                "model": model_name,
                "chunks": len(chunks),
            }
            warnings.append("未检测到音轨；未检测到可识别口播")

        transcript_result["corrections"] = {}
        transcript_result["correction_evidence"] = {}

        scene_times: list[float] = []
        for chunk_start, chunk_length in chunks:
            scene_times.extend(
                detect_scene_times(
                    source,
                    threshold=scene_threshold,
                    start=chunk_start,
                    duration=chunk_length,
                )
            )
        scene_times.extend(transcript_pause_boundaries(transcript_result["segments"]))
        time_segments = build_segments(
            scene_times,
            float(metadata["duration"]),
            min_segment=min_segment,
            max_segment=max_segment,
        )
        segment_entries = build_segment_entries(time_segments, workspace)
        _attach_transcript(segment_entries, transcript_result["segments"])

        source_hash_after = file_sha256(source)
        if source_hash_after != source_hash_before:
            raise ValueError("原视频在预处理期间发生变化，已停止分析")

        draft_path = workspace / "report_draft.md"
        draft_path.write_text(
            render_report_draft(
                metadata,
                transcript_result["segments"],
                segment_entries,
                warnings,
            ),
            encoding="utf-8",
        )
        manifest_path = workspace / "analysis_manifest.json"
        manifest = {
            "source_path": str(source),
            "source_sha256": source_hash_before,
            "output_path": metadata["output_path"],
            "workspace": str(workspace),
            "manifest_path": str(manifest_path),
            "draft_path": str(draft_path),
            "metadata": metadata,
            "transcription": transcript_result,
            "segments": segment_entries,
            "inspected_indices": [],
            "warnings": warnings,
            "settings": {
                "model": model_name,
                "scene_threshold": scene_threshold,
                "min_segment": min_segment,
                "max_segment": max_segment,
                "chunk_duration": DEFAULT_CHUNK_DURATION,
            },
        }
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return {
            "workspace": str(workspace),
            "manifest_path": str(manifest_path),
            "draft_path": str(draft_path),
            "output_path": metadata["output_path"],
            "segments": len(segment_entries),
            "transcript_segments": len(transcript_result["segments"]),
            "warnings": warnings,
        }
    except Exception:
        cleanup_workspace(workspace)
        raise


def publish_report_without_overwrite(
    report: str, source: Path, preferred: Path
) -> Path:
    source = source.expanduser().resolve()
    candidate = preferred.expanduser().resolve()
    temporary = tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=candidate.parent,
        prefix=f".{candidate.stem}.",
        suffix=".tmp",
        delete=False,
    )
    temporary_path = Path(temporary.name)
    try:
        with temporary:
            temporary.write(report)
            temporary.flush()
            os.fsync(temporary.fileno())
        while True:
            try:
                os.link(temporary_path, candidate)
                break
            except FileExistsError:
                candidate = choose_output_path(source).resolve()
        temporary_path.unlink()
        return candidate
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise


def finalize_analysis(manifest_path: Path) -> dict[str, Any]:
    manifest_path = manifest_path.expanduser().resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    workspace = Path(manifest["workspace"]).expanduser().resolve()
    source = Path(manifest["source_path"]).expanduser().resolve()
    draft_path = Path(manifest["draft_path"]).expanduser().resolve()
    output_path = Path(manifest["output_path"]).expanduser().resolve()
    if manifest_path.parent != workspace or draft_path.parent != workspace:
        raise ValueError("manifest 或报告草稿不在受控临时工作区")
    expected_stem = re.compile(rf"^{re.escape(source.stem)}_拆解报告(?:_[2-9][0-9]*)?$")
    if (
        output_path.parent != source.parent
        or output_path.suffix != ".md"
        or expected_stem.fullmatch(output_path.stem) is None
    ):
        raise ValueError("最终报告必须位于视频同目录并符合命名规则")
    expected_hash = manifest["source_sha256"]
    current_hash = file_sha256(source)
    if current_hash != expected_hash:
        raise ValueError("原视频在分析期间发生变化，拒绝交付报告")
    required_indices = {int(item["index"]) for item in manifest["segments"]}
    inspected_indices = {int(value) for value in manifest.get("inspected_indices", [])}
    missing_indices = sorted(required_indices - inspected_indices)
    if missing_indices:
        preview = ", ".join(str(value) for value in missing_indices[:10])
        raise ValueError(f"关键帧尚未完成查看，缺少片段：{preview}")

    report = draft_path.read_text(encoding="utf-8")
    errors = validate_report(
        report,
        float(manifest["metadata"]["duration"]),
        expected_transcript_segments=len(manifest["transcription"]["segments"]),
        expected_transcript=manifest["transcription"]["segments"],
        transcript_corrections=manifest["transcription"].get("corrections", {}),
        correction_evidence=manifest["transcription"].get("correction_evidence", {}),
        max_storyboard_segments=len(manifest["segments"]),
        has_audio=bool(manifest["metadata"]["has_audio"]),
    )
    if errors:
        details = "\n".join(f"- {error}" for error in errors)
        raise ValueError(f"报告校验失败：\n{details}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path = publish_report_without_overwrite(report, source, output_path)

    cleanup_workspace(workspace)
    return {
        "output_path": str(output_path),
        "source_path": str(source),
        "source_sha256": current_hash,
    }


def cleanup_workspace(workspace: Path) -> None:
    workspace = workspace.expanduser().resolve()
    marker = workspace / TEMP_MARKER
    if not marker.is_file():
        raise ValueError(f"临时目录缺少安全标记，拒绝删除：{workspace}")
    temp_root = Path(tempfile.gettempdir()).resolve()
    if workspace.parent != temp_root or not workspace.name.startswith(
        "short-video-deconstruction-"
    ):
        raise ValueError(f"临时目录不在受控系统临时目录，拒绝删除：{workspace}")
    shutil.rmtree(workspace)


def _print_json(payload: dict[str, Any]) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Prepare, validate, and finalize a local short-video deconstruction report."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser("environment", help="Check system commands without changing anything.")

    preflight_parser = subparsers.add_parser("preflight", help="Validate one local video.")
    preflight_parser.add_argument("video", type=Path)

    prepare_parser = subparsers.add_parser(
        "prepare", help="Transcribe, detect scenes, and create a temporary report draft."
    )
    prepare_parser.add_argument("video", type=Path)
    prepare_parser.add_argument(
        "--model", default="Systran/faster-whisper-small"
    )
    prepare_parser.add_argument("--scene-threshold", type=float, default=0.30)
    prepare_parser.add_argument("--min-segment", type=float, default=0.8)
    prepare_parser.add_argument("--max-segment", type=float, default=3.0)

    validate_parser = subparsers.add_parser("validate", help="Validate a Markdown report.")
    validate_parser.add_argument("report", type=Path)
    validate_parser.add_argument("--duration", type=float, required=True)

    finalize_parser = subparsers.add_parser(
        "finalize", help="Validate, atomically publish, and clean a prepared report."
    )
    finalize_parser.add_argument("manifest", type=Path)

    correction_parser = subparsers.add_parser(
        "record-correction",
        help="Record one evidence-backed transcript correction in the temporary manifest.",
    )
    correction_parser.add_argument("manifest", type=Path)
    correction_parser.add_argument("--original", required=True)
    correction_parser.add_argument("--corrected", required=True)
    correction_parser.add_argument("--evidence", required=True)

    frames_parser = subparsers.add_parser(
        "frames", help="Extract one controlled batch of at most 20 keyframes."
    )
    frames_parser.add_argument("manifest", type=Path)
    frames_parser.add_argument("--start-index", type=int, required=True)
    frames_parser.add_argument("--limit", type=int, default=20)

    release_parser = subparsers.add_parser(
        "release-frames", help="Delete a previously inspected keyframe batch."
    )
    release_parser.add_argument("manifest", type=Path)
    release_parser.add_argument("--start-index", type=int, required=True)
    release_parser.add_argument("--limit", type=int, default=20)

    cleanup_parser = subparsers.add_parser("cleanup", help="Remove a marked workspace.")
    cleanup_parser.add_argument("workspace", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "environment":
            result = check_system_environment()
            _print_json(result)
            return 0 if result["ok"] else 2
        if args.command == "preflight":
            _print_json(preflight(args.video))
            return 0
        if args.command == "prepare":
            _print_json(
                prepare_analysis(
                    args.video,
                    model_name=args.model,
                    scene_threshold=args.scene_threshold,
                    min_segment=args.min_segment,
                    max_segment=args.max_segment,
                )
            )
            return 0
        if args.command == "validate":
            report = args.report.read_text(encoding="utf-8")
            errors = validate_report(report, args.duration)
            _print_json({"ok": not errors, "errors": errors})
            return 0 if not errors else 2
        if args.command == "finalize":
            _print_json(finalize_analysis(args.manifest))
            return 0
        if args.command == "record-correction":
            _print_json(
                record_transcript_correction(
                    args.manifest, args.original, args.corrected, args.evidence
                )
            )
            return 0
        if args.command == "frames":
            _print_json(
                extract_keyframe_batch(
                    args.manifest, start_index=args.start_index, limit=args.limit
                )
            )
            return 0
        if args.command == "release-frames":
            _print_json(
                release_keyframe_batch(
                    args.manifest, start_index=args.start_index, limit=args.limit
                )
            )
            return 0
        if args.command == "cleanup":
            cleanup_workspace(args.workspace)
            _print_json({"ok": True, "workspace": str(args.workspace)})
            return 0
    except Exception as exc:
        _print_json({"ok": False, "error": str(exc)})
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
