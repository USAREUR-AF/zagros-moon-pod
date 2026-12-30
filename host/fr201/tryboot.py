"""Use the CM4 one-shot boot path without changing the normal unlock policy."""

import os
import shutil
from pathlib import Path

from check import MAPPER, digest, read, require, root_entry

FLAG = Path("/proc/device-tree/chosen/bootloader/tryboot")
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
NAMES = ("fr201-test.img", "fr201-test.txt", "tryboot.txt")


def firmware_inputs(boot, stage, hardware):
    require(FLAG.read_bytes() == bytes(4), "Expected normal firmware boot")
    for name in ("autoboot.txt", "boot.img", "tryboot.img", "pieeprom.upd"):
        require(not (boot / name).exists(), f"Unexpected firmware input {name}")
    config = (boot / "config.txt").read_bytes()
    for old, new in (
        (b"cmdline=cmdline.txt", b"cmdline=fr201-test.txt"),
        (
            b"initramfs initrd.img followkernel",
            b"initramfs fr201-test.img followkernel",
        ),
    ):
        require(config.count(old) == 1, "Unexpected firmware directives")
        config = config.replace(old, new)
    firmware = stage / "boot/firmware"
    cmd = read(firmware / "cmdline.txt")
    root_entry(cmd, read(stage / "etc/fstab"), MAPPER)
    require(
        [t for t in cmd.split() if t.startswith(("cryptopts=", "cryptdevice="))]
        == [f"cryptdevice={hardware.root}:rootfs"],
        "Unexpected normal unlock settings",
    )
    # Ubuntu otherwise asks for an unlock before the plaintext disk has a header.
    return firmware / "initrd.img", (cmd + " cryptopts=\n").encode(), config


def check_file(path, source):
    require(path.is_file() and not path.is_symlink(), f"Missing trial file {path.name}")
    same = (
        digest(path) == digest(source)
        if isinstance(source, Path)
        else path.read_bytes() == source
    )
    require(same, f"Trial file changed: {path.name}")


def verify(boot, work, hardware, *, after_restart=False):
    sources = firmware_inputs(boot, work / "stage", hardware)
    for name, src in zip(NAMES, sources, strict=True):
        check_file(boot / name, src)
    if after_restart:
        require(
            read(work / "trial-boot-id") != read(BOOT_ID),
            "Test the return to Ubuntu first",
        )


def write(boot, work, hardware, sync_directory):
    sources = firmware_inputs(boot, work / "stage", hardware)
    require(not any((boot / n).exists() for n in NAMES), "Existing trial files")
    need = sources[0].stat().st_size
    require(
        shutil.disk_usage(boot).free > 2 * need + 16 * 1024**2, "Low firmware space"
    )
    with (work / "trial-boot-id").open("x") as record:
        record.write(read(BOOT_ID) + "\n")
        record.flush()
        os.fsync(record.fileno())
    sync_directory(work)
    for name, src in zip(NAMES, sources, strict=True):
        path = boot / name
        with path.open("xb") as dst:
            if isinstance(src, Path):
                with src.open("rb") as image:
                    shutil.copyfileobj(image, dst)
            else:
                dst.write(src)
            dst.flush()
            os.fsync(dst.fileno())
        sync_directory(boot)
        check_file(path, src)
    verify(boot, work, hardware)


def retire(boot, work, hardware, sync_directory):
    verify(boot, work, hardware, after_restart=True)
    for name in reversed(NAMES):
        (boot / name).unlink()
        sync_directory(boot)
