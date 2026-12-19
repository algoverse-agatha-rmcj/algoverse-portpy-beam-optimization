import json
import tempfile
import unittest
from pathlib import Path

from scripts.run_patient_batch import (
    KNOWN_UNUSABLE_PATIENTS,
    comparison_complete,
    ga_complete,
    valid_patient,
    validate_bundle,
)


def synthetic_history():
    return [{"gen": index, "gen_best_fitness": 1.0, "overall_best_fitness": 1.0}
            for index in range(40)]


class BatchValidationTests(unittest.TestCase):
    def test_comparison_key_order_does_not_matter(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "comparison.json"
            payload = {
                "GA": {"downsampled": False, "criteria": [{}] * 10, "objective": 1.0},
                "expert": {"downsampled": False, "criteria": [{}] * 10, "objective": 2.0},
            }
            path.write_text(json.dumps(payload))
            self.assertTrue(comparison_complete(path, False))

    def test_incomplete_comparison_is_not_complete(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "comparison.json"
            path.write_text('{"expert":')
            self.assertFalse(comparison_complete(path, False))

    def test_validation_reports_missing_ga_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = {
                "ga": root / "ga.json",
                "down": root / "down.json",
                "full": root / "full.json",
                "pdf": root / "figure.pdf",
            }
            paths["ga"].write_text(json.dumps({"patient": "Lung_Patient_3"}))
            with self.assertRaisesRegex(RuntimeError, "missing required keys"):
                validate_bundle("Lung_Patient_3", paths, set())



class PatientSelectionTests(unittest.TestCase):
    def test_catalogue_range_is_accepted(self):
        for patient in ("Lung_Patient_2", "Lung_Patient_15", "Lung_Patient_20",
                        "Lung_Patient_202"):
            with self.subTest(patient=patient):
                self.assertTrue(valid_patient(patient))

    def test_patients_outside_the_catalogue_are_rejected(self):
        for patient in ("Lung_Patient_1", "Lung_Patient_203", "Lung_Patient_",
                        "Prostate_Patient_15", "Lung_Patient_15x", ""):
            with self.subTest(patient=patient):
                self.assertFalse(valid_patient(patient))

    def test_known_upstream_data_failures_are_explicitly_excluded(self):
        self.assertEqual(
            KNOWN_UNUSABLE_PATIENTS,
            {"Lung_Patient_12", "Lung_Patient_13"},
        )

    def test_ga_checkpoint_must_belong_to_the_requested_patient(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ga.json"
            payload = {
                "patient": "Lung_Patient_15",
                "k": 7,
                "pop": 20,
                "gens": 40,
                "mutation_rate": 0.15,
                "seed": 0,
                "history": synthetic_history(), "best_fitness": 1.0,
                "pool": [0, 3, 6, 9, 12, 15, 18],
                "best_angles": [0, 3, 6, 9, 12, 15, 18],
            }
            path.write_text(json.dumps(payload))
            self.assertTrue(ga_complete(path, "Lung_Patient_15", set()))
            self.assertFalse(ga_complete(path, "Lung_Patient_16", set()))

    def test_ga_checkpoint_must_match_every_primary_setting(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ga.json"
            base = {
                "patient": "Lung_Patient_21",
                "k": 7,
                "pop": 20,
                "gens": 40,
                "mutation_rate": 0.15,
                "seed": 0,
                "history": synthetic_history(), "best_fitness": 1.0,
                "pool": [0, 3, 6, 9, 12, 15, 18],
                "best_angles": [0, 3, 6, 9, 12, 15, 18],
            }
            path.write_text(json.dumps(base))
            self.assertTrue(
                ga_complete(path, "Lung_Patient_21", set(), {0, 3, 6, 9, 12, 15, 18})
            )
            for field, changed in (
                ("k", 5),
                ("pop", 30),
                ("gens", 60),
                ("mutation_rate", 0.20),
                ("seed", 1),
            ):
                with self.subTest(field=field):
                    payload = dict(base)
                    payload[field] = changed
                    path.write_text(json.dumps(payload))
                    self.assertFalse(
                        ga_complete(path, "Lung_Patient_21", set(), {0, 3, 6, 9, 12, 15, 18})
                    )

    def test_ga_checkpoint_must_match_expected_candidate_pool(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ga.json"
            path.write_text(json.dumps({
                "patient": "Lung_Patient_21",
                "k": 7,
                "pop": 20,
                "gens": 40,
                "mutation_rate": 0.15,
                "seed": 0,
                "history": synthetic_history(), "best_fitness": 1.0,
                "pool": [0, 3, 6, 9, 12, 15, 18],
                "best_angles": [0, 3, 6, 9, 12, 15, 18],
            }))
            self.assertFalse(
                ga_complete(path, "Lung_Patient_21", set(), {0, 3, 6, 9, 12, 15, 21})
            )



class WinnerValidationTests(unittest.TestCase):
    def test_completion_rejects_invalid_winner_shapes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ga.json"
            payload = {
                "patient": "Lung_Patient_42", "k": 7, "pop": 20, "gens": 40,
                "mutation_rate": 0.15, "seed": 0, "history": synthetic_history(), "best_fitness": 1.0,
                "pool": list(range(8)),
            }
            for winner in ([0, 1, 2], [0] * 7, [99] * 7, ["0", 1, 2, 3, 4, 5, 6]):
                with self.subTest(winner=winner):
                    path.write_text(json.dumps({**payload, "best_angles": winner}))
                    self.assertFalse(ga_complete(path, "Lung_Patient_42", set(), set(range(8))))

    def test_bundle_rejects_bad_winner_before_reading_other_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ga.json"
            path.write_text(json.dumps({
                "patient": "Lung_Patient_42", "pool": list(range(8)),
                "best_angles": [99] * 7,
            }))
            with self.assertRaisesRegex(RuntimeError, "winner"):
                validate_bundle("Lung_Patient_42", {"ga": path}, set(), set(range(8)))


class FiniteObjectiveTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.paths = {name: root / f'{name}.json' for name in ('ga', 'down', 'full')}
        self.paths['pdf'] = root / 'synthetic.pdf'
        self.paths['pdf'].write_bytes(b'%PDF synthetic validator sentinel only')
        self.patient = 'Lung_Patient_42'
        self.ga = dict(patient=self.patient, k=7, pop=20, gens=40, mutation_rate=0.15,
                       seed=0, history=synthetic_history(), best_fitness=1.0,
                       pool=list(range(8)), best_angles=list(range(7)))
        self.comparisons = {
            key: {name: dict(beams=list(range(7)), downsampled=downsampled,
                             criteria=[{}] * 10, objective=1.0)
                  for name in ('expert', 'GA')}
            for key, downsampled in (('down', True), ('full', False))}
        self.write()

    def write(self):
        self.paths['ga'].write_text(json.dumps(self.ga))
        for key, value in self.comparisons.items():
            self.paths[key].write_text(json.dumps(value))

    def test_valid_synthetic_bundle_passes_both_completion_gates(self):
        self.assertTrue(ga_complete(self.paths['ga'], self.patient, set()))
        self.assertTrue(comparison_complete(self.paths['down'], True, self.ga))
        validate_bundle(self.patient, self.paths, set())

    def test_nonfinite_or_nonnumeric_best_fitness_is_not_complete(self):
        for value in (float('nan'), float('inf'), float('-inf'), True, '1', None):
            with self.subTest(value=value):
                self.ga['best_fitness'] = value
                self.write()
                self.assertFalse(ga_complete(self.paths['ga'], self.patient, set()))
                with self.assertRaisesRegex(RuntimeError, 'objectives'):
                    validate_bundle(self.patient, self.paths, set())

    def test_nonfinite_generation_scores_are_not_complete(self):
        for field in ('gen_best_fitness', 'overall_best_fitness'):
            for value in (float('nan'), float('inf'), True, None):
                with self.subTest(field=field, value=value):
                    self.ga['history'] = synthetic_history()
                    self.ga['history'][12][field] = value
                    self.write()
                    self.assertFalse(ga_complete(self.paths['ga'], self.patient, set()))
                    with self.assertRaisesRegex(RuntimeError, 'history'):
                        validate_bundle(self.patient, self.paths, set())

    def test_missing_malformed_or_misordered_generations_are_not_complete(self):
        histories = [[], synthetic_history()[:-1], [1.0] * 40,
                     list(reversed(synthetic_history()))]
        for history in histories:
            with self.subTest(history=history):
                self.ga['history'] = history
                self.write()
                self.assertFalse(ga_complete(self.paths['ga'], self.patient, set()))
                with self.assertRaisesRegex(RuntimeError, 'history'):
                    validate_bundle(self.patient, self.paths, set())

    def test_each_comparison_objective_must_be_finite(self):
        for key, downsampled in (('down', True), ('full', False)):
            for name in ('expert', 'GA'):
                for value in (float('nan'), float('inf'), True, '1', None):
                    with self.subTest(key=key, name=name, value=value):
                        self.comparisons[key][name]['objective'] = value
                        self.write()
                        self.assertFalse(comparison_complete(self.paths[key], downsampled, self.ga))
                        with self.assertRaisesRegex(RuntimeError, 'objective'):
                            validate_bundle(self.patient, self.paths, set())
                        self.comparisons[key][name]['objective'] = 1.0
                        self.write()

    def test_missing_objectives_do_not_pass(self):
        self.ga.pop('best_fitness')
        self.write()
        self.assertFalse(ga_complete(self.paths['ga'], self.patient, set()))
        self.ga['best_fitness'] = 1.0
        self.comparisons['full']['GA'].pop('objective')
        self.write()
        with self.assertRaisesRegex(RuntimeError, 'objective'):
            validate_bundle(self.patient, self.paths, set())

    def test_malformed_root_and_ambiguous_pool_types_are_not_complete(self):
        for value in ([], True, 'synthetic'):
            with self.subTest(value=value):
                self.paths['ga'].write_text(json.dumps(value))
                self.assertFalse(ga_complete(self.paths['ga'], self.patient, set()))
                with self.assertRaises(RuntimeError):
                    validate_bundle(self.patient, self.paths, set())
        for pool in ([False, *range(1, 8)], [*range(8), 7], [*range(7), {}]):
            with self.subTest(pool=pool):
                self.ga['pool'] = pool
                self.write()
                self.assertFalse(ga_complete(self.paths['ga'], self.patient, set()))
                with self.assertRaises(RuntimeError):
                    validate_bundle(self.patient, self.paths, set())


if __name__ == "__main__":
    unittest.main()
