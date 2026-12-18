import os, json, time, math, sqlite3, threading, datetime as dt
from concurrent.futures import ThreadPoolExecutor
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
import data, engine

N = int(os.getenv("UNIVERSE_TOP_N", "150"))
HOURS = float(os.getenv("SCAN_HOURS", "6"))
DB = os.getenv("TITAN_DB", "titan.db")
app = FastAPI(title="TITAN AI 4.0")
SCAN, LOCK = {}, threading.Lock()


def now():
    return dt.datetime.now().isoformat(timespec="seconds")


def clean(o):
    if isinstance(o, dict):
        return {str(k): clean(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [clean(v) for v in o]
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if hasattr(o, "item"):
        return clean(o.item())
    return o


def conn():
    c = sqlite3.connect(DB)
    c.execute("create table if not exists scans(market text primary key, ts text, payload text)")
    return c


def source(market):
    if market == "US":
        return data.us_universe, data.us_history, lambda m: data.us_history("spy")
    if market in ("KOSPI", "KOSDAQ"):
        return data.kr_universe, data.kr_history, data.kr_bench
    raise HTTPException(404, "지원하지 않는 시장")


def scan(market):
    with LOCK:
        if SCAN.get(market, {}).get("running"):
            return
        SCAN.setdefault(market, {}).update(running=True, started=now())
    try:
        uni, hist, bench_fn = source(market)
        codes, names = uni(market, N)
        bench = bench_fn(market)
        errs = []

        def work(code):
            try:
                return engine.analyze(code, names.get(code, code), engine.indicators(hist(code)), bench)
            except Exception as e:
                errs.append(f"{code}: {type(e).__name__}: {e}")
                return None
        with ThreadPoolExecutor(4) as ex:
            rows = [r for r in ex.map(work, codes) if r]
        if not rows:
            raise RuntimeError(f"분석 가능한 종목 0개 (오류 예: {errs[:3]})")
        rows.sort(key=lambda r: -r["score"])
        payload = dict(asof=max(r["date"] for r in rows), universe=len(codes), analyzed=len(rows),
                       failed=len(errs), rows=rows[:10])
        c = conn()
        c.execute("replace into scans values(?,?,?)", (market, now(), json.dumps(clean(payload))))
        c.commit()
        c.close()
        SCAN[market].update(running=False, last_ok=now(), failed=len(errs), last_error=None)
    except Exception as e:
        SCAN[market].update(running=False, last_error=f"{type(e).__name__}: {e}")


@app.get("/api/status")
def status():
    return dict(scan=SCAN, sources=data.STATUS, now=now(), note="모든 시세는 일봉 종가 기준 지연 데이터이며 실시간이 아닙니다.")


@app.post("/api/scan/{market}")
def start(market: str):
    source(market)
    threading.Thread(target=scan, args=(market,), daemon=True).start()
    return {"started": True}


@app.get("/api/top10/{market}")
def top10(market: str):
    source(market)
    c = conn()
    r = c.execute("select ts,payload from scans where market=?", (market,)).fetchone()
    c.close()
    if not r:
        raise HTTPException(404, "아직 스캔 결과가 없습니다. '스캔 시작'을 누르세요.")
    return dict(scanned_at=r[0], **json.loads(r[1]))


@app.get("/api/stock/{market}/{code}")
def stock(market: str, code: str, equity: float = 1e7, risk: float = 0.01):
    uni, hist, bench_fn = source(market)
    try:
        d = engine.indicators(hist(code))
        a = engine.analyze(code, code, d, bench_fn(market), equity, risk)
        bt = engine.backtest(d, market)
    except Exception as e:
        raise HTTPException(502, f"{type(e).__name__}: {e}")
    t = d.dropna(subset=["sma60"]).tail(120)
    candles = [[i.strftime("%Y-%m-%d"), *[float(x) for x in (r.open, r.high, r.low, r.close, r.sma20, r.sma60)]]
               for i, r in t.iterrows()]
    return clean(dict(analysis=a, candles=candles, backtest=bt))


def loop():
    while True:
        for m in ("KOSPI", "KOSDAQ", "US"):
            scan(m)
        time.sleep(HOURS * 3600)


@app.on_event("startup")
def boot():
    threading.Thread(target=loop, daemon=True).start()


BASE = os.path.dirname(os.path.abspath(__file__))
FILES = {"/": ("index.html", "text/html"), "/manifest.webmanifest": ("manifest.webmanifest", "application/manifest+json"),
         "/sw.js": ("sw.js", "text/javascript"), "/icon.png": ("icon.png", "image/png")}
for url, (fn, mt) in FILES.items():
    app.add_api_route(url, (lambda fn=fn, mt=mt: FileResponse(os.path.join(BASE, fn), media_type=mt)),
                      methods=["GET"], include_in_schema=False)
