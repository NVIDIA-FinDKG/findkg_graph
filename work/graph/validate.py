"""적재 전 검증. DB에 접속하지 않는다."""
import pandas as pd

from preprocess import read_text
from schema import EDGE_KEY, FOUND_ON_VALUES, RELATION_TYPES, SNAPSHOT, SYMMETRIC_TYPES, Check


def _none(name, bad, level="error"):
    """bad가 비어 있어야 통과하는 검증."""
    bad = list(bad)
    return Check(name, not bad, f"{len(bad)}건, 예: {bad[:3]}" if bad else "0건", level)


def _equal(name, actual, expected):
    return Check(name, actual == expected, f"실제 {actual}, 기대 {expected}")


def _tuples(df, columns):
    return list(df[columns].itertuples(index=False, name=None))


def symmetric_reverse_duplicates(edges):
    """대칭 관계에서 A-B와 B-A가 함께 있는 행."""
    sym = edges[edges["relation_type"].isin(SYMMETRIC_TYPES)]
    seen, bad = set(), []
    for source, target, rel_type, minor in _tuples(sym, EDGE_KEY):
        if (target, source, rel_type, minor) in seen:
            bad.append((source, target, rel_type, minor))
        seen.add((source, target, rel_type, minor))
    return bad


def validate(nodes, edges):
    """어떤 데이터에도 적용하는 일반 스키마 검증."""
    checks = []

    for label, df in (("노드", nodes), ("엣지", edges)):
        text = df.select_dtypes(exclude=["bool", "number"])
        blank = [c for c in text if (text[c].isna() | (text[c].str.strip() == "")).any()]
        checks.append(_none(f"{label} 결측 및 빈 문자열이 있는 컬럼", blank))

    checks.append(Check("is_sp500 자료형 Boolean", pd.api.types.is_bool_dtype(nodes["is_sp500"])))
    checks.append(Check("latest_src_year 자료형 Integer", pd.api.types.is_integer_dtype(edges["latest_src_year"])))
    checks.append(_none("허용되지 않은 relation_type", sorted(set(edges["relation_type"]) - set(RELATION_TYPES))))
    checks.append(_none("허용되지 않은 found_on", sorted(set(edges["found_on"]) - set(FOUND_ON_VALUES))))

    checks.append(_none("exchange_ticker 중복", nodes.loc[nodes["exchange_ticker"].duplicated(), "exchange_ticker"]))
    # 한 기업이 여러 거래소나 주식 종류로 상장되면 ciq_id가 같을 수 있으므로 경고만 한다.
    checks.append(_none("ciq_id 중복", nodes.loc[nodes["ciq_id"].duplicated(), "ciq_id"], level="warn"))
    checks.append(_none("edge_id 중복", edges.loc[edges["edge_id"].duplicated(), "edge_id"]))
    checks.append(_none("의미상 관계 중복", _tuples(edges[edges.duplicated(EDGE_KEY)], EDGE_KEY)))

    tickers = set(nodes["exchange_ticker"])
    linked = set(edges["source_id"]) | set(edges["target_id"])
    checks.append(_none("존재하지 않는 기업 참조", sorted(linked - tickers)))
    checks.append(_none("Self-loop", edges.loc[edges["source_id"] == edges["target_id"], "edge_id"]))
    checks.append(_none("대칭 관계 역방향 중복", symmetric_reverse_duplicates(edges)))
    # 관계가 없는 기업도 유효한 데이터이므로 경고만 한다.
    checks.append(_none("고립 노드", sorted(tickers - linked), level="warn"))

    dist = edges["relation_type"].value_counts().to_dict()
    checks.append(Check("관계 유형별 분포", True, str(dist)))
    return checks


def _matches_split(data_dir, merged_name, left_name, right_name, left_key, right_key):
    """적재에 쓰는 통합 파일이 분리 파일 두 개를 합친 것과 완전히 같은지 대조한다. 통합 파일이 다시 손상되면 잡아낸다."""
    merged, left, right = (read_text(data_dir / name) for name in (merged_name, left_name, right_name))
    right = right.rename(columns={right_key: left_key})
    if left[left_key].duplicated().any() or right[left_key].duplicated().any():
        return False
    split = left.merge(right, on=left_key, how="outer")
    if set(split.columns) != set(merged.columns) or len(split) != len(merged):
        return False
    return set(_tuples(split, list(merged.columns))) == set(_tuples(merged, list(merged.columns)))


def validate_snapshot(nodes, edges, data_dir):
    """2026년 12월 수집본에만 적용하는 고정 수치 검증."""
    low, high = SNAPSHOT["year_range"]
    linked = set(edges["source_id"]) | set(edges["target_id"])

    return [
        _equal("수집본 노드 수", len(nodes), SNAPSHOT["nodes"]),
        _equal("수집본 엣지 수", len(edges), SNAPSHOT["edges"]),
        _equal("수집본 관계 유형별 개수", edges["relation_type"].value_counts().to_dict(), SNAPSHOT["by_type"]),
        _equal("수집본 소분류 종류", edges["relation_minor"].nunique(), SNAPSHOT["relation_minor_kinds"]),
        _equal("수집본 복합 소분류", int(edges["relation_minor"].str.contains(";", regex=False).sum()), SNAPSHOT["compound_minor"]),
        _equal("수집본 대분류 기준 초과 관계", int(edges.duplicated(EDGE_KEY[:3]).sum()), SNAPSHOT["major_level_excess"]),
        _equal("수집본 ciq_id 중복", int(nodes["ciq_id"].duplicated().sum()), 0),
        _equal("수집본 고립 노드", len(set(nodes["exchange_ticker"]) - linked), 0),
        Check("수집본 연도 범위", bool(edges["latest_src_year"].between(low, high).all()), f"{low}~{high}"),
        Check("통합 노드 파일과 분리 파일의 내용 일치",
              _matches_split(data_dir, "neo4j_nodes.csv", "nodes.csv", "node_features.csv", "exchange_ticker", "node_id")),
        Check("통합 엣지 파일과 분리 파일의 내용 일치",
              _matches_split(data_dir, "neo4j_edges.csv", "edges.csv", "edge_features.csv", "edge_id", "edge_id")),
    ]
