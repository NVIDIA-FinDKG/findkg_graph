# 기업 관계 그래프 적재

원본 CSV를 검증한 뒤 Neo4j에 적재하고, DB 전체를 원본과 다시 비교한다. 스키마와 결정 이유는 `schema_draft.md`에 있다.

## 파일

| 파일 | 역할 |
|---|---|
| `run.py` | 실행 진입점. 아래 파일들을 순서대로 호출 |
| `schema.py` | 관계 8종, 방향성 규칙, 관계 고유 기준, Batch 크기, 수집본 기대 수치 |
| `preprocess.py` | CSV 읽기, 자료형 변환 |
| `validate.py` | 적재 전 검증 (일반 검증 / 12월 수집본 전용 검증) |
| `load.py` | 제약조건 생성, 노드와 엣지 Batch 적재 |
| `verify.py` | 원본에서 기대값 생성, DB 전수 비교 |
| `mock/` | 테스트용 가상 데이터. 내용은 `mock/README.md` |
| `tests/` | `test_offline.py`(DB 불필요), `test_integration.py`(테스트 전용 DB 필요) |
| `neo4j/` | Docker 설정과 접속 정보 |
| `logs/` | 실행 기록 (자동 생성, Git 제외) |

적재에는 `data/Graph_data_neo4j/`의 `neo4j_nodes.csv`와 `neo4j_edges.csv`를 쓴다. 같은 폴더의 분리 파일 4개는 두 파일이 손상되지 않았는지 대조하는 데 쓰므로 지우지 않는다. `data/raw/Graph_data_neo4j/`는 받은 그대로의 원본이다.

CSV를 Excel에서 다시 저장하면 글자가 깨질 수 있다. 깨진 파일은 `check`에서 걸린다. S&P Capital IQ 라이선스 데이터이므로 Git과 외부 서비스에 올리지 않는다.

## 준비 (프로젝트 루트의 PowerShell에서)

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 실행 명령

DB 없이 할 수 있는 것:

```powershell
.venv\Scripts\python.exe -m pytest work/graph/tests -v
```

```powershell
.venv\Scripts\python.exe work/graph/run.py check
```

실제 적재 (코드 리뷰 이후. Docker Desktop을 켠 상태에서):

```powershell
docker compose -f work/graph/neo4j/docker-compose.yml up -d --wait
```

```powershell
.venv\Scripts\python.exe work/graph/run.py load --confirm-write
```

```powershell
.venv\Scripts\python.exe work/graph/run.py idempotency --confirm-write
```

| 명령 | 하는 일 | DB |
|---|---|---|
| `check` | 전처리, 사전 검증 | 접속 안 함 |
| `load` | 사전 검증, 제약조건, 노드, 엣지, 전수 검증 | 쓰기 |
| `verify` | 전수 검증만 | 읽기 |
| `idempotency` | 전수 검증, 재적재, 신규 생성 0건 확인과 전수 검증 | 쓰기 |

쓰는 명령은 `--confirm-write`가 없으면 실행되지 않는다. Batch 크기는 `--node-batch-size`, `--edge-batch-size`로 각각 바꾸며, 1 이상의 정수가 아니면 DB에 접속하기 전에 멈춘다. 검증에 실패하거나 원본을 읽지 못하면 종료 코드가 1, 명령이나 옵션이 잘못되면 2다.

`load`와 `idempotency`는 시작할 때 원본 CSV를 임시 폴더에 복사해 그 복사본만 읽는다. 실행 도중 원본이 바뀌어도 검증 기준이 흔들리지 않게 하기 위해서다. 복사본은 끝나면 지워진다. 실행 중에 창을 강제로 닫으면 `%TEMP%`에 `graph_source_`로 시작하는 폴더가 남을 수 있으니 직접 지운다.

`idempotency`를 실행하는 동안에는 다른 프로그램이 DB에 쓰지 않아야 한다.

검증 결과에서 `[실패]`만 판정에 쓰인다. `[진단]`(유형별 개수 차이, 방향 반전 의심)은 원인을 찾기 위한 참고 정보다.

## 통합 테스트 (테스트 전용 DB)

실제 DB와 컨테이너, 포트(7688), 저장 공간이 모두 다르다. 테스트 DB는 매 테스트 전에 비워지고, 컨테이너를 내리면 사라진다.

```powershell
docker compose -f work/graph/neo4j/docker-compose.test.yml up -d --wait
```

```powershell
$env:NEO4J_TEST_URI = "bolt://127.0.0.1:7688"; .venv\Scripts\python.exe -m pytest work/graph/tests/test_integration.py -v
```

```powershell
docker compose -f work/graph/neo4j/docker-compose.test.yml down
```

## 오류가 났을 때

한 Batch가 실패하면 그 Batch만 취소되고 적재가 멈춘다. 앞서 Commit한 Batch는 남는다. 로그에서 단계, Batch 번호, 원인을 확인한다.

**처음부터 다시 실행하면 되는 경우:** 적재 중단, 일반 속성(기업명, GICS, 국가, `found_on` 등) 수정. `MERGE`가 기존 데이터를 찾고 `SET`이 값을 고친다.

**전체 재구축이 필요한 경우:** `MERGE`는 옛 데이터를 지우지 않으므로 다시 실행해도 잘못된 데이터가 남는다.
- 기업 식별자(`exchange_ticker`) 변경
- 관계의 출발, 도착, 유형, 소분류 또는 방향 변경
- 원본에서 행이 삭제됨
- 저장된 데이터를 믿을 수 없음

이런 상태는 전수 검증에서 "초과"나 "전체 개수" 실패로 드러난다. DB를 자동으로 지우는 기능은 없다. 재구축은 내용을 확인한 뒤 사람이 직접 결정한다.

**전수 검증을 통과하기 전에는 그래프를 분석에 사용하지 않는다.**
