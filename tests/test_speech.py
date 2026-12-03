import asyncio
import sys
import threading
from types import SimpleNamespace

import pytest
from decanat.config import SettingsStore
from decanat.speech import Audio, EndpointDetector, LocalSpeech, speech_spans
from decanat.tts_text import normalize_for_tts


@pytest.mark.parametrize(
    ("text", "spoken"),
    [
        ("В кабинете 101.", "В кабинете сто один."),
        ("Заявление № 007.", "Заявление номер ноль ноль семь."),
        ("Аудитория Б-203.", "Аудитория Б-двести три."),
        ("С **10:00** до 16:00.", "С десяти часов до шестнадцати часов."),
        ("В 09:05.", "В девять часов пять минут."),
        ("10:30–16:15", "с десяти часов тридцати минут до шестнадцати часов пятнадцати минут"),
        ("До 03.12.2026.", "До третьего декабря две тысячи двадцать шестого года."),
        ("До 3 декабря 2026 года.", "До третьего декабря две тысячи двадцать шестого года."),
        ("В 2026 году.", "В две тысячи двадцать шестом году."),
        ("В течение 3 рабочих дней.", "В течение трёх рабочих дней."),
        ("3–5 дней.", "от трёх до пяти дней."),
        ("22 500 ₽; 3,5%.", "двадцать две тысячи пятьсот рублей; три целых пять десятых процента."),
        ("4.0102", "четыре запятая ноль один ноль два"),
        ("+7 (900) 123-45-67", "плюс семь девять ноль ноль один два три четыре пять шесть семь"),
    ],
)
def test_silero_receives_spoken_numbers(text, spoken):
    assert normalize_for_tts(text) == spoken


async def test_sherpa_keeps_recognizer_warm_and_uses_a_fresh_stream(monkeypatch, tmp_path):
    settings = SettingsStore(tmp_path)
    settings.value.asr_engine = "sherpa"
    settings.value.sherpa_model_dir = str(tmp_path)
    for name in ("model.onnx", "tokens.txt"):
        (tmp_path / name).touch()
    instances, streams = [], []

    class Stream:
        finished = False

        def accept_waveform(self, rate, samples):
            assert rate == 8000 and len(samples) == 8800

        def input_finished(self):
            self.finished = True

    class Recognizer:
        @classmethod
        def from_t_one_ctc(cls, **options):
            assert options["sample_rate"] == 8000
            instance = cls()
            instances.append(instance)
            return instance

        def create_stream(self):
            stream = Stream()
            streams.append(stream)
            return stream

        def is_ready(self, stream):
            assert stream.finished
            return False

        def get_result(self, stream):
            return "кабинет сто один"

    monkeypatch.setitem(sys.modules, "sherpa_onnx", SimpleNamespace(OnlineRecognizer=Recognizer))
    speech = LocalSpeech(settings)
    for _ in range(2):
        assert await speech.transcribe(bytes(9600), 48000) == "кабинет сто один"
    assert len(instances) == 1 and len(streams) == 2


async def test_sherpa_load_failure_falls_back_to_whisper(monkeypatch, tmp_path):
    settings = SettingsStore(tmp_path)
    settings.value.asr_engine = "sherpa"
    speech = LocalSpeech(settings)
    attempts = []

    def broken(*args):
        attempts.append(True)
        raise RuntimeError("model failed")

    monkeypatch.setattr(speech, "_transcribe_sherpa", broken)
    monkeypatch.setattr(speech, "_transcribe_whisper", lambda *_args: "сто один")
    for _ in range(2):
        assert await speech.transcribe(bytes(3200), 16000) == "сто один"
    assert attempts == [True] and speech.asr_engine == "whisper"


def test_vad_preroll_and_silence_endpoint():
    detector = EndpointDetector(minimum_ms=64, silence_ms=64)
    frame = b"\x00\x00" * 512
    assert detector.feed(frame, 0.0) == (False, None)
    assert detector.feed(frame, 0.9) == (False, None)
    assert detector.feed(frame, 0.9) == (True, None)
    assert detector.feed(frame, 0.0) == (False, None)
    started, utterance = detector.feed(frame, 0.0)
    assert not started
    assert len(utterance) == len(frame) * 5
    assert not detector.active


def test_short_noise_is_not_an_utterance():
    detector = EndpointDetector()
    frame = b"\x00\x00" * 512
    for _ in range(30):
        assert detector.feed(frame, 0.99) == (False, None)
        assert detector.feed(frame, 0.0) == (False, None)


def test_vad_preserves_quiet_onset_before_late_detection():
    detector = EndpointDetector(silence_ms=64)
    onset = b"\x10\x00" * 512
    frame = bytes(512 * 2)
    detector.feed(onset, 0.4)
    for _ in range(11):
        detector.feed(frame, 0.2)
    for _ in range(5):
        started, _ = detector.feed(frame, 0.9)
    assert started
    detector.feed(frame, 0.0)
    _, utterance = detector.feed(frame, 0.0)
    assert utterance is not None and utterance.startswith(onset)


def test_maximum_utterance_including_preroll_fits_asr_limit():
    detector = EndpointDetector()
    frame = bytes(512 * 2)
    for _ in range(10):
        detector.feed(frame, 0.0)
    for _ in range(1500):
        _, utterance = detector.feed(frame, 0.95)
        if utterance is not None:
            assert 44 * 16000 * 2 < len(utterance) <= 45 * 16000 * 2
            assert not detector.active
            break
    else:
        raise AssertionError("Continuous speech must be segmented before the ASR cap")


def test_speech_marks_preserve_dates_abbreviations_and_original_character_offsets():
    text = "Пересдача 03.12.2026 в 14:30, ауд. Б-203. Возьмите паспорт."
    spans = speech_spans(text)
    assert len(spans) == 2
    assert spans[0][0].endswith("Б-203.")
    assert text[: spans[0][1]].strip() == spans[0][0]
    assert spans[-1][1] == len(text)
    assert len(speech_spans("1. Подайте заявление.\n2. Принесите паспорт.")) == 2


def test_speech_chunks_are_bounded_without_changing_canonical_text():
    text = " ".join(["сведение"] * 200)
    spans = speech_spans(text)
    assert " ".join(s for s, _ in spans) == text
    assert all(len(s) <= 360 for s, _ in spans)
    assert spans[-1][1] == len(text)
    assert Audio(bytes(200), 16000).marks_payload(80) == [{"sample": 100, "characters": 80}]


async def test_asr_cancellation_reaches_native_abort_callback(tmp_path, monkeypatch):
    model_module = pytest.importorskip("pywhispercpp.model")
    entered, stopped = threading.Event(), threading.Event()
    settings = SettingsStore(tmp_path)
    model_path = tmp_path / "model.bin"
    model_path.write_bytes(b"fixture, no neural inference in this test")
    settings.value.whisper_model_path = str(model_path)

    class Model:
        def __init__(self, *args, **kwargs):
            assert kwargs["context_params"] == {"use_gpu": False}

        def transcribe(self, audio, *, abort_callback, **kwargs):
            entered.set()
            while not abort_callback():
                if stopped.wait(0.01):
                    break
            stopped.set()
            return []

    monkeypatch.setattr(model_module, "Model", Model)
    task = asyncio.create_task(LocalSpeech(settings).transcribe(bytes(16000 * 2), 16000))
    assert await asyncio.to_thread(entered.wait, 1)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert await asyncio.to_thread(stopped.wait, 1)
