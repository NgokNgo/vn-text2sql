"""Pipeline and mapper tests. Synthetic model responses exist only in tests."""
import unittest
from unittest.mock import Mock, patch

from backend.services.model_runtime import ModelNotLoadedError, ModelRuntime
from backend.services.query_service import run_query
from backend.services.schema_mapper import SchemaMapper, SchemaMappingError
from backend.services.spider_database import SpiderDatabaseError, SpiderDatabaseService
from backend.services.text2sql import Text2SQLService


class SchemaMapperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.databases = SpiderDatabaseService()
        cls.mapper = SchemaMapper(cls.databases)

    def test_known_databases(self):
        for db, sql, physical in [
            ('cinema', 'SELECT tiêu đề FROM phim', 'SELECT Title FROM film'),
            ('academic', 'SELECT tên FROM tác giả', 'SELECT name FROM author'),
            ('college_2', 'SELECT s.tên FROM sinh viên AS s', 'SELECT name FROM student'),
        ]:
            with self.subTest(db=db):
                mapped = self.mapper.map_sql(db, sql)
                self.assertIn('"' + physical.split()[-1] + '"', mapped)
                self.assertIn('"' + physical.split()[1] + '"', mapped)
                self.assertEqual(self.databases.execute(db, mapped)['rows'], self.databases.execute(db, physical)['rows'])

    def test_literals_join_aggregate(self):
        sql = """SELECT f."tiêu đề", count(*) AS total FROM "phim" f
                 JOIN "lịch chiếu phim" s ON f."id phim" = s."id phim"
                 WHERE f."tiêu đề" <> 'phim và ''tiêu đề'''
                 GROUP BY f."tiêu đề" ORDER BY total DESC"""
        mapped = self.mapper.map_sql('cinema', sql)
        self.assertIn("'phim và ''tiêu đề'''", mapped)
        self.assertIn('"Title"', mapped)
        self.assertIn('"schedule"', mapped)
        self.databases.execute('cinema', mapped)

    def test_nested_queries(self):
        for sql in [
            'SELECT f.tiêu đề FROM phim f WHERE EXISTS (SELECT 1 FROM lịch chiếu phim s WHERE s.id phim = f.id phim)',
            'SELECT tên FROM rạp chiếu phim WHERE sức chứa > (SELECT avg(sức chứa) FROM rạp chiếu phim)',
            'SELECT d.title FROM (SELECT tiêu đề AS title FROM phim) d',
            'SELECT f.tiêu đề FROM phim f WHERE EXISTS (SELECT 1 FROM phim f WHERE f.id phim > 1)',
        ]:
            with self.subTest(sql=sql):
                self.databases.execute('cinema', self.mapper.map_sql('cinema', sql))

    def test_fail_closed(self):
        for sql in [
            'DELETE FROM phim', 'SELECT 1; DELETE FROM phim',
            'SELECT id phim FROM phim f JOIN lịch chiếu phim s ON f.id phim=s.id phim',
            'SELECT unknown FROM phim', 'SELECT * FROM unknown',
            'SELECT "not a known identifier" FROM phim',
            'SELECT * FROM phim NATURAL JOIN lịch chiếu phim',
            'SELECT * FROM phim JOIN lịch chiếu phim USING (id phim)',
            'SELECT d.* FROM (SELECT tiêu đề FROM phim) d',
            'WITH x AS (SELECT * FROM phim) SELECT * FROM x',
            'SELECT * FROM phim AS f(a, b)',
        ]:
            with self.subTest(sql=sql), self.assertRaises(SchemaMappingError):
                self.mapper.map_sql('cinema', sql)
        with self.assertRaises(SchemaMappingError):
            self.mapper.map_sql('academic', 'SELECT số lượng trích dẫn FROM bài báo')
        with self.assertRaises(SchemaMappingError):
            self.mapper.build_mapping('cre_Drama_Workshop_Groups')

    def test_schema_mismatch(self):
        metadata = self.databases.get_schema('cinema')
        metadata['tables'].pop()
        with patch.object(self.databases, 'get_schema', return_value=metadata):
            with self.assertRaises(SchemaMappingError):
                self.mapper.build_mapping('cinema')


class QueryPipelineTests(unittest.TestCase):
    METADATA = {
        'sql': 'SELECT tiêu đề FROM phim',
        'e3_triggered': False,
        'schema_violations': 0,
        'final_sql': 'SELECT tiêu đề FROM phim',
    }

    def test_question_validation(self):
        for question in ('', '   ', None, 'x' * 2001):
            with self.subTest(question=question), self.assertRaises(ValueError):
                run_query(question, 'cinema')

    def test_unloaded_model(self):
        databases = Mock()
        runtime = Mock()
        runtime.require_loaded.side_effect = ModelNotLoadedError('Model chưa tải.')
        with patch('backend.services.query_service.get_spider_database_service', return_value=databases), \
                patch('backend.services.query_service.get_model_runtime', return_value=runtime):
            with self.assertRaises(ModelNotLoadedError):
                run_query('test', 'cinema')
        databases.get_schema.assert_called_once_with('cinema')
        runtime.require_loaded.assert_called_once_with()

    def test_orchestration(self):
        databases = Mock()
        databases.execute.return_value = {
            'columns': ['Title'], 'rows': [['Film']], 'row_count': 1, 'truncated': False,
        }
        service = Mock()
        service.generate.return_value = dict(self.METADATA)
        with patch('backend.services.query_service.get_spider_database_service', return_value=databases), \
                patch('backend.services.query_service.get_model_runtime'), \
                patch('backend.services.query_service.get_text2sql_service', return_value=service), \
                patch('backend.services.query_service.SchemaMapper') as mapper:
            mapper.return_value.map_sql.return_value = 'SELECT "Title" FROM "film"'
            result = run_query('  test  ', 'cinema')

        self.assertEqual(result['final_sql'], self.METADATA['final_sql'])
        self.assertEqual(result['execution_sql'], 'SELECT "Title" FROM "film"')
        self.assertEqual(result['rows'], [['Film']])
        self.assertEqual(result['row_count'], 1)
        service.generate.assert_called_once_with('test', 'cinema')
        mapper.return_value.map_sql.assert_called_once_with('cinema', self.METADATA['final_sql'])
        databases.execute.assert_called_once_with('cinema', 'SELECT "Title" FROM "film"')

    def test_write_and_unsafe_sql_rejected(self):
        for final_sql, error in (
            ('DELETE FROM phim', SchemaMappingError),
            ("SELECT load_extension('x')", SpiderDatabaseError),
        ):
            with self.subTest(sql=final_sql), patch(
                'backend.services.query_service.get_model_runtime'
            ), patch('backend.services.query_service.get_text2sql_service') as service:
                service.return_value.generate.return_value = {**self.METADATA, 'final_sql': final_sql}
                with self.assertRaises(error):
                    run_query('test', 'cinema')


class E3RoutingTests(unittest.TestCase):
    def test_e3_only_for_violations(self):
        service = Text2SQLService(Mock(spec=ModelRuntime))
        for violations in (0, 1):
            pipeline = Mock()
            pipeline.generate_sql.return_value = 'test E1 SQL'
            pipeline.count_schema_violations.return_value = violations
            pipeline.generate_e3_candidates.return_value = [{'sql': 'test E3 SQL', 'model_score': 0}]
            pipeline.select_e3_candidate.return_value = {'sql': 'test E3 SQL'}
            with patch.object(service, '_bind_pipeline', return_value=pipeline):
                result = service.generate('test', 'cinema')
            sample = {'question': 'test', 'db_id': 'cinema'}
            pipeline.generate_sql.assert_called_once_with(sample)
            self.assertEqual(result['e3_triggered'], bool(violations))
            if violations:
                pipeline.generate_e3_candidates.assert_called_once_with(sample, num_beams=5, num_return_sequences=5)
                pipeline.select_e3_candidate.assert_called_once_with(pipeline.generate_e3_candidates.return_value, 'cinema')
            else:
                pipeline.generate_e3_candidates.assert_not_called()
                pipeline.select_e3_candidate.assert_not_called()
                self.assertEqual(result['final_sql'], 'test E1 SQL')


if __name__ == '__main__':
    unittest.main()
