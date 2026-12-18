"""자동 데이터 수집. 모두 일봉 종가 기준 지연 데이터이며 실시간이 아니다.
KR: pykrx(KRX 공개 통계) / US: Stooq 일봉 CSV + 위키피디아 S&P500 구성종목."""
import io, datetime as dt
import pandas as pd, requests

UA = {"User-Agent": "Mozilla/5.0 (TitanAI/4.0)"}
STATUS = {}  # 소스별 마지막 정상 수신 시각 / 마지막 오류


class DataError(Exception):
    pass


def _ok(src):
    STATUS.setdefault(src, {})["last_ok"] = dt.datetime.now().isoformat(timespec="seconds")


def _err(src, e):
    STATUS.setdefault(src, {})["last_error"] = f"{type(e).__name__}: {e}"


def _f(d):
    return d.strftime("%Y%m%d")


def kr_universe(market, top_n):
    try:
        from pykrx import stock
        for back in range(8):
            d = dt.date.today() - dt.timedelta(days=back)
            df = stock.get_market_ohlcv(_f(d), market=market)
            if df is not None and len(df) and df["거래대금"].sum() > 0:
                codes = list(df.sort_values("거래대금", ascending=False).head(top_n).index)
                _ok("krx")
                return codes, {c: stock.get_market_ticker_name(c) for c in codes}
        raise DataError("최근 8일 내 KRX 거래일 데이터 없음")
    except Exception as e:
        _err("krx", e)
        raise


def kr_history(code, days=900):
    try:
        from pykrx import stock
        e = dt.date.today()
        s = e - dt.timedelta(days=days)
        df = stock.get_market_ohlcv(_f(s), _f(e), code)
        if df is None or df.empty:
            raise DataError(f"{code}: 시세 없음")
        df = df.rename(columns={"시가": "open", "고가": "high", "저가": "low", "종가": "close", "거래량": "volume"})
        df = df[["open", "high", "low", "close", "volume"]]
        df.index = pd.to_datetime(df.index)
        try:  # 외국인/기관 순매수 거래대금. 실패하면 수급 지표는 점수에서 제외된다.
            fl = stock.get_market_trading_value_by_date(_f(s), _f(e), code)
            fl.index = pd.to_datetime(fl.index)
            df["foreign"], df["inst"] = fl["외국인합계"], fl["기관합계"]
        except Exception as ex:
            _err("krx_flow", ex)
        _ok("krx")
        return df[df.volume > 0]
    except Exception as e:
        _err("krx", e)
        raise


def kr_bench(market):
    from pykrx import stock
    e = dt.date.today()
    s = e - dt.timedelta(days=900)
    df = stock.get_index_ohlcv(_f(s), _f(e), "1001" if market == "KOSPI" else "2001")
    df = df.rename(columns={"종가": "close"})
    df.index = pd.to_datetime(df.index)
    return df


def us_universe(market, top_n):
    try:
        html = requests.get("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", headers=UA, timeout=20).text
        t = pd.read_html(io.StringIO(html))[0]
        sym = t["Symbol"].str.replace(".", "-", regex=False)
        _ok("wikipedia")
        return list(sym)[:top_n], dict(zip(sym, t["Security"]))
    except Exception as e:
        _err("wikipedia", e)
        raise


def us_history(sym, days=900):
    try:
        r = requests.get(f"https://stooq.com/q/d/l/?s={sym.lower()}.us&i=d", headers=UA, timeout=20)
        r.raise_for_status()
        if not r.text.startswith("Date"):
            raise DataError(f"{sym}: Stooq가 CSV 대신 다른 응답을 반환 ({r.text[:60]!r})")
        df = pd.read_csv(io.StringIO(r.text), parse_dates=["Date"], index_col="Date")
        df.columns = [c.lower() for c in df.columns]
        _ok("stooq")
        return df[df.volume > 0].tail(int(days * 0.7))
    except Exception as e:
        _err("stooq", e)
        raise
