"""Opt-in experimental single-owner face matching, never used for authorization."""
import base64
import io
import json
import math
import os
import threading
from pathlib import Path

MODEL_NAMES = ('face_detection_yunet_2023mar.onnx', 'face_recognition_sface_2021dec.onnx')
THRESHOLD = 0.50  # Conservative experiment setting, NOT a calibrated security threshold.
LOCK = threading.Lock()

def paths():
    from config import DATA_DIR
    return DATA_DIR / 'face_models', DATA_DIR / 'webcam_owner.dpapi'

def status():
    import importlib.util
    models, profile = paths()
    missing = [n for n in MODEL_NAMES if not (models/n).is_file() or (models/n).stat().st_size < 10000]
    ready = os.name == 'nt' and all(importlib.util.find_spec(m) is not None for m in ('cv2','numpy','win32crypt','PIL')) and not missing
    return {'ready':ready,'enrolled':profile.exists(),'missing_models':missing,'note':'Experimental face matching only. No liveness or login authority. Windows Hello remains separate.'}

def normalize(v):
    v = [float(x) for x in v]
    if len(v) != 128 or not all(math.isfinite(x) for x in v): raise ValueError('Invalid face descriptor.')
    mag = math.sqrt(sum(x*x for x in v))
    if mag < 1e-8: raise ValueError('Invalid face descriptor.')
    return [x/mag for x in v]

def similarity(a,b):
    return sum(x*y for x,y in zip(normalize(a),normalize(b)))

def features(frames):
    if not status()['ready']: raise ValueError('Install the optional OpenCV dependency and the two official model files first.')
    if not isinstance(frames,list) or len(frames)!=3: raise ValueError('Exactly three webcam frames required.')
    import cv2
    import numpy as np
    from PIL import Image
    folder,_ = paths()
    detector=cv2.FaceDetectorYN.create(str(folder/MODEL_NAMES[0]),'',(320,320),0.85,0.3,100)
    recognizer=cv2.FaceRecognizerSF.create(str(folder/MODEL_NAMES[1]),'')
    vectors=[]
    for frame in frames:
        if not isinstance(frame,str) or len(frame)>350000: raise ValueError('Invalid webcam frame size.')
        try:
            raw=base64.b64decode(frame,validate=True)
            with Image.open(io.BytesIO(raw)) as im:
                if im.format!='JPEG' or not (160<=im.width<=960 and 120<=im.height<=720): raise ValueError('Unsupported webcam image.')
                im.load(); img=cv2.cvtColor(np.asarray(im.convert('RGB')),cv2.COLOR_RGB2BGR)
        except Exception: raise ValueError('Invalid webcam image.') from None
        detector.setInputSize((img.shape[1],img.shape[0]))
        _,faces=detector.detect(img)
        if faces is None or len(faces)!=1: raise ValueError('Exactly one clearly visible face is required in each frame.')
        if min(faces[0][2],faces[0][3])<70: raise ValueError('Move closer to the camera.')
        aligned=recognizer.alignCrop(img,faces[0])
        vectors.append(normalize(recognizer.feature(aligned).reshape(-1)))
    return vectors

def enroll(frames):
    with LOCK:
        vectors=features(frames)
        if min(similarity(a,b) for i,a in enumerate(vectors) for b in vectors[i+1:]) < THRESHOLD: raise ValueError('Enrollment frames are inconsistent. Retry with one person in view.')
        from core.state import emergency_stop
        if emergency_stop.is_active(): raise ValueError('Emergency Stop active.')
        import win32crypt
        _,p=paths()
        data=win32crypt.CryptProtectData(json.dumps(vectors).encode(),'PATRIK experimental face profile',None,None,None,1)
        tmp=p.with_suffix('.tmp')
        try:
            tmp.write_bytes(data); os.replace(tmp,p)
        finally:
            tmp.unlink(missing_ok=True)
        return {'enrolled':True,'message':'Encrypted local face profile saved. This does not enable face login.'}

def verify(frames):
    with LOCK:
        _,p=paths()
        if not p.is_file(): raise ValueError('Enroll your own face first.')
        vectors=features(frames)
        import win32crypt
        _,raw=win32crypt.CryptUnprotectData(p.read_bytes(),None,None,None,1)
        refs=json.loads(raw)
        if len(refs)!=3: raise ValueError('Invalid face profile. Remove and re-enroll.')
        scores=[max(similarity(v,r) for r in refs) for v in vectors]
        match=min(scores)>=THRESHOLD
        return {'matched':match,'minimum_similarity':round(min(scores),3),'threshold':THRESHOLD,'message':'Experimental match' if match else 'No match','security_authority':False,'liveness_verified':False}

def remove():
    with LOCK:
        paths()[1].unlink(missing_ok=True)
        return {'enrolled':False,'message':'Local face profile removed.'}
