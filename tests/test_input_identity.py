"""Forward input identity using fabricated files; no patient data or solves."""

import importlib.util
from pathlib import Path
import shutil
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from scripts import experiment_protocol as protocol


class InputIdentityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.patient = self.root / 'data' / 'Synthetic_Patient'
        self.patient.mkdir(parents=True)
        (self.patient / 'PlannerBeams.json').write_text('{"IDs": [0, 1]}')
        (self.patient / 'Beams').mkdir()
        self.matrix = self.patient / 'Beams' / 'Beam_0_Data.h5'
        self.matrix.write_bytes(b'synthetic matrix A')
        (self.patient / 'StructureSet_MetaData.json').write_text('{"synthetic": true}')
        package = self.root / 'synthetic-portpy'
        configs = {
            'config_files/clinical_criteria/Default/Lung_2Gy_30Fx.json': b'{"synthetic": "clinical"}',
            'config_files/optimization_params/optimization_params_Lung_2Gy_30Fx.json': b'{"synthetic": "optimization"}',
        }
        self.configs = {name: package / name for name in configs}
        for name, content in configs.items():
            self.configs[name].parent.mkdir(parents=True, exist_ok=True)
            self.configs[name].write_bytes(content)
        paths = patch.object(protocol, '_portpy_config_paths', return_value=self.configs)
        paths.start()
        self.addCleanup(paths.stop)
        self.provenance = {
            'ga_source_bundle_sha256': 'synthetic source',
            'portpy_source_bundle_sha256': 'synthetic PortPy source',
            'python_version': 'synthetic Python version',
            'packages': {name: 'synthetic version' for name in ('portpy', 'numpy', 'cvxpy', 'mosek')},
        }
        provenance = patch.object(protocol, 'code_provenance', return_value=self.provenance)
        provenance.start()
        self.addCleanup(provenance.stop)

    def manifest(self, data_dir=None):
        return protocol.build_run_manifest(
            patient='Synthetic_Patient', candidate_pool=range(7),
            angle_map={i: i * 15.0 for i in range(7)}, clinician_beams=[0, 1],
            config=protocol.primary_scientific_config(), repo_root=self.root,
            data_dir=data_dir or self.root / 'data')

    def test_same_size_matrix_change_invalidates_cache(self):
        before = self.manifest()
        self.matrix.write_bytes(b'synthetic matrix B')
        after = self.manifest()
        self.assertNotEqual(before['cache_identity_sha256'], after['cache_identity_sha256'])
        payload = protocol.cache_payload(before['cache_identity'], [])
        with self.assertRaisesRegex(RuntimeError, 'protocol mismatch'):
            protocol.validated_cache_entries(payload, after['cache_identity'])

    def test_structure_metadata_change_invalidates_cache(self):
        before = self.manifest()
        (self.patient / 'StructureSet_MetaData.json').write_text('{"synthetic": false}')
        self.assertNotEqual(before['cache_identity_sha256'], self.manifest()['cache_identity_sha256'])

    def test_each_actual_solve_configuration_is_bound(self):
        for path in self.configs.values():
            with self.subTest(path=path.name):
                before = self.manifest()
                path.write_bytes(path.read_bytes() + b' ')
                self.assertNotEqual(before['cache_identity_sha256'], self.manifest()['cache_identity_sha256'])

    def test_solver_and_array_package_versions_change_cache_identity(self):
        for name in ('numpy', 'cvxpy', 'mosek'):
            with self.subTest(package=name):
                before = self.manifest()['cache_identity_sha256']
                self.provenance['packages'][name] = 'synthetic changed version'
                self.assertNotEqual(before, self.manifest()['cache_identity_sha256'])
        before = self.manifest()['cache_identity_sha256']
        self.provenance['python_version'] = 'synthetic changed Python'
        self.assertNotEqual(before, self.manifest()['cache_identity_sha256'])

    def test_file_addition_removal_and_rename_change_identity(self):
        before = self.manifest()['cache_identity_sha256']
        added = self.patient / 'CT_Data.h5'
        added.write_bytes(b'additional synthetic input')
        after = self.manifest()['cache_identity_sha256']
        self.assertNotEqual(before, after)
        renamed = self.patient / 'CT_renamed_Data.h5'
        added.rename(renamed)
        self.assertNotEqual(after, self.manifest()['cache_identity_sha256'])
        renamed.unlink()
        self.assertEqual(before, self.manifest()['cache_identity_sha256'])

    def test_location_and_timestamps_do_not_change_byte_identity(self):
        before = self.manifest()['cache_identity_sha256']
        self.matrix.touch()
        self.assertEqual(before, self.manifest()['cache_identity_sha256'])
        copied = self.root / 'copied-data'
        shutil.copytree(self.patient.parent, copied)
        self.assertEqual(before, self.manifest(copied)['cache_identity_sha256'])

    def test_snapshot_contains_relative_names_sizes_and_hashes(self):
        manifest = self.manifest()
        inputs = manifest['input_provenance']
        self.assertEqual(manifest['manifest_schema'], 2)
        self.assertEqual(inputs['patient_files']['Beams/Beam_0_Data.h5']['bytes'], self.matrix.stat().st_size)
        self.assertEqual(set(inputs['portpy_config_files']), set(self.configs))
        self.assertEqual(inputs['patient_files_sha256'], manifest['cache_identity']['patient_files_sha256'])
        self.assertNotIn(str(self.root), protocol.canonical_json(inputs))

    def test_missing_empty_or_plannerless_inputs_fail(self):
        missing = self.root / 'missing'
        with self.assertRaises(RuntimeError):
            protocol.patient_input_files(missing)
        missing.mkdir()
        with self.assertRaisesRegex(RuntimeError, 'empty'):
            protocol.patient_input_files(missing)
        (self.patient / 'PlannerBeams.json').unlink()
        with self.assertRaisesRegex(RuntimeError, 'PlannerBeams'):
            self.manifest()

    def test_unreadable_file_hash_is_not_silently_recorded_as_null(self):
        with patch.object(protocol, 'file_sha256', return_value=None):
            with self.assertRaisesRegex(RuntimeError, 'cannot fingerprint'):
                self.manifest()

    def test_mutation_during_hash_is_refused(self):
        original = protocol.file_sha256
        def hashing(path):
            result = original(path)
            if path == self.matrix:
                path.write_bytes(b'synthetic changed during scan')
            return result
        with patch.object(protocol, 'file_sha256', side_effect=hashing):
            with self.assertRaisesRegex(RuntimeError, 'changed while fingerprinting'):
                self.manifest()

    def test_new_file_during_scan_is_refused(self):
        original = protocol.file_sha256
        def hashing(path):
            result = original(path)
            if path == self.matrix:
                (self.patient / 'new.h5').write_bytes(b'synthetic addition')
            return result
        with patch.object(protocol, 'file_sha256', side_effect=hashing):
            with self.assertRaisesRegex(RuntimeError, 'file set changed'):
                self.manifest()

    def test_late_mutation_of_already_hashed_file_is_refused(self):
        original = protocol.file_sha256
        def hashing(path):
            result = original(path)
            if path.name == 'StructureSet_MetaData.json':
                self.matrix.write_bytes(b'synthetic late mutation')
            return result
        with patch.object(protocol, 'file_sha256', side_effect=hashing):
            with self.assertRaisesRegex(RuntimeError, 'changed while fingerprinting'):
                self.manifest()

    def test_symlinked_files_and_directories_are_refused_before_hashing(self):
        external = self.root / 'unrelated-private-fixture'
        external.mkdir()
        secret = external / 'file'
        secret.write_bytes(b'synthetic unrelated bytes')
        for link, target in [(self.patient / 'linked-file', secret),
                             (self.patient / 'linked-directory', external)]:
            with self.subTest(link=link.name):
                link.symlink_to(target, target_is_directory=target.is_dir())
                with patch.object(protocol, 'file_sha256', side_effect=AssertionError('linked target read')):
                    with self.assertRaises(RuntimeError):
                        self.manifest()
                link.unlink()

    def test_unreadable_directory_is_not_omitted(self):
        def walk(root, onerror, followlinks):
            onerror(PermissionError('synthetic denied directory'))
            return iter([])
        with patch.object(protocol.os, 'walk', side_effect=walk):
            with self.assertRaises(PermissionError):
                self.manifest()

    def test_missing_or_changed_solve_config_fails(self):
        path = next(iter(self.configs.values()))
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            self.manifest()

    def test_schema_one_cache_is_rejected_without_rewriting_it(self):
        identity = self.manifest()['cache_identity']
        legacy = dict(cache_schema=1, identity=identity, identity_sha256=protocol.fingerprint(identity), entries=[])
        before = protocol.canonical_json(legacy)
        with self.assertRaisesRegex(RuntimeError, 'legacy or unreadable'):
            protocol.validated_cache_entries(legacy, identity)
        self.assertEqual(before, protocol.canonical_json(legacy))

    def test_nested_patient_name_cannot_expand_the_input_read_scope(self):
        with patch.object(protocol, 'patient_input_files', side_effect=AssertionError('expanded scope')):
            with self.assertRaises(ValueError):
                protocol.build_run_manifest(patient='../external', candidate_pool=[], angle_map={},
                    clinician_beams=[], config=protocol.primary_scientific_config(),
                    repo_root=self.root, data_dir=self.root)


class CacheEntryTests(unittest.TestCase):
    def setUp(self):
        self.identity = dict(patient='Synthetic_Patient', candidate_pool=[0, 1, 2, 3], beam_count=3)

    def validate(self, entries):
        return protocol.validated_cache_entries(protocol.cache_payload(self.identity, entries), self.identity)

    def test_valid_entries_keep_timing_optional_and_failure_penalty_finite(self):
        entries = [dict(beams=[0, 1, 2], score=12.5, seconds=0),
                   dict(beams=[1, 2, 3], score=1e12)]
        self.assertEqual(self.validate(entries), entries)

    def test_invalid_beam_shapes_and_domains_are_refused(self):
        for beams in ([0, 0, 1], [0, 1], [0, 1, 99], [False, 1, 2], [0.0, 1, 2], '012', None):
            with self.subTest(beams=beams), self.assertRaises(RuntimeError):
                self.validate([dict(beams=beams, score=12.5)])

    def test_duplicate_sets_cannot_silently_overwrite_scores(self):
        with self.assertRaisesRegex(RuntimeError, 'duplicate'):
            self.validate([dict(beams=[0, 1, 2], score=12.5),
                           dict(beams=[2, 1, 0], score=1.0)])

    def test_nonfinite_or_nonnumeric_scores_are_refused(self):
        for score in (float('nan'), float('inf'), float('-inf'), True, '12.5', None):
            with self.subTest(score=score), self.assertRaises(RuntimeError):
                self.validate([dict(beams=[0, 1, 2], score=score)])

    def test_invalid_solve_times_are_refused(self):
        for seconds in (-1, float('nan'), float('inf'), True, '1', None):
            with self.subTest(seconds=seconds), self.assertRaises(RuntimeError):
                self.validate([dict(beams=[0, 1, 2], score=12.5, seconds=seconds)])

    def test_late_invalid_entry_does_not_mutate_or_accept_the_payload(self):
        entries = [dict(beams=[0, 1, 2], score=12.5), None]
        before = protocol.canonical_json(entries)
        with self.assertRaises(RuntimeError):
            self.validate(entries)
        self.assertEqual(before, protocol.canonical_json(entries))

    def test_missing_or_invalid_expected_domain_is_refused_even_for_empty_cache(self):
        for identity in ({}, dict(candidate_pool=[0, 0, 1], beam_count=3),
                         dict(candidate_pool=[0, 1], beam_count=3),
                         dict(candidate_pool=[False, 1, 2], beam_count=3)):
            with self.subTest(identity=identity), self.assertRaises(RuntimeError):
                protocol.validated_cache_entries(protocol.cache_payload(identity, []), identity)


class InstalledConfigPathTests(unittest.TestCase):
    def test_resolves_the_two_paths_used_by_data_explorer(self):
        with patch.object(importlib.util, 'find_spec', return_value=SimpleNamespace(
                submodule_search_locations=['/synthetic/portpy'])):
            paths = protocol._portpy_config_paths(protocol.PROTOCOL_NAME)
        self.assertEqual(set(paths), {
            'config_files/clinical_criteria/Default/Lung_2Gy_30Fx.json',
            'config_files/optimization_params/optimization_params_Lung_2Gy_30Fx.json'})

    def test_missing_installation_and_path_protocol_are_refused(self):
        with patch.object(importlib.util, 'find_spec', return_value=None):
            with self.assertRaises(RuntimeError):
                protocol._portpy_config_paths(protocol.PROTOCOL_NAME)
        with self.assertRaises(ValueError):
            protocol._portpy_config_paths('../external')


if __name__ == '__main__':
    unittest.main()
