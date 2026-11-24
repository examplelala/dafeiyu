"""Real publishing/validation checks, isolated from production records."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.chat_artifacts import ArtifactStore, VISUAL_CSP, CONTENT_CSP, visual_document, standalone
from app.visual_schema import validate_chart, validate_diagram


def sample():
    return {'version': 1, 'type': 'bar', 'title': '统计 <测试>', 'unit': '项',
            'labels': ['甲', '乙', '丙'], 'series': [{'name': '数量', 'values': [0, -2, None]}],
            'sources': [{'label': '测试数据'}]}


class VisualTests(unittest.TestCase):
    def test_values_are_preserved_and_invalid_options_rejected(self):
        self.assertEqual(validate_chart(sample())['series'][0]['values'], [0, -2, None])
        invalid = []
        for value in (True, float('nan'), float('inf'), '2', 1e16, 10**400):
            data = sample(); data['series'][0]['values'][0] = value; invalid.append(data)
        data = sample(); data['formatter'] = 'alert(1)'; invalid.append(data)
        data = sample(); data['series'][0]['values'] = [1]; invalid.append(data)
        data = sample(); data['horizontal'] = True; data['type'] = 'line'; invalid.append(data)
        data = sample(); data['stacked'] = True; data['type'] = 'line'; invalid.append(data)
        data = sample(); data['series'] *= 9; invalid.append(data)
        data = sample(); data['sources'] = [{'label': 'x', 'url': 'javascript:alert(1)'}]; invalid.append(data)
        data = sample(); data['sources'] = [{'label': 'x', 'url': 'https://user:pass@example.com'}]; invalid.append(data)
        data = sample(); data['references'] = [{}]; invalid.append(data)
        data = sample(); data['version'] = True; invalid.append(data)
        for data in invalid:
            with self.subTest(data=str(data)[:120]), self.assertRaises(ValueError):
                validate_chart(data)

    def test_pie_missing_values_and_combinations(self):
        data = sample(); data.update(type='donut', series=[{'values': [0, 2, None]}])
        self.assertEqual(validate_chart(data)['series'][0]['values'], [0, 2, None])
        for values in ([0, 0, None], [-1, 2, 3]):
            data['series'][0]['values'] = values
            with self.assertRaises(ValueError): validate_chart(data)
        data = sample(); data.update(type='line', area=True, stacked=True)
        self.assertTrue(validate_chart(data)['area'])

    def test_diagrams_keep_arrows_but_reject_active_content(self):
        for source in ('flowchart LR\n A[开始] --> B[完成]', 'sequenceDiagram\n A->>B: 请求\n B-->>A: 回复',
                       'classDiagram\n Animal <|-- Duck', 'stateDiagram-v2\n [*] --> 开始', 'mindmap\n root((主题))\n  分支'):
            self.assertEqual(validate_diagram(source), source)
        for source in ('---\nconfig: {}\n---\nflowchart LR\n A-->B', 'flowchart LR\n%%{init: {}}%%\nA-->B',
                       'flowchart LR\nclick A "https://example.com"', 'flowchart LR\nA[<img src=x>]',
                       'flowchart LR\nclassDef x fill:url(//example.com/x)', 'flowchart LR\n'+('A-->B\n'*260)):
            with self.subTest(source=source[:80]), self.assertRaises(ValueError):validate_diagram(source)

    def test_persisted_charts_and_diagrams_are_isolated_and_reopen(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ArtifactStore(folder)
            for kind, value in [('chart', sample()), ('diagram', 'flowchart LR\nA-->B')]:
                receipt = store.create({'kind': kind, 'title': '图示 </script><img src=x>', kind: value})
                record = ArtifactStore(folder).read(receipt['id'])
                self.assertIn('renderer_version', record)
                content = store.content(record)
                self.assertIn('visual-document', content)
                self.assertNotIn('</script><img src=x>', content)
                self.assertIn('allow-downloads', standalone(record))
            self.assertIn("connect-src 'none'", VISUAL_CSP)
            self.assertNotIn('allow-same-origin', VISUAL_CSP)
            self.assertIn('webapi.amap.com', CONTENT_CSP)
            self.assertNotIn('amap', VISUAL_CSP)

    def test_cli_publishes_new_kinds_with_real_receipts(self):
        with tempfile.TemporaryDirectory() as folder:
            for kind, data in [('chart', sample()), ('diagram', 'flowchart LR\nA-->B')]:
                proc = subprocess.run([sys.executable, str(Path(__file__).resolve().parents[1] / 'chat_artifact.py'),
                        '--base', folder, 'create-'+kind, '--input', '-'], input=json.dumps({'title': '测试', kind: data}),
                        capture_output=True, text=True, check=True)
                receipt = json.loads(proc.stdout)
                self.assertEqual(receipt['kind'], kind)
                self.assertTrue(ArtifactStore(folder).read(receipt['id']))


if __name__ == '__main__': unittest.main()
