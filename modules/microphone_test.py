"""Explicit, local-only short microphone level measurement. No audio is stored."""
import math
import array
import sys


def levels(raw):
    values = array.array('h')
    values.frombytes(raw)
    if sys.byteorder != 'little':
        values.byteswap()
    if not values:
        return 0.0, 0.0
    return math.sqrt(sum(v*v for v in values)/len(values))/32768, max(abs(v) for v in values)/32768


def test_microphone():
    from config import load_config
    from core.state import emergency_stop
    cfg = load_config()
    if emergency_stop.is_active() or cfg.mic_muted:
        return {'ok':False,'error':'Microphone test blocked by mute or Emergency Stop.'}
    pa = stream = None
    try:
        import pyaudio
        from modules.audio_lifecycle import create_audio, release_audio
        pa = create_audio(pyaudio)
        info = pa.get_default_input_device_info() if cfg.mic_device_index is None else pa.get_device_info_by_index(cfg.mic_device_index)
        rate = int(info['defaultSampleRate'])
        stream = pa.open(format=pyaudio.paInt16, channels=1, rate=rate, input=True, input_device_index=int(info['index']), frames_per_buffer=1024)
        rms = peak = 0.0
        for _ in range(max(1, round(3*rate/1024))):
            if emergency_stop.is_active():
                return {'ok':False,'error':'Microphone test stopped.'}
            r,p = levels(stream.read(1024,exception_on_overflow=False))
            rms,peak = max(rms,r),max(peak,p)
        return {'ok':True,'device':info.get('name'),'sample_rate':rate,'peak_pct':round(100*peak,3),'max_block_rms_pct':round(100*rms,3),'signal_detected':peak>0.005,'note':'Audio samples discarded. Signal presence is not proof of speech recognition or microphone quality; speak during the test.'}
    except Exception as exc:
        return {'ok':False,'error':'Microphone input unavailable: '+type(exc).__name__+'. Check Windows permissions, selected device and driver.'}
    finally:
        if stream is not None:
            try: stream.close()
            except Exception: pass
        if pa is not None:
            try: release_audio(pa)
            except Exception: pass
