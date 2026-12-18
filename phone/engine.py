"""지표 · 점수 · 리스크 · 시나리오 · 백테스트."""
import os
import numpy as np, pandas as pd

W = dict(trend=15, volume=10, turnover=5, momentum=12, tech=15, flow=10, vol=8, breakout=10, rs=10, rr=5)
LBL = dict(trend="추세 강도", volume="거래량 급증", turnover="거래대금 증가", momentum="가격 모멘텀", tech="기술적 지표 우호",
           flow="외국인·기관 순매수", vol="변동성 안정", breakout="돌파 가능성", rs="시장 대비 강세", rr="손익비 양호")


def ema(s, n):
    return s.ewm(span=n, adjust=False).mean()


def indicators(df):
    d = df.copy()
    c, h, l, v = d.close, d.high, d.low, d.volume
    for n in (5, 20, 60, 120):
        d[f"sma{n}"] = c.rolling(n).mean()
    d["ema12"], d["ema26"] = ema(c, 12), ema(c, 26)
    d["macd"] = d.ema12 - d.ema26
    d["mh"] = d.macd - ema(d.macd, 9)  # 'hist'는 pandas 메서드명과 충돌하므로 mh
    dl = c.diff()
    rs = dl.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean() / (-dl.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    d["rsi"] = 100 - 100 / (1 + rs)
    sd = c.rolling(20).std()
    d["bb_up"], d["bb_lo"] = d.sma20 + 2 * sd, d.sma20 - 2 * sd
    d["bb_pos"] = (c - d.bb_lo) / (d.bb_up - d.bb_lo)
    pc = c.shift()
    tr = pd.concat([h - l, (h - pc).abs(), (l - pc).abs()], axis=1).max(axis=1)
    d["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
    um, dm = h.diff(), -l.diff()
    pdi = 100 * pd.Series(np.where((um > dm) & (um > 0), um, 0.0), index=d.index).ewm(alpha=1 / 14, adjust=False).mean() / d.atr
    mdi = 100 * pd.Series(np.where((dm > um) & (dm > 0), dm, 0.0), index=d.index).ewm(alpha=1 / 14, adjust=False).mean() / d.atr
    d["adx"] = (100 * (pdi - mdi).abs() / (pdi + mdi)).ewm(alpha=1 / 14, adjust=False).mean()
    d["obv"] = (np.sign(dl).fillna(0) * v).cumsum()
    d["vwap20"] = (((h + l + c) / 3) * v).rolling(20).sum() / v.rolling(20).sum()
    d["vol_ratio"] = v / v.rolling(20).mean()
    d["turnover"] = c * v  # 종가×거래량 근사
    d["to_chg"] = d.turnover.rolling(5).mean() / d.turnover.rolling(20).mean()
    d["hh20"] = h.rolling(20).max().shift()
    return d


def f01(v):
    return None if v is None or not np.isfinite(v) else float(np.clip(v, 0, 1))


def scenarios(c):
    """무조건부 기저확률: 이 종목의 과거 h일 수익률 분포. 예측 모델이 아니다."""
    sig = np.log(c).diff().tail(250).std()
    out = {}
    for h in (1, 3, 5, 20):
        fr = (c.shift(-h) / c - 1).dropna().tail(500)
        b = 0.25 * sig * np.sqrt(h)
        out[h] = dict(up=float((fr > b).mean()), flat=float((fr.abs() <= b).mean()), down=float((fr < -b).mean()), n=len(fr))
    return out


def analyze(code, name, d, bench, equity=1e7, risk_pct=0.01):
    d = d.dropna(subset=["sma60", "atr", "rsi", "adx", "hh20", "vwap20", "bb_pos"])
    if len(d) < 80:
        raise ValueError("데이터 부족")
    x, c = d.iloc[-1], d.close
    px = float(x.close)
    atr = float(x.atr)
    align = 1.0 if x.sma5 > x.sma20 > x.sma60 and px > x.sma60 else 0.5 if px > x.sma60 else 0.1
    b = bench["close"].reindex(c.index).ffill()
    brt = b.iloc[-1] / b.iloc[-61] - 1
    ret20, ret60 = c.iloc[-1] / c.iloc[-21] - 1, c.iloc[-1] / c.iloc[-61] - 1
    stop, hh60 = px - 2 * atr, float(d.high.tail(60).max())
    target = max(px + 3 * atr, hh60)
    rr = (target - px) / (px - stop)
    flow = None
    if "foreign" in d and d.foreign.tail(5).notna().all():
        net = float((d.foreign + d.inst).tail(5).sum())
        flow = f01(0.5 + 5 * net / float(d.turnover.tail(20).mean() * 5))
    tech = np.mean([1 if 50 <= x.rsi <= 70 else .5 if 40 <= x.rsi < 50 or 70 < x.rsi <= 80 else .2,
                    1 if x.mh > 0 and x.mh > d.mh.iloc[-2] else .5 if x.mh > 0 else 0,
                    float(px > x.vwap20), float(x.obv > d.obv.iloc[-21]), 1 if .5 <= x.bb_pos <= .95 else .3])
    dist = (x.hh20 - px) / px
    brk = (1.0 if x.vol_ratio > 1.2 else .7) if px >= x.hh20 else 1 - dist / .05
    F = dict(trend=f01(x.adx / 40 * align), volume=f01((x.vol_ratio - 1) / 2), turnover=f01(x.to_chg - 1),
             momentum=f01((ret20 + .05) / .25), tech=f01(tech), flow=flow, vol=f01(1 - (atr / px - .015) / .05),
             breakout=f01(brk), rs=f01(.5 + (ret60 - brt) / .3), rr=f01((rr - 1) / 2))
    ok = {k: v for k, v in F.items() if v is not None}  # 없는 지표는 제외하고 가중치 재정규화
    score = sum(W[k] * v for k, v in ok.items()) / sum(W[k] for k in ok) * 100
    top = sorted(ok, key=lambda k: -W[k] * ok[k])[:3]
    reasons = [LBL[k] for k in top]
    if x.sma20 > x.sma60 and d.sma20.iloc[-6] <= d.sma60.iloc[-6]:
        reasons.append("골든크로스(최근 5일)")
    ap = atr / px
    grade = "낮음" if ap < .02 else "보통" if ap < .04 else "높음" if ap < .06 else "매우 높음"
    return dict(code=code, name=name, date=d.index[-1].strftime("%Y-%m-%d"), price=round(px, 2),
                chg=round(float(c.iloc[-1] / c.iloc[-2] - 1) * 100, 2), score=round(float(score), 1),
                adx=round(float(x.adx), 1), risk_grade=grade, atr_pct=round(ap * 100, 2),
                entry=[round(px - .5 * atr, 2), round(px, 2)], stop=round(stop, 2), target=round(target, 2),
                rr=round(rr, 2), shares=int(equity * risk_pct / (px - stop)),
                scenario=f"추세 유지 시 {target:,.2f} 부근 시도, {stop:,.2f} 이탈 시 시나리오 무효",
                reasons=reasons, factors={k: None if v is None else round(v, 2) for k, v in F.items()},
                flow_available=flow is not None, scenarios=scenarios(c), delayed=True)


def _m(r, tr):
    n = len(r)
    if n < 20:
        return None
    eq = (1 + r).cumprod()
    w, l = tr[tr > 0], tr[tr <= 0]
    return dict(cum=eq.iloc[-1] - 1, cagr=eq.iloc[-1] ** (252 / n) - 1, mdd=(eq / eq.cummax() - 1).min(),
                sharpe=r.mean() / r.std() * np.sqrt(252) if r.std() > 0 else 0, trades=len(tr),
                win=len(w) / len(tr) if len(tr) else 0, avg_win=w.mean() if len(w) else 0,
                avg_loss=l.mean() if len(l) else 0, payoff=w.mean() / -l.mean() if len(w) and len(l) and l.mean() else 0)


def backtest(d, market, split=0.7):
    """규칙: 종가>SMA60 & SMA20>SMA60 & MACD히스토그램>0 & RSI<75 이면 진입, 종가<SMA20 이면 청산.
    신호는 종가에 확정하고 체결은 다음 거래일 시가(룩어헤드 방지). 규칙에 학습 파라미터가 없어
    구간 분할은 과거/최근 성과 일관성 확인용이다."""
    fee = float(os.getenv("FEE_BPS", "15")) / 1e4
    tax = float(os.getenv("SELL_TAX_BPS", "0" if market == "US" else "18")) / 1e4
    c, o = d.close, d.open
    sig = ((c > d.sma60) & (d.sma20 > d.sma60) & (d.mh > 0) & (d.rsi < 75)).values
    ex = (c < d.sma20).values
    cur, pos = 0, []
    for s, e in zip(sig, ex):
        cur = 1 if (cur == 0 and s) else 0 if (cur == 1 and e) else cur
        pos.append(cur)
    p = pd.Series(pos, index=d.index).shift(1).fillna(0)  # 오늘 보유 = 어제 종가 신호
    pp = p.shift(1).fillna(0)
    r = pd.Series(np.select([(p == 1) & (pp == 1), (p == 1) & (pp == 0), (p == 0) & (pp == 1)],
                            [c / c.shift() - 1, c / o - 1, o / c.shift() - 1], 0.0), index=d.index).fillna(0)
    r = r - (p != pp) * fee - ((p == 0) & (pp == 1)) * tax
    act = (p == 1) | ((p == 0) & (pp == 1))
    tid = ((p == 1) & (pp == 0)).cumsum()
    bh = (c.pct_change()).fillna(0)
    cut = int(len(r) * split)

    def seg(a, b):
        m = act.iloc[a:b]
        tr = (1 + r.iloc[a:b][m]).groupby(tid.iloc[a:b][m]).prod() - 1
        return _m(r.iloc[a:b], tr)

    e = pd.Series(dtype=float)
    return dict(full=seg(0, len(r)), in_sample=seg(0, cut), out_sample=seg(cut, len(r)),
                buyhold_full=_m(bh, e), buyhold_oos=_m(bh.iloc[cut:], e), cost=dict(fee=fee, sell_tax=tax),
                note="체결 가정: 다음 거래일 시가. 비용(수수료+슬리피지, 매도세)을 반영. 과거 성과는 미래를 보장하지 않음.")
