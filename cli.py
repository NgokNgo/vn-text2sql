"""Terminal interface for the Vietnamese Text-to-SQL pipeline.

Only the standard library is imported at module scope so that ``--help``,
``--list`` and ``--schema`` work before the inference stack is installed.
Backend and torch imports happen lazily inside the command handlers.
"""

from __future__ import annotations

import argparse
import math
import re
import shutil
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
MAX_CELL_WIDTH = 60
MAX_ROWS_LIMIT = 10000

HELP_TEXT = """\
Lệnh trong phiên làm việc:
  <câu hỏi>        Sinh SQL và thực thi câu hỏi tiếng Việt.
  :dbs             Liệt kê database trong ViText2SQL.
  :db <db_id>      Đổi database đang làm việc.
  :schema [bảng]   In schema của database (hoặc một bảng cụ thể).
  :info            In chi tiết lần truy vấn gần nhất (E2/E3/SQL đã ánh xạ).
  :raw <SELECT...> Thực thi trực tiếp một câu SELECT (tên tiếng Việt hoặc tên vật lý).
  :help            Hiện trợ giúp này.
  :quit            Thoát (Ctrl-C/Ctrl-D cũng thoát)."""


class CLIError(RuntimeError):
    """Expected, user-facing error; never printed as a traceback."""


# ---------------------------------------------------------------------------
# Formatting helpers (pure; covered by backend/tests/test_cli.py)
# ---------------------------------------------------------------------------


def _single_line(text: str) -> str:
    return (
        text.replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace("\r", "\\n")
        .replace("\t", " ")
    )


def format_cell(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, dict):
        if "hex" in value:
            return "0x" + str(value["hex"])
        return _single_line(repr(value))
    if isinstance(value, float):
        if math.isnan(value):
            return "nan"
        if math.isinf(value):
            return "inf" if value > 0 else "-inf"
    if isinstance(value, (dict, list, tuple)):
        return _single_line(repr(value))
    return _single_line(str(value))


def _truncate(text: str, width: int) -> str:
    if len(text) <= width:
        return text
    if width <= 3:
        return text[:width]
    return text[: width - 3] + "..."


def _fit_widths(headers: list[str], rows: list[list[object]], max_width: int) -> list[int]:
    widths = []
    for index, header in enumerate(headers):
        width = len(header)
        for row in rows:
            width = max(width, len(format_cell(row[index])))
        widths.append(min(width, MAX_CELL_WIDTH))

    overhead = 3 * len(headers) + 1
    while widths and sum(widths) + overhead > max_width:
        widest = max(range(len(widths)), key=lambda item: widths[item])
        if widths[widest] <= 1:
            break
        widths[widest] -= 1
    return widths


def render_table(
    headers: list[str],
    rows: list[list[object]],
    max_width: int | None = None,
) -> str:
    if max_width is None:
        max_width = shutil.get_terminal_size((100, 24)).columns
    max_width = max(20, max_width)

    if not headers:
        return "(không có cột kết quả)"

    widths = _fit_widths(headers, rows, max_width)
    border = "+" + "+".join("-" * (width + 2) for width in widths) + "+"

    def render_row(cells: list[str]) -> str:
        padded = (
            _truncate(cell, width).ljust(width)
            for cell, width in zip(cells, widths)
        )
        return "| " + " | ".join(padded) + " |"

    lines = [border, render_row(headers), border]
    if not rows:
        lines.append("(không có dòng dữ liệu)")
        return "\n".join(lines)

    lines.extend(render_row([format_cell(cell) for cell in row]) for row in rows)
    lines.append(border)
    return "\n".join(lines)


def render_schema(schema: dict, only: str | None = None) -> str:
    tables = schema.get("tables", [])
    if only:
        tables = [table for table in tables if table["name"].casefold() == only.casefold()]
        if not tables:
            return f"Không có bảng '{only}' trong {schema['db_id']}."

    lines = [f"Database: {schema['db_id']} ({len(schema.get('tables', []))} bảng)"]
    for table in tables:
        lines.append("")
        lines.append(f"Bảng: {table['name']} ({len(table['columns'])} cột)")
        for column in table["columns"]:
            marker = "  PK" if column.get("primary_key") else ""
            lines.append(f"  - {column['name']}  {column.get('data_type', '')}{marker}")
    return "\n".join(lines)


def render_databases(items: list[dict]) -> str:
    lines = [f"{len(items)} database trong ViText2SQL:"]
    width = max((len(item["db_id"]) for item in items), default=0)
    for item in sorted(items, key=lambda entry: entry["db_id"]):
        lines.append(f"  {item['db_id'].ljust(width)}  {item['table_count']} bảng")
    return "\n".join(lines)


def parse_command(line: str) -> tuple[str | None, str | None]:
    """Return ``(name, argument)`` for a ``:command`` line, else ``(None, None)``."""
    text = line.strip()
    if not text.startswith(":"):
        return None, None
    name, _, argument = text[1:].partition(" ")
    return name.strip().lower(), argument.strip()


def format_result(question: str, result: dict) -> str:
    lines = [
        f"Câu hỏi : {question}",
        f"E1 SQL  : {result['sql']}",
        (
            f"E3      : kích hoạt ({result['schema_violations']} vi phạm lược đồ)"
            if result["e3_triggered"]
            else "E3      : không kích hoạt"
        ),
        f"SQL     : {result['execution_sql']}",
        render_table(result["columns"], result["rows"]),
    ]
    footer = f"{result['row_count']} dòng"
    if result.get("truncated"):
        footer += " (đã đạt giới hạn hiển thị)"
    if "elapsed_ms" in result:
        footer += f" · {result['elapsed_ms']} ms"
    lines.append(footer)
    return "\n".join(lines)


def format_info(question: str, result: dict) -> str:
    pairs = [
        ("Câu hỏi gốc", question),
        ("Database", result["db_id"]),
        ("E1 SQL", result["sql"]),
        ("E3 kích hoạt", "có" if result["e3_triggered"] else "không"),
        ("Vi phạm lược đồ", result["schema_violations"]),
        ("SQL cuối", result["final_sql"]),
        ("SQL thực thi", result["execution_sql"]),
        ("Số dòng", result["row_count"]),
        ("Bị cắt", "có" if result.get("truncated") else "không"),
    ]
    width = max(len(label) for label, _ in pairs)
    return "\n".join(f"{label.ljust(width)} : {value}" for label, value in pairs)


# ---------------------------------------------------------------------------
# Backend wiring (imported lazily so --help works without dependencies)
# ---------------------------------------------------------------------------


def _configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def _load_settings():
    try:
        from backend.config import get_settings
    except ImportError as exc:
        raise CLIError(_missing_dependency(exc)) from exc
    return get_settings()


def _load_databases():
    try:
        from backend.services.spider_database import get_spider_database_service
    except ImportError as exc:
        raise CLIError(_missing_dependency(exc)) from exc
    try:
        return get_spider_database_service()
    except Exception as exc:  # metadata errors are user-facing here
        raise CLIError(_describe_error(exc) or str(exc)) from exc


def _load_runner():
    try:
        from backend.services.query_service import run_query
    except ImportError as exc:
        raise CLIError(_missing_dependency(exc)) from exc
    return run_query


def _missing_dependency(exc: ImportError) -> str:
    name = getattr(exc, "name", None) or "không xác định"
    return (
        f"Thiếu thư viện Python: {name}.\n"
        "Cài đặt dependencies bằng: pip install -r requirements.txt"
    )


def _describe_error(exc: BaseException) -> str | None:
    try:
        from backend.services.model_runtime import ModelNotLoadedError
        from backend.services.schema_mapper import SchemaMappingError
        from backend.services.spider_database import SpiderDatabaseError
    except ImportError:
        return None

    if isinstance(exc, ModelNotLoadedError):
        return "Model chưa sẵn sàng: " + str(exc)
    if isinstance(exc, SchemaMappingError):
        return "Không ánh xạ được SQL sang schema vật lý: " + str(exc)
    if isinstance(exc, SpiderDatabaseError):
        return str(exc.detail)
    if isinstance(exc, ValueError):
        return str(exc)
    return None


def _require_artifacts(settings, *, model: bool, spider: bool) -> None:
    missing = [
        path
        for path in (PROJECT_ROOT / "data/tables.json",)
        if not path.is_file()
    ]
    if spider and not (PROJECT_ROOT / settings.spider_db_path).is_dir():
        missing.append(PROJECT_ROOT / settings.spider_db_path)
    if model:
        adapter = PROJECT_ROOT / settings.adapter_path
        missing.extend(
            adapter / filename
            for filename in ("adapter_config.json", "adapter_model.safetensors")
            if not (adapter / filename).is_file()
        )
    if missing:
        raise CLIError(
            "Thiếu artifacts:\n"
            + "\n".join(f"  - {path}" for path in missing)
            + "\nXem README mục 'Dữ liệu và mô hình' để chuẩn bị dataset, Spider databases và adapter."
        )


def _load_model(settings, four_bit: bool) -> None:
    try:
        from backend.services.model_runtime import get_model_runtime
    except ImportError as exc:
        raise CLIError(_missing_dependency(exc)) from exc

    runtime = get_model_runtime()
    print(
        f"Đang tải model {settings.base_model} trên {runtime.device} "
        "(lần đầu có thể mất vài phút)...",
        flush=True,
    )
    try:
        runtime.load_model(use_4bit=four_bit)
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        raise CLIError(str(exc)) from exc
    print("Model đã sẵn sàng.", flush=True)


def _ask(runner, question: str, db_id: str) -> dict:
    started = time.monotonic()
    try:
        result = runner(question, db_id)
    except Exception as exc:
        message = _describe_error(exc)
        if message is None:
            raise
        raise CLIError(message) from exc
    result = dict(result)
    result["elapsed_ms"] = int((time.monotonic() - started) * 1000)
    return result


def _choose_database(databases) -> str:
    items = databases.list_databases()
    print(
        f"Có {len(items)} database. Nhập db_id (hoặc số thứ tự), "
        "'?' để liệt kê, 'q' để thoát."
    )
    while True:
        try:
            raw = input("database> ").strip()
        except EOFError as exc:
            raise CLIError("Chưa chọn database. Dùng --db <db_id>.") from exc
        except KeyboardInterrupt as exc:
            print()
            raise CLIError("Đã huỷ.") from exc

        if raw.lower() in ("q", "quit", "exit"):
            raise CLIError("Đã huỷ.")
        if not raw:
            continue
        if raw == "?":
            print(render_databases(items))
            continue
        if raw.isdigit():
            index = int(raw)
            if 1 <= index <= len(items):
                return items[index - 1]["db_id"]
            print(f"Số thứ tự phải nằm trong khoảng 1..{len(items)}.")
            continue
        try:
            databases.get_schema(raw)
            databases.resolve_path(raw)
        except Exception as exc:
            print(f"Lỗi: {_describe_error(exc) or exc}")
            continue
        return raw


def _run_raw(databases, db_id: str, sql: str) -> None:
    from backend.services.schema_mapper import SchemaMapper

    execution_sql = sql
    try:
        execution_sql = SchemaMapper(databases).map_sql(db_id, sql)
    except Exception as exc:
        # Not a ViText2SQL-shaped query: let the read-only executor judge it.
        if _describe_error(exc) is None:
            raise
    try:
        result = databases.execute(db_id, execution_sql)
    except Exception as exc:
        message = _describe_error(exc)
        if message is None:
            raise
        raise CLIError(message) from exc

    print(f"SQL     : {execution_sql}")
    print(render_table(result["columns"], result["rows"]))
    footer = f"{result['row_count']} dòng"
    if result.get("truncated"):
        footer += " (đã đạt giới hạn hiển thị)"
    print(footer)


def _repl(args, runner, databases, db_id: str) -> int:
    print("Gõ câu hỏi tiếng Việt, :help để xem lệnh, :quit để thoát.")
    last: tuple[str, dict] | None = None

    while True:
        try:
            line = input(f"{db_id}> ").strip()
        except EOFError:
            print()
            break
        except KeyboardInterrupt:
            print("\nĐã thoát.")
            break
        if not line:
            continue

        name, argument = parse_command(line)
        if name is not None:
            if name in ("quit", "q", "exit"):
                break
            if name in ("help", "h", "?"):
                print(HELP_TEXT)
                continue
            if name == "dbs":
                print(render_databases(databases.list_databases()))
                continue
            if name == "db":
                if not argument:
                    print("Dùng: :db <db_id>")
                    continue
                try:
                    databases.get_schema(argument)
                    databases.resolve_path(argument)
                except Exception as exc:
                    print(f"Lỗi: {_describe_error(exc) or exc}")
                    continue
                db_id = argument
                last = None
                print(f"Đã chọn database: {db_id}")
                continue
            if name == "schema":
                try:
                    schema = databases.get_schema(db_id)
                except Exception as exc:
                    print(f"Lỗi: {_describe_error(exc) or exc}")
                    continue
                print(render_schema(schema, only=argument or None))
                continue
            if name == "info":
                if last is None:
                    print("Chưa có truy vấn nào trong phiên này.")
                else:
                    print(format_info(*last))
                continue
            if name == "raw":
                if not argument:
                    print("Dùng: :raw SELECT ...")
                    continue
                try:
                    _run_raw(databases, db_id, argument)
                except CLIError as exc:
                    print(f"Lỗi: {exc}")
                except Exception as exc:
                    if args.verbose:
                        raise
                    print(f"Lỗi không mong đợi: {exc}")
                continue
            print(f"Lệnh không hợp lệ: :{name}. Gõ :help.")
            continue

        try:
            result = _ask(runner, line, db_id)
        except CLIError as exc:
            print(f"Lỗi: {exc}")
            continue
        except Exception as exc:
            if args.verbose:
                raise
            print(f"Lỗi không mong đợi: {exc}")
            continue

        last = (line, result)
        print(format_result(line, result))
    return 0


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python cli.py",
        description="Vietnamese Text-to-SQL chạy trong terminal.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Ví dụ:\n"
            "  python cli.py --list\n"
            "  python cli.py --db cinema\n"
            '  python cli.py --db cinema -q "Có bao nhiêu bộ phim?"\n'
            "  python cli.py --db cinema --device cuda --4bit"
        ),
    )
    parser.add_argument("--db", metavar="DB_ID", help="Database làm việc (bỏ trống để chọn khi chạy).")
    parser.add_argument("--list", action="store_true", help="Liệt kê database rồi thoát (không nạp model).")
    parser.add_argument("--schema", metavar="DB_ID", help="In schema của database rồi thoát (không nạp model).")
    parser.add_argument("-q", "--question", metavar="CÂU_HỎI", help="Chạy một câu hỏi rồi thoát; cần --db.")
    parser.add_argument("--device", metavar="cpu|cuda[:N]", help="Ghi đè MODEL_DEVICE.")
    parser.add_argument(
        "--4bit", dest="four_bit", action="store_true",
        help="Nạp 4-bit (chỉ với CUDA, cần bitsandbytes).",
    )
    parser.add_argument(
        "--max-rows", type=int, default=None, metavar="N",
        help="Số dòng tối đa hiển thị (mặc định 100).",
    )
    parser.add_argument("--verbose", action="store_true", help="In traceback khi có lỗi bất ngờ.")
    return parser


def _run(args) -> int:
    settings = _load_settings()

    if args.device:
        if not re.fullmatch(r"cpu|cuda(?::\d+)?", args.device):
            raise CLIError("--device chỉ nhận 'cpu' hoặc 'cuda[:N]'.")
        settings.model_device = args.device

    if args.list:
        _require_artifacts(settings, model=False, spider=False)
        print(render_databases(_load_databases().list_databases()))
        return 0

    if args.schema:
        _require_artifacts(settings, model=False, spider=False)
        databases = _load_databases()
        try:
            schema = databases.get_schema(args.schema)
        except Exception as exc:
            raise CLIError(_describe_error(exc) or str(exc)) from exc
        print(render_schema(schema))
        return 0

    if not settings.spider_execute_enabled:
        raise CLIError("SPIDER_EXECUTE_ENABLED=false: CLI cần quyền thực thi SELECT.")

    _require_artifacts(settings, model=True, spider=True)
    databases = _load_databases()
    if args.max_rows is not None:
        if not 1 <= args.max_rows <= MAX_ROWS_LIMIT:
            raise CLIError(f"--max-rows phải nằm trong khoảng 1..{MAX_ROWS_LIMIT}.")
        databases.MAX_ROWS = args.max_rows

    runner = _load_runner()

    db_id = args.db
    if db_id is None and args.question is not None:
        raise CLIError("Cần --db <db_id> khi dùng --question.")
    if db_id is not None:
        try:
            databases.get_schema(db_id)
            databases.resolve_path(db_id)
        except Exception as exc:
            raise CLIError(_describe_error(exc) or str(exc)) from exc
    else:
        db_id = _choose_database(databases)

    _load_model(settings, args.four_bit)

    if args.question is not None:
        print(format_result(args.question, _ask(runner, args.question, db_id)))
        return 0
    return _repl(args, runner, databases, db_id)


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    args = build_parser().parse_args(argv)
    try:
        return _run(args)
    except CLIError as exc:
        print(f"Lỗi: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\nĐã thoát.", file=sys.stderr)
        return 130
    except Exception as exc:
        if args.verbose:
            raise
        print(f"Lỗi không mong đợi: {exc}", file=sys.stderr)
        print("Chạy lại với --verbose để xem traceback.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
