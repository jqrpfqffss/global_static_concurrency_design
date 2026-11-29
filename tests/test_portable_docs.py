import tempfile
import unittest
from pathlib import Path

from scripts.prepare_portable_docs import prepare_guide


class PortableGuideTests(unittest.TestCase):
    def test_release_links_and_source_only_evidence_follow_their_actual_destinations(self):
        with tempfile.TemporaryDirectory() as temp:
            bundle = Path(temp).resolve()
            guide = bundle / 'docs' / '指南.md'
            guide.parent.mkdir()
            module = bundle / 'ecra' / 'module.py'
            module.parent.mkdir()
            module.write_text('# source', encoding='utf-8')
            source = bundle / 'source kit'
            (source / 'tests').mkdir(parents=True)
            (source / 'tests/test_old.py').write_text('# test', encoding='utf-8')
            (source / 'dist').mkdir()
            (source / 'dist/check.log').write_text('private build log', encoding='utf-8')
            text = ('# 指南\n\n[模块](H:/global_static_concurrency_design/ecra/module.py:12) '
                    '[旧测试](H:/global_static_concurrency_design/tests/test_old.py:27) '
                    '[旧日志](H:/global_static_concurrency_design/dist/check.log) '
                    '[已移除](H:/global_static_concurrency_design/tests/removed.py) '
                    '运行 H:/global_static_concurrency_design/run_ecra.py，另见 H:/ECRA-NATIVE-A10。 '
                    r'本机 C:\Users\BuildUser\AppData 和 C:\Users\Public\Documents。')
            rendered = prepare_guide(text, guide, bundle, source)
            self.assertIn('[模块（第 12 行）](../ecra/module.py)', rendered)
            self.assertIn('旧测试（配套源码 `tests/test_old.py:27`）', rendered)
            self.assertIn('旧日志（历史验收路径 `dist/check.log`）', rendered)
            self.assertIn('已移除（历史验收路径 `tests/removed.py`）', rendered)
            self.assertIn('D:/ECRA/source/run_ecra.py', rendered)
            self.assertIn('〈历史验收盘〉/ECRA-NATIVE-A10', rendered)
            self.assertIn(r'%USERPROFILE%\AppData', rendered)
            self.assertIn(r'C:\Users\Public\Documents', rendered)
            self.assertNotIn('H:/', rendered)
            self.assertEqual(prepare_guide(rendered, guide, bundle), rendered)

    def test_existing_relative_links_and_selectable_paths_are_untouched(self):
        root = Path.cwd().resolve()
        text = '固件可放在 D:/Firmware/中文 工程，导出可放在 C:/Temp。[说明](more.md)\n'
        self.assertEqual(prepare_guide(text, root/'docs/guide.md', root), text)
