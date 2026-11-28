# Devices behind a pod

How a device that connects through this pod is identified, how to carry it under its own identity, and the key convention
for devices that are not carried. Canon: goatcore
[ADR 1251](https://github.com/USAREUR-AF/goatcore/blob/main/docs/adr/1251-every-source-keeps-its-identity-through-a-pod-carriage-rules-provenance-at-entry-and-pod-local-authority.md)
and [`pod-carriage-and-provenance.md`](https://github.com/USAREUR-AF/goatcore/blob/main/docs/design/pod-carriage-and-provenance.md).

## Carried devices keep their own identity

A device that holds its own goat certificate publishes and reads through the pod under its own slot when a carriage rule
covers it. The rule is written in the goat portal; the pod's goat-pod-api pulls the pod's signed rule generation every
minute, renders it into the pod router's access control and restarts the router. The rule's end date removes the device at
the pod, whether or not the pod can reach the portal. How the pod renders and applies rules, and how to turn carriage off
and on again: [`router-config.md`](router-config.md#carried-sources-goat-pod-api).

| Part | Status |
|---|---|
| Carriage rules in the portal, the signed generation, the pod's rendering and apply (goat-pod-api, pinned in [`host/goat-pod-api.pin`](../host/goat-pod-api.pin)) | Built |
| The core router admits a carried device's writes under its own slot (`zenoh_carriage_core_enabled`, off by default per goatnet) | Built |
| A signed record of where each sample entered goat (device-signed, adapter-attested, pod-vouched), verified by `goat sub --provenance` | Built |
| A pod cut off from goat keeps its last rules; a named local authority changes them on site (pod API, `goat pod`, the Gatepost page), and the portal ratifies or lapses those changes | Built |
| Moving existing devices onto carriage and retiring the `<pod-slot>/routed/` prefix | Designed, not built |

A device that holds its own goat identity and connects to goat directly (for example a billie node) is managed on its own,
and none of this applies to it.

## Devices that are not carried are the pod

Without a carriage rule, the pod router admits local clients with the pod's own certificate (`pod-peer` in
[`host/zenoh-router.json5.tmpl`](../host/zenoh-router.json5.tmpl)), and the goat core router accepts writes from the pod's
connection only under the pod's slot. Such a device has no identity of its own on the fabric:

- It publishes under `<pod-slot>/…`.
- It reads only the pod's slot and the one inbound prefix `INBOUND_NAMESPACE`.
- Shutting off the pod's slot stops every device behind it.

## Do not hand-edit the pod's ACL

Adding another slot to the pod's ACL by hand changes nothing at the core: the core router still accepts only the pod's slot
from the pod's connection and drops the rest without an error. Carry a device with a carriage rule instead, and keep the ACL
as `first-boot.sh` and goat-pod-api render it.

## Key convention for devices that are not carried

Data that the pod forwards for a device that is not carried goes under:

```
<pod-slot>/routed/<source-slot>/<rest of the key>
```

- `<source-slot>` is the device's own slot when it has one, otherwise a stable name the pod's operator assigns.
- **The `<source-slot>` segment is unverified.** Any client of the pod can write any value there. Subscribers must not
  treat it as proof of who published.
- Use it so that every pod names routed data the same way, and so that each device's data can move to its own slot without
  subscribers guessing.

When a device moves onto carriage, a device that holds its own slot moves with a route-only update (no new certificate), a
device without one is enrolled, and the pod's operator retires its `<pod-slot>/routed/` keys.
