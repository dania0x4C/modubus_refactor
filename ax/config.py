"""AX 분석 공통 설정. 키는 백엔드 .env에서 읽는다 (저장소에 올리지 않음)."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'      # 도로망·API 캐시 (gitignore)
OUT = ROOT / 'out'        # 분석 결과 (gitignore)
CACHE = DATA / 'cache'

_env_file = ROOT.parent / '.env'
ENV = dict(re.findall(r'^(\w+)=(.*)$', _env_file.read_text(), re.M)) if _env_file.exists() else {}


def env(name, default=None):
    v = ENV.get(name, default)
    return v.strip().strip('"') if isinstance(v, str) else v


ANTHROPIC_MODEL = env('ANTHROPIC_MODEL', 'claude-haiku-4-5-20251001')
AI_DAILY_REQUEST_LIMIT = int(env('AI_DAILY_REQUEST_LIMIT', '300'))

# 판정 기준 (실험으로 정한 값, docs/ax-design.md)
NAME_SEARCH_RADIUS = 2000     # 통제 좌표에서 이 거리 안의 노드 이름만 인정
KAKAO_RADIUS = 1000           # 카카오 검색 반경
SNAP_MAX = 250                # 카카오 결과 → 원문 도로 노드 최대 거리 (학교처럼 도로에서 떨어진 시설 고려)
SNAP_SURE = 150               # 이보다 멀면 "추정"
CLUSTER_R = 80                # 큰 교차로는 노드 여러 개 → 반경 안 같은 도로 노드를 한 끝점으로
COORD_NEAR = 300              # 공식 통제 좌표가 찾은 구간에서 이 거리 안이면 독립 대조 통과
POINT_R = 60                  # 지점형 통제: 공식 좌표 반경 안 링크를 통제 구간으로
STOP_ON_SEGMENT = 25          # 정류장이 통제 링크에서 이 거리 안이고, 가장 가까운 링크가 통제 링크면 영향 정류장
