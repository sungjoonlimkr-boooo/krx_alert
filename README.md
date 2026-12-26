# KRX Pulse — 한국 증시 스냅샷 모니터링 & 트레이딩 시그널 터미널

상시 백엔드 서버나 유료 DB 없이 **GitHub Actions 배치(Python 3.12)** 가 평일 정해진 시각(**KST 10:00 / 12:00 / 14:00 / 16:00**)에 KOSPI·KOSDAQ 데이터를 수집·분석해 정적 JSON으로 커밋하면, **Vercel** 또는 **GitHub Pages**에 호스팅된 **React + TypeScript + TradingView Lightweight Charts PWA**가 즉시 렌더링하는 **서버비 0원 완전 자동화 Jamstack** 웹앱입니다.

---

## 핵심 아키텍처 & 기능

1. **2단계 스캐닝 파이프라인 (실행 시간 ~65초):**
   - **1단계 (유니버스 압축):** 거래대금 상위 · 거래량 급증 · 외인/기관 순매수 상위 · 주도 섹터 구성종목에서 ETF/ETN/스팩을 제외해 **핵심 후보 150~180종목**으로 압축
   - **2단계 (정밀 스캔):** 압축된 후보군에 대해서만 최근 250거래일 일봉 OHLCV · 20거래일 투자자별 누적 수급 · 최신 공시/뉴스를 병렬 수집
2. **회차별 차등 실행 & 변화량(Delta) 추적:**
   - **장중 (`10:00`, `12:00`, `14:00`):** 지수·브레스·환율·잠정 수급, 섹터 자금 유입, 당일 공시·내러티브, **장중 돌파(Breakout) 1차 스캔**
   - **장마감 (`16:00`):** 전 항목 + 확정 수급 갱신 + 완성 일봉 기준 **VCP · 돌파 · 바닥 형성 전체 패턴 정밀 스캔** + 익일 관심종목(Confluence) 최종 리포트
   - **직전 회차 대비 Delta:** `NEW` 신규 진입, 순위 변동(`▲3`, `▼2`), 연속 출현(`지속 유입 3연속`) 자동 태깅
3. **인앱 슬라이드오버 종목 상세 드로어:**
   - 어느 탭에서든 종목 클릭 시 새 탭 이동 없이 **TradingView Lightweight Charts 캔들차트**(이평선 20/50/150/200 토글, 거래량, 피벗/지지 수평선) + **20거래일 주가 vs 외인·기관 누적 순매수 듀얼축 차트** + 정량 지표 및 원문 공시/뉴스 표시

---

## 로컬 실행 방법

### 1) 데이터 수집 & 스냅샷 생성 (`pipeline/`)
```bash
cd pipeline
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 단위 & 실데이터 통합 테스트 실행
pytest -v

# 원하는 회차 스냅샷 즉시 생성 (auto | 1000 | 1200 | 1400 | 1600)
python -m src.builder --slot 1600

# (휴장일/주말에 테스트 목적으로 강제 생성할 경우)
python -m src.builder --slot 1600 --force
```
생성 결과물은 `web/public/data/YYYY-MM-DD/{slot}.json`, `web/public/data/latest.json`, `web/public/data/manifest.json`(최근 20거래일 자동 유지·초과분 자동 정리)에 저장됩니다.

### 2) 웹앱 프론트엔드 실행 (`web/`)
```bash
cd web
npm install
npm run dev      # 개발 서버 실행 (http://localhost:5173)
npm run build    # 프로덕션 정적 빌드 (web/dist)
```

---

## 실행 시각 미세 조정 방법 (예: `10:05`, `14:35`)

1. **`.github/workflows/snapshot.yml`** 의 `on.schedule` Cron 분(minute) 값을 수정합니다 (UTC = KST - 9시간):
   ```yaml
   on:
     schedule:
       - cron: "5 1,3 * * 1-5"    # KST 10:05, 12:05
       - cron: "35 5 * * 1-5"     # KST 14:35
       - cron: "10 7 * * 1-5"     # KST 16:10
   ```
2. **`pipeline/src/config.py`** 의 `SLOT_DEFINITIONS` 내 `target_hm` 튜플을 동일한 KST 시각으로 맞추면 `--slot auto` 실행 시 가장 가까운 회차 코드(`1000`~`1600`)로 정확히 매핑됩니다.

---

## 선택적 API 시크릿 설정 (없어도 100% 정상 동작)

GitHub 저장소의 **Settings → Secrets and variables → Actions → New repository secret** 에 필요 시 등록합니다:
- `DART_API_KEY`: 금융감독원 OpenDART 공시 API 키 (미설정 또는 장애 시 네이버 증권 종목 공시로 자동 폴백)
- `GEMINI_API_KEY`: Google Gemini API 키 (설정 시 `16:00` 장마감 회차 상위 Confluence 10종목에 AI 3줄 브리핑 자동 추가)

---

## 서버비 0원 무료 배포 가이드

먼저 본 프로젝트를 본인의 GitHub 저장소(`main` 브랜치)에 푸시한 뒤, 아래 **옵션 A(Vercel)** 또는 **옵션 B(GitHub Pages)** 중 원하는 방식을 선택하세요.

### 옵션 A: Vercel 배포 (추천 · 글로벌 CDN 즉시 반영)
1. [Vercel Dashboard](https://vercel.com/new) 접속 후 GitHub 저장소를 **Import** 합니다.
2. 루트에 포함된 `vercel.json`이 빌드 명령(`cd web && npm run build`)과 출력 폴더(`web/dist`), 그리고 `latest.json`/`manifest.json` 즉시 갱신 캐시 헤더를 **자동 인식**하므로 별도 수정 없이 **Deploy** 버튼을 누릅니다.
3. 이후 평일 10/12/14/16시(KST)에 GitHub Actions가 새 스냅샷 JSON을 커밋할 때마다 Vercel이 자동으로 최신 데이터를 배포합니다.

### 옵션 B: GitHub Pages 배포 (100% GitHub 단일 플랫폼)
1. GitHub 저장소 상단 **Settings → Pages** 메뉴로 이동합니다.
2. **Build and deployment → Source** 항목을 **`GitHub Actions`** 로 변경합니다.
3. 포함된 `.github/workflows/deploy-pages.yml` 워크플로우가 `push` 및 `workflow_run`(`KRX Pulse Snapshot Batch` 완료 직후 자동 연쇄 실행)에 의해 정적 사이트를 빌드하여 `https://sungjoonlimkr-boooo.github.io/krx_alert/` 주소로 무료 배포합니다.

### GitHub Actions 권한 확인 (최초 1회)
- **Settings → Actions → General → Workflow permissions** 에서 **`Read and write permissions`** 가 선택되어 있는지 확인하세요 (`snapshot.yml`이 생성된 JSON을 저장소에 커밋하기 위해 필요합니다).
- 설정 직후 **Actions → KRX Pulse Snapshot Batch → Run workflow** 버튼으로 수동 1회 실행을 테스트할 수 있습니다.
