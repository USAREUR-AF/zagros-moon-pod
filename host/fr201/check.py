"""Read-only checks for the OnLogic FR201 with the GOAT Ubuntu 24.04 image."""

import hashlib
import json
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

BOOT = Path("/boot/firmware")
MAPPER = "/dev/mapper/rootfs"
# The FR200_UBUNTU-64 vendor pair selects vmlinuz, initrd.img and cmdline.txt.
FIRMWARE = {
    "config.txt": "9fc5bf8420a3abb4d0f10f5cb8c49853b66097a2c4a97b7f1b1094534718376a",
    "usercfg.txt": "51edbda316ef29b7ddf16fbba84c1baa2b0a5c03c2f26d409121472d3aa3daa1",
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    return Path(path).read_text().strip()


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def digest(path):
    with open(path, "rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


@dataclass(frozen=True)
class Hardware:
    disk: str
    nic: str

    def __post_init__(self):
        require(re.fullmatch(r"mmcblk[0-9]+", self.disk), "Invalid eMMC name")
        require(re.fullmatch(r"eth[0-9]+", self.nic), "Expected the kernel LAN 1 name")

    @property
    def root(self):
        return f"/dev/{self.disk}p2"


def lan1(directory):
    matches = []
    for nic in directory.iterdir():
        driver = nic / "device/driver"
        if driver.exists() and driver.resolve(strict=True).name == "bcmgenet":
            matches.append(nic)
    require(len(matches) == 1, "Expected one LAN 1 interface with driver bcmgenet")
    nic = matches[0]
    require(read(nic / "carrier") == "1", "Connect LAN 1")
    return nic.name


def validate_disks(disks, root):
    emmc = [
        d
        for d in disks
        if d["type"] == "disk" and re.fullmatch(r"mmcblk[0-9]+", d["name"])
    ]
    require(len(emmc) == 1, "Cannot identify eMMC")
    disk_name = emmc[0]["name"]
    parts = emmc[0].get("children", [])
    require(
        [p["name"] for p in parts] == [disk_name + "p1", disk_name + "p2"],
        "Expected the two Ubuntu partitions on eMMC",
    )
    boot, data = parts
    require(
        boot["fstype"] == "vfat" and boot["mountpoints"] == [str(BOOT)],
        "Unexpected firmware partition",
    )
    if root == f"/dev/{disk_name}p2":
        require(
            data["fstype"] == "ext4"
            and data["mountpoints"] == ["/"]
            and not data.get("children"),
            "Expected the original ext4 root",
        )
    else:
        children = data.get("children", [])
        require(
            root == MAPPER
            and data["fstype"] == "crypto_LUKS"
            and len(children) == 1
            and children[0]["type"] == "crypt"
            and children[0]["name"] == "rootfs"
            and children[0]["fstype"] == "ext4"
            and children[0]["mountpoints"] == ["/"],
            "Wrong encrypted root mapping",
        )
    for disk in disks:
        if disk["name"] == disk_name or disk["type"] != "disk":
            continue
        for node in [disk, *disk.get("children", [])]:
            require(
                not any(node.get("mountpoints", []))
                and (node is disk or not node.get("children")),
                "Another disk is in use. Leave other disks offline",
            )

    return disk_name


def require_emmc(disk):
    block = Path("/sys/class/block") / disk
    require(
        read(block / "device/type") == "MMC" and read(block / "removable") == "0",
        "Expected non-removable eMMC",
    )


def state_capacity(menu, available):
    # Read the stock menu as data. Never execute it or silently shrink pod state.
    lines = [s for s in menu.splitlines() if s.startswith("LUKS_SIZE=")]
    size = (
        re.fullmatch(r'LUKS_SIZE="([1-9][0-9]*)G"\s*(?:#.*)?', lines[0])
        if len(lines) == 1
        else None
    )
    require(size, "Check the setup menu's LUKS_SIZE before staging")
    gib = int(size[1])
    # The pinned Pi conversion reduces usable space by 16 MiB.
    require(
        available > (gib << 30) + (16 << 20),
        f"Insufficient space for the {gib} GiB state image and conversion",
    )
    return gib


def check_space():
    require(os.stat("/").st_dev == os.stat("/var").st_dev, "Expected /var on root")
    usage = os.statvfs("/var")
    menu = Path(__file__).resolve().parents[2] / "moon_pod_setup.sh"
    gib = state_capacity(read(menu), usage.f_bavail * usage.f_frsize)
    print(f"Allow {gib} GiB for state plus space for packages, images and updates.")


def check_host():
    require(os.geteuid() == 0, "Run this check as root to read the installed kernel")
    require(
        os.uname().machine == "aarch64"
        and read("/proc/device-tree/model").startswith(
            "Raspberry Pi Compute Module 4 Rev "
        ),
        "Expected an ARM64 Compute Module 4",
    )
    require(
        'VERSION_ID="24.04"' in read("/etc/os-release").splitlines(),
        "Expected Ubuntu 24.04",
    )
    root = run("findmnt", "-nro", "SOURCE", "--mountpoint", "/")
    disks = json.loads(run("lsblk", "--json", "-o", "NAME,TYPE,FSTYPE,MOUNTPOINTS"))
    disk = validate_disks(disks["blockdevices"], root)
    require_emmc(disk)
    hardware = Hardware(disk, lan1(Path("/sys/class/net")))
    for name, expected in FIRMWARE.items():
        require(digest(BOOT / name) == expected, f"Unexpected OnLogic {name}")
    kernel = os.uname().release
    for target in ("vmlinuz", "initrd.img"):
        require(
            digest(BOOT / target) == digest(f"/boot/{target}-{kernel}"),
            f"Firmware {target} differs from running kernel release {kernel}",
        )
    config = read(f"/boot/config-{kernel}").splitlines()
    for symbol in (
        "BCMGENET",
        "MMC_SDHCI_IPROC",
        "MMC_BLOCK",
        "EXT4_FS",
        "VFAT_FS",
        "NLS_CODEPAGE_437",
        "NLS_ASCII",
        "CRYPTO_AES",
        "CRYPTO_SHA256",
    ):
        require(f"CONFIG_{symbol}=y" in config, f"Missing built-in {symbol}")
    require(not Path("/run/reboot-required").exists(), "Resolve pending reboot first")
    if root == hardware.root:
        check_space()
    return hardware, root


def root_entry(cmdline, fstab, root):
    tokens = cmdline.strip().split()
    roots = [t for t in tokens if t.startswith("root=")]
    rows = [r.split() for r in fstab.splitlines() if not r.lstrip().startswith("#")]
    require(
        roots == [f"root={root}"]
        and [r[0] for r in rows if len(r) >= 2 and r[1] == "/"] == [root],
        "Unexpected or duplicate root in cmdline.txt or fstab",
    )
    require(
        len(cmdline.strip().splitlines()) == 1, "Expected a single boot command line"
    )


def verify_root(hardware):
    root_entry(read(BOOT / "cmdline.txt"), read("/etc/fstab"), MAPPER)
    header = json.loads(
        run("cryptsetup", "luksDump", "--dump-json-metadata", hardware.root)
    )
    segments = list(header["segments"].values())
    require(
        len(segments) == 1
        and segments[0]["type"] == "crypt"
        and segments[0]["encryption"] == "aes-xts-plain64",
        "Check LUKS2 segments",
    )
    require(
        not header["config"].get("requirements", {}).get("mandatory", []),
        "Check for unfinished reencryption",
    )
    slots = header["keyslots"].values()
    require(
        bool(header["keyslots"])
        and all(
            s.get("type") == "luks2"
            and s["key_size"] == 64
            and s["kdf"]["type"] == "pbkdf2"
            and s["kdf"]["hash"] == "sha256"
            and s["kdf"]["iterations"] >= 600000
            for s in slots
        ),
        "Unexpected LUKS2 keyslot",
    )


def verify_conversion(hardware):
    record = read("/root/fr201-recovery/convert.sh").splitlines()
    expected = [s for s in record if s.startswith("LUKS_ID=")]
    require(
        expected == ["LUKS_ID=" + run("cryptsetup", "luksUUID", hardware.root)],
        "Root volume differs from staged eMMC conversion",
    )
    verify_root(hardware)


if __name__ == "__main__":
    try:
        hardware, device = check_host()
        if device == MAPPER:
            verify_conversion(hardware)
        print(
            f"FR201 checks passed. Root {device}, eMMC target {hardware.root}, LAN 1 {hardware.nic}."
        )
        print("Remote unlock still requires an observed boot test.")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as error:
        raise SystemExit(f"FR201 check stopped: {error}") from error
