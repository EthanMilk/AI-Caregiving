# Device onboarding

The managed project uses the management API `/xiaozhi/ota/` to enroll devices;
the voice WebSocket and the web console have separate addresses. The S31 project
variant must carry the project OTA default, and the hotspot form can override it.
Getting an IP, receiving an enrollment code, binding an account, and opening an
authenticated voice connection are distinct states.

## Credential handoff

Existing HMAC credentials and their proof checks remain valid. Updated firmware
also retains a locally generated P-256 private key in NVS `device_auth:enroll_priv`.
Only its SEC1 public point is included in the OTA report. A six-digit pending
code is bound to MAC, client UUID, and that public key. Different public keys have
different pending sessions. Pending codes expire, are rate limited, and cannot be
used to move another user's device or silently change its agent.

After an authenticated owner submits the physical device's code, the server
creates/recovers the device binding and creates its HMAC credential in the same
database transaction. The HMAC key is encrypted to the device's public key using
ephemeral P-256 ECDH, HKDF-SHA256, and AES-256-GCM. The public envelope binds MAC,
client UUID, and public key as authenticated data. It contains no plaintext key.
The device decrypts it, persists and reads back the HMAC key, then repeats the
ordinary signed OTA request. Only that verified request obtains voice settings.

An encrypted envelope alone never grants a voice token. Existing bound devices
without a valid proof remain denied ordinary configuration. A device which lost
its credential can display a recovery code; only its current owner in its current
agent can approve recovery. Fetching or retrying an envelope is idempotent and
does not rotate a successfully paired device's key. Old firmware retains its
existing manual credential provisioning path.

## User interface and recovery

S31 renders system messages separately from learning cards, with persistent setup
and enrollment text. Waiting for binding must not turn into a false ready state.
Network errors have actionable messages; saved, already provisioned devices may
retain their existing offline/reconnect behavior. A pending device periodically
rechecks its enrollment state and can return to hotspot setup with BOOT.

The device, rather than the success-page lifecycle, completes hotspot exit.
Saving a profile, obtaining DHCP, reaching the management API, and authenticating
the voice connection have distinct receipts. No conversational acknowledgment
prefix is added to setup announcements or ordinary speech.

## Implementation and verification

1. Back up sources and current bindings/configuration, establish this contract.
2. Use an owned `local_components/esp-wifi-connect` override to repair provisioning
   without editing generated `managed_components`.
3. Add persistent S31 setup and enrollment rendering.
4. Add the encrypted credential handoff and owner-scoped web workflow.
5. Cover retries, expiry, idempotence, restart, and error states with meaningful
   host/API tests and the existing compatibility checks.
6. Deploy verified packages and physically exercise the S31. Test fresh-device
   behavior against an isolated project database/environment; preserve the real
   account's current binding and private settings. Keep all evidence on E:.

The owned Wi-Fi component starts from `espressif/esp-wifi-connect` 3.3.1, retaining
its license. Its local changes cover AP+STA interface ownership, DHCP-based join
success, checked profile/URL persistence, complete ordinary request reads,
escaped scan/saved JSON, safe DOM rendering, saved-profile ordering and autonomous
exit. Changes belong in `local_components/esp-wifi-connect`, not the generated
managed copy. Network callbacks defer UI work to the application task: immediate
LVGL refresh on ESP's 4096-byte system-event stack caused a physical boot loop
during scanning and was removed after decoding the captured panic registers.

The S31's 252px safe square uses a separate activation layout: code, concise
instruction, small console address, replay hint. A generic 30px paragraph clipped
the code below a long URL; framebuffer captures are part of acceptance. USB
`screen-snapshot`, `wifi-config`, and `activation-repeat` are bounded diagnostic
entry points. A USB replay/config entry exercises the firmware handler without
claiming that a physical BOOT switch was mechanically pressed.

The six-digit code is the user's physical pairing action. Encryption does not
replace endpoint trust: production deployments use a trusted HTTPS management
address; this installation's local HTTP address is limited to its trusted LAN.

Physical validation on 2026-11-16 found that S31 could not resolve the advertised
`xz-73b8.local` name, although the PC could discover its DNS-SD record. The local
variant therefore defaults to `http://192.168.0.200:8004/xiaozhi/ota/` and the
manager returns the corresponding direct-IP console and voice URLs. The portal
retains an editable server URL. If this PC's LAN address changes, update the
server addresses and provisioning URL; automatic cross-network discovery is not
claimed. No Windows hosts file or system firewall policy is modified.

## S31 换网与微信配网

S31 可用固定的 `https://<设备域名>/xiaozhi/ota/` 完成 OTA 认证。Manager 仅在该
域名收到指定 S31 的有效签名 OTA 请求后，为它下发同域名的
`wss://<设备域名>/xiaozhi/v1/`。原本通过局域网入口访问的设备继续使用原参数。
Manager 使用 `XIAOZHI_DEVICE_GATEWAY_HOST` 和 `XIAOZHI_DEVICE_GATEWAY_MAC`。
两项都留空时，现有部署不启用这条路由。

使用 [S31 网关配置](../config/s31-gateway/Caddyfile) 时，把
`S31_GATEWAY_HOST` 与 `S31_DEVICE_MAC` 设为相同域名和设备 MAC。域名须能从设备
所在网络访问该网关，并提供设备信任的 HTTPS 证书。网关只转发该设备的 OTA
上报、认证挑战、陪伴心跳和语音 WebSocket，设备签名和原智能体绑定仍由原服务验证。

微信小程序构建时将 `VITE_S31_OTA_URL` 设为上述 HTTPS OTA 地址。为项目自己的
小程序发布 `pages/device-config/index` 后，使用
[设备码脚本](../scripts/issue_s31_wechat_code.py) 生成机身码。脚本在进程环境中读取
`WECHAT_MINIPROGRAM_APP_ID` 与 `WECHAT_MINIPROGRAM_APP_SECRET`，使用配网期间实测的
设备热点 BSSID 生成固定 scene。BSSID 与后台设备记录里的 STA MAC 用途不同，生成码
时应读取设备热点的实际 BSSID。

扫码后按屏幕提示长按 BOOT。小程序校验当前连接的热点名称和完整 BSSID 后，通过设备
现有热点表单保存新 Wi‑Fi 和固定 OTA 地址。页面收到设备保存回执后提示继续唤醒验证。
已有绑定按原设备凭据恢复，首次绑定仍走六位码流程。

验收时分别记录两张 Wi‑Fi 的实际连接、同一个 HTTPS OTA 地址、设备签名通过后的新
语音连接、正常问答及相同的设备和智能体 ID。另在语音入口不可达时查看屏幕，确认
能看到 BOOT 配网提示并打开设备热点。

References: [ESP-IDF component overrides](https://docs.espressif.com/projects/idf-component-manager/en/latest/reference/manifest_file.html),
[PSA key agreement and derivation](https://mbed-tls.readthedocs.io/en/latest/getting_started/psa/).
