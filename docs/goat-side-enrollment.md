# Goat-side enrollment (operator runbook)

Enroll the base pod (router and audit sink) as `POD`. Enrollment creates the
bundle that the partner needs for [host setup](partner-run-guide.md).

## Seed the custodian's grant (once)

```
goat machine grant <custodian> --quota N --affiliation <organisation>
```

`--affiliation` is required only on the first seed and stamps every machine this
custodian enrolls. Copy the exact string from the existing fleet (`goat machine ls`
shows it per row in parentheses); a second spelling of the same organisation forks the
registry. That fork is a server-side bug, not doctrine — a fix is up as
a goatcore change (the portal will
refuse a case/whitespace respelling of an organisation already on file, naming the existing
spelling); until it merges, exact-copy is the discipline. Adjusting an existing
quota omits the flag.

## Enroll the pod

Use `POD` for a base pod that joins the goatnet's mesh and uses its identity
services (ADR 1092). Omit `--workloads`. The `KID` class is for a gateway
that translates data for devices that cannot use the fabric directly.

Use the machine handle as `POD_ID`. In this example, an operator enrolls
`pod-01` for `custodian-01`. Replace both handles with your own values.
If you are the custodian, omit `--custodian custodian-01`.
For an exercise, add `--exercise <name>` to select the exercise scope.

```sh
goat machine enroll pod-01 --node-class POD --autonomy supervised --custodian custodian-01
```

Keep the enrollment output secret. Check the `groups` line for the site's
or exercise's `POD` group. Enrollment selects this group automatically.
If the portal issues no setup key, contact the site operator before handover.

## Find the pod by handle

1. Run `goat machine ls`. Operators see all enrolled machines. Custodians see only their own machines.
2. Find the row for the handle, for example `pod-01`. Check that the class is `POD`.
3. After the host joins NetBird, find the same handle in the site's or exercise's `POD` group.

If the row shows `PLATFORM` with `[KID]`, look in the corresponding `KID` group.
Confirm the original enrollment with the custodian. Do not enroll the pod
again or add a group by hand.

## If enrollment fails

Read the server message in the CLI error. If the message names a missing
group, ask the site operator to check the scope and group configuration.

## Handle the mint response as a secret

Protect the entire response, including the slot, portal API key, bundle URL
and single-use mesh setup key. Fetch the bundle tarball. Deliver it to the
pod host out of band.

The site sets the time limit for the setup key. If the key expires before
the host joins, run `goat machine mesh-key <handle>`. For an exercise, include
the original `--exercise <name>` again. A replacement key uses no extra quota.

The complete handover contains:

| Input | Supplied by | Single-use |
|---|---|---|
| `GOATNET` | Goat side, in the welcome package | No |
| `NETBIRD_MANAGEMENT_URL` | Goat side, in the welcome package | No |
| `NETBIRD_SETUP_KEY` | Goat side, in the welcome package | Yes |
| `PARTNER_NAMESPACE` (the slot ID) | Goat side, in the welcome package | No |
| `POD_ID` | Goat side, in the welcome package | No |
| Signed join bundle (tarball or `.cbor`) | Goat side | No |
| CA root (`CA_ROOT_PEM`, or the `.pem` in the bundle tarball) | Goat side | No |
| `EXPECTED_CA_FINGERPRINT` | Goat side, through a different channel from the CA root | No |
| `goat` binary and its `.sha256` file | Goat side | No |
| Host, Docker, encrypted state volume | Partner, prepared in Part 1 | No |

`POD_ID` is the host name NetBird registers for this POD: 1-59 lowercase letters, digits, or
hyphens, starting and ending with a letter or digit.

The partner's `goat` trusts no CA root until they add the goatnet's root, and `first-boot.sh`
cannot verify the bundle without it. The onboarding tarball carries it as
`<prefix>-goat-cli-ca.pem` only when the portal that built it is set up to ship the root;
confirm the tarball has it, or copy it from an enrolled workstation into the package.
Tell the partner which CA-ID signs the bundle and provide that root's fingerprint through a
channel other than the one that carries the root. `moon_pod_setup.sh` requires
`EXPECTED_CA_FINGERPRINT` unless the POD already trusts a CA root and refuses a mismatch.
Deliver the host-architecture `goat` binary with its matching `.sha256` file; Part 1 refuses
an unverified binary.

## Operator authorization

Operator verbs authorize by the per-person op_ key installed as the goat profile's
portal token. `E_NOT_ADMIN` with a valid credential means the presented token's
identity holds no active op_ key; fix the key, not the role.
