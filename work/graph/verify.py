"""적재 후 전수 검증과 멱등성 검증. DB를 읽기만 한다.

기대값은 preprocess.py를 거치지 않고 표준 csv 모듈로 원본을 다시 읽어 만든다.
전처리에 오류가 있으면 양쪽 값이 달라져 여기서 드러난다.
"""
import csv
from collections import Counter

from schema import Check, SourceError

BOOL = {"true": True, "false": False}


# ---------- 원본에서 기대값 만들기 ----------

def _rows(path):
    """(파일의 줄 번호, 행)을 하나씩 내준다. 순회 도중에 난 읽기 오류도 여기서 잡힌다."""
    try:
        with open(path, encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                yield reader.line_num, row
    except UnicodeDecodeError as error:
        raise SourceError(f"{path.name}: UTF-8이 아님 ({error})") from error
    except FileNotFoundError as error:
        raise SourceError(f"{path.name}: 파일 없음 ({path})") from error
    except (OSError, csv.Error) as error:
        raise SourceError(f"{path.name}: 파일을 읽을 수 없음 ({error})") from error


def _add(expected, key, props, path, line):
    """같은 키가 또 나오면 덮어쓰지 않고 멈춘다. 덮어쓰면 원본 2행과 DB 1건이 같다고 판정될 수 있다."""
    if key in expected:
        raise SourceError(f"{path.name} {line}행: 키 중복 {key}")
    expected[key] = props


def expected_nodes(data_dir):
    """{exchange_ticker: 속성}"""
    path, expected = data_dir / "neo4j_nodes.csv", {}
    for line, row in _rows(path):
        props = {
            "exchange_ticker": row["exchange_ticker"],
            "ciq_id": row["ciq_id"],
            "company_name": row["company_name"],
            "company_name_raw": row["company_name_raw"],
            "is_sp500": BOOL[row["is_sp500"]],
            "gics_sector": row["gics_sector"],
            "gics_industry": row["gics_industry"],
            "country": row["country"],
        }
        _add(expected, row["exchange_ticker"], props, path, line)
    return expected


def expected_edges(data_dir):
    """{(source, target, 관계 유형, 소분류): 속성}"""
    path, expected = data_dir / "neo4j_edges.csv", {}
    for line, row in _rows(path):
        key = (row["source_id"], row["target_id"], row["relation_type"], row["relation_minor"])
        props = {
            "edge_id": row["edge_id"],
            "relation_minor": row["relation_minor"],
            "latest_src_year": int(row["latest_src_year"]),
            "found_on": row["found_on"],
        }
        _add(expected, key, props, path, line)
    return expected


def read_expected(data_dir):
    """(노드 기대값, 엣지 기대값). 한 번 만들어 재적재 전후 비교에 함께 쓴다."""
    return expected_nodes(data_dir), expected_edges(data_dir)


# ---------- 비교 (DB 없이도 테스트할 수 있는 부분) ----------

def _same(actual, expected):
    # Python에서는 True == 1이므로 자료형까지 비교한다.
    return actual.keys() == expected.keys() and all(
        type(actual[k]) is type(expected[k]) and actual[k] == expected[k] for k in expected
    )


def _count(name, bad):
    return Check(name, not bad, f"{len(bad)}건, 예: {bad[:3]}" if bad else "0건")


def compare(label, expected, actual):
    """actual: (키, 속성)을 하나씩 내주는 반복자. 한 건씩 비교해 메모리를 아낀다."""
    seen, duplicated, extra, wrong = set(), [], [], []
    for key, props in actual:
        if key in seen:
            duplicated.append(key)
            continue
        seen.add(key)
        if key not in expected:
            extra.append(key)
        elif not _same(props, expected[key]):
            wrong.append((key, props))
    missing = [key for key in expected if key not in seen]
    checks = [
        _count(f"{label} 누락", missing),
        _count(f"{label} 초과", extra),
        _count(f"{label} 중복", duplicated),
        _count(f"{label} 속성 불일치", wrong),
    ]
    return checks, missing, extra


def _info(name, detail):
    return Check(name, True, detail, "info")


def compare_edges(expected, actual):
    """판정은 누락, 초과, 중복, 속성 불일치로만 한다.

    키에 관계 유형이 들어 있어 네 항목이 모두 0건이면 전체 개수와 유형별 개수도 같다.
    개수 차이와 방향 반전 의심은 원인을 찾기 위한 진단으로만 보고한다.
    """
    actual_types = Counter()

    def counted():
        for key, props in actual:
            actual_types[key[2]] += 1  # 중복 행도 센다
            yield key, props

    checks, missing, extra = compare("엣지", expected, counted())
    expected_types = Counter(key[2] for key in expected)
    diff = {
        rel_type: f"{actual_types[rel_type] - expected_types[rel_type]:+d}"
        for rel_type in sorted(actual_types.keys() | expected_types.keys())
        if actual_types[rel_type] != expected_types[rel_type]
    }
    missing = set(missing)
    reversed_edges = [k for k in extra if (k[1], k[0], k[2], k[3]) in missing]
    return checks + [
        _info("전체 엣지 수", f"DB {actual_types.total()}, 원본 {len(expected)}"),
        _info("관계 유형별 개수", f"DB {dict(actual_types)}"),
        _info("원본 대비 유형별 차이", str(diff) if diff else "없음"),
        _info("방향 반전 의심 (누락, 초과에 이미 포함)", _count("", reversed_edges).detail),
    ]


# ---------- DB 조회 ----------

def _stream_nodes(session):
    for r in session.run("MATCH (c:Company) RETURN c.exchange_ticker AS id, properties(c) AS props"):
        yield r["id"], r["props"]


def _stream_edges(session):
    query = """
    MATCH (s)-[r]->(t)
    RETURN s.exchange_ticker AS source, t.exchange_ticker AS target, type(r) AS type, properties(r) AS props
    """
    for r in session.run(query):
        yield (r["source"], r["target"], r["type"], r["props"].get("relation_minor")), r["props"]


def _has_unique_constraint(session):
    query = "SHOW CONSTRAINTS YIELD type, labelsOrTypes, properties RETURN type, labelsOrTypes AS labels, properties"
    return any(
        "UNIQUENESS" in r["type"] and r["labels"] == ["Company"] and r["properties"] == ["exchange_ticker"]
        for r in session.run(query)
    )


def verify_graph(driver, nodes, edges):
    """DB 전체를 기대값(read_expected의 결과)과 비교한다."""
    with driver.session(default_access_mode="READ") as session:
        # Company가 아닌 노드는 아래 노드 비교에 나타나지 않으므로 라벨을 가리지 않고 센다.
        node_count = session.run("MATCH (n) RETURN count(n) AS n").single()["n"]
        checks = [
            Check("exchange_ticker 고유 제약조건", _has_unique_constraint(session)),
            Check("전체 노드 수", node_count == len(nodes), f"DB {node_count}, 원본 {len(nodes)}"),
        ]
        checks += compare("노드", nodes, _stream_nodes(session))[0]
        checks += compare_edges(edges, _stream_edges(session))
    return checks


def check_nothing_created(nodes_created, edges_created):
    """같은 데이터를 다시 적재했을 때 새로 생긴 것이 없어야 한다."""
    return [
        Check("재적재 신규 노드 0개", nodes_created == 0, f"{nodes_created}개"),
        Check("재적재 신규 관계 0개", edges_created == 0, f"{edges_created}개"),
    ]
