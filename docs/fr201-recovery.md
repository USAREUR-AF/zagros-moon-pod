# OnLogic FR201 encrypted boot and LAN 1 recovery

Use this procedure on a new FR201 with a Compute Module 4 and the OnLogic Ubuntu boot files.
Require Ubuntu Server 24.04 ARM64 on eMMC and a working `goatnet` login through LAN 1.
Keep any other drives offline. Disconnect LAN 2 during the recovery test.
Stop if the chassis, storage or network does not meet these requirements.

## Identify the unit

Check the FR201 chassis label. The CM4 model string alone cannot identify the carrier board.
Use a separate workstation directory and SSH aliases for each unit.
Keep its host keys, recovery address and conversion record together.
Never transfer a staged image or a conversion script between units.

The tool checks the mounted eMMC and the LAN 1 driver on each run.
It requires one non-removable MMC disk and one connected `bcmgenet` interface with its kernel name (`ethN`).
The boot partition and the root partition must share that disk.
The tool stops if the device names change after staging.
The vendor file hashes and the GOAT script hashes identify the supported software versions.
Never replace those hashes with values from the target to clear a check.

## Boot requirements

This procedure adapts [GOAT Pi steps 03 and 03b](https://github.com/USAREUR-AF/goatcore/tree/2241e42f293e1b7bf89054b74884f29b566a5d31/ops/rpi-base-image)
to the FR201. Its kernel has the LAN 1 driver built in. Its system disk is eMMC.
The adapter verifies the flashed scripts, stages both steps together and uses the Pi
passphrase settings for one identified partition. It leaves the Pi scripts intact.

**A person must unlock the root filesystem after each restart.** Dropbear provides a
root shell on the isolated wire before the host joins the mesh. Keep that wire under
operator control. Anyone who can replace the unencrypted boot files can change early
boot code. Maintain physical custody and recheck the boot files after maintenance.

## Before editing boot files

1. Confirm a second SSH login from a recovery workstation on LAN 1. Reserve an unused
   private IPv4 address outside the DHCP pool and record its prefix and gateway. Check
   that the workstation can use that subnet without any service on this host.
2. Arrange uninterrupted power and local access for the first recovery test.
   Take a consistent offline backup of the entire eMMC to protected storage.
3. Restore it to separate test media. Verify the partition table, filesystems and boot files.
   Exclude any other drive in the FR201 from the restore path.
4. Read [Ubuntu's in-place encryption manual](https://manpages.ubuntu.com/manpages/noble/man8/cryptsetup-reencrypt.8.html) for the risk of data loss.
   Treat the disk as plaintext until conversion finishes.
5. Run the read-only check below from a reviewed checkout on the host.
   Expect partition 1 at `/boot/firmware` and partition 2 as the initial ext4 root.
   If the root already uses encryption, skip conversion. Verify the existing installation.

```sh
sudo python3 -B host/fr201/check.py
```

Record the eMMC partition and LAN 1 name from the check.
Compare them with `findmnt`, `lsblk` and `ip -br link` on this unit.
The tool reads `LUKS_SIZE` from [the setup menu](../moon_pod_setup.sh).
It checks space for the state image and LUKS2 header before conversion.
Allow additional space for packages, container images and updates.
Stop if that space is unavailable. Do not use another disk or reduce the volume automatically.

Install any missing Ubuntu prerequisites in the maintenance window. Package installation
can rebuild the current initramfs. Inspect the package plan before accepting it.
Resolve any pending kernel restart separately and repeat the host check.

```sh
sudo apt-get install cryptsetup cryptsetup-initramfs dropbear-initramfs busybox-initramfs e2fsprogs
sudo python3 -B host/fr201/check.py
```

## Stage and verify

Use one approved Ed25519 public key already authorized for `goatnet`. Keep its private
key on the recovery workstation. Supply the actual reserved address, gateway and public
key path on the host. Run the following commands from the repository root.

```sh
sudo python3 -B host/fr201/prepare.py stage "$RECOVERY_CIDR" "$GATEWAY" "$PUBLIC_KEY"
sudo dropbearkey -y -f /etc/dropbear/initramfs/dropbear_ed25519_host_key
sudo sha256sum /root/fr201-recovery/convert.sh
```

Staging builds the image in a private mount namespace and compares the originals.
It checks the actual archive for the wired network settings, operator key, Dropbear
identity, crypttab, modules, scripts and tools. Inspect any build warning before proceeding.
If a step fails, keep the current session open. Do not restart or discard the saved files.

On the workstation, use a protected directory outside the checkout.
Replace `<early-alias>` with a unique SSH alias for this unit.
Set `EARLY` to that alias and `HOST` to its Ubuntu address.
Save the verified
Dropbear public key in a separate known-hosts file as `<early-alias> ssh-ed25519 <public-key-data>`.
Check its fingerprint with `ssh-keygen -lf` against the host output above.
Keep the normal Ubuntu pin separate. Copy the conversion record over the existing,
pinned Ubuntu connection. Compare its digest with the host result.

```sh
umask 077
ssh -o StrictHostKeyChecking=yes "goatnet@$HOST" 'sudo -n cat /root/fr201-recovery/convert.sh' > convert.sh
sha256sum convert.sh
```

Keep this exact file for recovery. Save an encrypted off-device copy of the
`/root/fr201-recovery` directory, including `saved/` and `ready`. It contains sensitive
boot material. Keep all copies out of Git and logs.

## Prove early SSH before conversion

Keep LAN 1 attached and USB-C disconnected. Verify the restore, host key and conversion
record first. The installer never restarts the unit. Obtain approval for each restart.
Use a dedicated entry on the workstation with these options and the actual paths and address.

```sshconfig
Host <early-alias>
    HostName <reserved-address>
    HostKeyAlias <early-alias>
    User root
    Port 22
    HostKeyAlgorithms ssh-ed25519
    UserKnownHostsFile <separate-known-hosts-file>
    StrictHostKeyChecking yes
    IdentityFile <approved-private-key-path>
    IdentitiesOnly yes
    ForwardAgent no
```

On the host run `sudo python3 -B host/fr201/prepare.py trial`. This writes separate
firmware inputs and leaves the normal boot files intact. Stop on any existing alternate
boot configuration. Use this procedure only on the standard unsigned CM4 firmware layout.

The [Pi one-time boot](https://www.raspberrypi.com/documentation/computers/raspberry-pi.html#fail-safe-os-updates-tryboot)
selects the alternate files once. Ubuntu can prompt for a passphrase even while the
root filesystem is still plaintext. An [empty cryptopts argument](https://cryptsetup-team.pages.debian.net/cryptsetup/README.initramfs.html)
prevents that prompt on the maintenance boot only. Normal encrypted boots still require
the passphrase.

1. With approval, run `sudo reboot '0 tryboot'` from Ubuntu. A stalled boot can
   require a local reset. The flag clears automatically but does not force a reset.
2. Connect twice with `ssh -t -- "$EARLY"`. Verify the early key each time.
   Check the address and interface name with `ip -4 addr`.
   Require the reserved address on the recorded LAN 1 interface.
3. Replace `<LAN1>` with the recorded name.
   Check `busybox readlink /sys/class/net/<LAN1>/device/driver` for the `bcmgenet` driver.
   Require `/scripts/local-top`, an empty `cryptopts=` in `/proc/cmdline` and an empty `/cryptroot/crypttab`.
4. Check for mounted disks, open mappers and active unlock or maintenance processes.
   Stop if you find any of them or if a check fails.
5. Leave the eMMC in plaintext. Obtain approval for a normal restart.
   Only from the idle, unmounted initramfs, run `busybox sync` and then `busybox reboot -f`.
6. Check the LAN 1 lease again. The address can change on return to Ubuntu.
   Verify the original Ubuntu SSH key. Run `sudo python3 -B host/fr201/check.py`.
   Require the same eMMC partition and LAN 1 name.
7. Stop if the original boot files or identities changed.

## Convert the eMMC

On Ubuntu, run `sudo python3 -B host/fr201/prepare.py activate` only after successful
return. Type `FR201-BOOT` to install the normal encrypted boot files. The tool checks
the staged files and reads back the replacements. An error triggers rollback. A power
interruption can leave a partial update.

Obtain approval to run `sudo reboot '0 tryboot'` again. Repeat the two early SSH checks.
Confirm stable power, the correct unit and operator approval for irreversible conversion.
In a stable workstation session, transfer the saved script to RAM and compare
it byte for byte. Run the conversion only after both commands succeed.

```sh
ssh -- "$EARLY" 'umask 077 && cat > /run/convert.sh' < convert.sh
ssh -- "$EARLY" 'cat /run/convert.sh' > received.sh && cmp convert.sh received.sh
```

Keep power connected. Run `ssh -t -- "$EARLY" 'sh /run/convert.sh encrypt'`.
The script checks the eMMC identity, partition geometry and five normal boot files.

1. Compare the displayed target with the recorded eMMC partition and `ROOT_PART` in the verified script.
   Stop on any difference.
   Type the displayed `ENCRYPT-` confirmation with the partition name only after all three match.
   This starts the filesystem check and shrink.
2. On Ubuntu 24.04, [cryptsetup 2.7.0 creates a temporary header](https://github.com/mbroz/cryptsetup/blob/v2.7.0/src/utils_reencrypt.c#L572-L650)
   before it writes the header to the eMMC. Expect an overwrite warning for `LUKS2-temp-<UUID>.new`.
3. Compare that UUID with `LUKS_ID` in the verified workstation copy of `convert.sh`.
   Stop on any unexpected device, UUID or filename.
   Type uppercase `YES` only after the UUID and target match.
4. Enter the new passphrase only at the hidden cryptsetup prompts.
   Save it in the site's approved recovery store.
   After conversion, enter it again to open the mapping for verification.
   The script checks ext4 and grows it inside LUKS2.
5. Wait for the completion message and a closed mapping. Leave power connected.

### Recovery after an error

#### Before conversion

Power down the FR201. Identify the eMMC again.
Use the verified offline restore procedure.
The files under `saved/` mirror their original paths.
A full restore also removes new files.
Obtain approval for a restart.
After restart, check the original Ubuntu SSH pin and root mount.

#### During conversion

Keep power connected. Reconnect with the early SSH pin.
Check for active processes, holders, mounts and the conversion lock.
A lost SSH session does not prove that the process stopped. Stop on any uncertainty.

An empty lock directory can remain in RAM after a disconnect at the passphrase prompt.
Keep the lock in place until the operator verifies the script and device identity.
Also require confirmation that no open handles or disk activity remain.
Use only the original saved script. Transfer it again if necessary.
Compare it with the verified copy before use.

#### Resume or finish

Use the same verified maintenance environment.
After a power loss, arrange a controlled one-time maintenance boot.
If identity or header checks fail, preserve the device for recovery.
Never start another conversion. Never restore plaintext boot files over a converted disk.

- For a matching LUKS2 UUID with active reencryption, run `ssh -t -- "$EARLY" 'sh /run/convert.sh resume'`.
- For a completed conversion with unfinished filesystem checks, use `finish` in place of `resume`.

Both commands require confirmation.

## Verify the first encrypted boot

After successful conversion and a clean mapper close, obtain approval for a normal restart.
Use the idle initramfs restart procedure above. Do not select `tryboot`.
Reconnect with `ssh -t -- "$EARLY"` and run `cryptroot-unlock` interactively.
Ubuntu can initially retain the recovery address. Check that address and the LAN 1
lease. Use separate SSH host aliases for early boot and Ubuntu, even if they share
an address. Require the original Ubuntu host key before logging in.

```sh
sudo python3 -B host/fr201/check.py
findmnt -no SOURCE,FSTYPE /
findmnt -no SOURCE,FSTYPE /boot/firmware
```

Require `/dev/mapper/rootfs`, ext4, the recorded LUKS2 identity and a clean host check.
Run `sudo python3 -B host/fr201/prepare.py retire-trial` to remove the three verified
alternate files. Stop if they differ from the staged copies.

### Check LAN 1 after unlock

On Ubuntu 24.04, the initramfs can leave a fixed LAN 1 address in Netplan.
This profile can take priority over DHCP and prevent DNS resolution.
Set `LAN1` to the interface name from `check.py` on this unit.
Check the active network file, address and DNS before Part 1.

```sh
networkctl status "${LAN1:?Set the verified LAN 1 interface}"
ip -4 addr show dev "$LAN1"
resolvectl dns "$LAN1"
getent ahostsv4 download.docker.com
```

If Ubuntu already uses DHCP and resolves names, leave LAN 1 unchanged. Otherwise,
check that `/run/netplan/<LAN1>.yaml` contains the reserved recovery address.
Require the active network file to be `/run/systemd/network/10-netplan-<LAN1>.network`.
Find the separate DHCP profile under `/run/systemd/network/`.
Require a unique match for `Driver=bcmgenet` and `DHCP=ipv4`.
Stop if any check fails. Verify the DHCP server and local recovery access before a remote change.

With network change approval, use a verified LAN resolver for this session.
Set `LAN_DNS` to its address. Confirm name resolution before continuing.

```sh
sudo resolvectl dns "${LAN1:?Set the verified LAN 1 interface}" "${LAN_DNS:?Set the verified LAN resolver address}"
getent ahostsv4 download.docker.com
```

For the next normal boot, [mask only the generated network file](https://manpages.ubuntu.com/manpages/noble/man5/systemd.network.5.html#description)
in Ubuntu. Leave the initramfs unchanged. Stop if the destination already exists.

```sh
case "${LAN1:?Set the verified LAN 1 interface}" in
    eth|eth*[!0-9]*) echo "Stop. Check the interface name." >&2; false ;;
    eth[0-9]*)
        file="10-netplan-${LAN1}.network"
        test -f "/run/systemd/network/$file" &&
            test "$(basename "$(readlink -f "/sys/class/net/$LAN1/device/driver")")" = bcmgenet &&
            sudo ln -sT /dev/null "/etc/systemd/network/$file"
        ;;
    *) echo "Stop. Check the interface name." >&2; false ;;
esac
```

Stop if the command fails. Keep the current link up. After the next approved restart, unlock at the fixed
address. Find the new DHCP lease, verify the Ubuntu SSH key and repeat the network
checks. Expect the onboard profile, a DHCP address and working DNS. To roll back,
verify the link you created still points to `/dev/null` and remove only that link
from the local console.

### Verify recovery and pod storage

Compare `df -h /var` with the state size and required free space again.
Stop if the filesystem lacks space for the full allocation.
Continue with [Part 1](pod-host-bringup.md#part-1--any-linux-host).
The setup menu puts `/var/goat-moon.img` and `/root/goat-moon.keyfile` on the encrypted root.
After Part 1, quit the menu. Check the generated mount and its boot order.

```sh
sudo systemctl daemon-reload
mount_unit=$(systemd-escape --path --suffix=mount /var/lib/goat-moon)
findmnt -no SOURCE,FSTYPE --mountpoint /var/lib/goat-moon
systemctl show "$mount_unit" -p FragmentPath -p Requires -p After
systemctl show docker.service -p Requires -p After
```

Expect `/dev/mapper/goat-moon` and ext4. The mount must require the stock
`goat-moon-luks-open.service`. The [`nofail` option](https://manpages.ubuntu.com/manpages/noble/man5/systemd.mount.5.html)
allows Ubuntu to start without the volume. If Docker can start first, apply the
[host guide's mount ordering](pod-host-bringup.md#the-luks-state-volume) before enrollment.
On a dedicated FR201, use this [systemd drop-in](https://manpages.ubuntu.com/manpages/noble/man5/systemd.unit.5.html)
for `docker.service` only if no equivalent dependency exists. It blocks **all** Docker
workloads on this host if the state mount fails.

```ini
[Unit]
RequiresMountsFor=/var/lib/goat-moon
AssertPathIsMountPoint=/var/lib/goat-moon
```

Install the drop-in with `sudo systemctl edit docker.service`. Preserve existing
settings. Reload the units and repeat the checks. Require the mount in both
`Requires` and `After` for Docker. Stop if a dependency is missing.

With approval, restart the FR201 and unlock the root through LAN 1. Before
manually mounting anything, repeat the network and storage checks. Confirm
that the state mount became active before the Docker process started.

```sh
mount_unit=$(systemd-escape --path --suffix=mount /var/lib/goat-moon)
systemctl is-active goat-moon-luks-open.service "$mount_unit" docker.service
systemctl show "$mount_unit" -p ActiveEnterTimestampMonotonic
systemctl show docker.service -p ExecMainStartTimestampMonotonic
```

All three units must be active. Both timestamps must be positive and the
mount timestamp must be earlier. With someone on site and shutdown approval,
repeat the test from power off. Keep the unit out of service if either test
fails. Repeat the recovery test after boot or kernel changes.

Check that the measured audit volume fits the [retention requirement](partner-contract.md)
before joining. Follow the [partner run guide](partner-run-guide.md) for bundle
validation, mesh join and verification. Use the assigned machine handle for
both the hostname and pod ID.

## Offline regression checks

Run `python3 -B tests/test-fr201.py` with Python 3.12. To exercise the pinned scripts,
set `FR201_PI_DIR` to the verified `ops/rpi-base-image` directory from the linked GOAT revision.
Passing these checks does not prove a physical boot or a recovery over LAN 1.
