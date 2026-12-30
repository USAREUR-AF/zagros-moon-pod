"""Offline checks for the FR201 host steps. No device or privileges required."""

import copy
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "host/fr201"))
import check
import goat_pi
import prepare
import tryboot

PI = os.environ.get("FR201_PI_DIR")
HOST = check.Hardware("mmcblk0", "eth0")
OTHER = check.Hardware("mmcblk2", "eth1")
DISKS = [
    {
        "name": "mmcblk0",
        "type": "disk",
        "children": [
            {"name": "mmcblk0p1", "fstype": "vfat", "mountpoints": ["/boot/firmware"]},
            {"name": "mmcblk0p2", "fstype": "ext4", "mountpoints": ["/"]},
        ],
    },
    {
        "name": "sda",
        "type": "disk",
        "mountpoints": [None],
        "children": [
            {"name": "sda1", "mountpoints": [None]},
        ],
    },
]


class HostTests(unittest.TestCase):
    def test_emmc_variants(self):
        # Neither the presence nor the enumeration of a SATA disk selects root.
        for board in (HOST, OTHER):
            devices = copy.deepcopy(DISKS)
            drive = devices[0]
            drive["name"] = board.disk
            for n, partition in enumerate(drive["children"], 1):
                partition["name"] = board.disk + "p" + str(n)
            for layout in ([drive], devices, devices[::-1]):
                self.assertEqual(check.validate_disks(layout, board.root), board.disk)
            with self.assertRaises(ValueError):
                check.validate_disks(
                    [*devices, dict(drive, name="mmcblk9")], board.root
                )
            with self.assertRaises(ValueError):
                check.validate_disks(devices, "/dev/mmcblk9p2")
        for media, flag in (("MMC", "0"), ("SD", "0"), ("MMC", "1")):
            with patch.object(check, "read", side_effect=[media, flag]):
                if (media, flag) == ("MMC", "0"):
                    check.require_emmc(OTHER.disk)
                else:
                    with self.assertRaises(ValueError):
                        check.require_emmc(OTHER.disk)

    def test_target_names(self):
        for name in (
            "sda",
            "nvme0n1",
            "mmcblk1p1",
            "mmcblk1/../x",
            "mmcblk2\n",
            "mmcblk1;id",
            "mmcblk$(id)",
            "mmcblk-1",
        ):
            with self.assertRaises(ValueError):
                check.Hardware(name, OTHER.nic)
        for name in ("-eth1", "eth1\n", "eth 1", "eth1:off", 'eth"2', "eth$(id)"):
            with self.assertRaises(ValueError):
                check.Hardware(OTHER.disk, name)

    def test_lan_driver_and_link(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            net = base / "net"
            for nic, driver in (("eth0", "other"), (OTHER.nic, "bcmgenet")):
                link = net / nic / "device"
                link.mkdir(parents=True)
                (base / driver).mkdir()
                (link / "driver").symlink_to(base / driver)
                (net / nic / "carrier").write_text("1")
            self.assertEqual(check.lan1(net), OTHER.nic)
            (net / OTHER.nic / "carrier").write_text("0")
            with self.assertRaisesRegex(ValueError, "Connect LAN"):
                check.lan1(net)
            (net / "eth0/device/driver").unlink()
            (net / "eth0/device/driver").symlink_to(base / "bcmgenet")
            with self.assertRaisesRegex(ValueError, "Expected one"):
                check.lan1(net)

    def test_network_in_image(self):
        for unit, address, gateway, mask in (
            (HOST, "192.0.2.17/24", "192.0.2.1", "255.255.255.0"),
            (OTHER, "198.51.100.34/27", "198.51.100.33", "255.255.255.224"),
        ):
            net = prepare.network(address, gateway)
            with (
                patch.object(prepare, "run"),
                patch.object(prepare, "check_archive") as archive,
                patch.object(prepare.tempfile, "TemporaryDirectory") as tmp,
            ):
                tmp.return_value.__enter__.return_value = "/unused"
                prepare.inspect_image("fixture", "operator", net, unit)
                expected = (
                    f"IP={address.split('/')[0]}::{gateway}:{mask}::{unit.nic}:off"
                )
                self.assertEqual(archive.call_args.args[2:], (expected, unit))

    def test_state_space(self):
        menu = (Path(__file__).resolve().parents[1] / "moon_pod_setup.sh").read_text()
        gib = 1024**3
        size = check.state_capacity(menu, 64 * gib)
        minimum = size * gib + 16 * 1024**2
        self.assertEqual(check.state_capacity(menu, minimum + 1), size)
        for free in (0, minimum - 1, minimum):
            with self.assertRaisesRegex(ValueError, "Insufficient space"):
                check.state_capacity(menu, free)
        self.assertEqual(check.state_capacity('LUKS_SIZE="7G"', 8 * gib), 7)
        for bad in ("", 'LUKS_SIZE="0G"', 'LUKS_SIZE="$(false)"', menu + "\n" + menu):
            with self.assertRaisesRegex(ValueError, "LUKS_SIZE"):
                check.state_capacity(bad, 64 * gib)

    def test_per_unit_conversion(self):
        hashes = dict.fromkeys(goat_pi.BOOT_FILES, "a" * 64)
        rendered = []
        for i, board in enumerate((HOST, OTHER), 1):
            cid = str(i) * 32
            start, size = str(2048 * i), str(2 ** (25 + i))
            fs_id = f"00000000-0000-0000-0000-{i:012d}"
            script = goat_pi.conversion(
                "    cryptsetup reencrypt --new --test\nelse\n",
                board,
                cid,
                start,
                size,
                fs_id,
                hashes,
            )
            for expected in (
                board.root,
                f"/dev/{board.disk}p1",
                cid,
                fs_id,
                start,
                size,
                f"ENCRYPT-{board.disk}p2",
                f"RESUME-{board.disk}p2",
                f"FINISH-{board.disk}p2",
            ):
                self.assertIn(expected, script)
            self.assertNotIn("@DISK@", script)
            self.assertIn(f"/sys/class/net/{board.nic}", script)
            subprocess.run(["sh", "-n"], input=script, text=True, check=True)
            rendered.append(script)
        for index, board in enumerate((HOST, OTHER)):
            self.assertNotIn(board.disk, rendered[1 - index])

    def test_trial_interface(self):
        helper = "    cryptsetup reencrypt --new --test\nelse\n"
        script = goat_pi.conversion(
            helper,
            OTHER,
            "1" * 32,
            "2048",
            "262144",
            "b" * 36,
            dict.fromkeys(goat_pi.BOOT_FILES, "a" * 64),
        )
        guard = script[script.index("stop()") : script.index("check_activation()")]
        guard = guard.replace("/sys/class/net/", "./")
        guard = 'busybox() { "$@"; }\n' + guard + "\ncheck_lan\n"
        with tempfile.TemporaryDirectory() as tmp:
            nic = Path(tmp) / OTHER.nic
            (nic / "device").mkdir(parents=True)
            link = nic / "device/driver"
            for driver, carrier, status in (
                ("bcmgenet", "1", 0),
                ("bcmgenet", "0", 1),
                ("other", "1", 1),
            ):
                link.symlink_to("../../drivers/" + driver)
                (nic / "carrier").write_text(carrier)
                result = subprocess.run(
                    ["sh"],
                    check=False,
                    input=guard,
                    cwd=tmp,
                    text=True,
                    capture_output=True,
                )
                self.assertEqual(result.returncode, status)
                link.unlink()
        self.assertIn(
            "check_lan", script.split("  encrypt)")[1].split("    resize2fs -M")[0]
        )

    def test_binding_changes_after_staging(self):
        with (
            patch.object(prepare, "operator_key"),
            patch.object(
                prepare, "geometry", return_value=("cid", "start", "size", "uuid")
            ),
            patch.object(prepare, "digest", return_value="hash"),
            patch.object(prepare, "TARGETS", ()),
        ):
            saved = prepare.manifest(HOST, HOST.root)
            for board in (
                check.Hardware(HOST.disk, OTHER.nic),
                check.Hardware(OTHER.disk, HOST.nic),
            ):
                with (
                    patch.object(prepare, "fresh_host", return_value=board),
                    patch.object(prepare, "read", return_value=saved),
                    self.assertRaisesRegex(ValueError, "Staging files changed"),
                ):
                    prepare.checked_stage()

    def test_only_emmc(self):
        check.validate_disks(DISKS, HOST.root)
        for root in ("/dev/sda2", "/dev/nvme0n1p2", check.MAPPER):
            with self.assertRaises(ValueError):
                check.validate_disks(DISKS, root)
        for target in ("wrong-boot", "extra-partition", "ssd-mounted", "busy"):
            devices = copy.deepcopy(DISKS)
            boot, root = devices[0]["children"]
            if target == "wrong-boot":
                boot["mountpoints"] = ["/boot"]
            elif target == "extra-partition":
                devices[0]["children"].append({"name": "mmcblk0p3"})
            elif target == "ssd-mounted":
                devices[1]["children"][0]["mountpoints"] = ["/mnt"]
            else:
                root["children"] = [{"name": "unexpected"}]
            with self.subTest(target=target), self.assertRaises(ValueError):
                check.validate_disks(devices, HOST.root)

    def test_encrypted_root(self):
        devices = copy.deepcopy(DISKS)
        root = devices[0]["children"][1]
        child = {
            "name": "rootfs",
            "type": "crypt",
            "fstype": "ext4",
            "mountpoints": ["/"],
        }
        root.update(fstype="crypto_LUKS", mountpoints=[None], children=[child])
        check.validate_disks(devices, check.MAPPER)
        child["name"] = "goat-moon"
        with self.assertRaises(ValueError):
            check.validate_disks(devices, check.MAPPER)

    def test_expected_luks_id(self):
        with (
            patch.object(check, "read", return_value="LUKS_ID=one"),
            patch.object(check, "run", return_value="two"),
            self.assertRaisesRegex(ValueError, "differs"),
        ):
            check.verify_conversion(HOST)

    def test_no_ambiguous_boot(self):
        cmd = "root=LABEL=writable rootwait"
        row = "LABEL=writable\t/ ext4 defaults 0 1\n"
        check.root_entry(cmd, row, "LABEL=writable")
        for extra, rows in ((" root=/dev/sda", row), ("\nip=dhcp", row), ("", row * 2)):
            with self.assertRaises(ValueError):
                check.root_entry(cmd + extra, rows, "LABEL=writable")

    def test_address_pair(self):
        self.assertEqual(
            prepare.network("192.0.2.3/24", "192.0.2.1")["MASK"], "255.255.255.0"
        )
        for addr in (
            "192.0.2.1/24",
            "192.0.2.255/24",
            "192.0.2.0/24",
            "198.51.100.2/24",
            "::1",
        ):
            with self.assertRaises(ValueError):
                prepare.network(addr, "192.0.2.1")

    @patch.object(
        prepare.pwd, "getpwnam", return_value=SimpleNamespace(pw_dir="/srv/operator")
    )
    def test_only_one_known_key(self, account):
        with patch.object(prepare, "run"), patch.object(prepare, "read") as read:
            read.side_effect = ["ssh-ed25519 A label", "ssh-ed25519 A different-label"]
            self.assertEqual(prepare.operator_key("key"), "ssh-ed25519 A")
            account.assert_called_once_with("goatnet")
            read.assert_called_with(Path("/srv/operator/.ssh/authorized_keys"))
            for key in ("ssh-ed25519 B", "ssh-ed25519 A\nssh-ed25519 B", "ssh-rsa A"):
                read.side_effect = [key, "ssh-ed25519 A"]
                with self.assertRaises(ValueError):
                    prepare.operator_key("key")

    def test_refuse_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / next(iter(goat_pi.PINS))).write_text("different")
            with self.assertRaisesRegex(ValueError, "GOAT version"):
                goat_pi.pinned(Path(tmp))

    def test_revoked_after_staging(self):
        with (
            patch.object(
                prepare.pwd,
                "getpwnam",
                return_value=SimpleNamespace(pw_dir="/srv/operator"),
            ),
            patch.object(prepare, "run"),
            patch.object(
                prepare, "read", side_effect=["ssh-ed25519 A", "ssh-ed25519 B"]
            ),
            self.assertRaisesRegex(ValueError, "approved operator"),
        ):
            prepare.manifest(HOST, HOST.root)

    def test_recovery_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def put(relative, data=""):
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(data)
                path.chmod(0o700)
                return path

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
                put("usr/bin/" + name)
            for module in ("dm-crypt", "dm-mod", "xts"):
                put(f"lib/modules/{prepare.KERNEL}/{module}.ko")
            for hook in ("init-premount/dropbear", "local-top/cryptroot"):
                put("scripts/" + hook)
            put("home/.ssh/authorized_keys", "operator")
            put("etc/dropbear/dropbear.conf", prepare.OPTIONS)
            put("etc/dropbear/" + prepare.HOST_KEY, "early")
            put("source/" + prepare.HOST_KEY, "early")
            put("conf/initramfs.conf", "IP=static")
            put("cryptroot/crypttab", f"rootfs {HOST.root} none luks,discard,initramfs")
            with patch.object(prepare, "SSH", root / "source"):
                with patch.object(prepare.os, "access", return_value=False):
                    prepare.check_archive(root, "operator", "IP=static", HOST)
                for path in ("usr/bin/dropbear", "scripts/local-top/cryptroot"):
                    (root / path).chmod(0o600)
                    with self.subTest(path=path), self.assertRaises(ValueError):
                        prepare.check_archive(root, "operator", "IP=static", HOST)
                    (root / path).chmod(0o700)
                for path, data in (
                    ("home/.ssh/authorized_keys", "other"),
                    ("source/" + prepare.HOST_KEY, "other"),
                    ("conf/initramfs.conf", "IP=static\nIP=dhcp"),
                    ("cryptroot/crypttab", "rootfs /dev/sda2 none luks"),
                    (
                        "cryptroot/crypttab",
                        f"rootfs {HOST.root} none luks,keyscript=other",
                    ),
                ):
                    old = (root / path).read_text()
                    put(path, data)
                    with self.subTest(path=path), self.assertRaises(ValueError):
                        prepare.check_archive(root, "operator", "IP=static", HOST)
                    put(path, old)
                (root / f"lib/modules/{prepare.KERNEL}/dm-crypt.ko").unlink()
                with self.assertRaisesRegex(ValueError, "Missing dm-crypt"):
                    prepare.check_archive(root, "operator", "IP=static", HOST)

    def test_one_time_boot(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            work, boot = base / "work", base / "boot"
            stage = work / "stage"
            firmware = stage / "boot/firmware"
            firmware.mkdir(parents=True)
            (stage / "etc").mkdir()
            boot.mkdir()
            (stage / "etc/fstab").write_text(f"{check.MAPPER} / ext4 defaults 0 1\n")
            cmd = f"root={check.MAPPER} cryptdevice={HOST.root}:rootfs\n"
            (firmware / "cmdline.txt").write_text(cmd)
            (firmware / "initrd.img").write_bytes(b"recovery")
            config = b"cmdline=cmdline.txt\ninitramfs initrd.img followkernel\n"
            (boot / "config.txt").write_bytes(config)
            (boot / "cmdline.txt").write_text("root=LABEL=writable\n")
            flag, identity = base / "flag", base / "id"
            flag.write_bytes(bytes(4))
            identity.write_text("before")
            with (
                patch.object(tryboot, "FLAG", flag),
                patch.object(tryboot, "BOOT_ID", identity),
            ):
                (boot / "tryboot.txt").write_text("another trial")
                with self.assertRaisesRegex(ValueError, "Existing trial"):
                    tryboot.write(boot, work, HOST, prepare.sync_directory)
                self.assertEqual((boot / "tryboot.txt").read_text(), "another trial")
                (boot / "tryboot.txt").unlink()
                tryboot.write(boot, work, HOST, prepare.sync_directory)
                self.assertEqual((boot / "config.txt").read_bytes(), config)
                self.assertEqual(
                    (boot / "cmdline.txt").read_text(), "root=LABEL=writable\n"
                )
                self.assertEqual((firmware / "cmdline.txt").read_text(), cmd)
                self.assertEqual(
                    (boot / "fr201-test.txt").read_text(),
                    cmd.rstrip() + " cryptopts=\n",
                )
                with self.assertRaisesRegex(ValueError, "return to Ubuntu"):
                    tryboot.verify(boot, work, HOST, after_restart=True)
                identity.write_text("after")
                trial = boot / "fr201-test.img"
                trial.write_bytes(b"drift")
                with self.assertRaisesRegex(ValueError, "changed"):
                    tryboot.retire(boot, work, HOST, prepare.sync_directory)
                self.assertTrue((boot / "tryboot.txt").exists())
                trial.write_bytes(b"recovery")
                tryboot.retire(boot, work, HOST, prepare.sync_directory)
                self.assertFalse(any((boot / n).exists() for n in tryboot.NAMES))

    def test_converted_manifest(self):
        with (
            patch.object(prepare, "operator_key"),
            patch.object(prepare, "read", return_value="geometry"),
            patch.object(prepare, "require_emmc"),
            patch.object(prepare, "digest", return_value="digest"),
            patch.object(prepare, "TARGETS", ()),
            patch.object(
                prepare, "run", side_effect=["original", "luks", "original"]
            ) as query,
        ):
            original = prepare.manifest(HOST, HOST.root)
            self.assertNotEqual(original, prepare.manifest(HOST, HOST.root))
            self.assertEqual(original, prepare.manifest(HOST, check.MAPPER))
            self.assertEqual(query.call_args.args[-1], check.MAPPER)

    def test_no_conversion_before_activation(self):
        with tempfile.TemporaryDirectory() as temp:
            boot = Path(temp)
            hashes = {}
            for name in goat_pi.BOOT_FILES:
                path = boot / name
                path.write_text(f"activated {name}")
                hashes[name] = check.digest(path)
            helper = "    cryptsetup reencrypt --new --test\nelse\n"
            script = goat_pi.conversion(
                helper, HOST, "a" * 32, "2048", "262144", "b" * 36, hashes
            )
            functions = script[
                script.index("stop()") : script.index("check_activation()")
            ]
            main = script[script.index("trap 'rmdir /run/fr201-conversion' EXIT") :]
            self.assertTrue(main.splitlines()[1:3] == ["idle", "check_activation"])
            guard = functions + '\nverify_boot_files "$1" || stop "inactive"\n'

            def verify():
                return subprocess.run(
                    ["sh", "-s", "--", str(boot)],
                    check=False,
                    input=guard,
                    text=True,
                    capture_output=True,
                )

            self.assertEqual(verify().returncode, 0)
            for name in goat_pi.BOOT_FILES:
                path = boot / name
                old = path.read_bytes()
                path.write_text("plaintext trial")
                self.assertIn("STOP: inactive", verify().stderr)
                path.write_bytes(old)

    def test_token_is_exact(self):
        with (
            patch.object(prepare, "fresh_host"),
            patch.object(prepare, "read", return_value="ok"),
            patch.object(prepare, "manifest", return_value="ok"),
            patch.object(prepare, "check_originals"),
            patch("builtins.input", return_value="yes"),
            patch.object(prepare, "publish") as publish,
            self.assertRaisesRegex(ValueError, "Cancelled"),
        ):
            try:
                prepare.activate()
            finally:
                publish.assert_not_called()

    def test_each_activation_failure_restores_originals(self):
        for index in range(len(prepare.TARGETS)):
            with self.subTest(index=index), tempfile.TemporaryDirectory() as temp:
                base = Path(temp).resolve()
                work = base / "work"
                files = [base / str(i) for i in range(len(prepare.TARGETS))]
                for i, path in enumerate(files):
                    for step in ("saved", "stage"):
                        src = prepare.copy_path(work / step, path)
                        src.parent.mkdir(parents=True, exist_ok=True)
                        if step == "stage":
                            src.write_text("updated")
                        elif i not in (2, 3):
                            src.write_text("original")
                            path.write_text("original")

                def fail_after_rename(
                    source,
                    target,
                    install=prepare.install,
                    fail=files[index],
                    stage=work / "stage",
                ):
                    install(source, target)
                    if target == fail and source.is_relative_to(stage):
                        raise OSError("injected")

                with (
                    patch.object(prepare, "TARGETS", files),
                    patch.object(prepare, "WORK", work),
                    patch.object(prepare, "install", fail_after_rename),
                    patch.object(os, "sync", create=True),
                ):
                    with self.assertRaisesRegex(OSError, "injected"):
                        prepare.publish()
                    prepare.check_originals()
                    files[0].write_text("drift")
                    with self.assertRaisesRegex(ValueError, "Host changed"):
                        prepare.check_originals()

    def test_sync_failures(self):
        for fail_at in range(4):
            with self.subTest(fail_at=fail_at), tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp).resolve()
                files = [work / "initrd.img", work / "cmdline.txt"]
                for path in files:
                    path.write_text("original")
                    for folder in ("stage", "saved"):
                        src = prepare.copy_path(work / folder, path)
                        src.parent.mkdir(parents=True, exist_ok=True)
                        src.write_text("updated" if folder == "stage" else "original")
                outcomes = [None] * fail_at + [OSError("sync failure")] + [None] * 4
                with (
                    patch.object(prepare, "TARGETS", files),
                    patch.object(prepare, "WORK", work),
                    patch.object(os, "fsync", side_effect=outcomes),
                ):
                    with self.assertRaisesRegex(OSError, "sync failure"):
                        prepare.publish()
                    prepare.check_originals()

    def test_continue_after_multiple_rollback_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp).resolve()
            files = [work / name for name in ("config", "hook", "initrd", "cmdline")]
            for path in files:
                path.write_text("old")
                for folder in ("stage", "saved"):
                    f = prepare.copy_path(work / folder, path)
                    f.parent.mkdir(parents=True, exist_ok=True)
                    f.write_text("new" if folder == "stage" else "old")
            real = prepare.install

            def faulty(source, target):
                if source.is_relative_to(work / "saved") and target in files[1:3]:
                    raise OSError("restore failed")
                real(source, target)
                if target == files[-1] and source.is_relative_to(work / "stage"):
                    raise OSError("publish failed")

            with (
                patch.object(prepare, "TARGETS", files),
                patch.object(prepare, "WORK", work),
                patch.object(prepare, "install", faulty),
                self.assertRaisesRegex(
                    OSError, "publish failed.*Rollback errors: .*initrd.*hook"
                ),
            ):
                prepare.publish()
            self.assertEqual(
                [p.read_text() for p in files], ["old", "new", "new", "old"]
            )

    @unittest.skipUnless(PI, "set FR201_PI_DIR to the pinned GOAT Pi sources")
    def test_pinned_steps(self):
        first, second, helper = goat_pi.pinned(Path(PI))
        steps = goat_pi.preparation(first, second, OTHER)
        self.assertIn(f'ROOT_PART="{OTHER.root}"', steps[0])
        self.assertNotIn("mmcblk0", steps[0])
        self.assertNotIn("/dev/nvme", steps[0])
        for step in steps:
            subprocess.run(["bash", "-n"], input=step, text=True, check=True)
            for forbidden in (
                "reboot -f",
                "apt-get ",
                "update-initramfs -u",
                "/etc/fstab",
                "/boot/firmware/cmdline.txt",
                "|| CMDLINE=",
            ):
                self.assertNotIn(forbidden, step)
        args = (
            "1" * 32,
            "8192",
            "262144",
            "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee",
            dict.fromkeys(goat_pi.BOOT_FILES, "a" * 64),
        )
        script = goat_pi.conversion(helper, OTHER, *args)
        subprocess.run(["sh", "-n"], input=script, text=True, check=True)
        for forbidden in (
            "reboot -f",
            "/dev/sd",
            "/dev/nvme",
            ".lek",
            "--key-file",
            "@GOAT",
            "mmcblk0",
            "@DISK@",
        ):
            self.assertNotIn(forbidden, script)
        for required in (
            "--uuid",
            "--reduce-device-size=16M",
            "--pbkdf-force-iterations 600000",
            "cryptsetup reencrypt --resume-only",
            "ENCRYPT-mmcblk2p2",
            "LUKS_ID=",
        ):
            self.assertIn(required, script)
        with self.assertRaises(ValueError):
            goat_pi.conversion(helper, OTHER, "bad", *args[1:])


if __name__ == "__main__":
    unittest.main()
