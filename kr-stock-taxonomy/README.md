# kr-stock-taxonomy

한국 증시(KOSPI · KOSDAQ) 상장 보통주 **전 종목 100% 커버리지**를 유지하며 **표준 업종(WICS 10섹터 / 24산업군 + 네이버 업종 폴백) + 정규화된 다중 `#해시태그` + 국내 테마 ETF PDF 역매핑 + 비파괴 수동 오버라이드**를 관리하는 서버리스 자동화 파이프라인입니다.

## 아키텍처 (3-Layer + Normalizer + Validator)
1. **Layer 1 (`src/layer1_universe.py`):** `FinanceDataReader.StockListing('KRX')`로 KRX 전 상장 종목(~2,883개 중 보통주 100%)을 수집하고 WiseIndex WICS 10개 섹터·24개 산업군(미편입 신규상장주는 네이버 79개 업종 폴백)을 매핑합니다.
2. **Layer 2 (`src/layer2_market_themes.py`):** 네이버 금융 264개 전체 테마와 국내 주요 테마 ETF 21종의 PDF(구성종목 비중 ≥ 0.8%, `pykrx`)를 역매핑해 기관 기준 테마 시그널을 확보합니다.
3. **Layer 3 (`src/layer3_dart_llm_audit.py`):** DART 최근 7일 사업변경·대규모 수주 공시(`DART_API_KEY` 선택)와 껍데기 업종(창업투자·지주사·기타금융) 미분류 종목을 증분 감사(선택적 `GEMINI_API_KEY`)해 `data/pending_review.md`에 리포트합니다.
4. **Normalizer (`src/normalizer.py`):** `config/tag_taxonomy.yaml`의 유사어 사전·잡테마 블랙리스트로 모든 태그를 표준 `#해시태그`로 정규화한 뒤, **`config/manual_overrides.yaml`**(읽기 전용 · 절대 덮어쓰지 않음)을 최우선 병합합니다.
5. **Validator & Exporter (`src/validator.py`, `src/exporter.py`):** 직전 마스터 대비 10% 이상 급감 시 배포를 차단하고 `kr_taxonomy_master.json`, `kr_tag_index.json`, `kr_taxonomy_master.csv`(UTF-8-SIG), `pending_review.md`, `changelog.md`를 원자적으로 생성합니다.

## 로컬 실행
```bash
cd kr-stock-taxonomy
pip install -r requirements.txt
pytest -v
python -m src.main
```
