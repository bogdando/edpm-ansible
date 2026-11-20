==========================
Role - edpm_accel_drivers
==========================

.. include::
  ../collections/osp/edpm/edpm_accel_drivers_role.rst

Image-supplied drivers
=====================

On bootc hosts the preferred supply is a driver container, selected with
``bootc.driver_supply: container-injected``. The role requires a supplied image;
it does not build or select a vendor image. On a mutable host, supplying
``bootc.injector.image`` also selects container deployment. Existing package
installations remain the default on mutable hosts when no image is supplied.

The role uses ``edpm_container_standalone`` and Podman Quadlet, including EDPM
service-state tracking and content-based restarts. The image's native
``ENTRYPOINT`` and ``CMD`` run unchanged unless ``injector.command`` is supplied.
There are no Kolla environment variables, JSON configuration files, or
``kolla_set_configs`` calls. For example:

.. code-block:: yaml

   edpm_accel_drivers:
     vendors:
       nvidia_gpu:
         enabled: true
     bootc:
       expected_kernel: "<release kernel>"
       expected_driver_version: "<driver version>"
       injector:
         image: "registry.example.com/drivers/nvidia@sha256:<64 hex digits>"
         module: nvidia
         module_root: /opt
         provides_userspace: true

The service is ``edpm_accel_driver.service`` and the container is
``accel_driver``. ``injector.unit_name`` changes the container name; EDPM adds
``edpm_`` exactly once to the service filename. Its Quadlet lives in
``/etc/containers/systemd``. Inspect it using ``systemctl status`` and
``journalctl -u edpm_accel_driver.service``.

Driver container contract
-------------------------

* Use Podman 5.4 or newer with Quadlet and cgroup v2.
* Supply signed, prebuilt modules matching the running kernel. ``modinfo`` must
  be available in the image. ``module_root`` is the base passed to
  ``modinfo -b`` (``/`` by default; use ``/opt`` for an ``/opt/lib/modules``
  tree). The role inspects the image without privileged access before starting
  its privileged loader.
* The native entrypoint loads modules from its own filesystem, without package
  installation, DKMS, or writes to the host's module tree, then remains running.
  Vendor-specific supporting processes, including Fabric Manager when required,
  are the responsibility of that entrypoint. Supply an appropriate vendor
  image; this role does not synthesize vendor initialization scripts.
* The OS must not contain a second copy of the selected driver in any kernel
  tree or in the booted initramfs. For NVIDIA, bake the nouveau blacklist into
  the OS and its initramfs. Keep the desired accelerator module loadable.
* ``injector.healthcheck`` may override the default loaded-module/version check.
  It is a shell command inside the container and must prove that the driver
  and any required supporting processes are ready. Quadlet's ``Notify=healthy``
  delays service startup completion until this succeeds. ``injector.before``
  defaults to the EDPM libvirt target and Nova compute service; customize it for
  other consumers. Ordering applies when both units participate in startup;
  consumers needing failure propagation should also require the driver service.
* Image references must be digest-pinned, or local ``sha256:`` image IDs.
  ``strict: false`` permits development tags. Even then, deployment uses the
  inspected immutable image ID, so a later tag change cannot change the image
  used at reboot. The role pulls missing images using the node's existing
  Podman registry authentication. It does not create credentials.
* Optional mounts must use absolute ``source:destination:ro`` paths. Do not
  mask the container's module tree with host mounts. No host mounts are needed
  by default.

An unchanged deployment keeps the same running container. A changed image ID
or service configuration restarts the service. Drain accelerator workloads
before changing the driver image or switching supply modes. This role does not
unload modules or perform live GPU handover. Retire the old injector explicitly
before switching to image-baked drivers; changing the supply declaration alone
does not remove an existing injector.
Renaming an injector also requires retiring its previous Quadlet and EDPM
service-state entry first; the role rejects concurrent loaders under two names.

The unit checks its validated kernel release on every startup. A bootc upgrade
to another kernel therefore fails closed rather than loading a stale driver.
Reboot staged bootc deployments first, then deploy the matching driver image
before returning the node to service. A staged deployment is rejected because
metadata from the running root cannot prove what the staged image contains.

MIG and SR-IOV configuration use ``podman exec`` when ``provides_userspace`` is
true. Their generated units require and follow the injector service. The image
must provide ``/usr/bin/nvidia-smi`` and ``/usr/lib/nvidia/sriov-manage``.
With ``provides_userspace: false``, these tools must already exist on the host.
The role's systemd configuration lives under ``/etc`` and must be reapplied
after reprovisioning.

Image-baked drivers and validation
---------------------------------

Set ``bootc.driver_supply: image`` to validate drivers already baked into the
OS. Validation resolves each enabled vendor's ``module`` by name, checks its
owning RPM, signature metadata, version, and kernel vermagic, and compares every
matching initramfs payload with its on-disk SHA-256. Payload presence is optional
unless ``require_initramfs_payload`` is true; an inconsistent payload always
fails. Rebuild initramfs at image-build time for each image kernel, passing its
release explicitly rather than using the build host's ``uname -r``.

All vendors disabled is a no-op on bootc. ``driver_supply: none`` requires
disabled vendors. ``kernel_pin`` is rejected for image-supplied drivers;
runtime repository and custom-URL installers are rejected on bootc. The
download-cache entry point skips these hosts. The role never installs packages
or runs dracut on bootc. Kernel arguments are owned exclusively by
``edpm_kernel/tasks/kernelargs.yml``; configure them through that role.

``bootc.expected_image`` optionally verifies the booted OS reference or digest.
The JSON report at ``bootc.report_path`` records the OS image, running kernel,
module metadata, injector reference and resolved image identity. An injected
driver is outside the OS image digest. The report deliberately does not claim
hardware qualification, signing-key trust, or vendor support certification;
nonempty signature metadata alone proves none of those properties.

Delegated Molecule test
----------------------

``molecule/bootc_container`` uses the delegated driver on a disposable GPU-free
RHEL-compatible systemd host with Podman 5.4+, ``rpm``, ``modprobe``, ``dracut``
(``lsinitrd``), and ``cpio`` already installed. The Ansible collection and its
normal dependencies must be available to the controller. Run from the role:

.. code-block:: console

   EDPM_ACCEL_TEST_ALLOW_HOST_CHANGES=1 molecule test -s bootc_container

The test builds two small dummy images with a native entrypoint and synthetic
module metadata, never loading a kernel module. It tests bootc dispatch, native
image handling, health readiness, boot activation, unchanged-container
idempotency, image replacement, service restart, negative preflights, EDPM
tracking, cache skipping, and unchanged kernel arguments. Bootc identity and
module policy are fixture commands confined to the test's PATH; host commands
are not replaced. Cleanup removes only recorded scenario-owned fixtures.
