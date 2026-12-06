#!/usr/bin/env python3
"""音乐分析: BPM / 节拍 / 强拍 / Onset / 高潮段。

- 优先尝试 librosa (可选依赖); 不可用时使用自研能量包络算法
- 音频来源: audio/ 目录的用户 MP3/WAV; 缺失时合成结构化 fallback 音轨
- 分析结果存 music_analysis.json, 供节奏匹配与分镜使用
"""

import glob
import json
import logging
import os
import subprocess

import numpy as np

log = logging.getLogger("music_analysis")
SR = 44100


# ---------------------------------------------------------------- 音频装载
def find_user_audio(cfg) -> str | None:
    d = cfg["audio_dir"]
    for pat in ("*.mp3", "*.wav", "*.m4a", "*.flac"):
        hits = sorted(glob.glob(os.path.join(d, pat)))
        if hits:
            return hits[0]
    return None


def decode_to_wav(src: str, dst: str, ff: str) -> str:
    """任意音频 -> 44.1k stereo wav (用 ffmpeg 解码)。"""
    subprocess.run([ff, "-y", "-loglevel", "error", "-i", src,
                    "-ar", str(SR), "-ac", "2", dst], check=True)
    return dst


def read_wav(path: str):
    import wave
    with wave.open(path, "rb") as w:
        assert w.getframerate() == SR and w.getnchannels() == 2
        pcm = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16)
    return pcm.reshape(-1, 2).astype(np.float32) / 32768.0


# ---------------------------------------------------------------- 合成 fallback
def synth_fallback(cfg, ff: str) -> str:
    """PASSO FUNK 缺失时的结构化音轨: 弱起 -> groove -> 高潮 -> 收尾。"""
    mc = cfg["music"]
    bpm = mc["fallback_bpm"]
    dur = mc["fallback_duration"]
    beat = 60 / bpm
    n = int(dur * SR)
    buf = np.zeros(n, dtype=np.float64)
    rng = np.random.default_rng(7)

    def add(t, sig, g=1.0):
        i0 = int(t * SR)
        m = min(len(sig), len(buf) - i0)
        if m > 0:
            buf[i0:i0 + m] += sig[:m] * g

    def kick(d=0.3):
        t = np.arange(int(SR * d)) / SR
        f = 42 + 115 * np.exp(-t * 20)
        return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 9) * (
            1 - np.exp(-t * 800))

    def hat(d=0.05):
        t = np.arange(int(SR * d)) / SR
        noise = rng.uniform(-1, 1, len(t))
        return np.diff(noise, prepend=0) * np.exp(-t * 80) * 0.5

    def snare(d=0.18):
        t = np.arange(int(SR * d)) / SR
        noise = rng.uniform(-1, 1, len(t))
        tone = np.sin(2 * np.pi * 190 * t)
        return (noise * 0.6 + tone * 0.4) * np.exp(-t * 22) * 0.7

    def bass(freq, d):
        t = np.arange(int(SR * d)) / SR
        return (np.sin(2 * np.pi * freq * t)
                + 0.4 * np.sin(2 * np.pi * freq * 2 * t)) * np.exp(-t * 3) * 0.5

    # funk 低音线 (E1-A1 律动)
    bass_line = [41.2, 41.2, 55.0, 41.2, 49.0, 41.2, 61.7, 55.0]
    # 结构段
    intro_end, climax_start = 8.0, dur * 0.62
    climax_end = dur - 6.0

    t = 0.0
    k = 0
    while t < dur - 1.5:
        in_climax = climax_start <= t <= climax_end
        g = 0.45 if t < intro_end else 1.0 if not in_climax else 1.45
        add(t, kick(), 0.9 * g)                      # 每拍 kick
        add(t + beat / 2, hat(), 0.20 * g)           # 反拍 hat
        if in_climax:
            add(t + beat / 2, hat(), 0.22 * g)
        if k % 2 == 1:
            add(t, snare(), 0.5 * g)                 # 2/4 拍 snare
        # 十六分低音
        for s16 in range(4):
            f = bass_line[(k + s16) % len(bass_line)]
            add(t + s16 * beat / 4, bass(f, beat / 4), 0.5 * g)
        t += beat
        k += 1

    buf = np.tanh(buf * 0.8)
    fade = int(2.0 * SR)
    buf[-fade:] *= np.linspace(1, 0, fade)
    buf[:int(0.3 * SR)] *= np.linspace(0, 1, int(0.3 * SR))
    stereo = np.stack([buf, np.roll(buf, int(0.01 * SR))], axis=-1)
    stereo = np.clip(stereo, -0.98, 0.98)

    out = cfg["paths"]["fallback_audio"]
    os.makedirs(os.path.dirname(out), exist_ok=True)
    import wave
    with wave.open(out, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((stereo * 32767).astype(np.int16).tobytes())
    log.info("已合成 fallback 音轨 %.1fs @ %d BPM -> %s", dur, bpm, out)
    return out


# ---------------------------------------------------------------- 分析核心
def _try_librosa(wav_path):
    try:
        import librosa  # type: ignore
        y, sr = librosa.load(wav_path, sr=SR, mono=True)
        tempo, beats = librosa.beat.beat_track(y=y, sr=sr)
        beats = librosa.frames_to_time(beats, sr=sr)
        onset_env = librosa.onset.onset_strength(y=y, sr=sr)
        onsets = librosa.frames_to_time(
            librosa.onset.onset_detect(onset_envelope=onset_env, sr=sr), sr=sr)
        return {"engine": "librosa", "bpm": float(np.atleast_1d(tempo)[0]),
                "beats": beats.tolist(), "onsets": onsets.tolist()}
    except Exception as e:  # noqa: BLE001
        log.info("librosa 不可用 (%s), 使用自研能量包络算法", e)
        return None


def analyze_np(audio: np.ndarray):
    """自研节拍分析: 能量差分 onset -> 自相关 BPM -> 相位搜索 beat grid。"""
    mono = audio.mean(axis=1)
    hop = 512
    frame = 1024
    n_frames = (len(mono) - frame) // hop
    rms = np.array([
        np.sqrt(np.mean(mono[i * hop:i * hop + frame] ** 2))
        for i in range(n_frames)])
    fps = SR / hop
    # onset: 能量差分正部 + 轻平滑
    diff = np.maximum(0, np.diff(rms, prepend=rms[0]))
    kern = np.hanning(3) / np.hanning(3).sum()
    onset_env = np.convolve(diff, kern, mode="same")

    # BPM: 自相关 (60~180 BPM)
    lags = np.arange(int(fps * 60 / 180), int(fps * 60 / 60))
    ac = np.array([np.dot(onset_env[:-lag], onset_env[lag:])
                   / (len(onset_env) - lag) for lag in lags])
    best = lags[int(np.argmax(ac))]
    bpm = 60.0 * fps / best
    # beat grid 相位: 最大化 onset 在 grid 上的投影
    beat_len = 60.0 / bpm
    grid_n = int(len(mono) / SR / beat_len)
    phases = np.linspace(0, beat_len, 64, endpoint=False)
    scores = []
    for ph in phases:
        s = 0.0
        for b in range(grid_n):
            fi = int((b * beat_len + ph) * fps)
            if 1 < fi < n_frames - 1:
                s += onset_env[fi - 1] + onset_env[fi] + onset_env[fi + 1]
        scores.append(s)
    phase = phases[int(np.argmax(scores))]
    beats = [phase + b * beat_len for b in range(grid_n)
             if phase + b * beat_len < len(mono) / SR]
    # onsets: 局部峰值
    thr = onset_env.mean() + 1.5 * onset_env.std()
    onsets = [i / fps for i in range(1, n_frames - 1)
              if onset_env[i] > thr and onset_env[i] == onset_env[i - 1:i + 2].max()]
    return {"engine": "numpy-onset", "bpm": round(bpm, 1),
            "beats": [round(b, 3) for b in beats],
            "onsets": [round(o, 3) for o in onsets]}


def post_process(res, audio):
    """补全强拍与高潮段。"""
    mono = audio.mean(axis=1)
    dur = len(mono) / SR
    res["duration"] = round(dur, 2)
    beats = res["beats"]
    # 强拍: 每4拍分组, 组内能量最高拍
    downbeats = []
    for g in range(0, len(beats) - 3, 4):
        grp = beats[g:g + 4]
        e = [np.mean(mono[int(b * SR):int((b + 0.2) * SR)] ** 2) for b in grp]
        downbeats.append(round(grp[int(np.argmax(e))], 3))
    res["downbeats"] = downbeats
    # 高潮: 滑动能量均值 > 1.25x 中位的最长连续段
    hop = 2048
    rms = np.array([np.sqrt(np.mean(mono[i:i + hop] ** 2))
                    for i in range(0, len(mono) - hop, hop)])
    win = max(1, int(4 / (hop / SR)))  # 4秒窗
    smooth = np.convolve(rms, np.ones(win) / win, mode="same")
    thr = np.median(smooth) * 1.12
    best_seg, cur, start = (0, 0), 0, None
    for i, v in enumerate(smooth):
        if v >= thr:
            if start is None:
                start = i
            cur = i - start + 1
            if cur > best_seg[1]:
                best_seg = (start, cur)
        else:
            start = None
    # 兜底: 若未找到足够长的高潮段, 取能量最高的 30s 窗
    if best_seg[1] * hop / SR < 8.0:
        w30 = max(1, int(30 / (hop / SR)))
        csum = np.concatenate([[0], np.cumsum(smooth)])
        sums = csum[w30:] - csum[:-w30]
        i0 = int(np.argmax(sums))
        best_seg = (i0, w30)
    t0 = best_seg[0] * hop / SR
    res["climax"] = [round(t0, 2), round(t0 + best_seg[1] * hop / SR, 2)]
    # 降采样能量曲线 (供分镜参考)
    res["energy_curve"] = np.round(
        rms[::max(1, len(rms) // 400)], 4).tolist()
    return res


def run(cfg, ff: str) -> dict:
    p = cfg["paths"]
    if os.path.exists(p["music_analysis"]):
        log.info("使用缓存 %s", p["music_analysis"])
        return json.load(open(p["music_analysis"], encoding="utf-8"))

    user_audio = find_user_audio(cfg["paths"])
    if user_audio:
        wav = decode_to_wav(user_audio, "data/cache/music.wav", ff)
        log.info("使用用户音频: %s", user_audio)
    else:
        log.warning("audio/ 目录无音乐文件, 使用合成 fallback 音轨")
        wav = synth_fallback(cfg, ff)

    audio = read_wav(wav)
    res = _try_librosa(wav) or analyze_np(audio)
    res = post_process(res, audio)
    res["source_file"] = user_audio or "fallback_synth"
    with open(p["music_analysis"], "w", encoding="utf-8") as f:
        json.dump(res, f, ensure_ascii=False)
    log.info("音乐分析完成: %.1fs, %.1f BPM, %d beats, 高潮段 %s",
             res["duration"], res["bpm"], len(res["beats"]), res["climax"])
    return res


if __name__ == "__main__":
    import sys
    import yaml
    sys.path.insert(0, os.path.dirname(__file__))
    logging.basicConfig(level=logging.INFO,
                        format="%(levelname)s %(name)s: %(message)s")
    cfg = yaml.safe_load(open("config/settings.yaml", encoding="utf-8"))
    import imageio_ffmpeg
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    res = run(cfg, ff)
    print(f"引擎 {res['engine']} | {res['duration']}s | {res['bpm']} BPM "
          f"| beats {len(res['beats'])} | 强拍 {len(res['downbeats'])} "
          f"| 高潮 {res['climax']}")
