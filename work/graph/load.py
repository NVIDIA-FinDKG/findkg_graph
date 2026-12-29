"""Neo4j 적재. 제약조건 생성 -> 노드 -> 엣지 순서로 진행한다."""
import logging
import math
import time
from dataclasses import dataclass

from schema import EDGE_BATCH_SIZE, NODE_BATCH_SIZE, RELATION_TYPES

log = logging.getLogger("graph.load")

# 제약조건 생성 exchange_ticker
CONSTRAINT_QUERY = """
CREATE CONSTRAINT company_exchange_ticker_unique IF NOT EXISTS
FOR (c:Company) REQUIRE c.exchange_ticker IS UNIQUE
"""

# 기업 노드 생성 쿼리
NODE_QUERY = """
UNWIND $rows AS row
MERGE (c:Company {exchange_ticker: row.exchange_ticker})
SET c.ciq_id = row.ciq_id,
    c.company_name = row.company_name,
    c.company_name_raw = row.company_name_raw,
    c.is_sp500 = row.is_sp500,
    c.gics_sector = row.gics_sector,
    c.gics_industry = row.gics_industry,
    c.country = row.country
RETURN count(c) AS processed
"""

# 양 끝 기업은 MATCH로 찾기만 한다
EDGE_QUERY = """
UNWIND $rows AS row
MATCH (s:Company {exchange_ticker: row.source_id})
MATCH (t:Company {exchange_ticker: row.target_id})
MERGE (s)-[r:%s {relation_minor: row.relation_minor}]->(t) 
SET r.edge_id = row.edge_id,
    r.latest_src_year = row.latest_src_year,
    r.found_on = row.found_on
RETURN count(r) AS processed
"""


class LoadError(RuntimeError):
    """적재 중단. 이전 Batch의 Commit은 DB에 남아 있다."""


class CountMismatch(RuntimeError):
    """입력 건수와 처리 건수가 다름."""


@dataclass
class LoadResult:
    processed: int = 0
    created: int = 0
    seconds: float = 0.0


def edge_query(relation_type):
    # 관계 유형은 $파라미터 대신 쿼리 문자열에 넣으므로, 허용된 8종만 통과시킨다.
    if relation_type not in RELATION_TYPES:
        raise ValueError(f"허용되지 않은 관계 유형: {relation_type!r}")
    return EDGE_QUERY % relation_type


def write_batch(tx, query, rows):
    """Transaction 콜백. 여기서 예외가 나면 드라이버가 이 Batch 전체를 Rollback한다."""
    result = tx.run(query, rows=rows) # 실제 DB 적재
    processed = result.single()["processed"] # Cypher가 반환한 처리 건수 조회
    counters = result.consume().counters # 실제 DB 변경 통계 조회
    if processed != len(rows): # 입력 건수와 처리 건수 비교 진행 (검증)
        raise CountMismatch(f"입력 {len(rows)}건, 처리 {processed}건")
    return processed, counters.nodes_created + counters.relationships_created


def run_batches(session, stage, batches):
    """batches: (설명, 쿼리, 행 목록)의 목록. Batch 하나가 Transaction 하나다."""
    total, started = LoadResult(), time.perf_counter()
    for number, (label, query, rows) in enumerate(batches, start=1):
        batch_started = time.perf_counter()
        try:
            processed, created = session.execute_write(write_batch, query, rows)
        except Exception as error:
            log.error("적재 중단 | 단계=%s | Batch=%d/%d (%s) | 원인=%s: %s",
                      stage, number, len(batches), label, type(error).__name__, error)
            raise LoadError(f"{stage} Batch {number}/{len(batches)} ({label}) 실패: {error}") from error
        total.processed += processed
        total.created += created
        log.info("%s %d/%d (%s) | 처리 %d | 신규 %d | %.2f초",
                 stage, number, len(batches), label, processed, created, time.perf_counter() - batch_started)
    total.seconds = time.perf_counter() - started
    log.info("%s 완료 | 처리 %d | 신규 %d | %.1f초", stage, total.processed, total.created, total.seconds)
    return total


def split_rows(df, size):
    if size < 1:
        raise ValueError("Batch 크기는 1 이상이어야 함")
    # to_dict는 numpy 값을 드라이버가 받을 수 있는 Python 기본 자료형으로 바꿔 준다.
    rows = df.to_dict("records")
    return [rows[i * size:(i + 1) * size] for i in range(math.ceil(len(rows) / size))]


def node_batches(nodes, size=NODE_BATCH_SIZE):
    return [("Company", NODE_QUERY, rows) for rows in split_rows(nodes, size)]


def edge_batches(edges, size=EDGE_BATCH_SIZE):
    """관계 유형별로 나눈 뒤 Batch로 자른다. 한 Batch에는 한 가지 유형만 들어간다."""
    unknown = set(edges["relation_type"]) - set(RELATION_TYPES)
    if unknown:
        raise ValueError(f"허용되지 않은 관계 유형: {sorted(unknown)}")
    return [
        (rel_type, edge_query(rel_type), rows)
        for rel_type in RELATION_TYPES
        for rows in split_rows(edges[edges["relation_type"] == rel_type], size)
    ]

# 전체 적재 순서 관리
def load_graph(driver, nodes, edges, node_batch_size=NODE_BATCH_SIZE, edge_batch_size=EDGE_BATCH_SIZE):
    """검증을 통과한 데이터를 적재하고 (노드 결과, 엣지 결과)를 돌려준다."""
    with driver.session() as session:
        try:
            session.run(CONSTRAINT_QUERY).consume()
        except Exception as error:
            log.error("적재 중단 | 단계=제약조건 | 원인=%s: %s", type(error).__name__, error)
            raise LoadError(f"제약조건 생성 실패: {error}") from error
        node_result = run_batches(session, "노드", node_batches(nodes, node_batch_size))
        edge_result = run_batches(session, "엣지", edge_batches(edges, edge_batch_size))
    log.info("전체 적재 시간 %.1f초", node_result.seconds + edge_result.seconds)
    return node_result, edge_result
