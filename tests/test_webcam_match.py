import math
import pytest
from modules import webcam_match as m

def test_similarity_and_normalize():
    a=[1.0]+[0.0]*127
    b=[0.0,1.0]+[0.0]*126
    assert m.similarity(a,a)==pytest.approx(1)
    assert m.similarity(a,b)==pytest.approx(0)
    assert m.similarity(a,[-x for x in a])==pytest.approx(-1)
    assert m.normalize([2*x for x in a])==a

@pytest.mark.parametrize('v',[[0]*128,[1]*127,[math.nan]+[0]*127,[math.inf]+[0]*127])
def test_reject_invalid_descriptor(v):
    with pytest.raises(ValueError):m.normalize(v)

def test_missing_models(tmp_path,monkeypatch):
    monkeypatch.setattr(m,'paths',lambda:(tmp_path,tmp_path/'owner'))
    assert m.status()['ready'] is False
    assert m.status()['missing_models']==list(m.MODEL_NAMES)
    with pytest.raises(ValueError,match='official model'):m.features([])

def test_no_profile(tmp_path,monkeypatch):
    monkeypatch.setattr(m,'paths',lambda:(tmp_path,tmp_path/'owner'))
    with pytest.raises(ValueError,match='Enroll'):m.verify([])
    assert m.remove()['enrolled'] is False
