
"""지연 일봉 데이터 수집기. 실시간 시세나 매매 기능을 제공하지 않는다."""
import datetime as dt
import io
import pandas as pd
import requests

STATUS = {}
UA = {"User-Agent": "Mozilla/5.0 (compatible; TITAN-AI/4.1)"}


class DataError(Exception):
    pass


def _ok(src):
    STATUS.setdefault(src, {}).update(
        last_ok=dt.datetime.now().isoformat(timespec="seconds"),
        last_error=None
    )


def _err(src, exc):
    STATUS.setdefault(src, {})["last_error"] = (
        f"{type(exc).__name__}: {exc}"
    )


def _dates(days):
    end = dt.date.today()
    return (
        (end - dt.timedelta(days=days)).strftime("%Y-%m-%d"),
        end.strftime("%Y-%m-%d")
    )


def _standardize(df):
    if df is None or df.empty:
        raise DataError("시세 데이터가 비어 있습니다.")

    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)

    aliases = {
        "Open": "open", "High": "high",
        "Low": "low", "Close": "close",
        "Volume": "volume", "Adj Close": "close",
        "시가": "open", "고가": "high",
        "저가": "low", "종가": "close",
        "거래량": "volume"
    }

    df = df.rename(columns=aliases)
    df.columns = [str(c).lower() for c in df.columns]
    df = df.loc[:, ~df.columns.duplicated(keep="first")]

    required = ["open", "high", "low", "close", "volume"]
    missing = [c for c in required if c not in df.columns]

    if missing:
        raise DataError(
            f"필수 시세 열 누락: {missing}; "
            f"수신 열: {list(df.columns)}"
        )

    df = df[required].copy()
    df.index = pd.to_datetime(df.index)

    for col in required:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(
        subset=["open", "high", "low", "close", "volume"]
    )

    return df[df.volume > 0].sort_index()


def kr_universe(market, top_n):
    try:
        import FinanceDataReader as fdr

        listing = fdr.StockListing("KRX")

        if listing is None or listing.empty:
            raise DataError("KRX 종목 목록이 비어 있습니다.")

        market_col = (
            "Market" if "Market" in listing.columns else "MarketId"
        )
        symbol_col = (
            "Code" if "Code" in listing.columns else "Symbol"
        )

        if market_col not in listing.columns or symbol_col not in listing.columns:
            raise DataError(
                f"KRX 목록 열을 확인할 수 없습니다: {list(listing.columns)}"
            )

        listing = listing[
            listing[market_col].astype(str).str.upper().str.contains(
                market, na=False
            )
        ].copy()

        listing = listing.dropna(subset=[symbol_col])
        listing[symbol_col] = (
            listing[symbol_col].astype(str).str.zfill(6)
        )

        if "Marcap" in listing.columns:
            listing = listing.sort_values("Marcap", ascending=False)

        codes = listing[symbol_col].head(top_n).tolist()
        names = dict(
            zip(listing[symbol_col], listing["Name"].astype(str))
        )

        if not codes:
            raise DataError(f"{market} 종목을 찾지 못했습니다.")

        _ok("krx")
        return codes, names

    except Exception as exc:
        _err("krx", exc)
        raise


def kr_history(code, days=900):
    try:
        import FinanceDataReader as fdr

        start, end = _dates(days)
        df = _standardize(
            fdr.DataReader(str(code).zfill(6), start, end)
        )

        _ok("krx")
        return df

    except Exception as exc:
        _err("krx", exc)
        raise


def kr_bench(market):
    try:
        import FinanceDataReader as fdr

        start, end = _dates(900)
        symbol = "KS11" if market == "KOSPI" else "KQ11"

        df = fdr.DataReader(symbol, start, end)

        if df is None or df.empty or "Close" not in df.columns:
            raise DataError(f"{market} 지수 데이터를 받지 못했습니다.")

        out = df.rename(columns={"Close": "close", "종가": "close"})
        out.index = pd.to_datetime(out.index)

        return out[["close"]].dropna()

    except Exception as exc:
        _err("krx_index", exc)
        raise


def us_universe(market, top_n):
    try:
        url = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"

        response = requests.get(url, headers=UA, timeout=20)
        response.raise_for_status()

        table = pd.read_html(io.StringIO(response.text))[0]
        symbols = table["Symbol"].astype(str).str.replace(
            ".", "-", regex=False
        )

        names = dict(zip(symbols, table["Security"].astype(str)))

        _ok("wikipedia")
        return symbols.head(top_n).tolist(), names

    except Exception as exc:
        _err("wikipedia", exc)
        raise


def us_history(sym, days=900):
    start, end = _dates(days)
    errors = []

    try:
        import yfinance as yf

        ticker = yf.Ticker(sym)
        raw = ticker.history(
            start=start,
            end=end,
            auto_adjust=False,
            actions=False
        )

        df = _standardize(raw)
        _ok("yfinance")
        return df

    except Exception as exc:
        errors.append(
            f"yfinance: {type(exc).__name__}: {exc}"
        )
        _err("yfinance", exc)

    try:
        url = (
            f"https://stooq.com/q/d/l/"
            f"?s={sym.lower()}.us&i=d"
        )

        response = requests.get(url, headers=UA, timeout=12)
        response.raise_for_status()

        if not response.text.startswith("Date,"):
            raise DataError(
                f"Stooq CSV 응답이 아닙니다: {response.text[:80]!r}"
            )

        raw = pd.read_csv(
            io.StringIO(response.text),
            parse_dates=["Date"],
            index_col="Date"
        )

        df = _standardize(raw).tail(int(days * 0.8))
        _ok("stooq")
        return df

    except Exception as exc:
        _err("stooq", exc)
        raise DataError(
            "; ".join(
                errors + [
                    f"stooq: {type(exc).__name__}: {exc}"
                ]
            )
        )
