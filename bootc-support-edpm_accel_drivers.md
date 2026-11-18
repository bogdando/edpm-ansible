# Implementation Plan — bootc (image mode) support for `edpm_accel_drivers`

| | |
|---|---|
| **Repo** | `openstack-k8s-operators/edpm-ansible` (primary) + `s2i-openstack-containers`, `openstack-operator`, docs |
| **Component** | `roles/edpm_accel_drivers`, `playbooks/accel_drivers.yml`, DataPlaneService `accel-drivers` |
| **Status** | Planning — no code written |
| **Created** | 2026-11-18 |
| **Jira** | _TBD (OSPRH-_____)_ |
| **Owner** | _TBD_ |

---

## 1. Context

`edpm_accel_drivers` installs NVIDIA/AMD GPU drivers at deployment time by mutating the
running host: `dnf install`, `grubby`, `dracut`, `grub2-mkconfig`, optional DKMS builds or
NVIDIA `.run` installers. On bootc/image-mode hosts this is impossible, and the role
therefore hard-fails:

```yaml
# roles/edpm_accel_drivers/tasks/main.yml:3-6
- name: Fail when using image mode
  ansible.builtin.debug:
    msg: edpm_accel_drivers role not supported with bootc/image mode
  when: ansible_local.bootc is defined and ansible_local.bootc
  failed_when: true
```

The consequence for the product is that **GPU / vGPU compute nodes cannot use the bootc
image model at all**, and on RHEL 10 the bootc image model is the strategic deployment path.
Any bootc NodeSet that lists the `accel-drivers` service fails its
`OpenStackDataPlaneDeployment` at the first task of the playbook.

### Why this is not a flag flip

On bootc the host is a container image:

* `/usr` is a **read-only image layer** — no runtime layering (bootc has no
  `rpm-ostree install` equivalent), no `depmod` writes, no DKMS output path;
* `/etc` and `/var` are writable and merge over the image baseline;
* `/boot` is effectively immutable (even kargs need the `unshare -m` remount trick used in
  `roles/edpm_kernel/tasks/kernelargs.yml:139+`);
* kernel, initramfs and kmods are **image artifacts**, replaced wholesale by
  `bootc switch` / `bootc upgrade`.

### RHEL 10 compounding factor

The NVIDIA el10 CUDA repository is **DKMS-only** — stated in-repo at
`molecule/nvidia_repo/prepare.yml:8-9` and `molecule/download_cache/prepare.yml:8-9`. So on
RHEL 10 the *mutable* path already depends on DKMS while
`tasks/dkms_restrictions.yml:30-33` asserts DKMS is unsupported on RHEL. On bootc, DKMS is
not merely unsupported — it is structurally impossible. **A bootc + RHEL 10 GPU SKU
therefore requires a prebuilt, signed kmod as the source of truth.** That is a packaging
dependency outside this repo and the single biggest external gate on this plan.

---

## 2. Goals / Non-goals

**Goals**

1. `edpm_accel_drivers` runs to completion on bootc hosts, in a **validation-only** mode
   that fails loudly when the image does not carry a supportable driver.
2. Keep today's mutable/package behaviour byte-for-byte unchanged on EL9/EL10 RPM hosts.
3. Keep the genuinely bootc-compatible runtime features working: NVIDIA MIG partitioning
   and SR-IOV unit management.
4. Enforce the "no DKMS / no unsigned locally-built module" support policy via **artifact
   provenance** on bootc — stronger than the current name-based heuristic, which already
   leaks on el10.
5. Document the image-build contract (what the Containerfile must bake) so a GPU bootc
   image is reproducible and verifiable.

**Non-goals**

* Building or publishing GPU bootc images from this repo (belongs to
  `s2i-openstack-containers`).
* Making `kernel_pin` meaningful on bootc (kernel is an image property — explicitly rejected).
* Supporting DKMS/`.run` at runtime on bootc (rejected, see D2/D3).
* Validating actual GPU/NIC hardware behaviour — the role validates *artifacts*, not silicon.

---

## 3. Constraints & evidence base

| Constraint | Evidence |
|---|---|
| blanket block today | `tasks/main.yml:3-6` |
| driver install writes `/usr` | `tasks/install_from_rpm.yml`, `tasks/repo_config.yml` |
| initramfs/grub regeneration | `tasks/boot_config.yml` |
| kernel pin needs `grubby` + writable `/boot` + dnf excludes | `tasks/kernel_pin.yml` |
| `.run`/DKMS compile on host | `tasks/nvidia_from_run.yml`, `tasks/download_from_custom_url.yml:31-55` |
| DKMS policy is name-based, misses el10 | `tasks/dkms_restrictions.yml:14-27`, `molecule/*/prepare.yml` comments |
| runtime state work is `/etc`-based (bootc-legal) | `tasks/disable_module.yml`, `tasks/nvidia_mig_partitioning*.yml`, `templates/*.j2` |
| bootc fact source | `roles/edpm_bootstrap/facts/bootc.fact` → `/etc/ansible/facts.d/bootc.fact`; gathered by `playbooks/accel_drivers.yml:11-17` |
| precedent: validation-only bootc mode | `roles/edpm_ddp_package/tasks/main.yml:24-31` + `tasks/validate_bootc.yml` + `molecule/bootc/` |
| molecule bootc fact injection already supported | `molecule/common/test_deps/defaults/main.yml:26` (`test_deps_bootc_fact`), `roles/edpm_kernel/resources/molecule/prepare-bootc.yml` |
| package download already skipped on bootc | `roles/edpm_download_cache/tasks/packages.yml:80-88` |
| role docs page exists / playbook page missing | `docs/source/roles/role-edpm_accel_drivers.rst`; no `docs/source/playbooks/accel_drivers.rst` |
| service wiring | `openstack-operator/config/services/dataplane_v1beta1_openstackdataplaneservice_accel_drivers.yaml` |
| image build location | `s2i-openstack-containers/containers/edpm/edpm-bootc/Containerfile`; DDP example in `dev-docs/bootc.md` |

---

## 4. Design decisions

### D1 — Two-mode contract, modelled on `edpm_ddp_package`

`tasks/main.yml` becomes a dispatcher:

```
setup_config.yml           (both modes)
├── bootc?  → validate_bootc.yml  (read-only)  → nvidia_mig_partitioning.yml (runtime)
└── else    → kernel_pin → driver_install → boot_config (today's path)
```

Rationale: identical problem already solved in this repo
(`roles/edpm_ddp_package/tasks/validate_bootc.yml` — asserts profile, canonical link,
initramfs SHA-256). Reusing the precedent keeps support narratives consistent.

**Rejected alternative:** "runtime layering" (`bootc usroverlay` / transient overlay) —
unsupported for persistent driver installs, discarded on reboot, and unauditable.

### D2 — DKMS rejection splits into two independent asserts

Per earlier design discussion, DKMS is rejected on bootc for **two unrelated reasons** and
they must be separate asserts with separate messages:

1. **Technical (bootc-only, permanent):** module management by DKMS requires writing
   `/usr/lib/modules/<kver>/`, `depmod`, and initramfs regeneration. Impossible in image
   mode. Also, DKMS's purpose (auto-rebuild on kernel change) is structurally impossible
   because kernels only change via image switch, which replaces `/usr`.
2. **Policy (RHEL-wide, existing):** tainted/unsigned kernels are out of RHOSO support
   scope. Keep the current assert, keep the message, but fix its detection (D3).

Keeping them separate means the technical rule survives any future relaxation of the taint
policy, and the policy rule still applies to mutable RHEL 10 hosts.

**Also:** compiling a module *during `podman build`* is **not** rejected — provided the
result lands in the image as an RPM-installed, signed kmod (provenance preserved). Only
*runtime DKMS management* and *unsigned bakes* are rejected.

### D3 — Enforce the policy by provenance on bootc (and backport to mutable)

On bootc everything in `/usr` is RPM-owned, so the property can be checked directly instead
of guessing from `module_stream`/`package_name` strings:

* kmod file for `uname -r` is owned by a kmod package (`rpm -qf`);
* `dkms` / `akmods` packages absent;
* module carries a signature (`modinfo -F sig_key` non-empty);
* no DKMS state relying on `/var/lib/dkms`.

This closes the el10 hole described in §1. Apply the same provenance check to the mutable
path as a follow-up task (G3) so RHEL 10 RPM hosts stop silently using DKMS.

### D4 — `kernel_pin` is rejected on bootc, not silently ignored

Explicit failure with an actionable message ("kernel is an image property; rebuild the image
with the required kernel and `edpm_accel_drivers.bootc.expected_kernel`"). Instead of pinning,
validate:

* `uname -r` equals `bootc.expected_kernel` (when set), and
* the kmod vermagic matches the running kernel (`modinfo -F vermagic`).

### D5 — Initramfs payload validation is opt-in

Only required for drivers that must be present in early boot (vGPU/early KMS). Gate behind
`bootc.require_initramfs_payload: false` (default) and reuse the `lsinitrd` + SHA-256
approach from `roles/edpm_ddp_package/tasks/validate_bootc.yml`, adapted to
`/usr/lib/modules/$(uname -r)/initramfs.img`.

### D6 — MIG / SR-IOV stays, with preflight asserts

`nvidia_mig_partitioning*.yml` and `templates/*` only touch `/etc/systemd/system`,
`systemctl`, `nvidia-smi` and `/usr/lib/nvidia/sriov-manage` — all legal on bootc when the
driver is baked. Add preflight asserts that those binaries exist before reaching them, so
the failure is a clear message instead of a mid-play `command not found`.

### D7 — Never validate with `lsmod` on bootc

In the bootc flow the image is staged and the reboot happens later
(`roles/edpm_update_system/tasks/bootc.yml` creates `bootc_reboot` when a deployment is
staged). `lsmod` at `accel-drivers` time describes the *previous* boot. Validate image
content (`rpm -q`, `modinfo -k`, file presence) instead; a post-reboot loaded-state check is
out of scope for this plan (candidate follow-up).

### D8 — New variables (all defaults preserving current behaviour)

```yaml
edpm_accel_drivers:
  bootc:
    expected_driver_version: ""       # e.g. "580.65.06"; empty = warn only
    expected_kernel: ""               # e.g. "6.12.0-55.el10"; empty = no check
    require_initramfs_payload: false  # early-boot drivers
    require_signed_module: true       # reject unsigned/local-key modules
```

Mirrored in `meta/argument_specs.yml` (with descriptions) and documented in
`docs/source/roles/role-edpm_accel_drivers.rst`.

### D9 — Transitional guard ordering

The blanket fail at `tasks/main.yml:3-6` is removed **in the same PR** that introduces
`validate_bootc.yml` + the package-mode guards. It must never be removed alone, otherwise
bootc deployments proceed and silently produce GPU-less compute nodes.

### D10 — Feature-flag the whole thing for early access

Ship Group A–E behind `defaults` flag `bootc.enabled: true` (validation-only) but keep a
documented escape hatch `bootc.strict: false` → warn instead of fail, for a tech-preview
window while the image build (Group F) is still landing.

---

## 5. Task breakdown

Legend: each task lists **files**, the **change**, and **verification**. Tasks are executed
in order; groups A–E are one PR, F–H are follow-ups in other repos (except G3).

### Group A — Dispatcher + hard rejects (no behaviour change on RPM hosts)

- [ ] **A1 — Replace the blanket fail with a dispatcher.**
  Files: `roles/edpm_accel_drivers/tasks/main.yml`.
  Change: remove the `debug`+`failed_when` block; add
  `bootc detected` fact (`_edpm_accel_drivers_bootc: "{{ ansible_local.bootc | default(false) | bool }}"`),
  `include_tasks: validate_bootc.yml` when bootc, and wrap
  `kernel_pin.yml` / `driver_install.yml` / `boot_config.yml` with
  `when: not _edpm_accel_drivers_bootc`.
  Verify: `ansible-playbook --syntax-check playbooks/accel_drivers.yml`; existing molecule
  scenarios (`default`, `nvidia_repo`, `amd_repo`) still pass unchanged.

- [ ] **A2 — Reject `kernel_pin` on bootc with an actionable message.**
  Files: `tasks/main.yml` (pre-check), `tasks/kernel_pin.yml` (defensive assert).
  Change: `assert` that `not _edpm_accel_drivers_bootc` when
  `kernel_pin.enabled | bool`; message must say the kernel is an image property and point to
  `bootc.expected_kernel`.
  Verify: new negative molecule case asserts the failure message.

- [ ] **A3 — Guard the download/cache entry point.**
  Files: `tasks/download_cache.yml`.
  Change: skip when bootc (mirrors `roles/edpm_download_cache/tasks/packages.yml:80-88`
  which already skips the accel packages path on bootc; the role's own entry point is
  currently unguarded).
  Verify: `molecule/download_cache` still passes; a bootc-true run is a no-op.

- [ ] **A4 — Reject `.run` and DKMS in bootc mode (technical + policy split).**
  Files: `tasks/download_from_custom_url.yml`, `tasks/dkms_restrictions.yml`.
  Change: in `dkms_restrictions.yml`, resolve `_edpm_accel_drivers_is_dkms` to
  `false` on bootc only *after* adding the two distinct asserts from D2 (technical first,
  policy second) so failure messages stay unambiguous; add the bootc technical assert to
  the `.run` path too.
  Verify: unit-style molecule cases for both messages.

### Group B — `validate_bootc.yml` (the core deliverable)

- [ ] **B1 — Skeleton + no-op safety.**
  Files: new `roles/edpm_accel_drivers/tasks/validate_bootc.yml`.
  Change: gather minimal facts (`uname -r`, `rpm -q`), short-circuit with a clear
  `debug` when no vendor is `enabled`.
  Verify: molecule `bootc` scenario converge is green with all vendors disabled.

- [ ] **B2 — Driver presence + version assertions.**
  Files: `tasks/validate_bootc.yml`.
  Change: for each enabled vendor, `rpm -q` the driver/kmod packages (NVIDIA:
  `nvidia-driver`/`nvidia-open`, `kmod-nvidia-open`; AMD: `amdgpu-dkms` is explicitly
  rejected), assert present; assert version matches `bootc.expected_driver_version` when
  set (warn when unset, per D10 `strict`).
  Verify: molecule positive (mock RPM installed in `prepare.yml`) and negative
  (`expected_driver_version` mismatch).

- [ ] **B3 — Provenance assertions (D3).**
  Files: `tasks/validate_bootc.yml`.
  Change: `rpm -qf` on the resolved kmod path
  (`/usr/lib/modules/$(uname -r)/*/nvidia*.ko*`), assert it is owned; assert
  `dkms`/`akmods` not installed; assert `modinfo -F sig_key` non-empty when
  `require_signed_module | bool`.
  Verify: negative case with a hand-copied unsigned module → fails with provenance message.

- [ ] **B4 — Kernel / vermagic assertions (D4).**
  Files: `tasks/validate_bootc.yml`.
  Change: compare `uname -r` to `bootc.expected_kernel` (when set) and
  `modinfo -F vermagic` to the running kernel.
  Verify: negative case with mismatched `expected_kernel`.

- [ ] **B5 — Optional initramfs payload validation (D5).**
  Files: `tasks/validate_bootc.yml`.
  Change: behind `bootc.require_initramfs_payload`, `lsinitrd -f` the module/firmware path
  from `/usr/lib/modules/$(uname -r)/initramfs.img` and compare SHA-256 with the runtime
  file — reuse the structure of `roles/edpm_ddp_package/tasks/validate_bootc.yml`.
  Verify: molecule case that fakes an initramfs with `cpio` (pattern already used by
  `roles/edpm_ddp_package/molecule/bootc/prepare.yml`).

- [ ] **B6 — Final "validation scope" report.**
  Files: `tasks/validate_bootc.yml`.
  Change: `debug` summary stating exactly what was and was not validated (artifacts only,
  no hardware/NIC acceptance) — mirrors the DDP role's closing message, avoids false
  confidence in support escalations.

### Group C — MIG / SR-IOV enablement on bootc

- [ ] **C1 — Preflight asserts for runtime tooling.**
  Files: new preamble in `tasks/nvidia_mig_partitioning.yml`.
  Change: assert `nvidia-smi` and `/usr/lib/nvidia/sriov-manage` exist when
  `features.nvidia_mig.manage | bool`; message names the packages that must be baked.
  Verify: negative molecule case on a host without the driver.

- [ ] **C2 — Verify unit installation paths are bootc-legal.**
  Files: `tasks/nvidia_mig_partitioning_gpu.yml`, `nvidia_mig_partitioning_cleanup.yml`,
  `templates/*.j2`.
  Change: none expected (all `/etc/systemd/system` + `systemctl`), but confirm no writes to
  `/usr/lib/systemd/system`, and confirm `daemon_reload` behaviour in the molecule bootc
  scenario.
  Verify: molecule `bootc` + MIG converge installs `.service`/`.path`/`.target` and
  enables them.

- [ ] **C3 — Document the immutability trade-off.**
  Files: docs (see E2).
  Change: note that `/etc/systemd/system` units are host state (not image state) and are
  therefore lost on node reprovision; offer "ship units in the image" as a follow-up if
  immutability parity is required.

### Group D — Defaults, argument spec, metadata

- [ ] **D1t — Add the `bootc` block to defaults.**
  Files: `roles/edpm_accel_drivers/defaults/main.yml`.
  Change: exactly as in D8.
- [ ] **D2t — Mirror in argument spec.**
  Files: `roles/edpm_accel_drivers/meta/argument_specs.yml` (currently 207 lines,
  `main:` only). Add types/defaults/descriptions; explicitly document that
  `kernel_pin`, `repo`, `custom_url` and `.run` are ignored/rejected on bootc.
- [ ] **D3t — Declare EL10 support.**
  Files: `roles/edpm_accel_drivers/meta/main.yml`.
  Change: `galaxy_info.platforms` gains `versions: ['9', '10']`.

### Group E — Documentation

- [ ] **E1 — Role page.**
  Files: `docs/source/roles/role-edpm_accel_drivers.rst`.
  Change: new "Image mode (bootc)" section: two-mode contract, what must be baked, the
  variable table, failure semantics, and the explicit "validation-only, no hardware check"
  caveat.
- [ ] **E2 — Playbook page (missing today).**
  Files: new `docs/source/playbooks/accel_drivers.rst` (+ entry in
  `docs/source/playbooks.rst`), following the style of
  `docs/source/playbooks/select_kernel_ddp_package.rst` (which documents the analogous
  bootc contract for DDP).
- [ ] **E3 — Image-build contract + cross-repo pointer.**
  Files: `docs/source/roles/role-edpm_accel_drivers.rst` (or a new
  `docs/source/bootc-accel-image.rst`), cross-referencing `dev-docs/bootc.md` in the
  openstack-k8s-operators docs and the `Containerfile` in `s2i-openstack-containers`.
  Change: list what the image must contain — driver + kmod RPMs pinned to the image kernel,
  nouveau blacklist, `dracut --force` over every `/usr/lib/modules/*`, optional
  `nvidia-persistenced`/`nvidia-fabricmanager`, `sriov-manage`.
- [ ] **E4 — Release note / upgrade note.**
  Files: `docs/source/*` release notes location (confirm existing convention; otherwise the
  role page "Changed behaviour" section).
  Change: bootc NodeSets that previously failed with "not supported" now either pass
  validation or fail with an actionable image-build message.

### Group F — Testing & CI (in-repo)

- [ ] **F1 — New `molecule/bootc` scenario.**
  Files: `roles/edpm_accel_drivers/molecule/bootc/{molecule.yml,prepare.yml,converge.yml,verify.yml,expect-validation-failure.yml}`.
  Change: `molecule.yml` uses `ubi10/ubi-init` + `pkg_extras: cpio` (pattern from
  `roles/edpm_ddp_package/molecule/bootc/molecule.yml`); `prepare.yml` includes
  `molecule/common/test_deps` with `test_deps_bootc_fact: true` (already supported,
  `molecule/common/test_deps/defaults/main.yml:26`) and installs the mock driver RPM built
  from the existing `test_package/mock-nvidia-driver.spec`.
  Verify: scenario green; asserts validation passes and MIG units get installed.
- [ ] **F2 — Negative scenarios.**
  Files: `molecule/bootc/expect-validation-failure.yml` cases for: missing driver,
  version mismatch, unsigned module, `kernel_pin` requested, `.run`/DKMS requested.
- [ ] **F3 — Vagrant stub.**
  Files: `roles/edpm_accel_drivers/molecule/bootc_vagrant/molecule.yml` with
  `test_sequence: []` — matches the repo convention
  (e.g. `molecule/nvidia_repo_vagrant/molecule.yml`).
- [ ] **F4 — Confirm Zuul coverage.**
  Files: `zuul.d/jobs.yaml` (job `edpm-ansible-molecule-edpm_accel_drivers`, lines 24-32).
  Change: no change expected if the job enumerates scenarios from the role's `molecule/`
  dir (verify; if it uses an explicit list, add `bootc`). Confirm ansible-core 2.19+
  compatibility (cs10 job) — no truthy-string conditionals, no double templating.

### Group G — Policy enforcement backport

- [ ] **G1 — Provenance check for mutable hosts (follow-up PR).**
  Files: `tasks/dkms_restrictions.yml`, `molecule/nvidia_repo/*`.
  Change: after install, assert the kmod is RPM-owned and not DKMS-managed; this closes the
  el10 "DKMS-only repo passes silently" gap and makes the RHEL policy assert effective.
  Verify: el10 molecule run fails with a clear message when a DKMS-built module is present.
- [ ] **G2 — Deduplicate the two policy asserts into `tasks/validate_driver_policy.yml`.**
  Files: new shared include used by both modes (policy only; technical assert stays in the
  bootc path).

### Group H — Cross-repo follow-ups (tracked here, executed elsewhere)

- [ ] **H1 — GPU bootc image build.**
  Repo: `s2i-openstack-containers`, `containers/edpm/edpm-bootc/Containerfile` (+ optional
  `Containerfile.gpu`, modelled on the DDP example in `dev-docs/bootc.md`).
  Change: **prebuilt signed kmod** pinned to the image kernel (no DKMS at runtime),
  nouveau blacklist, `dracut --force` for every `/usr/lib/modules/*`, guard with
  `bootc container lint`. **Blocking dependency: an el10 kmod artifact must exist.**
- [ ] **H2 — Operator-side guidance/validation.**
  Repo: `openstack-operator`, `config/services/dataplane_v1beta1_openstackdataplaneservice_accel_drivers.yaml`
  + CRD docs.
  Change: document that `accel-drivers` on a bootc NodeSet requires a custom
  `spec.baremetalSetTemplate.osBootcContainerImage`; optionally a webhook warning when the
  service is enabled and `osImageType: bootc` while no custom image is set.
- [ ] **H3 — Product docs.**
  Repo: `rhoso-customer-docs` / `dev-docs`.
  Change: "GPU on bootc" procedure: build image → `osBootcContainerImage` → deploy →
  post-reboot verification (`nvidia-smi`, MIG geometry).
- [ ] **H4 — Post-reboot loaded-state validation (candidate).**
  Design a follow-up that verifies `lsmod`/`nvidia-smi` *after* the bootc reboot, since the
  role intentionally cannot use `lsmod` at deploy time (D7).

---

## 6. Test matrix

| Scenario | Mode | Expectation |
|---|---|---|
| `default`, `nvidia_repo`, `amd_repo`, `amd_custom_url_rpm`, `nvidia_custom_url_rpm`, `download_cache*`, `kernel_pin` | package | unchanged, green |
| `nvidia_mig*` (3 scenarios) | package | unchanged, green |
| `bootc` (new, driver baked) | bootc | validation passes, MIG units installed, no dnf/dracut/grubby invoked |
| `bootc` + no driver baked | bootc | fails: "bake the driver into the image" |
| `bootc` + version mismatch | bootc | fails (strict) / warns (`strict: false`) |
| `bootc` + unsigned module | bootc | fails with provenance message |
| `bootc` + `kernel_pin.enabled: true` | bootc | fails with "kernel is an image property" |
| `bootc` + `.run` / DKMS | bootc | fails with technical message (not the taint message) |
| `bootc` + `require_initramfs_payload: true`, payload absent | bootc | fails with initramfs message |

Guard rails: every test asserts that in bootc mode **no task touches `dnf`, `dracut`,
`grubby`, or `grub2-mkconfig`**.

---

## 7. Rollout

1. **PR 1** — Groups A–E + F (single reviewable unit, D9 respected). No user-visible change
   on RPM hosts. `bootc.strict: false` default for one release → warn-only.
2. **PR 2** — flip `bootc.strict: true` after Group H1 (image build) lands and a bootc GPU
   image is published.
3. **PR 3** — Group G (provenance backport to mutable/RHEL 10).
4. **PR 4+** — Group H2/H3 docs and operator validation.

Rough effort: A–E ≈ 1–2 engineer-weeks; F ≈ +3–5 days; H1 ≈ 1 week + packaging lead time
(external gate); H2/H3 ≈ 2–3 days.

---

## 8. Risks & mitigations

| Risk | Severity | Mitigation |
|---|---|---|
| No el10 prebuilt kmod exists (packaging gate) | **High** | Do not ship bootc GPU support until H1 is possible; `Expected` validation message must say "prebuilt signed kmod required", never fall back to DKMS |
| Driver silently lost after an image switch to a non-GPU image | **High** | That is precisely what `validate_bootc.yml` turns into a hard deploy failure |
| Users perceive "validation-only" as "unsupported/pointless" | Medium | E1/E4 docs + `debug` scope report (B6); position as "the role guarantees the image is right" |
| `strict: false` masks broken images during tech preview | Medium | default warn-only only for one release; log at WARNING with the exact expected/actual values |
| MIG units are host state lost on reprovision | Medium | Documented (C3); follow-up to ship units in the image |
| Post-reboot state not validated | Medium | Explicitly out of scope (D7, H4) so nobody assumes `lsmod` was checked |
| Divergence from DDP role conventions over time | Low | Both roles share the same contract shape; consider a shared `bootc_validate` snippet later |

---

## 9. Open questions

1. **Kmod source of truth for el10**: vendor `kmod-nvidia-open` (CUDA repo), Red Hat
   `kmod` in AppStream, or a site-built RPM produced during the image build? This decides
   H1 entirely.
2. Should `expected_driver_version` be mandatory (`strict`) once H1 lands, or remain opt-in?
3. Do we require `bootc.require_initramfs_payload: true` for vGPU SKUs by default?
4. Should Group G (provenance on mutable hosts) be merged into PR 1 to avoid two policy
   implementations coexisting?

---

## 10. Outcome

_To be filled after implementation: what shipped, deviations from this plan, links to PRs,
and the resulting support statement (what the role guarantees on bootc)._
