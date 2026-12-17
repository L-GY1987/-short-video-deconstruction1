"""Minimal ffprobe replacement backed by PyAV.

The deconstruction engine calls `ffprobe -of json <video>` and only reads
stream codec/type/width/height/frame-rate plus format duration/size.
This shim emits exactly those fields, so a system ffprobe is not required.
"""

import json
import os
import sys

import av

path = sys.argv[-1]
container = av.open(path)
streams = []
for stream in container.streams:
    codec_context = getattr(stream, "codec_context", None)
    entry = {
        "index": stream.index,
        "codec_type": stream.type,
        "codec_name": codec_context.name if codec_context else None,
    }
    if stream.type == "video":
        entry["width"] = int(stream.width)
        entry["height"] = int(stream.height)
        rate = stream.average_rate or stream.guessed_rate or stream.base_rate
        entry["r_frame_rate"] = (
            f"{rate.numerator}/{rate.denominator}" if rate else "0/1"
        )
    if stream.type == "audio":
        entry["sample_rate"] = str(int(stream.sample_rate or 0))
        entry["channels"] = len(stream.layout.channels) if stream.layout else 2
    streams.append(entry)

duration = (
    str(float(container.duration) / av.time_base) if container.duration else "0"
)
fmt = {"duration": duration, "size": str(os.path.getsize(path))}
print(json.dumps({"streams": streams, "format": fmt}, ensure_ascii=False))
