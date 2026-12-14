"""Local phonetic mouth cues from an already synthesized PCM reply."""

from __future__ import annotations

import asyncio
import json
import math
import os
import subprocess
import tempfile
import wave
from contextlib import suppress
from pathlib import Path

# Preserve the first four atlas poses used by the volume-based fallback.
VISEMES = {"X": 0, "A": 0, "B": 1, "C": 4, "D": 2, "E": 5, "F": 3}


def sample_visemes(output: bytes, step: float, count: int) -> list[int]:
    result = [0] * count
    for cue in json.loads(output)["mouthCues"]:
        start, end = float(cue["start"]), float(cue["end"])
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start <= end):
            raise ValueError("Invalid Rhubarb cue timing")
        first = min(count, round(start / step))
        following = min(count, round(end / step))
        result[first:following] = [VISEMES[cue["value"]]] * (following - first)
    return result


async def phonetic_track(
    executable: Path, pcm: bytes, sample_rate: int, step: float, count: int,
) -> list[int] | None:
    process = None
    with tempfile.TemporaryDirectory(prefix="decanat-visemes-") as directory:
        audio = Path(directory) / "reply.wav"
        cues = Path(directory) / "mouth.json"
        try:
            with wave.open(str(audio), "wb") as stream:
                stream.setnchannels(1)
                stream.setsampwidth(2)
                stream.setframerate(sample_rate)
                stream.writeframes(pcm)
            async with asyncio.timeout(2.5):
                process = await asyncio.create_subprocess_exec(
                    str(executable), "-r", "phonetic", "-f", "json", "--extendedShapes", "X",
                    "--threads", "1", "--quiet", "-o", str(cues), str(audio),
                    stdin=asyncio.subprocess.DEVNULL,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
                await process.wait()
            if process.returncode == 0:
                shapes = sample_visemes(cues.read_bytes(), step, count)
                if any(shapes):
                    return shapes
        except (OSError, KeyError, TypeError, ValueError, TimeoutError):
            return None
        finally:
            if process is not None and process.returncode is None:
                with suppress(ProcessLookupError):
                    process.kill()
                await process.wait()
    return None
