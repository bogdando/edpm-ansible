===========================
Accelerator driver services
===========================

``playbooks/accel_drivers.yml`` gathers local bootc facts and invokes
``edpm_accel_drivers``. Mutable hosts retain package installation unless a
driver container image is provided. Bootc hosts prefer a supplied driver
container deployed through the normal EDPM Quadlet lifecycle, using its native
entrypoint rather than Kolla configuration.

In image-baked mode, the role validates the module and any matching payload in
the running kernel's initramfs. It does not install packages, rebuild initramfs,
or configure kernel arguments on bootc. Image customization belongs to the
image build; kernel arguments belong to ``edpm_kernel``.

See :doc:`../roles/role-edpm_accel_drivers` for the image contract, configuration,
service lifecycle, upgrade sequencing, and delegated Molecule tests.
