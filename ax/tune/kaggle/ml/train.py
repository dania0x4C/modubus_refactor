"""전통 머신러닝으로 통제 문장 해석 (LLM과 같은 5조각 교차 검증·같은 변형 문장·같은 누수 차단).
- 지명 찾기: 글자 단위 CRF (도로 / 시작 / 끝 / 지점 / 없음)
- 방향·통제 종류: 글자 n-gram + 로지스틱 회귀 (문장 단위)
- 통제가 아닌 문장: 같은 방식의 분류(구간 있음/없음)
결과: /kaggle/working/ml_results.json (QUICK=1이면 한 조각만, 로컬 오류 확인용)
"""
import glob
import json
import os
import random
import re
import subprocess
import sys
import time

if not os.environ.get('LOCAL'):
    subprocess.run([sys.executable, '-m', 'pip', 'install', '-q', 'sklearn-crfsuite'], check=True)

import sklearn_crfsuite  # noqa: E402
from sklearn.feature_extraction.text import TfidfVectorizer  # noqa: E402
from sklearn.linear_model import LogisticRegression  # noqa: E402
from sklearn.pipeline import make_pipeline  # noqa: E402

DS = os.environ.get('DS') or os.path.dirname(glob.glob('/kaggle/input/**/items.json', recursive=True)[0])
sys.path.insert(0, DS)
import tunelib  # noqa: E402

D = json.load(open(f'{DS}/items.json'))
ITEMS, HOLDOUT = D['items'], D['holdout']
AUG = json.load(open(f'{DS}/augmented.json')) + json.load(open(f'{DS}/rule_augmented.json'))
STRESS = json.load(open(f'{DS}/stress.json')) if os.path.exists(f'{DS}/stress.json') else []
OUT = os.environ.get('OUT', '/kaggle/working/ml_results.json')
SPANS = ('road', 'start', 'end', 'point')


def seg_key(s):
    f = lambda v: ''.join((v or '').split())
    return (f(s['road']), f(s['start']), f(s['end']), f(s['point']))


def examples_for(train_items, test_items):
    """LLM 실험과 같은 규칙: 시험 문장의 구간이 들어간 학습 문장(실제·변형)은 뺀다"""
    banned = {seg_key(s) for it in test_items for s in it['answer']}
    train_items = [it for it in train_items if not banned & {seg_key(s) for s in it['answer']}]
    ids = {it['acc_id'] for it in train_items}
    ex = [(it['text'], it['answer']) for it in train_items]
    ex += [(a['text'], a['answer']) for a in AUG if a['source'] in ids and not banned & {seg_key(s) for s in a['answer']}]
    random.Random(0).shuffle(ex)
    return ex


def norm_text(t):
    return re.sub(r'\s+', ' ', (t or '').replace('\r', ' ')).strip()


def char_type(c):
    if c.isdigit():
        return 'D'
    if '가' <= c <= '힣':
        return 'H'
    if c.isascii() and c.isalpha():
        return 'A'
    return c if not c.isspace() else 'S'


def features(text):
    out = []
    for i, c in enumerate(text):
        f = {'c': c, 't': char_type(c)}
        for d in (-3, -2, -1, 1, 2, 3):
            j = i + d
            f[f'c{d}'] = text[j] if 0 <= j < len(text) else '#'
            f[f't{d}'] = char_type(text[j]) if 0 <= j < len(text) else '#'
        f['bi-'] = text[max(0, i - 1):i + 1]
        f['bi+'] = text[i:i + 2]
        f['tri'] = text[max(0, i - 1):i + 2]
        before = text[:i]
        f['괄호안'] = before.count('(') > before.count(')')
        f['화살표뒤'] = bool(re.search(r'(→|->|<->|↔|~|∼)', before))
        f['대괄호안'] = before.count('[') > before.count(']')
        f['콜론뒤'] = ':' in before[-15:]
        out.append(f)
    return out


def labels(text, answer):
    """정답 지명을 원문에서 찾아 글자마다 B-/I- 표시. 못 찾으면 None(학습에서 제외)"""
    lab = ['O'] * len(text)
    for s in answer:
        for f in SPANS:
            v = norm_text(s[f])
            if not v:
                continue
            pos = text.find(v)
            if pos < 0:
                return None
            if all(x == 'O' for x in lab[pos:pos + len(v)]):
                lab[pos] = f'B-{f}'
                for k in range(pos + 1, pos + len(v)):
                    lab[k] = f'I-{f}'
    return lab


def decode(text, tags):
    spans = []
    cur = None
    for i, t in enumerate(tags):
        if t.startswith('B-') or (t.startswith('I-') and (cur is None or cur[0] != t[2:])):
            if cur:
                spans.append(cur)
            cur = [t[2:], i, i + 1]
        elif t.startswith('I-') and cur:
            cur[2] = i + 1
        else:
            if cur:
                spans.append(cur)
            cur = None
    if cur:
        spans.append(cur)
    return [(f, text[a:b].strip()) for f, a, b in spans]


def build(spans, direction, closure, has):
    """지명들을 구간으로 묶는다: 도로가 나올 때마다 새 구간 (지명만 있고 도로가 없으면 도로 '' 구간 하나)"""
    if not has:
        return []
    segs = []
    for f, v in spans:
        if f == 'road' or not segs or segs[-1].get(f):
            segs.append({k: None for k in SPANS})
            segs[-1]['road'] = ''
        segs[-1][f] = v
    segs = segs or [{'road': '', 'start': None, 'end': None, 'point': None}]
    return [{**s, 'road': s['road'] or '', 'direction': direction, 'closure': closure} for s in segs]


class Constant:
    def __init__(self, v):
        self.v = v

    def predict(self, xs):
        return [self.v for _ in xs]


def train(ex):
    t = time.time()
    X, Y = [], []
    for text, ans in ex:
        tx = norm_text(text)
        lab = labels(tx, ans)
        if lab is not None:
            X.append(features(tx))
            Y.append(lab)
    crf = sklearn_crfsuite.CRF(algorithm='lbfgs', c1=0.1, c2=0.1, max_iterations=150)
    crf.fit(X, Y)
    texts = [norm_text(t) for t, _ in ex]
    clf = {}
    for name, ys in (('direction', [a[0]['direction'] if a else '불명' for _, a in ex]),
                     ('closure', [a[0]['closure'] if a else '불명' for _, a in ex]),
                     ('has', [bool(a) for _, a in ex])):
        if len(set(ys)) < 2:   # 학습 조각에 한 종류만 있으면(예: 통제가 아닌 문장이 없음) 그 값으로 고정
            clf[name] = Constant(ys[0])
            continue
        m = make_pipeline(TfidfVectorizer(analyzer='char_wb', ngram_range=(1, 4), sublinear_tf=True), LogisticRegression(max_iter=2000, C=5))
        m.fit(texts, ys)
        clf[name] = m
    return crf, clf, round(time.time() - t, 1), len(X)


def predict(model, items):
    crf, clf, _, _ = model
    rows, t = [], time.time()
    for it in items:
        tx = norm_text(it['text'])
        tags = crf.predict_single(features(tx))
        pred = build(decode(tx, tags), clf['direction'].predict([tx])[0], clf['closure'].predict([tx])[0], clf['has'].predict([tx])[0])
        rows.append({'id': it.get('acc_id') or it.get('id'), 'answer': it['answer'], 'template': it.get('template', False),
                     'format': it.get('format') or it.get('category'), 'pred': pred, 'pred_fixed': tunelib.postprocess(pred, it['text'])})
    return rows, round((time.time() - t) * 1000 / max(1, len(items)), 2)


def main():
    res = {'cv': [], 'holdout': {}, 'stress': None}
    folds = [0] if os.environ.get('QUICK') else range(5)
    for k in folds:
        tr, te = [it for it in ITEMS if it['fold'] != k], [it for it in ITEMS if it['fold'] == k]
        model = train(examples_for(tr, te))
        rows, ms = predict(model, te)
        res['cv'].append({'fold': k, 'train_sec': model[2], 'n_train': model[3], 'ms_per_item': ms, 'rows': rows})
        print(f'조각 {k}: 학습 {model[3]}개 {model[2]}초 | 추론 {ms}ms/건 | {tunelib.score(rows, "pred_fixed")}', flush=True)
    if os.environ.get('QUICK'):
        json.dump(res, open(OUT, 'w'), ensure_ascii=False, indent=1)
        return
    for g, fmts in HOLDOUT.items():
        tr, te = [it for it in ITEMS if it['format'] not in fmts], [it for it in ITEMS if it['format'] in fmts]
        rows, _ = predict(train(examples_for(tr, te)), te)
        res['holdout'][g] = rows
        print(f'형식 빼기 {g}: {tunelib.score(rows, "pred_fixed")}', flush=True)
    if STRESS:
        rows, _ = predict(train(examples_for(ITEMS, [])), STRESS)
        res['stress'] = rows
        print(f'시험지 42문제: {tunelib.score(rows, "pred_fixed")}', flush=True)
    json.dump(res, open(OUT, 'w'), ensure_ascii=False, indent=1)


main()
