# findkg_graph

기업 사이의 공급, 경쟁, 제휴 같은 관계를 Neo4j(그래프 데이터베이스)에 적재하고, 원본 데이터와 똑같이 저장됐는지 검증하는 코드다.

## 현재 상태 (2026-12-29)

- 적재와 검증 코드를 구현했고, 가상 데이터를 쓰는 테스트가 모두 통과했다. ([테스트 결과](docs/neo4j_integration_test_2026-12-29.md))
- **실제 데이터는 아직 Neo4j에 적재하지 않았다.**

## 그래프 구조

| 구성 | 내용 |
|---|---|
| 노드 | `Company`(기업) 1종. `exchange_ticker`(거래소:티커)로 구분한다 |
| 방향이 있는 관계 | `SUPPLY`(공급), `FINANCING`(금융), `LEASING`(임대), `LICENSING`(라이선스), `SERVICES`(서비스), `CORPORATE_SERVICES`(기업 지원 서비스) |
| 방향이 없는 관계 | `COMPETITION`(경쟁), `PARTNERSHIP`(제휴) |

속성과 설계 이유는 [스키마 문서](work/graph/schema_draft.md)에 있다.

## 폴더

| 위치 | 내용 |
|---|---|
| [`work/graph/`](work/graph/README.md) | 적재와 검증 코드, 실행 방법 |
| [`work/graph/mock/`](work/graph/mock/README.md) | 테스트용 가상 데이터 |
| `work/graph/tests/` | 테스트 코드 |
| [`work/graph/neo4j/`](work/graph/neo4j/README.md) | Neo4j Docker 설정 |
| `docs/` | 테스트 결과 |

## 빠른 시작

실제 데이터와 DB 없이 코드가 동작하는지 확인하는 방법이다. Python 3.13에서 확인했다. 저장소 폴더의 PowerShell에서 차례로 실행한다.

```powershell
python -m venv .venv
```

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

```powershell
.venv\Scripts\python.exe -m pytest work/graph/tests -v
```

94개가 통과하고 8개는 건너뛰면 정상이다. 건너뛴 8개는 테스트 전용 Neo4j가 필요한 통합 테스트다.

Neo4j를 켜고 실제 데이터를 적재하는 방법은 [`work/graph/README.md`](work/graph/README.md)에 있다.

## 데이터

실제 기업 데이터는 S&P Capital IQ 라이선스 데이터라 **이 저장소에 없다.** 따로 받아 `data/Graph_data_neo4j/`에 넣어야 하며, Git에 올리면 안 된다.
