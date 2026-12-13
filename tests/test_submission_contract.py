"""Synthetic checks of the student evidence and package boundary."""
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from project import frozen_files, includable
from validate import COMPONENTS, load, validate, validate_record, validate_cost, references
import yaml


class SubmissionContractTests(unittest.TestCase):
    def setUp(self):
        stage = TemporaryDirectory()
        self.addCleanup(stage.cleanup)
        self.root = Path(stage.name)
        for name in COMPONENTS | {"fixtures", "tests", "tools"}:
            (self.root / name).mkdir()
        shutil.copytree(ROOT / "template", self.root / "template")
        group = load(ROOT / "template/group.example.yml")
        for name in [*group["paths"]["dependencies"], group["paths"]["compose"],
                     group["runtime"]["probe_fixture"], "fixtures/scenario-cases.yml",
                     "mqtt_connection.py", "registration_client.py",
                     "README.md", "SCENARIO.md", "RUBRIC.md", "STUDENT-GUIDE.md",
                     "AI-EVIDENCE.md", "GITHUB-ACTIONS.md"]:
            shutil.copy(ROOT / name, self.root / name)
        shutil.copy(ROOT / "template/group.example.yml", self.root / "group.yml")
        for stem in ("group-answer", "cost-benefit", "debugging", "run", "runtime", "tests"):
            self.copy_example(stem, f"evidence/{stem}.yml")
        for stem in ("ai-use", "individual-reflections"):
            self.copy_example(stem, f"evidence/{stem}/00000001.yml")

    def copy_example(self, stem, name):
        target = self.root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / f"template/{stem}.example.yml", target)

    def replace(self, name, before, after):
        path = self.root / name
        text = path.read_text(encoding="utf-8")
        self.assertIn(before, text)
        path.write_text(text.replace(before, after), encoding="utf-8")

    def test_examples_and_authored_fixture(self):
        self.assertEqual(validate(self.root, examples=True)["scenario_id"], "S06")
        # This is a synthetic roster fixture even after placement under evidence/.
        shutil.copy(self.root / "template/group.example.yml", self.root / "group.yml")
        self.assertEqual(validate(self.root, generated=True)["group_id"], "group-demo")

    def test_duplicate_yaml_key_rejected(self):
        self.replace("group.yml", '"scenario_id": "S06",', '"scenario_id": "S06", "scenario_id": "S06",')
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            validate(self.root)

    def test_wrong_scenario_rejected(self):
        self.replace("group.yml", '"S06"', '"S99"')
        with self.assertRaisesRegex(ValueError, "S06"):
            validate(self.root)

    def test_wrong_story_rejected(self):
        self.replace("evidence/group-answer.yml", '"US-07"', '"US-08"')
        with self.assertRaisesRegex(ValueError, "US-0"):
            validate(self.root)

    def test_duplicate_story_rejected(self):
        self.replace("evidence/group-answer.yml", '"US-07"', '"US-01"')
        with self.assertRaisesRegex(ValueError, "Duplicate requirement"):
            validate(self.root)

    def test_wrong_cost_requirement_rejected(self):
        self.replace("evidence/cost-benefit.yml", '"S06-R30"', '"US-07"')
        with self.assertRaisesRegex(ValueError, "S06-R30"):
            validate(self.root)

    def test_cost_difference_uses_prototype_minus_baseline(self):
        self.replace("evidence/cost-benefit.yml", '"difference": -20', '"difference": 20')
        with self.assertRaisesRegex(ValueError, "prototype minus baseline"):
            validate(self.root)

    def test_draft_unknown_timings_validate_without_passing_final_schema(self):
        path = self.root / 'evidence/cost-benefit.yml'
        cost = load(path)
        for name in ('baseline', 'prototype'):
            cost[name] = {'value': None, 'unit': 's'}
        cost['difference'] = None
        del cost['one_time_cost']; del cost['annual_operating_cost']
        path.write_text(yaml.safe_dump(cost))
        draft = validate_record('cost-benefit', path, self.root / 'template', draft=True)
        validate_cost(draft, draft=True)
        with self.assertRaises(ValueError):
            validate_record('cost-benefit', path, self.root / 'template')
        draft['difference'] = 0
        with self.assertRaisesRegex(ValueError, 'null difference'):
            validate_cost(draft, draft=True)
        cost['baseline']['kind'] = 'measured'
        path.write_text(yaml.safe_dump(cost))
        with self.assertRaises(ValueError):
            validate_record('cost-benefit', path, self.root / 'template', draft=True)

    def test_frozen_zip_preserves_supporting_references_and_private_exclusions(self):
        support = ('evidence/pr18/observations.yml','evidence/f02-investigation.yml',
                   'tests/check.cjs','evidence/f04/initial-outage-390.png')
        for name in support:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'synthetic supporting fixture\n')
        answer = load(self.root / 'evidence/group-answer.yml')
        answer['requirements'][0]['evidence_refs'] += list(support)
        (self.root / 'evidence/group-answer.yml').write_text(yaml.safe_dump(answer))
        (self.root / 'evidence/pr18/secrets.yml').write_text('excluded synthetic secret')
        def git(*args):
            return subprocess.check_output(['git', *args], cwd=self.root)
        git('init'); git('add','.')
        git('-c','user.name=Fixture','-c','user.email=synthetic@example.invalid',
            'commit','-m','Synthetic reference fixture')
        blobs = dict(frozen_files(git('rev-parse','HEAD').decode().strip(), self.root))
        self.assertTrue(set(support) <= set(blobs))
        self.assertNotIn('evidence/pr18/secrets.yml', blobs)
        archive = self.root / 'synthetic.zip'
        with zipfile.ZipFile(archive,'w') as output:
            for name,data in blobs.items(): output.writestr(name,data)
        unpacked = self.root / 'unpacked'
        with zipfile.ZipFile(archive) as source: source.extractall(unpacked)
        references(unpacked, load(unpacked / 'evidence/group-answer.yml'))

    def test_escaping_evidence_path_rejected(self):
        self.replace("evidence/group-answer.yml", "SCENARIO.md", "../SCENARIO.md")
        with self.assertRaisesRegex(ValueError, "Invalid repository path"):
            validate(self.root)

    def test_unquoted_student_id_rejected(self):
        self.replace("group.yml", '"00000001"', "10000001")
        with self.assertRaisesRegex(ValueError, "not of type"):
            validate(self.root)

    def test_additional_individual_record_rejected(self):
        self.copy_example("ai-use", "evidence/ai-use/00000002.yml")
        with self.assertRaisesRegex(ValueError, "expected one YAML"):
            validate(self.root)

    def test_cross_revision_records_rejected(self):
        self.replace("evidence/runtime.yml", "a" * 40, "b" * 40)
        with self.assertRaisesRegex(ValueError, "SHAs differ"):
            validate(self.root, generated=True)

    def test_zip_uses_committed_blobs_despite_export_and_line_endings(self):
        def git(*args):
            return subprocess.run(["git", *args], cwd=self.root, check=True,
                                  stdout=subprocess.PIPE).stdout

        git("init")
        git("config", "core.autocrlf", "true")
        git("config", "core.eol", "crlf")
        (self.root / ".gitattributes").write_bytes(
            b"*.txt text eol=crlf\nignored.txt export-ignore\nsubstituted.txt export-subst\n")
        expected = {"ignored.txt": b"retained\n", "substituted.txt": b"$Format:%H$\n"}
        for name, data in expected.items():
            (self.root / name).write_bytes(data)
        git("add", ".gitattributes", *expected)
        git("-c", "user.name=Fixture", "-c", "user.email=synthetic@example.invalid",
            "commit", "-m", "Synthetic export fixture")
        blobs = dict(frozen_files("HEAD", self.root))
        self.assertEqual({name: blobs[name] for name in expected}, expected)

    def test_zip_exclusion_policy(self):
        for name in ("internals/SETUP.md", ".github/workflows/check-project.yml",
                     "evidence/observation.txt", "evidence/ai-use/example.yml",
                     "staff/fixture.json", "debug.log", "private/notes.yml",
                     "backend-api/.env", "node_modules/dependency/package.json",
                     "evidence/pr18/secrets.yml", "evidence/pr18/private/observation.yml",
                     "evidence/f04/unapproved.png", "docs/pr18/private/figure.png"):
            with self.subTest(name=name):
                self.assertFalse(includable(name))
        for name in ("group.yml", "evidence/group-answer.yml", "evidence/ai-use/00000001.yml",
                     "backend-api/Dockerfile", "fixtures/baseline-temperature.json",
                     "evidence/f03-investigation.yml", "evidence/pr18/capture.yml",
                     "tests/browser.cjs", "docs/pr18/control-390.png"):
            with self.subTest(name=name):
                self.assertTrue(includable(name))


if __name__ == "__main__":
    unittest.main()
