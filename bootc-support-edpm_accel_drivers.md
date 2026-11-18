# Implementation Plan — bootc (image mode) support for `edpm_accel_drivers`

| | |
|---|---|
| **Repo** | `openstack-k8s-operators/edpm-ansible` (primary); docs-only touch points in `openstack-operator`, `s2i-openstack-containers` (image build), `rhoso-customer-docs` |
| **Component** | `roles/edpm_accel_drivers`, `playbooks/accel_drivers.yml`, DataPlaneService `accel-drivers` |
| **Status** | Planning — no code written |
| **Created** | 2026-11-18 (rev. 4 — **image family**: vendor-specific hardened images plus a certification contract for site-built images; the single "golden bullet" image is documented as feasible-but-rejected. Rev. 3 had introduced the driver supply model: RHEL 10 supplies the drivers, the release image build bakes them.) |
| **Scope premise** | Accelerator drivers on bootc are a **supported combination on RHEL 10**, at parity with RHEL 9 package mode. RHEL 10 supplies the NVIDIA driver; the **release image build** bakes static drivers matched to the kernel of the bootc base image the release pins. On bootc the role never installs — it validates that the image does. The artifact this produces is a **family of vendor-specific hardened images**, not one universal image (§4 D17); AMD supply is undetermined (§9). |
| **Design axis** | Everything reduces to one contract: the **common-denominator image contract** (§1.2.1) — target-independent image content that any GPU consumption model needs, and therefore the single spec that every member of the image family satisfies and that the role validates. The family is indexed by **(vendor, driver profile)**; **passthrough mode is never an image axis** (D14, D17). CNV/KubeVirt/DRA appear in §1.2 as **technical background only**, never as scope or as a support precedent. |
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

### RHEL 10 driver supply — and what each party owns

The driver/kernel pairing is a **release-artifact property**, not something a deploy-time role
can or should create. Three facts define the supply model:

1. **RHEL 10 supplies the accelerator drivers.** NVIDIA support is a Red Hat deliverable on
   RHEL 10: `rhel-drivers` (§1.1, KCS 7134876) installs signed, prebuilt kernel modules from
   the Extensions/Supplementary channels for the kernel it is run against. The driver is
   therefore not a customer-authored artifact, and DKMS is not part of the supported path
   (§4 D2).
2. **The kernel is fixed by the release, so the pairing is deterministic.** A RHOSO release
   maps to one bootc base image (`rhel10/rhel-bootc:<x.y>`), which fixes the kernel release
   `k(R)`; the image build installs the Red Hat driver set *for that kernel* and ships
   `/usr/lib/modules/k(R)/` complete. Nothing is selected, compiled or matched at deploy time:
   there is exactly one kernel and one kmod, and they were paired when the image was built
   (§4 D4, D16).
3. **What RHOSO does not do is install at runtime.** The role's install logic
   (`vendors.*.repo`, `vendors.*.custom_url`, `repo_config.yml`, `install_from_rpm.yml`,
   `download_from_custom_url.yml`) exists for mutable hosts and for site-supplied artifacts.
   On bootc that entire path is replaced by validation (§4 D1), because the image already
   carries the result.

So the framing is **not** "make a site kmod survive bootc". It is: the release build paints
the driver into the image, the release pins the kernel it was built against, and the role's
job collapses to **proving the running node is that image** (§4 D1, D16). Everything that
follows derives from that.

Two residual gaps are stated rather than papered over:

* **AMD.** RHEL 10's supported packaging route for the `amdgpu` kmod is not settled for this
  plan's purpose, and ROCm is a separate user-space install in every documented path (§1.1).
  AMD bootc nodes are therefore *validated but make no supply claim* until that is decided
  (§9).
* **vGPU.** The vGPU host driver (AIE/GRID vGPU Manager) is a vendor entitlement, not a RHEL
  channel deliverable, so that flavor's image content remains a vendor-supplied build input
  (§4 D13, D16). It is the one place where the build, not Red Hat, sources the kmod.

### One supply model, more than one image — and why a single "golden bullet" is the wrong shape

The supply model above fixes **who pairs the kernel with the kmod** and **when** (build time,
§4 D16). It does not fix **how many images** the release produces, and the tempting answer — one
universal bootc image carrying every accelerator stack, deciding at runtime what the node is — is
technically reachable (§4 D14 shows every runtime axis is `/etc` state) but a poor design:

| Why one image is tempting | Why it is the wrong output |
|---|---|
| every consumption model needs the same denominator (§1.2.1) | the denominator is *per vendor*: NVIDIA datacenter, NVIDIA vGPU host and AMD are different kmods, different userlands (`nvidia-smi`/NVML vs ROCm) and different suppliers (§4 D13, D16) |
| runtime state covers the passthrough differences | carrying every vendor stack puts every vendor's kmod, userland and firmware in the **blast radius of every node** — CVE/errata tracking, image size, initramfs cost, boot time — for nodes that use exactly one |
| fewer artifacts to build and qualify | one image makes **per-SKU qualification undecidable**: a driver bump for one SKU re-qualifies (or invalidates) all of them, and a support case cannot name which combination was actually tested |
| simpler for the operator | the **vGPU host driver is a customer entitlement**, so it cannot be part of a universally published artifact; and a multi-gigabyte appliance is the opposite of a "hardened" image |
| Red Hat already ships exactly one | Red Hat does **not**: RHEL AI ships a *family* of per-vendor and per-platform bootc images (§1.1) |

So the design target is a **family of vendor-specific hardened images** — one per (vendor,
driver profile), built from one shared pipeline and qualified individually (§4 D17) — plus a
**certification contract** under which a customer, partner or OEM can build and certify their own
image instead of waiting for a release artifact (§4 D18). "Vendor" is an image axis;
**passthrough mode is still not** (§4 D14): a single NVIDIA datacenter image serves compute, MIG,
SR-IOV VF creation, HGX NVLink partitioning and full-PF passthrough, because those differ in
runtime state only.

RHEL AI is the precedent worth copying *and* worth bounding. Its registry namespace is a family —
`bootc-nvidia-rhel9`, `bootc-amd-rhel9`, `bootc-intel-rhel9`, plus per-cloud
`bootc-aws-nvidia-rhel9`, `bootc-azure-nvidia-rhel9`, `bootc-azure-amd-rhel9`,
`bootc-gcp-nvidia-rhel9` — the GPU enablement drivers and CUDA are distributed by Red Hat **in
those images**, and the supported surface is the product's own UI/CLI/API rather than the driver
package (§1.1). That is the shape proposed here. What the precedent does **not** license is the
two hard cases: RHEL AI embeds no vGPU drivers ("no plans or discussions to embed"), does not
support NVIDIA GPU PCIe passthrough, and Red Hat's precompiled signed driver-container path
excludes vGPU and GPUDirect Storage (§1.1). A vendor-specific family is a *packaging and
qualification* decision; it is not evidence that any particular combination is supported.

### Customized images are the normal case — and the dracut step is the DDP step

Both axes exist: the release ships its family (§4 D17), and **vendors and end users customize**
— a vGPU entitlement, an OEM board, a site's own kmod, a firmware drop-in. Certification (§4 D18)
exists precisely because customization is expected rather than exceptional, and the customized
image is not a second-class artifact: it satisfies the same contract and is validated by the
same code.

There is already a documented customization model in this repo, and the accelerator path must
reuse it instead of inventing a parallel one:

* `dev-docs/bootc.md` documents image-mode customization and image-build verification (its worked
  example is the DDP firmware drop-in);
* `docs/source/playbooks/select_kernel_ddp_package.rst` states the division of labour in one
  sentence — *"In image mode on bootc hosts, the role validates the profile baked into the image
  and the matching payload in the currently running kernel's initramfs; it does not modify
  firmware, run dracut, or reload the driver"* — and points at the doc for customization.

So when a custom image needs the driver in the initramfs, **the steps are the DDP steps**:

```dockerfile
# per /usr/lib/modules/* — kver passed explicitly, never uname -r in a build container
RUN set -eu; for modules_dir in /usr/lib/modules/*; do \
      kver=$(basename "$modules_dir"); \
      dracut --force --add-drivers nvidia "${modules_dir}/initramfs.img" "${kver}"; \
    done && bootc container lint
```

That is why D5's validation is a byte-for-byte clone of the DDP role's `lsinitrd` + SHA-256
comparison: one technique, one message voice, one thing for a user to learn. The role's job on
both paths is identical — **prove the running image agrees with itself**, and refuse to
rebuild anything on bootc.

### 1.1 Verified Red Hat facts (MCP `okp` store, queried 2026-11-18)

| Source | Status | Fact used in this plan |
|---|---|---|
| [KCS 7134876](https://access.redhat.com/solutions/7134876) — *How to install NVIDIA and AMD AI accelerator drivers on RHEL-10* | **Verified**, upd. 2025-12-11 | RHEL **10.1+**: `rhel-drivers` is a CLI in **AppStream** (`dnf install rhel-drivers`). Sub-commands `list` / `install` / `remove`. `install --auto-detect` is the **default** and *detects the accelerator hardware present on the system*; `install --force <driver>` installs regardless of hardware-compat checks. It enables the required repos (**Extensions**, **Supplementary**) and installs the latest Red Hat drivers. `rhel-drivers install nvidia` → full stack (OpenRM kernel-mode driver + CUDA user-mode), then `reboot` → `nvidia-smi`. **AMD is two-step**: `rhel-drivers install amdgpu` for the kmod, then `dnf install rocm rocm-devel` for user mode. |
| [KCS 7148400](https://access.redhat.com/solutions/7148400) — *bootc RHEL 10 image with NVIDIA GPU support for MicroShift* | **Unverified**, upd. 2026-11-03 | Demonstrates in-image install: `FROM registry.redhat.io/rhel10/rhel-bootc:10.2` + `RUN dnf install -y rhel-drivers && rhel-drivers install nvidia && dnf install -y nvidia-container-toolkit …`. Requires dracut drop-ins baked into the image (`/etc/dracut.conf.d/99-blacklist-nouveau.conf` with `omit_drivers+=" nouveau "`, `99-nvidia-early.conf`, `/etc/modprobe.d/blacklist_nouveau.conf`). RHEL 10.1+ ships the OSS driver signing cert in the kernel trusted keyring → no MOK enrollment. **Environment caveat: RHEL 10.1/10.2 + MicroShift 4.21/4.22, which is Technology Preview** — usable as technique reference, **not** citable as an RHOSO-supported recipe. |
| [KCS 7137784](https://access.redhat.com/solutions/7137784) — *Support policy for image mode for RHEL* | **Verified**, upd. 2026-03-19 | "Image Mode is RHEL" → support coverage identical to package mode. Official RHEL packages fully supported. **Third-party OEM drivers in image mode follow standard RHEL policy** — Red Hat cooperates, vendor owns resolution. Images built with documented tools (`bootc`, `dnf` in a RHEL/UBI base) are supported; from-scratch images are not. |
| [RHOSO 18.0 — Deploy data plane nodes with Image Mode (bootc) images](https://access.redhat.com/documentation/en-us/red_hat_openstack_services_on_openshift/18.0/configure-assembly_deploying_dataplane_nodes_image_mode_images) | **Technology Preview** | "Nodes using an Image Mode image cannot update individual RPM packages. All updates must be included in an updated Image Mode image." Build uses `edpm-image-builder/bootc/Containerfile` + `rhsm.sh` + `bootc.fact`. |
| RHEL for NVIDIA 26.03 — *Install NVIDIA kernel and user mode drivers on a host / on a guest* | Current doc | Both use `dnf install rhel-drivers; rhel-drivers install nvidia; reboot`. The guest page's *manual alternative* is EPEL + `dnf -y install nvidia-open dkms` — i.e. **DKMS is still a documented package-mode path in RHEL**, just not one RHOSO accepts and not one image mode can host. |
| MicroShift *Installing with image mode for RHEL* (4.19–4.22) | Current doc | "The rpm-ostree file system is not supported in image mode and must not be used to make changes" → confirms there is **no runtime layering** escape hatch. |
| [RHEL AI support policy](https://access.redhat.com/support/policy/updates/rhelai/policy) | Current policy page | RHEL AI is distributed as **bootc appliance images**; the GPU enablement drivers and CUDA are distributed by Red Hat **in the RHEL AI images** and are supported through the product's own UI/CLI/API; Image Mode is supported under the product's GA terms. This is Red Hat's own precedent for **vendor-specific image variants** instead of one universal image. |
| `registry.redhat.io/rhelai1` image family (KCS 7121027, 7092463, 7091815) | Current docs | A switchable family: `bootc-nvidia-rhel9`, `bootc-amd-rhel9`, `bootc-intel-rhel9`, `bootc-aws-nvidia-rhel9`, `bootc-azure-nvidia-rhel9`, `bootc-azure-amd-rhel9`, `bootc-gcp-nvidia-rhel9`, `disk-image-nvidia-rhel9` (plus `instructlab-*`). Identity is readable at runtime (`/etc/os-release` `VARIANT`/`VARIANT_ID`, `bootc status`) and switching is `bootc switch --mutate-in-place --transport registry <ref>` — so the running image can be **named and checked** by the role (§4 D18). |
| [KCS 7108111](https://access.redhat.com/solutions/7108111) — *RHEL AI on VMware with GPU* | Current | RHEL AI images do **not** include NVIDIA vGPU drivers — "Red Hat currently has no plans or discussions to embed the NVIDIA vGPU drivers in RHEL AI images" — and RHEL AI does **not** support NVIDIA GPU PCIe passthrough (vendor-side RFE tracked). This is the **boundary** of the family model. |
| [Article 7148695](https://access.redhat.com/articles/7148695) — *Consuming Signed NVIDIA Accelerator Drivers on OpenShift* | Current | Prebuilt **signed driver containers** (`registry.redhat.io/nvidia/gpu-driver-rhel9`; RHEL 10: `nvidia/doca-driver-rhel10`) consumed via `usePrecompiled: true`; the precompiled path does **not** support NVIDIA vGPU or GPUDirect Storage. The same boundary seen from the container side. |

**What the RHEL AI precedent settles, and what it does not.** It settles the *shape*: a family
of vendor-specific images with the driver baked in, where the supported surface is the product
rather than the package — which is what §4 D17 adopts. It does **not** transfer support: RHEL AI
excludes vGPU drivers and PCIe passthrough, and the precompiled driver-container path excludes
vGPU and GPUDirect Storage, so neither the family shape nor RHCOS/CNV immutability may be read as
evidence for a RHOSO combination. The support statement for RHOSO still rests on the RHEL 10
supply model plus per-SKU qualification of each family member (§4 D16, D17).

**Supply-model premises — product position, not KB claims, and the basis for §4 D16.** On
RHEL 10 the NVIDIA driver is Red Hat-supplied; the EDPM bootc *release image build* installs it
statically for the kernel of the base image the release pins, so kernel and kmod are paired at
build time; and "RHEL 10 EDPM bootc + accelerator driver" is a supported combination at parity
with RHEL 9 package mode. The KB's package-*name* silence (below) does not weaken this, because
the contract is provenance-based, not name-based (§4 D12, D16).

**Negative results (important):**

* Searching `okp` for `kmod-nvidia` / `nvidia-driver` returns *"No documents in store okp
  mention kmod-nvidia, nvidia-driver"*. The manual "NVIDIA RPM path" package set that the
  Red Hat article lists is therefore **not confirmed by any KB article as a bootc image
  recipe**. The only KB-documented image-mode mechanism is `rhel-drivers install <driver>`
  inside the Containerfile. **The plan must not assert a fixed package set.**
* `okp` has no hit for "dkms" + image mode, i.e. there is **no Red Hat statement that DKMS is
  supported in image mode**. Combined with the "no rpm-ostree changes" statement above, DKMS
  at runtime is technically impossible on bootc regardless of policy (§4 D2).

### 1.2 Technical background — CNV / KubeVirt / DRA, and the common denominator they imply

**None of CNV, KubeVirt, the DRA GPU driver, or any upstream passthrough flow is in scope
for this plan.** The role does not implement, configure or validate any of them, and nothing
in this section is evidence of support for "RHEL 10 EDPM bootc + accelerator driver". They
are analysed for exactly one purpose: OpenShift ships GPUs on immutable workers today, so the
*mechanisms* are a free source of constraints. Mining them yields the **common denominator** —
the minimum set of *image content* that must be present on the host for **any** consumption
model to be possible at all. Because that denominator is target-independent, it is the right
base for **universal bootc image build automation** (one build contract, one skeleton, N
vendor-specific members — §1, D17), and it is precisely what B-group validates and H1 documents
(§1.2.1).

| OpenShift / CNV mechanism (background only) | What it actually relies on | What it contributes to the common denominator |
|---|---|---|
| Normal VM execution (KVM/vhost) | in-box modules from the RHCOS kernel | Nothing — these are in-box modules; the denominator is about the vendor stack only |
| Whole-GPU passthrough — **static pre-binding** (GPU Operator **VFIO Manager**, IOMMU kargs via **MachineConfig**; the classic operator flow) | devices bound to `vfio-pci` ahead of time, so those *devices* are never owned by the vendor compute driver | `vfio-pci` is in-box kernel content, so its *availability* belongs to the base image — the denominator requires the **module**, never a **binding**. This style is also **not** an excuse to skip the driver in the image (next row) |
| Whole-GPU passthrough — **PF or VF, incl. a MIG partition passed through as a device** | the **datacenter driver is installed and `nouveau` is blacklisted on the host** in the most common configuration, while **no `vfio-pci` pre-binding** is used; without the host driver, Fabric-Manager *static* partitioning cannot be created at all | **Core denominator entry**: datacenter driver + `nouveau` blacklist, required whether or not anything is ever bound. This is what a RHOSO GPU node looks like — driver + nouveau blacklist in the image, binding left to the consumer. The role already depends on it via `/usr/lib/nvidia/sriov-manage` (VF creation) |
| Whole-GPU passthrough — **dynamic full-GPU flow** (upstream **NVIDIA DRA GPU driver**, `FabricManagerPartitioning`) | the compute driver **is** present: the kubelet plugin requires the target GPUs to be **visible to NVML when it starts**, then activates the *exact* Fabric Manager partition, binds the selected GPUs to VFIO, and deactivates that partition when the GPUs return to the NVIDIA driver | **Same denominator entry as above**, and it *proves* the ordering: NVML visibility precedes any on-demand bind, so the driver must already be image content. Also contributes `nvidia-fabricmanager` as an image-provided package (service start is consumer-side) |
| NVIDIA vGPU | **NVIDIA vGPU Manager in an operator-managed driver *container*** — explicitly *not* the bootable OS image | No transfer: a container split does not exist on bootc, so the denominator must carry the kmod in `/usr/lib/modules/<image kernel>` |
| NVIDIA vGPU — **host driver requirement** | the host needs the **vGPU host driver (AIE / GRID vGPU Manager)** — a *different* host package set from the datacenter driver — while guests run their own guest drivers | **Second denominator variant**: the host package set genuinely differs, so one universal image cannot be both → `bootc.driver_profile` (§4 D13). Guest drivers stay out (consumer/guest side) |
| Build deps for the above | **Driver Toolkit**, built by Red Hat against the exact RHCOS kernel of that OCP release | Not in the denominator (no Red Hat toolkit for an arbitrary image kernel) — it only reinforces that the build must resolve its deps against **the image kernel itself** |

**Correcting the "always pre-bind to `vfio-pci`" over-generalisation.** Static pre-binding of
every GPU to `vfio-pci` (kernel args / MachineConfig / VFIO Manager) is **one** passthrough
style, not a prerequisite for passthrough as such. Two independent points:

* **Loading `vfio-pci` ≠ binding devices to it.** The module is in-box kernel content and can
  be loaded while every GPU is still owned by the NVIDIA compute driver; only an explicit
  bind (driver_override/`new_id` + bind, or kernel args at boot) moves a device over.
* In NVIDIA's current upstream KubeVirt VFIO flow, the **GPU kubelet plugin** activates the
  exact **Fabric Manager partition**, binds the selected GPUs to VFIO, and deactivates the
  partition once the GPUs return to the NVIDIA driver. **Target GPUs must be visible to NVML
  when the plugin starts** — i.e. this flow *requires* the compute driver on the host rather
  than excluding it.
  Sources: [Fabric Manager partitioning](https://dra-driver-nvidia-gpu.sigs.k8s.io/docs/guides/gpu-allocation/fabric-manager-partitioning/),
  [KubeVirt VFIO GPU passthrough](https://dra-driver-nvidia-gpu.sigs.k8s.io/docs/guides/gpu-allocation/kubevirt-vfio-gpu-passthrough/).

Red Hat's KB is **silent** on this: an `okp` search for `vfio` / `vfio-pci` / `passthrough` /
`fabric` / `partitioned` returns *"No documents … mention"* those terms. So **neither** the
static nor the dynamic flow may be cited as a Red Hat-supported recipe for a RHEL 10 EDPM
bootc node — only upstream docs exist. Equally, the dynamic flow does **not** establish
CNV/OpenShift bootc support, and it is **not** an SR-IOV VF passthrough sequence (VF
passthrough is a different mechanism with a different mdev/vfio story).

Implications for this plan (formalised as the denominator in §1.2.1):

1. The core requirement gets *stronger*, not weaker: **in the most common configuration every
   GPU use case — compute, MIG, PF/VF passthrough, and static Fabric-Manager partitioning —
   needs the datacenter driver installed and `nouveau` blacklisted on the host**, independent
   of whether anything is bound to `vfio-pci`. A bootc image that omits the driver therefore
   does not merely lack an accelerator: it *cannot cover* Fabric-Manager static partitioning
   at all. Hence:
   * there is **no "passthrough-only" validation variant** that skips the compute stack
     (§4 D12, B2);
   * the nouveau blacklist in the image (dracut drop-ins, E3) is **mandatory for any GPU
     node**, not a compute-only nicety — `nouveau` grabbing the device is precisely what
     breaks NVML visibility, FM partitioning and VF creation;
   * "no driver needed on the host" is a **misconfiguration**, and must fail loudly (B-group)
     rather than degrade to a GPU-less node.
2. **vGPU is a different host image**, not a variant of the same one: the host carries the
   **vGPU Manager (AIE/GRID host driver)** while guests carry guest drivers. Validation must
   therefore know which profile it is looking at (§4 D13) — checking for the datacenter
   driver on a vGPU node would produce a confidently wrong verdict.
3. The role must **not** bind devices to `vfio-pci` (new non-goal, §2). Device binding is a
   consumer-side decision (hypervisor, DRA plugin, operator). A deploy-time static bind would
   *destroy* the NVML visibility the dynamic flow depends on, and is unrecoverable without a
   reboot on bootc.
4. Do not conflate mechanisms: the role's `nvidia_mig_partitioning` applies **static MIG
   instances** at deploy time (`nvidia-smi mig -cgi …`), which is *not* DRA
   `FabricManagerPartitioning` (on-demand partition activation at allocation time). One must
   not be implemented in terms of the other. `nvidia-fabricmanager` is always an image
   package whose *activation* is a NodeSet parameter (D15) — the role enables/starts the
   packaged unit on bootc, but never installs it and never binds devices.

### 1.2.1 The common denominator — the universal GPU bootc image contract

Collapsing the OpenShift specifics away (they are background, not scope), every consumption
model reduces to the *same* requirements on the **host image**. This table is the actual
deliverable of §1.2: it is the design target for the validation logic (B-group) and the
specification that **universal bootc image-build automation** (H1) has to satisfy.

| # | Denominator artifact | Needed by | Why it cannot be dropped |
|---|---|---|---|
| 1 | exactly one kernel, shipped *in* the image | anything | bootc replaces kernel + initramfs + `/usr/lib/modules` together on `bootc switch`/`upgrade`; there is no second, selectable kernel (D4) |
| 2 | a **signed** kmod matching *that* kernel, under `/usr/lib/modules/$(uname -r)/` | anything | the only ABI-valid module; on RHEL 10 it is the Red Hat driver set for the release-pinned kernel (D16); provenance is checkable via `modinfo -n` → `rpm -qf` → `modinfo -F sig_key`/`vermagic` (D3, D12) |
| 3 | driver userland (`nvidia-smi`, NVML, `libnvidia-*`; ROCm separately for AMD) | anything, incl. passthrough | NVML visibility precedes MIG, VF creation, FM partitioning *and* every on-demand bind (§1.2) |
| 4 | `nouveau` blacklisted — `modprobe.d` **and** a dracut drop-in so the initramfs agrees | any NVIDIA node | nouveau claiming the device is what breaks NVML/MIG/FM/VF; mandatory for **any** GPU node, not just compute (implication 1, E3) |
| 5 | `nvidia-fabricmanager` **package + its activation units** present in the image | HGX/NVSwitch (**required**), MIG / FM-partition passthrough (optional), standard-PCIe PF (must *not* run) | static FM partitioning cannot be created without it; **installation is image content, activation is a NodeSet parameter** (D15) — rows 2-3 need the units present, rows 1/4 must not start them |
| 6 | `vfio-pci` **module** loadable (in-box kernel content) — and **no `nvidia` blacklist**, so the vendor driver owns the GPU at boot | every mode except compute needs the *option*; standard-PCIe PF is the only mode that "prefers" a pre-bind | the *module* is base-image content and the **binding is a runtime handover**; an image that blacklists `nvidia` or pre-binds is a *per-passthrough-mode image*, which D14 forbids (implication 3, §2) |
| 7 | `/etc` carries only runtime non-defaults (modprobe, systemd units, MIG state) | role runtime work | `/etc` is the only layer the role may write on bootc (D6) |
| 8 | a **flavor** choice: datacenter (rows 1-2, Red Hat channel) vs vGPU/AIE **host** driver (rows 3-4, vendor-supplied), chosen by the node's GPU role, *never* by binding style | HGX/NVSwitch & bare-metal CUDA vs SR-IOV-VF/MIG-partition & time-sliced vGPU | the host package sets differ and the vGPU host driver cannot run host-side CUDA; the split follows the *node role* (§1.2.2), so it stays one pipeline + one build arg (D13, D14) |
| 9 | initramfs driver payload — **opt-in only** | early-boot driver load | costs image size and rebuild discipline; validated only when `require_initramfs_payload: true` (D5) |

Deliberately **not** in the denominator, because each is consumer-side or consumer-owned:
`vfio-pci` binding (and the `nvidia` blacklist that goes with a static pre-bind), Fabric
Manager *activation* (its units are baked but switched on per NodeSet, D15), IOMMU kernel args
(already `edpm_kernel` kargs), DRA `ResourceSlice`/plugin config, KubeVirt/VMI definitions,
guest drivers, CUDA toolkit containers, and the owning of the driver package set itself
(§2 non-goals, §1).

The value of the denominator is that rows 1-6 (+8) are **target-independent**: a build that
satisfies them is correct for compute, MIG, SR-IOV VF creation and PF/VF passthrough on
whatever hardware the image is eventually deployed to. That is exactly what "universal image
build automation" needs, and it is also why the driver choice cannot be auto-detected at
build time (§1) — the *package selection* is a build input, the *contract* above is what makes
the result verifiable per target. Row 8 is the single honest exception, and the reason D13
exists.

**Unification consequence (D14).** Because the binding is a *runtime* action, the denominator
buys **one image per driver *flavor***, not one image per passthrough mode. The image boots
with the vendor driver **active** (only `nouveau` blacklisted), so the GPU is NVML-visible and
MIG slicing, SR-IOV VF creation, Fabric-Manager partitioning and CUDA all work from the same
base; a node that needs full PF passthrough then unbinds `nvidia` from that one PCI address
and binds `vfio-pci` **at runtime** (`driverctl`, or the consumer's own unit/operator). No
boot-time `nvidia` blacklist, no `vfio-pci.ids=` kargs, no second image. Fabric Manager is baked
but switched on per NodeSet (§1.2.2, D15). The flavor axis stays orthogonal — datacenter vs
vGPU **host** driver, chosen by the node's GPU role, both from one build pipeline via a single
build argument (H1). That pipeline emits a **family** of vendor-specific images rather than one
universal image (§4 D17): the vendor/flavor axis multiplies the *artifact count* and the
qualification work, while the passthrough-mode axis still multiplies nothing, because it is
runtime state (§4 D14).

### 1.2.2 Passthrough mode matrix — and the intersection that finalises the denominator

Per-mode host requirements (NVIDIA guidance, confirmed in design review):

| Passthrough mode | Host NVIDIA driver? | `vfio-pci` boot pre-bind? | Fabric Manager? |
|---|---|---|---|
| Full PF, standard PCIe | No — blacklist `nouveau` **and** `nvidia` | Yes (recommended) | No |
| Full PF, HGX / NVSwitch | **Yes** — datacenter driver | No — bind **after** FM init | **Yes** (NVLink partitioning) |
| SR-IOV VF / MIG partition | **Yes** — vGPU / AIE host driver | No — VFs created dynamically | Optional (NVLink P2P unsupported on MIG) |
| Time-sliced vGPU | **Yes** — vGPU / AIE host driver | No | No — managed by the vGPU driver |

Reading the intersection — this is what §1.2.1 rows 5, 6 and 8 must say, and it is the rule set
the plan commits to:

* **The host driver is always installed, never omitted.** Three of four modes require it
  outright; the fourth (standard-PCIe full PF) merely *tolerates* it — such a node holds the
  driver loaded and simply never uses it, and can still unbind at runtime. So "passthrough
  nodes don't need a driver" stays wrong, and **there is no supported image without a driver**.
* **`nvidia` blacklisting and `vfio-pci` pre-binding are never image content.** They appear in
  exactly one row, as that row's optimisation; promoting them into the image would break the
  other three. They are **runtime** actions performed by the consumer (D14).
* **Fabric Manager is always installed, but activation is runtime and parameter-driven.** The
  package *and its activation units* are image content (rows 2-3 need them; rows 1 and 4 must
  not run them), while whether the service is enabled is a **node/NodeSet parameter**, not an
  image variant (D15). For HGX the service must be up **before** the consumer binds anything.
* **Driver type is a build argument** — datacenter vs vGPU/AIE host driver — because rows 1-2 and
  rows 3-4 need different host package sets (D13, D14).
* **`nouveau` blacklisting stays unconditional** for every NVIDIA node, in all four rows.
* **SR-IOV VFs come from two different mechanisms, and neither pre-binds.** The datacenter path
  (what this role already orchestrates through `/usr/lib/nvidia/sriov-manage` and
  `nvidia_mig_partitioning.yml`) creates VFs for PCI passthrough; the vGPU/AIE host driver
  creates VFs for vGPU. Both are "created dynamically at runtime", which is why §1.2.2 row 3
  says *no* pre-bind — and the distinction is a **flavor + profile** question (D13), not an
  image-content question.
* **Vendor is an image axis; passthrough mode is not.** Nothing in the four rows above asks for a
  per-mode image — they describe *runtime* requirements that a single per-vendor image satisfies.
  What does change image content is the vendor and the driver profile (§4 D13): NVIDIA datacenter,
  NVIDIA vGPU host and AMD are separate hardened images in one family (§4 D17), and the row above
  is served by the relevant member at runtime.

**Conclusion — and the whole read-across of §1.2.** On a RHOSO bootc node there is exactly one
kernel — the image's — so the driver must be inside that same image, matching that kernel.
That is the supply model (§1, D16): RHEL 10 supplies the driver, the release build installs it
for `k(R)`. What §1.2 contributes is the *technical denominator* that model must satisfy, and
it holds independently of any consumer: on OpenShift the driver is either unnecessary (in-box
modules; *pure* static passthrough performs no NVML/Fabric-Manager work — a RHOSO node needs
the driver as soon as partitioning is involved), held outside the OS image with a Red
Hat-managed kernel match (vGPU Manager container, Driver Toolkit), or present on the host in an
upstream-only, DRA-based flow. None of those give RHCOS immutability as evidence for our case —
they give the row-by-row contract in §1.2.1. What remains is qualifying each family member
against a concrete hardware SKU end-to-end, which is an engineering gate with a CI-built member
and a Tier-2 report (§7, D17, D18).

### 1.3 What the role can and cannot do about it

* It **cannot** be the thing that makes the driver/kernel/hardware combination valid — the
  release image build owns that (D16). Anything it does at deploy time on bootc is
  verification, not installation.
* It **can** guarantee the node refuses to join with a wrong/missing/foreign driver instead of
  booting into a GPU-less compute node — that is a real, shippable improvement (§2 goal 1).
* It **can** keep MIG/SR-IOV orchestration working, which is runtime `/etc` state and is
  genuinely bootc-legal (§4 D6).
* It **can** validate the contract that makes one member serve every passthrough style — driver
  active at boot, `nouveau` blacklisted, nothing pre-bound to `vfio-pci` (D14) — and identify
  which member it is running (D17, D18), which is the cheapest possible guard against both the
  "per-mode image" and the "one image for everything" mistakes.
* It **cannot** (and must not) perform the runtime `vfio-pci` handover or its teardown
  sequencing: that is consumer-side state, done after the node is up (D14, §2 non-goals).
* It **can** switch Fabric Manager on or off per node from a NodeSet parameter — a
  `/etc`-only, upgrade-preserved action (D15), which is the one activation the image cannot
  decide for itself.
* It **can** offer `rhel-drivers` as an install *method* on **mutable** RHEL 10 hosts, where
  local detection is meaningful — the package-mode counterpart of the same Red Hat supply
  model (§4 D11).

---

## 2. Goals / Non-goals

**Goals**

1. `edpm_accel_drivers` runs to completion on bootc hosts, in a **validation-only** mode
   that fails loudly when the image does not carry a supportable driver.
2. Keep today's mutable/package behaviour byte-for-byte unchanged on EL9/EL10 RPM hosts.
3. Keep the genuinely bootc-compatible runtime features working: NVIDIA MIG partitioning,
   SR-IOV unit management, and Fabric Manager **activation** (the packaged unit only, D15).
4. Enforce the "no DKMS / no unsigned locally-built module" support policy via **artifact
   provenance** on bootc — stronger than the current name-based heuristic, which already
   leaks on el10.
5. Define the **common-denominator image contract** (§1.2.1) — the minimum, target-independent
   image content that makes *any* GPU consumption model possible: one spec for bootc image
   build automation to satisfy (via `rhel-drivers` on RHEL 10.1+ — the release path — or a
   vendor RPM set for the vGPU flavor) and one spec for the role to validate, which is what
   makes a GPU bootc image reviewable and verifiable per target.
6. Deliver **parity with RHEL 9 accelerator support** in image mode: the same vendor/driver
   matrix (NVIDIA today; AMD pending §9) is deployable on bootc, with the driver supplied by
   RHEL 10 and baked by the release image build for the release's pinned kernel (D16). Driver
   updates are image updates, never role actions.
7. Keep the image count at **one per vendor × driver flavor, never one per passthrough mode**
   (D14, D17): the host driver ships active with only `nouveau` blacklisted, and any `vfio-pci`
   handover is runtime and consumer-side. This is what makes shared build automation cheaper than
   the alternative of per-mode images.
8. Deliver the accelerator images as an explicit **family of vendor-specific hardened images**
   built from one shared pipeline (D17), and define the **certification contract** (D18) under
   which a customer/partner/OEM-built image is validated by the same rules, identified by
   reference and digest, and reported by the node as a named combination — so the
   single "golden bullet" image is a documented, reasoned non-choice rather than an accident.

**Non-goals**

* Building or publishing GPU bootc images from this repo, and **owning the driver package
  set**. On RHEL 10 the driver is Red Hat-supplied and the release image build installs it
  (§1, D16); this repo neither ships, signs nor versions it, and only documents and validates
  the result.
* **Deploy-time** kernel↔kmod pinning. The release build already pairs one kernel with one
  kmod by construction (D16); on bootc the kernel *is* an image property, so the deploy-time
  invariant is simply "the baked kmod matches the baked kernel" (§4 D4).
* Making `kernel_pin` meaningful on bootc (explicitly rejected).
* Supporting DKMS/`.run` at runtime on bootc (rejected, see D2/D3).
* Validating actual GPU/NIC hardware behaviour — the role validates *artifacts*, not silicon,
  and cannot validate a driver/kernel/hardware combination for a device that is not present
  at deploy time.
* Binding GPUs to `vfio-pci` / making passthrough or DRA allocation work. Module presence is
  image content; **binding is a consumer-side decision** (hypervisor, DRA kubelet plugin,
  operator). A deploy-time static bind would also destroy the NVML visibility the upstream
  dynamic Fabric-Manager-partition flow requires (§1.2, D12).
* **Performing, ordering or babysitting the runtime `vfio-pci` handover** (unbind `nvidia` →
  bind `vfio-pci`), including teardown of `nvidia-persistenced`/Fabric Manager and any
  FLR-safe sequencing. That is D14 consumer-side work; the role neither does it nor blocks it.
* Shipping per-passthrough-mode image variants (an image with `nvidia` blacklisted at boot,
  `vfio-pci.ids=` kargs, or a baked boot-time bind unit) — explicitly out of contract (D14).
* Shipping **one universal accelerator image** carrying every vendor stack ("golden bullet") —
  feasible, documented as rejected: blast radius, vendor entitlement, undecidable per-SKU
  qualification and loss of digest→combination traceability (§1, D17).
* **Certifying hardware or blessing a vendor on the customer's behalf.** Certification is a
  contract plus a machine-readable validation report (D18); the role validates artifacts and
  reports facts, it never issues a support statement for a third-party/OEM kmod (KCS 7137784
  keeps those vendor-owned).
* Implementing, configuring or validating **any** CNV / KubeVirt / DRA GPU allocation flow.
  Those appear in §1.2 **only** as technical background for deriving the common denominator;
  nothing in this role touches a `ResourceSlice`, a `VirtualMachine`, a VMI device list, a
  kubectl plugin or an operator-managed driver container.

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
| precedent: **initramfs payload validation technique** (clone it, don't reinvent) | `roles/edpm_ddp_package/tasks/validate_bootc.yml` — `uname -r` → `/usr/lib/modules/<k>/initramfs.img` → `sha256sum` on-disk vs `lsinitrd -f …` piped to `sha256sum` |
| precedent: **image-customization doc + "role does not customize" contract** | `docs/source/playbooks/select_kernel_ddp_package.rst` ("it does not modify firmware, run dracut, or reload the driver"; "see `dev-docs/bootc.md`") and the DDP Containerfile example in `dev-docs/bootc.md` (dracut loop over `/usr/lib/modules/*` with explicit kver) |
| customized images are in scope, not a corner case | vendor/end-user customization is the reason D18 exists (§1, §4 D17/D18); the DDP doc already models it |
| molecule bootc fact injection already supported | `molecule/common/test_deps/defaults/main.yml:26` (`test_deps_bootc_fact`), `roles/edpm_kernel/resources/molecule/prepare-bootc.yml` |
| package download already skipped on bootc | `roles/edpm_download_cache/tasks/packages.yml:80-88` |
| role docs page exists / playbook page missing | `docs/source/roles/role-edpm_accel_drivers.rst`; no `docs/source/playbooks/accel_drivers.rst` |
| service wiring | `openstack-operator/config/services/dataplane_v1beta1_openstackdataplaneservice_accel_drivers.yaml` |
| image build location | `s2i-openstack-containers/containers/edpm/edpm-bootc/Containerfile`; DDP example in `dev-docs/bootc.md`; RHOSO 18.0 Image Mode doc (TP) uses `edpm-image-builder/bootc/Containerfile` |
| **RHEL 10 supplies the NVIDIA driver; the release pairs kernel↔kmod by construction** | okp KCS 7134876 (Verified) + supply-model premise (§1.1): `rhel-drivers` is the Red Hat channel, and the bootc base image fixes the kernel, so the build-time driver install *is* the pairing (§4 D16) |
| **this repo installs nothing on bootc; install logic serves mutable hosts and site artifacts** | `tasks/repo_config.yml`, `tasks/install_from_rpm.yml`, `tasks/download_from_custom_url.yml` are the mutable path; the bootc path is B-group validation (§4 D1) |
| **RHEL 10 Red Hat driver path = `rhel-drivers`** | okp KCS 7134876 (Verified): RHEL 10.1+, AppStream, `list`/`install`/`remove`, `--auto-detect` default, `--force <driver>`, enables Extensions + Supplementary |
| **in-image driver install is the documented bootc technique** | okp KCS 7148400 (Unverified, MicroShift TP): `rhel-drivers install nvidia` in Containerfile + mandatory dracut drop-ins; RHEL 10.1+ signing cert already trusted (no MOK) |
| **image mode = RHEL, but third-party drivers stay vendor-owned** | okp KCS 7137784 (Verified) |
| **no runtime layering escape hatch** | MicroShift image-mode doc: "rpm-ostree file system is not supported in image mode"; RHOSO 18.0 Image Mode doc: nodes "cannot update individual RPM packages" |
| **no KB-confirmed fixed kmod package set** | okp negative result: no document mentions `kmod-nvidia`/`nvidia-driver` → validation must be name-independent (§4 D12) |
| **Red Hat ships a *family* of vendor/cloud-specific bootc images, not one image** | okp: RHEL AI Support Policy page, `registry.redhat.io/rhelai1` family, KCS 7121027/7092463/7091815 (§1.1) |
| **the family model is packaging, not a support claim — vGPU and PCIe passthrough are outside RHEL AI** | okp KCS 7108111 ("no plans … to embed the NVIDIA vGPU drivers"), article 7148695 (precompiled path excludes vGPU and GPUDirect Storage) |
| **image identity is readable at runtime, so a certified image can be checked per node** | `bootc status --json` (already read by `roles/edpm_bootstrap/facts/bootc.fact`), `/etc/os-release` `VARIANT`/`VARIANT_ID` (okp KCS 7092463) |
| **image-mode support does not extend to from-scratch or arbitrary images** | okp KCS 7137784 (Verified): images built with `bootc`/`dnf` on a RHEL/UBI base are supported; from-scratch images are not → the certification contract anchors every member to the release base image (D18) |
| **no Red Hat position on vfio / passthrough / Fabric Manager partitions** | okp negative result: no document mentions `vfio`, `vfio-pci`, `passthrough`, `fabric`, `partitioned` → only upstream NVIDIA DRA docs describe the dynamic flow (§1.2); neither static nor dynamic binding may be cited as a RHOSO/RHEL-supported recipe |

---

## 4. Design decisions

### D1 — Two-mode contract, modelled on `edpm_ddp_package`

`tasks/main.yml` becomes a dispatcher:

```
setup_config.yml           (both modes)
├── bootc?  → validate_bootc.yml  (read-only)
│             → fabricmanager_bootc.yml   (unit enable/disable, /etc only, D15)
│             → nvidia_mig_partitioning.yml (runtime)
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
2. **Policy (RHOSO, pre-existing):** a tainted or locally-built unsigned kernel
   module is outside RHOSO support scope and defeats the fleet-wide signed-image story.
   Keep the current assert, keep the message, but fix its detection (D3) and reword it so
   it does not claim that RHEL itself forbids DKMS — RHEL **does** document DKMS in package
   mode (RHEL for NVIDIA guest page: EPEL + `dnf -y install nvidia-open dkms`). The correct
   statement is: *RHOSO does not support DKMS-managed drivers; on image mode DKMS is also
   technically impossible.*

Keeping them separate means the technical rule survives any future relaxation of the taint
policy, and the policy rule still applies to mutable RHEL 10 hosts.

**Also:** compiling a module *during `podman build`* is **not** rejected — provided the
result lands in the image as an RPM-installed, signed kmod (provenance preserved). Only
*runtime DKMS management* and *unsigned bakes* are rejected.

**Why bootc needs its own rejection even though RHEL already rejects DKMS** — the two rules
answer different questions and neither subsumes the other:

| | mutable RHEL host | bootc host |
|---|---|---|
| can DKMS even run? | yes (it is a documented RHEL path) | **no** — no `/usr` writes, no `depmod`, no initramfs rebuild, no rpm-ostree layering |
| what does DKMS buy? | rebuild on kernel update | nothing: the kernel only changes via image switch, which replaces `/usr` and the DKMS-built module with it |
| how does failure surface? | `dkms autoinstall` fails at `dnf upgrade` time → visible, recoverable | only **after** the next reboot, as a GPU-less compute node that already joined the cluster (D7) |
| provenance | module traceable to dkms state | image digest claims the module is image content while it was compiled on a host → digest→content guarantee silently broken; no RPM to audit, host-local MOK keys needed for Secure Boot |
| policy | RHOSO does not support tainted/local modules | same, **plus** the RHOSO Image Mode value proposition (bit-identical, signed, fleet-wide images) is defeated per-host |

### D3 — Enforce the policy by provenance on bootc (and backport to mutable)

On bootc everything in `/usr` is RPM-owned, so the property can be checked directly instead
of guessing from `module_stream`/`package_name` strings:

* the module that would load for `uname -r` resolves (`modinfo -n`), and
* its file is owned by a package (`rpm -qf`), and
* `dkms` / `akmods` packages are absent, and
* the module carries a signature (`modinfo -F sig_key` non-empty), and
* `modinfo -F vermagic` equals the running kernel release.

This closes the el10 hole described in §1. Apply the same provenance check to the mutable
path as a follow-up task (G1) so RHEL 10 RPM hosts stop silently using DKMS.

### D4 — `kernel_pin` is rejected on bootc, not silently ignored

Explicit failure with an actionable message ("kernel is an image property; rebuild the image
with the required kernel and `edpm_accel_drivers.bootc.expected_kernel`"). Instead of pinning,
validate:

* `uname -r` equals `bootc.expected_kernel` (when set) — that value is the release's `k(R)`
  (§4 D16), so a mismatch means the node is not running the release image, and
* the kmod vermagic matches the running kernel (`modinfo -F vermagic`).

### D5 — Initramfs: consistency is always checked, presence is opt-in (the DDP role's technique)

A driver in the initramfs is only needed when it must be live in early boot (vGPU, early KMS),
so *presence* stays opt-in behind `bootc.require_initramfs_payload: false`. But a **stale or
half-rebuilt initramfs** is the classic customization defect — dracut run before the driver was
installed, or run for one kernel directory only — and it silently produces a node whose early
boot disagrees with its own `/usr/lib/modules`. So:

| Check | When | Failure meaning |
|---|---|---|
| **consistency** — the module bytes inside `initramfs.img` equal the module bytes in `/usr/lib/modules/<k>/` | **always**, whenever a driver payload is present in the initramfs | the image was customized without re-running dracut (or rebuilt the wrong kernel's initramfs); the image contradicts itself |
| **presence** — a driver payload *must* be in the initramfs | only with `bootc.require_initramfs_payload: true` | an early-boot requirement was configured but the image does not provide it |

**This is not a new mechanism — it is a direct clone of `edpm_ddp_package`.** That role already
defined the pattern for exactly this situation, and this plan reuses it verbatim:

* resolve the running kernel (`uname -r`) → `/usr/lib/modules/<k>/initramfs.img`, assert it
  exists, is a regular file and non-empty;
* `sha256sum` the on-disk module **and** `lsinitrd -f <path> <initramfs> | sha256sum` the
  extracted copy (with `set -o pipefail`, `changed_when: false`, `failed_when: false` then one
  `assert` on both `rc` and the compared digests);
* same failure voice: *"…bake it into the image, switch to that image, and reboot. The role does
  not rebuild initramfs on bootc."*

**Rebuilding the initramfs is an image-build step, not a role step** — for the release members
(H1) and equally for a vendor- or end-user-customized image (§1, "Customized images are the
normal case"). The recipe is the one already documented in `dev-docs/bootc.md` for DDP and
referenced by `docs/source/playbooks/select_kernel_ddp_package.rst`, applied to the driver
instead of the firmware payload: `dracut --force --add-drivers <module> … "${modules_dir}/
initramfs.img" "${kver}"` **for every `/usr/lib/modules/*` directory, with the kver passed
explicitly**, followed by `bootc container lint`. `uname -r` must never be used inside the
Containerfile — it reports the *builder's* kernel, not the image's.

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
    expected_kernel: ""               # the release kernel k(R), e.g. "6.12.0-55.el10"; empty = no check (§4 D16)
    expected_image: ""                # certified family member, e.g. "registry.redhat.io/rhoso/edpm-gpu-nvidia-datacenter"; empty = report only (§4 D18)
    require_initramfs_payload: false  # early-boot drivers; presence is opt-in, consistency of a present payload is always checked (§4 D5)
    require_signed_module: true       # reject unsigned/local-key modules
    driver_profile: datacenter        # datacenter | vgpu  (§4 D13)
    fabricmanager: auto               # auto | enabled | disabled  (§4 D15)
```

Mirrored in `meta/argument_specs.yml` (with descriptions) and documented in
`docs/source/roles/role-edpm_accel_drivers.rst`.

### D9 — Transitional guard ordering

The blanket fail at `tasks/main.yml:3-6` is removed **in the same PR** that introduces
`validate_bootc.yml` + the package-mode guards. It must never be removed alone, otherwise
bootc deployments proceed and silently produce GPU-less compute nodes.

### D10 — Feature-flag the whole thing for early access

Ship Groups A–E behind `defaults` flag `bootc.enabled: true` (validation-only) plus a
documented escape hatch `bootc.strict: false` → warn instead of fail, so an operator can keep a
node joining while its image is being fixed. The default flips to `strict: true` once the first
family member is CI-built and hardware-validated (§7 step 2, D17); the flag is a rollout device,
not a support posture.

### D11 — `rhel-drivers` as a **package-mode** method on RHEL 10.1+ (same supply model, mutable hosts)

`rhel-drivers` is the Red Hat-shipped answer for RHEL 10 accelerators (KCS 7134876,
Verified), and on a *mutable* host its local hardware detection is exactly right: it probes
the accelerators actually present and installs the matching Red Hat driver, enabling
Extensions + Supplementary on the way.

```yaml
vendors:
  nvidia_gpu:
    method: repo            # repo | rhel_drivers | custom_url   (default: repo → no change)
```
with `method: rhel_drivers` → `dnf install rhel-drivers` then
`rhel-drivers install {{ driver }}` (`--auto-detect` default, `--force` opt-in).

Constraints on this option:

* **Package mode only.** `rhel-drivers` is a *local-system installer*, **not an
  image-builder mode**: it detects the accelerator on the machine it runs on. Inside a
  Containerfile build host there is usually no target GPU, so auto-detect cannot select the
  driver for the eventual device. That is why the bootc path must not use it, and why an
  image build must pass an explicit driver (`rhel-drivers install nvidia`, or `--force`).
* AMD still needs a second step (`dnf install rocm rocm-devel`); the role would only own the
  kmod half.
* Scoped as a **separate PR**: it is the mutable-host counterpart of the supply model that
  D16 makes mandatory in image mode, so the two must not contradict each other — but it
  changes behaviour on the path people use today, so it must not ride along with the bootc
  refactor.

### D12 — Validation must be name-independent and per-target

Consequences of the two negative KB results (§1.1):

* **No hardcoded package list.** The plan must not assert `nvidia-driver` /
  `kmod-nvidia-open` / `amdgpu-dkms`. `rhel-drivers` chooses the package set itself and the
  KB never names it. The validated property is *provenance* (D3): "the module for this
  kernel is RPM-owned, signed, and its vermagic matches".
* **No `rhel-drivers` invocation in bootc mode.** Running it at deploy time would be a
  runtime install (impossible and pointless: it would target the running kernel, which is
  the pre-reboot kernel — see D7).
* **Per-SKU qualification happens with the image; the node only reports.** Driver/kernel/
  hardware combinations are settled when an SKU's image is qualified (D16), never by a generic
  build and never at deploy time. B6 still reports exactly which combination the node has
  (`nvidia-smi --query-gpu=name`, driver version, kernel release) so a support case starts from
  facts and a wrong image is identifiable in one line.
* Vendor identity check stays explicit: `vendor_name` → expected module family
  (`nvidia*` vs `amdgpu`), failing if e.g. `amd_gpu.enabled: true` but no `amdgpu` module is
  baked.

### D13 — Validation must know the driver *profile* (datacenter vs vGPU)

The host package set differs by use case: the **datacenter driver** (OpenRM kmod + CUDA
userland, what `rhel-drivers install nvidia` gives) versus the **vGPU host driver
(AIE/GRID vGPU Manager)**. A vGPU node validated against datacenter expectations — or the
reverse — yields a confidently wrong verdict, and worse, a *pass* that means nothing.

```yaml
edpm_accel_drivers:
  bootc:
    driver_profile: datacenter   # datacenter | vgpu
```

* `datacenter` (default): module family `nvidia` / `nvidia-open` resolves for the running
  kernel, supplied by the Red Hat channel for the release-pinned kernel (D16) —
  `nvidia-smi` functional, `nvidia-fabricmanager` present in the image (required for
  HGX/NVSwitch, optional for MIG — static FM partitioning cannot be created without the
  driver, §1.2/§1.2.2) and activated per `bootc.fabricmanager` (D15).
* `vgpu`: the module comes from the vGPU Manager package — the one flavor whose kmod the build
  must source **outside** the Red Hat channel (vendor entitlement, D16); assert it resolves,
  and explicitly report that **guest drivers are out of scope** (they live in the guest image,
  not here).
* AMD: no profile split — `amdgpu` kmod, with ROCm installed separately (D11).

This is a *reporting and expectation* knob, not a behaviour change: on bootc nothing is
installed either way. It exists so the failure message names the right artifact ("bake the
vGPU Manager", not "bake the datacenter driver") and so docs (E3/H3) can describe two image
contracts instead of one blurry one.

The split is about **host package sets**, not about supporting any virtualization flow: it
says "which kmod family should exist for this kernel", and says nothing about KubeVirt, DRA,
CNV or vGPU guest configuration (§1.2, §2 non-goals). §1.2.1 row 8 is the only reason it
exists, and under D14/D17 it is **half** of the only legitimate image axis — together with the
vendor (`vendors.*.enabled`) it names which family member the node must be running, which
`bootc.expected_image` then checks by reference and digest (D18). It is not a passthrough-mode
switch (that is runtime state, never image content).

### D14 — One image per (vendor, driver **flavor**), never one per passthrough mode

Within a family member, the design target is a **single bootc host image that serves every
consumption model** for its vendor/profile, because the difference between "compute node", "MIG
node", "SR-IOV VF node" and "full PF passthrough node" is *runtime state*, not image content.
(This is the axis rule; how many members the release ships is D17.)

* **Ship the vendor driver active; blacklist only `nouveau`.** The host boots with the GPU
  initialized, so Fabric Manager, MIG slicing, SR-IOV VF creation and CUDA all work
  immediately — and NVML visibility exists for any on-demand flow (denominator rows 1-5).
* **Handover is a runtime unbind/bind.** For a node that needs the full PF without host
  management, the consumer unbinds `nvidia` from that specific PCI address and binds
  `vfio-pci` (`driverctl`, the OpenShift/KubeVirt GPU operator, or the site's own systemd
  unit). **The role never does this** (§2 non-goal) and the image never pre-configures it.
* **Forbidden in the image**, because each of them is a per-mode image in disguise: a
  `modprobe.d`/karg blacklist of `nvidia`, `vfio-pci.ids=` kernel args, `driver_override`
  files, or a boot-time bind unit. B-group asserts their absence (B7).
* **The one legitimate axis is the driver *flavor*** (D13): datacenter vs vGPU **host** driver.
  Both share the same module architecture (`nvidia.ko`, `nvidia-uvm.ko`,
  `nvidia-modeset.ko`, …) and the same packaging shape, so **one build skeleton with a single
  build argument** (`--build-arg DRIVER_SOURCE=…`) produces either flavor with identical
  modprobe config, systemd units and role tasks (H1), as two members of the family (D17). The
  flavor is chosen per **node role**, never per passthrough mode.

**Two caveats that must be documented, not papered over:**

1. **The vGPU host driver cannot run host-side CUDA workloads.** It supports SR-IOV VFs, MIG
   VFs and time-sliced vGPUs for *guests*, not container GPU workloads on the host. A cluster
   that mixes bare-metal container GPU workloads with vGPU VMs therefore still needs **both
   flavors** (per node, via the shared pipeline) — this is exactly why D13 exists and why
   `driver_profile` must be explicit rather than inferred.
2. **Runtime PF handover needs a clean teardown.** Unbinding `nvidia` and binding `vfio-pci`
   works cleanly on current enterprise GPUs (Ampere/Hopper/Blackwell) *provided* nothing holds
   the device: `nvidia-persistenced` and Fabric Manager must release it, and no CUDA context
   may be live. On older architectures a runtime handover can hit Function-Level-Reset
   problems; the fallback there is a boot-time binding in the **consumer's** boot config, or a
   reboot — a site decision, not an image variant this project ships, and with **no Red Hat KB
   position** (§3 negative result).

Role obligations under D14: validate *configuration* (driver active by default, `nouveau`
blacklisted, no baked pre-bind), never bind/unbind, never mutate kernel args or initramfs, and
report flavor + driver version + kernel release so a handover failure is diagnosable from
facts (§4 D12, H4).

**Scope of this rule — it is about the *passthrough-mode* axis only (see D17).** "One image" here
means *one image per (vendor, driver profile) serves every passthrough mode*. It is **not** a
statement that the release ships a single image: the family in D17 has one member per (vendor,
profile), and every member obeys this rule. Concretely forbidden are images that differ in
`nvidia` blacklisting, `vfio-pci` pre-binding, kernel args or bind units; permitted and expected
are images that differ in vendor and driver profile. A "golden bullet" that folds all vendors
into one artifact is the mirror-image mistake — rejected in D17 for blast radius, entitlement,
qualification and auditability, not because it would break the runtime handover.

### D15 — Fabric Manager: always in the image, activation is a NodeSet parameter

`nvidia-fabricmanager` is the one component whose *presence* and whose *activity* must be
split. Presence is image content (§1.2.1 row 5); activity is runtime state that depends on what
the node is for (§1.2.2): required for HGX/NVSwitch (NVLink partitioning, static FM
partitioning), optional for MIG, and must **not** run for standard-PCIe PF or plain compute
nodes.

So the **role does gain one runtime responsibility on bootc** — and this is a deliberate
reversal of the earlier "the role never starts it" position:

```yaml
edpm_accel_drivers:
  bootc:
    fabricmanager: auto        # auto | enabled | disabled
```

* `enabled` — `systemctl enable --now nvidia-fabricmanager` (asserting the package exists
  first: fail naming §1.2.1 row 5, never install it).
* `disabled` — ensure the unit is not enabled/active. This must also be the **image's default
  state** (unit shipped present but not enabled), so a non-NVSwitch node stays quiet even if the
  role never runs.
* `auto` — enable only when the running system reports an NVSwitch/NVLink fabric
  (`nvidia-smi -q` NVLink section / `nvidia-smi topo -m`); if the state cannot be established
  (e.g. the bootc node is still on the pre-switch kernel, D7), **warn and leave it disabled** —
  never guess, and never fall back to "enable everything".

Why this is bootc-legal and why it belongs in the role: `systemctl enable` only creates a
`multi-user.target.wants` symlink, which lives in `/etc` — the writable, upgrade-preserved
layer (D6). It is the counterpart of MIG/SR-IOV orchestration: same layer, same lifetime.

Ordering invariant (must be documented in E3/H3 and asserted where possible): for HGX, Fabric
Manager must be **up before** the consumer performs any FM-partition/passthrough bind, so a
consumer unit must carry `After=nvidia-fabricmanager.service` (or be triggered by it). The role
guarantees *activation*, never the binding, and never restarts the service while CUDA workloads
are live.

---

### D16 — Driver supply and the kernel pairing are release-artifact properties

The pairing that makes a GPU node work is created **once, at image build time**, and it belongs
to the RHOSO release rather than to any node:

```
RHOSO release R
  └─ bootc base image   rhel10/rhel-bootc:<x.y>      fixed by R
       └─ kernel release   k(R)                      exactly one, immutable
            └─ Red Hat driver set for k(R)           rhel-drivers, signed, prebuilt
                 └─ /usr/lib/modules/k(R)/*.ko       image content
```

Consequences the role, its variables and its messages must reflect:

* **`expected_kernel` is `k(R)`, not a free-form knob.** It is the kernel of the base image the
  release pins, and validation compares it against `uname -r`. A node running a different
  kernel release is running a *different image* — exactly the failure `validate_bootc.yml`
  exists to catch, and the one that would otherwise surface as a GPU-less compute node after
  the last upgrade.
* **`kernel_pin` stays rejected (D4).** Its intent — "make the kmod's kernel the booted
  kernel" — is satisfied structurally here; attempting it at deploy time could only break the
  pairing.
* **No fixed package set is asserted (D12).** Red Hat chooses the package set for `k(R)`; the
  role checks provenance (`modinfo -n` → `rpm -qf` → `sig_key`/`vermagic`), so a naming change
  in the channel never invalidates the check.
* **Driver updates are image updates.** A new driver means a new `k(R')` and a new image;
  `bootc switch`/`upgrade` replaces kernel, initramfs and kmods together (§1). The role must
  never be an update mechanism, and the release note must say that driver upgrades arrive as
  image updates (E4/H3).
* **The two flavors have different suppliers** (D13): `datacenter` from the Red Hat channel,
  `vgpu` from the vendor entitlement. `bootc.driver_profile` therefore also records *who
  supplies the kmod*, and the build pipeline takes it as a build arg (H1).
* **AMD makes no supply claim yet** (§9). `amd_gpu` bootc validation still works — the kmod
  either is or is not baked — but the plan does not assert a RHEL 10 channel for it, and ROCm
  remains a separate user-space install in every documented path (§1.1).

**What D16 does not decide.** It defines the *pairing* — one base image → one kernel → one
matching kmod — and therefore the determinism every validation rests on. How many artifacts the
release publishes from that pairing, which combinations are named as supported, and how a
non-release artifact gets accepted are D17 and D18.

### D17 — A family of vendor-specific hardened images, not one universal image

The release base image stays untouched and shared; each accelerator capability is a **thin,
vendor-specific layer** on top of it, published as its own artifact:

```
release base image   rhel10/rhel-bootc:<x.y>     (from R, unmodified — D16)
  │
  ├─ edpm-gpu-nvidia-datacenter    NVIDIA datacenter driver + CUDA userland
  │                                + nvidia-fabricmanager (installed, NOT enabled — D15)
  ├─ edpm-gpu-nvidia-vgpu          NVIDIA vGPU host driver (vendor entitlement — D13)
  │                                + nvidia-fabricmanager (installed, NOT enabled)
  ├─ edpm-gpu-amd                  amdgpu kmod (supply route open, §9) + ROCm user space
  └─ edpm (default)                no accelerator stack at all
```

Rules the family must obey:

1. **One member per (vendor, driver profile)** — never per passthrough mode (D14), and never per
   hardware SKU (SKU differences are runtime state plus qualification records, not content).
2. **Shared skeleton, per-member thin layer.** One Containerfile skeleton parameterised by
   `BASE_IMAGE` and `DRIVER_SOURCE` (H1) so the members cannot drift, with dnf/rhel-drivers usage
   confined to the layer that needs it.
3. **"Hardened" means narrow.** Each member carries only its own vendor's stack, and the build
   strips what it needed only transiently — no compilers, no `kernel-devel`, no DKMS leftovers, no
   vendored `.run` payloads, no `dnf` history. After the layer, the member should differ from the
   default EDPM image only by what §1.2.1 requires.
4. **The default EDPM image stays driver-free.** CPU-only nodes must not inherit GPU blast radius,
   and a GPU NodeSet pointing at the default image is a *loud* failure, not a silent GPU-less node
   (B2/B8, test matrix).
5. **Every member satisfies §1.2.1 in full** — rows 1-7 and 9 identically, row 8 as that member's
   own profile — and ships `nvidia-fabricmanager` installed-but-disabled where the vendor provides
   it (D15).
6. **Each member is qualified per SKU** on real hardware (§7 gate). Qualification is a property of
   the tuple *(image digest, SKU, driver version, kernel release)*, recorded — never implied by
   the image existing.
7. **Identity is machine-readable** and checked by the role: reference + digest from
   `bootc status`/`/etc/os-release`, compared with `bootc.expected_image` (D18).
8. **Versioning follows the release**: base image, `k(R)` and driver version appear in the tag and
   in the qualification record, so a support case maps a node to exactly one artifact.

Why not the alternatives:

* **Golden bullet single image** — rejected in §1 (blast radius, entitlement, undecidable
  qualification, digest→combination traceability). Note the runtime mechanics still hold: the
  rejection is about artifact *shape*, not about D14's runtime handover.
* **Per-passthrough-mode images** — forbidden (D14); passthrough differences are runtime state.
* **Per-SKU images** — this is per-passthrough-mode's cousin and multiplies into the whole
  hardware matrix; SKUs are qualified against a member, they do not get their own.

This repo still does **not** build or publish the family (§2 non-goals); it defines the contract
the members satisfy (E3/H1) and validates a running member (Group B).

### D18 — Certification contract for customer-, partner- and OEM-built images

The family covers what Red Hat ships; sites will still build their own (a different kmod, an OEM
board, a region-specific stack). "Certify" must therefore mean something checkable, not a
handshake — and it is precisely the validation-only design of D1 that makes it possible.

**Two tiers, because not everything can be checked in one place:**

| Tier | Runs where | Checks | Output |
|---|---|---|---|
| **1 — structural** | CI / the customer's build host, **offline against the image filesystem** (no target hardware, no running node) | lineage from the release's `rhel-bootc` base (KCS 7137784: from-scratch images unsupported); exactly one kernel and `/usr/lib/modules/<k>/` populated; the kmod is RPM-owned in the image's own rpmdb and reports `sig_key` + `vermagic` (both readable offline via `modinfo` on the extracted file); the required dracut drop-ins exist; **every** `/usr/lib/modules/*/initramfs.img` was rebuilt after the driver was added (`lsinitrd -f` extract == on-disk module, D5) with the kver passed explicitly; **no** `nvidia` blacklist, `vfio-pci.ids=` kargs, `driver_override` or bind unit (D14); `nvidia-fabricmanager` present and not enabled (D15); no DKMS/akmods/compilers/`.run` remnants; `bootc container lint` clean | build fails or the image is marked non-conformant |
| **2 — authoritative** | a **real node of the target SKU**, after `bootc switch` + reboot, converging the role with `bootc.strict: true` | everything Tier 1 cannot see: the kmod loads for the running kernel, `nvidia-smi`/NVML see the GPUs, MIG/VF/Fabric-Manager behaviour matches the SKU's mode, driver version and `expected_kernel` match, `expected_image` matches the running reference **and digest** | the **certification report** (B8) |

**The certification report is the deliverable.** A JSON document (B8) naming image reference +
digest, kernel release, driver version, driver profile, enabled vendors, GPU model and count,
Fabric Manager state, and every check with pass/skip/fail **plus the §1.2.1 row it implements**.
It is attached to the support case and to the per-SKU qualification record, and its schema is
stable across members so reports from different SKUs are comparable.

**Contract clauses, and where each is enforced:**

| # | Clause | Enforced by |
|---|---|---|
| C1 | built `FROM` the release's bootc base image of the matching release (or a documented supported equivalent); never from-scratch | Tier 1 |
| C2 | the kernel is the base image's `k(R)` — not replaced, not pinned, not rebuilt | Tier 1 + B4 |
| C3 | driver provenance: RPM-owned, signed, `vermagic` matches `k(R)`, and declared `driver_profile` matches what is actually baked | Tier 1 + B2/B3 |
| C4 | `nouveau` blacklisted in both `modprobe.d` and a dracut drop-in | B7 |
| C5 | nothing pre-bound: no `nvidia` blacklist, no `vfio-pci` kargs/`driver_override`/bind unit | B7 |
| C6 | Fabric Manager present and shipped disabled (where the vendor provides it) | B7 + D15 |
| C7 | no DKMS, no `akmods`, no `.run` installers, no compiler toolchain left behind | B3 + G1 |
| C8 | user space present for the vendor (`nvidia-smi`/NVML; ROCm for AMD, validated only as separate) | B2/B6 |
| C9 | the image is identified: reference + digest recorded and matched against `expected_image` | B8 |
| C10 | if the driver (or its firmware) must be in early boot, the initramfs was rebuilt for **every** `/usr/lib/modules/*` directory with an explicit kver, and its payload is byte-identical to the on-disk module — never a stale or half-rebuilt image | Tier 1 + B5 |

**Enforcement knobs.** `bootc.expected_image` (D8) plus `bootc.strict`:
strict → a node not running the certified member for its `driver_profile`/vendor set **fails**;
non-strict → warns and still records both references in the report. The digest is always
reported, so an escalation starts from an exact artifact rather than a tag.

**Boundary.** Certification says *"this artifact satisfies the contract and the checks passed"*.
It does not create a Red Hat support obligation for a third-party or OEM kmod — KCS 7137784 keeps
those vendor-owned — and it is not a hardware acceptance test: Tier 2 runs on *the SKUs the
customer declares*, so an unlisted SKU is unqualified even if its report looks good.

---

## 5. Task breakdown

Legend: each task lists **files**, the **change**, and **verification**. Tasks are executed
in order; groups A–E are one PR, F is the same PR's test half, G and H are follow-ups
(D11/PR 5 is a separate optional PR).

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
  the `.run` path too. Message wording matters: the bootc assert must say *image mode cannot
  host runtime module builds* (and that the module must be baked as image content) — it must
  **not** claim that RHEL forbids DKMS, because it does not (D2); the RHOSO policy sentence
  stays with the policy assert.
  Verify: unit-style molecule cases for both messages.

### Group B — `validate_bootc.yml` (the core deliverable)

This file is the **denominator checker**: B2-B5 + B7 map one-to-one onto §1.2.1 rows 1-4 and
9, and B8 closes the loop by identifying *which* family member is being validated (D17/D18).
That is what keeps the validation honest — it validates the *contract* that image build
automation satisfies, not an arbitrary package list.

- [ ] **B1 — Skeleton + no-op safety.**
  Files: new `roles/edpm_accel_drivers/tasks/validate_bootc.yml`.
  Change: gather minimal facts (`uname -r`, `rpm -q`), short-circuit with a clear
  `debug` when no vendor is `enabled`.
  Verify: molecule `bootc` scenario converge is green with all vendors disabled.

- [ ] **B2 — Driver presence + version assertions (name-independent, D12).**
  Files: `tasks/validate_bootc.yml`.
  Change: for each enabled vendor, **resolve the module for the running kernel**
  (`modinfo -n <family>`; fail if the family is absent) and read the version from the
  installed driver's own reporting (`modinfo -F version`, or `nvidia-smi --query-gpu=driver_version`
  when the module is loaded) — **do not** hardcode `nvidia-driver` / `kmod-nvidia-open` /
  `amdgpu-dkms` (D12; `rhel-drivers` picks the set, and no KB article confirms any fixed
  name). Assert version matches `bootc.expected_driver_version` when set (warn when unset,
  per D10 `strict`).
  Verify: molecule positive (mock RPM installed in `prepare.yml` under a *deliberately
  non-obvious* package name, to prove the check is name-independent) and negative
  (`expected_driver_version` mismatch). Expectations are chosen by
  `bootc.driver_profile` (D13), so a vGPU node is not judged against the datacenter stack.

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

- [ ] **B5 — Initramfs consistency (always) + presence (opt-in) — D5.**
  Files: `tasks/validate_bootc.yml` — **clone the task sequence of
  `roles/edpm_ddp_package/tasks/validate_bootc.yml`**, don't paraphrase it: resolve `uname -r`,
  set `/usr/lib/modules/<k>/initramfs.img`, `stat` it (exists/regular/non-empty), `sha256sum`
  the on-disk module, `lsinitrd -f <module path> <initramfs> | sha256sum` the extracted copy,
  then a single `assert` on `rc` and digest equality.
  Change: run the **consistency** comparison unconditionally whenever the driver payload is
  present in the initramfs (a mismatch means dracut was not re-run after the driver was
  installed, or the wrong kernel directory was rebuilt → fail); enforce **presence** only when
  `bootc.require_initramfs_payload` is true. Failure text follows the DDP voice: "bake it into
  the image, switch to that image, and reboot. The role does not rebuild initramfs on bootc."
  Verify: four molecule cases against a `cpio`-built fake initramfs (the pattern in
  `roles/edpm_ddp_package/molecule/bootc/prepare.yml`, `pkg_extras: dracut cpio`): (a) payload
  present and matching → pass; (b) payload present but with stale bytes → fail with the
  consistency message; (c) `require_initramfs_payload: true` and payload absent → fail with the
  presence message; plus (d) no payload and flag false → pass silently.

- [ ] **B6 — Final "validation scope" report.**
  Files: `tasks/validate_bootc.yml`.
  Change: `debug` summary stating exactly what was and was not validated (artifacts only,
  no hardware/NIC acceptance) — mirrors the DDP role's closing message, avoids false
  confidence in support escalations.

- [ ] **B7 — Boot-time module-visibility assertions (denominator rows 4 and 6, D14).**
  Files: `tasks/validate_bootc.yml`.
  Change: for NVIDIA vendors, assert the configuration **positively where required and
  negatively where forbidden**, never as observed runtime state:
  * required — a `modprobe.d` entry for nouveau (`blacklist nouveau` / `install nouveau
    /bin/false`) **and** the dracut drop-in carrying `omit_drivers+=" nouveau "` (the
    initramfs half is what actually matters at boot);
  * forbidden — a blacklist/`install … /bin/false` for **`nvidia`** itself, `vfio-pci.ids=`
    (or similar) vfio kernel args in the baked boot entries, a baked `driver_override` file,
    or a boot-time bind unit. Any of these means the image was built as a *per-passthrough-mode
    image*, which contradicts D14 and silently disables MIG/FM/VF work on that node.
  **Do not** assert anything via `lsmod`/`/sys` binding state — on bootc those describe the
  *previous* boot (D7); a loaded-state check belongs to H4.
  Rationale: this row is what makes passthrough, MIG, VF creation and FM partitioning all work
  from one image (§1.2.1 rows 4/6); failing here with "blacklist nouveau in the image / remove
  the nvidia blacklist" is far cheaper than discovering a GPU-less or non-partitionable node
  after the reboot.
  Verify: two molecule negative cases — blacklist removed → fails with "blacklist nouveau in
  the image"; `nvidia` blacklisted (or `vfio-pci.ids=` karg present) → fails with the D14
  message.

- [ ] **B8 — Image identity + the certification report (D17, D18).**
  Files: `tasks/validate_bootc.yml`.
  Change: read the running image identity (`bootc status --json` — the same call
  `roles/edpm_bootstrap/facts/bootc.fact` already makes — plus `/etc/os-release`
  `VARIANT`/`VARIANT_ID`) and compare it with `bootc.expected_image` when set: strict → fail
  with "this node is not running the certified image for profile `<driver_profile>` / vendor
  `<vendor>`", non-strict → warn, both listing expected vs actual **reference and digest**.
  Always write the **certification report** as JSON (`bootc.report_path`, default
  `/var/lib/openstack/accel-drivers/bootc-report.json`): image reference + digest, `uname -r`,
  `expected_kernel`, driver version, `driver_profile`, enabled vendors, GPU model/count,
  Fabric Manager state, and every check as pass/skip/fail **with the §1.2.1 row it implements**
  — the artifact attached to a support case and to the per-SKU qualification record (D18).
  Verify: negative case with a mismatched `expected_image` (both refs in the message) and a
  positive case asserting the report's schema keys and that every check maps to a §1.2.1 row.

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

- [ ] **C4 — Fabric Manager activation (D15).**
  Files: new `tasks/fabricmanager_bootc.yml` (included from `validate_bootc.yml`'s caller, after
  validation), `defaults/main.yml`, `meta/argument_specs.yml`.
  Change: implement `bootc.fabricmanager: auto|enabled|disabled`.
  * preflight — when the requested state is `enabled`, assert the package and unit exist
    (`rpm -q nvidia-fabricmanager`, `systemctl cat nvidia-fabricmanager`) and fail naming
    §1.2.1 row 5 ("bake nvidia-fabricmanager into the image"); **never install**;
  * act — `systemd` module `enabled: true, state: started` / `enabled: false, state: stopped`
    (idempotent, `/etc` only, D6); for `auto`, detect NVSwitch/NVLink via `nvidia-smi` and
    enable only on a positive, unambiguous result, otherwise warn + leave disabled (D7-safe:
    do not treat pre-reboot state as authoritative);
  * guard — never restart while a compute instance is live (reuse the `ExecCondition` idea from
    `templates/edpm_nvidia_mig_apply.service.j2`), and never touch the unit on non-NVIDIA
    vendors.
  Verify: four molecule cases — `enabled` (unit active), `disabled` (unit inactive), `auto` on a
  system without NVSwitch (stays disabled + warning), `enabled` without the package baked
  (fails with the row-5 message, and `dnf` is never invoked).

### Group D — Defaults, argument spec, metadata

- [ ] **D1t — Add the `bootc` block to defaults.**
  Files: `roles/edpm_accel_drivers/defaults/main.yml`.
  Change: exactly as in D8.
- [ ] **D2t — Mirror in argument spec.**
  Files: `roles/edpm_accel_drivers/meta/argument_specs.yml` (currently 207 lines,
  `main:` only). Add types/defaults/descriptions; explicitly document that
  `kernel_pin`, `repo`, `custom_url`, `.run`, `method: rhel_drivers` and DKMS are
  ignored/rejected on bootc, and document `bootc.driver_profile` (`datacenter` | `vgpu`,
  D13) with the vGPU host-driver caveat, `bootc.fabricmanager` (`auto` | `enabled` |
  `disabled`, D15) including the "package must already be baked" failure mode, and
  `bootc.expected_image` (D18) including that it names a **family member or a certified site
  build** and that the digest is reported even when the check is off.
- [ ] **D3t — Declare EL10 support.**
  Files: `roles/edpm_accel_drivers/meta/main.yml`.
  Change: `galaxy_info.platforms` gains `versions: ['9', '10']`.

### Group E — Documentation

- [ ] **E1 — Role page.**
  Files: `docs/source/roles/role-edpm_accel_drivers.rst`.
  Change: new "Image mode (bootc)" section: two-mode contract, what must be baked, the
  variable table (including `expected_image`, `driver_profile`, `fabricmanager`), failure
  semantics, how the role identifies the running family member, and the explicit
  "validation-only, no hardware check" caveat.
- [ ] **E2 — Playbook page (missing today).**
  Files: new `docs/source/playbooks/accel_drivers.rst` (+ entry in
  `docs/source/playbooks.rst`), **structurally parallel to
  `docs/source/playbooks/select_kernel_ddp_package.rst`**, including its two load-bearing
  sentences adapted to this role: (a) "in image mode on bootc hosts, the role validates the
  driver baked into the image and the matching payload in the currently running kernel's
  initramfs; it does not install packages, run dracut, or reload the driver"; (b) "for image-mode
  bootc customization and image-build verification, see `dev-docs/bootc.md`. Runtime role
  validation does not customize the image." Keeping the two pages the same shape is what stops a
  second, divergent customization story from appearing.
- [ ] **E3 — Image-build contract + cross-repo pointer.**
  Files: `docs/source/roles/role-edpm_accel_drivers.rst` (or a new
  `docs/source/bootc-accel-image.rst`), cross-referencing `dev-docs/bootc.md` and the
  `Containerfile` used by the Image Mode build.
  Change: state plainly that the driver is **image content supplied by RHEL 10 and installed by
  the release image build** for the release's pinned kernel (§1, D16); a site only adds driver
  content when it extends the image (vGPU vendor package, AMD, or a site-built kmod) and must
  stay on that same kernel. Then state the invariant that matters most: **every GPU
  node needs the host driver and a `nouveau` blacklist, including PF/VF-passthrough and
  MIG/Fabric-Manager-partitioned nodes** — omitting the driver does not just remove the
  accelerator, it makes Fabric-Manager static partitioning impossible (§1.2). Then list what
  the image must contain — **as the numbered denominator checklist of §1.2.1**, one item per
  row, so an image (or a build pipeline) can be reviewed against the same list the role
  validates:
  * RHEL 10.1+: `dnf install -y rhel-drivers && rhel-drivers install <nvidia|amdgpu>`
    (mirroring KCS 7148400), **passing the driver explicitly** — auto-detect is meaningless
    on a build host without the target GPU (D11);
  * AMD: ROCm user space is a **separate** install (`dnf install rocm rocm-devel`);
  * dracut drop-ins are **required**: `/etc/dracut.conf.d/99-blacklist-nouveau.conf`
    (`omit_drivers+=" nouveau "`), `99-nvidia-early.conf`, `/etc/modprobe.d/blacklist_nouveau.conf`;
  * **the customization recipe is the DDP recipe, not a new one**: point at `dev-docs/bootc.md`
    (its worked DDP example) and give the accelerator form of the same step — `dracut --force
    --add-drivers <module> … "${modules_dir}/initramfs.img" "${kver}"` for **every**
    `/usr/lib/modules/*` directory, kver explicit (never `uname -r` in a build container), then
    `bootc container lint`. State that this is only needed when the driver must be live in early
    boot (vGPU / early KMS), that the role never rebuilds an initramfs on bootc, and that a
    half-rebuilt initramfs is caught by validation (D5);
  * **one image per driver flavor, never per passthrough mode** (D14): the vendor driver
    stays **active** at boot and only `nouveau` is blacklisted. Document explicitly that
    `nvidia` must **not** be blacklisted, and that `vfio-pci.ids=` kargs, baked
    `driver_override` files or a boot-time bind unit are **anti-patterns** (they turn the
    image into a per-passthrough-mode image and disable MIG/FM/VF work). State that the
    `vfio-pci` handover is a **runtime unbind/bind by the consumer** (`driverctl`, the
    virtualization operator, or the site's own unit), and give the teardown requirement
    (`nvidia-persistenced` and Fabric Manager released, no live CUDA context) plus the
    older-architecture FLR caveat with the reboot/boot-time-binding fallback;
  * `dracut --force` over every `/usr/lib/modules/*`, then `bootc container lint`;
  * optionally `nvidia-persistenced` / `/usr/lib/nvidia/sriov-manage` (MIG/SR-IOV runtime,
    Group C);
  * **`nvidia-fabricmanager` is always baked, and shipped *not enabled*** (D15): required for
    HGX/NVSwitch (NVLink partitioning, static FM partitioning), optional for MIG, must not run
    on standard-PCIe PF or plain compute nodes. The role activates it from a NodeSet parameter
    (`bootc.fabricmanager`); document the **ordering invariant** — for HGX the service must be
    up *before* any FM-partition/passthrough bind, so a consumer unit needs
    `After=nvidia-fabricmanager.service`;
  * **vGPU hosts are the other flavor** (D13/D14): the host carries the vGPU host driver
    (AIE/GRID vGPU Manager) instead of the datacenter driver, and guests carry their own
    guest drivers. Document that the flavor is chosen by **node role** (bare-metal container
    GPU workloads vs vGPU VMs) — because the vGPU host driver cannot run host-side CUDA, a
    mixed cluster needs both flavors, from the same build pipeline with one build argument —
    and that neither flavor is a passthrough-mode variant;
  * **the family and its members** (D17): a table of `edpm` (default, no accelerator stack),
    `edpm-gpu-nvidia-datacenter`, `edpm-gpu-nvidia-vgpu`, `edpm-gpu-amd` — one row per member
    with vendor, profile, what it adds over the default image, which consumption models it
    serves, and which SKUs it is qualified on. State that the members share one skeleton so they
    cannot drift, that the **default image carries no driver at all**, and that all members obey
    "one image per (vendor, flavor), never per passthrough mode" (D14/D17). Add the
    **certification checklist** (D18 clauses C1-C9) as the reviewable form of this section, and
    say plainly that a site/partner/OEM image is accepted by *satisfying the checklist and
    producing a Tier-2 report*, not by asking for a rebuild;
  * RHEL 10.1+ signs the OSS driver into the kernel trusted keyring → no MOK enrollment is
    needed. KCS 7148400 stays a *technique* reference (Unverified, MicroShift TP) for the
    exact build steps — dracut drop-ins, explicit driver argument, lint — which is what this
    plan adopts; support for the RHOSO combination rests on §1/D16, not on that article.
- [ ] **E4 — Release note / upgrade note.**
  Files: `docs/source/*` release notes location (confirm existing convention; otherwise the
  role page "Changed behaviour" section).
  Change: bootc NodeSets that previously failed with "not supported" now either pass
  validation or fail with an actionable image-build message. Call out the two new per-NodeSet
  knobs and that they are *NodeSet*, not image, decisions: `bootc.driver_profile`
  (`datacenter` | `vgpu`, D13) and `bootc.fabricmanager` (`auto` | `enabled` | `disabled`,
  D15). State plainly that the image ships `nvidia-fabricmanager` **installed but not
  enabled**, that HGX/NVSwitch NodeSets must set `enabled` (and order their consumer unit
  `After=nvidia-fabricmanager.service`), and that the role enables the unit and never installs
  it. State that accelerator drivers on bootc are **supported at RHEL 9 parity** and that the
  driver is Red Hat-supplied and baked by the release image build, so **driver updates are
  image updates** (§1, D16) — never `dnf` on a node. Add the artifact-level change: the
  accelerator stack now comes as a **family of vendor-specific images** (D17), so a GPU NodeSet
  must select a member instead of the default image (which has no driver), and the node will
  name the member it runs (`bootc.expected_image`, D18) in its validation report. Also note that
  a bootc node no longer gets kernel pinning, DKMS or `.run` installers (`kernel_pin`,
  `method: dkms`, `.run` are rejected with an image-build message).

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
- [ ] **F5 — Family conformance job (Tier 1, D18).**
  Files: CI job in whatever repo hosts the image build (this role's CI only if the build lands
  here).
  Change: run the Tier-1 structural checks over **every** family member and over a deliberately
  broken image (driver removed, `nvidia` blacklisted, `nvidia-fabricmanager` enabled by default,
  module unsigned), so the *checker* is tested as well as the artifacts. Cheap because it needs
  no hardware and no bootc boot.
  Verify: the four broken images fail with the clause that failed (C1-C9), the good ones pass.

### Group G — Policy enforcement backport

- [ ] **G1 — Provenance check for mutable hosts (follow-up PR).**
  Files: `tasks/dkms_restrictions.yml`, `molecule/nvidia_repo/*`.
  Change: after install, assert the module that loaded is RPM-owned and not DKMS-managed
  (`rpm -qf $(modinfo -n <family>)`, `rpm -q dkms akmods`), instead of inferring DKMS from
  `module_stream`/`package_name` strings. This closes the el10 "DKMS-based repo passes
  silently" gap and makes the policy assert effective. **Also reword the policy message**
  (D2): the claim is *RHOSO does not support DKMS-managed drivers* — RHEL itself documents a
  DKMS path (RHEL for NVIDIA guest, EPEL + `nvidia-open dkms`), so the current "not supported
  on RHEL systems" wording overstates it.
  Verify: el10 molecule run fails with a clear message when a DKMS-built module is present.
- [ ] **G2 — Deduplicate the two policy asserts into `tasks/validate_driver_policy.yml`.**
  Files: new shared include used by both modes (policy only; technical assert stays in the
  bootc path).

### Group H — Cross-repo follow-ups (tracked here, executed elsewhere)

- [ ] **H1 — GPU bootc image **family** build: one skeleton, N vendor-specific members.**
  Repo: `s2i-openstack-containers` / `edpm-image-builder` (whichever owns the EDPM bootc
  Containerfile at the time); site extensions reuse the same skeleton.
  Per D16 the kernel↔kmod pairing is created here; per D17 the output is a **family**, not one
  image.
  Change: one Containerfile skeleton parameterised by `--build-arg BASE_IMAGE=<release
  rhel-bootc>` and `--build-arg DRIVER_SOURCE=<nvidia-datacenter|nvidia-vgpu|amd>`, emitting one
  hardened member per (vendor, driver profile) plus the untouched default EDPM image that carries
  no accelerator stack. Per member, per KCS 7148400 and E3: `rhel-drivers install <driver>` with
  an **explicit** driver argument (auto-detect has nothing to detect in a build context), the
  mandatory dracut drop-ins, the **DDP-shaped dracut loop** — `for modules_dir in
  /usr/lib/modules/*; do kver=$(basename "$modules_dir"); dracut --force --add-drivers <module>
  "${modules_dir}/initramfs.img" "${kver}"; done` (explicit kver; `uname -r` inside a Containerfile
  reports the builder's kernel, not the image's) — `bootc container lint`, and
  then the strip step that makes the member *hardened* rather than merely "driver added"
  (no compilers, no `kernel-devel`, no installers, no `dnf` history — D17 rule 3). Publish each
  member under its own tag into the release namespace and register it in a **family manifest**
  (image ref → vendor, driver profile, base image, `k(R)`, driver version, qualified SKUs) that
  H2, H3 and the role's `bootc.expected_image` all read.
  This is the **§1.2.1 denominator expressed as build steps** (rows 1-6 and 8); because those rows
  are target-independent, the skeleton serves every target and only *vendor + driver selection* is
  a build parameter. **No** per-passthrough-mode variants (no `nvidia` blacklist, no
  `vfio-pci.ids=` kargs, no boot-time bind unit) — that is D14, and the family axis is D17.
  **Contract, not a recipe:** the pipeline must *check* its own output against §1.2.1 **and** the
  D18 Tier-1 clauses for **every** member (F5), so a non-conformant member never reaches a
  release. The role then re-checks the same rows per node (Group B) and reports the digest (B8),
  so drift between build and validation is caught in CI or at deploy time — never on a running
  compute node.
- [ ] **H2 — Operator-side guidance/validation.**
  Repo: `openstack-operator`, `config/services/dataplane_v1beta1_openstackdataplaneservice_accel_drivers.yaml`
  + CRD docs.
  Change: document that `accel-drivers` on a bootc NodeSet requires an
  `spec.baremetalSetTemplate.osBootcContainerImage` naming a **member of the image family**
  (D17) or a certified site build (D18) — the *default* EDPM image carries no accelerator stack
  and must fail loudly rather than boot a GPU-less node. Surface the per-NodeSet knobs that
  cannot be image content: the enabled vendors (which select the member together with
  `bootc.driver_profile`, D13), `bootc.fabricmanager` (D15 — `enabled` on HGX/NVSwitch
  NodeSets, `disabled` elsewhere), and `bootc.expected_image` (D18 — the certified reference the
  node must be running). Optionally a webhook that warns when the service is enabled with
  `osImageType: bootc` and either no image is set or the image is not in the family manifest
  (H1), since that combination can only fail at deploy time.
- [ ] **H3 — Product docs.**
  Repo: `rhoso-customer-docs` / `dev-docs`.
  Change: "GPU on bootc" procedure that matches the supply model and the artifact shape.
  **Start with the selection table** — which family member for which node (D17): default `edpm`
  for no GPU; `edpm-gpu-nvidia-datacenter` for bare-metal CUDA, MIG, SR-IOV VF and full-PF
  passthrough; `edpm-gpu-nvidia-vgpu` for vGPU hosts; `edpm-gpu-amd` for AMD/ROCm — each with the
  consumption models it is qualified for and the note that **passthrough style is not part of
  the choice** (it is runtime state). Then the flow: pick the member → set it as
  `osBootcContainerImage` → set `bootc.driver_profile` / `bootc.fabricmanager` /
  `bootc.expected_image` → deploy → post-reboot verification (`nvidia-smi`, plus the B8 report) →
  driver updates as **image updates**. State the caveats explicitly: (a) any *site-built* image must install the
  driver for the same kernel as the base image it starts from, with an explicit driver argument
  (`rhel-drivers` auto-detection is a *local-system* behaviour and has nothing to detect in a
  build context); (b) the driver/kernel/**hardware** combination is qualified per SKU, per family
  member, not at deploy time; (c) AMD needs ROCm installed separately and has no settled supply
  route yet (§9); (d) one image carrying every vendor stack is *possible but not a supported
  shape* — say why in one paragraph (§1) so operators do not build it by accident.
  **Customization path for end users and vendors** (§1): the image may be customized, and the
  accelerator customization page must be written as the sibling of the DDP one — same
  `dev-docs/bootc.md` section, same dracut loop with an explicit kver, same "the role validates,
  it does not rebuild the initramfs" sentence — so a site learns one customization model for
  every EDPM role. Note explicitly that a customized image keeps the same contract and is
  validated by the same code, and that initramfs work is only needed for early-boot drivers.
  **Certification path for site/partner/OEM images** (D18): the C1-C10 checklist, the Tier-1
  offline checks (run it in your own CI, F5 harness), the Tier-2 run on the target SKU, and the
  report to attach to a support case — plus the boundary that certification is not a Red Hat
  support statement for a third-party kmod. Also state that **static pre-binding of GPUs to
  `vfio-pci` is not a universal prerequisite** (upstream dynamic Fabric-Manager-partition flows
  require the GPUs to be NVML-visible, §1.2) and that it is an upstream, not a
  Red-Hat-documented, procedure.
  Conversely — and this is the point operators most often get wrong — **"no `vfio-pci`
  binding" does not mean "no host driver"**: PF/VF and MIG/Fabric-Manager-partition passthrough
  still need the datacenter host driver and a `nouveau` blacklist; vGPU needs the vGPU host
  driver (AIE/GRID vGPU Manager) on the host and guest drivers in the guests.
  Finally, document the Fabric Manager split (D15): the image provides the package and its
  units, the NodeSet decides whether they run — `bootc.fabricmanager` is the knob, `enabled`
  is mandatory for HGX/NVSwitch NVLink partitioning and must stay off for standard-PCIe PF and
  plain compute, and the HGX ordering invariant is `After=nvidia-fabricmanager.service`.
- [ ] **H4 — Post-reboot loaded-state validation (candidate).**
  Design a follow-up that verifies `lsmod`/`nvidia-smi` *after* the bootc reboot, since the
  role intentionally cannot use `lsmod` at deploy time (D7). Naturally folds into the D18 Tier-2
  certification run, which happens on the rebooted node.
- [ ] **H5 — Qualification records per family member × SKU.**
  Repo: whichever owns the release artifacts + `rhoso-customer-docs`.
  Change: keep the map *(image digest, SKU, driver version, kernel release) → qualified* per
  member, sourced from D18 Tier-2 reports, and publish the supported subset (D17 rule 6). This is
  what makes "vendor-specific hardened images" a support claim instead of a naming convention —
  and it is the only place where per-SKU statements are allowed to live.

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
| `bootc` + signed kmod owned by an oddly-named package (e.g. `rhel-drivers`-chosen set) | bootc | **passes** — proves validation is name-independent (D12) |
| `bootc` + driver present but ROCm/user-space absent (AMD) | bootc | warns: kernel driver validated, user-space stack is out of scope |
| `bootc` + `method: rhel_drivers` requested | bootc | fails: local-system installer has no meaning on an immutable node (D11/D12) |
| `bootc` + `kernel_pin.enabled: true` | bootc | fails with "kernel is an image property" |
| `bootc` + `.run` / DKMS | bootc | fails with technical message (not the taint message) |
| `bootc` + `require_initramfs_payload: true`, payload absent | bootc | fails with the initramfs message (DDP voice: bake it, switch, reboot) |
| `bootc` + driver payload present in the initramfs but with **stale bytes** (dracut not re-run after the driver was installed) | bootc | fails the **always-on consistency** check: extracted SHA-256 ≠ on-disk module (D5) |
| `bootc` + payload absent, `require_initramfs_payload: false` | bootc | passes — presence is opt-in, consistency only applies to a payload that exists (D5) |
| `bootc` + `nouveau` present/not blacklisted | bootc | fails with "blacklist nouveau in the image" (required for every GPU node, §1.2, B7) |
| `bootc` + passthrough-destined node with **no** host driver | bootc | fails — explicitly covered: "passthrough nodes still need the host driver"; must not silently pass because nothing is bound to `vfio-pci` |
| `bootc` + `driver_profile: vgpu` but datacenter driver baked | bootc | fails naming the vGPU Manager, not the datacenter driver (D13) |
| `bootc` + `driver_profile: datacenter` and vGPU Manager baked | bootc | fails (reverse profile mismatch) |
| `bootc` + `nvidia` blacklisted at boot (or `vfio-pci.ids=` karg / baked bind unit) | bootc | fails: that is a per-passthrough-mode image, not a flavor (D14, B7) |
| `bootc` + both `nvidia` and `vfio-pci` loadable, nothing bound | bootc | **passes** — this is a conformant family member: driver active, handover left to the consumer (D14) |
| `bootc` + `fabricmanager: enabled`, package baked | bootc | unit enabled and started; no `dnf`, no binding |
| `bootc` + `fabricmanager: enabled`, package not baked | bootc | fails naming the image row ("bake `nvidia-fabricmanager`"), never installs it (D15) |
| `bootc` + `fabricmanager: disabled` on an HGX-shaped host | bootc | unit stopped/disabled, plus a warning that FM is required for NVSwitch NVLink partitioning |
| `bootc` + `fabricmanager: auto`, no NVSwitch visible | bootc | stays disabled, warns "cannot confirm fabric membership" instead of enabling (D7-safe) |

| `bootc` + release image (Red Hat NVIDIA driver for `k(R)`), `strict: true` (default) | bootc | **passes** — the supported reference case: no `dnf`, no `dracut`, no `grubby` (D16) |
| `bootc` + baked kmod whose `vermagic` ≠ `uname -r` (image built from a different base) | bootc | fails: the node is not running the release image (D16) |
| `bootc` + `expected_kernel` ≠ `uname -r` | bootc | fails naming both values and the running image (D16) |
| `bootc` + `driver_profile: vgpu` with a vendor-sourced kmod | bootc | passes; the report names it a vendor-supplied flavor, not a Red Hat-channel driver (D13/D16) |
| `bootc` + `expected_image` set to the platform's datacenter member | bootc | passes; report records reference **and digest** (D18) |
| `bootc` + `expected_image` set, node actually running another family member (vgpu image) | bootc | fails: "not the certified image for profile `datacenter`", expected vs actual ref+digest in the message (D18) |
| `bootc` + `expected_image` set, node running a site-built image with a matching profile | bootc | passes (certified site build), report marks it non-family / site-certified (D18) |
| `bootc` + default EDPM image (no accelerator stack), any vendor enabled | bootc | fails naming the member to use (D17: the default image carries no driver) |
| `bootc` + two vendors' stacks in one image | bootc | warns: golden-bullet shape, not a supported artifact shape; report names the ambiguity (D17) |
| `bootc` + B8 report schema | bootc | report contains image ref+digest, kernel, driver version, profile, vendors, GPU model/count, FM state, and per-check §1.2.1 row mapping |

Guard rails: every test asserts that in bootc mode **no task touches `dnf`, `dracut`,
`grubby`, or `grub2-mkconfig`**, and that **no task binds or unbinds a device to/from
`vfio-pci`** (module presence is image content; binding is a runtime, consumer-side handover,
§1.2, D14). The family/certification rows are the cheap half: they need no hardware, and F5 runs
the same clauses over the built members offline (D18 Tier 1) so an artifact-shape regression is
caught before a node ever boots it.

---

## 7. Rollout

1. **PR 1** — Groups A–E + F (single reviewable unit, D9 respected). No user-visible change
   on RPM hosts. `bootc.strict: false` default for one release → warn-only.
2. **PR 2** — flip `bootc.strict: true` (the default for a supported combination) once the
   **first family member** — `edpm-gpu-nvidia-datacenter` — is built in CI (F5 green, H1) and
   validated end-to-end on real hardware (D18 Tier 2). The support position is settled (§1, D16),
   so this is an engineering gate, not a product one. Remaining members (`nvidia-vgpu`, `amd`)
   join the family as they clear the same gate; an absent member is simply not offered, and
   `strict: true` fails a node asking for it rather than degrading to the default image.
3. **PR 3** — Group G (provenance backport + policy-message rewording for mutable/RHEL 10).
4. **PR 4+** — Group H2/H3 docs and operator validation.
5. **PR 5 (optional, independent)** — D11 `method: rhel_drivers` for mutable RHEL 10.1+
   hosts. Deliberately last: it changes behaviour on the path people use today.

Rough effort: A–E ≈ 1–2 engineer-weeks (C4 / Fabric Manager activation is small but needs the
four molecule cases before it can be trusted; B8's report schema adds ~2 days); F ≈ +3–5 days
(incl. the two D14 negative cases, the four `bootc.fabricmanager` cases and the three
`expected_image` cases); F5 ≈ +2–3 days (Tier-1 harness, no hardware needed); G ≈ 2–3 days;
D11 ≈ 3–4 days; H1 skeleton + first member ≈ 3–5 days once the build repo is agreed (each
additional member is a thin layer, ~1 day); H3 docs ≈ 2–3 days larger than before because the
selection table and the certification path are new prose. The only unbounded item is **hardware
access per member per SKU** for the D18 Tier-2 runs (§7 step 2) — that grows with the family, so
it is the argument for qualifying members incrementally rather than all at once.

---

## 8. Risks & mitigations

| Risk | Severity | Mitigation |
|---|---|---|
| **Kernel↔driver skew in the image** — a base-image bump without rebuilding the driver set, or a site image built on another base, yields a kmod that cannot load (`vermagic` mismatch) and a node that boots GPU-less | **High** | D16 makes `k(R)` explicit and machine-checked (`expected_kernel`, `vermagic`, `sig_key`); `validate_bootc.yml` turns the skew into a hard deploy failure instead of a surprise after `bootc switch`; H1 rebuilds the driver set per base-image bump; dedicated CI row for the mismatch |
| **Build↔validation drift** — the pipeline and the role disagree about what the image must contain (a §1.2.1 row added or renamed, a dracut drop-in forgotten, Fabric Manager missing) | **High** | one contract (§1.2.1) with two independent checkers: the H1 build asserts it, the B-group re-asserts it per node; drift fails at deploy instead of on a compute node |
| **Site images diverge from the release pairing** (site-built or vendor kmod for a different kernel than the base image) | **High** | H3 states the rule (same kernel as the base image, explicit driver argument); D16 validation rejects foreign `vermagic`/unsigned kmods; B6 reports the observed driver/kernel/GPU so escalations start from facts |
| `rhel-drivers` auto-detection run in a **build** context (no target GPU present) selects nothing or the wrong driver | Medium | H1 mandates an explicit driver argument (`rhel-drivers install nvidia`, `--force` where compatibility checks cannot pass on a GPU-less builder); E3 shows the exact line; validation fails loudly when no NVIDIA kmod is baked |
| Fixed-package-set validation (`kmod-nvidia`/`nvidia-driver`) would be wrong — no KB article confirms that set for bootc | Medium | D12: provenance-based, name-independent checks; B2 test uses a deliberately odd package name |
| **AMD supply route unsettled** — no RHEL 10 channel decision for the `amdgpu` kmod in this plan, and ROCm is always a separate user-space install | **High** | AMD bootc nodes are validated-only: the role checks whatever is baked and reports it, docs make no supply claim, §9 keeps it open; no AMD bootc SKU statement until decided |
| An AMD SKU mistaken for supported because the kmod validates | Medium | Same row's reporting: validation reports *artifacts*, and E3/H3 say ROCm is out of the role's validation scope |
| Driver silently lost after an image switch to a non-GPU image | **High** | That is precisely what `validate_bootc.yml` turns into a hard deploy failure |
| **Operators assume passthrough nodes need no host driver** ("nothing is bound to vfio-pci, so why bake a driver?") | **High** | Docs+validation: PF/VF/MIG-partition passthrough still needs the datacenter driver and `nouveau` blacklist, and Fabric-Manager static partitioning is impossible without it (§1.2). Explicit test-matrix row; message must say so rather than "no driver needed" |
| vGPU node judged against datacenter expectations (or vice versa) | Medium | `bootc.driver_profile` (D13) + two profile-mismatch test cases; failure message names the actual missing artifact |
| **Unified image silently drifts into per-mode images** — someone "fixes" a passthrough node by blacklisting `nvidia` at boot or adding `vfio-pci.ids=` kargs, which then breaks MIG/FM/VF creation on every node built from that image | **High** | D14 makes it explicit contract; B7 asserts the *absence* of `nvidia` blacklists / pre-bind config; two negative molecule cases; E3/H3 call those constructs anti-patterns with the runtime-handover alternative |
| **Runtime PF handover does not complete cleanly** — FLR/teardown failures when unbinding `nvidia` (device held by `nvidia-persistenced`, Fabric Manager, or a live CUDA context), more likely on older GPU architectures | Medium | Out of the role's hands (§2 non-goal): documented teardown prerequisite + reboot/boot-time-binding fallback (E3/H3); B6 reports driver/flavor/kernel so the failure is diagnosable; H4 post-reboot check; no Red Hat KB position is stated rather than implied support (§3) |
| **Fabric Manager enabled where it must not run** (standard-PCIe PF, plain compute) or forgotten on HGX, causing NVLink partitioning to fail late and obscurely | Medium | D15: image ships the unit *disabled*, `bootc.fabricmanager` makes activation explicit per NodeSet, `auto` only enables on positive NVSwitch detection and warns otherwise; HGX ordering invariant documented (`After=nvidia-fabricmanager.service`) |
| "One image per vendor" is misread as "one image for **both flavors**" (datacenter + vGPU host driver in a single artifact) | Medium | E3/H3 state the vGPU host driver cannot run host-side CUDA, so a mixed cluster needs **two members** from the same skeleton (D17); D13's `driver_profile` plus B8's identity check make the mismatch a loud failure rather than a silent one |
| Users perceive "validation-only" as "pointless" | Medium | E1/E4 docs + `debug` scope report (B6); position as "the role proves the node runs the release image, so a broken image fails at deploy instead of on a compute node" (§1, D16) |
| `strict: false` masks a broken image during the rollout window | Medium | warn-only is limited to the window before the first family member is CI-built and hardware-validated (§7 step 2); log at WARNING with exact expected/actual values, and B6/B8 report the same numbers |
| MIG units are host state lost on reprovision | Medium | Documented (C3); follow-up to ship units in the image |
| Post-reboot state not validated | Medium | Explicitly out of scope (D7, H4) so nobody assumes `lsmod` was checked |
| **Family sprawl** — every new SKU "needs" its own image, so the family drifts into a per-SKU (then per-mode) matrix nobody can qualify | **High** | D17 rule 1 (one member per vendor × profile) with the alternatives named and rejected; the family manifest (H1) is the closed list; §9 keeps AMD/vGPU membership a decision, not an invitation |
| **A member is published without per-SKU qualification**, so "vendor-specific image exists" is read as "combination supported" | **High** | D17 rule 6 + H5 qualification records; D18 Tier 2 before the member is offered; E3/H3 state that an existing artifact is not a support statement |
| **Golden bullet reappears by accretion** — someone adds another vendor's stack to an existing member "to save an image", and every node inherits the blast radius and the entitlement question | **High** | B8 warns on multi-vendor images with the D17 rationale in the message; E3 lists the member contents explicitly; the strip step in H1 keeps members narrow |
| **Half-rebuilt initramfs in a customized image** — dracut run before the driver was installed, run for one `/usr/lib/modules/*` directory only, or invoked with the *builder's* `uname -r`, so early boot disagrees with `/usr/lib/modules` | **High** | D5's always-on consistency check (extracted vs on-disk SHA-256, the DDP technique) turns it into a deploy-time failure; D18 C10 + Tier 1 check every modules directory at build time; the documented recipe loops `/usr/lib/modules/*` with an explicit kver (E3/H1/H3) |
| **A second customization story appears** — accelerator docs invent their own dracut/Containerfile recipe that drifts from the DDP one users already follow | Medium | E2/E3/H3 make the accel pages structurally parallel to `select_kernel_ddp_package.rst` + `dev-docs/bootc.md` and reuse the identical dracut loop; the role's messages use the same voice as the DDP role |
| **Build↔validation drift of the *family manifest*** — the manifest, the published tags and `bootc.expected_image` disagree after a rebuild | Medium | D18 compares reference **and digest**; H5 records digests; a stale manifest fails deploy instead of silently re-pointing a tag |
| **Certification is mistaken for a Red Hat support statement** for a third-party/OEM kmod | Medium | D18 boundary clause + KCS 7137784 (third-party drivers vendor-owned); H3 spells out what certification does and does not buy |
| Divergence from DDP role conventions over time | Low | Both roles share the same contract shape; consider a shared `bootc_validate` snippet later |

---

## 9. Open questions

None of these blocks Groups A-G: every one is an *artifact, packaging or qualification* decision,
and the plan states the default it assumes while the decision is open. Ordered by how much they
change the deliverable.

1. **AMD as a family member** — is `edpm-gpu-amd` a member the release publishes, and what is the
   supported route for the `amdgpu` kmod (Red Hat channel vs vendor), with ROCm as a documented
   separate install? Until decided, the member does not exist, AMD bootc nodes are validated but
   make no supply claim, and the plan asserts no AMD supply anywhere (§1, D17).
2. **vGPU as a family member** — is `edpm-gpu-nvidia-vgpu` a published member (vendor-entitled
   content, build arg + validation), or site-build-only with `bootc.driver_profile: vgpu` failing
   on the default image with an actionable certification message? Note the precedent cuts against
   embedding it (KCS 7108111: no plans to embed vGPU drivers in RHEL AI images), which makes
   site-build + certification the likely answer (§1.1, D18).
3. **Does the family need per-platform members** — the RHEL AI precedent has per-cloud variants
   (`bootc-aws-*`, `bootc-azure-*`, `bootc-gcp-*`). EDPM targets bare metal, so the assumption is
   one member per (vendor, profile) with **no** platform axis; if platform-specific enablement
   ever appears it would require *amending D17 rule 1* — a deliberate decision — and must never
   arrive as a per-mode or per-SKU variant.
4. **Which release ships the first member**, and which build invocation produces it —
   `rhel-drivers install nvidia` or `--force nvidia` where the compatibility probe cannot run on a
   GPU-less builder (§7 step 2, H1). This is the one build-time detail the reference pipeline must
   pin.
5. **Tag/namespace scheme and manifest ownership** — where the members are published (release
   namespace per image family?), and whether the family manifest and the Tier-1 harness (F5) live
   in the build repo or here. This decides what `bootc.expected_image` documentation points at
   (D18).
6. **Is `expected_image` mandatory for GPU bootc NodeSets** — i.e. is naming the certified artifact
   a support requirement (strict) or advisory (default empty = report only)? Related: is
   `expected_driver_version` mandatory? `expected_kernel` is not optional under D16; the other two
   are policy calls.
7. **Who signs the qualification records** (H5) — per member × SKU, sourced from D18 Tier-2
   reports. Without an owner the family is a naming convention rather than a support statement
   (D17 rule 6).
8. **Default for `bootc.fabricmanager` on HGX/NVSwitch** — `auto` (detect NVSwitch, warn when it
   cannot confirm) or explicit `enabled` in the reference NodeSet (D15). The package is always
   baked, so this only decides how loud a mis-set is.
9. **Is `bootc.require_initramfs_payload: true` the default for vGPU SKUs** (D5)? Presence is the
   only part that is a policy call — the consistency check runs regardless, so a stale
   customized initramfs fails either way.
10. **Should Group G (provenance on mutable hosts) merge into PR 1**, so one policy implementation
    never coexists with the name-based heuristic?
11. **Do the docs say anything about passthrough/DRA?** Those flows are out of scope (§2); the open
    point is only whether H3 gives them one pointer sentence ("the consumer owns binding") or omits
    them. The denominator does not change either way.
12. **Does the support model allow the runtime `vfio-pci` handover on a bootc node** (unbind
    `nvidia` → bind `vfio-pci` for a full PF), and who owns the teardown/FLR sequencing (D14)? If
    it is not allowed, the family still stands, but H3 must document the **boot-time** binding
    fallback as the only supported passthrough route — a docs change, not a role or image-contract
    change.

---

## 10. Outcome

_To be filled after implementation: what shipped, deviations from this plan, links to PRs,
and the resulting support statement (what the role guarantees on bootc)._
