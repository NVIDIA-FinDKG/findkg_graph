"""그래프 스키마의 공통 규칙과 설정. 다른 파일은 모두 여기 정의된 값을 가져다 쓴다."""
from dataclasses import dataclass
from pathlib import Path

GRAPH_DIR = Path(__file__).resolve().parent
PROJECT_DIR = GRAPH_DIR.parents[1]
# 인코딩을 고친 neo4j_nodes.csv가 있는 폴더. data/raw/Graph_data_neo4j에는 받은 그대로의 원본이 있다.
DATA_DIR = PROJECT_DIR / "data" / "Graph_data_neo4j"
ENV_FILE = GRAPH_DIR / "neo4j" / ".env"
LOG_DIR = GRAPH_DIR / "logs"

NODE_BATCH_SIZE = 1000
EDGE_BATCH_SIZE = 1000

# 관계 방향성 규칙: 이 두 묶음이 유일한 기준이다.
# 방향 관계는 A->B와 B->A가 서로 다른 사실이고, 대칭 관계는 같은 사실이다.
DIRECTED_TYPES = ("SUPPLY", "FINANCING", "LEASING", "LICENSING", "SERVICES", "CORPORATE_SERVICES")
SYMMETRIC_TYPES = ("COMPETITION", "PARTNERSHIP")
RELATION_TYPES = DIRECTED_TYPES + SYMMETRIC_TYPES

FOUND_ON_VALUES = ("both", "src_page", "dst_page")

NODE_COLUMNS = [
    "exchange_ticker", "company_name", "ciq_id", "company_name_raw",
    "is_sp500", "gics_sector", "gics_industry", "country",
]
EDGE_COLUMNS = ["edge_id", "source_id", "target_id", "relation_type", "relation_minor", "latest_src_year", "found_on"]

# 두 관계가 "같은 관계"인지 판단하는 기준. edge_id는 추적용이라 포함하지 않는다.
EDGE_KEY = ["source_id", "target_id", "relation_type", "relation_minor"]

# 2026년 12월 수집본에만 적용하는 기대값. Mock Data에는 적용하지 않는다.
SNAPSHOT = {
    "nodes": 9_965,
    "edges": 145_710,
    "relation_minor_kinds": 14,
    "compound_minor": 8_549,
    "major_level_excess": 195,
    "year_range": (2016, 2026),
    "by_type": {
        "COMPETITION": 72_102,
        "SUPPLY": 40_413,
        "PARTNERSHIP": 15_044,
        "FINANCING": 7_639,
        "LEASING": 3_919,
        "LICENSING": 3_424,
        "SERVICES": 2_835,
        "CORPORATE_SERVICES": 334,
    },
}


class SourceError(ValueError):
    """원본 파일을 읽을 수 없거나 내용이 약속과 다름."""


@dataclass
class Check:
    """검증 항목 하나의 결과.

    level: "error"는 실패 판정, "warn"은 경고만, "info"는 원인을 찾기 위한 진단(판정에 영향 없음).
    """

    name: str
    ok: bool
    detail: str = ""
    level: str = "error"


def has_failure(checks):
    return any(not c.ok and c.level == "error" for c in checks)


def format_checks(checks):
    lines = []
    for c in checks:
        if c.level == "info":
            mark = "진단"
        else:
            mark = "통과" if c.ok else ("경고" if c.level == "warn" else "실패")
        lines.append(f"[{mark}] {c.name}" + (f": {c.detail}" if c.detail else ""))
    return "\n".join(lines)
