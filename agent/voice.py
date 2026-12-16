"""Voice messages -> text, locally on your computer (Whisper). The audio is not sent anywhere.

Uses faster-whisper: the OpenAI Whisper model rewritten for fast CPU inference (int8).
The model (~1.6 GB for large-v3-turbo) is downloaded once into data/whisper on the first voice message.
"""
from __future__ import annotations

import io
import logging
import os
import threading
import time
import warnings

import av
import numpy as np

from .config import DATA_DIR

log = logging.getLogger(__name__)
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")  # harmless Windows warning from the model download
warnings.filterwarnings("ignore", message=".*symlinks.*")

# A hint for Whisper: how the terms that often come up in voice messages are spelled
HINT = "Фрилансер, проєкт, ставка, клієнт. MT4, MT5, MetaTrader, MQL5, радник, EA, індикатор, TradingView, Pine Script, Bookmap, Python."
UNCLEAR = "[нерозбірливо]"


def decode(data: bytes) -> np.ndarray:
    """Any audio (Telegram sends ogg/opus) -> 16 kHz mono float32, the format Whisper expects."""
    with av.open(io.BytesIO(data)) as container:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        chunks = []
        for frame in container.decode(audio=0):
            chunks += [f.to_ndarray().reshape(-1) for f in resampler.resample(frame)]
        chunks += [f.to_ndarray().reshape(-1) for f in resampler.resample(None)]  # flush the resampler
    # 16-bit integers -> numbers from -1 to 1
    return np.concatenate(chunks).astype(np.float32) / 32768 if chunks else np.zeros(0, np.float32)


class Whisper:
    def __init__(self, model: str = "large-v3-turbo", language: str = "uk"):
        self.model_name, self.language = model, language or None  # None = detect the language (slower)
        self._model = None
        self._lock = threading.Lock()  # two voice messages at once must not load the model twice

    def load(self):
        """The model is loaded on first use, not at start: the bot starts fast and needs no RAM until then."""
        with self._lock:
            if self._model is None:
                from faster_whisper import WhisperModel

                started = time.monotonic()
                self._model = WhisperModel(
                    self.model_name, device="cpu", compute_type="int8", download_root=str(DATA_DIR / "whisper")
                )
                log.info("Whisper %s ready in %.1f s", self.model_name, time.monotonic() - started)
        return self._model

    def transcribe(self, data: bytes) -> str:
        model = self.load()
        audio = decode(data)
        started = time.monotonic()
        segments, _ = model.transcribe(
            audio,
            language=self.language,
            beam_size=1,  # greedy decoding: several times faster, almost the same quality for short messages
            vad_filter=True,  # skip silence
            initial_prompt=HINT,
            condition_on_previous_text=False,  # prevents Whisper from repeating itself in a loop
        )
        text = " ".join(s.text.strip() for s in segments).strip()
        log.info("Whisper: %.1f s for %.0f s of audio", time.monotonic() - started, len(audio) / 16000)
        return text or UNCLEAR
