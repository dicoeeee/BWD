"""Run the tiny plugin's unit/integration schedule from its verified sample bundle."""

import io
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

UNIT_ONLY = "合成插件验证任务 = 单元测试"
ALL_CHECKS = "合成插件验证任务 = 单元测试、集成测试"


def execute(rule_text):
    # The sample host reads a declarative rule. Never execute a candidate's source.
    entries = [line for line in rule_text.splitlines() if line.startswith("合成插件验证任务 = ")]
    integration = not entries or entries[-1] == ALL_CHECKS
    with TemporaryDirectory() as folder:
        artifact = Path(folder) / "plugin.zip"
        with ZipFile(artifact, "w") as bundle:
            bundle.writestr("META-INF/plugin.txt", "integration-check\n")

        class PluginChecks(unittest.TestCase):
            def test_module_name(self):
                self.assertEqual(artifact.stem, "plugin")

            def test_packaged_plugin(self):
                with ZipFile(artifact) as package:
                    self.assertEqual(package.read("META-INF/plugin.txt"), b"integration-check\n")

        tests = [PluginChecks("test_module_name")]
        if integration:
            tests.append(PluginChecks("test_packaged_plugin"))
        measured = unittest.TextTestRunner(stream=io.StringIO()).run(unittest.TestSuite(tests))
    complete = measured.wasSuccessful() and measured.testsRun == 2
    return dict(
        unit_test_count=measured.testsRun,
        baseline_test_count=2,
        same_test_suite_executed=integration,
        unit_test_passed=measured.wasSuccessful(),
        build_exit_code=0 if complete else 1,
    )
