"""会后可选的 OpenAI 语音精修。输入音频留在内存中，沿用本地发言时间和说话人。"""
import http.client
import io
import json
import os
import uuid
import wave

import numpy as np

from common import resample


def api_key(cfg):
    return cfg.get("_transcription_session_key") or os.environ.get("OPENAI_API_KEY", "")


def transcribe_clip(samples, key):
    wav = io.BytesIO()
    with wave.open(wav, "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        f.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    boundary = uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="model"\r\n\r\ngpt-transcribe\r\n'
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
            'Content-Type: audio/wav\r\n\r\n').encode() + wav.getvalue() + f'\r\n--{boundary}--\r\n'.encode()
    conn = http.client.HTTPSConnection("api.openai.com", timeout=90)
    try:
        conn.request("POST", "/v1/audio/transcriptions", body, {
            "Authorization": f"Bearer {key}", "Content-Type": f"multipart/form-data; boundary={boundary}",
        })
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError(f"OpenAI returned HTTP {response.status}")
        text = json.loads(response.read()).get("text")
        if not isinstance(text, str) or not text.strip():
            raise RuntimeError("OpenAI returned no transcript text")
        return text.strip()
    except (OSError, http.client.HTTPException, ValueError, AttributeError):
        raise RuntimeError("OpenAI connection or response error") from None
    finally:
        conn.close()


def refine_turns(utterances, tracks, key, progress):
    if not key:
        raise RuntimeError("Add an OpenAI API key in speech settings.")
    turns = []
    for u in utterances:
        last = turns[-1] if turns else None
        if (last and last["track"] == u["track"] and last["speaker"] == u["speaker"]
                and 0 <= u["start"] - last["end"] <= 1.5 and u["end"] - last["start"] <= 60):
            last["end"] = u["end"]
        else:
            turns.append(dict(u))
    for i, turn in enumerate(turns, 1):
        progress(f"GPT refining segment {i}/{len(turns)}…")
        audio, sr = tracks[turn["track"]]
        clip = audio[max(0, round(turn["start"] * sr)):round(turn["end"] * sr)]
        if not len(clip) or len(clip) > sr * 600:
            raise RuntimeError("Unexpected segment length")
        turn["text"] = transcribe_clip(resample(clip, sr, 16000), key)
    return turns
