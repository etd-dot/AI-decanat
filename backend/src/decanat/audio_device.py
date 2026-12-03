from __future__ import annotations

import asyncio
import ctypes
import sys
import threading
import time
from collections import Counter
from contextlib import suppress
from pathlib import Path

import numpy as np

from decanat.contracts import State
from decanat.speech import EndpointDetector, SileroVAD

ECHO_TAIL_SECONDS = .24
SPEECH_FRAME_FADE_SECONDS = .04
LINEAR_AEC_WEIGHT = .85
# Capture arrives every 10 ms and continues while a cancelled reply shuts down.
CAPTURE_QUEUE_BLOCKS = 500


def stream_devices(input_device, output_device, sd):
    """Prefer the Windows default WASAPI endpoints without overriding staff choices.

    Format checks do not open capture. Keep PortAudio's default if the host or
    either endpoint cannot support our duplex format.
    """
    if input_device and output_device:
        return (input_device, output_device)
    if input_device or output_device:
        kind = "input" if input_device else "output"
        selected = sd.query_devices(input_device or output_device, kind)
        host = sd.query_hostapis(selected["hostapi"])
        other_kind = "output" if input_device else "input"
        peer = host[f"default_{other_kind}_device"]
        if peer < 0:
            raise ValueError("Выбранный аудиодрайвер требует явного выбора обоих устройств")
        return (input_device, peer) if input_device else (peer, output_device)
    if sys.platform == "win32":
        for host in sd.query_hostapis():
            if host["name"] != "Windows WASAPI":
                continue
            capture, render = host["default_input_device"], host["default_output_device"]
            if capture < 0 or render < 0:
                return None
            try:
                sd.check_input_settings(device=capture, channels=1, dtype="int16", samplerate=48000)
                sd.check_output_settings(device=render, channels=1, dtype="int16", samplerate=48000)
            except (sd.PortAudioError, ValueError):
                return None
            return (capture, render)
    return None


def validate_audio_selection(input_device: str, output_device: str) -> None:
    """Check the duplex format without opening the microphone."""
    try:
        import sounddevice as sd
    except ImportError as error:
        raise ValueError("Аудиосистема недоступна") from error
    try:
        capture, playback = stream_devices(input_device, output_device, sd)
        if sd.query_devices(capture, "input")["hostapi"] != sd.query_devices(playback, "output")["hostapi"]:
            raise ValueError("Выбери микрофон и динамики с одним аудиодрайвером, например Windows WASAPI")
        sd.check_input_settings(device=capture, channels=1, dtype="int16", samplerate=48000)
        sd.check_output_settings(device=playback, channels=1, dtype="int16", samplerate=48000)
    except sd.PortAudioError as error:
        raise ValueError("Выбранные устройства не поддерживают формат приложения. Выбери другую пару.") from error


def device_inventory() -> dict:
    """Enumerate device metadata without starting capture or speaker playback."""
    try:
        import sounddevice as sd

        hosts = sd.query_hostapis()
        devices = []
        for index, item in enumerate(sd.query_devices()):
            host = hosts[item["hostapi"]]["name"]
            devices.append(
                {
                    "index": index,
                    "name": item["name"],
                    "host_api": host,
                    "selection": f"{item['name']}, {host}",
                    "input_channels": item["max_input_channels"],
                    "output_channels": item["max_output_channels"],
                    "default_sample_rate": item["default_samplerate"],
                }
            )
        inputs = Counter(item["selection"] for item in devices if item["input_channels"])
        outputs = Counter(item["selection"] for item in devices if item["output_channels"])
        for device in devices:
            selection = device["selection"]
            device["selectable_input"] = bool(device["input_channels"] and inputs[selection] == 1)
            device["selectable_output"] = bool(device["output_channels"] and outputs[selection] == 1)
        return {
            "available": bool(devices),
            "devices": devices,
            "message": "" if devices else "Аудиоустройства не обнаружены в среде запуска",
        }
    except Exception:
        return {
            "available": False,
            "devices": [],
            "message": "Не удалось получить список аудиоустройств",
        }


class EchoCanceller:
    def __init__(self, library: Path):
        self.dll = ctypes.CDLL(str(library))
        pointer = ctypes.POINTER(ctypes.c_int16)
        self.dll.decanat_apm_create.restype = ctypes.c_void_p
        self.dll.decanat_apm_process.argtypes = [
            ctypes.c_void_p,
            pointer,
            pointer,
            ctypes.c_int,
            pointer,
        ]
        self.dll.decanat_apm_process.restype = ctypes.c_int
        self.dll.decanat_apm_destroy.argtypes = [ctypes.c_void_p]
        self._speech_frame = getattr(self.dll, "decanat_apm_speech_frame", None)
        if self._speech_frame:
            self._speech_frame.argtypes = [ctypes.c_void_p, pointer, ctypes.c_float, pointer]
            self._speech_frame.restype = ctypes.c_int
        self.handle = self.dll.decanat_apm_create()
        if not self.handle:
            raise RuntimeError("Не удалось создать WebRTC AEC")

    def process(self, captured: bytes, rendered: bytes, delay_ms: int) -> bytes:
        if not self.handle or len(captured) != 960 or len(rendered) != 960:
            raise ValueError("AEC ожидает открытый процессор и блоки по 480 PCM16 отсчётов")
        if not 0 <= delay_ms <= 500:
            raise ValueError("Задержка AEC должна быть в пределах 0–500 мс")
        capture = (ctypes.c_int16 * 480).from_buffer_copy(captured)
        render = (ctypes.c_int16 * 480).from_buffer_copy(rendered)
        clean = (ctypes.c_int16 * 160)()
        result = self.dll.decanat_apm_process(self.handle, capture, render, delay_ms, clean)
        if result:
            raise RuntimeError(f"WebRTC Audio Processing: {result}")
        return bytes(clean)

    def speech_frame(self, clean: bytes, weight: float) -> bytes:
        if not self._speech_frame or not self.handle:
            return clean
        source = (ctypes.c_int16 * 160).from_buffer_copy(clean)
        speech = (ctypes.c_int16 * 160)()
        if self._speech_frame(self.handle, source, weight, speech):
            return clean
        return bytes(speech)

    def close(self):
        if self.handle:
            self.dll.decanat_apm_destroy(self.handle)
            self.handle = None


class AudioDeviceAgent:
    """The backend owns audible playback; Unreal receives the same PCM for facial animation only.

    AEC is fed the actual output blocks from this duplex stream. There is no second audio player.
    """

    def __init__(self, controller, apm_library: Path):
        self.controller = controller
        self.vad = SileroVAD(Path(controller.settings.value.vad_model_path))
        self.apm = EchoCanceller(apm_library)
        self.detector = EndpointDetector()
        self._lock = threading.Lock()
        self._pcm = b""
        self._cursor = 0
        self._turn_id: str | None = None
        self._marks: list[tuple[int, int]] = []
        self._mark_cursor = 0
        self._input_peak: int | None = None
        self._output_test: asyncio.Event | None = None
        self._speech_echo_until = float("-inf")
        self._frames: asyncio.Queue = asyncio.Queue(maxsize=CAPTURE_QUEUE_BLOCKS)
        self._stream = None
        self._tasks = []
        self._queue = None
        self.ready = False
        self._closing = False
        self._failed = False

    def _enqueue(self, session_id: str | None, frame: bytes, speech_frame: bytes | None = None):
        if self._closing or self._failed:
            return
        if self._frames.full():
            # Never splice separated audio into one apparently valid question.
            while not self._frames.empty():
                self._frames.get_nowait()
            self._frames.put_nowait(None)
        self._frames.put_nowait((session_id, frame, speech_frame if speech_frame is not None else frame))

    def _fail(self):
        if self._closing or self._failed:
            return
        self._failed = True
        self.ready = False
        with self._lock:
            self._pcm = b""
            self._turn_id = None
        self.controller.emit(
            "error", code="audio_failed", message="Аудиосистема недоступна. Обратитесь к сотруднику"
        )
        asyncio.create_task(self.controller.finish("audio_failed"))

    def _callback(self, indata, outdata, frames, timing, status):
        if frames != 480 or self._closing or self._failed:
            outdata[:] = bytes(len(outdata))
            if frames != 480:
                self.loop.call_soon_threadsafe(self._fail)
            return
        captured_session = (self.controller.session_id
                            if self.controller.state != State.STANDING_UP else None)
        started = None
        finished = None
        progress = []
        with self._lock:
            if self._input_peak is not None:
                samples = np.frombuffer(indata, dtype="<i2").astype(np.int32)
                self._input_peak = max(self._input_peak, int(np.max(np.abs(samples))))
            first_sample = self._cursor // 2
            chunk = self._pcm[self._cursor : self._cursor + 960]
            self._cursor += len(chunk)
            rendered = chunk.ljust(960, b"\x00")
            outdata[:] = rendered
            if chunk and self._turn_id is not None:
                self._speech_echo_until = max(timing.currentTime, timing.outputBufferDacTime) + ECHO_TAIL_SECONDS
            if chunk and self._output_test is not None and self._cursor >= len(self._pcm):
                done, self._output_test = self._output_test, None
                self._pcm = b""
                self._cursor = 0
                delay = max(0.0, timing.outputBufferDacTime - timing.currentTime) + len(chunk) / 96000
                self.loop.call_soon_threadsafe(self.loop.call_later, delay, done.set)
            if self._turn_id and self._pcm:
                if first_sample == 0 and chunk:
                    delay = max(0.0, timing.outputBufferDacTime - timing.currentTime)
                    started = (self._turn_id, time.monotonic() + delay)
                while self._mark_cursor < len(self._marks):
                    sample, characters = self._marks[self._mark_cursor]
                    if sample > self._cursor // 2:
                        break
                    delay = max(
                        0.0,
                        timing.outputBufferDacTime
                        - timing.currentTime
                        + (sample - first_sample) / 48000,
                    )
                    progress.append((self._turn_id, characters, delay))
                    self._mark_cursor += 1
                if self._cursor >= len(self._pcm):
                    finished, self._turn_id = self._turn_id, None
        if started:
            self.loop.call_soon_threadsafe(self.controller.playback_clock, *started)
        for item in progress:
            self.loop.call_soon_threadsafe(self._schedule_progress, *item)
        if finished:
            output_delay = max(0.01, timing.outputBufferDacTime - timing.currentTime + 0.01)
            self.loop.call_soon_threadsafe(self._schedule_finished, finished, output_delay)
        delay = max(
            0, min(500, round((timing.outputBufferDacTime - timing.inputBufferAdcTime) * 1000))
        )
        try:
            clean = self.apm.process(bytes(indata), rendered, delay)
            echo_tail = self._speech_echo_until - timing.currentTime
            if captured_session is not None and echo_tail > 0:
                weight = LINEAR_AEC_WEIGHT * min(1., echo_tail / SPEECH_FRAME_FADE_SECONDS)
                speech_frame = self.apm.speech_frame(clean, weight)
            else:
                speech_frame = clean
        except (RuntimeError, ValueError):
            self.loop.call_soon_threadsafe(self._fail)
            return
        self.loop.call_soon_threadsafe(self._enqueue, captured_session, clean, speech_frame)

    def _schedule_finished(self, turn_id, delay):
        self.loop.call_later(delay, self.controller.playback_finished, turn_id)

    def _schedule_progress(self, turn_id, characters, delay):
        self.loop.call_later(delay, self.controller.playback_progress, turn_id, characters)

    async def test_input(self, duration: float = 3.0) -> dict:
        if not self.ready:
            raise RuntimeError("Микрофон недоступен")
        with self._lock:
            self._input_peak = 0
        try:
            await asyncio.sleep(duration)
            if not self.ready:
                raise RuntimeError("Микрофон отключён во время теста")
            with self._lock:
                peak = self._input_peak
            return {"peak": peak / 32768, "signal_detected": peak >= 184}
        finally:
            with self._lock:
                self._input_peak = None

    async def test_output(self, pcm: bytes) -> None:
        if not self.ready or not pcm or len(pcm) % 2:
            raise RuntimeError("Динамики недоступны")
        done = asyncio.Event()
        with self._lock:
            self._output_test = done
            self._pcm = pcm
            self._cursor = 0
            self._turn_id = None
        try:
            async with asyncio.timeout(len(pcm) / 96000 + 3):
                await done.wait()
            if not self.ready:
                raise RuntimeError("Динамики отключены во время теста")
        finally:
            with self._lock:
                self._pcm = b""
                self._cursor = 0
                self._output_test = None

    async def start(self):
        import sounddevice as sd

        self.loop = asyncio.get_running_loop()
        settings = self.controller.settings.value
        devices = stream_devices(settings.input_device, settings.output_device, sd)
        self._queue = self.controller.subscribe()

        def notify_finished():
            self.loop.call_soon_threadsafe(self._fail)

        self._stream = sd.RawStream(
            samplerate=48000,
            blocksize=480,
            channels=1,
            dtype="int16",
            device=devices,
            latency="low",
            callback=self._callback,
            finished_callback=notify_finished,
        )
        self._stream.start()
        self._tasks = [
            asyncio.create_task(self._events()),
            asyncio.create_task(self._recognition()),
        ]
        for task in self._tasks:
            task.add_done_callback(self._worker_done)
        self.ready = True

    def _worker_done(self, task):
        if self._closing or task.cancelled():
            return
        task.exception()
        self._fail()

    async def _events(self):
        import base64

        while True:
            event = await self._queue.get()
            if event.kind == "resync_required":
                raise RuntimeError("Audio event queue overflow")
            if event.kind in {"playback_stop", "cleared"}:
                with self._lock:
                    self._pcm = b""
                    self._cursor = 0
                    self._turn_id = None
                    self._marks = []
                    self._mark_cursor = 0
            elif event.kind == "playback_start":
                if event.session_id != self.controller.session_id or event.turn_id != self.controller.turn_id:
                    continue
                if event.payload["sample_rate"] != 48000:
                    self.controller.emit("audio_warning", message="Неверная частота синтеза речи")
                    continue
                with self._lock:
                    self._pcm = base64.b64decode(event.payload["audio_b64"])
                    self._cursor = 0
                    self._turn_id = event.turn_id
                    self._marks = [
                        (m["sample"], m["characters"]) for m in event.payload["speech_marks"]
                    ]
                    self._mark_cursor = 0
            if event.kind == "cleared":
                self.detector.reset()
                self.vad.reset()

    async def _recognition(self):
        pending = bytearray()
        pending_speech = bytearray()
        pending_session = None
        while True:
            item = await self._frames.get()
            if item is None:
                pending.clear()
                pending_speech.clear()
                self.detector.reset()
                self.vad.reset()
                if self.controller.active:
                    self.controller.emit(
                        "clarify", text="Аудио прервалось. Повторите вопрос, пожалуйста."
                    )
                continue
            session_id, cleaned, speech_frame = item
            if not self.controller.active or session_id != self.controller.session_id:
                pending.clear()
                pending_speech.clear()
                self.detector.reset()
                continue
            if pending_session != session_id:
                pending.clear()
                pending_speech.clear()
                self.detector.reset()
                self.vad.reset()
                pending_session = session_id
            pending.extend(cleaned)
            pending_speech.extend(speech_frame)
            while len(pending) >= 1024:
                frame = bytes(pending[:1024])
                speech_pcm = bytes(pending_speech[:1024])
                del pending[:1024]
                del pending_speech[:1024]
                if not self.controller.active:
                    self.detector.reset()
                    continue
                probability = self.vad.probability(
                    np.frombuffer(frame, dtype="<i2").astype(np.float32) / 32768
                )
                # Only the strongly cleaned signal can trigger recording. Whisper
                # receives the less attenuated speech, including buffered onset.
                started, utterance = self.detector.feed(speech_pcm, probability)
                if started:
                    await self.controller.interrupt()
                if self.detector.active:
                    self.controller.activity()
                if utterance and self.controller.active:
                    await self.controller.audio(utterance, 16000)

    async def close(self):
        self._closing = True
        self.ready = False
        if self._stream:
            with suppress(Exception):
                self._stream.stop()
            with suppress(Exception):
                self._stream.close()
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._queue:
            self.controller.unsubscribe(self._queue)
        self.apm.close()
