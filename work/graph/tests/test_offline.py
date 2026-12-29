"""DB 없이 실행하는 테스트."""
import logging
import shutil
from contextlib import contextmanager
from types import SimpleNamespace

import pandas as pd
import pytest

import load
import preprocess
import run
import verify
from schema import (
    DIRECTED_TYPES, GRAPH_DIR, RELATION_TYPES, SNAPSHOT, SYMMETRIC_TYPES, SourceError, format_checks, has_failure,
)
from validate import _matches_split, validate, validate_snapshot

MOCK = GRAPH_DIR / "mock"
INVALID = pd.read_csv(MOCK / "invalid_edges.csv", dtype=str, na_filter=False)


@pytest.fixture
def nodes():
    return preprocess.load_nodes(MOCK)


@pytest.fixture
def edges():
    return preprocess.load_edges(MOCK)


@pytest.fixture
def mock_copy(tmp_path):
    for name in ("neo4j_nodes.csv", "neo4j_edges.csv"):
        shutil.copy(MOCK / name, tmp_path)
    return tmp_path


def replace(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def failed(checks):
    return [c.name for c in checks if not c.ok and c.level == "error"]


# ---------- 전처리 ----------

def test_types_and_original_text(nodes, edges):
    assert len(nodes) == 10
    assert nodes["is_sp500"].tolist() == [True] * 4 + [False] * 6
    assert "MOCKB:NA" in set(nodes["exchange_ticker"])
    assert "0900000010" in set(nodes["ciq_id"])  # 앞의 0이 사라지지 않음
    assert "Supplier;Supplier (to distributor)" in set(edges["relation_minor"])
    assert edges["latest_src_year"].iloc[0] == 2026


@pytest.mark.parametrize("name, old, new, message", [
    ("neo4j_nodes.csv", "Inc.,true", "Inc.,TRUE", "is_sp500"),
    ("neo4j_nodes.csv", "Inc.,true", "Inc.,", "is_sp500"),
    ("neo4j_edges.csv", ",2026,", ",2026.0,", "latest_src_year"),
    ("neo4j_edges.csv", ",2026,", ",,", "latest_src_year"),
    ("neo4j_edges.csv", "found_on", "foundon", "필수 컬럼"),
    ("neo4j_nodes.csv", "country", "nation", "필수 컬럼"),
])
def test_bad_source_is_reported(mock_copy, name, old, new, message):
    replace(mock_copy / name, old, new)
    with pytest.raises(preprocess.PreprocessError, match=message):
        preprocess.load_nodes(mock_copy)
        preprocess.load_edges(mock_copy)


def test_non_utf8_file_is_reported(mock_copy):
    path = mock_copy / "neo4j_nodes.csv"
    path.write_bytes(path.read_text(encoding="utf-8").replace("Mock Land", "Mock 랜드").encode("cp949"))
    with pytest.raises(preprocess.PreprocessError, match="UTF-8이 아님"):
        preprocess.load_nodes(mock_copy)


# ---------- 사전 검증 ----------

@pytest.mark.parametrize("old, new, same", [
    ("A:1", "A:1", True), ("Café", "Caf?", False), ("A:1", "A:9", False), ("B:2,Bar,true\n", "", False),
])
def test_merged_file_is_compared_with_split_files(tmp_path, old, new, same):
    (tmp_path / "left.csv").write_text("id,name\nA:1,Café\nB:2,Bar\n", encoding="utf-8")
    (tmp_path / "right.csv").write_text("node_id,flag\nA:1,true\nB:2,true\n", encoding="utf-8")
    merged = "id,name,flag\nA:1,Café,true\nB:2,Bar,true\n".replace(old, new)
    (tmp_path / "merged.csv").write_text(merged, encoding="utf-8")
    assert _matches_split(tmp_path, "merged.csv", "left.csv", "right.csv", "id", "node_id") is same


def test_duplicate_company_is_detected(nodes, edges):
    bad = pd.concat([nodes, nodes.iloc[[0]].assign(ciq_id="1")], ignore_index=True)
    assert failed(validate(bad, edges)) == ["exchange_ticker 중복"]


def test_valid_mock_passes(nodes, edges):
    checks = validate(nodes, edges)
    assert not has_failure(checks)
    isolated = next(c for c in checks if c.name == "고립 노드")
    assert not isolated.ok and "MOCKB:LONE" in isolated.detail  # 경고만 하고 통과


@pytest.mark.parametrize("row", INVALID.to_dict("records"), ids=INVALID["case"])
def test_each_invalid_edge_is_detected(nodes, edges, row):
    case = row.pop("case")
    bad = pd.concat([edges, pd.DataFrame([row]).astype({"latest_src_year": "int64"})], ignore_index=True)
    assert failed(validate(nodes, bad)) == [case]


def test_blank_value_is_detected(nodes, edges):
    nodes.loc[0, "country"] = "  "
    assert failed(validate(nodes, edges)) == ["노드 결측 및 빈 문자열이 있는 컬럼"]


def test_duplicate_ciq_id_warns_in_general_but_fails_in_snapshot(nodes, edges, monkeypatch):
    monkeypatch.setattr("validate._matches_split", lambda *_: True)  # Mock에는 분리 파일이 없음
    assert "수집본 ciq_id 중복" not in failed(validate_snapshot(nodes, edges, MOCK))
    nodes.loc[1, "ciq_id"] = nodes.loc[2, "ciq_id"]
    checks = validate(nodes, edges)
    assert not has_failure(checks) and "[경고] ciq_id 중복: 1건" in format_checks(checks)
    assert "수집본 ciq_id 중복" in failed(validate_snapshot(nodes, edges, MOCK))


def test_direction_rule_covers_all_types():
    assert set(DIRECTED_TYPES).isdisjoint(SYMMETRIC_TYPES)
    assert len(RELATION_TYPES) == 8 and set(RELATION_TYPES) == set(SNAPSHOT["by_type"])
    assert sum(SNAPSHOT["by_type"].values()) == SNAPSHOT["edges"]


# ---------- 적재 로직 (가짜 Transaction) ----------

class FakeSession:
    """DB 대신 쿼리와 입력을 기록한다. missing번째 Batch에서는 한 건을 덜 처리한 것처럼 답한다."""

    def __init__(self, missing=None):
        self.missing, self.calls, self.committed = missing, [], 0

    def execute_write(self, work, *args):
        value = work(self, *args)  # 예외가 나면 아래 Commit에 도달하지 않음
        self.committed += 1
        return value

    def run(self, query, rows):
        self.calls.append((query, rows))
        processed = len(rows) - (len(self.calls) == self.missing)
        counters = SimpleNamespace(nodes_created=0, relationships_created=1)
        return SimpleNamespace(
            single=lambda: {"processed": processed}, consume=lambda: SimpleNamespace(counters=counters)
        )


def test_batches_keep_every_row_and_plain_types(nodes, edges):
    node_rows = [r for _, _, rows in load.node_batches(nodes, 3) for r in rows]
    assert node_rows == nodes.to_dict("records")
    assert [len(rows) for _, _, rows in load.node_batches(nodes, 3)] == [3, 3, 3, 1]
    batches = load.edge_batches(edges, 2)
    assert sorted(r["edge_id"] for _, _, rows in batches for r in rows) == sorted(edges["edge_id"])
    assert all(r["relation_type"] == label for label, _, rows in batches for r in rows)
    assert type(node_rows[0]["is_sp500"]) is bool
    assert type(batches[0][2][0]["latest_src_year"]) is int


def test_processed_and_created_are_separate(edges):
    result = load.run_batches(FakeSession(), "엣지", load.edge_batches(edges, 1000))
    assert (result.processed, result.created) == (13, 8)  # 유형 8개 = Batch 8개


def test_count_mismatch_rolls_back_and_stops(nodes, caplog):
    session = FakeSession(missing=2)
    with pytest.raises(load.LoadError, match="노드 Batch 2/4") as error:
        load.run_batches(session, "노드", load.node_batches(nodes, 3))
    assert isinstance(error.value.__cause__, load.CountMismatch)
    assert session.committed == 1 and len(session.calls) == 2  # 첫 Batch만 Commit, 3번째는 시도하지 않음
    assert "입력 3건, 처리 2건" in caplog.text


def test_edge_query_rules():
    query = load.edge_query("SUPPLY")
    assert "MERGE (s)-[r:SUPPLY {relation_minor: row.relation_minor}]->(t)" in query
    assert "MERGE (s:" not in query and "MERGE (t:" not in query
    with pytest.raises(ValueError):
        load.edge_query("SUPPLY]->() DETACH DELETE s //")


# ---------- 적재 후 검증 로직 ----------

def loaded_nodes(nodes):
    return [(r["exchange_ticker"], r) for r in nodes.to_dict("records")]


def loaded_edges(edges):
    """load.py의 EDGE_QUERY가 저장할 결과를 흉내 낸다."""
    return [
        ((r["source_id"], r["target_id"], r["relation_type"], r["relation_minor"]),
         {k: r[k] for k in ("edge_id", "relation_minor", "latest_src_year", "found_on")})
        for r in edges.to_dict("records")
    ]


def test_correct_load_passes_verification(nodes, edges):
    assert not failed(verify.compare("노드", verify.expected_nodes(MOCK), loaded_nodes(nodes))[0])
    assert not failed(verify.compare_edges(verify.expected_edges(MOCK), loaded_edges(edges)))


def test_reversed_edge_fails(edges):
    rows = loaded_edges(edges)
    (s, t, rel, minor), props = rows[6]
    rows[6] = ((t, s, rel, minor), props)
    assert failed(verify.compare_edges(verify.expected_edges(MOCK), rows)) == ["엣지 누락", "엣지 초과"]


def test_swapped_property_mapping_fails(nodes):
    swapped = nodes.rename(columns={"company_name": "company_name_raw", "company_name_raw": "company_name"})
    assert failed(verify.compare("노드", verify.expected_nodes(MOCK), loaded_nodes(swapped))[0]) == ["노드 속성 불일치"]


@pytest.mark.parametrize("change", [{"latest_src_year": "2026"}, {"found_on": "src_page"}, {"extra": 1}])
def test_wrong_edge_property_fails(edges, change):
    rows = loaded_edges(edges)
    rows[0][1].update(change)
    assert failed(verify.compare_edges(verify.expected_edges(MOCK), rows)) == ["엣지 속성 불일치"]


def test_missing_and_duplicate_edges_fail(edges):
    rows = loaded_edges(edges)
    rows[0] = rows[1]
    assert failed(verify.compare_edges(verify.expected_edges(MOCK), rows)) == ["엣지 누락", "엣지 중복"]


def test_preprocessing_bug_is_caught(nodes):
    """전처리가 true/false를 뒤집는 오류를 내도 독립 기대값이 잡아낸다."""
    nodes["is_sp500"] = ~nodes["is_sp500"]
    assert failed(verify.compare("노드", verify.expected_nodes(MOCK), loaded_nodes(nodes))[0]) == ["노드 속성 불일치"]


def detail(checks, name):
    return next(c.detail for c in checks if c.name.startswith(name))


def test_every_single_property_change_fails(nodes, edges):
    """표본이 아니라 전체를 비교하므로 어느 한 건이 바뀌어도 실패한다."""
    expected_n, expected_e = verify.read_expected(MOCK)
    for i in range(len(nodes)):
        rows = loaded_nodes(nodes)
        rows[i][1]["country"] = "changed"
        assert failed(verify.compare("노드", expected_n, rows)[0]) == ["노드 속성 불일치"]
    for i in range(len(edges)):
        rows = loaded_edges(edges)
        rows[i][1]["edge_id"] = "changed"
        assert failed(verify.compare_edges(expected_e, rows)) == ["엣지 속성 불일치"]


def test_diagnostics_explain_but_do_not_judge(edges):
    expected = verify.expected_edges(MOCK)
    checks = verify.compare_edges(expected, loaded_edges(edges))
    assert detail(checks, "원본 대비 유형별 차이") == "없음"
    assert detail(checks, "방향 반전 의심") == "0건"

    rows = loaded_edges(edges)
    (s, t, rel, minor), props = rows[6]
    rows[6] = ((t, s, rel, minor), props)
    checks = verify.compare_edges(expected, rows)
    assert detail(checks, "방향 반전 의심").startswith("1건")
    assert detail(checks, "원본 대비 유형별 차이") == "없음"  # 개수는 같으므로 누락과 초과로만 드러남
    diagnostics = [c for c in checks if c.level == "info"]
    assert not has_failure(diagnostics) and format_checks(diagnostics).count("[진단]") == 4


def test_changed_type_and_duplicates_are_counted(edges):
    expected = verify.expected_edges(MOCK)
    rows = loaded_edges(edges)
    i = next(i for i, (key, _) in enumerate(rows) if key[2] == "FINANCING")
    (s, t, _, minor), props = rows[i]
    rows[i] = ((s, t, "LEASING", minor), props)
    checks = verify.compare_edges(expected, rows)
    assert failed(checks) == ["엣지 누락", "엣지 초과"]
    assert detail(checks, "원본 대비 유형별 차이") == "{'FINANCING': '-1', 'LEASING': '+1'}"

    rows = loaded_edges(edges)
    rows[i] = next(r for r in rows if r[0][2] == "SUPPLY")  # 중복 1건과 누락 1건이 서로 상쇄되어 전체 수는 같음
    checks = verify.compare_edges(expected, rows)
    assert failed(checks) == ["엣지 누락", "엣지 중복"]
    assert detail(checks, "전체 엣지 수") == "DB 13, 원본 13"
    assert detail(checks, "원본 대비 유형별 차이") == "{'FINANCING': '-1', 'SUPPLY': '+1'}"


# ---------- 원본 읽기 오류와 중복 키 ----------

@pytest.mark.parametrize("name, read", [
    ("neo4j_nodes.csv", verify.expected_nodes), ("neo4j_edges.csv", verify.expected_edges),
])
@pytest.mark.parametrize("same_props", [True, False])
def test_duplicate_source_key_is_rejected(mock_copy, name, read, same_props):
    path = mock_copy / name
    df = pd.read_csv(path, dtype=str, na_filter=False)
    last = df.iloc[[0]] if same_props else df.iloc[[0]].assign(**{"ciq_id" if "ciq_id" in df else "edge_id": "other"})
    pd.concat([df, last]).to_csv(path, index=False, encoding="utf-8")
    with pytest.raises(SourceError) as error:
        read(mock_copy)
    message = str(error.value)
    assert name in message and f"{len(df) + 2}행" in message
    assert df.iloc[0]["exchange_ticker" if "exchange_ticker" in df else "source_id"] in message


def test_edges_differing_only_in_minor_are_kept():
    pairs = [key[:3] for key in verify.expected_edges(MOCK)]
    assert len(pairs) == 13 and len(set(pairs)) < 13


def make_unreadable(path, problem):
    if problem == "missing":
        path.unlink()
    else:
        path.write_bytes(path.read_bytes() + "깨진 글자".encode("cp949"))  # 마지막 줄에서야 오류가 남


UNREADABLE = pytest.mark.parametrize("problem, reason", [("missing", "파일 없음"), ("encoding", "UTF-8이 아님")])


@UNREADABLE
@pytest.mark.parametrize("read, name", [
    (preprocess.load_nodes, "neo4j_nodes.csv"), (preprocess.load_edges, "neo4j_edges.csv"),
    (verify.expected_nodes, "neo4j_nodes.csv"), (verify.expected_edges, "neo4j_edges.csv"),
])
def test_unreadable_source_names_file_and_reason(mock_copy, read, name, problem, reason):
    make_unreadable(mock_copy / name, problem)
    with pytest.raises(SourceError, match=f"{name}: {reason}"):
        read(mock_copy)


@UNREADABLE
@pytest.mark.parametrize("name", ["merged.csv", "left.csv", "right.csv"])
def test_unreadable_split_file_names_file_and_reason(tmp_path, name, problem, reason):
    for file in ("merged.csv", "left.csv", "right.csv"):
        (tmp_path / file).write_text("id,name\nA:1,x\n", encoding="utf-8")
    make_unreadable(tmp_path / name, problem)
    with pytest.raises(SourceError, match=f"{name}: {reason}"):
        _matches_split(tmp_path, "merged.csv", "left.csv", "right.csv", "id", "id")


# ---------- 명령 실행 (가짜 DB) ----------

class FakeDB:
    """verify.py의 조회에만 답하는 가짜 DB. 처음에는 Mock이 올바르게 적재된 상태다."""

    def __init__(self):
        self.nodes = loaded_nodes(preprocess.load_nodes(MOCK))
        self.edges = loaded_edges(preprocess.load_edges(MOCK))
        self.other_nodes = 0

    @contextmanager
    def session(self, **_):
        yield self

    def run(self, query):
        if "SHOW CONSTRAINTS" in query:
            return [{"type": "UNIQUENESS", "labels": ["Company"], "properties": ["exchange_ticker"]}]
        if "count(n)" in query:
            return SimpleNamespace(single=lambda: {"n": len(self.nodes) + self.other_nodes})
        if "(c:Company)" in query:
            return [{"id": key, "props": props} for key, props in self.nodes]
        assert "MATCH (s)-[r]->(t)" in query
        return [{"source": k[0], "target": k[1], "type": k[2], "props": props} for k, props in self.edges]


@pytest.fixture
def app(mock_copy, monkeypatch, caplog):
    """run.py를 Mock 원본과 가짜 DB에 연결한다. loads와 connects로 호출 횟수를 센다."""
    caplog.set_level(logging.INFO)
    for name in run.SOURCE_FILES:
        (mock_copy / name).touch()  # 분리 파일은 복사만 되면 됨. 내용 대조는 아래에서 끈다.
    state = SimpleNamespace(db=FakeDB(), dir=mock_copy, loads=0, connects=0, created=(0, 0), during_load=lambda: None)

    @contextmanager
    def connect():
        state.connects += 1
        yield state.db

    def load_graph(*_):
        state.loads += 1
        state.during_load()
        return tuple(load.LoadResult(created=n) for n in state.created)

    def call(*args):
        monkeypatch.setattr("sys.argv", ["run.py", *args])
        return run.cli()

    monkeypatch.setattr(run, "DATA_DIR", mock_copy)
    monkeypatch.setattr(run, "connect", connect)
    monkeypatch.setattr(run, "load_graph", load_graph)
    monkeypatch.setattr(run, "setup_logging", lambda command: None)
    monkeypatch.setattr(run, "validate_snapshot", lambda *_: [])
    state.call = call
    return state


@pytest.mark.parametrize("command, connects, loads", [("check", 0, 0), ("verify", 1, 0), ("load", 1, 1), ("idempotency", 1, 1)])
def test_each_command_does_only_its_own_work(app, command, connects, loads):
    assert app.call(command, "--confirm-write") == 0
    assert (app.connects, app.loads) == (connects, loads)


@pytest.mark.parametrize("command", ["load", "idempotency"])
def test_write_commands_need_confirmation(app, command):
    with pytest.raises(SystemExit) as stop:
        app.call(command)
    assert stop.value.code != 0 and (app.connects, app.loads) == (0, 0)


def test_command_without_branch_never_writes(app, monkeypatch, capsys):
    monkeypatch.setattr(run, "COMMANDS", (*run.COMMANDS, "export"))
    with pytest.raises(SystemExit) as stop:
        app.call("export", "--confirm-write")
    assert stop.value.code != 0 and (app.connects, app.loads) == (0, 0)
    assert "정의되지 않은 명령" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["load", "idempotency"])
@pytest.mark.parametrize("option", ["--node-batch-size", "--edge-batch-size"])
@pytest.mark.parametrize("value", ["0", "-1", "1.5"])
def test_bad_batch_size_stops_before_connecting(app, command, option, value):
    with pytest.raises(SystemExit) as stop:
        app.call(command, "--confirm-write", option, value)
    assert stop.value.code != 0 and (app.connects, app.loads) == (0, 0)


def test_batch_size_one_is_allowed(app):
    assert app.call("load", "--confirm-write", "--node-batch-size", "1", "--edge-batch-size", "1") == 0


@pytest.mark.parametrize("command", ["check", "verify", "load", "idempotency"])
@UNREADABLE
def test_unreadable_source_exits_with_failure(app, caplog, command, problem, reason):
    make_unreadable(app.dir / "neo4j_edges.csv", problem)
    assert app.call(command, "--confirm-write") == 1
    assert "neo4j_edges.csv" in caplog.text and app.loads == 0


def test_verify_alone_rejects_duplicate_source_rows(app, caplog):
    path = app.dir / "neo4j_edges.csv"
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join([*lines, lines[1]]) + "\n", encoding="utf-8")
    assert app.call("verify") == 1
    assert "키 중복" in caplog.text


def test_verify_detects_node_with_other_label(app, caplog):
    app.db.other_nodes = 1
    assert app.call("verify") == 1
    assert "[실패] 전체 노드 수: DB 11, 원본 10" in caplog.text


def test_idempotency_does_not_write_when_graph_is_already_wrong(app):
    app.db.nodes[0][1]["country"] = "changed"
    assert app.call("idempotency", "--confirm-write") == 1
    assert app.loads == 0


@pytest.mark.parametrize("kind", ["nodes", "edges"])
def test_idempotency_detects_one_changed_property(app, caplog, kind):
    app.during_load = lambda: getattr(app.db, kind)[-1][1].update(ciq_id="x", edge_id="x")
    assert app.call("idempotency", "--confirm-write") == 1
    assert app.loads == 1 and "속성 불일치: 1건" in caplog.text


def test_idempotency_reports_created_even_if_structure_matches(app, caplog):
    app.created = (0, 1)
    assert app.call("idempotency", "--confirm-write") == 1
    assert "[실패] 재적재 신규 관계 0개: 1개" in caplog.text
    assert "[통과] 엣지 속성 불일치" in caplog.text  # 신규 생성과 전수 비교 결과를 모두 보고


@pytest.mark.parametrize("command", ["load", "idempotency"])
def test_source_change_during_run_does_not_change_expectation(app, command):
    app.during_load = lambda: [(app.dir / name).write_text("changed", encoding="utf-8") for name in run.SOURCE_FILES]
    assert app.call(command, "--confirm-write") == 0
