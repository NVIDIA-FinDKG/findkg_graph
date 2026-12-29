# Neo4j 통합 테스트 결과

2026-12-29 실행 · 팀원과 코드 리뷰용 · 대상은 `work/graph`

## 요약

- 통합 테스트 8개와 오프라인 테스트 94개가 모두 통과했고, 오류는 없었다.
- 적재와 검증에 쓰는 Cypher(사이퍼, Neo4j의 쿼리 언어)를 실제 Neo4j에서 처음 실행했고, 테스트한 범위에서 의도대로 동작했다.
- 가상 데이터만 사용했다. **실제 데이터는 아직 적재하지 않았고**, 실제 DB는 테스트 전후 모두 노드 0개, 관계 0개다.
- 테스트하면서 코드는 수정하지 않았다.

## 용어

| 용어 | 뜻 |
|---|---|
| 노드, 관계 | 그래프의 점과 선. 여기서는 기업과 기업 사이의 관계다. 관계는 엣지라고도 부른다 |
| 라벨 | 노드의 종류를 나타내는 이름. 기업 노드의 라벨은 `Company`다 |
| Batch(배치) | 한 번에 묶어서 처리하는 데이터 단위 |
| `MERGE`(머지) | 있으면 찾고, 없으면 만드는 Cypher 명령 |
| 고유 제약조건 | 같은 값을 가진 노드가 둘 생기지 않게 막는 규칙. 여기서는 `exchange_ticker`(거래소:티커)에 적용한다 |
| 멱등성 | 같은 작업을 여러 번 해도 결과가 같은 성질 |
| 전수 검증 | 일부 표본이 아니라 DB의 모든 노드와 관계를 원본 CSV와 비교하는 것 |
| tmpfs(템프에프에스) | 디스크가 아닌 메모리에만 두는 임시 저장 공간 |

## 테스트 환경

| 항목 | 값 |
|---|---|
| 실행 위치 | Windows 노트북 |
| Python | 3.13.5 (프로젝트 가상환경) |
| Python용 neo4j 패키지 | 6.4.1 |
| Neo4j | 5.26.35 (Docker) |
| 테스트 데이터 | `work/graph/mock/`의 가상 기업 10개, 관계 13개 |

실행 전에 코드 리뷰에서 나온 개선 사항 6개가 모두 코드에 들어 있는 것을 확인했다.

## 실제 DB와의 격리

통합 테스트는 매번 DB를 비우고 시작한다. 그래서 테스트 DB가 실제 DB와 분리된 것을 먼저 확인한 뒤 실행했다.

| | 테스트 DB | 실제 DB |
|---|---|---|
| 컨테이너 | `marketripple-neo4j-test` | `marketripple-neo4j` |
| 접속 포트 | 7688 | 7687 |
| `/data` 저장 위치 | tmpfs(메모리) | Docker 볼륨(디스크) |

두 DB는 네트워크와 DB 고유 ID도 서로 다르다. 테스트는 비밀번호 없이 접속하는데, 실제 DB는 그런 접속을 거부하는 것도 확인했다.

## 통합 테스트 결과

테스트 코드는 `work/graph/tests/test_integration.py`에 있다.

| 번호 | 확인한 동작 | 결과 |
|---|---|---|
| 1 | 적재 후 노드 10개와 관계 13개가 원본과 모두 일치한다 | 통과 |
| 2 | 같은 데이터를 다시 적재해도 새 노드와 관계가 생기지 않는다 | 통과 |
| 3 | 소분류만 다른 관계와 양방향 관계가 합쳐지지 않고, 여러 값을 묶은 소분류도 그대로 저장된다 | 통과 |
| 4 | 없는 기업을 참조하면 그 Batch만 취소되고 적재가 멈춘다. 앞 Batch는 남는다 | 통과 |
| 5 | `edge_id`가 바뀌면 관계가 늘지 않고 값만 갱신된다 | 통과 |
| 6 | 방향이 뒤집힌 관계를 전수 검증이 누락과 초과로 찾아낸다 | 통과 |
| 7 | 뒤바뀐 기업명 컬럼을 전수 검증이 속성 불일치로 찾아낸다 | 통과 |
| 8 | `Company`가 아닌 노드와 중복 관계를 전수 검증이 찾아낸다 | 통과 |

번호별 테스트 함수:

1. `test_load_and_full_verification`
2. `test_reload_is_idempotent`
3. `test_minor_direction_and_compound_are_preserved`
4. `test_missing_company_rolls_back_only_that_batch`
5. `test_changed_edge_id_updates_instead_of_duplicating`
6. `test_reversed_edge_in_db_fails_verification`
7. `test_wrong_property_mapping_in_db_fails_verification`
8. `test_other_label_and_duplicate_relation_fail_verification`

6~8번은 일부러 잘못된 데이터를 넣고, 검증이 이를 실패로 판정하는지 보는 테스트다. 고유 제약조건은 처음 만들 때와 다시 실행할 때 모두 정상이었다.

## 아직 확인하지 못한 것

- 실제 데이터 규모(관계 145,710개)의 적재 시간과 메모리 사용량
- `run.py load`와 `run.py idempotency` 명령을 실제 Neo4j에 연결한 전체 실행. 통합 테스트는 이 명령이 아니라 내부 함수를 직접 호출한다.

## 다시 실행하는 방법

Docker Desktop을 켜고 프로젝트 루트의 PowerShell에서 차례로 실행한다.

테스트 전용 DB 켜기:

```powershell
docker compose -f work/graph/neo4j/docker-compose.test.yml up -d --wait
```

통합 테스트 실행:

```powershell
$env:NEO4J_TEST_URI = "bolt://127.0.0.1:7688"; .venv\Scripts\python.exe -m pytest work/graph/tests/test_integration.py -v
```

테스트 전용 DB 끄기 (테스트 데이터도 함께 사라진다):

```powershell
docker compose -f work/graph/neo4j/docker-compose.test.yml down
```
