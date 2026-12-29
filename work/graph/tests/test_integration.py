"""격리된 테스트용 Neo4j가 필요한 통합 테스트.

환경변수 NEO4J_TEST_URI가 없으면 모두 건너뛴다. 각 테스트 전에 테스트 DB를 비우므로
실제 DB에 연결되지 않도록 7688 포트와 비밀번호 없는 접속만 허용한다.
"""
import os

import pytest
from neo4j import GraphDatabase

import load
import preprocess
import verify
from schema import GRAPH_DIR, has_failure

MOCK = GRAPH_DIR / "mock"
TEST_URI = "bolt://127.0.0.1:7688"
URI = os.environ.get("NEO4J_TEST_URI")

pytestmark = pytest.mark.skipif(not URI, reason="NEO4J_TEST_URI가 없어 통합 테스트를 건너뜀")


@pytest.fixture(scope="module")
def driver():
    if URI != TEST_URI:
        pytest.fail(f"테스트 DB는 {TEST_URI}만 허용함")
    with GraphDatabase.driver(URI, auth=None) as d:
        d.verify_connectivity()
        yield d


@pytest.fixture
def db(driver):
    driver.execute_query("MATCH (n) DETACH DELETE n")
    return driver


@pytest.fixture
def data():
    return preprocess.load_nodes(MOCK), preprocess.load_edges(MOCK)


def query(db, text, **params):
    return db.execute_query(text, **params).records


def failed(db):
    return {c.name for c in verify.verify_graph(db, *verify.read_expected(MOCK)) if not c.ok}


def test_load_and_full_verification(db, data):
    nodes, edges = load.load_graph(db, *data, node_batch_size=3, edge_batch_size=2)
    assert (nodes.processed, nodes.created) == (10, 10)
    assert (edges.processed, edges.created) == (13, 13)
    checks = verify.verify_graph(db, *verify.read_expected(MOCK))
    assert not has_failure(checks), checks


def test_reload_is_idempotent(db, data):
    load.load_graph(db, *data)
    expected = verify.read_expected(MOCK)
    assert not has_failure(verify.verify_graph(db, *expected))
    nodes, edges = load.load_graph(db, *data)
    checks = verify.check_nothing_created(nodes.created, edges.created) + verify.verify_graph(db, *expected)
    assert not has_failure(checks), checks


def test_minor_direction_and_compound_are_preserved(db, data):
    load.load_graph(db, *data)
    pair = "MATCH (:Company {exchange_ticker: $a})-[r:SUPPLY]->(:Company {exchange_ticker: $b}) RETURN r.relation_minor AS m"
    minors = {r["m"] for r in query(db, pair, a="MOCKB:FAB", b="MOCKA:CHIP")}
    assert minors == {"Supplier;Supplier (to distributor)", "Vendor"}
    assert len(query(db, pair, a="MOCKA:CHIP", b="MOCKA:PHON")) == 1
    assert len(query(db, pair, a="MOCKA:PHON", b="MOCKA:CHIP")) == 1


def test_missing_company_rolls_back_only_that_batch(db, data):
    nodes, edges = data
    supply = edges[edges["relation_type"] == "SUPPLY"].reset_index(drop=True)
    supply.loc[3, "target_id"] = "MOCKB:GHOST"  # Batch 크기 2에서 두 번째 Batch의 두 번째 행
    with pytest.raises(load.LoadError, match="엣지 Batch 2/3"):
        load.load_graph(db, nodes, supply, edge_batch_size=2)
    saved = {r["id"] for r in query(db, "MATCH ()-[r]->() RETURN r.edge_id AS id")}
    assert saved == set(supply["edge_id"][:2])  # 첫 Batch 유지, 두 번째는 정상 행까지 취소, 세 번째는 미실행
    assert query(db, "MATCH (n) RETURN count(n) AS n")[0]["n"] == 10  # GHOST 노드가 생기지 않음


def test_changed_edge_id_updates_instead_of_duplicating(db, data):
    nodes, edges = data
    load.load_graph(db, nodes, edges)
    changed = edges.assign(edge_id=["new" + i[3:] for i in edges["edge_id"]])
    assert load.load_graph(db, nodes, changed)[1].created == 0
    ids = {r["id"] for r in query(db, "MATCH ()-[r]->() RETURN r.edge_id AS id")}
    assert ids == set(changed["edge_id"])


def test_reversed_edge_in_db_fails_verification(db, data):
    nodes, edges = data
    row = edges.index[edges["relation_type"] == "FINANCING"][0]
    edges.loc[row, ["source_id", "target_id"]] = edges.loc[row, ["target_id", "source_id"]].tolist()
    load.load_graph(db, nodes, edges)
    assert failed(db) == {"엣지 누락", "엣지 초과"}


def test_wrong_property_mapping_in_db_fails_verification(db, data):
    nodes, edges = data
    swapped = nodes.rename(columns={"company_name": "company_name_raw", "company_name_raw": "company_name"})
    load.load_graph(db, swapped, edges)
    assert failed(db) == {"노드 속성 불일치"}


def test_other_label_and_duplicate_relation_fail_verification(db, data):
    load.load_graph(db, *data)
    query(db, "CREATE (:Memo)")
    query(db, "MATCH (s)-[r:FINANCING]->(t) WITH s, r, t LIMIT 1 CREATE (s)-[c:FINANCING]->(t) SET c = properties(r)")
    assert failed(db) == {"전체 노드 수", "엣지 중복"}
