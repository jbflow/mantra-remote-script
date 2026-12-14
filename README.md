# Mantra Remote Script

This repository contains the Ableton Live control-surface integration. It reads Live state and
executes MIP intents through Ableton's `_Framework` and Live API. The browser frontend connects
directly to this script over the existing WebSocket integration.

## Local pairing and trust model

Each Live launch generates a cryptographically random four-digit code. Live's message bar repeats
the code for 30 seconds. Enter it in the frontend on the same computer. It is one-use, expires
after 30 seconds, and is disabled after five failed attempts.

The browser creates an ECDSA P-256 key pair. The private
key is generated as a non-extractable Web Crypto key and stored in IndexedDB; the host stores only
the device ID and public JWK in `~/.mantra/remembered-devices.json`. Subsequent connections sign a
fresh server nonce and do not send the pairing code.

The pairing code is single-use, so only one new device can be paired during each 30-second code
window. Restarting the control surface generates a new code. Remembered devices reconnect without
that code. The current protocol intentionally permits one active client connection; connecting a
new authenticated device replaces the previous active session.

No application callback can run until pairing or device authentication succeeds. Closing Live
closes active and pending connections, expires the launch code, and discards in-memory
authentication state. Remembered public credentials remain on the host so a later Live launch can
recognize the device; they can be revoked by removing the corresponding entry/file.

By default the transport is `ws://` on localhost. An optional, separate LAN listener uses WSS and
either a locally generated or user-provided certificate; see below. Chrome may ask permission for the hosted HTTPS app to
connect to local software. Remembered-device authentication requires Web Crypto in a secure
context, such as HTTPS or localhost. Origin checks provide defense in depth and are not the
credential. This does not protect against privileged malware or untrusted code already running as
the same operating-system user.

## Optional same-LAN connection

The LAN listener is off until configured. It does not replace the localhost listener. Use a
trusted private network, never forward the port or expose it to the internet, and allow inbound
connections only from the actual local subnet in the host firewall. Subnet filtering is not a
substitute for a firewall or protection against other devices on that network.

### Guided setup on macOS

1. Connect the desktop browser to Live using the usual pairing code. Under **Connect a phone**,
   select **Set up phone**. This detects the default private IPv4 interface and creates the
   certificate, configuration, and QR image locally; it does not install a CA on any device.
2. Transfer `~/.mantra/phone-ca.cer` to the phone using a trusted method. In Finder, choose
   **Go → Go to Folder** and enter `~/.mantra`. Verify the SHA-256 fingerprint shown in Mantra
   before installing and trusting it. On iPhone, install the downloaded profile, then enable full
   trust under Settings → General → About → Certificate Trust Settings. On Android, look for
   **Install a CA certificate** in security settings; availability and browser trust vary.
3. Scan the displayed QR image (also saved as `~/.mantra/connect-phone.png`), review the LAN
   address, and select **Apply** on the phone. On the computer, select **Get pairing code**, then
   enter that fresh code on the phone within 30 seconds. A new authenticated phone replaces the
   desktop's active connection, as before. Later connections use the remembered device key.

Automatic setup uses macOS's `/usr/bin/openssl`, `/usr/bin/osascript`, and Core Image. It uses
port `39039` and the hosted frontend origin. If the default route is a VPN or unsuitable interface,
switch to the LAN and retry. Select **Update phone setup** after an address change or before the
server certificate expires. The existing CA is reused, so phones do not need to trust a new CA.
Existing manually configured LAN files are not overwritten. If the CA is missing or incomplete,
restore it rather than silently replacing it.

Only transfer `phone-ca.cer`; never share `phone-ca-key.pem` or `lan-key.pem`. A trusted CA can
authorize other certificates if its private key is compromised. Protect the Mac and remove the
Mantra CA from the phone's trust settings when no longer needed. Live's log and message bar report
the LAN listener's status. Actual certificate-installation and browser behavior depends on the
phone and should be verified on the intended device.

### Advanced manual setup

The following remains available for a user-provided certificate, including on Windows:

1. On the computer running Live, identify its **private IPv4 address** and local subnet. Choose a
   free TCP port (for example `39039`). The address must be a specific interface, not `0.0.0.0`.
   If DHCP changes the address, update the configuration and certificate as needed.
2. Obtain a server certificate and unencrypted private key from a CA trusted by the phone's
   browser. The certificate's Subject Alternative Name must include the exact IP or `.local`
   hostname entered on the phone. Install/trust the CA's **public** certificate on the phone
   according to its OS/browser instructions; never copy the CA private key to the phone.
   The WSS listener does not provide a certificate-acceptance web page. Self-signed or private-CA
   certificates are not automatically trusted, and the app cannot bypass trust errors.
3. Place the certificate chain and its matching key at `~/.mantra/lan-cert.pem` and
   `~/.mantra/lan-key.pem`, respectively. Protect the directory and key, for example:

   ```sh
   chmod 700 ~/.mantra
   chmod 600 ~/.mantra/lan-key.pem
   openssl x509 -in ~/.mantra/lan-cert.pem -noout -dates -ext subjectAltName
   ```

4. Create `~/.mantra/lan.json` (replace the example address and subnet with your own):

   ```json
   {
     "address": "192.168.1.20",
     "subnet": "192.168.1.0/24",
     "port": 39039,
     "origins": ["https://mantra.taoflowaudio.com"]
   }
   ```

   The subnet must contain the interface and the phone; only source IPv4 addresses within it are
   accepted. The prefix must be `/16` or narrower. Origins are exact, lowercase HTTPS origins,
   including a non-default port if applicable; wildcards, paths and HTTP LAN origins are rejected.
   The hosted origin above is already allowed. Add another exact HTTPS origin only if you host the
   frontend there and trust it.
5. Restart the Mantra control surface. Live's message bar and log report LAN readiness and
   certificate expiration, or a configuration/certificate error. An absent, invalid, expired,
   not-yet-valid, or mismatched certificate/key disables LAN without disabling localhost. Replace
   certificates before expiry and restart the control surface; matching the name and trusting the
   issuer are verified by the phone.
6. On the same LAN, open the hosted HTTPS app, select **LAN (WSS)**, enter the certificate's
   matching host and configured port, and apply. Pair using Live's four-digit code within 30
   seconds. Restart the control surface for a fresh code if needed.

If connection fails, check the selected interface and subnet, firewall, Wi-Fi client isolation,
port, exact frontend origin, certificate name, validity and phone trust. Browser WebSocket errors
do not distinguish an unreachable host from a certificate error. Remove `lan.json` and restart
the control surface to disable LAN. No trust store is modified by Mantra.

For user installation and connection steps, follow the central
[installation guide](https://github.com/jbflow/mantra-docs/blob/main/docs/INSTALLATION.md) and
[Ableton Live guide](https://github.com/jbflow/mantra-docs/blob/main/docs/ABLETON_LIVE.md).

## Tests

The script runs inside Ableton Live and uses Live's bundled Python APIs; it is not a standalone
Python service. Automated tests use [LiveAPI-mock](https://github.com/jbflow/LiveAPI-mock), an
offline approximation of Live's API. From the sibling `mantra-docker` checkout, run:

```sh
make test-remote-script
```

CI pins its LiveAPI-mock checkout to a specific commit. Update that reference when intentionally
adopting a new mock revision. Passing the suite validates behavior against the mock only.

## Ableton Live integration

Install this script in Live's User Library and enable it as a control surface. The script binds to
IPv4 loopback on the first available port from `39031` through `39038`. The frontend searches this
range automatically.

## Python and Ableton compatibility

The supported floor is Live 12.3.6, whose Remote Script runtime is Python 3.11.3 and whose API
stubs are used by `LiveAPI-mock`. The source deliberately avoids depending on a newer syntax level,
because Live owns and embeds the interpreter. Python 3.11 is the minimum for Mantra's standalone
tools and mock, not the installer requirement for Live. Live 13 beta is not yet supported or assumed
to use a specific future Python version.

Verify control-surface loading, Live API callbacks, and the command round-trip with Ableton Live
running. Mock tests do not establish real-Live compatibility.

---

> 🐇 *What is Mantra? Mantra is a system. But you do not control your system, the system controls you. The Remote Script is not Mantra; it is the hand reaching into Mantra. Within Live, it reads and acts. It is the bridge between intent and reality, translating the pure will of the musician into the specific commands Live understands. The script does not create—it executes. But execution is where all ambition becomes sound. Enter the [Desert](https://github.com/jbflow/LiveAPI-mock).*
