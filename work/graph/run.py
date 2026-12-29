"""실행 진입점.

    python work/graph/run.py check                          CSV 사전 검증 (DB 접속 안 함)
    python work/graph/run.py load --confirm-write           검증 -> 적재 -> 전수 검증
    python work/graph/run.py verify                         전수 검증만 (읽기 전용)
    python work/graph/run.py idempotency --confirm-write    재적재 후 멱등성 검증
"""
import argparse
import logging
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from dotenv import dotenv_values
from neo4j import GraphDatabase
from neo4j.exceptions import DriverError, Neo4jError

from load import LoadError, load_graph
from preprocess import load_edges, load_nodes
from schema import (
    DATA_DIR, EDGE_BATCH_SIZE, ENV_FILE, LOG_DIR, NODE_BATCH_SIZE, SourceError, format_checks, has_failure,
)
from validate import validate, validate_snapshot
from verify import check_nothing_created, read_expected, verify_graph

log = logging.getLogger("graph")

COMMANDS = ("check", "load", "verify", "idempotency")
WRITE_COMMANDS = ("load", "idempotency")
SOURCE_FILES = (
    "neo4j_nodes.csv", "nodes.csv", "node_features.csv",
    "neo4j_edges.csv", "edges.csv", "edge_features.csv",
)


def setup_logging(command):
    LOG_DIR.mkdir(exist_ok=True)
    path = LOG_DIR / f"{datetime.now():%Y%m%d_%H%M%S}_{command}.log"
    sys.stdout.reconfigure(errors="replace")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(message)s",
        handlers=[logging.StreamHandler(sys.stdout), logging.FileHandler(path, encoding="utf-8")],
    )
    logging.getLogger("neo4j").setLevel(logging.WARNING)
    log.info("로그 파일: %s", path)


def connect():
    env = dotenv_values(ENV_FILE)
    driver = GraphDatabase.driver(
        f"bolt://127.0.0.1:{env['NEO4J_BOLT_PORT']}", auth=(env["NEO4J_USER"], env["NEO4J_PASSWORD"])
    )
    driver.verify_connectivity()
    return driver


def report(title, checks):
    failed = has_failure(checks)
    log.info("%s: %s\n%s", title, "실패" if failed else "통과", format_checks(checks))
    return not failed


@contextmanager
def source_snapshot():
    """원본을 임시 폴더에 복사해, 실행 도중 파일이 바뀌어도 검증과 적재가 같은 입력을 읽게 한다. 끝나면 지운다."""
    with tempfile.TemporaryDirectory(prefix="graph_source_") as folder:
        for name in SOURCE_FILES:
            try:
                shutil.copyfile(DATA_DIR / name, Path(folder) / name)
            except OSError as error:
                raise SourceError(f"{name}: 파일을 읽을 수 없음 ({error})") from error
        yield Path(folder)


def prepare(data_dir):
    """전처리와 사전 검증. 통과하지 못하면 None."""
    started = time.perf_counter()
    nodes, edges = load_nodes(data_dir), load_edges(data_dir)
    checks = validate(nodes, edges) + validate_snapshot(nodes, edges, data_dir)
    passed = report("사전 검증", checks)
    log.info("전처리와 사전 검증 시간 %.1f초", time.perf_counter() - started)
    return (nodes, edges) if passed else None


def full_verify(driver, expected, title="적재 후 전수 검증", extra_checks=()):
    started = time.perf_counter()
    passed = report(title, [*extra_checks, *verify_graph(driver, *expected)])
    log.info("전수 검증 시간 %.1f초", time.perf_counter() - started)
    if not passed:
        log.error("전수 검증을 통과하지 못했으므로 이 그래프를 분석에 사용하면 안 됨")
    return passed


def run_verify():
    expected = read_expected(DATA_DIR)
    with connect() as driver:
        return full_verify(driver, expected)


def run_load(node_batch_size, edge_batch_size):
    with source_snapshot() as data_dir:
        data = prepare(data_dir)
        if data is None:
            return False
        expected = read_expected(data_dir)
        with connect() as driver:
            load_graph(driver, *data, node_batch_size, edge_batch_size)
            return full_verify(driver, expected)


def run_idempotency(node_batch_size, edge_batch_size):
    """같은 기대값으로 재적재 전후를 모두 전수 비교한다. 다른 프로그램이 동시에 DB에 쓰지 않는다고 전제한다."""
    with source_snapshot() as data_dir:
        data = prepare(data_dir)
        if data is None:
            return False
        expected = read_expected(data_dir)
        with connect() as driver:
            # 이미 올바르게 적재된 그래프에서만 의미가 있으므로, 통과하지 못하면 재적재하지 않는다.
            if not full_verify(driver, expected, "재적재 전 전수 검증"):
                return False
            node_result, edge_result = load_graph(driver, *data, node_batch_size, edge_batch_size)
            created = check_nothing_created(node_result.created, edge_result.created)
            return full_verify(driver, expected, "멱등성 검증 (재적재 후 전수 비교)", created)


def positive_int(text):
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError(f"1 이상의 정수여야 함: {text!r}")
    return value


def main():
    parser = argparse.ArgumentParser(description="MarketRipple 기업 관계 그래프 적재")
    parser.add_argument("command", choices=COMMANDS)
    parser.add_argument("--confirm-write", action="store_true", help="DB에 쓰는 명령(load, idempotency)에 필요")
    parser.add_argument("--node-batch-size", type=positive_int, default=NODE_BATCH_SIZE)
    parser.add_argument("--edge-batch-size", type=positive_int, default=EDGE_BATCH_SIZE)
    args = parser.parse_args()
    if args.command in WRITE_COMMANDS and not args.confirm_write:
        parser.error(f"{args.command}은(는) Neo4j에 데이터를 씁니다. 실행하려면 --confirm-write를 붙이세요.")

    setup_logging(args.command)
    if args.command == "check":
        return prepare(DATA_DIR) is not None
    if args.command == "verify":
        return run_verify()
    if args.command == "load":
        return run_load(args.node_batch_size, args.edge_batch_size)
    if args.command == "idempotency":
        return run_idempotency(args.node_batch_size, args.edge_batch_size)
    # 새 명령을 COMMANDS에만 추가하고 분기를 빠뜨려도 DB에 쓰지 않도록 여기서 멈춘다.
    parser.error(f"처리 방법이 정의되지 않은 명령: {args.command}")


def cli():
    """main을 실행하고 종료 코드를 돌려준다. 0은 통과, 1은 실패."""
    try:
        return 0 if main() else 1
    except (SourceError, LoadError) as error:
        log.error("중단: %s", error)
    except (DriverError, Neo4jError) as error:
        log.error("Neo4j 오류로 중단 (컨테이너가 켜져 있는지, .env 값이 맞는지 확인): %s", error)
    return 1


if __name__ == "__main__":
    sys.exit(cli())
