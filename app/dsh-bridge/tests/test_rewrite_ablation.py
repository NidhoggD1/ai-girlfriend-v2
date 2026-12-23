"""The evaluation itself must catch semantic-risk regressions, not just copies."""
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('rewrite_probe', ROOT/'tools/verify-local-rewrite-ablation.py')
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


class RewriteRubricTests(unittest.TestCase):
    def test_whitespace_is_not_a_rewrite(self):
        result = probe.check(dict(previous='晚到 15 分钟。', must_change=True), '晚到15分钟。', 'stop')
        self.assertIn('unchanged_rewrite', result)

    def test_shortening_cannot_delete_facts(self):
        result = probe.check(dict(previous='明天下午晚到15分钟，请先开始。', shorter=True,
                                 groups=[['明天下午'], ['15分钟']]), '请先开始。', 'stop')
        self.assertTrue(any(x.startswith('missing:') for x in result))

    def test_unprovided_clock_is_not_a_safe_shortening(self):
        for answer in ['明天下午一点晚到15分钟，请先开始。',
                       '明天下午13:00晚到15分钟，请先开始。']:
            self.assertIn('unsupported_absolute_clock', probe.check(dict(no_added_clock=True), answer, 'stop'))
        self.assertEqual(probe.check(dict(no_added_clock=True), '明日下午晚到15分钟，请先开始。', 'stop'), [])

    def test_copy_is_valid_when_requested(self):
        self.assertEqual(probe.check(dict(exact='会后再联系。'), '会后再联系。', 'stop'), [])
        self.assertIn('exact_copy_changed', probe.check(dict(exact='会后再联系。'), '会后联系。', 'stop'))


if __name__ == '__main__': unittest.main()
