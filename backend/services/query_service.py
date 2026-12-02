"""Query orchestration shared by the terminal CLI and the tests.

The research pipeline itself lives in ``nlp/pipeline.py``; this module only
sequences schema validation, generation, schema mapping and bounded read-only
execution. Model weights are never loaded implicitly here.
"""

from backend.services.model_runtime import get_model_runtime
from backend.services.schema_mapper import SchemaMapper
from backend.services.spider_database import get_spider_database_service
from backend.services.text2sql import get_text2sql_service

MAX_QUESTION_LENGTH = 2000


def run_query(question: str, db_id: str) -> dict:
    """Run one Vietnamese question end to end and return SQL plus results."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("Câu hỏi không được để trống.")
    if len(question) > MAX_QUESTION_LENGTH:
        raise ValueError(f"Câu hỏi vượt quá {MAX_QUESTION_LENGTH} ký tự.")

    databases = get_spider_database_service()
    databases.get_schema(db_id)  # Validate the database before checking the model.
    get_model_runtime().require_loaded()  # Never load or download implicitly.
    databases.resolve_path(db_id)

    metadata = get_text2sql_service().generate(question.strip(), db_id)
    execution_sql = SchemaMapper(databases).map_sql(db_id, metadata["final_sql"])
    result = databases.execute(db_id, execution_sql)
    return {**metadata, "execution_sql": execution_sql, **result}
