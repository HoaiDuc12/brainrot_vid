"""Procedural Royalty-Free Background Music (BGM) Pack & Mood Matcher for TikTok Brainrot."""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)

SAMPLE_RATE = 44_100

BGM_PACK_FILES: tuple[str, ...] = (
    "bgm-sneaky-comedy.wav",
    "bgm-lofi-chill.wav",
    "bgm-drama-tension.wav",
    "bgm-upbeat-pop.wav",
)


def _to_stereo_int16(left: np.ndarray, right: np.ndarray, peak: float = 0.72) -> np.ndarray:
    max_val = max(float(np.max(np.abs(left))), float(np.max(np.abs(right))), 1e-8)
    l_norm = np.clip((left / max_val) * peak * 32767.0, -32767, 32767).astype(np.int16)
    r_norm = np.clip((right / max_val) * peak * 32767.0, -32767, 32767).astype(np.int16)
    return np.column_stack([l_norm, r_norm])


def _midi_to_hz(note: float) -> float:
    return 440.0 * (2.0 ** ((note - 69.0) / 12.0))


def _pluck_note(freq: float, dur_sec: float, decay: float = 9.0, brightness: float = 0.35) -> np.ndarray:
    n = int(SAMPLE_RATE * dur_sec)
    t = np.linspace(0.0, dur_sec, n, endpoint=False)
    env = np.exp(-decay * t) * np.minimum(1.0, t / 0.006)
    sig = (
        0.70 * np.sin(2 * np.pi * freq * t)
        + brightness * np.sin(2 * np.pi * freq * 2.0 * t) * np.exp(-decay * 1.6 * t)
        + (brightness * 0.4) * np.sin(2 * np.pi * freq * 3.0 * t) * np.exp(-decay * 2.2 * t)
    )
    return sig * env


def _soft_kick(dur_sec: float = 0.22) -> np.ndarray:
    n = int(SAMPLE_RATE * dur_sec)
    t = np.linspace(0.0, dur_sec, n, endpoint=False)
    freq = 48.0 + 95.0 * np.exp(-28.0 * t)
    phase = 2 * np.pi * np.cumsum(freq) / SAMPLE_RATE
    return np.sin(phase) * np.exp(-11.0 * t)


def _soft_hat(rng: np.random.Generator, dur_sec: float = 0.06) -> np.ndarray:
    n = int(SAMPLE_RATE * dur_sec)
    t = np.linspace(0.0, dur_sec, n, endpoint=False)
    noise = np.diff(rng.standard_normal(n + 1))
    return noise * np.exp(-55.0 * t) * 0.22


def ensure_default_bgm_pack(bgm_dir: str | Path = "assets/bgm", overwrite: bool = False) -> list[str]:
    """Synthesize 4 musical, loop-friendly TikTok BGM tracks into `assets/bgm/` if missing."""
    out_dir = Path(bgm_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if not overwrite and all((out_dir / f).exists() for f in BGM_PACK_FILES):
        return []

    from scipy.io import wavfile

    created: list[str] = []
    rng = np.random.default_rng(2026)

    def _write_track(fname: str, left: np.ndarray, right: np.ndarray, peak: float = 0.70) -> None:
        target = out_dir / fname
        if target.exists() and not overwrite:
            return
        wavfile.write(str(target), SAMPLE_RATE, _to_stereo_int16(left, right, peak=peak))
        created.append(fname)

    # --------------------------------------------------------------------------
    # 1. bgm-sneaky-comedy.wav (16 bar loop @ 116 BPM ~ 16.55s - Nhạc nền hài hước/vô tri)
    # --------------------------------------------------------------------------
    beat = 60.0 / 116.0
    total_beats = 32
    dur_1 = total_beats * beat
    n1 = int(SAMPLE_RATE * dur_1)
    mix1_l = np.zeros(n1, dtype=np.float64)
    mix1_r = np.zeros(n1, dtype=np.float64)

    # Giai điệu pizzicato dí dỏm giọng La thứ (A minor)
    melody_steps = [
        (0.0, 69, 0.4), (0.5, 72, 0.4), (1.0, 76, 0.4), (1.5, 72, 0.4),
        (2.0, 75, 0.35), (2.5, 76, 0.8), (4.0, 69, 0.4), (4.5, 72, 0.4),
        (5.0, 74, 0.4), (5.5, 71, 0.4), (6.0, 69, 0.9), (7.5, 64, 0.4),
    ]
    bass_pattern = [(0.0, 45), (1.0, 52), (2.0, 45), (3.0, 52), (4.0, 45), (5.0, 50), (6.0, 45), (7.0, 40)]

    for bar_group in range(4):
        offset_b = bar_group * 8.0
        for b_pos, midi_n, n_len in melody_steps:
            idx0 = int((offset_b + b_pos) * beat * SAMPLE_RATE)
            pl = _pluck_note(_midi_to_hz(midi_n), n_len * beat, decay=11.0, brightness=0.45)
            idx1 = min(n1, idx0 + len(pl))
            pan = 0.62 if (int(b_pos * 2) % 2 == 0) else 0.38
            mix1_l[idx0:idx1] += pl[: idx1 - idx0] * pan
            mix1_r[idx0:idx1] += pl[: idx1 - idx0] * (1.0 - pan)

        for b_pos, bass_n in bass_pattern:
            idx0 = int((offset_b + b_pos) * beat * SAMPLE_RATE)
            bs = _pluck_note(_midi_to_hz(bass_n), 0.75 * beat, decay=6.5, brightness=0.18) * 0.85
            idx1 = min(n1, idx0 + len(bs))
            mix1_l[idx0:idx1] += bs[: idx1 - idx0] * 0.5
            mix1_r[idx0:idx1] += bs[: idx1 - idx0] * 0.5

    for b in range(total_beats):
        idx0 = int(b * beat * SAMPLE_RATE)
        if b % 2 == 1:
            hat = _soft_hat(rng, 0.045)
            idx1 = min(n1, idx0 + len(hat))
            mix1_l[idx0:idx1] += hat[: idx1 - idx0]
            mix1_r[idx0:idx1] += hat[: idx1 - idx0]

    _write_track("bgm-sneaky-comedy.wav", mix1_l, mix1_r, peak=0.68)

    # --------------------------------------------------------------------------
    # 2. bgm-lofi-chill.wav (84 BPM, 24 beats ~ 17.14s - Lo-Fi Chill tâm sự/tình cảm)
    # --------------------------------------------------------------------------
    beat2 = 60.0 / 84.0
    beats2 = 24
    dur_2 = beats2 * beat2
    n2 = int(SAMPLE_RATE * dur_2)
    t2 = np.linspace(0.0, dur_2, n2, endpoint=False)
    mix2_l = np.zeros(n2, dtype=np.float64)
    mix2_r = np.zeros(n2, dtype=np.float64)

    chords = [
        (0.0, [62, 65, 69, 72, 76]),   # Dm9
        (6.0, [55, 64, 65, 71, 76]),   # G13
        (12.0, [60, 64, 67, 71, 74]),  # Cmaj9
        (18.0, [57, 64, 67, 70, 73]),  # A7alt
    ]
    for c_start, notes in chords:
        c_dur = 6.0 * beat2
        nc = int(c_dur * SAMPLE_RATE)
        tc = np.linspace(0.0, c_dur, nc, endpoint=False)
        env_c = np.exp(-0.85 * tc) * np.minimum(1.0, tc / 0.03) * np.minimum(1.0, (c_dur - tc) / 0.08)
        trem_l = 0.88 + 0.12 * np.sin(2 * np.pi * 3.2 * tc)
        trem_r = 0.88 + 0.12 * np.cos(2 * np.pi * 3.2 * tc)
        chord_sig = sum(0.22 * np.sin(2 * np.pi * _midi_to_hz(m) * tc) for m in notes)
        idx0 = int(c_start * beat2 * SAMPLE_RATE)
        idx1 = min(n2, idx0 + nc)
        mix2_l[idx0:idx1] += (chord_sig * env_c * trem_l)[: idx1 - idx0]
        mix2_r[idx0:idx1] += (chord_sig * env_c * trem_r)[: idx1 - idx0]

    for b in range(beats2):
        idx0 = int(b * beat2 * SAMPLE_RATE)
        if b % 2 == 0:
            kk = _soft_kick(0.24) * 0.55
            idx1 = min(n2, idx0 + len(kk))
            mix2_l[idx0:idx1] += kk[: idx1 - idx0]
            mix2_r[idx0:idx1] += kk[: idx1 - idx0]
        hat = _soft_hat(rng, 0.05) * 0.65
        idx_h = int((b + 0.52) * beat2 * SAMPLE_RATE)
        idx1 = min(n2, idx_h + len(hat))
        if idx_h < n2:
            mix2_l[idx_h:idx1] += hat[: idx1 - idx_h]
            mix2_r[idx_h:idx1] += hat[: idx1 - idx_h]

    # Thêm lớp hạt bụi đĩa than (vinyl warmth) cực nhẹ
    vinyl = rng.standard_normal(n2) * 0.008 * (0.6 + 0.4 * np.sin(2 * np.pi * 0.5 * t2))
    _write_track("bgm-lofi-chill.wav", mix2_l + vinyl, mix2_r + vinyl, peak=0.66)

    # --------------------------------------------------------------------------
    # 3. bgm-drama-tension.wav (120 BPM, 32 beats = 16.0s - Kịch tính/Bóc phốt/Plot twist)
    # --------------------------------------------------------------------------
    beat3 = 0.5
    n3 = int(SAMPLE_RATE * 16.0)
    mix3_l = np.zeros(n3, dtype=np.float64)
    mix3_r = np.zeros(n3, dtype=np.float64)

    ostinato = [60, 63, 67, 68, 67, 63, 60, 58]  # C minor suspense pulse
    for step in range(64):
        idx0 = int(step * (beat3 * 0.5) * SAMPLE_RATE)
        note = ostinato[step % len(ostinato)]
        pl = _pluck_note(_midi_to_hz(note), 0.23, decay=13.0, brightness=0.28) * 0.45
        idx1 = min(n3, idx0 + len(pl))
        pan = 0.65 if (step % 2 == 0) else 0.35
        mix3_l[idx0:idx1] += pl[: idx1 - idx0] * pan
        mix3_r[idx0:idx1] += pl[: idx1 - idx0] * (1.0 - pan)

    sub_roots = [(0.0, 36), (4.0, 32), (8.0, 34), (12.0, 31)]
    for s_sec, root_n in sub_roots:
        ns = int(4.0 * SAMPLE_RATE)
        ts = np.linspace(0.0, 4.0, ns, endpoint=False)
        pulse = 0.55 + 0.45 * np.sin(2 * np.pi * 2.0 * ts)
        drone = 0.48 * np.tanh(1.5 * np.sin(2 * np.pi * _midi_to_hz(root_n) * ts)) * pulse
        idx0 = int(s_sec * SAMPLE_RATE)
        idx1 = min(n3, idx0 + ns)
        mix3_l[idx0:idx1] += drone[: idx1 - idx0]
        mix3_r[idx0:idx1] += drone[: idx1 - idx0]

    _write_track("bgm-drama-tension.wav", mix3_l, mix3_r, peak=0.68)

    # --------------------------------------------------------------------------
    # 4. bgm-upbeat-pop.wav (125 BPM, 32 beats ~ 15.36s - Nhịp nhanh năng động GenZ)
    # --------------------------------------------------------------------------
    beat4 = 60.0 / 125.0
    dur_4 = 32 * beat4
    n4 = int(SAMPLE_RATE * dur_4)
    mix4_l = np.zeros(n4, dtype=np.float64)
    mix4_r = np.zeros(n4, dtype=np.float64)

    arp = [65, 69, 72, 76, 67, 71, 74, 79, 69, 72, 76, 79, 64, 67, 71, 76]
    for step in range(64):
        idx0 = int(step * (beat4 * 0.5) * SAMPLE_RATE)
        note = arp[step % len(arp)]
        pl = _pluck_note(_midi_to_hz(note), 0.21, decay=10.5, brightness=0.5) * 0.48
        idx1 = min(n4, idx0 + len(pl))
        mix4_l[idx0:idx1] += pl[: idx1 - idx0] * (0.6 if step % 2 == 0 else 0.4)
        mix4_r[idx0:idx1] += pl[: idx1 - idx0] * (0.4 if step % 2 == 0 else 0.6)

    for b in range(32):
        idx0 = int(b * beat4 * SAMPLE_RATE)
        kk = _soft_kick(0.19) * 0.62
        idx1 = min(n4, idx0 + len(kk))
        mix4_l[idx0:idx1] += kk[: idx1 - idx0]
        mix4_r[idx0:idx1] += kk[: idx1 - idx0]
        idx_h = int((b + 0.5) * beat4 * SAMPLE_RATE)
        hat = _soft_hat(rng, 0.045) * 0.75
        idx1_h = min(n4, idx_h + len(hat))
        if idx_h < n4:
            mix4_l[idx_h:idx1_h] += hat[: idx1_h - idx_h]
            mix4_r[idx_h:idx1_h] += hat[: idx1_h - idx_h]

    _write_track("bgm-upbeat-pop.wav", mix4_l, mix4_r, peak=0.68)

    if created:
        logger.info("Đã khởi tạo %d bài Nhạc Nền BGM mẫu vào %s: %s", len(created), out_dir, created)
    return created


def pick_mood_bgm(full_script_text: str, available_bgms: list[str]) -> str | None:
    """Automatically choose the most fitting BGM track from `assets/bgm/` based on post mood."""
    if not available_bgms:
        return None
    low = full_script_text.lower()
    real_bgms = [b for b in available_bgms if b not in BGM_PACK_FILES]

    drama_words = (
        "phốt", "ngoại tình", "cắm sừng", "tệ hơn", "lừa", "sốc", "chấn động",
        "căng", "bố nghĩ", "chửi", "nghi", "bí mật", "trà xanh", "drama", "ủa",
    )
    detective_words = (
        "soi", "phát hiện", "hóa ra", "để ý", "check var", "chếch va", "điều tra", "bằng chứng",
    )
    deadpan_words = (
        "cạn lời", "đơ", "đứng hình", "chờ đợi", "im lặng", "tính sau", "bất lực",
    )
    goofy_words = (
        "vô tri", "quê", "khổ", "ảo", "lầy", "ngáo", "bựa", "hề", "cười", "chằm", "tự hủy",
    )
    hype_flex_words = (
        "píc", "peak", "đỉnh", "khoe", "tiểu thư", "tôn nữ", "miễn chê", "xinh", "đẹp trai", "thắng đời",
    )
    chill_words = (
        "tâm sự", "buồn", "nhớ", "người yêu cũ", "kỷ niệm", "cô đơn", "khóc", "thương", "mưa", "chữa lành", "suy",
    )

    def _match(*keywords: str, pool: list[str] | None = None) -> str | None:
        search_pool = pool if pool is not None else available_bgms
        for kw in keywords:
            hit = next((b for b in search_pool if kw in b.lower()), None)
            if hit:
                return hit
        return None

    def _rotate(candidates: list[str]) -> str | None:
        valid = [c for c in candidates if c in available_bgms]
        if not valid:
            return None
        return valid[len(full_script_text) % len(valid)]

    if any(w in low for w in chill_words):
        return _match("lofi", "chill", "carefree", pool=real_bgms) or _match("lofi", "chill") or (real_bgms[0] if real_bgms else available_bgms[0])

    if any(w in low for w in detective_words):
        return (
            _rotate(["bgm-investigations.mp3", "bgm-sneaky-snitch.mp3", "bgm-sneaky-adventure.mp3"])
            or _match("investigations", "snitch", "sneaky", pool=real_bgms)
            or available_bgms[0]
        )

    if any(w in low for w in drama_words):
        return (
            _rotate(["bgm-sneaky-snitch.mp3", "bgm-sneaky-adventure.mp3", "bgm-investigations.mp3"])
            or _match("snitch", "sneaky-adventure", "drama", pool=real_bgms)
            or available_bgms[0]
        )

    if any(w in low for w in deadpan_words):
        return (
            _rotate(["bgm-local-forecast-elevator.mp3", "bgm-fluffing-a-duck.mp3", "bgm-quirky-clarinet-meme.mp3"])
            or _match("elevator", "duck", "clarinet", pool=real_bgms)
            or available_bgms[0]
        )

    if any(w in low for w in goofy_words):
        return (
            _rotate(["bgm-fluffing-a-duck.mp3", "bgm-quirky-clarinet-meme.mp3", "bgm-tuba-hiphop-funny.mp3"])
            or _match("duck", "clarinet", "tuba", "funny", pool=real_bgms)
            or available_bgms[0]
        )

    if any(w in low for w in hype_flex_words):
        return (
            _rotate(["bgm-monkeys-spinning.mp3", "bgm-pixel-peeker-polka.mp3", "bgm-carefree-ukulele.mp3"])
            or _match("monkeys", "polka", "carefree", pool=real_bgms)
            or available_bgms[0]
        )

    # Mặc định cho kể chuyện / bình luận mặn trên Threads: xoay vòng 6 siêu phẩm MP3 viral nhất
    return (
        _rotate([
            "bgm-monkeys-spinning.mp3",
            "bgm-sneaky-snitch.mp3",
            "bgm-fluffing-a-duck.mp3",
            "bgm-sneaky-adventure.mp3",
            "bgm-tuba-hiphop-funny.mp3",
            "bgm-quirky-clarinet-meme.mp3",
        ])
        or (real_bgms[len(full_script_text) % len(real_bgms)] if real_bgms else None)
        or _match("sneaky", "comedy")
        or available_bgms[0]
    )
