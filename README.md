# KRX Pulse (`krx_alert`) — 한국 증시 스냅샷 모니터링 & 트레이딩 시그널 터미널

상시 백엔드 서버나 유료 DB 없이 **GitHub Actions 배치(Python 3.12)** 가 평일 정해진 시각(**KST 10:00 / 12:00 / 14:00 / 16:00**)에 KOSPI·KOSDAQ 데이터를 수집·분석해 정적 JSON으로 커밋하면, **Vercel** 또는 **GitHub Pages**에 호스팅된 **React + TypeScript + TradingView Lightweight Charts PWA**가 즉시 렌더링하는 **서버비 0원 완전 자동화 Jamstack** 웹앱입니다.

---

## 핵심 아키텍처 & 기능

1. **고정밀 동적 주도 테마 & 급등 재료(`driver_tag`) 분류 엔진:**
   - **전 종목 테마 마스터 사전 캐싱 (`data/meta/theme_dictionary.json`):** 네이버 증권 전체 79개 업종 · 264개 테마 · 4,400+ 종목 매핑을 주 1회(일요일 밤 `refresh-theme-dict.yml` 또는 7일 경과 시) 자동 갱신하여 매 회차 크롤링 부하를 제거했습니다.
   - **동적 `primary_theme` 역산 (`analyzers/theme_classifier.py`):** 가나다순/첫 번째 테마 오분류를 폐기하고, 광범위·잡테마(`코스피200`, `배당`, `지주사`, `아이폰`, 80종목 초과 테마 등)에 `0.2x` 감점을 적용한 뒤 당일 `theme_heat_score`(평균 등락률·상승 비율·총 거래대금·직전 구간 대비 순증 거래대금·상위 3주도주 등락률)가 가장 높은 테마를 배정합니다.
   - **모호 업종 실전 재료(`driver_tag`) 자동 추출:** `창업투자`·`지주사`·`기타금융` 등 본업 외 재료로 급등(+4% 이상 또는 RVOL 2.0x 이상)하는 종목의 당일 특징주 뉴스·공시를 스캔해 실제 급등 재료 태그와 근거 헤드라인(`driver_evidence`) 툴팁을 전면 노출합니다.
   - **무코드 수동 오버라이드 (`config/custom_themes.json`):** `ticker_overrides` -> `driver_tag` -> 동적 `primary_theme` -> `official_sector` 우선순위로 코드 수정 없이 즉시 분류를 보정할 수 있습니다.
2. **거래량·거래대금 가속도 및 RVOL 시각화:**
   - **테마별 자금 흐름 맵 (`ThemeMoneyFlowMap`):** 상단 접기/펼치기 패널에서 **자금 유입 트리맵(Squarified Treemap, 누적/구간순증 면적 토글)** 과 **구간 급증 TOP 10 수평 바 차트**를 전환하고, 클릭 시 하단 전 탭 종목을 해당 테마로 즉시 필터링합니다.
   - **인라인 마이크로 차트:** 메인 카드·테이블 내 **장중 4구간 거래대금 가속 스파크바(`IntradayValueSparkbar`)** 와 **20일 평균 대비 상대 거래강도 게이지(`RvolGaugeBar`, 1.0x 기준선 · 2.0x/5.0x 강조)** 를 통합했습니다.
   - **인앱 슬라이드오버 상세 드로어 (`StockDetailDrawer`):** TradingView Lightweight Charts 일봉·이평선·피벗 차트에 더해 **테마 귀속 투명성 패널**, **장중 4구간 순증 거래대금 vs 등락률 콤보 차트**, **20거래일 거래대금/거래량 히스토그램 + 20일 평균선**, **20일 주가 vs 외인·기관 누적 수급 차트**를 제공합니다.

---

## 로컬 실행 방법

### 1) 테마 마스터 사전 & 스냅샷 생성 (`pipeline/`)
```bash
cd pipeline
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# (최초 1회 또는 강제 갱신 시) 네이버 전체 업종/테마 마스터 사전 생성
python ../scrapers/build_theme_dict.py --force

# 단위 & 실데이터 통합 테스트 실행 (21개 테스트)
pytest -v

# 원하는 회차 스냅샷 즉시 생성 (auto | 1000 | 1200 | 1400 | 1600)
python -m src.builder --slot 1600

# (휴장일/주말에 테스트 목적으로 강제 생성할 경우)
python -m src.builder --slot 1600 --force
```

### 2) 웹앱 프론트엔드 실행 (`web/`)
```bash
cd web
npm install
npm run dev      # 개발 서버 실행 (http://localhost:5173)
npm run build    # 프로덕션 정적 빌드 (web/dist)
```

---

## 실행 시각 미세 조정 & 사용자 테마 커스터마이징

- **배치 시각 미세 조정:** `.github/workflows/snapshot.yml` 상단 주석 예시대로 `cron` 분(minute)과 `pipeline/src/config.py`의 `SLOT_DEFINITIONS` `target_hm`만 맞추면 됩니다.
- **테마·드라이버 사전 편집:** 루트의 `config/custom_themes.json`에서 `ticker_overrides`(종목별 고정 테마), `noise_themes`(잡테마 감점 목록), `driver_keywords`(특징주 키워드 정규식 → 재료 태그)를 수정하면 다음 스냅샷부터 즉시 반영됩니다.

---

## 무료 자동 배포 (GitHub Pages & Vercel)

- **GitHub Pages (현재 활성화됨):** `.github/workflows/deploy-pages.yml`이 코드 푸시 및 정기 스냅샷 배치(`workflow_run`) 직후 `https://sungjoonlimkr-boooo.github.io/krx_alert/`로 자동 배포합니다.
- **Vercel:** 루트의 `vercel.json`을 통해 저장소 Import 한 번으로 즉시 배포할 수 있습니다.
