"""Procedural Studio SFX Generator for clean TikTok transitions & comedic accents."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

SAMPLE_RATE = 44_100

PACK_FILENAMES: tuple[str, ...] = (
    "trans-whoosh-fast.wav",
    "trans-swoosh-deep.wav",
    "trans-whip-snap.wav",
    "trans-pop-bubble.wav",
    "trans-page-flip.wav",
    "trans-glitch-tap.wav",
    "trans-tape-rewind.wav",
    "trans-riser-mini.wav",
    "meme-dramatic-thud.wav",
    "meme-censor-beep.wav",
)


def _normalize_int16(samples: np.ndarray, peak: float = 0.85) -> np.ndarray:
    max_val = float(np.max(np.abs(samples)))
    if max_val > 1e-8:
        samples = samples / max_val * peak
    return np.clip(samples * 32767.0, -32767, 32767).astype(np.int16)


def _swept_bandpass_noise(
    sig_mod: Any,
    duration: float,
    f_start: float,
    f_peak: float,
    f_end: float,
    q_factor: float = 2.2,
    seed: int = 42,
) -> np.ndarray:
    """Generate realistic aerodynamic whoosh/swoosh using time-varying resonant bandpass noise."""
    rng = np.random.default_rng(seed)
    n = int(SAMPLE_RATE * duration)
    t = np.linspace(0.0, 1.0, n, endpoint=False)

    white = rng.standard_normal(n)
    b_pink, a_pink = sig_mod.butter(1, 1800.0 / (SAMPLE_RATE / 2.0), btype="low")
    base_noise = 0.65 * sig_mod.lfilter(b_pink, a_pink, white) + 0.35 * white

    n_slices = 24
    slice_len = n // n_slices
    out = np.zeros(n, dtype=np.float64)

    for idx in range(n_slices):
        s0 = idx * slice_len
        s1 = n if idx == n_slices - 1 else (idx + 1) * slice_len
        pos = (idx + 0.5) / n_slices
        if pos < 0.55:
            fc = f_start + (f_peak - f_start) * (pos / 0.55) ** 1.3
        else:
            fc = f_peak + (f_end - f_peak) * ((pos - 0.55) / 0.45) ** 1.1

        bw = max(120.0, fc / q_factor)
        low = max(40.0, fc - bw * 0.5) / (SAMPLE_RATE / 2.0)
        high = min(0.92, (fc + bw * 0.5) / (SAMPLE_RATE / 2.0))
        if high <= low + 0.01:
            high = min(0.95, low + 0.05)

        sos = sig_mod.butter(2, [low, high], btype="bandpass", output="sos")
        pad_start = max(0, s0 - 256)
        filtered_chunk = sig_mod.sosfilt(sos, base_noise[pad_start:s1])
        out[s0:s1] = filtered_chunk[s0 - pad_start :]

    env = np.sin(np.pi * (t**0.78)) ** 1.6
    return out * env


def ensure_transition_sfx_pack(sfx_dir: str | Path = "assets/sfx", overwrite: bool = False) -> list[str]:
    """Generate 10 crisp transition & accent WAV files in `assets/sfx/` if missing."""
    out_dir = Path(sfx_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if not overwrite and all((out_dir / fname).exists() for fname in PACK_FILENAMES):
        return []

    from scipy import signal as sig_mod
    from scipy.io import wavfile

    created: list[str] = []

    def _save(filename: str, audio_f64: np.ndarray, peak: float = 0.85) -> None:
        target = out_dir / filename
        if target.exists() and not overwrite:
            return
        pcm = _normalize_int16(audio_f64, peak=peak)
        stereo = np.column_stack([pcm, pcm])
        wavfile.write(str(target), SAMPLE_RATE, stereo)
        created.append(filename)

    # 1. trans-whoosh-fast.wav
    whoosh_fast = _swept_bandpass_noise(sig_mod, 0.26, 280.0, 2900.0, 420.0, q_factor=2.0, seed=101)
    _save("trans-whoosh-fast.wav", whoosh_fast, peak=0.82)

    # 2. trans-swoosh-deep.wav
    swoosh_deep = _swept_bandpass_noise(sig_mod, 0.38, 110.0, 1350.0, 160.0, q_factor=2.5, seed=202)
    t_deep = np.linspace(0, 0.38, int(SAMPLE_RATE * 0.38), endpoint=False)
    sub_layer = 0.45 * np.sin(2 * np.pi * (95.0 + 70.0 * np.sin(np.pi * t_deep / 0.38)) * t_deep)
    sub_layer *= np.sin(np.pi * (t_deep / 0.38)) ** 1.8
    _save("trans-swoosh-deep.wav", swoosh_deep + sub_layer, peak=0.85)

    # 3. trans-whip-snap.wav
    whip = _swept_bandpass_noise(sig_mod, 0.19, 450.0, 4800.0, 900.0, q_factor=1.7, seed=303)
    _save("trans-whip-snap.wav", whip, peak=0.80)

    # 4. trans-pop-bubble.wav
    n_pop = int(SAMPLE_RATE * 0.15)
    t_pop = np.linspace(0, 0.15, n_pop, endpoint=False)
    freq_pop = 240.0 + 620.0 * (t_pop / 0.15) ** 1.5
    phase_pop = 2 * np.pi * np.cumsum(freq_pop) / SAMPLE_RATE
    env_pop = np.exp(-22.0 * t_pop) * np.sin(np.pi * np.minimum(1.0, t_pop / 0.015))
    _save("trans-pop-bubble.wav", np.sin(phase_pop) * env_pop, peak=0.78)

    # 5. trans-page-flip.wav
    page_flip = _swept_bandpass_noise(sig_mod, 0.28, 900.0, 5200.0, 1600.0, q_factor=1.5, seed=606)
    _save("trans-page-flip.wav", page_flip, peak=0.72)

    # 6. trans-glitch-tap.wav
    n_gl = int(SAMPLE_RATE * 0.20)
    t_gl = np.linspace(0, 0.20, n_gl, endpoint=False)
    carrier = np.sin(2 * np.pi * (420.0 + 180.0 * np.sign(np.sin(2 * np.pi * 28.0 * t_gl))) * t_gl)
    gate = (np.sin(2 * np.pi * 35.0 * t_gl) > -0.2).astype(np.float64)
    _save("trans-glitch-tap.wav", carrier * gate * np.exp(-12.0 * t_gl), peak=0.68)

    # 7. trans-tape-rewind.wav (0.24s - Tua băng nhanh cực hợp bẻ lái)
    n_rw = int(SAMPLE_RATE * 0.24)
    t_rw = np.linspace(0, 0.24, n_rw, endpoint=False)
    f_rw = 350.0 + 2600.0 * (t_rw / 0.24) ** 2.1 + 180.0 * np.sin(2 * np.pi * 45.0 * t_rw)
    ph_rw = 2 * np.pi * np.cumsum(f_rw) / SAMPLE_RATE
    env_rw = np.sin(np.pi * (t_rw / 0.24)) ** 1.2
    _save("trans-tape-rewind.wav", (0.6 * np.sin(ph_rw) + 0.4 * np.sin(1.5 * ph_rw)) * env_rw, peak=0.74)

    # 8. trans-riser-mini.wav (0.36s - Dâng cao trào dẫn vào bình luận chốt hạ)
    riser = _swept_bandpass_noise(sig_mod, 0.36, 220.0, 3800.0, 4200.0, q_factor=2.8, seed=808)
    t_rs = np.linspace(0, 0.36, int(SAMPLE_RATE * 0.36), endpoint=False)
    riser_env = (t_rs / 0.36) ** 1.8 * np.sin(np.pi * np.minimum(1.0, (0.36 - t_rs) / 0.03))
    _save("trans-riser-mini.wav", riser * riser_env, peak=0.80)

    # 9. meme-dramatic-thud.wav (0.65s - Tiếng nổ trầm Cinematic 808)
    n_th = int(SAMPLE_RATE * 0.65)
    t_th = np.linspace(0, 0.65, n_th, endpoint=False)
    f_th = 46.0 + 115.0 * np.exp(-18.0 * t_th)
    ph_th = 2 * np.pi * np.cumsum(f_th) / SAMPLE_RATE
    thud = np.tanh(1.8 * np.sin(ph_th)) * np.exp(-4.8 * t_th)
    _save("meme-dramatic-thud.wav", thud, peak=0.88)

    # 10. meme-censor-beep.wav (0.26s - Tiếng Bíp che từ nhạy cảm chuẩn TV)
    n_bp = int(SAMPLE_RATE * 0.26)
    t_bp = np.linspace(0, 0.26, n_bp, endpoint=False)
    beep = np.sin(2 * np.pi * 1000.0 * t_bp)
    beep[:180] *= np.linspace(0, 1, 180)
    beep[-180:] *= np.linspace(1, 0, 180)
    _save("meme-censor-beep.wav", beep, peak=0.70)

    if created:
        logger.info("Đã khởi tạo %d file SFX mới vào %s: %s", len(created), out_dir, created)
    return created
