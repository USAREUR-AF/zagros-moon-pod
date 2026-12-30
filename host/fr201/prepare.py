"""Build the FR201 early boot image in a private mount namespace. Never reboot."""

import argparse
import fcntl
import ipaddress
import os
import pwd
import shutil
import subprocess
import tempfile
from pathlib import Path

import tryboot
from check import (
    BOOT,
    MAPPER,
    check_host,
    digest,
    read,
    require,
    require_emmc,
    root_entry,
    run,
    verify_conversion,
)
from goat_pi import BOOT_FILES, conversion, pinned, preparation

WORK = Path("/root/fr201-recovery")
TOOLS = Path("/etc/initramfs-tools")
SSH = Path("/etc/dropbear/initramfs")
HOST_KEY = "dropbear_ed25519_host_key"
OPTIONS = 'DROPBEAR_OPTIONS="-j -k -p 22 -s"'
KERNEL = os.uname().release
TARGETS = (
    TOOLS / "initramfs.conf",
    TOOLS / "modules",
    TOOLS / "hooks/luks_hooks",
    SSH / "authorized_keys",
    SSH / "dropbear.conf",
    Path("/etc/crypttab"),
    Path("/boot/initrd.img-" + KERNEL),
    BOOT / "initrd.img",
    Path("/etc/fstab"),
    BOOT / "cmdline.txt",
)


def copy_path(base, path):
    return base / path.relative_to("/")


def network(cidr, gateway):
    client = ipaddress.IPv4Interface(cidr)
    gw = ipaddress.IPv4Address(gateway)
    edges = {client.network.network_address, client.network.broadcast_address}
    require(
        client.ip.is_private
        and not (
            client.ip.is_loopback
            or client.ip.is_link_local
            or client.ip.is_unspecified
            or client.ip.is_reserved
            or client.ip.is_multicast
        )
        and gw in client.network
        and client.ip != gw
        and {gw, client.ip}.isdisjoint(edges),
        "Invalid early boot network",
    )
    return {"CIP": str(client.ip), "MASK": str(client.netmask), "GW": str(gw)}


def operator_key(path):
    key = read(path)
    require(
        len(key.splitlines()) == 1 and key.startswith("ssh-ed25519 "),
        "Supply one Ed25519 public key for the recovery workstation",
    )
    run("ssh-keygen", "-lf", path)
    home = Path(pwd.getpwnam("goatnet").pw_dir)
    require(home.is_absolute() and home != Path("/"), "Invalid GOAT account home")
    allowed = read(home / ".ssh/authorized_keys").splitlines()
    require(
        any(k.split()[:2] == key.split()[:2] for k in allowed),
        "Recovery key is not an approved operator key",
    )
    return " ".join(key.split()[:2])


def check_archive(tree, key, ip, hardware):
    def executable(path):
        # /run can be mounted noexec. Check what will execute in the initramfs.
        return (
            path.is_file()
            and path.resolve(strict=True).is_relative_to(tree.resolve(strict=True))
            and path.stat().st_mode & 0o100
        )

    # Ubuntu uses a randomized root home inside the initramfs.
    contents = list(tree.rglob("*"))
    for name in (
        "dropbear",
        "cryptsetup",
        "cryptroot-unlock",
        "e2fsck",
        "resize2fs",
        "dumpe2fs",
        "sha256sum",
        "ipconfig",
        "busybox",
    ):
        require(
            any(
                f.name == name and f.parent.name in ("bin", "sbin") and executable(f)
                for f in contents
            ),
            f"{name} missing from early boot",
        )
    for module in ("dm-crypt", "dm-mod", "xts"):
        require(
            any(
                f.name.split(".")[0] == module and ".ko" in f.name and KERNEL in f.parts
                for f in contents
            ),
            f"Missing {module}",
        )
    keys = [p for p in contents if p.name == "authorized_keys"]
    require(len(keys) == 1 and read(keys[0]) == key, "Unexpected recovery keys")
    root = keys[0].parents[2]
    host = root / "etc/dropbear"
    require(
        digest(host / HOST_KEY) == digest(SSH / HOST_KEY), "Wrong Dropbear identity"
    )
    require(read(host / "dropbear.conf") == OPTIONS, "Unexpected Dropbear settings")
    addresses = [
        row.strip()
        for row in read(root / "conf/initramfs.conf").splitlines()
        if row.strip().startswith("IP=")
    ]
    require(addresses == [ip], "Wrong or ambiguous boot address")
    tab = [
        s.split()
        for s in read(root / "cryptroot/crypttab").splitlines()
        if s.split() and not s.lstrip().startswith("#")
    ]
    require(
        len(tab) == 1
        and len(tab[0]) == 4
        and tab[0][:3] == ["rootfs", hardware.root, "none"]
        and "luks" in tab[0][3].split(",")
        and "keyscript=" not in tab[0][3],
        "Missing or ambiguous eMMC crypttab",
    )
    for script in ("init-premount/dropbear", "local-top/cryptroot"):
        require(executable(root / "scripts" / script), f"Missing hook {script}")


def inspect_image(image, key, net, hardware):
    ip = "IP={CIP}::{GW}:{MASK}::{nic}:off".format(nic=hardware.nic, **net)
    with tempfile.TemporaryDirectory(dir="/run") as tmp:
        run("unmkinitramfs", image, tmp)
        check_archive(Path(tmp), key, ip, hardware)


def fresh_host():
    hardware, root = check_host()
    require(root == hardware.root, "Already encrypted. Do not prepare again.")
    cmdline = read(BOOT / "cmdline.txt")
    root_entry(cmdline, read("/etc/fstab"), "LABEL=writable")
    require(
        not any(
            x.startswith(("ip=", "cryptdevice=", "cryptopts=", "panic=", "break="))
            for x in cmdline.split()
        ),
        "Existing early boot configuration",
    )
    require(
        not any(
            s.strip() and not s.lstrip().startswith("#")
            for s in read("/etc/crypttab").splitlines()
        ),
        "Existing crypttab",
    )
    require(not (TOOLS / "hooks/luks_hooks").exists(), "Existing encryption hook")
    require(
        not (SSH / "authorized_keys").exists(), "Existing recovery key configuration"
    )
    require((SSH / HOST_KEY).is_file(), "Install dropbear-initramfs first")
    require(
        not any(p.is_symlink() for p in TARGETS), "Unexpected symlink in boot inputs"
    )
    require(
        all(p.resolve(strict=True) == p for p in (TOOLS, TOOLS / "hooks", SSH, BOOT)),
        "Unexpected symlink in boot directories",
    )
    return hardware


def check_originals():
    for path in TARGETS:
        saved = copy_path(WORK / "saved", path)
        require(
            (not path.exists() and not saved.exists())
            or (path.is_file() and saved.is_file() and digest(path) == digest(saved)),
            f"Host changed since staging: {path}",
        )


def geometry(hardware, filesystem):
    require_emmc(hardware.disk)
    block = Path("/sys/class/block") / Path(hardware.root).name
    return (
        read(block.parent / hardware.disk / "device/cid"),
        read(block / "start"),
        read(block / "size"),
        run("blkid", "-s", "UUID", "-o", "value", filesystem),
    )


def build(net, key):
    first, second, helper = pinned(BOOT)
    hardware = fresh_host()
    require(
        not WORK.exists(),
        "Existing recovery directory. Inspect it before another build.",
    )
    # Keep hooks, settings, and early boot host keys under a root-only directory.
    WORK.mkdir(mode=0o700)
    stage, saved = WORK / "stage", WORK / "saved"
    for path in TARGETS:
        if path.exists():
            dest = copy_path(saved, path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dest)
    device = geometry(hardware, hardware.root)
    # Only the child sees the staged configuration. The parent compares the
    # original files after the child's private mounts have disappeared.
    child = os.fork()
    if child == 0:
        make_image(stage, net, key, first, second, hardware)
        os._exit(0)
    _, status = os.waitpid(child, 0)
    check_originals()
    require(status == 0, "Image build failed. Inspect the recovery directory.")
    require(geometry(hardware, hardware.root) == device, "eMMC changed during build")
    hashes = {
        name: digest(
            copy_path(stage, BOOT / name) if BOOT / name in TARGETS else BOOT / name
        )
        for name in BOOT_FILES
    }
    script = conversion(helper, hardware, *device, hashes)
    (WORK / "convert.sh").write_text(script)
    run("sh", "-n", WORK / "convert.sh")
    (WORK / "ready").write_text(manifest(hardware, hardware.root))
    print(
        "Staged. The current boot files are unchanged. Verify the backup and early SSH pin."
    )


def make_image(stage, net, key, first, second, hardware):
    out = stage / "boot/firmware"
    out.mkdir(parents=True)
    shutil.copy2(BOOT / "cmdline.txt", out)
    shutil.copy2("/etc/fstab", out)
    # A private copy is essential. sed -i cannot replace a bind-mounted file.
    os.unshare(os.CLONE_NEWNS)
    run("mount", "--make-rprivate", "/")
    for directory in (TOOLS, SSH):
        target = copy_path(stage, directory)
        shutil.copytree(directory, target, symlinks=True)
        run("mount", "--bind", target, directory)
    crypttab = stage / "etc/crypttab"
    shutil.copy2("/etc/crypttab", crypttab)
    env = dict(
        PATH="/usr/sbin:/usr/bin:/sbin:/bin",
        LC_ALL="C",
        **net,
        PUBKEY=key,
        NIC=hardware.nic,
        NICDRV="bcmgenet",
        FR201_STAGE=str(out),
    )
    for script in preparation(first, second, hardware):
        script = script.replace("/etc/crypttab", str(crypttab))
        subprocess.run(
            ["/bin/bash", "-eu"], input=script, env=env, text=True, check=True
        )
    run("mount", "--bind", crypttab, "/etc/crypttab")
    root_entry(read(out / "cmdline.txt"), read(out / "fstab"), MAPPER)
    (out / "fstab").rename(stage / "etc/fstab")
    image = out / "initrd.img"
    subprocess.run(["mkinitramfs", "-o", image, KERNEL], check=True)
    inspect_image(image, key, net, hardware)
    shutil.copy2(image, copy_path(stage, Path("/boot/initrd.img-" + KERNEL)))


def manifest(hardware, filesystem):
    # Refuse to install a recovery key that was revoked after staging.
    operator_key(copy_path(WORK / "stage", SSH / "authorized_keys"))
    lines = [
        KERNEL,
        hardware.disk,
        hardware.nic,
        *geometry(hardware, filesystem),
        digest(SSH / HOST_KEY),
        digest(WORK / "convert.sh"),
    ]
    for path in TARGETS:
        for folder in ("stage", "saved"):
            f = copy_path(WORK / folder, path)
            lines.append(digest(f) if f.is_file() else "-")
    return "\n".join(lines)


def install(source, target):
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as handle:
        temp = Path(handle.name)
    try:
        shutil.copyfile(source, temp)
        if target.parent != BOOT:
            temp.chmod(source.stat().st_mode & 0o777)
        require(digest(source) == digest(temp), f"Failed copy for {target}")
        with temp.open("rb") as stream:
            os.fsync(stream.fileno())
        temp.replace(target)
        sync_directory(target.parent)
    finally:
        temp.unlink(missing_ok=True)


def sync_directory(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def checked_stage():
    hardware = fresh_host()
    require(
        read(WORK / "ready") == manifest(hardware, hardware.root),
        "Staging files changed",
    )
    check_originals()
    return hardware


def activate():
    checked_stage()
    require(
        input("Restore, recovery SSH and return to Ubuntu verified? Type FR201-BOOT: ")
        == "FR201-BOOT",
        "Cancelled",
    )
    hardware = checked_stage()
    tryboot.verify(BOOT, WORK, hardware, after_restart=True)
    publish()
    print(
        "Normal unlock installed. Obtain authorization for the one-time maintenance boot."
    )


def publish():
    updated = []
    try:
        for p in TARGETS:
            source = copy_path(WORK / "stage", p)
            updated.append(p)
            install(source, p)
            require(digest(p) == digest(source), f"Read-back failed for {p}")
        os.sync()
    except BaseException as original:
        failures = []
        for p in reversed(updated):
            old = copy_path(WORK / "saved", p)
            try:
                if old.exists():
                    install(old, p)
                    require(digest(p) == digest(old), "Restoration read-back failed")
                else:
                    p.unlink(missing_ok=True)
                    sync_directory(p.parent)
                    require(not p.exists(), "Unexpected file after rollback")
            except (OSError, ValueError) as error:
                failures.append(f"{p}: {error}")
        if failures:
            raise OSError(
                f"Activation failed ({original}). Rollback errors: {', '.join(failures)}"
            ) from original
        check_originals()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    stage = commands.add_parser("stage")
    stage.add_argument("address", help="Reserved LAN 1 IPv4 address with prefix")
    stage.add_argument("gateway")
    stage.add_argument("public_key", type=Path)
    commands.add_parser("trial")
    commands.add_parser("activate")
    commands.add_parser("retire-trial")
    args = parser.parse_args()
    require(os.geteuid() == 0, "Run as root")
    os.umask(0o077)
    with open("/run/fr201-prepare.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.action == "stage":
            build(network(args.address, args.gateway), operator_key(args.public_key))
        elif args.action == "trial":
            hardware = checked_stage()
            tryboot.write(BOOT, WORK, hardware, sync_directory)
            checked_stage()
            print(
                "Trial installed. Normal boot unchanged. Obtain restart authorization."
            )
        elif args.action == "activate":
            activate()
        else:
            hardware, root = check_host()
            require(root == MAPPER, "Verify encrypted root first")
            verify_conversion(hardware)
            # The original ext4 UUID now lives inside the verified LUKS mapping.
            require(
                read(WORK / "ready") == manifest(hardware, MAPPER),
                "Staging files changed",
            )
            tryboot.retire(BOOT, WORK, hardware, sync_directory)
            print("Removed verified trial inputs.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(
            f"Do not reboot. FR201 preparation stopped: {error}"
        ) from error
