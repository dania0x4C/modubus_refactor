"""서비스와 같은 코드 보정(extract.postprocess)을 dict 구간에 적용. 튜닝 모델도 같은 안전망을 쓴다."""
from common import FIELDS  # noqa: F401  (경로 설정)
from extract import Segment, postprocess


def postprocess_dicts(segs, text):
    objs = [Segment(**{**s, 'time_text': None}) for s in segs]
    return [{k: v for k, v in s.model_dump().items() if k != 'time_text'} for s in postprocess(objs, text)]
