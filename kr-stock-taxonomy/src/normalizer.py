"""KRICS v2.0.0 Clean-Slate Classification Engine & Hashtag Generator.

Replaces legacy Naver raw-theme passthrough with a strict two-axis KRICS architecture:
1. Primary Taxonomy (Single Axis per Stock):
   `KRICS Sector (9) > KRICS Industry Group (24) > Sub-Category`
   Evaluated cleanly from scratch for 100% of KRX listed common stocks using:
   - Official KRX-DESC (`Industry` KSIC + `Products` description)
   - Naver 79 official industries & WICS industry groups mapped strictly to KRICS 9x24
   - Domain-specific sub-category rules (반도체 vs 반도체 소부장 vs 디스플레이,
     조선 vs 방산 vs 우주 vs 일반 기계·건설·인프라, 2차전지 vs 전력기기,
     자동차 vs 자동차 부품 vs 피지컬 AI, 화장품 vs 자유소비재, 제약 vs 바이오,
     복합기업/지주사, 미디어 vs 콘텐츠)
2. Cross-Cutting / Policy / Global Theme Tags (0~8 Multi-Tags per Stock):
   Evaluated independently against explicit qualification criteria:
   - `#지주사`
   - `#상법개정`
   - `#피지컬AI`
   - `#AI_CapEx`
   - `#데이터센터`
   - `#우주`
   - `#방산`
   - `#스페이스X`
3. Non-Destructive Manual Overrides (`config/manual_overrides.yaml`) at strict highest priority.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from src.layer1_universe import UniverseRecord
from src.layer2_market_themes import Layer2ThemeSignals
from src.layer3_dart_llm_audit import Layer3AuditOutput

logger = logging.getLogger(__name__)


# ============================================================================
# Compiled Criteria Regexes for KRICS Sub-Category & Cross-Cutting Evaluation
# ============================================================================

# 1. Semiconductor vs Semicon SoBuJang vs Display
DISPLAY_RE = re.compile(
    r"(디스플레이|OLED|LCD|AMOLED|패널|백라이트|BLU|편광필름|광학필름|유기발광|마이크로LED|터치스크린패널)",
    re.IGNORECASE,
)
SEMICON_SOBUJANG_RE = re.compile(
    r"(반도체\s*(제조용\s*)?장비|후공정|전공정|검사장비|테스트\s*(장비|소켓|핸들러)|프로브카드|"
    r"식각|증착|노광|세정|연마|CMP|포토레지스트|특수가스|전구체|실리콘\s*(링|부품|웨이퍼)|"
    r"쿼츠|세라믹|리드프레임|패키징|OSAT|외주\s*조립|반도체\s*금형|반도체\s*부품|반도체\s*소재|"
    r"반도체\s*재료|본더|본딩|다이싱|클린룸|유리기판|글라스\s*기판|PCB|기판)",
    re.IGNORECASE,
)
SEMICON_CHIP_RE = re.compile(
    r"(메모리\s*반도체|DRAM|NAND|HBM|파운드리|시스템\s*반도체|팹리스|Fabless|SoC|MCU|DDI|"
    r"반도체\s*설계|반도체\s*IP|비메모리|전력반도체|센서\s*반도체|이미지센서|통신칩|AI\s*반도체|NPU)",
    re.IGNORECASE,
)

# 2. Shipbuilding / Defense / Space / General Capital Goods
SHIPBUILDING_RE = re.compile(
    r"(선박|조선|해양플랜트|선박용\s*엔진|선박엔진|선박기자재|보냉재|LNG\s*운반선|LNG선|함정\s*건조|컨테이너선|벌크선)",
    re.IGNORECASE,
)
SPACE_PRIMARY_RE = re.compile(
    r"(인공위성|위성체|위성\s*시스템|위성\s*영상|위성통신|발사체|우주발사|우주항공|항공우주|우주선|로켓\s*엔진|저궤도\s*위성)",
    re.IGNORECASE,
)
DEFENSE_RE = re.compile(
    r"(방위산업|방산|무기체계|유도무기|미사일|전차|장갑차|자주포|화포|탄약|군수|군용|전투기|함정|레이더|전술통신|국방)",
    re.IGNORECASE,
)
GROUND_DEFENSE_PRIMARY_RE = re.compile(
    r"(전차|장갑차|자주포|유도무기|미사일|탄약|화포|특수방산|지상무기|군용차량|함정|방탄)",
    re.IGNORECASE,
)

# 3. Battery vs Power Equipment
BATTERY_PRIMARY_RE = re.compile(
    r"(이차전지|2차전지|양극재|양극활물질|음극재|음극활물질|전해액|전해질|분리막|전지\s*케이스|"
    r"리튬이온전지|전고체\s*전지|원통형\s*전지|각형\s*전지|파우치형|배터리\s*(셀|모듈|팩|장비|소재|리사이클링|재활용)|ESS\s*전지)",
    re.IGNORECASE,
)
POWER_EQUIP_RE = re.compile(
    r"(변압기|초고압|배전반|차단기|개폐기|전력기기|전력설비|전력케이블|초고압\s*케이블|전선|송배전|발전기|전동기|UPS|스마트그리드|전력변환)",
    re.IGNORECASE,
)

# 4. Mobility: Auto / Auto Parts / Physical AI / Mobility Services
PHYSICAL_AI_PRIMARY_RE = re.compile(
    r"(협동로봇|휴머노이드|산업용\s*로봇|서비스\s*로봇|물류\s*로봇|자율주행\s*로봇|보행로봇|"
    r"로봇\s*(제조|부품|솔루션|시스템|자동화)|액추에이터|정밀\s*감속기|하모닉\s*감속기|라이다|LiDAR)",
    re.IGNORECASE,
)
PHYSICAL_AI_CROSS_RE = re.compile(
    r"(로봇|휴머노이드|협동로봇|액추에이터|감속기|자율주행|라이다|LiDAR|ADAS|스마트팩토리|공장\s*자동화|무인운반|AGV|AMR)",
    re.IGNORECASE,
)
MOBILITY_SERVICE_RE = re.compile(
    r"(항공여객|항공운송|여객운송|카셰어링|차량공유|모빌리티\s*플랫폼|렌터카|택시\s*플랫폼|여객\s*철도)",
    re.IGNORECASE,
)

# 5. Energy vs Basic Chemicals vs Materials
ENERGY_RENEWABLE_RE = re.compile(
    r"(정유|석유정제|원유|LPG|도시가스|태양광|태양전지|폴리실리콘|풍력\s*발전|풍력타워|수소\s*충전|연료전지|신재생\s*에너지)",
    re.IGNORECASE,
)
MATERIALS_RE = re.compile(
    r"(철강|제철|강관|특수강|스테인리스|비철금속|아연|구리|알루미늄|니켈|티타늄|특수합금|초내열합금|희토류|시멘트|비금속광물|석회석)",
    re.IGNORECASE,
)

# 6. Cosmetics vs Discretionary / Pharma vs Bio / Media vs Contents
COSMETICS_RE = re.compile(
    r"(화장품|코스메틱|스킨케어|색조|마스크팩|뷰티\s*디바이스|화장품\s*(용기|원료|ODM|OEM))",
    re.IGNORECASE,
)
BIO_PRIMARY_RE = re.compile(
    r"(바이오시밀러|바이오의약품|항체\s*신약|이중항체|ADC|항체약물접합체|유전자\s*치료|세포\s*치료|"
    r"줄기세포|CDMO|바이오\s*위탁생산|신약\s*개발\s*플랫폼|면역항암|mRNA|RNA\s*치료|펩타이드|비만치료제|GLP-1)",
    re.IGNORECASE,
)
TRADITIONAL_PHARMA_RE = re.compile(
    r"(전문의약품|일반의약품|OTC|제네릭|원료의약품|완제의약품|한방의약품|수액제|점안제|소화제|항생제|진통제)",
    re.IGNORECASE,
)
MEDIA_BROADCAST_RE = re.compile(
    r"(방송|지상파|케이블TV|종합편성|광고대행|광고\s*기획|디지털\s*광고|출판|신문|잡지|드라마\s*제작|영화\s*배급)",
    re.IGNORECASE,
)
HOLDING_PRODUCT_RE = re.compile(
    r"(지주회사|지주사업|자회사\s*관리|경영자문|브랜드\s*로열티)",
    re.IGNORECASE,
)

# 7. Cross-Cutting AI_CapEx / DataCenter / SpaceX / Holding Criteria
AI_CAPEX_HW_RE = re.compile(
    r"(FC-BGA|MLB|다층인쇄회로기판|고다층\s*기판|AI\s*서버|MLCC|적층세라믹|광트랜시버|광통신|고속\s*커넥터|서버용\s*기판|네트워크\s*장비)",
    re.IGNORECASE,
)
DATACENTER_RE = re.compile(
    r"(데이터센터|IDC|AIDC|클라우드|Cloud|MSP|코로케이션|액침냉각|냉각\s*장치|칠러|항온항습|공조|HVAC|UPS|무정전전원|광트랜시버|광통신)",
    re.IGNORECASE,
)
SPACEX_RE = re.compile(
    r"(스페이스X|SpaceX|스타링크|Starlink|저궤도\s*위성\s*안테나|발사체\s*특수합금|초내열합금)",
    re.IGNORECASE,
)
AGENTIC_AI_RE = re.compile(
    r"(에이전틱\s*AI|AI\s*에이전트|생성형\s*AI|LLM|대규모\s*언어모델|거대\s*언어모델|"
    r"챗봇|대화형\s*AI|음성\s*AI|AI\s*소프트웨어|AI\s*플랫폼|AI\s*최적화|경량화\s*소프트웨어)",
    re.IGNORECASE,
)
CYBERSECURITY_RE = re.compile(
    r"(정보보안|사이버\s*보안|네트워크\s*보안|클라우드\s*보안|엔드포인트|NAC|EDR|방화벽|"
    r"악성코드|백신\s*소프트웨어|암호화|양자암호|보안관제|보안\s*솔루션|통합보안|인증|"
    r"생체인증|디지털\s*포렌식|제로트러스트|웹방화벽|망분리|접근제어|DLP|SIEM)",
    re.IGNORECASE,
)
RARE_EARTH_RE = re.compile(
    r"(희토류|희귀금속|페라이트|영구자석|네오디뮴|NdFeB|텅스텐|갈륨|게르마늄|안티모니|산화희토)",
    re.IGNORECASE,
)
NUCLEAR_RE = re.compile(
    r"(원자력|원전|SMR|소형모듈원전|핵연료|방사성\s*폐기물|원전\s*해체|핵융합)",
    re.IGNORECASE,
)

# Curated anchor sets for stocks whose KSIC/Naver labels diverge from KRICS conventions
PURE_CONGLOMERATE_HOLDINGS_CODES: set[str] = {
    "034730",  # SK
    "003550",  # LG
    "000150",  # 두산
    "402340",  # SK스퀘어
    "078930",  # GS
    "001040",  # CJ
    "006260",  # LS
    "000880",  # 한화
    "004800",  # 효성
    "004990",  # 롯데지주
    "267250",  # HD현대
    "002020",  # 코오롱
    "180640",  # 한진칼
    "000240",  # 한국앤컴퍼니
    "383800",  # LX홀딩스
    "000210",  # DL
    "363280",  # 티와이홀딩스
    "003380",  # 하림지주
    "003030",  # 세아제강지주
    "058650",  # 세아홀딩스
    "084690",  # 대상홀딩스
    "072710",  # 농심홀딩스
    "001800",  # 오리온홀딩스
    "027410",  # BGF
    "009970",  # 영원무역홀딩스
    "010060",  # OCI홀딩스
    "001230",  # 동국홀딩스
    "005250",  # 녹십자홀딩스
    "008930",  # 한미사이언스
    "000640",  # 동아쏘시오홀딩스
    "001630",  # 종근당홀딩스
    "003090",  # 대웅
}

# Anchors matching benchmark document primary assignments where Naver/KSIC is ambiguous
DOC_PRIMARY_ANCHORS: dict[str, tuple[str, str, str]] = {
    # IT > 반도체 및 디스플레이
    "005930": ("정보기술(IT)", "반도체 및 디스플레이", "반도체"),          # 삼성전자
    "000660": ("정보기술(IT)", "반도체 및 디스플레이", "반도체"),          # SK하이닉스
    "000990": ("정보기술(IT)", "반도체 및 디스플레이", "반도체"),          # DB하이텍
    "108320": ("정보기술(IT)", "반도체 및 디스플레이", "반도체"),          # LX세미콘
    "042700": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 한미반도체
    "058470": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 리노공업
    "039030": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 이오테크닉스
    "357780": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 솔브레인
    "005290": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 동진쎄미켐
    "102710": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 이엔에프테크놀로지
    "281820": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 케이씨텍
    "059090": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 미코
    "033640": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 네패스
    "140860": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 파크시스템스
    "281740": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 레이크머티리얼즈
    "131970": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 두산테스나
    "200470": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 에이팩트
    "131290": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 티에스이
    "098120": ("정보기술(IT)", "반도체 및 디스플레이", "반도체 소부장"),   # 마이크로컨텍솔
    "034220": ("정보기술(IT)", "반도체 및 디스플레이", "디스플레이"),      # LG디스플레이
    "213420": ("정보기술(IT)", "반도체 및 디스플레이", "디스플레이"),      # 덕산네오룩스
    # IT > HW / SW / Service
    "009150": ("정보기술(IT)", "IT 하드웨어", "IT 하드웨어"),              # 삼성전기
    "011070": ("정보기술(IT)", "IT 하드웨어", "IT 하드웨어"),              # LG이노텍
    "189300": ("정보기술(IT)", "IT 하드웨어", "IT 하드웨어"),              # 인텔리안테크
    "012510": ("정보기술(IT)", "IT 소프트웨어", "IT 소프트웨어"),          # 더존비즈온
    "263860": ("정보기술(IT)", "IT 소프트웨어", "IT 소프트웨어"),          # 지니언스
    "018260": ("정보기술(IT)", "IT 서비스", "IT 서비스"),                  # 삼성SDS
    # 산업재 > 자본재 (조선 / 방산 / 우주 / 일반)
    "009540": ("산업재", "자본재", "조선"),                                # HD한국조선해양
    "329180": ("산업재", "자본재", "조선"),                                # HD현대중공업
    "042660": ("산업재", "자본재", "조선"),                                # 한화오션
    "010140": ("산업재", "자본재", "조선"),                                # 삼성중공업
    "071970": ("산업재", "자본재", "조선"),                                # HD현대마린엔진
    "012450": ("산업재", "자본재", "방산"),                                # 한화에어로스페이스
    "064350": ("산업재", "자본재", "방산"),                                # 현대로템
    "079550": ("산업재", "자본재", "방산"),                                # LIG넥스원
    "047810": ("산업재", "자본재", "우주"),                                # 한국항공우주
    "272210": ("산업재", "자본재", "우주"),                                # 한화시스템
    "099320": ("산업재", "자본재", "우주"),                                # 쎄트렉아이
    "000720": ("산업재", "자본재", "일반 기계·건설·인프라"),               # 현대건설
    "241560": ("산업재", "자본재", "일반 기계·건설·인프라"),               # 두산밥캣
    # 산업재 > 배터리 및 전기 장비
    "373220": ("산업재", "배터리 및 전기 장비", "2차전지"),                # LG에너지솔루션
    "006400": ("산업재", "배터리 및 전기 장비", "2차전지"),                # 삼성SDI
    "086520": ("산업재", "배터리 및 전기 장비", "2차전지"),                # 에코프로
    "247540": ("산업재", "배터리 및 전기 장비", "2차전지"),                # 에코프로비엠
    "003670": ("산업재", "배터리 및 전기 장비", "2차전지"),                # 포스코퓨처엠
    "066970": ("산업재", "배터리 및 전기 장비", "2차전지"),                # 엘앤에프
    "267260": ("산업재", "배터리 및 전기 장비", "전력기기"),               # HD현대일렉트릭
    "298040": ("산업재", "배터리 및 전기 장비", "전력기기"),               # 효성중공업
    "010120": ("산업재", "배터리 및 전기 장비", "전력기기"),               # LS ELECTRIC
    "103590": ("산업재", "배터리 및 전기 장비", "전력기기"),               # 일진전기
    "062040": ("산업재", "배터리 및 전기 장비", "전력기기"),               # 산일전기
    "034020": ("산업재", "배터리 및 전기 장비", "전력기기"),               # 두산에너빌리티 (원전·가스터빈·전력인프라)
    "474170": ("산업재", "자본재", "우주"),                                # 루미르 (인공위성 시스템 및 전장품)
    # 산업재 > 기업서비스 / 무역·물류 / 복합기업
    "012750": ("산업재", "기업서비스", "기업서비스"),                      # 에스원
    "011200": ("산업재", "무역 및 물류", "무역 및 물류"),                  # HMM
    "000120": ("산업재", "무역 및 물류", "무역 및 물류"),                  # CJ대한통운
    "047050": ("산업재", "무역 및 물류", "무역 및 물류"),                  # 포스코인터내셔널
    # 모빌리티 > 자동차 및 부품 (자동차 / 부품 / 피지컬AI) & 서비스
    "005380": ("모빌리티", "자동차 및 부품", "자동차"),                    # 현대차
    "000270": ("모빌리티", "자동차 및 부품", "자동차"),                    # 기아
    "012330": ("모빌리티", "자동차 및 부품", "자동차 부품"),               # 현대모비스
    "204320": ("모빌리티", "자동차 및 부품", "자동차 부품"),               # HL만도
    "161390": ("모빌리티", "자동차 및 부품", "자동차 부품"),               # 한국타이어앤테크놀로지
    "277810": ("모빌리티", "자동차 및 부품", "피지컬 AI"),                 # 레인보우로보틱스
    "454910": ("모빌리티", "자동차 및 부품", "피지컬 AI"),                 # 두산로보틱스
    "108490": ("모빌리티", "자동차 및 부품", "피지컬 AI"),                 # 로보티즈
    "003490": ("모빌리티", "모빌리티 서비스", "모빌리티 서비스"),          # 대한항공
    "403550": ("모빌리티", "모빌리티 서비스", "모빌리티 서비스"),          # 쏘카
    # 에너지화학 & 소재
    "096770": ("에너지화학", "에너지", "에너지"),                          # SK이노베이션
    "009830": ("에너지화학", "에너지", "에너지"),                          # 한화솔루션
    "051910": ("에너지화학", "기초화학", "기초화학"),                      # LG화학
    "011170": ("에너지화학", "기초화학", "기초화학"),                      # 롯데케미칼
    "015760": ("에너지화학", "유틸리티", "유틸리티"),                      # 한국전력
    "036460": ("에너지화학", "유틸리티", "유틸리티"),                      # 한국가스공사
    "005490": ("소재", "소재", "소재"),                                    # POSCO홀딩스
    "010130": ("소재", "소재", "소재"),                                    # 고려아연
    # 소비재
    "090430": ("소비재", "자유소비재", "화장품"),                          # 아모레퍼시픽
    "192820": ("소비재", "자유소비재", "화장품"),                          # 코스맥스
    "161890": ("소비재", "자유소비재", "화장품"),                          # 한국콜마
    "278470": ("소비재", "자유소비재", "화장품"),                          # 에이피알
    "066570": ("소비재", "자유소비재", "가전·의류·유통·호텔/레저"),        # LG전자
    "383220": ("소비재", "자유소비재", "가전·의류·유통·호텔/레저"),        # F&F
    "004170": ("소비재", "자유소비재", "가전·의류·유통·호텔/레저"),        # 신세계
    "008770": ("소비재", "자유소비재", "가전·의류·유통·호텔/레저"),        # 호텔신라
    "033780": ("소비재", "필수소비재", "필수소비재"),                      # KT&G
    "003230": ("소비재", "필수소비재", "필수소비재"),                      # 삼양식품
    "004370": ("소비재", "필수소비재", "필수소비재"),                      # 농심
    # 금융 및 부동산
    "105560": ("금융 및 부동산", "금융", "금융"),                          # KB금융
    "006800": ("금융 및 부동산", "금융", "금융"),                          # 미래에셋증권
    "032830": ("금융 및 부동산", "금융", "금융"),                          # 삼성생명
    # 헬스케어
    "000100": ("헬스케어", "제약 및 바이오", "제약"),                      # 유한양행
    "128940": ("헬스케어", "제약 및 바이오", "제약"),                      # 한미약품
    "001060": ("헬스케어", "제약 및 바이오", "제약"),                      # JW중외제약
    "207940": ("헬스케어", "제약 및 바이오", "바이오"),                    # 삼성바이오로직스
    "068270": ("헬스케어", "제약 및 바이오", "바이오"),                    # 셀트리온
    "196170": ("헬스케어", "제약 및 바이오", "바이오"),                    # 알테오젠
    "214450": ("헬스케어", "헬스케어 제품 및 서비스", "헬스케어 제품 및 서비스"),  # 파마리서치
    "214150": ("헬스케어", "헬스케어 제품 및 서비스", "헬스케어 제품 및 서비스"),  # 클래시스
    "328130": ("헬스케어", "헬스케어 제품 및 서비스", "헬스케어 제품 및 서비스"),  # 루닛
    # 미디어·콘텐츠
    "017670": ("미디어·콘텐츠", "통신서비스", "통신서비스"),               # SK텔레콤
    "030200": ("미디어·콘텐츠", "통신서비스", "통신서비스"),               # KT
    "030000": ("미디어·콘텐츠", "미디어", "미디어"),                       # 제일기획
    "035760": ("미디어·콘텐츠", "미디어", "미디어"),                       # CJ ENM
    "035420": ("미디어·콘텐츠", "콘텐츠", "콘텐츠"),                       # NAVER
    "035720": ("미디어·콘텐츠", "콘텐츠", "콘텐츠"),                       # 카카오
    "259960": ("미디어·콘텐츠", "콘텐츠", "콘텐츠"),                       # 크래프톤
    "352820": ("미디어·콘텐츠", "콘텐츠", "콘텐츠"),                       # 하이브
}

SPACEX_ANCHOR_CODES: set[str] = {
    "001430",  # 세아베스틸지주
    "295310",  # 에이치브이엠
    "189300",  # 인텔리안테크
    "100790",  # 미래에셋벤처투자
    "006800",  # 미래에셋증권
    "027360",  # 아주IB투자
    "274090",  # 켄코아에어로스페이스
    "211270",  # AP위성
}

AGENTIC_AI_ANCHOR_CODES: set[str] = {
    "035420",  # NAVER
    "035720",  # 카카오
    "018260",  # 삼성SDS
    "017670",  # SK텔레콤
    "012510",  # 더존비즈온
    "304100",  # 솔트룩스
    "402030",  # 코난테크놀로지
    "047560",  # 이스트소프트
    "301300",  # 바이브컴퍼니
    "377480",  # 마음AI
    "041020",  # 폴라리스오피스
    "030520",  # 한글과컴퓨터
    "300080",  # 플리토
    "108860",  # 셀바스AI
    "486990",  # 노타
}

CYBERSECURITY_ANCHOR_CODES: set[str] = {
    "263860",  # 지니언스
    "053800",  # 안랩
    "067920",  # 이글루
    "411080",  # 샌즈랩
    "136540",  # 윈스테크넷
    "150900",  # 파수AI
    "290270",  # 휴네시온
    "434480",  # 모니터랩
    "258790",  # 소프트캠프
    "170790",  # 파이오링크
    "042510",  # 라온시큐어
    "158430",  # 아톤
    "050960",  # 수산아이앤티
    "275630",  # 에스에스알
    "465480",  # 인스피언
    "331740",  # 아우토크립트
}

RARE_EARTH_ANCHOR_CODES: set[str] = {
    "047400",  # 유니온머티리얼
    "000910",  # 유니온
    "229640",  # LS에코에너지
    "081150",  # 티플랙스
    "127120",  # 제이에스링크
    "075970",  # 동국알앤에스
    "285490",  # 노바텍
    "011230",  # 삼화전자
    "004560",  # 현대비앤지스틸
    "037370",  # EG
    "222420",  # 쎄노텍
    "010130",  # 고려아연
    "005490",  # POSCO홀딩스
}

US_CHINA_CONFLICT_ANCHOR_CODES: set[str] = {
    # 희토류 통제 핵심주
    "047400",  # 유니온머티리얼
    "000910",  # 유니온
    "229640",  # LS에코에너지
    "081150",  # 티플랙스
    "127120",  # 제이에스링크
    "075970",  # 동국알앤에스
    "285490",  # 노바텍
    "011230",  # 삼화전자
    # 대두·사료 보복관세 핵심주
    "007540",  # 샘표
    "006880",  # 신송홀딩스
    "248170",  # 샘표식품
    "218150",  # 미래생명자원
    "005860",  # 한일사료
    "002140",  # 고려산업
    "008040",  # 사조동아원
    "027710",  # 팜스토리
}

HALLYU_ANCHOR_CODES: set[str] = {
    # 면세점
    "008770",  # 호텔신라
    "004170",  # 신세계
    "069960",  # 현대백화점
    "204620",  # 글로벌텍스프리
    # 카지노
    "034230",  # 파라다이스
    "114090",  # GKL
    "032350",  # 롯데관광개발
    # 여행
    "039130",  # 하나투어
    "080160",  # 모두투어
    "104620",  # 노랑풍선
    # 엔터테인먼트·콘텐츠·미디어
    "352820",  # 하이브
    "041510",  # 에스엠
    "122870",  # 와이지엔터테인먼트
    "035900",  # JYP Ent.
    "035760",  # CJ ENM
    "253450",  # 스튜디오드래곤
    "034120",  # SBS
    # 중국 매출/인지도 핵심 화장품
    "090430",  # 아모레퍼시픽
    "051900",  # LG생활건강
    "192820",  # 코스맥스
    "161890",  # 한국콜마
    "278470",  # 에이피알
}

PHYSICAL_AI_ANCHOR_CODES: set[str] = {
    "189330",  # 씨이랩 (비전AI·디지털트윈·피지컬AI)
    "059120",  # 아진엑스텍 (모션제어칩)
    "022100",  # 포스코DX (산업자동화·로봇엔지니어링)
    "377480",  # 마음AI (피지컬AI·자율주행/로봇 엔진)
    "0035S0",  # 빅웨이브로보틱스 (로봇 플랫폼)
    "282880",  # 코윈로보틱스 (공정자동화·AMR)
    "322180",  # LS티라유텍 (스마트팩토리·AMR)
    "270660",  # 에브리봇 (자율주행 서비스로봇)
    "066570",  # LG전자 (로봇·가전 피지컬AI)
    "286940",  # 롯데이노베이트 (자율주행·디지털트윈)
    "432470",  # 케이엔에스 (자동화 설비)
}

SHIPBUILDING_EQUIP_ANCHOR_CODES: set[str] = {
    "082740",  # 한화엔진 (대형선박용엔진)
    "071970",  # HD현대마린엔진 (선박용엔진)
    "077970",  # STX엔진 (선박/방산엔진)
    "443060",  # HD현대마린솔루션 (선박 AM솔루션·친환경 개조)
    "033500",  # 동성화인텍 (LNG 보냉재)
    "017960",  # 한국카본 (LNG 보냉재)
    "014620",  # 성광벤드 (관이음쇠/피팅)
    "023160",  # 태광 (관이음쇠/피팅)
    "013030",  # 하이록코리아 (관이음쇠/밸브)
    "075580",  # 세진중공업 (선박 데크하우스·탱크)
    "460930",  # 현대힘스 (선박 블록·기자재)
    "101930",  # 인화정공 (선박엔진부품)
    "092460",  # 한라IMS (선용 계측/제어)
    "108380",  # 대양전기공업 (선박 조명·전자시스템)
    "014940",  # 오리엔탈정공 (선박용 크레인)
    "073010",  # 케이에스피 (선박용 엔진밸브)
    "085310",  # 엔케이 (선박 소화설비·고압용기)
    "217590",  # 티엠씨 (선박용 케이블)
    "086670",  # 비엠티 (피팅·밸브)
    "054540",  # 삼영엠텍 (선박엔진 구조재)
    "103230",  # 에스앤더블류 (선박엔진 부품)
    "099410",  # 동방선기 (선박 배관)
    "333430",  # 일승 (선박 환경장비)
    "064820",  # 케이프 (선박 실린더라이너)
    "044490",  # 태웅 (선박/플랜트 단조)
    "133820",  # 화인베스틸 (선박용 형강)
    "096350",  # 대창솔루션 (선박용 주강)
    "120030",  # 조선선재 (용접봉)
    "0008Z0",  # 에스엔시스 (선박 파워/운항제어)
    "012210",  # 삼미금속 (선박부품 단조)
}

PURE_SHIPBUILDER_CODES: set[str] = {
    "329180",  # HD현대중공업
    "009540",  # HD한국조선해양
    "042660",  # 한화오션
    "010140",  # 삼성중공업
    "439260",  # 대한조선
    "097230",  # HJ중공업
}

NUCLEAR_ANCHOR_CODES: set[str] = {
    "034020",  # 두산에너빌리티 (주기기·SMR)
    "052690",  # 한전기술 (원전 설계)
    "051600",  # 한전KPS (원전 정비)
    "130660",  # 한전산업 (원전/발전 운전)
    "015760",  # 한국전력 (원전 운영/수출)
    "000720",  # 현대건설 (원전·SMR 시공)
    "047040",  # 대우건설 (원전 시공)
    "083650",  # 비에이치아이 (보조기기·HRSG)
    "032820",  # 우리기술 (원전 MMIS 계측제어)
    "105840",  # 우진 (원전 계측기)
    "046120",  # 오르비텍 (방사선 관리·해체)
    "006910",  # 보성파워텍 (원전 철골/전력기자재)
    "094820",  # 일진파워 (원전/핵융합 정비)
    "100840",  # SNT에너지 (원전 열교환기)
    "126720",  # 수산인더스트리 (원전 정비)
    "388050",  # 지투파워 (원전 수배전반)
    "053690",  # 한미글로벌 (원전 PM)
    "036190",  # 금화피에스시 (원전 정비)
    "042370",  # 비츠로테크 (원전/핵융합)
    "044490",  # 태웅 (원전 단조)
    "098070",  # 한텍 (원전/에너지 기자재)
    "348350",  # 위드텍 (원전 해체·모니터링)
    "136150",  # 원일티엔아이 (원전 해체·수소)
}

# Curated 3-axis Semiconductor SoBuJang taxonomy:
#   Stage:   #반도체전공정 | #반도체후공정
#   Type:    #반도체장비 | #반도체소재 | #반도체부품
#   Process: #증착 | #식각 | #노광 | #세정 | #패키징·본딩 | #테스트·검사
SEMICON_SOBUJANG_TAG_MAP: dict[str, list[str]] = {
    # --- 전공정 장비 ---
    "036930": ["#반도체전공정", "#반도체장비", "#증착"],                  # 주성엔지니어링 (ALD)
    "240810": ["#반도체전공정", "#반도체장비", "#증착", "#식각"],         # 원익IPS (CVD/ALD/Etch)
    "095610": ["#반도체전공정", "#반도체장비", "#증착"],                  # 테스 (PECVD)
    "084370": ["#반도체전공정", "#반도체장비", "#증착"],                  # 유진테크 (LPCVD)
    "403870": ["#반도체전공정", "#반도체장비", "#증착"],                  # HPSP (고압수소어닐링)
    "089970": ["#반도체전공정", "#반도체장비", "#식각"],                  # 브이엠 (Poly Etch)
    "319660": ["#반도체전공정", "#반도체장비", "#식각", "#세정"],         # 피에스케이 (Dry Strip/Clean)
    "281820": ["#반도체전공정", "#반도체장비", "#반도체소재", "#세정"],   # 케이씨텍 (CMP/Slurry)
    "083450": ["#반도체전공정", "#반도체장비", "#세정"],                  # GST (Scrubber/Chiller)
    "082270": ["#반도체전공정", "#반도체장비", "#세정"],                  # 젬백스 (AirFilter/Scrubber)
    "144960": ["#반도체전공정", "#반도체장비", "#세정"],                  # 뉴파워프라즈마 (플라즈마 세정)
    "029460": ["#반도체전공정", "#반도체장비", "#세정"],                  # 케이씨 (가스/케미컬 공급)
    "417840": ["#반도체전공정", "#반도체장비", "#세정"],                  # 저스템 (습도제어)
    "140860": ["#반도체전공정", "#반도체장비", "#테스트·검사"],           # 파크시스템스 (원자현미경 검사)
    "045100": ["#반도체전공정", "#반도체부품", "#세정"],                  # 한양이엔지 (배관/케미컬 설비)
    # --- 전공정 소재 ---
    "357780": ["#반도체전공정", "#반도체소재", "#식각", "#세정"],         # 솔브레인 (식각액/CMP)
    "005290": ["#반도체전공정", "#반도체소재", "#노광"],                  # 동진쎄미켐 (포토레지스트)
    "102710": ["#반도체전공정", "#반도체소재", "#식각", "#세정"],         # 이엔에프테크놀로지 (신너/식각액)
    "014680": ["#반도체전공정", "#반도체소재", "#증착", "#세정"],         # 한솔케미칼 (과산화수소/전구체)
    "092070": ["#반도체전공정", "#반도체소재", "#증착"],                  # 디엔에프 (전구체)
    "241770": ["#반도체전공정", "#반도체소재", "#반도체부품", "#증착"],   # 메카로 (전구체/히터블록)
    "281740": ["#반도체전공정", "#반도체소재", "#증착"],                  # 레이크머티리얼즈 (전구체)
    "104830": ["#반도체전공정", "#반도체소재", "#증착", "#식각"],         # 원익머트리얼즈 (특수가스)
    "425040": ["#반도체전공정", "#반도체소재", "#노광", "#식각"],         # 티이엠씨 (특수가스)
    "101490": ["#반도체전공정", "#반도체소재", "#노광"],                  # 에스앤에스텍 (블랭크마스크)
    "036810": ["#반도체전공정", "#반도체부품", "#노광", "#세정"],         # 에프에스티 (펠리클/칠러)
    # --- 전공정 부품·세정/코팅 ---
    "064760": ["#반도체전공정", "#반도체부품", "#식각"],                  # 티씨케이 (SiC링)
    "166090": ["#반도체전공정", "#반도체부품", "#식각"],                  # 하나머티리얼즈 (Si/SiC링)
    "183300": ["#반도체전공정", "#반도체부품", "#세정"],                  # 코미코 (부품 세정·코팅)
    "059090": ["#반도체전공정", "#반도체부품", "#세정", "#증착"],         # 미코 (세라믹히터·ESC·세정)
    "074600": ["#반도체전공정", "#반도체부품", "#식각", "#세정"],         # 원익QnC (쿼츠/세정)
    "101160": ["#반도체전공정", "#반도체부품", "#식각"],                  # 월덱스 (Si링/전극)
    "146320": ["#반도체전공정", "#반도체부품", "#식각"],                  # 비씨엔씨 (합성쿼츠 포커스링)
    "388210": ["#반도체전공정", "#반도체부품", "#식각"],                  # 씨엠티엑스 (Si/SiC링 소모품)
    # --- 후공정 장비 (본딩·패키징·레이저·테스트·검사) ---
    "042700": ["#반도체후공정", "#반도체장비", "#패키징·본딩"],           # 한미반도체 (TC본더)
    "039030": ["#반도체후공정", "#반도체장비", "#패키징·본딩"],           # 이오테크닉스 (레이저 어닐링/커팅)
    "031980": ["#반도체후공정", "#반도체장비", "#패키징·본딩"],           # 피에스케이홀딩스 (Descum/Reflow)
    "053610": ["#반도체후공정", "#반도체장비", "#패키징·본딩"],           # 프로텍 (디스펜서/본더)
    "089890": ["#반도체후공정", "#반도체장비", "#패키징·본딩"],           # 코세스 (솔더볼 부착장비)
    "232140": ["#반도체후공정", "#반도체장비", "#테스트·검사"],           # 와이씨 (메모리 웨이퍼 테스터)
    "089030": ["#반도체후공정", "#반도체장비", "#테스트·검사"],           # 테크윙 (핸들러/COK)
    "420770": ["#반도체후공정", "#반도체장비", "#테스트·검사"],           # 기가비스 (기판 광학검사/수리)
    "092870": ["#반도체후공정", "#반도체장비", "#테스트·검사"],           # 엑시콘 (SSD/CXL 테스터)
    "003160": ["#반도체후공정", "#반도체장비", "#테스트·검사"],           # 디아이 (번인테스터)
    "253590": ["#반도체후공정", "#반도체장비", "#테스트·검사"],           # 네오셈 (SSD/CXL 검사장비)
    "064290": ["#반도체후공정", "#반도체장비", "#테스트·검사"],           # 인텍플러스 (외관검사장비)
    "086390": ["#반도체후공정", "#반도체장비", "#테스트·검사"],           # 유니테스트 (메모리 테스터)
    # --- 후공정 부품·소켓·프로브카드·기판 ---
    "058470": ["#반도체후공정", "#반도체부품", "#테스트·검사"],           # 리노공업 (리노핀/소켓)
    "095340": ["#반도체후공정", "#반도체부품", "#테스트·검사"],           # ISC (실리콘 러버 소켓)
    "080580": ["#반도체후공정", "#반도체부품", "#테스트·검사"],           # 오킨스전자 (번인 소켓)
    "131290": ["#반도체후공정", "#반도체부품", "#테스트·검사"],           # 티에스이 (프로브카드/IB)
    "098120": ["#반도체후공정", "#반도체부품", "#테스트·검사"],           # 마이크로컨텍솔 (번인 소켓)
    "252990": ["#반도체후공정", "#반도체부품", "#테스트·검사"],           # 샘씨엔에스 (프로브카드 세라믹 STF)
    "222800": ["#반도체후공정", "#반도체부품", "#패키징·본딩"],           # 심텍 (패키지 기판)
    "195870": ["#반도체후공정", "#반도체부품", "#패키징·본딩"],           # 해성디에스 (리드프레임/기판)
    "356860": ["#반도체후공정", "#반도체부품", "#패키징·본딩"],           # 티엘비 (메모리모듈 PCB)
    "024850": ["#반도체후공정", "#반도체부품", "#패키징·본딩"],           # HLB이노베이션 (리드프레임)
    "007660": ["#반도체후공정", "#반도체부품", "#패키징·본딩"],           # 이수페타시스 (AI서버 MLB)
    "219130": ["#반도체후공정", "#반도체부품", "#패키징·본딩"],           # 타이거일렉 (테스트/반도체 PCB)
    # --- 후공정 OSAT (패키징/테스트 서비스) ---
    "036540": ["#반도체후공정", "#패키징·본딩", "#테스트·검사"],           # SFA반도체 (OSAT)
    "067310": ["#반도체후공정", "#패키징·본딩", "#테스트·검사"],           # 하나마이크론 (OSAT)
    "033640": ["#반도체후공정", "#패키징·본딩", "#테스트·검사"],           # 네패스 (OSAT/WLP)
    "097800": ["#반도체후공정", "#패키징·본딩", "#테스트·검사"],           # 윈팩 (OSAT)
    "131970": ["#반도체후공정", "#테스트·검사"],                          # 두산테스나 (웨이퍼 테스트)
    "200470": ["#반도체후공정", "#패키징·본딩", "#테스트·검사"],           # 에이팩트 (OSAT/테스트)
}


@dataclass
class TaxonomyRules:
    """Loaded KRICS v2.0.0 rules from `config/tag_taxonomy.yaml`."""

    version: str = "2.0.0"
    taxonomy_standard: str = "KRICS-9x24-SubSegmented"
    krics_sectors: dict[str, dict[str, Any]] = field(default_factory=dict)
    krics_industry_groups: dict[str, dict[str, str]] = field(default_factory=dict)
    sub_category_tags: dict[str, str] = field(default_factory=dict)
    cross_cutting_tags: dict[str, dict[str, Any]] = field(default_factory=dict)
    naver_industry_to_krics_group: dict[str, str] = field(default_factory=dict)
    wics_group_to_krics_group: dict[str, str] = field(default_factory=dict)
    shell_sectors: list[str] = field(default_factory=list)
    theme_etf_map: dict[str, str] = field(default_factory=dict)
    # Compatibility fields (canonical_tags = all valid KRICS + cross tags)
    canonical_tags: dict[str, dict[str, Any]] = field(default_factory=dict)


@dataclass
class ManualOverrideEntry:
    """Per-ticker manual override parsed from `config/manual_overrides.yaml`."""

    code: str
    override_krics_sector: str | None = None
    override_krics_group: str | None = None
    override_krics_sub_category: str | None = None
    override_sector: str | None = None  # Legacy alias for override_krics_sector
    pin_primary_tag: str | None = None
    add_tags: list[str] = field(default_factory=list)
    remove_tags: list[str] = field(default_factory=list)
    lock_tags: bool = False
    note: str = ""


def _ensure_hash(tag: str) -> str:
    clean = str(tag).strip()
    if not clean:
        return ""
    return clean if clean.startswith("#") else f"#{clean}"


def _norm_key(raw: str) -> str:
    return str(raw).strip().lstrip("#").lower()


def load_taxonomy_rules(yaml_path: Path) -> TaxonomyRules:
    """Load KRICS v2.0.0 `config/tag_taxonomy.yaml`."""
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}

    krics_sectors = raw.get("krics_sectors") or {}
    krics_groups = raw.get("krics_industry_groups") or {}
    sub_tags = {
        str(k).strip(): _ensure_hash(str(v))
        for k, v in (raw.get("sub_category_tags") or {}).items()
        if str(k).strip() and str(v).strip()
    }
    cross_tags = {
        _ensure_hash(str(k)): (v if isinstance(v, dict) else {})
        for k, v in (raw.get("cross_cutting_tags") or {}).items()
        if str(k).strip()
    }
    etf_map = {
        str(k).strip(): _ensure_hash(str(v))
        for k, v in (raw.get("theme_etf_map") or {}).items()
        if str(k).strip() and str(v).strip()
    }

    # Build unified canonical_tags dictionary across all valid KRICS & cross tags
    canonical: dict[str, dict[str, Any]] = {}
    for sec, meta in krics_sectors.items():
        t = _ensure_hash(meta.get("tag", ""))
        if t:
            canonical[t] = {"level": "krics_sector", "label": sec}
    for grp, meta in krics_groups.items():
        t = _ensure_hash(meta.get("tag", ""))
        if t:
            canonical[t] = {"level": "krics_industry_group", "label": grp}
    for sub, t in sub_tags.items():
        canonical[t] = {"level": "krics_sub_category", "label": sub}
    for ct, meta in cross_tags.items():
        canonical[ct] = {"level": "cross_cutting", **meta}

    return TaxonomyRules(
        version=str(raw.get("version") or "2.0.0"),
        taxonomy_standard=str(raw.get("taxonomy_standard") or "KRICS-9x24-SubSegmented"),
        krics_sectors=krics_sectors,
        krics_industry_groups=krics_groups,
        sub_category_tags=sub_tags,
        cross_cutting_tags=cross_tags,
        naver_industry_to_krics_group={
            str(k).strip(): str(v).strip()
            for k, v in (raw.get("naver_industry_to_krics_group") or {}).items()
        },
        wics_group_to_krics_group={
            str(k).strip(): str(v).strip()
            for k, v in (raw.get("wics_group_to_krics_group") or {}).items()
        },
        shell_sectors=[str(x).strip() for x in (raw.get("shell_sectors") or []) if str(x).strip()],
        theme_etf_map=etf_map,
        canonical_tags=canonical,
    )


def load_manual_overrides(yaml_path: Path) -> dict[str, ManualOverrideEntry]:
    """Load `config/manual_overrides.yaml` safely (strictly read-only)."""
    if not yaml_path.is_file():
        return {}
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8")) or {}
    entries: dict[str, ManualOverrideEntry] = {}

    for code_raw, spec in (raw.get("overrides") or {}).items():
        code = str(code_raw).strip().zfill(6)
        if not isinstance(spec, dict):
            continue
        pin = _ensure_hash(spec["pin_primary_tag"]) if spec.get("pin_primary_tag") else None
        add_tags = [_ensure_hash(t) for t in (spec.get("add_tags") or []) if str(t).strip()]
        remove_tags = [_ensure_hash(t) for t in (spec.get("remove_tags") or []) if str(t).strip()]
        ov_sec = spec.get("override_krics_sector") or spec.get("override_sector")
        entries[code] = ManualOverrideEntry(
            code=code,
            override_krics_sector=str(ov_sec).strip() if ov_sec else None,
            override_krics_group=str(spec["override_krics_group"]).strip()
            if spec.get("override_krics_group")
            else None,
            override_krics_sub_category=str(spec["override_krics_sub_category"]).strip()
            if spec.get("override_krics_sub_category")
            else None,
            override_sector=str(ov_sec).strip() if ov_sec else None,
            pin_primary_tag=pin,
            add_tags=add_tags,
            remove_tags=remove_tags,
            lock_tags=bool(spec.get("lock_tags", False)),
            note=str(spec.get("note") or "").strip(),
        )

    logger.info("Loaded %d manual override entries from %s", len(entries), yaml_path.name)
    return entries


def normalize_single_tag(raw_tag: str, rules: TaxonomyRules) -> str | None:
    """Validate/normalize a tag strictly against the KRICS v2.0.0 canonical tag universe."""
    key = _norm_key(raw_tag)
    if not key:
        return None
    for canon in rules.canonical_tags:
        if _norm_key(canon) == key:
            return canon
    for sub_name, sub_tag in rules.sub_category_tags.items():
        if _norm_key(sub_name) == key:
            return sub_tag
    for grp_name, meta in rules.krics_industry_groups.items():
        if _norm_key(grp_name) == key:
            return _ensure_hash(meta["tag"])
    for sec_name, meta in rules.krics_sectors.items():
        if _norm_key(sec_name) == key:
            return _ensure_hash(meta["tag"])
    return None


def _resolve_krics_primary(
    rec: UniverseRecord,
    *,
    raw_themes: list[str],
    etf_tags: list[str],
    rules: TaxonomyRules,
) -> tuple[str, str, str]:
    """Evaluate a stock from scratch into `(krics_sector, krics_industry_group, krics_sub_category)`."""
    code = rec.code
    name = rec.name.strip()
    n_ind = rec.naver_industry.strip()
    w_grp = rec.wics_industry_group.strip()
    ksic = rec.ksic_industry.strip()
    prod = rec.products.strip()
    profile_text = f"{name} {ksic} {prod}"
    theme_set = set(raw_themes)
    etf_set = set(etf_tags)

    # 0. Exact KRICS benchmark anchors from document
    if code in DOC_PRIMARY_ANCHORS:
        return DOC_PRIMARY_ANCHORS[code]

    # 1. Pure/Operating Conglomerate Holding Companies -> 산업재 > 복합기업 > 지주사
    if code in PURE_CONGLOMERATE_HOLDINGS_CODES:
        return ("산업재", "복합기업", "지주사")

    # 2. Base KRICS Industry Group from Naver 79 official industries -> WICS fallback -> KSIC fallback
    group = rules.naver_industry_to_krics_group.get(n_ind, "")
    if not group:
        group = rules.wics_group_to_krics_group.get(w_grp, "")
    if not group:
        # KSIC keyword fallback so 0% of stocks remain unclassified
        if re.search(r"반도체|전자부품|디스플레이", ksic):
            group = "반도체 및 디스플레이" if re.search(r"반도체|디스플레이", profile_text) else "IT 하드웨어"
        elif re.search(r"소프트웨어|컴퓨터\s*프로그래밍|게임", ksic):
            group = "콘텐츠" if "게임" in profile_text else "IT 소프트웨어"
        elif re.search(r"의약품|생물|바이오", ksic):
            group = "제약 및 바이오"
        elif re.search(r"의료용\s*기기", ksic):
            group = "헬스케어 제품 및 서비스"
        elif re.search(r"자동차", ksic):
            group = "자동차 및 부품"
        elif re.search(r"금융|보험|증권|신탁|투자", ksic):
            group = "금융"
        elif re.search(r"부동산", ksic):
            group = "부동산"
        elif re.search(r"화학|고무|플라스틱|석유", ksic):
            group = "기초화학"
        elif re.search(r"금속|철강|제철|비금속", ksic):
            group = "소재"
        elif re.search(r"식료품|음료|담배", ksic):
            group = "필수소비재"
        elif re.search(r"화장품|의복|섬유|소매|숙박|도매", ksic):
            group = "자유소비재"
        elif re.search(r"운송|창고|물류", ksic):
            group = "무역 및 물류"
        elif re.search(r"통신|방송|광고|출판|엔터", ksic):
            group = "미디어" if re.search(r"방송|광고|출판", ksic) else "콘텐츠"
        else:
            group = "자본재"

    # 3. Structural KRICS Reassignments (where KRICS differs from legacy GICS/Naver)
    # 3a. Pure Robotics / Actuator / Physical AI companies -> 모빌리티 > 자동차 및 부품 > 피지컬 AI
    if group in ("자본재", "배터리 및 전기 장비", "IT 하드웨어", "자동차 및 부품") and (
        PHYSICAL_AI_PRIMARY_RE.search(f"{name} {prod}")
        or ("로봇" in name and not re.search(r"게임|엔터|미디어", ksic))
        or ("#피지컬AI" in etf_set and group in ("자본재", "자동차 및 부품") and "로봇" in f"{name} {prod}")
    ):
        return ("모빌리티", "자동차 및 부품", "피지컬 AI")

    # 3b. Pure Secondary Battery (셀·소재·장비) placed in 화학/기계/소재 by Naver -> 산업재 > 배터리 및 전기 장비 > 2차전지
    if group in ("기초화학", "자본재", "소재", "IT 하드웨어") and (
        BATTERY_PRIMARY_RE.search(prod)
        or (
            "#2차전지" in etf_set
            and not re.search(r"(석유화학|정유|완성차|통신|금융)", profile_text)
        )
    ):
        return ("산업재", "배터리 및 전기 장비", "2차전지")

    # 3c. Pure Power Equipment (변압기·초고압전선·배전반) placed in 자본재/소재 -> 산업재 > 배터리 및 전기 장비 > 전력기기
    if group in ("자본재", "소재") and POWER_EQUIP_RE.search(prod) and not SHIPBUILDING_RE.search(prod):
        if any(t in theme_set for t in ("전력설비", "전선")) or re.search(r"(변압기|전선|전력|일렉트릭)", name):
            return ("산업재", "배터리 및 전기 장비", "전력기기")

    # 3d. Non-financial pure holding companies detected by name + holding product
    if (
        group not in ("금융", "부동산", "소재")
        and any(sfx in name for sfx in ("지주", "홀딩스", "Holdings"))
        and (HOLDING_PRODUCT_RE.search(prod) or n_ind == "복합기업" or "지주사" in theme_set)
    ):
        return ("산업재", "복합기업", "지주사")

    # 3e. Energy / Renewables placed in 화학/기계 -> 에너지화학 > 에너지
    if group == "기초화학" and re.search(r"(정유|석유정제|태양광|태양전지|신재생에너지|LPG)", prod):
        group = "에너지"

    # 3f. Mobility platforms (카셰어링/렌터카) -> 모빌리티 > 모빌리티 서비스
    if group in ("자유소비재", "기업서비스", "무역 및 물류") and MOBILITY_SERVICE_RE.search(prod):
        group = "모빌리티 서비스"

    # 3g. Broadcast/Drama/Ad studios inside Naver `방송과엔터테인먼트` -> 미디어·콘텐츠 > 미디어
    if group == "콘텐츠" and n_ind == "방송과엔터테인먼트":
        if MEDIA_BROADCAST_RE.search(f"{ksic} {prod}") and not re.search(
            r"(음반|매니지먼트|엔터테인먼트|아이돌|아티스트|연예|게임|웹툰)", prod
        ):
            group = "미디어"

    # Resolve KRICS Sector strictly from the 24-group table
    sector = rules.krics_industry_groups[group]["sector"]

    # 4. Sub-Category Granular Classification inside the resolved KRICS Industry Group
    if group == "반도체 및 디스플레이":
        if n_ind in ("디스플레이패널", "디스플레이장비및부품") or (
            DISPLAY_RE.search(prod) and not SEMICON_CHIP_RE.search(prod) and not SEMICON_SOBUJANG_RE.search(prod)
        ):
            return (sector, group, "디스플레이")
        if SEMICON_SOBUJANG_RE.search(f"{ksic} {prod}") or any(
            t in theme_set for t in ("반도체 장비", "반도체 재료/부품", "유리기판", "HBM(고대역폭메모리)")
        ) and not (SEMICON_CHIP_RE.search(prod) and not SEMICON_SOBUJANG_RE.search(prod)):
            # Distinguish pure fabless/IDM from 장비/소재/부품/OSAT
            if SEMICON_CHIP_RE.search(prod) and not SEMICON_SOBUJANG_RE.search(f"{ksic} {prod}"):
                return (sector, group, "반도체")
            return (sector, group, "반도체 소부장")
        if SEMICON_CHIP_RE.search(f"{ksic} {prod}") or any(
            t in theme_set for t in ("반도체 대표주(생산)", "시스템반도체", "뉴로모픽 반도체")
        ):
            return (sector, group, "반도체")
        return (sector, group, "반도체 소부장")

    if group == "자본재":
        if n_ind == "조선" or "#조선" in etf_set or SHIPBUILDING_RE.search(prod) or any(
            t in theme_set for t in ("조선", "조선기자재")
        ):
            return (sector, group, "조선")
        if n_ind == "우주항공과국방" or "#방산" in etf_set or DEFENSE_RE.search(prod) or SPACE_PRIMARY_RE.search(prod):
            if SPACE_PRIMARY_RE.search(f"{name} {prod}") and not GROUND_DEFENSE_PRIMARY_RE.search(prod):
                return (sector, group, "우주")
            return (sector, group, "방산")
        return (sector, group, "일반 기계·건설·인프라")

    if group == "배터리 및 전기 장비":
        if POWER_EQUIP_RE.search(f"{ksic} {prod}") or any(t in theme_set for t in ("전력설비", "전선")) or n_ind == "전기장비":
            if BATTERY_PRIMARY_RE.search(prod) and not re.search(r"(변압기|전선|배전반|차단기)", prod):
                return (sector, group, "2차전지")
            return (sector, group, "전력기기")
        return (sector, group, "2차전지")

    if group == "복합기업":
        return (sector, group, "지주사")

    if group == "자동차 및 부품":
        if n_ind == "자동차" or re.search(r"(승용차|완성차|상용차|버스\s*제조|트럭\s*제조)", prod):
            return (sector, group, "자동차")
        if PHYSICAL_AI_PRIMARY_RE.search(f"{name} {prod}"):
            return (sector, group, "피지컬 AI")
        return (sector, group, "자동차 부품")

    if group == "자유소비재":
        if n_ind == "화장품" or "#화장품" in etf_set or COSMETICS_RE.search(prod):
            return (sector, group, "화장품")
        return (sector, group, "가전·의류·유통·호텔/레저")

    if group == "제약 및 바이오":
        if n_ind == "생물공학" or BIO_PRIMARY_RE.search(prod):
            if TRADITIONAL_PHARMA_RE.search(prod) and n_ind == "제약" and not re.search(
                r"(바이오시밀러|CDMO|항체|ADC|플랫폼|유전자|세포치료)", prod
            ):
                return (sector, group, "제약")
            return (sector, group, "바이오")
        return (sector, group, "제약")

    # Industry groups without deeper split use the group name as sub_category
    return (sector, group, group)


def _evaluate_cross_cutting_tags(
    rec: UniverseRecord,
    *,
    krics_sector: str,
    krics_group: str,
    krics_sub: str,
    primary_tag: str,
    raw_themes: list[str],
    etf_tags: list[str],
    dart_tags: list[str],
) -> list[str]:
    """Evaluate all 8 Cross-Cutting / Policy / Global Theme tags independently."""
    code = rec.code
    name = rec.name.strip()
    prod = rec.products.strip()
    ksic = rec.ksic_industry.strip()
    hay = f"{name} {ksic} {prod}"
    theme_set = set(raw_themes)
    etf_set = set(etf_tags)
    dart_set = set(dart_tags)
    cross: list[str] = []

    def _add(tag: str) -> None:
        if tag != primary_tag and tag not in cross:
            cross.append(tag)

    # 1. #지주사 (Cross-Sector: 순수/사업/금융/에너지/제약 지주 포괄)
    is_holding = (
        krics_sub == "지주사"
        or code in PURE_CONGLOMERATE_HOLDINGS_CODES
        or any(sfx in name for sfx in ("지주", "홀딩스", "Holdings", "금융지주"))
        or name in ("KB금융", "SK스퀘어", "한미사이언스", "SK", "LG", "GS", "CJ", "LS", "두산", "한화", "효성", "DL", "BGF")
        or "지주사" in theme_set
        or "#지주사" in etf_set
        or HOLDING_PRODUCT_RE.search(prod) is not None
    )
    if is_holding:
        _add("#지주사")

    # 2. #상법개정 (Policy / Governance Theme: 지주사 + 금융 + 자동차 + 저PBR 자본재/소재/자산가치주)
    pbr = rec.pbr
    per = rec.per
    div_y = rec.div_yield
    is_profitable_or_div = (
        (per is not None and per > 0.0)
        or (div_y is not None and div_y >= 2.0)
        or rec.market_cap_100m >= 1500.0
    )
    has_valueup_theme = any(
        k in t
        for t in raw_themes
        for k in ("밸류업", "코리아 밸류업 지수")
    )
    is_commercial_act = (
        (is_holding and (pbr is None or pbr <= 1.5))
        or krics_group == "금융"
        or krics_sub == "자동차"
        or (
            krics_group in ("자본재", "소재", "유틸리티", "무역 및 물류", "기초화학")
            and pbr is not None
            and 0.0 < pbr <= 0.70
            and is_profitable_or_div
        )
        or (
            pbr is not None
            and 0.0 < pbr <= 0.55
            and is_profitable_or_div
        )
        or (
            ("#상법개정" in etf_set or has_valueup_theme)
            and pbr is not None
            and 0.0 < pbr <= 1.00
        )
        or "#상법개정" in dart_set
    )
    if is_commercial_act:
        _add("#상법개정")

    # 3. #피지컬AI (Cross-Tech: 로보틱스·자율주행·액추에이터·정밀센서·비전AI·디지털트윈)
    has_physical_ai_theme = "피지컬 AI/휴머노이드 로봇" in theme_set
    has_robot_theme = any(
        t in theme_set
        for t in (
            "피지컬 AI/휴머노이드 로봇",
            "로봇(산업용/협동로봇 등)",
            "자율주행차",
        )
    )
    is_physical_ai = (
        krics_sub == "피지컬 AI"
        or krics_sub == "자동차"
        or "#피지컬AI" in etf_set
        or code in PHYSICAL_AI_ANCHOR_CODES
        or (
            has_physical_ai_theme
            and code not in ("005930",)
        )
        or (
            krics_group in ("자동차 및 부품", "IT 소프트웨어", "IT 서비스", "자본재", "IT 하드웨어")
            and (has_robot_theme or PHYSICAL_AI_CROSS_RE.search(hay) is not None)
        )
        or (
            krics_sub in ("반도체", "반도체 소부장")
            and (has_robot_theme or PHYSICAL_AI_CROSS_RE.search(prod) is not None)
        )
        or "#피지컬AI" in dart_set
    )
    if is_physical_ai:
        _add("#피지컬AI")

    # 4. #AI_CapEx (Macro / Global CapEx: HBM·AI반도체·소부장, AI서버기판·MLCC·네트워크, 변압기·전력기기·원전)
    has_ai_capex_theme = any(
        t in theme_set
        for t in (
            "HBM(고대역폭메모리)",
            "CXL(컴퓨트익스프레스링크)",
            "소캠(SOCAMM)",
            "유리기판",
            "반도체 대표주(생산)",
            "전력설비",
            "전선",
            "원자력발전",
        )
    )
    is_ai_capex = (
        "#AI_CapEx" in etf_set
        or krics_sub == "전력기기"
        or (krics_sub in ("반도체", "반도체 소부장") and (has_ai_capex_theme or re.search(r"(HBM|AI|고대역폭|패키징|메모리|유리기판|CXL)", prod, re.I)))
        or (krics_group == "IT 하드웨어" and AI_CAPEX_HW_RE.search(hay) is not None)
        or (krics_group in ("자본재", "유틸리티") and "원자력발전" in theme_set)
        or "#AI_CapEx" in dart_set
    )
    if is_ai_capex:
        _add("#AI_CapEx")

    # 5. #데이터센터 (Cross-Infra: 클라우드·DC운영, 전력인프라·UPS, 공조/액침냉각, AI서버메모리·광통신)
    has_dc_theme = any(
        t in theme_set
        for t in ("클라우드 컴퓨팅", "전력설비", "전선", "콜드체인(저온 유통)")
    )
    is_datacenter = (
        krics_sub == "전력기기"
        or (krics_group == "IT 서비스" and (has_dc_theme or DATACENTER_RE.search(hay) is not None))
        or (krics_group in ("자본재", "IT 하드웨어", "IT 소프트웨어") and DATACENTER_RE.search(hay) is not None)
        or (code in ("005930", "000660"))
        or "#데이터센터" in dart_set
    )
    if is_datacenter:
        _add("#데이터센터")

    # 6. #우주 (Dual-Tagging: 발사체·위성·위성통신·우주항공부품 — 순수 우주/위성 기업 기준, 투자사 제외)
    has_space_theme = "우주항공산업(누리호/인공위성 등)" in theme_set
    is_space = (
        krics_sub == "우주"
        or has_space_theme
        or SPACE_PRIMARY_RE.search(hay) is not None
        or code in (SPACEX_ANCHOR_CODES - {"100790", "006800", "027360"})
        or "#우주" in dart_set
    )
    if is_space:
        _add("#우주")

    # 7. #방산 (Dual-Tagging: 지상·해양·항공 방위산업)
    has_defense_theme = "방위산업/전쟁 및 테러" in theme_set
    is_defense = (
        krics_sub == "방산"
        or "#방산" in etf_set
        or has_defense_theme
        or (krics_group in ("자본재", "IT 하드웨어", "소재") and DEFENSE_RE.search(prod) is not None)
        or "#방산" in dart_set
    )
    if is_defense:
        _add("#방산")

    # 8. #스페이스X (Global Value-Chain / Event Theme)
    is_spacex = (
        "스페이스X(SpaceX)" in theme_set
        or code in SPACEX_ANCHOR_CODES
        or SPACEX_RE.search(hay) is not None
        or "#스페이스X" in dart_set
    )
    if is_spacex:
        _add("#스페이스X")

    # 9. #에이전틱AI (Agentic AI: LLM·AI 에이전트·대화형 AI·AI 최적화 SW/플랫폼)
    is_agentic_ai = (
        code in AGENTIC_AI_ANCHOR_CODES
        or (
            krics_group in ("IT 소프트웨어", "IT 서비스", "콘텐츠", "통신서비스")
            and (
                "AI 챗봇(챗GPT 등)" in theme_set
                or AGENTIC_AI_RE.search(hay) is not None
            )
        )
        or "#에이전틱AI" in dart_set
    )
    if is_agentic_ai:
        _add("#에이전틱AI")

    # 10. #사이버보안 (Cybersecurity: 네트워크·클라우드·엔드포인트 보안, 제로트러스트, 양자암호)
    is_cybersecurity = (
        code in CYBERSECURITY_ANCHOR_CODES
        or (
            "보안주(정보)" in theme_set
            and krics_group in ("IT 소프트웨어", "IT 서비스", "IT 하드웨어", "기업서비스")
        )
        or (
            krics_group in ("IT 소프트웨어", "IT 서비스", "IT 하드웨어")
            and CYBERSECURITY_RE.search(hay) is not None
        )
        or "#사이버보안" in dart_set
    )
    if is_cybersecurity:
        _add("#사이버보안")

    # 11. #희토류 (Rare Earths: 희토류·희귀금속·페라이트·영구자석·대체재)
    is_rare_earth = (
        code in RARE_EARTH_ANCHOR_CODES
        or "희귀금속(희토류 등)" in theme_set
        or RARE_EARTH_RE.search(hay) is not None
        or "#희토류" in dart_set
    )
    if is_rare_earth:
        _add("#희토류")

    # 12. #미중갈등 (US-China Tensions: 희토류 수출통제, 대두/사료 보복관세)
    is_us_china = (
        code in US_CHINA_CONFLICT_ANCHOR_CODES
        or "희귀금속(희토류 등)" in theme_set
        or "콩/대두" in theme_set
        or "#미중갈등" in dart_set
    )
    if is_us_china:
        _add("#미중갈등")

    # 13. #한한령해제 (China Hallyu Ban Lifting: 면세점·카지노·여행·엔터·드라마·중국향 화장품)
    is_hallyu = (
        code in HALLYU_ANCHOR_CODES
        or (
            any(
                t in theme_set
                for t in ("면세점", "카지노", "여행", "엔터테인먼트", "영상콘텐츠", "영화", "음원/음반")
            )
            and krics_sector in ("소비재", "미디어·콘텐츠", "모빌리티")
        )
        or "#한한령해제" in dart_set
    )
    if is_hallyu:
        _add("#한한령해제")

    # 14. #조선기자재 (Shipbuilding Equipment: 선박엔진·LNG보냉재·피팅/밸브·블록·AM솔루션·선박전장)
    is_ship_equip = (
        code not in PURE_SHIPBUILDER_CODES
        and code != "474170"  # 루미르 (인공위성)
        and code != "034020"  # 두산에너빌리티 (원전·가스터빈)
        and (
            code in SHIPBUILDING_EQUIP_ANCHOR_CODES
            or "조선기자재" in theme_set
            or (
                krics_sub == "조선"
                and re.search(
                    r"(엔진|기자재|보냉재|관이음쇠|피팅|밸브|블록|데크하우스|크레인|조명|케이블|배관|단조|주강|형강|AM)",
                    prod,
                )
                is not None
            )
            or "#조선기자재" in dart_set
        )
    )
    if is_ship_equip:
        _add("#조선기자재")

    # 15. #원전 (Nuclear Power & SMR: 대형원전·SMR·설계/정비/시공·기자재·해체·핵융합)
    is_nuclear = (
        code in NUCLEAR_ANCHOR_CODES
        or "#원전" in etf_set
        or any(t in theme_set for t in ("원자력발전", "원자력발전소 해체", "핵융합에너지"))
        or NUCLEAR_RE.search(hay) is not None
        or "#원전" in dart_set
    )
    if is_nuclear:
        _add("#원전")

    # 16. 반도체 소부장 3축 세분화 (전공정/후공정 × 장비/소재/부품 × 증착/식각/노광/세정/패키징·본딩/테스트·검사)
    curated_semi = SEMICON_SOBUJANG_TAG_MAP.get(code)
    if curated_semi:
        for st in curated_semi:
            _add(st)
    elif krics_sub == "반도체 소부장":
        p_txt = f"{name} {prod} {ksic}"
        has_front = False
        has_back = False

        # Process-level inference from KRX-DESC products & Naver themes
        if re.search(r"(증착|CVD|ALD|PVD|PECVD|LPCVD|LP-CVD|전구체|어닐링|열처리|확산)", p_txt, re.I):
            _add("#증착")
            has_front = True
        if re.search(r"(식각|Etch|드라이\s*스트립|SiC|실리콘\s*링|포커스\s*링|쿼츠|석영|전극|식각액)", p_txt, re.I):
            _add("#식각")
            has_front = True
        if re.search(r"(노광|EUV|ArF|KrF|포토레지스트|감광|블랭크\s*마스크|펠리클|포토마스크)", p_txt, re.I):
            _add("#노광")
            has_front = True
        if re.search(r"(세정|클리닝|Cleaning|스크러버|Scrubber|칠러|Chiller|CMP|슬러리|케미컬|필터|배관|습도제어|코팅)", p_txt, re.I):
            _add("#세정")
            has_front = True
        if re.search(r"(패키징|패키지|OSAT|본더|본딩|리플로우|솔더볼|디스펜서|레이저|마커|마킹|다이싱|몰딩|리드프레임|PCB|기판|Substrate|유리기판)", p_txt, re.I):
            _add("#패키징·본딩")
            has_back = True
        if re.search(r"(테스트|테스터|소켓|리노핀|프로브\s*카드|Probe|핸들러|번인|Burn|검사|계측|광학|외관|비전|리페어)", p_txt, re.I):
            _add("#테스트·검사")
            has_back = True

        # Stage inference (fallback via Naver themes if process regex missed)
        if has_front:
            _add("#반도체전공정")
        if has_back:
            _add("#반도체후공정")
        if not has_front and not has_back:
            if "반도체 재료/부품" in theme_set:
                _add("#반도체전공정")
            elif re.search(r"(후공정|패키지|테스트)", p_txt):
                _add("#반도체후공정")
            else:
                _add("#반도체전공정")

        # Value-chain Type inference (장비 / 소재 / 부품)
        has_type = False
        if re.search(r"(장비|기계|시스템|System|테스터|핸들러|본더|마커|스크러버|칠러|어닐링|CVD|ALD|Etch|검사기)", p_txt, re.I) or "반도체 장비" in theme_set:
            _add("#반도체장비")
            has_type = True
        if re.search(r"(가스|케미컬|전구체|재료|소재|포토레지스트|감광|슬러리|블랭크\s*마스크|웨이퍼|실리콘\s*웨이퍼|특수가스)", p_txt, re.I):
            _add("#반도체소재")
            has_type = True
        if re.search(r"(부품|소모품|링|쿼츠|석영|세라믹|소켓|프로브|리드프레임|기판|PCB|전극|펠리클|히터|밸브|피팅|노즐|금형)", p_txt, re.I):
            _add("#반도체부품")
            has_type = True
        if not has_type:
            if "반도체 장비" in theme_set:
                _add("#반도체장비")
            elif "반도체 재료/부품" in theme_set:
                _add("#반도체부품")

    # 17. 객관적 제품 기반 교차 태그 (#메모리 / #태양광 / #디스플레이)
    #     ※ 온디바이스AI·시스템반도체 등 주관적 테마 묶음은 배제하고 실제 제품/장비 기준으로만 부여
    MEMORY_EQUIP_ANCHORS = {
        "005930", "000660",  # 삼성전자, SK하이닉스
        "042700", "089030", "222800", "092870", "253590", "003160",  # 한미반도체, 테크윙, 심텍, 엑시콘, 네오셈, 디아이
        "252990", "080580", "058470", "095340", "031980",            # 샘씨엔에스, 오킨스전자, 리노공업, ISC, 피에스케이홀딩스
        "240810", "084370", "095610", "064760", "166090",            # 원익IPS, 유진테크, 테스, 티씨케이, 하나머티리얼즈
    }
    if (
        code in MEMORY_EQUIP_ANCHORS
        or (
            krics_sub in ("반도체", "반도체 소부장")
            and re.search(r"(메모리|DRAM|NAND|HBM|DDR|SSD|Memory)", prod, re.I) is not None
        )
    ):
        _add("#메모리")

    if (
        re.search(r"(태양광|태양전지|솔라|Solar|폴리실리콘)", prod, re.I) is not None
        or "태양광에너지" in theme_set
        or code == "036930"  # 주성엔지니어링 (태양광 증착장비)
    ):
        _add("#태양광")

    if (
        krics_sub == "반도체 소부장"
        and re.search(r"(디스플레이|OLED|LCD|FPD|AMOLED|TFT)", prod, re.I) is not None
    ):
        _add("#디스플레이")

    # 18. #바이오실험 (연구·분석 자동화 장비 + 실험동물/영장류 + 비임상 CRO) & #오가노이드 (미니 장기·3D 바이오프린팅·NAMs)
    BIO_LAB_ANCHORS = {
        "468530",  # 프로티나 (단백질간 상호작용 분석)
        "494120",  # 큐리오시스 (라이브셀 이미징)
        "445680",  # 큐리옥스바이오시스템즈 (세포 전처리 자동화)
        "475960",  # 토모큐브 (홀로토모그래피 현미경)
        "068330",  # 일신바이오 (동결건조기/초저온냉동고)
        "038290",  # 마크로젠 (유전체 분석)
        "373110",  # 엑셀세라퓨틱스 (세포배양배지)
        # 비임상 CRO / 실험동물 / 영장류(원숭이)
        "002630",  # 오리엔트바이오 (실험동물·영장류 CRO)
        "086040",  # 바이오톡스텍 (안전성/유효성 비임상 CRO)
        "278650",  # HLB바이오스텝 (비임상 유효성/약리평가)
        "166480",  # 코아스템켐온 (비임상 CRO)
        "383930",  # 디티앤씨알오 (비임상/임상시험 대체 용역)
        "223250",  # 드림씨아이에스 (CRO)
    }
    if (
        code in BIO_LAB_ANCHORS
        or (
            krics_sector == "헬스케어"
            and re.search(
                r"(비임상|안전성평가|유효성평가|실험동물|영장류|세포\s*전처리|라이브셀|"
                r"홀로토모그래피|단백질간\s*상호작용|동결건조기|초저온|세포배양배지|유전체\s*분석|"
                r"임상시험\s*대체|바이오\s*분석|시판후조사대행)",
                prod,
                re.I,
            )
            is not None
        )
        or "#바이오실험" in dart_set
    ):
        _add("#바이오실험")

    ORGANOID_ANCHORS = {
        "476040",  # 오가노이드사이언스
        "475960",  # 토모큐브
        "498150",  # 엠비디
        "246710",  # 티앤알바이오팹
        "223250",  # 드림씨아이에스
        "217730",  # 강스템바이오텍
        "068330",  # 일신바이오
        "001060",  # JW중외제약
        "207940",  # 삼성바이오로직스
        "376900",  # 로킷헬스케어 (장기 재생 플랫폼)
    }
    if (
        code in ORGANOID_ANCHORS
        or "오가노이드" in theme_set
        or re.search(r"(오가노이드|미니\s*장기|3D\s*바이오프린팅|장기\s*재생\s*플랫폼)", prod, re.I) is not None
        or "#오가노이드" in dart_set
    ):
        _add("#오가노이드")

    return cross


def build_normalized_master(
    universe: dict[str, UniverseRecord],
    layer2: Layer2ThemeSignals,
    layer3: Layer3AuditOutput,
    rules: TaxonomyRules,
    overrides: dict[str, ManualOverrideEntry],
) -> dict[str, dict[str, Any]]:
    """Evaluate 100% of KRX stocks from scratch under KRICS v2.0.0 + 8 Cross-Cutting Tags."""
    shell_lower = [s.lower() for s in rules.shell_sectors]
    master: dict[str, dict[str, Any]] = {}

    for code, rec in sorted(universe.items()):
        override = overrides.get(code)
        raw_naver_themes = list(layer2.naver_themes_by_code.get(code, []))
        etf_tags = list(layer2.etf_tags_by_code.get(code, []))
        etf_sources = list(layer2.etf_sources_by_code.get(code, []))
        l3_tags = list(layer3.inferred_tags_by_code.get(code, []))
        dart_pivots = list(layer3.dart_pivots_by_code.get(code, []))

        # 1. Clean-slate KRICS Primary Taxonomy Evaluation
        krics_sector, krics_group, krics_sub = _resolve_krics_primary(
            rec,
            raw_themes=raw_naver_themes,
            etf_tags=etf_tags,
            rules=rules,
        )

        # Apply structural manual overrides before tag generation
        if override is not None:
            if override.override_krics_group and override.override_krics_group in rules.krics_industry_groups:
                krics_group = override.override_krics_group
                krics_sector = rules.krics_industry_groups[krics_group]["sector"]
            if override.override_krics_sector:
                krics_sector = override.override_krics_sector
            if override.override_krics_sub_category:
                krics_sub = override.override_krics_sub_category

        sector_tag = _ensure_hash(
            (rules.krics_sectors.get(krics_sector) or {}).get("tag") or krics_sector
        )
        group_tag = _ensure_hash(
            (rules.krics_industry_groups.get(krics_group) or {}).get("tag") or krics_group
        )
        sub_tag = rules.sub_category_tags.get(krics_sub) or group_tag

        primary_tag = sub_tag
        primary_tags = list(dict.fromkeys([t for t in (sub_tag, group_tag, sector_tag) if t]))
        primary_path = (
            f"{krics_sector} > {krics_group} > {krics_sub}"
            if krics_sub != krics_group
            else f"{krics_sector} > {krics_group}"
        )

        # 2. Independent Evaluation of 8 Cross-Cutting / Policy / Global Theme Tags
        cross_tags = _evaluate_cross_cutting_tags(
            rec,
            krics_sector=krics_sector,
            krics_group=krics_group,
            krics_sub=krics_sub,
            primary_tag=primary_tag,
            raw_themes=raw_naver_themes,
            etf_tags=etf_tags,
            dart_tags=l3_tags,
        )

        # Unified deduplicated tag list: [primary_tag, *cross_tags, group_tag, sector_tag]
        merged_tags = list(dict.fromkeys([primary_tag, *cross_tags, *primary_tags]))

        # 3. Non-destructive Manual Overrides (STRICT HIGHEST PRIORITY)
        has_manual_override = False
        user_note = ""
        if override is not None:
            has_manual_override = True
            user_note = override.note

            if override.lock_tags:
                merged_tags = list(dict.fromkeys(override.add_tags))
                cross_tags = [t for t in merged_tags if t in rules.cross_cutting_tags and t != primary_tag]
                if merged_tags:
                    primary_tag = merged_tags[0]
            else:
                remove_keys = {_norm_key(t) for t in override.remove_tags}
                cross_tags = [
                    t
                    for t in list(dict.fromkeys([*override.add_tags, *cross_tags]))
                    if _norm_key(t) not in remove_keys and _norm_key(t) != _norm_key(primary_tag)
                ]
                filtered_all = [t for t in merged_tags if _norm_key(t) not in remove_keys]
                merged_tags = list(
                    dict.fromkeys([primary_tag, *cross_tags, *override.add_tags, *filtered_all])
                )

            if override.pin_primary_tag:
                pinned = override.pin_primary_tag
                primary_tag = pinned
                cross_tags = [t for t in cross_tags if _norm_key(t) != _norm_key(pinned)]
                merged_tags = [pinned, *[t for t in merged_tags if _norm_key(t) != _norm_key(pinned)]]

        is_shell_sector = any(
            sh in f"{krics_group} {rec.naver_industry}".lower()
            for sh in shell_lower
        )

        sources = ["KRICS_V2", *rec.raw_sector_sources]
        if raw_naver_themes:
            sources.append("NAVER_THEME_SIGNAL")
        if etf_tags:
            sources.append("ETF_PDF")
        if l3_tags or dart_pivots:
            sources.append("DART_LLM_AUDIT")
        if has_manual_override:
            sources.append("MANUAL_OVERRIDE")

        master[code] = {
            "code": code,
            "name": rec.name,
            "market": rec.market,
            # New KRICS v2.0.0 Primary Hierarchy
            "krics_sector": krics_sector,
            "krics_industry_group": krics_group,
            "krics_sub_category": krics_sub,
            "primary_path": primary_path,
            "primary_tag": primary_tag,
            "primary_tags": primary_tags,
            "cross_tags": cross_tags,
            "tags": merged_tags,
            # Backward-compatible aliases (populated with KRICS values)
            "wics_sector": krics_sector,
            "wics_industry_group": krics_group,
            "naver_industry": rec.naver_industry,
            "ksic_industry": rec.ksic_industry,
            "products": rec.products[:160],
            "is_shell_sector": is_shell_sector,
            "raw_naver_themes": raw_naver_themes,
            "etf_sources": etf_sources,
            "dart_pivots": dart_pivots,
            "market_cap_100m": rec.market_cap_100m,
            "pbr": rec.pbr,
            "per": rec.per,
            "div_yield": rec.div_yield,
            "has_manual_override": has_manual_override,
            "manual_note": user_note,
            "sources": list(dict.fromkeys(sources)),
        }

    return master
