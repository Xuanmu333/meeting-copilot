"""Local, opt-in voice profiles and per-session speaker matching."""
import io
import sqlite3
import uuid
import wave
from contextlib import closing
from pathlib import Path

import numpy as np

from common import read_wav_float, resample, resolve_path

V2 = "models/3dspeaker_speech_eres2netv2_sv_zh-cn_16k-common.onnx"
SILERO = "models/silero_vad.onnx"
STORE = Path.home() / ".meeting-copilot" / "voices.sqlite3"


def extractor(cfg):
    import sherpa_onnx as sherpa
    d = cfg["diarization"]
    return sherpa.SpeakerEmbeddingExtractor(sherpa.SpeakerEmbeddingExtractorConfig(
        model=resolve_path(d["embedding_model"]), num_threads=int(d.get("num_threads", 4))))


def embedding(model, audio):
    if model is None or len(audio) < 16000 or np.max(np.abs(audio)) < 0.002:
        return None
    stream = model.create_stream()
    stream.accept_waveform(16000, audio)
    stream.input_finished()
    vec = np.asarray(model.compute(stream), dtype=np.float32)
    norm = np.linalg.norm(vec)
    return vec / norm if np.isfinite(norm) and norm > 0 else None


def detector():
    import sherpa_onnx as sherpa
    path = resolve_path(SILERO)
    if not Path(path).is_file():
        return None
    config = sherpa.VadModelConfig()
    config.silero_vad.model = path
    return sherpa.VoiceActivityDetector(config, buffer_size_in_seconds=60)


def voiced(vad, audio):
    if vad is None:
        return audio
    vad.reset()
    for start in range(0, len(audio), 512):
        vad.accept_waveform(audio[start:start+512])
    vad.flush()
    pieces = []
    while not vad.empty():
        pieces.append(np.asarray(vad.front.samples, dtype=np.float32))
        vad.pop()
    return np.concatenate(pieces) if pieces else np.empty(0, dtype=np.float32)


def database():
    STORE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(STORE)
    db.execute("PRAGMA secure_delete=ON")
    db.execute("""CREATE TABLE IF NOT EXISTS profiles(
        id TEXT PRIMARY KEY, name TEXT UNIQUE COLLATE NOCASE, model TEXT,
        vector BLOB, samples INTEGER, consent_at TEXT)""")
    return db


def profiles():
    if not STORE.exists():
        return []
    with closing(database()) as db:
        return [dict(id=i, name=n, samples=s, model=m) for i, n, s, m in
                db.execute("SELECT id,name,samples,model FROM profiles ORDER BY name")]


def remove(profile_id):
    with closing(database()) as db, db:
        db.execute("DELETE FROM profiles WHERE id=?", (profile_id,))


def enroll(cfg, name, raw):
    name = name.strip()
    if not name or len(name) > 64 or not name.isprintable():
        raise ValueError("Enter a unique display name (1–64 characters).")
    try:
        with wave.open(io.BytesIO(raw)) as f:
            if not 8000 <= f.getframerate() <= 96000 or f.getnframes() > f.getframerate()*45:
                raise ValueError("Use a 5–45 second WAV recording.")
        audio, rate = read_wav_float(io.BytesIO(raw))
    except (EOFError, wave.Error, ValueError):
        raise ValueError("Use a 5–45 second, 16-bit PCM WAV file.") from None
    audio = voiced(detector(), resample(audio, rate))
    if len(audio) < 5*16000:
        raise ValueError("Include at least five seconds of clear speech.")
    model = extractor(cfg)
    vectors = [embedding(model, part) for part in np.array_split(audio, 2)]
    if any(v is None for v in vectors) or vectors[0] @ vectors[1] < 0.5:
        raise ValueError("Use a clearer sample of a single speaker.")
    vec = np.mean(vectors, axis=0)
    vec /= np.linalg.norm(vec)
    key = Path(cfg["diarization"]["embedding_model"]).name
    with closing(database()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT model,vector,samples FROM profiles WHERE name=?", (name,)).fetchone()
        if row:
            old = np.frombuffer(row[1], np.float32)
            if row[0] != key or old.shape != vec.shape or old @ vec < 0.65:
                raise ValueError("Sample does not match this profile. Check name and model.")
            vec = old * row[2] + vec
            vec /= np.linalg.norm(vec)
            db.execute("UPDATE profiles SET vector=?,samples=samples+1,consent_at=datetime('now') WHERE name=?",
                       (vec.tobytes(), name))
        else:
            db.execute("INSERT INTO profiles VALUES (?,?,?,?,1,datetime('now'))",
                       (uuid.uuid4().hex, name, key, vec.tobytes()))


def identify(cfg, vec, *, suggest=False, short=False):
    d = cfg.get("diarization", {})
    if vec is None or not d.get("recognize_profiles") or not STORE.exists():
        return None
    with closing(database()) as db:
        matches = sorted(((float(vec @ np.frombuffer(blob, np.float32)), name)
                          for name, blob in db.execute("SELECT name,vector FROM profiles WHERE model=?",
                                                       (Path(d["embedding_model"]).name,))
                          if len(blob) == vec.nbytes), reverse=True)
    if suggest and matches and matches[0][0] >= 0.58:
        return matches[0][1]
    # Brief replies carry less evidence. Only assign a name for a stronger match.
    if (matches and matches[0][0] >= (0.80 if short else 0.72)
            and (len(matches) == 1 or matches[0][0]-matches[1][0] >= 0.09)):
        return matches[0][1]
    return None


def label(prefix, index):
    return prefix + (chr(65 + index) if index < 26 else str(index + 1))


class SpeakerPool:
    def __init__(self):
        self.known = []
        self.pending = []

    def assign(self, vec, seconds, threshold):
        if vec is None:
            return None
        scores = [float(vec @ center) for center in self.known]
        if scores and max(scores) >= threshold:
            index = int(np.argmax(scores))
            center = self.known[index] * 4 + vec
            self.known[index] = center / np.linalg.norm(center)
            return index
        if seconds < 1.5:
            return None
        # A single outlier must not create another permanent identity.
        if scores:
            for i, candidate in enumerate(self.pending):
                if candidate @ vec >= threshold:
                    center = self.pending.pop(i) + vec
                    vec = center / np.linalg.norm(center)
                    break
            else:
                self.pending = self.pending[-31:] + [vec]
                return None
        self.known.append(vec)
        return len(self.known)-1


def reconcile(cfg, audio, turns, labels, allow_merge):
    """Compare representative speech from each offline cluster, never overlapping turns."""
    model = extractor(cfg)
    centers = {}
    spans = {}
    matching = cfg.get("diarization", {}).get("recognize_profiles")
    for speaker in labels:
        spans[speaker] = [(a, b) for a, b, who in turns if who == speaker]
        longest = sorted(spans[speaker], key=lambda t: t[1]-t[0], reverse=True)[:4]
        clips = []
        for a, b in longest:
            if b-a < (1 if matching else 1.5):
                continue
            if matching and any(x < b and y > a and who != speaker for x, y, who in turns):
                continue
            clips.append(audio[int(a*16000):int(min(b,a+6)*16000)])
        length = sum(map(len, clips))
        if length < (16000 if matching else 48000):
            continue
        vec = embedding(model, np.concatenate(clips))
        if vec is None:
            continue
        name = identify(cfg, vec, short=length < 48000)
        if name:
            labels[speaker] = name
        elif allow_merge and length >= 48000:
            for other, center in centers.items():
                if vec @ center < 0.78:
                    continue
                if any(a < y and b > x for a, b in spans[speaker] for x, y in spans[other]):
                    continue
                labels[speaker] = labels[other]
                spans[other].extend(spans[speaker])
                break
            else:
                centers[speaker] = vec


def keep_clip(clips, audio):
    """Keep at most six short candidates, preferring longer, unclipped speech."""
    audio = audio[:12*16000]
    if len(audio) < 8000 or np.max(np.abs(audio)) < .002:
        return
    score = len(audio) * (0.2 if np.mean(np.abs(audio) >= .995) > .01 else 1)
    if len(clips) < 6 or score > clips[-1][0]:
        clips.append((score, audio.copy()))
        clips.sort(key=lambda pair: pair[0], reverse=True)
        del clips[6:]


def recorded_clips(directory, turns, label):
    clips = []
    vad = detector()
    candidates = sorted((u for u in turns if u["speaker"] == label and u["track"] in ("mic", "sys")
                         and u["end"] - u["start"] >= .5 and u["start"] >= 0),
                        key=lambda u: u["start"] - u["end"])
    for u in candidates[:12]:
        path = Path(directory) / (u["track"] + ".wav")
        if not path.is_file() or path.is_symlink():
            continue
        start, end = u["start"], min(u["end"], u["start"] + 12)
        if any(t["track"] == u["track"] and t["speaker"] != label and
               t["start"] < end and t["end"] > start for t in turns):
            continue
        with wave.open(str(path)) as f:
            rate = f.getframerate()
            if f.getsampwidth() != 2 or start * rate >= f.getnframes():
                continue
            f.setpos(int(start * rate))
            data = np.frombuffer(f.readframes(int((end-start)*rate)), '<i2')
            audio = data.reshape(-1, f.getnchannels()).mean(axis=1).astype(np.float32)/32768
        keep_clip(clips, voiced(vad, resample(audio, rate)))
        if sum(len(x) for _, x in clips) >= 24*16000:
            break
    return clips


def preview(cfg, clips, offset=0):
    from common import write_wav_float
    if not clips:
        raise ValueError("No clear speech available yet. Try again after more speech or check the recording.")
    offset %= len(clips)
    pieces = []
    for _, part in clips[offset:] + clips[:offset]:
        pieces.append(part)
        if sum(map(len, pieces)) >= 8*16000:
            break
    audio = np.concatenate(pieces)[:12*16000]
    buf = io.BytesIO()
    write_wav_float(buf, audio, 16000)
    enabled = bool(cfg["diarization"].get("recognize_profiles"))
    suggestion = None
    if enabled and len(audio) >= 32000:
        suggestion = identify(cfg, embedding(extractor(cfg), audio), suggest=True)
    return buf.getvalue(), enabled, suggestion
