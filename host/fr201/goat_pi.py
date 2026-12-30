"""Use the three GOAT Pi steps from the flashed image without editing the originals.

Pinned to goatcore 2241e42f293e1b7bf89054b74884f29b566a5d31. Review the
adaptations against that revision before accepting another image.
"""

import hashlib
import re
import uuid as uuidlib
from pathlib import Path

from check import require

PINS = {
    "03-prepare-encryption.sh": "4352b82cf81dc14177750ce50e471904b467e40ef32a710463316c0d351b4666",
    "03b-headless-dropbear-unlock.sh": "46f1cd4a9db0e89ac306e4f52a6f36e0478700fd426de40e01542043f093dfda",
    "helper-scripts/encrypt-rootfs.sh": "b6a52bed23c1728192ec1553991d7075e30f12854948581a557f25a7f802afec",
}


def pinned(boot):
    files = []
    for name, expected in PINS.items():
        data = (boot / name).read_bytes()
        require(
            hashlib.sha256(data).hexdigest() == expected,
            f"GOAT version mismatch: {name}",
        )
        files.append(data.decode())
    return files


def preparation(first, second, hardware):
    # Stage fstab and cmdline. Build once after both steps, then inspect the
    # actual archive before activating the three boot files. Install packages
    # separately so no package trigger can publish a half-built image.
    first = first[: first.index('step "Phase 3: Rebuild initramfs"')]
    first = first.replace(
        "apt-get update -qq\napt-get install -y -qq cryptsetup busybox", ""
    )
    # The pinned Pi step guesses an SD or NVMe device. Use only the verified
    # mounted FR201 root, and stop if it changes before the hook runs.
    start = first.index("ROOT_SOURCE=$(findmnt")
    end = first.index('info "Updating /etc/fstab..."', start)
    first = (
        first[:start]
        + f'ROOT_PART="{hardware.root}"\n'
        + '[ "$(findmnt -nro SOURCE --mountpoint /)" = "$ROOT_PART" ] || exit 1\n'
        + first[end:]
    )
    first = first.replace("/etc/fstab", "$FR201_STAGE/fstab")
    first = first.replace(
        "copy_exec /sbin/fdisk /sbin",
        "copy_exec /sbin/dumpe2fs /sbin\ncopy_exec /usr/bin/sha256sum /usr/bin",
    )
    # Keep upstream root, crypttab, operator key and static IP handling.
    # check_host already verified CONFIG_BCMGENET=y for the firmware kernel.
    second = second[: second.index('ok "initramfs modules ensured:')]
    second = second.replace(
        "apt-get update -qq\nDEBIAN_FRONTEND=noninteractive "
        "apt-get install -y -qq dropbear-initramfs",
        "",
    )
    second = second.replace('for mod in "$NICDRV" dm-crypt;', "for mod in dm-crypt;")
    return [
        s.replace("/boot/firmware/cmdline.txt", "$FR201_STAGE/cmdline.txt").replace(
            '|| CMDLINE="/boot/cmdline.txt"', "|| exit 1"
        )
        for s in (first, second)
    ]


BOOT_FILES = ("config.txt", "usercfg.txt", "vmlinuz", "initrd.img", "cmdline.txt")


def conversion(helper, hardware, cid, start, size, uuid, hashes):
    # Reuse only the pinned passphrase command. The generic helper probes
    # unrelated media for key files, guesses an NVMe target and reboots.
    require(
        re.fullmatch("[a-f0-9]{32}", cid)
        and re.fullmatch("[a-f0-9-]{36}", uuid)
        and start.isdecimal()
        and size.isdecimal(),
        "Invalid eMMC identity",
    )
    command = helper[helper.index("    cryptsetup reencrypt --new") :].split(
        "\nelse\n", 1
    )[0]
    command = command.replace("--new ", '--new --uuid "$LUKS_ID" ')
    require(
        set(hashes) == set(BOOT_FILES)
        and all(re.fullmatch("[a-f0-9]{64}", h) for h in hashes.values()),
        "Invalid boot digests",
    )
    checks = "\n".join(f"{hashes[name]}  {name}" for name in BOOT_FILES)
    template = Path(__file__).with_name("convert.sh.in").read_text()
    return (
        template.replace("@GOAT_REENCRYPT@", command)
        .replace("@BOOT_DIGESTS@", checks)
        .replace("@LUKS@", str(uuidlib.uuid4()))
        .replace("@DISK@", hardware.disk)
        .replace("@NIC@", hardware.nic)
        .replace("@CID@", cid)
        .replace("@START@", start)
        .replace("@SIZE@", size)
        .replace("@UUID@", uuid)
    )
