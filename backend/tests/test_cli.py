"""Terminal formatting and command parsing; no model, dataset or backend imports."""

import unittest

from cli import (
    format_cell,
    parse_command,
    render_databases,
    render_schema,
    render_table,
)

SCHEMA = {
    'db_id': 'cinema',
    'tables': [
        {
            'name': 'phim',
            'columns': [
                {'name': 'id phim', 'data_type': 'int', 'primary_key': True},
                {'name': 'tiêu đề', 'data_type': 'text', 'primary_key': False},
            ],
        }
    ],
}


class CellFormattingTests(unittest.TestCase):
    def test_null_and_blob(self):
        self.assertEqual(format_cell(None), 'NULL')
        self.assertEqual(format_cell({'hex': '00ff'}), '0x00ff')

    def test_scalars_and_multiline(self):
        self.assertEqual(format_cell(3), '3')
        self.assertEqual(format_cell(1.5), '1.5')
        self.assertEqual(format_cell(float('nan')), 'nan')
        self.assertEqual(format_cell(float('inf')), 'inf')
        self.assertEqual(format_cell('a\nb'), 'a\\nb')
        self.assertEqual(format_cell([1, 2]), '[1, 2]')


class TableRenderingTests(unittest.TestCase):
    def test_alignment_and_null(self):
        rendered = render_table(['tên', 'tuổi'], [['An', 30], ['Bình', None]], max_width=80)
        lines = rendered.splitlines()
        self.assertEqual(len({len(line) for line in lines}), 1)
        self.assertIn('tên', lines[1])
        self.assertIn('NULL', rendered)

    def test_truncation_respects_width(self):
        rendered = render_table(['cột'], [['x' * 500]], max_width=30)
        for line in rendered.splitlines():
            self.assertLessEqual(len(line), 30)
        self.assertIn('...', rendered)

    def test_empty_cases(self):
        self.assertIn('không có cột', render_table([], []))
        self.assertIn('không có dòng', render_table(['a'], []))


class SchemaAndCatalogRenderingTests(unittest.TestCase):
    def test_schema(self):
        rendered = render_schema(SCHEMA)
        self.assertIn('cinema', rendered)
        self.assertIn('phim', rendered)
        self.assertIn('PK', rendered)
        self.assertIn('Không có bảng', render_schema(SCHEMA, only='khác'))

    def test_databases(self):
        items = [{'db_id': 'cinema', 'table_count': 4, 'table_names': []}]
        rendered = render_databases(items)
        self.assertIn('1 database', rendered)
        self.assertIn('cinema', rendered)
        self.assertIn('4 bảng', rendered)


class CommandParsingTests(unittest.TestCase):
    def test_commands(self):
        self.assertEqual(parse_command(':db cinema'), ('db', 'cinema'))
        self.assertEqual(parse_command('  :SCHEMA phim '), ('schema', 'phim'))
        self.assertEqual(parse_command(':quit'), ('quit', ''))
        self.assertEqual(parse_command(':help'), ('help', ''))

    def test_plain_question(self):
        self.assertEqual(parse_command('Có bao nhiêu bộ phim?'), (None, None))


if __name__ == '__main__':
    unittest.main()
