"""Bilingual streaming speech recognition from Vbot's local microphone."""

from __future__ import annotations

import argparse
import hashlib
import logging
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import urllib.request
from collections import deque
from collections.abc import Callable
from functools import partial
from pathlib import Path

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent
MODELS = ROOT / "asr_models"
RUNTIME = ROOT / "asr_runtime"
SHERPA_VERSION = "1.12.39"
SENTENCEPIECE_VERSION = "0.2.1"

MODEL = "sherpa-onnx-streaming-zipformer-small-bilingual-zh-en-2023-02-16"
ARCHIVE_SHA256 = "2b7c63322b32e5e0f2526043a1103366119ca58dd615cd7105a37c01db9553d7"
ARCHIVE_ORIGINS = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models",
    "https://huggingface.co/xumo/onnx_models/resolve/b46999c94b09217ddd5a01b65ccd3145c1f164ee",
    "https://hf-mirror.com/xumo/onnx_models/resolve/b46999c94b09217ddd5a01b65ccd3145c1f164ee",
)
ENCODER = "encoder-epoch-99-avg-1.int8.onnx"
DECODER = "decoder-epoch-99-avg-1.onnx"
JOINER = "joiner-epoch-99-avg-1.int8.onnx"
TOKENS = "tokens.txt"
BPE_VOCAB = "bpe.vocab"
ASSETS = (ENCODER, DECODER, JOINER, TOKENS, BPE_VOCAB)
WAKE_WORDS = "大瓜大瓜 :6.0/大头大头 :2.0/HEY SIRI :2.0"

SAMPLE_RATE = 16_000
QUEUE_LIMIT = 12
MAX_FRAME_AGE = 0.4
MAX_SEGMENT_AGE = 3.0
MAX_SEGMENT_SECONDS = 12

SENSE_VOICE = MODELS / "sense_voice"
SENSE_REPO = "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
SENSE_REVISION = "2365baeacb507f821a0c8120fcee3d484dba7a07"
SENSE_FILES = {
    "model.int8.onnx": "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51",
    TOKENS: "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
    "silero_vad.onnx": "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6",
}


def _runtime_path() -> None:
    if RUNTIME.is_dir() and str(RUNTIME) not in sys.path:
        sys.path.append(str(RUNTIME))


def _new_recognizer():
    if any(not (MODELS / name).is_file() for name in ASSETS):
        raise RuntimeError("Run python3 local_voice.py install to prepare Vbot speech recognition")
    _runtime_path()
    import sherpa_onnx

    return sherpa_onnx.OnlineRecognizer.from_transducer(
        encoder=str(MODELS / ENCODER),
        decoder=str(MODELS / DECODER),
        joiner=str(MODELS / JOINER),
        tokens=str(MODELS / TOKENS),
        sample_rate=SAMPLE_RATE,
        num_threads=2,
        modeling_unit="cjkchar+bpe",
        bpe_vocab=str(MODELS / BPE_VOCAB),
        decoding_method="modified_beam_search",
        hotwords_score=2.0,
        enable_endpoint_detection=True,
        rule1_min_trailing_silence=1.8,
        rule2_min_trailing_silence=0.75,
        rule3_min_utterance_length=12,
    )


# Use whole ASCII words for English and individual characters for Mandarin.
_PARTIAL_UNITS = re.compile(r"[A-Za-z0-9]+(?:['’][A-Za-z0-9]+)*|[^\W0-9_A-Za-z]")


class _StablePartial:
    """Find new readable prefixes shared by consecutive decoded hypotheses."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._previous: tuple[str, ...] = ()
        self._published: tuple[str, ...] = ()
        self._seen: set[tuple[str, ...]] = set()

    def update(self, text: str) -> str | None:
        words = list(_PARTIAL_UNITS.finditer(text))
        current = tuple(word.group().casefold() for word in words)
        matches = 0
        for previous, word in zip(self._previous, current):
            if previous != word:
                break
            matches += 1
        self._previous = current
        stable = current[:matches]
        if stable and stable not in self._seen and stable != self._published[:matches]:
            self._seen.add(stable)
            self._published = stable
            return text[:words[matches - 1].end()].strip()
        return None


def _decode_frame(
    recognizer, stream, samples, on_hypothesis: Callable[[str], None] | None = None,
) -> str | None:
    stream.accept_waveform(SAMPLE_RATE, samples)
    decoded = False
    while recognizer.is_ready(stream):
        recognizer.decode_stream(stream)
        decoded = True
    if recognizer.is_endpoint(stream):
        text = recognizer.get_result(stream).strip()
        recognizer.reset(stream)
        return text
    if decoded and on_hypothesis is not None:
        on_hypothesis(recognizer.get_result(stream).strip())
    return None


def _new_sense_voice():
    import sherpa_onnx

    recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
        model=str(SENSE_VOICE / "model.int8.onnx"),
        tokens=str(SENSE_VOICE / TOKENS),
        sample_rate=SAMPLE_RATE,
        language="auto",
        use_itn=True,
        num_threads=2,
    )
    config = sherpa_onnx.VadModelConfig()
    config.sample_rate = SAMPLE_RATE
    config.num_threads = 1
    config.silero_vad.model = str(SENSE_VOICE / "silero_vad.onnx")
    config.silero_vad.min_silence_duration = 0.75
    config.silero_vad.min_speech_duration = 0.2
    config.silero_vad.max_speech_duration = 10
    detector = sherpa_onnx.VoiceActivityDetector(config, buffer_size_in_seconds=15)
    return recognizer, detector


class LocalVoice:
    """Queue microphone audio for local decoding and emit completed utterances.

    Callbacks run on the audio decoder threads. When can_listen returns false,
    audio in progress is dropped. When multilingual_listen returns true,
    SenseVoice may decode an utterance after VAD if its models are installed.
    keep_streaming gives selected commands priority on the bilingual decoder.
    on_partial receives an advisory bilingual prefix when consecutive decoder
    updates agree. The completed transcript still arrives via on_transcript.
    """

    def __init__(
        self,
        node,
        on_transcript: Callable[[str], None],
        *,
        can_listen: Callable[[], bool] | None = None,
        on_partial: Callable[[str], None] | None = None,
        multilingual_listen: Callable[[], bool] | None = None,
        keep_streaming: Callable[[str], bool] | None = None,
    ) -> None:
        import numpy as np
        from foxglove_msgs.msg import RawAudio
        from rclpy.qos import QoSProfile, ReliabilityPolicy

        self._node = node
        self._numpy = np
        self._on_transcript = on_transcript
        self._on_partial = on_partial
        self._can_listen = can_listen if can_listen is not None else lambda: True
        self._multilingual_listen = multilingual_listen if multilingual_listen is not None else lambda: False
        self._keep_streaming = keep_streaming
        self._recognizer = _new_recognizer()
        self._detector = None
        self._sense_pending: tuple[int, float, list[float]] | None = None
        self._condition = threading.Condition()
        self._pending: deque[tuple[int, float, int, bytes]] = deque()
        self._generation = 0
        self._closed = False
        self._last_audio_end_ns: int | None = None
        qos = QoSProfile(depth=QUEUE_LIMIT, reliability=ReliabilityPolicy.BEST_EFFORT)
        self._subscription = node.create_subscription(RawAudio, "/raw_audio_dump", self._capture, qos)
        self._thread = threading.Thread(target=self._run, name="vbot-local-asr", daemon=True)
        self._thread.start()
        self._sense_thread: threading.Thread | None = None
        if multilingual_listen is not None and all((SENSE_VOICE / name).is_file() for name in SENSE_FILES):
            self._sense_thread = threading.Thread(target=self._run_sense_voice, name="vbot-sense-voice", daemon=True)
            self._sense_thread.start()

    def _discard_locked(self) -> None:
        self._generation += 1
        self._pending.clear()
        self._sense_pending = None
        self._last_audio_end_ns = None

    def discard(self) -> None:
        """Drop queued audio and invalidate an utterance currently being decoded."""
        with self._condition:
            self._discard_locked()

    def _capture(self, message) -> None:
        if not self._can_listen():
            self.discard()
            return
        channels = message.number_of_channels
        frame_bytes = len(message.data)
        if (message.format != "pcm-s16" or message.sample_rate != SAMPLE_RATE
                or not 1 <= channels <= 8 or not 0 < frame_bytes <= 2048 * channels
                or frame_bytes % (2 * channels)):
            self.discard()
            return
        timestamp = message.timestamp
        start_ns = timestamp.sec * 1_000_000_000 + timestamp.nanosec
        end_ns = start_ns + frame_bytes // (2 * channels) * 62_500
        with self._condition:
            if self._closed:
                return
            gap = start_ns - self._last_audio_end_ns if start_ns and self._last_audio_end_ns else 0
            # A missing 32 ms microphone packet must not erase a wake word.
            if len(self._pending) >= QUEUE_LIMIT or gap < -20_000_000 or gap > 160_000_000:
                self._discard_locked()
            self._last_audio_end_ns = end_ns if start_ns else None
            self._pending.append((self._generation, time.monotonic(), channels, bytes(message.data)))
            self._condition.notify_all()

    def _run(self) -> None:
        try:
            self._decode()
        except Exception:
            logger.exception("Vbot local speech recognition stopped")

    def _decode(self) -> None:
        recognizer = self._recognizer
        stream = None
        stream_generation = -1
        partial_state = _StablePartial() if self._on_partial is not None else None
        observe = None
        sensing = False
        segment_samples = 0
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._closed or self._pending)
                if self._closed:
                    return
                generation, queued, channels, audio = self._pending.popleft()
                if time.monotonic() - queued > MAX_FRAME_AGE:
                    self._discard_locked()
                    continue
            if not self._can_listen():
                self.discard()
                continue
            detector = self._detector
            use_sense_voice = detector is not None and self._multilingual_listen()
            new_stream = stream_generation != generation
            if new_stream:
                stream = recognizer.create_stream(WAKE_WORDS)
                stream_generation = generation
                if partial_state is not None:
                    partial_state.reset()
                    observe = partial(self._observe_partial, partial_state, generation)
            if detector is not None and (new_stream or use_sense_voice != sensing):
                detector.reset()
                segment_samples = 0
            sensing = use_sense_voice

            # Select the first microphone from the interleaved channels.
            pcm = self._numpy.frombuffer(audio, dtype="<i2")[::channels]
            samples = pcm.astype(self._numpy.float32) / 32768.0
            text = _decode_frame(recognizer, stream, samples, observe)
            if text is not None and partial_state is not None:
                partial_state.reset()
            if text and not sensing:
                self._emit(text, generation)
            if not sensing:
                continue
            if text and self._keep_streaming is not None and self._keep_streaming(text):
                self._emit(text, generation, discard=True)
                continue
            detector.accept_waveform(samples)
            segment_samples += len(samples)
            if segment_samples >= SAMPLE_RATE * MAX_SEGMENT_SECONDS:
                detector.flush()
                segment_samples = 0
            while not detector.empty():
                utterance = detector.front.samples
                detector.pop()
                with self._condition:
                    if self._generation == generation:
                        self._sense_pending = generation, time.monotonic(), utterance
                        self._condition.notify_all()

    def _observe_partial(self, state: _StablePartial, generation: int, text: str) -> None:
        stable = state.update(text)
        if stable:
            self._emit(stable, generation, callback=self._on_partial)

    def _emit(
        self,
        text: str,
        generation: int,
        *,
        discard: bool = False,
        callback: Callable[[str], None] | None = None,
    ) -> None:
        if not self._can_listen():
            return
        with self._condition:
            if self._closed or self._generation != generation:
                return
            if discard:
                self._discard_locked()
        try:
            deliver = self._on_transcript if callback is None else callback
            deliver(text)
        except Exception:
            logger.exception("Vbot speech callback failed")

    def _run_sense_voice(self) -> None:
        try:
            recognizer, detector = _new_sense_voice()
            with self._condition:
                if self._closed:
                    return
                self._detector = detector
                self._condition.notify_all()
            logger.info("Vbot multilingual speech recognition ready")
            self._decode_sense_voice(recognizer)
        except Exception:
            self._detector = None
            self.discard()
            logger.exception("Vbot multilingual speech recognition stopped")

    def _decode_sense_voice(self, recognizer) -> None:
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._closed or self._sense_pending is not None)
                if self._closed:
                    return
                generation, queued, samples = self._sense_pending
                self._sense_pending = None
            if not self._can_listen() or not self._multilingual_listen():
                continue
            if time.monotonic() - queued > MAX_SEGMENT_AGE:
                continue
            stream = recognizer.create_stream()
            stream.accept_waveform(SAMPLE_RATE, samples)
            recognizer.decode_stream(stream)
            text = stream.result.text.strip()
            if text and self._multilingual_listen() and time.monotonic() - queued <= MAX_SEGMENT_AGE:
                self._emit(text, generation)

    def close(self) -> None:
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._discard_locked()
            self._condition.notify_all()
        self._node.destroy_subscription(self._subscription)
        for thread in (self._thread, self._sense_thread):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=1)


def _sha256(path: Path) -> str:
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        while chunk := stream.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def _download_archive(path: Path) -> None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for origin in ARCHIVE_ORIGINS:
        try:
            with opener.open(f"{origin}/{MODEL}.tar.bz2", timeout=12) as response, path.open("wb") as out:
                shutil.copyfileobj(response, out, length=1024 * 1024)
            if _sha256(path) == ARCHIVE_SHA256:
                return
        except OSError as exc:
            print(f"Model download from {origin} failed ({type(exc).__name__})", file=sys.stderr)
    raise RuntimeError("Could not download a verified bilingual speech model archive")


def _install_assets(archive: Path, staging: Path) -> None:
    import sentencepiece

    inputs = {f"{MODEL}/{name}": name for name in (ENCODER, DECODER, JOINER, TOKENS, "bpe.model")}
    with tarfile.open(archive, "r|bz2") as package:
        for member in package:
            name = inputs.pop(member.name.removeprefix("./"), None)
            if name is not None:
                if not member.isfile():
                    raise RuntimeError(f"Expected a regular model file for {name}")
                with package.extractfile(member) as source, (staging / name).open("wb") as out:
                    shutil.copyfileobj(source, out)
            if not inputs:
                break
    if inputs:
        raise RuntimeError(f"Model archive missing {', '.join(inputs.values())}")

    # Sherpa-onnx loads the SentencePiece vocabulary as piece/score rows.
    tokenizer = sentencepiece.SentencePieceProcessor(model_file=str(staging / "bpe.model"))
    with (staging / BPE_VOCAB).open("w", encoding="utf-8") as vocab:
        for index in range(tokenizer.get_piece_size()):
            vocab.write(f"{tokenizer.id_to_piece(index)}\t{tokenizer.get_score(index)}\n")
    MODELS.mkdir(exist_ok=True)
    for name in ASSETS:
        (staging / name).replace(MODELS / name)


def _install_sense_voice() -> None:
    SENSE_VOICE.mkdir(exist_ok=True)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    origins = ("https://huggingface.co", "https://hf-mirror.com")
    for name, checksum in SENSE_FILES.items():
        dest = SENSE_VOICE / name
        if dest.is_file() and _sha256(dest) == checksum:
            continue
        if name == "silero_vad.onnx":
            urls = (f"{ARCHIVE_ORIGINS[0]}/{name}",)
        else:
            urls = tuple(f"{origin}/{SENSE_REPO}/resolve/{SENSE_REVISION}/{name}" for origin in origins)
        with tempfile.TemporaryDirectory(prefix="install-", dir=SENSE_VOICE) as directory:
            temp = Path(directory) / name
            for url in urls:
                try:
                    with opener.open(url, timeout=12) as response, temp.open("wb") as out:
                        shutil.copyfileobj(response, out, length=1024 * 1024)
                    if _sha256(temp) == checksum:
                        temp.replace(dest)
                        break
                except OSError:
                    continue
            else:
                raise RuntimeError(f"Could not download verified multilingual speech asset {name}")


def install(archive: Path | None = None, *, multilingual: bool = False) -> None:
    packages = {
        "sherpa-onnx": SHERPA_VERSION,
        "sherpa-onnx-core": SHERPA_VERSION,
        "sentencepiece": SENTENCEPIECE_VERSION,
    }
    if any(not (RUNTIME / f"{name.replace('-', '_')}-{version}.dist-info").is_dir()
           for name, version in packages.items()):
        subprocess.run(
            [
                sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check",
                "install", "--upgrade", "--timeout", "12", "--retries", "1",
                "--only-binary=:all:", "--index-url", "https://pypi.org/simple",
                "--target", str(RUNTIME), f"sherpa-onnx=={SHERPA_VERSION}",
                f"sentencepiece=={SENTENCEPIECE_VERSION}",
            ],
            check=True,
        )
    _runtime_path()
    MODELS.mkdir(exist_ok=True)
    if archive is not None or any(not (MODELS / name).is_file() for name in ASSETS):
        with tempfile.TemporaryDirectory(prefix="install-", dir=MODELS) as directory:
            staging = Path(directory)
            if archive is None:
                archive = staging / f"{MODEL}.tar.bz2"
                _download_archive(archive)
            elif _sha256(archive) != ARCHIVE_SHA256:
                raise RuntimeError("Bilingual speech model archive SHA-256 did not match the release")
            _install_assets(archive, staging)
    if multilingual:
        _install_sense_voice()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    installer = commands.add_parser("install", help="Install the verified bilingual model and Python runtime")
    installer.add_argument("--archive", type=Path, help="Use a previously downloaded model archive")
    installer.add_argument("--multilingual", action="store_true", help="Also install SenseVoice and Silero VAD")
    arguments = parser.parse_args()
    install(arguments.archive, multilingual=arguments.multilingual)
