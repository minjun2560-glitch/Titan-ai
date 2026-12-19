# TITAN AI 5.0 개발 기준선

## 상태

- 기준 저장소: `minjun2560-glitch/Titan-ai`
- 개발 브랜치: `titan-ai-5.0`
- 기준 커밋: `d5a3c5bfbb83d6ac6e6a5eafc3e2956ef866d1cf` (`Refactor service worker for caching strategy`)
- 이 문서는 4.1 기준 코드 읽기 결과와 5.0 개발 경계를 기록한다.
- 현재 Render 서비스는 Free 플랜이고 Disk 페이지에서 Free compute의 디스크 미지원 안내를 확인했다. 실행 중 DB 파일의 실제 절대 경로, `TITAN_DB` override 유무, DB 백업본은 확인하지 못했다.
- 제품 결정에 따라 기존 4.1 `scans` DB는 재생성 가능한 캐시로 취급하고, 복사·이관·수정·삭제하지 않는다. 5.0은 `TITAN_DB_V5`의 별도 경로와 새 스키마를 사용한다.
- 이 단계는 테스트 기반과 DB 스키마만 추가했다. 기존 서비스 앱 시작 흐름에서 5.0 DB를 생성하거나 연결하지 않는다.

## 저장소 구성

현재 `main` 및 개발 브랜치의 추적 파일은 다음과 같다.

| 경로 | 역할 |
|---|---|
| `phone/server.py` | FastAPI 앱, 분석 스캔 실행, 결과 저장·조회, 정적 파일 제공 |
| `phone/engine.py` | 지표 계산, 점수, 손절·목표·손익비 산출, 시나리오 및 백테스트 |
| `phone/data.py` | KOSPI/KOSDAQ/US 종목 목록과 OHLCV 일봉 데이터 수집 |
| `phone/index.html` | 모바일 우선 단일 페이지 UI, 인라인 CSS/JavaScript |
| `phone/requirements.txt` | Python 런타임 의존성 |
| `phone/render.yaml` | Render Web Service 설정 |
| `phone/manifest.webmanifest`, `phone/sw.js`, `phone/icon.png` | PWA 설치 메타데이터, 서비스 워커, 아이콘 |
| `titan-ai-phone.zip` | 저장소 루트의 앱 ZIP 아카이브 |

기준 브랜치에는 `tests/`, `README.md`, 별도 인증·DB·라우터 모듈이 보이지 않는다. `server.py`의 FastAPI 제목은 `TITAN AI 4.0`, 화면 제목과 manifest는 4.1로 표시되어 버전 문자열이 일치하지 않는다.

## 기존 API 계약

| 메서드와 경로 | 동작 및 응답 |
|---|---|
| `GET /api/status` | 메모리의 시장별 `scan` 상태, `data.STATUS` 공급원 상태, 현재 시각, 일봉 지연 데이터 안내 |
| `POST /api/scan/{market}` | KOSPI/KOSDAQ/US 입력을 검증하고 백그라운드 스레드로 스캔 시작; `{"started": true}` |
| `GET /api/top10/{market}` | SQLite `scans`에서 시장별 최근 저장 결과 반환; 없으면 404 |
| `GET /api/stock/{market}/{code}?equity=...&risk=...` | 분석, 캔들, 기존 백테스트 반환 |
| `GET /` 및 PWA 정적 경로 | `index.html`, manifest, service worker, icon 제공 |

5.0에서는 위 경로와 필드 의미를 그대로 두고 신규 기능을 `/api/v5/`로 분리한다. 특히 `GET /api/stock/...`의 분석·캔들·백테스트 응답 구조를 회귀 기준으로 보존한다.

## 분석 엔진 기준

`engine.indicators`는 SMA 5/20/60/120, EMA12/26, MACD 히스토그램, RSI, Bollinger 위치, ATR, ADX, OBV, VWAP20, 거래량 비율, 거래대금 근사치와 20일 고점을 계산한다. `analyze`는 추세·거래량·거래대금·모멘텀·기술·수급·변동성·돌파·상대강도·손익비 점수를 결합하며, 없는 factor는 가중치 합산에서 제외한다. 결과에는 위험등급, 검토 구간, 손절, 목표, 손익비, 시나리오 설명과 과거 수익률 분포가 포함된다.

`backtest`는 종가 조건으로 신호를 만들고 다음 거래일 시가 체결을 가정하며 수수료·매도세 설정을 적용한다. 실제 주문은 없다. 기존 결과를 바꾸지 않도록 5.0 UI는 기존 계산을 호출하고, 새 기능은 이 엔진에 수급 데이터가 실제로 제공되는지 확인한 후 연결한다.

## 데이터 출처와 범위

| 데이터 | 현재 코드상 경로 | 한계·표시 원칙 |
|---|---|---|
| KOSPI/KOSDAQ universe | `FinanceDataReader.StockListing("KRX")`, 시장 문자열 필터, 가능하면 `Marcap` 내림차순 상위 N | 요청 시점에 받은 목록만 의미한다. 공급 라이브러리의 실제 상위 원천·갱신 지연은 이 코드만으로 확정하지 않는다. |
| KOSPI/KOSDAQ OHLCV | `FinanceDataReader.DataReader(code, start, end)`, 최대 약 900일 | `data.STATUS`에는 `krx` 라벨이 기록되나 실제 배포 수신 품질과 지연은 별도 계측 필요 |
| 국내 benchmark | `KS11` 또는 `KQ11` 종가 | `kr_index` 상태로 기록 |
| 미국 universe | Wikipedia S&P 500 구성 목록 HTML 표 | 미국 전체 종목 universe가 아니라 S&P 500 목록이다. HTML 표 구조 변경에 취약하다. |
| 미국 OHLCV | `yfinance.Ticker(...).history`; 실패 시 Stooq 일봉 CSV fallback | 공급원별 권리·지연·커버리지를 별도 검증해야 하며 실시간 데이터로 표시하지 않는다. |
| 투자자 수급 | 현재 `data.py`는 OHLCV만 표준화하고 외국인/기관 열을 만들지 않음 | `engine.analyze`는 `foreign` 및 `inst`가 있을 때만 flow factor를 계산한다. 현 수집 경로만으로 실측 수급 화면을 구현할 수 없다. |

테마, 펀드 실자금 유입, 종목별 국내 투자자 흐름, 미국 투자자별 일일 매매 데이터는 현재 코드에서 확인되지 않았다. 5.0은 검증된 공급원·권리·시점이 정해지기 전까지 해당 값을 만들어내거나 실측인 것처럼 표시하지 않는다. 종목별 거래대금/수급 합산과 ETF·펀드 자금 흐름은 별도 지표로 정의한다.

## DB 및 배포 기준

`server.py`는 `DB = os.getenv("TITAN_DB", "titan.db")`를 사용한다. `conn()`은 SQLite 연결을 만들 때 아래 테이블을 생성한다.

```sql
scans(market TEXT PRIMARY KEY, ts TEXT, payload TEXT)
```

`scan`은 시장별 TOP 10 payload JSON을 replace 방식으로 저장한다. 실제 파일 절대 경로와 `TITAN_DB` override는 확인되지 않았다.

`phone/db.py`는 이 기존 연결과 독립적으로 작동한다. 명시 호출 `initialize_db()`만 새 DB를 만들며, 기본 파일명은 `titan-ai-5.0.sqlite3`, 배포 경로 override는 `TITAN_DB_V5`다. `TITAN_DB_V5`가 `TITAN_DB`와 같은 실제 경로를 가리키면 오류를 낸다. 모듈은 `server.py`에서 import되지 않으며 기존 `scans` 데이터를 읽거나 복사하지 않는다.

5.0 schema version 1 테이블:

| 테이블 | 역할 및 제약 |
|---|---|
| `schema_migrations` | 적용 schema 버전과 시각; `PRAGMA user_version` 병행 |
| `users` | ID, case-insensitive unique email, `password_hash`만 보관(평문 비밀번호 열 없음), 활성 상태 |
| `entitlements` | 계정별 FREE/PRO, 상태, 출처; 사용자 생성 시 FREE 기본 권한을 DB trigger로 생성 |
| `watchlists`, `watchlist_items` | 사용자 소유 그룹과 KOSPI/KOSDAQ/US 종목; 중복 제한, FK cascade |
| `saved_searches` | 사용자별 버전 지정 필터 JSON과 이름 |
| `alerts` | 사용자별 버전 지정 규칙 JSON 및 활성 상태; 발송 기능 없음 |

스키마는 사용자 인증·소유권 API, 결제, 광고, 알림 발송을 구현하지 않는다. 애플리케이션 계층이 추가될 때 각 요청의 소유자 확인 및 JSON 조건 검증을 해야 한다. PostgreSQL adapter/마이그레이션은 현재 범위에 없다.

`phone/render.yaml`은 `rootDir: phone`, Python 3.11.9, `UNIVERSE_TOP_N=100`, Free plan을 선언한다. Render 서비스 화면에서도 Free 플랜과 디스크 비지원 메시지를 확인했다. Free 파일시스템의 데이터는 영속 저장소가 아니며 Shell/SSH가 제공되지 않는 서비스 상태이므로 지금 상태에서는 실행 중 DB 파일을 안전하게 읽어 백업할 수 없다. 운영 설정을 업그레이드하거나 배포하지 않는다.

## 5.0 모듈 경계 제안

- `phone/server.py`: 기존 API를 그대로 두고 신규 router만 연결하는 얇은 앱 구성 파일로 점진 전환
- 신규 `phone/api/v5/`: scanner, watchlists, flows, themes, alerts, reports, entitlements 라우터
- 신규 `phone/services/`: 검색 조합·데이터 집계·캐시·권한 로직
- 신규 `phone/repositories/`: 사용자 데이터와 스캔 결과 저장소. SQLite/PostgreSQL 차이를 숨김
- 신규 `phone/auth/`: 비밀번호 해시, 로그인 세션, 사용자 인증 의존성
- 프런트엔드: 기존 모바일 UI와 기존 API fetch 동작을 보존하고, 신규 `/api/v5/` 화면은 점진적으로 추가
- 공통 데이터 메타: `source`, `as_of`, `retrieved_at`, `delay_status`, `coverage`, `market`

권한은 서버에서 확인한다. 각 사용자 소유의 관심종목·저장 검색·알림은 요청 사용자 ID로 필터링한다. 외부 결제·광고·자동주문은 범위에서 제외한다.

## 테스트 기반 및 실행

`phone/tests/`에는 현재 20개 테스트가 있으며 `phone/requirements-dev.txt`는 개발 테스트 의존성을 정의한다. 실행법과 테스트 격리 설명은 `phone/tests/README.md`를 참조한다. `.github/workflows/titan-ai-5.0-tests.yml`은 개발 브랜치 push마다 Python 3.11에서 실행한다.

- 엔진: 이동평균·거래량 지표, 기존 분석 결과 구조, 비용·다음 거래일 체결을 포함한 백테스트 계산
- HTTP integration: HTTPX ASGI transport를 통해 status 200, GET scan 405 및 POST scan 200, 저장/미저장 TOP10 200/404, 종목 상세 200 구조와 잘못된 시장 404를 확인한다. ASGI lifespan을 실행하지 않아 운영 스캐너는 시작되지 않는다.
- 데이터: 국내 공급자 오류·빈 데이터, yfinance 실패 후 Stooq fallback, 잘못된 fallback payload
- DB: 새 DB의 테이블/제약, 기본 FREE entitlement, 초기화 멱등성, 구 legacy 경로 충돌 거부, user cascade

기준선 단계의 로컬 결과는 **18 passed, 2 warnings** (Python 3.15.3, pytest 9.2.0)였다. 현재 단계에서 API 테스트를 HTTPX ASGI 통합으로 변경하고 DB 미래 스키마 거부 테스트를 추가했다. 실제 ASGI 요청을 Python 3.11 GitHub Actions에서 확인한다. 로컬 Python 3.15 Windows Proactor 이벤트 루프는 socketpair 생성에서 멈춰 새 HTTP integration suite의 로컬 재실행은 완료되지 않았다.

경고 2개는 기존 `server.py`의 FastAPI `@app.on_event("startup")` deprecation 경고다. 이 단계에서 서버 생명주기 코드는 변경하지 않았다.

기존 UI, API 구현, 인증, 사용자 소유권 적용, FREE/PRO API gate, PostgreSQL adapter, 알림 발송, 수급·테마 공급자, 전체 end-to-end HTTP 및 모바일 브라우저 테스트는 이번 기반 작업 범위에 포함되지 않는다.

