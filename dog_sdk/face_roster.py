"""Match explicitly enrolled captain names using local YuNet/SFace embeddings."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MODELS = ROOT / "face_models"
ROSTER = ROOT / "face_roster.local.json"
DETECTOR = "face_detection_yunet_2023mar.onnx"
RECOGNIZER = "face_recognition_sface_2021dec.onnx"
_CHECKPOINTS = {
    DETECTOR: ("face_detection_yunet", "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"),
    RECOGNIZER: ("face_recognition_sface", "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79"),
}


def read_roster(path: Path = ROSTER) -> dict[str, list[float]]:
    if not path.is_file():
        return {}
    entries = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(entries, dict):
        return {}
    return {name: values for name, values in entries.items()
            if isinstance(name, str) and 1 <= len(name) <= 16
            and isinstance(values, list) and len(values) == 128
            and all(isinstance(x, (float, int)) and math.isfinite(x) for x in values)}


def match_embedding(vector, entries: dict[str, list[float]]) -> str | None:
    """An uncertain or competing match is reported as unknown."""
    scores = sorted(
        ((sum(float(x) * y for x, y in zip(vector, known)), name) for name, known in entries.items()),
        reverse=True,
    )
    if not scores or scores[0][0] < 0.50:
        return None
    if len(scores) > 1 and scores[0][0] - scores[1][0] < 0.10:
        return None
    return scores[0][1]


class FaceRoster:
    def __init__(self, models: Path = MODELS, roster: Path = ROSTER) -> None:
        import cv2
        import numpy as np

        self._cv = cv2
        self._np = np
        self._path = roster
        self._detector = cv2.FaceDetectorYN_create(str(models / DETECTOR), "", (320, 320), 0.90, 0.3, 12)
        self._recognizer = cv2.FaceRecognizerSF_create(str(models / RECOGNIZER), "")

    def embedding(self, jpeg: bytes):
        frame = self._cv.imdecode(self._np.frombuffer(jpeg, self._np.uint8), self._cv.IMREAD_COLOR)
        if frame is None:
            return None
        height, width = frame.shape[:2]
        self._detector.setInputSize((width, height))
        _, faces = self._detector.detect(frame)
        if faces is None or len(faces) != 1 or min(faces[0][2:4]) < 55:
            return None
        crop = self._recognizer.alignCrop(frame, faces[0])
        vector = self._recognizer.feature(crop).ravel()
        norm = float(self._np.linalg.norm(vector))
        return vector / norm if norm and self._np.isfinite(vector).all() else None

    def identify_pair(self, first: bytes, second: bytes) -> str | None:
        entries = read_roster(self._path)
        if not entries:
            return None
        a, b = self.embedding(first), self.embedding(second)
        if a is None or b is None:
            return None
        name = match_embedding(a, entries)
        return name if name and match_embedding(b, entries) == name else None

    def enroll(self, name: str, pictures: list[Path]) -> None:
        if not 1 <= len(name) <= 16 or not all(x.isalnum() or x in "· " for x in name):
            raise ValueError("Use a short captain name or nickname")
        if len(pictures) < 2:
            raise ValueError("Enrollment needs at least two different photos")
        images = [path.read_bytes() for path in pictures]
        if len({hashlib.sha256(image).digest() for image in images}) < 2:
            raise ValueError("Enrollment needs at least two different photos")
        vectors = [self.embedding(image) for image in images]
        if any(vector is None for vector in vectors):
            raise ValueError("Every photo must show one clear, close face")
        if any(float(vectors[0] @ vector) < 0.40 for vector in vectors[1:]):
            raise ValueError("The enrollment photos do not appear to match")
        average = self._np.mean(vectors, axis=0)
        entries = read_roster(self._path)
        entries[name] = (average / self._np.linalg.norm(average)).tolist()
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self._path.parent, delete=False) as buffer:
            json.dump(entries, buffer, ensure_ascii=False)
        os.replace(buffer.name, self._path)


def install_models() -> None:
    urls = (
        "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models",
        "https://hf-mirror.com/opencv/opencv_zoo/resolve/main/models",
    )
    MODELS.mkdir(exist_ok=True)
    http = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for filename, (folder, expected) in _CHECKPOINTS.items():
        path = MODELS / filename
        if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == expected:
            continue
        for prefix in urls:
            try:
                with http.open(f"{prefix}/{folder}/{filename}", timeout=12) as response:
                    with tempfile.NamedTemporaryFile(dir=MODELS) as scratch:
                        shutil.copyfileobj(response, scratch)
                        scratch.flush()
                        if hashlib.sha256(Path(scratch.name).read_bytes()).hexdigest() != expected:
                            continue
                        shutil.copyfile(scratch.name, path)
                break
            except OSError:
                continue
        else:
            raise RuntimeError(f"Could not fetch verified OpenCV Zoo weights for {filename}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("download")
    enroll = commands.add_parser("enroll")
    enroll.add_argument("name")
    enroll.add_argument("photos", nargs="+", type=Path)
    args = parser.parse_args()
    if args.command == "download":
        install_models()
    else:
        FaceRoster().enroll(args.name, args.photos)
