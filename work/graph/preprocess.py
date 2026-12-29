"""원본 CSV를 읽어 적재할 수 있는 DataFrame으로 바꾼다. 행을 지우거나 값을 추측하지 않는다."""
import pandas as pd

from schema import EDGE_COLUMNS, NODE_COLUMNS, SourceError


class PreprocessError(SourceError):
    """원본이 약속된 형식과 달라 전처리를 계속할 수 없음."""


def read_text(path):
    """모든 컬럼을 문자열로 읽는다. 읽지 못하면 파일명과 원인을 알린다."""
    # na_filter=False가 없으면 "NA" 같은 값이 결측으로 바뀐다.
    try:
        return pd.read_csv(path, dtype=str, na_filter=False, encoding="utf-8", encoding_errors="strict")
    except UnicodeDecodeError as error:
        raise PreprocessError(f"{path.name}: UTF-8이 아님. Excel에서 다시 저장했는지 확인 ({error})") from error
    except FileNotFoundError as error:
        raise PreprocessError(f"{path.name}: 파일 없음 ({path})") from error
    except (OSError, pd.errors.ParserError, pd.errors.EmptyDataError) as error:
        raise PreprocessError(f"{path.name}: 파일을 읽을 수 없음 ({error})") from error


def read_csv(path, columns):
    df = read_text(path)
    missing = [c for c in columns if c not in df.columns]
    if missing:
        raise PreprocessError(f"{path.name}: 필수 컬럼 없음 {missing}")
    return df[columns]


def to_bool(series):
    invalid = sorted(set(series) - {"true", "false"})
    if invalid:
        raise PreprocessError(f"{series.name}: 정의되지 않은 값 {invalid[:5]}")
    return series == "true"


def to_year(series):
    invalid = sorted(set(series[~series.str.fullmatch(r"[0-9]{4}")]))
    if invalid:
        raise PreprocessError(f"{series.name}: 네 자리 연도가 아닌 값 {invalid[:5]}")
    return series.astype("int64")


def load_nodes(data_dir):
    nodes = read_csv(data_dir / "neo4j_nodes.csv", NODE_COLUMNS)
    return nodes.assign(is_sp500=to_bool(nodes["is_sp500"]))


def load_edges(data_dir):
    edges = read_csv(data_dir / "neo4j_edges.csv", EDGE_COLUMNS)
    return edges.assign(latest_src_year=to_year(edges["latest_src_year"]))
