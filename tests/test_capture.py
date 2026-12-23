from contextlib import contextmanager, nullcontext
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np

from session_manager import LiveSession
import voice_record
from voice_record import LevelProbe, Track

with patch.dict(os.environ, VOICE_RECORD_CONFIG=str(Path(voice_record.BASE_DIR) / "config.example.json")):
    import server


class StereoInput:
    name = "USB input"
    channels = 2
    samplerate = 44100

    def __init__(self):
        self.closed = 0
        self.on_read = None

    @contextmanager
    def recorder(self, samplerate, channels):
        if (samplerate, channels) != (self.samplerate, self.channels):
            raise ValueError("unsupported input format")
        try:
            yield self
        finally:
            self.closed += 1

    def record(self, numframes):
        self.on_read()
        return np.full((numframes, self.channels), 0.25, dtype=np.float32)


class TestCapture(unittest.TestCase):
    def test_recording_cannot_reuse_existing_session_directory(self):
        with TemporaryDirectory() as root:
            session = LiveSession({}, title="test", sys_id=None, mic_id=None, out_root=root, realtime_enabled=False)
            previous = Path(session.session_dir)
            previous.mkdir()
            session.mic_dev = Mock()
            with patch.object(session, "_resolve_devices", return_value=([], [])), \
                    patch("voice_record.Recorder"), patch("session_manager.threading.Thread"):
                session.start()
            self.assertNotEqual(previous, Path(session.session_dir))
            self.assertFalse((previous / "session.json").exists())

    def test_wasapi_opens_stereo_even_when_mono_can_open(self):
        device = Mock(channels=2, samplerate=48000)
        device.recorder.return_value = nullcontext(device)
        with patch.object(sys, "platform", "win32"):
            with voice_record.open_recorder(device, 48000) as (_, rate, channels):
                self.assertEqual((rate, channels), (48000, 2))
        device.recorder.assert_called_once_with(samplerate=48000, channels=2)

    def test_coreaudio_ids_round_trip_and_virtual_input_is_a_loopback(self):
        mic = SimpleNamespace(name="USB input", id=42)
        virtual = SimpleNamespace(name="BlackHole 2ch", id=51)
        soundcard = Mock()
        soundcard.all_microphones.return_value = [mic, virtual]
        with patch.dict(sys.modules, soundcard=soundcard), patch.object(sys, "platform", "darwin"):
            loopbacks, mics = voice_record.list_devices()
            soundcard.all_microphones.assert_called_once_with(include_loopback=False)
            session = LiveSession({}, title="test", sys_id="51", mic_id="42", out_root="")
            session._resolve_devices()
        self.assertEqual([device["id"] for device in mics], ["42"])
        self.assertEqual([device["id"] for device in loopbacks], ["51"])
        self.assertIs(session.sys_dev["obj"], virtual)
        self.assertIs(session.mic_dev["obj"], mic)

    def test_track_prepares_native_format_and_writes_mono_wav(self):
        device = StereoInput()
        with TemporaryDirectory() as root:
            path = str(Path(root) / "mic.wav")
            track = Track("mic", device, 48000, 0.1, path)
            track.prepare()
            device.on_read = track.stop_evt.set
            track.start()
            self.assertTrue(track.stop_evt.wait(2))
            track.stop()

            self.assertIsNone(track.error)
            with wave.open(path, "rb") as recording:
                self.assertEqual(recording.getframerate(), 44100)
                self.assertEqual(recording.getnchannels(), 1)
                self.assertEqual(recording.getnframes(), 4410)
                pcm = np.frombuffer(recording.readframes(4410), dtype="<i2")
                self.assertTrue(np.all(pcm == int(0.25 * 32767)))
            self.assertEqual(device.closed, 2)

    def test_level_probe_accepts_the_same_native_format(self):
        device = StereoInput()
        probe = LevelProbe(device, 48000)
        device.on_read = probe.stop
        probe.run()
        self.assertIsNone(probe.error)
        self.assertEqual(probe.snapshot(), (0.25, 0.25))
        self.assertEqual(device.closed, 1)

    def test_recording_waits_for_probe_to_close_device(self):
        device = StereoInput()
        probe = LevelProbe(device)
        reading = threading.Event()

        def read():
            reading.set()
            probe.stop_evt.wait(3)

        device.on_read = read
        probe.start()
        self.addCleanup(probe.join, 3)
        self.addCleanup(probe.stop)
        self.assertTrue(reading.wait(2))
        closed_at_start = []
        with patch.object(server.APP, "session", None), patch.object(server.APP, "probes", {"42": probe}), \
                patch("server.LiveSession") as session:
            session.return_value.start.side_effect = lambda: closed_at_start.append(device.closed)
            server.Handler._api_post(Mock(), "/api/session/start", {"mic_id": "42"})
            self.assertEqual(closed_at_start, [1])
            self.assertFalse(server.APP.probes)

    def test_late_probe_cannot_reopen_recording_device(self):
        mic = {"id": "42", "obj": object()}
        with patch.object(server.APP, "session", SimpleNamespace(ended_at=None)), \
                patch.object(server.APP, "probes", {}), patch("voice_record.list_devices", return_value=([], [mic])), \
                patch("voice_record.LevelProbe") as probe:
            server.Handler._api_post(Mock(), "/api/devices/probe/start", {"id": "42"})
            probe.assert_not_called()

    def test_stuck_probe_has_bounded_wait_and_blocks_device_reuse(self):
        probe = Mock(spec=LevelProbe)
        probe.is_alive.return_value = True
        with patch.object(server.APP, "session", None), patch.object(server.APP, "probes", {"42": probe}), \
                patch("server.LiveSession") as session:
            server.Handler._api_post(Mock(), "/api/devices/probe/stop", {})
            server.Handler._api_post(Mock(), "/api/session/start", {"mic_id": "42"})
            probe.join.assert_called()
            self.assertLessEqual(probe.join.call_args.kwargs["timeout"], 2)
            self.assertIs(server.APP.probes["42"], probe)
            session.assert_not_called()

    def test_missing_explicit_input_does_not_substitute_another_microphone(self):
        other_input = {"id": "42", "name": "Another mic", "obj": object()}
        with TemporaryDirectory() as root, patch("voice_record.list_devices", return_value=([], [other_input])):
            session = LiveSession({}, title="test", sys_id="__none__", mic_id="17", out_root=root)
            with self.assertRaisesRegex(RuntimeError, "microphone"):
                session.start()
            self.assertEqual(list(Path(root).iterdir()), [])

    def test_cli_reports_disconnected_selected_device(self):
        other_input = {"id": "42", "name": "Another mic"}
        with patch.object(sys, "argv", ["voice_record.py", "--headless", "--no-sys", "--mic-device", "17"]), \
             patch("voice_record.load_config", return_value={}), \
             patch("voice_record.list_devices", return_value=([], [other_input])), \
             patch("voice_record.pick_default") as pick_default:
            with self.assertLogs("record", level="ERROR"):
                self.assertEqual(voice_record.main(), 2)
            pick_default.assert_not_called()

    def test_cli_fails_when_a_selected_input_stops_delivering_audio(self):
        device = StereoInput()
        device.on_read = Mock(side_effect=OSError("input disconnected"))
        mic = {"id": "42", "name": device.name, "obj": device}
        with TemporaryDirectory() as root:
            args = ["voice_record.py", "--headless", "--no-realtime", "--no-sys",
                    "--mic-device", "42", "--out", root, "--duration", "1"]
            with patch.object(sys, "argv", args), patch("voice_record.load_config", return_value={}), \
                 patch("voice_record.list_devices", return_value=([], [mic])), self.assertLogs("record", "ERROR"):
                self.assertNotEqual(voice_record.main(), 0)
