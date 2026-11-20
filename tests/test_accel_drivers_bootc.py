"""Check accelerator task contracts without a privileged test host."""

import copy
import pathlib
import re
import shlex
import unittest

import jinja2
import yaml


ROOT = pathlib.Path(__file__).resolve().parents[1]
ROLE = ROOT / 'roles' / 'edpm_accel_drivers'


def load_yaml(relative_path):
    with (ROLE / relative_path).open() as source:
        return yaml.safe_load(source)


def task_named(relative_path, name):
    return next(task for task in load_yaml(relative_path)
                if task.get('name') == name)


def as_bool(value):
    return value is True or str(value).lower() in ('true', 'yes', '1', 'on')


class AccelDriverContractTest(unittest.TestCase):
    def setUp(self):
        self.environment = jinja2.Environment(
            undefined=jinja2.StrictUndefined,
            keep_trailing_newline=True,
            trim_blocks=True,
        )
        self.environment.filters['bool'] = as_bool
        self.environment.filters['quote'] = shlex.quote
        self.environment.filters['regex_replace'] = (
            lambda value, pattern, replacement:
            re.sub(pattern, replacement, value))
        self.environment.tests['match'] = (
            lambda value, pattern: re.match(pattern, value) is not None)
        self.environment.tests['search'] = (
            lambda value, pattern: re.search(pattern, value) is not None)
        self.config = copy.deepcopy(
            load_yaml('defaults/main.yml')['edpm_accel_drivers'])
        self.config['vendors']['nvidia_gpu']['enabled'] = True
        self.config['bootc']['injector']['image'] = (
            'registry.example/driver@sha256:' + 'a' * 64)
        self.context = {
            '_edpm_accel_drivers_config': self.config,
            '_edpm_accel_drivers_enabled_vendors': ['nvidia_gpu'],
            '_edpm_accel_drivers_supply': 'container-injected',
            '_edpm_accel_drivers_bootc': True,
            '_edpm_accel_drivers_uname': {'stdout': '6.12.0-test'},
            '_edpm_accel_drivers_image': {'Id': 'b' * 64},
            '_edpm_accel_drivers_module_info': {
                'filename': '/opt/lib/modules/6.12.0-test/extra/nvidia.ko',
                'version': '1.0',
                'vermagic': '6.12.0-test SMP preempt mod_unload',
                'sig_key': 'test-key',
            },
            '_edpm_accel_drivers_runtime_prefix': '',
        }

    def assertions_pass(self, path, name, **context):
        task = task_named(path, name)
        values = self.context | context
        return all(self.environment.compile_expression(expression)(values)
                   for expression in task['ansible.builtin.assert']['that'])

    def declaration_passes(self):
        return self.assertions_pass(
            'tasks/injector.yml', 'Validate the driver container declaration')

    def module_passes(self):
        return self.assertions_pass(
            'tasks/validate_module.yml',
            'Validate module compatibility and signature metadata')

    def render_quadlet(self):
        template = self.environment.from_string(
            (ROLE / 'templates/quadlet/accel_driver.container.j2').read_text())
        return template.render(self.context)

    def test_default_bootc_supply_is_container(self):
        self.assertEqual('container-injected',
                         self.config['bootc']['driver_supply'])

    def test_supply_dispatch_preserves_mutable_package_defaults(self):
        expression = task_named(
            'tasks/setup_config.yml',
            'Select driver supply and reset validation results'
        )['ansible.builtin.set_fact']['_edpm_accel_drivers_supply']
        template = self.environment.from_string(expression)
        self.config['bootc']['injector']['image'] = ''
        self.assertEqual('package', template.render(self.context).strip())
        self.assertEqual('container-injected', template.render(
            self.context, ansible_local={'bootc': True}).strip())
        self.config['bootc']['injector']['image'] = 'sha256:' + 'a' * 64
        self.assertEqual('container-injected',
                         template.render(self.context).strip())

    def test_image_supply_and_none_are_explicit_on_bootc(self):
        expression = task_named(
            'tasks/setup_config.yml',
            'Select driver supply and reset validation results'
        )['ansible.builtin.set_fact']['_edpm_accel_drivers_supply']
        template = self.environment.from_string(expression)
        for supply in ('image', 'none'):
            with self.subTest(supply=supply):
                self.config['bootc']['driver_supply'] = supply
                self.assertEqual(supply, template.render(
                    self.context, ansible_local={'bootc': True}).strip())

    def test_prefixed_unit_names_are_rejected(self):
        self.config['bootc']['injector']['unit_name'] = 'edpm_accel_driver'
        self.assertFalse(self.declaration_passes())

    def test_staged_bootc_deployment_cannot_validate_the_running_root(self):
        self.context['_edpm_accel_drivers_status'] = {
            'booted': {'image': {'image': {'image': 'registry/os:latest'},
                                 'imageDigest': 'sha256:' + 'a' * 64}},
            'staged': None,
        }
        path = 'tasks/validate_bootc.yml'
        name = 'Require a booted image before validating its drivers'
        self.assertTrue(self.assertions_pass(path, name))
        self.context['_edpm_accel_drivers_status']['staged'] = {'image': {}}
        self.assertFalse(self.assertions_pass(path, name))

    def test_wrong_os_image_is_rejected(self):
        self.context['_edpm_accel_drivers_status'] = {
            'booted': {'image': {'image': {'image': 'registry/os:latest'},
                                 'imageDigest': 'sha256:' + 'a' * 64}},
            'staged': None,
        }
        self.config['bootc']['expected_image'] = 'registry/other:latest'
        self.assertFalse(self.assertions_pass(
            'tasks/validate_bootc.yml',
            'Require a booted image before validating its drivers'))

    def test_digest_identity_matches_a_booted_tagged_reference(self):
        self.context['_edpm_accel_drivers_status'] = {
            'booted': {'image': {
                'image': {'image': 'registry:5000/os:latest'},
                'imageDigest': 'sha256:' + 'a' * 64}},
            'staged': None,
        }
        self.config['bootc']['expected_image'] = (
            'registry:5000/os@sha256:' + 'a' * 64)
        self.assertTrue(self.assertions_pass(
            'tasks/validate_bootc.yml',
            'Require a booted image before validating its drivers'))

    def test_mounts_cannot_replace_the_validated_module_tree(self):
        self.context['_edpm_accel_drivers_container_modules'] = (
            '/opt/lib/modules')
        path = 'tasks/injector.yml'
        name = 'Require read-only explicit bind mounts'
        for mount in ('/host:/opt:ro', '/host:/opt/lib:ro',
                      '/host:/opt/lib/modules:ro',
                      '/host:/opt/lib/modules/kernel:ro',
                      '/host:/usr/lib/modules:ro', '/host:/config:rw'):
            with self.subTest(mount=mount):
                self.assertFalse(self.assertions_pass(path, name, item=mount))
        self.assertTrue(self.assertions_pass(
            path, name, item='/host/config:/config:ro'))

    def test_digest_and_local_image_ids_are_accepted(self):
        self.assertTrue(self.declaration_passes())
        self.config['bootc']['injector']['image'] = 'sha256:' + 'c' * 64
        self.assertTrue(self.declaration_passes())

    def test_missing_image_and_mutable_tags_are_rejected(self):
        for image in ('', 'registry.example/driver:latest',
                      'registry.example/driver@sha256:abc'):
            with self.subTest(image=image):
                self.config['bootc']['injector']['image'] = image
                self.assertFalse(self.declaration_passes())

    def test_development_tag_requires_explicit_non_strict_mode(self):
        self.config['bootc']['injector']['image'] = 'localhost/driver:test'
        self.config['bootc']['strict'] = False
        self.assertTrue(self.declaration_passes())

    def test_wrong_kernel_declaration_is_rejected(self):
        self.config['bootc']['injector']['expected_vermagic'] = 'other SMP'
        self.assertFalse(self.declaration_passes())

    def test_wrong_module_or_multiple_vendors_are_rejected(self):
        self.config['bootc']['injector']['module'] = 'amdgpu'
        self.assertFalse(self.declaration_passes())
        self.config['bootc']['injector']['module'] = 'nvidia'
        self.context['_edpm_accel_drivers_enabled_vendors'].append('amd_gpu')
        self.assertFalse(self.declaration_passes())

    def test_injector_cannot_require_a_baked_payload(self):
        self.config['bootc']['require_initramfs_payload'] = True
        self.assertFalse(self.declaration_passes())

    def test_valid_module_metadata(self):
        self.assertTrue(self.module_passes())

    def test_wrong_actual_vermagic_is_rejected(self):
        module = self.context['_edpm_accel_drivers_module_info']
        module['vermagic'] = 'other SMP'
        self.assertFalse(self.module_passes())

    def test_unsigned_module_is_rejected(self):
        self.context['_edpm_accel_drivers_module_info']['sig_key'] = ''
        self.assertFalse(self.module_passes())

    def test_driver_version_mismatch_is_rejected(self):
        self.config['bootc']['expected_driver_version'] = '2.0'
        self.assertFalse(self.module_passes())

    def test_metadata_cannot_inject_systemd_directives(self):
        self.context['_edpm_accel_drivers_module_info']['version'] = '1%v'
        self.assertFalse(self.module_passes())

    def test_native_entrypoint_without_kolla_configuration(self):
        rendered = self.render_quadlet()
        self.assertNotIn('Exec=', rendered)
        self.assertNotIn('kolla', rendered.lower())
        self.assertNotIn('config.json', rendered)
        self.assertIn('Image=' + 'b' * 64, rendered)
        self.assertIn('Pull=never', rendered)
        self.assertIn('# config_hash=', rendered)

    def test_quadlet_orders_consumers_after_health_readiness(self):
        rendered = self.render_quadlet()
        self.assertIn('Notify=healthy', rendered)
        self.assertIn('HealthOnFailure=kill', rendered)
        self.assertIn('Before=edpm_libvirt.target edpm_nova_compute.service',
                      rendered)
        self.assertIn('ExecStartPre=/usr/bin/test %v = 6.12.0-test', rendered)
        self.assertIn('WantedBy=multi-user.target', rendered)
        self.assertIn('PodmanArgs=--privileged', rendered)

    def test_optional_native_command_and_healthcheck(self):
        self.config['bootc']['injector']['command'] = '--load-and-wait'
        self.config['bootc']['injector']['healthcheck'] = 'test -f /run/ready'
        rendered = self.render_quadlet()
        self.assertIn('Exec=--load-and-wait', rendered)
        self.assertIn('HealthCmd=test -f /run/ready', rendered)

    def test_empty_consumer_list_omits_ordering_directive(self):
        self.config['bootc']['injector']['before'] = []
        self.assertNotIn('Before=', self.render_quadlet())

    def test_mig_and_sriov_use_the_running_injector(self):
        self.context.update({
            '_edpm_accel_drivers_runtime_prefix':
                '/usr/bin/podman exec accel_driver',
            'index': 0, 'idx': 0, 'geometry': '1g.5gb',
            'bdf': '0000:01:00.0', 'vf0_bdf': '0000:01:00.1',
        })
        for filename in ('edpm_nvidia_mig_apply.service.j2',
                         'edpm_nvidia_sriov_manage.service.j2'):
            with self.subTest(filename=filename):
                rendered = self.environment.from_string(
                    (ROLE / 'templates' / filename).read_text()
                ).render(self.context)
                self.assertIn('After=edpm_accel_driver.service', rendered)
                self.assertIn('Requires=edpm_accel_driver.service', rendered)
                self.assertIn('/usr/bin/podman exec accel_driver', rendered)

    def test_initramfs_presence_is_optional_only_for_image_supply(self):
        path = 'tasks/validate_initramfs.yml'
        name = 'Enforce the declared initramfs driver supply'
        self.context['_edpm_accel_drivers_initramfs_modules'] = []
        self.assertTrue(self.assertions_pass(path, name))
        self.context['_edpm_accel_drivers_initramfs_modules'] = ['nvidia.ko']
        self.assertFalse(self.assertions_pass(path, name))
        self.context['_edpm_accel_drivers_supply'] = 'image'
        self.assertTrue(self.assertions_pass(path, name))
        self.config['bootc']['require_initramfs_payload'] = True
        self.context['_edpm_accel_drivers_initramfs_modules'] = []
        self.assertFalse(self.assertions_pass(path, name))

    def test_initramfs_comparison_fails_on_stale_or_unreadable_payload(self):
        path = 'tasks/validate_initramfs_module.yml'
        name = 'Require a consistent image and initramfs driver payload'
        self.context['_edpm_accel_drivers_runtime_sha256'] = {
            'rc': 0, 'stdout': 'abc /lib/modules/test/nvidia.ko'}
        self.context['_edpm_accel_drivers_initramfs_sha256'] = {
            'rc': 0, 'stdout': 'abc -'}
        self.assertTrue(self.assertions_pass(path, name))
        payload = self.context['_edpm_accel_drivers_initramfs_sha256']
        payload['stdout'] = 'def -'
        self.assertFalse(self.assertions_pass(path, name))
        self.context['_edpm_accel_drivers_initramfs_sha256'] = {
            'rc': 1, 'stdout': 'abc -'}
        self.assertFalse(self.assertions_pass(path, name))

    def test_module_blacklist_is_detected_without_trailing_newline(self):
        self.context['item'] = 'nvidia_gpu'
        for policy in ('blacklist nvidia', 'install nvidia /bin/false'):
            with self.subTest(policy=policy):
                self.context['_edpm_accel_drivers_modprobe_config'] = {
                    'stdout': policy}
                self.assertFalse(self.assertions_pass(
                    'tasks/validate_bootc.yml',
                    'Require accelerator modules to remain loadable'))

    def test_partial_rpm_query_failure_cannot_hide_dkms(self):
        self.context['_edpm_accel_drivers_build_managers'] = {
            'rc': 1,
            'stdout_lines': ['dkms', 'package akmods is not installed'],
        }
        self.assertFalse(self.assertions_pass(
            'tasks/validate_bootc.yml',
            'Enforce the RHOSO prebuilt driver policy'))

    def test_kernel_arguments_remain_outside_the_role(self):
        source = (ROLE / 'tasks/boot_config.yml').read_text()
        self.assertNotIn('grub2-mkconfig', source)
        for path in (ROLE / 'tasks').glob('*.yml'):
            self.assertNotIn('--update-kernel', path.read_text())
            self.assertNotIn('--update-bls-cmdline', path.read_text())

    def test_new_defaults_have_matching_argument_specs(self):
        options = load_yaml('meta/argument_specs.yml')[
            'argument_specs']['main']['options']['edpm_accel_drivers'][
            'options']['bootc']['options']
        defaults = load_yaml('defaults/main.yml')['edpm_accel_drivers']
        defaults = defaults['bootc']
        for key, value in defaults.items():
            with self.subTest(key=key):
                self.assertIn(key, options)
                if isinstance(value, dict):
                    for child, child_value in value.items():
                        self.assertEqual(child_value,
                                         options[key]['options'][child][
                                             'default'])
                else:
                    self.assertEqual(value, options[key]['default'])

    def test_molecule_uses_delegated_driver(self):
        scenario = load_yaml('molecule/bootc_container/molecule.yml')
        self.assertEqual('delegated', scenario['driver']['name'])
        self.assertFalse(scenario['driver']['options']['managed'])


if __name__ == '__main__':
    unittest.main()
