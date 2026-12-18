# Greeter and lock-screen integration status

## Capability matrix

| Target | Visual status | Real auth | Notes |
|---|---|---|---|
| hyprlock 0.9.8 (Hyprland) | Supported | No | `cmd[update:500]` label calls `facelock-status`. Labels are display widgets; they cannot authenticate. |
| Generic lock screen that can run a command | Partial | No | Can show `facelock status`; no auth integration. |
| Noctalia Greeter 1.7.2 (greetd) | Unsupported | Not implemented | Configuration exposes appearance/session/auth timeouts but no custom widget, command output, plugin or PAM-conversation hook. Authentication is handled by greetd. |
| GDM | Unsupported | Not implemented | No supported mechanism for arbitrary runtime status labels. Auth is PAM-based; no greeter UI extension point for FaceLock. |
| SDDM | Cosmetic only | Not implemented | QML themes can draw elements but cannot safely participate in the auth decision; SDDM daemon/PAM owns authentication. |
| greetd (terminal greeter) | Partial | Not implemented | Could print status in a custom greeter session only by replacing the session, which is out of scope. |
| Other display managers | Unsupported | Not implemented | No safe generic mechanism. |

## What was inspected

- Local `/etc/greetd/config.toml` uses `/usr/local/bin/noctalia-greeter-session`
  with user `greeter`; `/etc/pam.d/greetd` includes `pam_fprintd.so` and
  `system-local-login`. FaceLock does not modify either.
- Noctalia Greeter configuration documentation lists auth options
  (`auto_start_pam`, `allow_empty_password`, timeouts) and appearance options,
  but no plugin or status-command extension.
- SDDM theming documentation describes QML themes calling
  `sddm.login(user, password, sessionIndex)`; themes are UI, not authentication
  backends.
- GDM is configured through PAM services and dconf/branding; it has no supported
  arbitrary runtime status label.
- Linux PAM itself is the correct place for future authentication, not greeter
  UI code. See `SECURITY.md`.

Sources:

- https://github.com/noctalia-dev/noctalia-greeter
- https://github.com/noctalia-dev/noctalia-greeter/blob/main/docs/user/configuration.md
- https://github.com/sddm/sddm/wiki/Theming
- https://wiki.archlinux.org/title/GDM
- https://github.com/linux-pam/linux-pam
- https://github.com/boltgolt/howdy
- https://wiki.hypr.land/Hypr-Ecosystem/hyprlock/

## What will not be claimed

- No claim that Noctalia, GDM or SDDM display FaceLock status, because no
  supported mechanism exists without patching them.
- No claim that any greeter can unlock with FaceLock. FaceLock has no PAM
  module and no privileged authenticator.
- Normal fingerprint/password login is left intact on all targets.

## Supported configuration on this host

Hyprland `Super+L` runs `facelock lock`, which starts the FaceLock engine under
the shared camera lease, runs hyprlock, and stops the engine on exit.
`hyprlock.conf` shows `facelock-status` output. PAM files are untouched.

## Future Greeter Architecture (Untested / Disabled by Default)

Once validated PAD and independent security testing pass, future greeter support
belongs exclusively at the Linux-PAM layer via `pam_facelock.so` + `facelock-authd`
(never inside unprivileged QML/JS/greeter UI plugins):

1. **Noctalia Greeter / greetd** (`/etc/pam.d/greetd`):
   - Insert `auth sufficient pam_facelock.so conf=/etc/facelock/auth.conf`
     *after* `pam_fprintd.so` and *before* `auth include system-local-login`.
   - Greeter runs as `greeter` user while PAM conversation executes privileged
     validation inside `facelock-authd` over root-only `/run/facelock/auth.sock`.
   - Noctalia Greeter has no status widget hook; only PAM prompt/fallback flow applies.
   - **Status:** Architectural plan only — NOT tested against live `greetd`.
2. **GDM** (`/etc/pam.d/gdm-password`):
   - Same PAM placement (`auth sufficient pam_facelock.so conf=/etc/facelock/auth.conf`
     before password stack).
   - **Status:** Untested; GDM is not installed/configured on this host.
3. **SDDM** (`/etc/pam.d/sddm`):
   - Same PAM placement (`auth sufficient pam_facelock.so conf=/etc/facelock/auth.conf`
     before `system-login`). QML themes must remain display-only.
   - **Status:** Untested; SDDM is not installed/configured on this host.
