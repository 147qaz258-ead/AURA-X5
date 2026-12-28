use std::{
    collections::HashSet,
    net::{Ipv4Addr, UdpSocket},
    path::Path,
    sync::Arc,
    time::{Duration, Instant},
};

use aes_gcm::{Aes256Gcm, KeyInit};
use serde::{Deserialize, Serialize};
use tauri::State;
use zeroize::Zeroizing;

use crate::calendar_sync::CalendarSync;

const DISCOVERY_UDP_PORT: u16 = 18089;
const DISCOVERY_MAGIC: &[u8] = b"AURA_DISCOVER_V1";

const DEFAULT_DISCOVERY_CANDIDATES: &[&str] = &[
    "http://192.168.18.219:18080",
    "http://127.0.0.1:18080",
    "http://aura-x5.local:18080",
    "http://rdkx5.local:18080",
];

#[derive(Serialize, Clone, Debug)]
#[serde(rename_all = "camelCase")]
pub struct DiscoveredAuraDevice {
    pub endpoint: String,
    pub host: String,
    pub port: u16,
    pub label: String,
    pub latency_ms: u64,
    pub bpu_model: Option<String>,
    pub soc_temp_c: Option<f64>,
    pub paired: bool,
}

#[derive(Serialize, Clone, Debug)]
#[serde(rename_all = "camelCase")]
pub struct DevicePairingStatus {
    pub configured: bool,
    pub endpoint: Option<String>,
    pub has_key: bool,
}

#[derive(Serialize, Clone, Debug)]
#[serde(rename_all = "camelCase")]
pub struct DevicePairingSaveResult {
    pub ok: bool,
    pub endpoint: String,
    pub reachable: bool,
    pub message: String,
}

#[derive(Deserialize)]
struct RawPairingFile {
    endpoint: String,
    key: String,
}

pub(crate) fn normalize_endpoint(raw: &str) -> Result<reqwest::Url, String> {
    let trimmed = raw.trim().trim_end_matches('/');
    if trimmed.is_empty() {
        return Err("请填写 AURA-X5 设备地址（例如 192.168.x.x）".into());
    }
    let with_scheme = if trimmed.starts_with("http://") || trimmed.starts_with("https://") {
        trimmed.to_string()
    } else if trimmed.contains(':') {
        format!("http://{trimmed}")
    } else {
        format!("http://{trimmed}:18080")
    };
    let parsed = reqwest::Url::parse(&with_scheme)
        .map_err(|_| "设备地址格式有误，请输入有效的 IP 或 HTTP 地址".to_string())?;
    if !matches!(parsed.scheme(), "http" | "https")
        || parsed.host().is_none()
        || !parsed.username().is_empty()
        || parsed.password().is_some()
        || parsed.path() != "/"
        || parsed.query().is_some()
        || parsed.fragment().is_some()
    {
        return Err("设备地址格式有误，只需输入协议、主机与端口（不要附带路径或参数）".into());
    }
    Ok(parsed)
}

pub(crate) fn validate_pairing_key(raw: &str) -> Result<String, String> {
    let cleaned: String = raw
        .trim()
        .chars()
        .filter(|c| !c.is_whitespace() && *c != '-')
        .collect();
    let bytes = Zeroizing::new(
        hex::decode(&cleaned)
            .map_err(|_| "配对密钥必须是 64 位十六进制字符（32 字节 AES-256 密钥）".to_string())?,
    );
    Aes256Gcm::new_from_slice(&bytes)
        .map_err(|_| "配对密钥长度不正确，需要 64 位十六进制字符".to_string())?;
    Ok(cleaned.to_ascii_lowercase())
}

pub(crate) fn read_pairing_status_from_path(path: &Path) -> DevicePairingStatus {
    let Ok(bytes) = std::fs::read(path) else {
        return DevicePairingStatus {
            configured: false,
            endpoint: None,
            has_key: false,
        };
    };
    let raw = Zeroizing::new(bytes);
    match serde_json::from_slice::<RawPairingFile>(&raw) {
        Ok(parsed) => {
            let has_key = validate_pairing_key(&parsed.key).is_ok();
            let endpoint = normalize_endpoint(&parsed.endpoint)
                .ok()
                .map(|u| u.origin().ascii_serialization());
            DevicePairingStatus {
                configured: endpoint.is_some() && has_key,
                endpoint,
                has_key,
            }
        }
        Err(_) => DevicePairingStatus {
            configured: false,
            endpoint: None,
            has_key: false,
        },
    }
}

pub(crate) fn write_pairing_file_atomic(
    path: &Path,
    endpoint: &str,
    key: &str,
) -> Result<String, String> {
    let url = normalize_endpoint(endpoint)?;
    let normalized_key = validate_pairing_key(key)?;
    let canonical_endpoint = url.origin().ascii_serialization();
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("无法创建配置目录：{e}"))?;
    }
    let payload = Zeroizing::new(
        serde_json::to_vec_pretty(&serde_json::json!({
            "endpoint": canonical_endpoint,
            "key": normalized_key,
        }))
        .map_err(|e| format!("序列化配对配置失败：{e}"))?,
    );
    let tmp = path.with_extension("json.tmp");
    std::fs::write(&tmp, &*payload).map_err(|e| format!("写入临时配对文件失败：{e}"))?;
    std::fs::rename(&tmp, path).map_err(|e| {
        let _ = std::fs::remove_file(&tmp);
        format!("保存配对文件失败：{e}")
    })?;
    Ok(canonical_endpoint)
}

fn is_private_ipv4(ip: Ipv4Addr) -> bool {
    let [a, b, ..] = ip.octets();
    a == 10 || (a == 172 && (16..=31).contains(&b)) || (a == 192 && b == 168)
}

fn is_usable_lan_host(ip: Ipv4Addr) -> bool {
    if !is_private_ipv4(ip) {
        return false;
    }
    let last = ip.octets()[3];
    last != 0 && last != 255
}

fn parse_arp_output(text: &str) -> (Vec<Ipv4Addr>, Vec<Ipv4Addr>) {
    let mut interfaces = Vec::new();
    let mut neighbors = Vec::new();
    let mut seen_if = HashSet::new();
    let mut seen_nb = HashSet::new();

    for raw_line in text.lines() {
        let line = raw_line.trim();
        if line.is_empty() {
            continue;
        }
        // Windows `arp -a` header: "Interface: 192.168.157.142 --- 0x10" or "接口: 192.168.157.142 --- 0x10"
        if line.contains("---") {
            for tok in line.split_whitespace() {
                if let Ok(ip) = tok.parse::<Ipv4Addr>() {
                    if is_usable_lan_host(ip) && seen_if.insert(ip) {
                        interfaces.push(ip);
                    }
                    break;
                }
            }
            continue;
        }
        if let Some(first) = line.split_whitespace().next() {
            if let Ok(ip) = first.parse::<Ipv4Addr>() {
                if is_usable_lan_host(ip) && !seen_if.contains(&ip) && seen_nb.insert(ip) {
                    neighbors.push(ip);
                }
            }
        }
    }
    // Prioritize 192.168.x.x (typical Wi-Fi/hotspot) ahead of 10.x and virtual 172.16-31.x adapters
    interfaces.sort_by_key(|ip| match ip.octets()[0] {
        192 => 0,
        10 => 1,
        _ => 2,
    });
    neighbors.sort_by_key(|ip| match ip.octets()[0] {
        192 => 0,
        10 => 1,
        _ => 2,
    });
    (interfaces, neighbors)
}

fn inspect_windows_arp_table() -> (Vec<Ipv4Addr>, Vec<Ipv4Addr>) {
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        let Ok(out) = std::process::Command::new("arp")
            .arg("-a")
            .creation_flags(CREATE_NO_WINDOW)
            .output()
        else {
            return (Vec::new(), Vec::new());
        };
        let text = String::from_utf8_lossy(&out.stdout);
        parse_arp_output(&text)
    }
    #[cfg(not(windows))]
    {
        (Vec::new(), Vec::new())
    }
}

/// Detect active local private IPv4 addresses across ALL adapters (including WLAN behind VPN/TUN proxies).
fn detect_local_private_ipv4s() -> (Vec<Ipv4Addr>, Vec<Ipv4Addr>) {
    let (mut found, neighbors) = inspect_windows_arp_table();
    let mut seen: HashSet<Ipv4Addr> = found.iter().copied().collect();
    for probe in [
        "10.255.255.255:1",
        "192.168.0.1:1",
        "172.16.0.1:1",
        "1.1.1.1:80",
    ] {
        if let Ok(sock) = UdpSocket::bind("0.0.0.0:0") {
            if sock.connect(probe).is_ok() {
                if let Ok(std::net::SocketAddr::V4(local)) = sock.local_addr() {
                    let ip = *local.ip();
                    if is_usable_lan_host(ip) && seen.insert(ip) {
                        found.push(ip);
                    }
                }
            }
        }
    }
    found.sort_by_key(|ip| match ip.octets()[0] {
        192 => 0,
        10 => 1,
        _ => 2,
    });
    (found, neighbors)
}

/// Layer 1: Sub-second per-interface UDP broadcast discovery against boards running discovery_beacon.py.
fn udp_broadcast_discover(local_ips: &[Ipv4Addr]) -> Vec<String> {
    let mut endpoints = Vec::new();
    let mut seen = HashSet::new();
    let mut sockets: Vec<UdpSocket> = Vec::new();

    // Bind per-adapter sockets so broadcasts actually leave WLAN even when Ethernet or TUN proxy is default route.
    for ip in local_ips.iter().take(4) {
        if let Ok(sock) = UdpSocket::bind((*ip, 0)) {
            let _ = sock.set_broadcast(true);
            let _ = sock.set_read_timeout(Some(Duration::from_millis(90)));
            let [a, b, c, _] = ip.octets();
            let _ = sock.send_to(DISCOVERY_MAGIC, format!("{a}.{b}.{c}.255:{DISCOVERY_UDP_PORT}"));
            let _ = sock.send_to(DISCOVERY_MAGIC, format!("255.255.255.255:{DISCOVERY_UDP_PORT}"));
            sockets.push(sock);
        }
    }
    if sockets.is_empty() {
        if let Ok(sock) = UdpSocket::bind("0.0.0.0:0") {
            let _ = sock.set_broadcast(true);
            let _ = sock.set_read_timeout(Some(Duration::from_millis(120)));
            let _ = sock.send_to(DISCOVERY_MAGIC, format!("255.255.255.255:{DISCOVERY_UDP_PORT}"));
            sockets.push(sock);
        }
    }

    let deadline = Instant::now() + Duration::from_millis(380);
    let mut buf = [0u8; 1024];
    for sock in &sockets {
        while Instant::now() < deadline {
            match sock.recv_from(&mut buf) {
                Ok((n, src)) => {
                    if let Ok(val) = serde_json::from_slice::<serde_json::Value>(&buf[..n]) {
                        if val.get("aura_x5").and_then(|v| v.as_bool()) == Some(true) {
                            let ep = val
                                .get("endpoint")
                                .and_then(|v| v.as_str())
                                .map(|s| s.to_string())
                                .unwrap_or_else(|| {
                                    let port =
                                        val.get("port").and_then(|v| v.as_u64()).unwrap_or(18080);
                                    format!("http://{}:{port}", src.ip())
                                });
                            if let Ok(url) = normalize_endpoint(&ep) {
                                let origin = url.origin().ascii_serialization();
                                if seen.insert(origin.clone()) {
                                    endpoints.push(origin);
                                }
                            }
                        }
                    }
                }
                Err(_) => break,
            }
        }
    }
    endpoints
}

async fn probe_single_device(
    client: reqwest::Client,
    endpoint: String,
    paired_origin: Option<String>,
) -> Option<DiscoveredAuraDevice> {
    let url = normalize_endpoint(&endpoint).ok()?;
    let origin = url.origin().ascii_serialization();
    let status_url = url.join("api/status").ok()?;
    let started = Instant::now();
    let resp = client.get(status_url).send().await.ok()?;
    if !resp.status().is_success() {
        return None;
    }
    let latency_ms = started.elapsed().as_millis().max(1) as u64;
    let body: serde_json::Value = resp.json().await.ok()?;
    if body.get("ok").and_then(|v| v.as_bool()) != Some(true) {
        return None;
    }
    let state = body.get("state")?;
    let host = url.host_str().unwrap_or("unknown").to_string();
    let port = url.port_or_known_default().unwrap_or(18080);
    let bpu_model = state
        .get("bpu_model")
        .and_then(|v| v.as_str())
        .map(|s| s.to_string());
    let soc_temp_c = state.get("soc_temp_c").and_then(|v| v.as_f64());
    let paired = paired_origin.as_deref() == Some(origin.as_str());
    let label = if host == "127.0.0.1" {
        "AURA-X5（本机隧道）".to_string()
    } else {
        format!("AURA-X5 ({host})")
    };
    Some(DiscoveredAuraDevice {
        endpoint: origin,
        host,
        port,
        label,
        latency_ms,
        bpu_model,
        soc_temp_c,
        paired,
    })
}

async fn probe_batch(
    client: &reqwest::Client,
    targets: Vec<String>,
    paired_origin: Option<String>,
    concurrency: usize,
) -> Vec<DiscoveredAuraDevice> {
    let mut found = Vec::new();
    let mut seen_found = HashSet::new();
    for chunk in targets.chunks(concurrency.max(1)) {
        let mut handles = Vec::with_capacity(chunk.len());
        for target in chunk {
            let c = client.clone();
            let ep = target.clone();
            let po = paired_origin.clone();
            handles.push(tauri::async_runtime::spawn(async move {
                probe_single_device(c, ep, po).await
            }));
        }
        for handle in handles {
            if let Ok(Some(device)) = handle.await {
                if seen_found.insert(device.endpoint.clone()) {
                    found.push(device);
                }
            }
        }
    }
    found
}

#[tauri::command]
pub fn get_device_pairing_status(sync: State<'_, CalendarSync>) -> DevicePairingStatus {
    read_pairing_status_from_path(sync.config_path())
}

#[tauri::command]
pub async fn discover_aura_devices(
    sync: State<'_, CalendarSync>,
    candidates: Option<Vec<String>>,
) -> Result<Vec<DiscoveredAuraDevice>, String> {
    let pairing = read_pairing_status_from_path(sync.config_path());
    let (local_ips, arp_neighbors) = detect_local_private_ipv4s();
    let udp_ips = local_ips.clone();
    let udp_found = tauri::async_runtime::spawn_blocking(move || udp_broadcast_discover(&udp_ips))
        .await
        .unwrap_or_default();

    let mut seen = HashSet::new();
    let mut priority_targets = Vec::new();
    for ep in udp_found {
        if seen.insert(ep.clone()) {
            priority_targets.push(ep);
        }
    }
    if let Some(ref paired_ep) = pairing.endpoint {
        if seen.insert(paired_ep.clone()) {
            priority_targets.push(paired_ep.clone());
        }
    }
    for nb in arp_neighbors.into_iter().take(48) {
        let ep = format!("http://{nb}:18080");
        if seen.insert(ep.clone()) {
            priority_targets.push(ep);
        }
    }
    if let Some(extra) = candidates {
        for raw in extra.into_iter().take(24) {
            if let Ok(url) = normalize_endpoint(&raw) {
                let origin = url.origin().ascii_serialization();
                if seen.insert(origin.clone()) {
                    priority_targets.push(origin);
                }
            }
        }
    }
    for &default_ep in DEFAULT_DISCOVERY_CANDIDATES {
        if seen.insert(default_ep.to_string()) {
            priority_targets.push(default_ep.to_string());
        }
    }

    let fast_client = reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_millis(650))
        .build()
        .map_err(|e| format!("初始化探测客户端失败：{e}"))?;

    let mut found = probe_batch(&fast_client, priority_targets, pairing.endpoint.clone(), 32).await;

    // Layer 2: If UDP/ARP/priority candidates didn't find any LAN board, scan active /24 subnet(s)
    // prioritizing 192.168.x.x Wi-Fi subnets so DHCP changes discover the real device automatically.
    let has_lan_device = found.iter().any(|d| d.host != "127.0.0.1");
    if !has_lan_device {
        let mut subnet_targets = Vec::new();
        for ip in local_ips.iter().take(4) {
            let [a, b, c, self_last] = ip.octets();
            for host_id in 1u8..=254u8 {
                if host_id == self_last {
                    continue;
                }
                let ep = format!("http://{a}.{b}.{c}.{host_id}:18080");
                if seen.insert(ep.clone()) {
                    subnet_targets.push(ep);
                }
            }
        }
        let subnet_client = reqwest::Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(Duration::from_millis(550))
            .build()
            .map_err(|e| format!("初始化子网扫描客户端失败：{e}"))?;
        let extra_found =
            probe_batch(&subnet_client, subnet_targets, pairing.endpoint.clone(), 64).await;
        let existing: HashSet<String> = found.iter().map(|d| d.endpoint.clone()).collect();
        for dev in extra_found {
            if !existing.contains(&dev.endpoint) {
                found.push(dev);
            }
        }
    }

    // Always rank real LAN RDK X5 hardware ahead of 127.0.0.1 local mock/tunnel.
    found.sort_by_key(|d| (d.host == "127.0.0.1", !d.paired, d.latency_ms));
    Ok(found)
}

#[tauri::command]
pub async fn save_device_pairing(
    sync: State<'_, CalendarSync>,
    endpoint: String,
    key: String,
) -> Result<DevicePairingSaveResult, String> {
    let canonical = write_pairing_file_atomic(sync.config_path(), &endpoint, &key)?;
    let client = reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_millis(2000))
        .build()
        .map_err(|e| format!("初始化探测客户端失败：{e}"))?;
    let probe = probe_single_device(client, canonical.clone(), Some(canonical.clone())).await;
    let reachable = probe.is_some();
    let message = if let Some(dev) = probe {
        format!(
            "已保存加密配对配置并连通 {}（延迟 {}ms），日历同步与主动提案将自动启用。",
            dev.endpoint, dev.latency_ms
        )
    } else {
        format!(
            "已保存加密配对配置（{}）。当前暂未检测到设备在线，设备接入同一局域网后将自动同步。",
            canonical
        )
    };
    Ok(DevicePairingSaveResult {
        ok: true,
        endpoint: canonical,
        reachable,
        message,
    })
}

/// Claim a 6-digit temporary pairing code displayed on the AURA-X5 screen and save the AES-256 key atomically.
#[tauri::command]
pub async fn claim_device_pairing_code(
    sync: State<'_, CalendarSync>,
    endpoint: String,
    code: String,
) -> Result<DevicePairingSaveResult, String> {
    let url = normalize_endpoint(&endpoint)?;
    let canonical = url.origin().ascii_serialization();
    let claim_url = url
        .join("api/pairing/claim")
        .map_err(|_| "设备地址格式有误".to_string())?;
    let client = reqwest::Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .timeout(Duration::from_millis(4000))
        .build()
        .map_err(|e| format!("初始化配对客户端失败：{e}"))?;

    let resp = client
        .post(claim_url)
        .json(&serde_json::json!({ "code": code.trim() }))
        .send()
        .await
        .map_err(|_| "无法连接 AURA-X5 配对接口，请确认设备在线且已更新固件".to_string())?;
    let body: serde_json::Value = resp
        .json()
        .await
        .map_err(|_| "无法解析设备配对响应".to_string())?;
    if body.get("ok").and_then(|v| v.as_bool()) != Some(true) {
        let err_msg = body
            .get("error")
            .and_then(|v| v.as_str())
            .unwrap_or("6 位配对码校验失败，请重新核对");
        return Err(err_msg.to_string());
    }
    let key = Zeroizing::new(
        body.get("key")
            .and_then(|v| v.as_str())
            .ok_or_else(|| "设备未返回有效加密密钥".to_string())?
            .to_string(),
    );
    let saved = write_pairing_file_atomic(sync.config_path(), &canonical, &key)?;
    Ok(DevicePairingSaveResult {
        ok: true,
        endpoint: saved.clone(),
        reachable: true,
        message: format!("已完成 6 位码安全配对（{saved}），日历同步与主动提案审批已自动开启。"),
    })
}

/// Auto-roam: when the same paired board gets a new LAN IP after switching Wi-Fi, update endpoint while keeping the existing key.
#[tauri::command]
pub async fn update_paired_endpoint(
    sync: State<'_, CalendarSync>,
    endpoint: String,
) -> Result<DevicePairingSaveResult, String> {
    let raw = Zeroizing::new(
        std::fs::read(sync.config_path())
            .map_err(|_| "本机尚未配对，请先使用 6 位配对码完成首次配对".to_string())?,
    );
    let parsed: RawPairingFile =
        serde_json::from_slice(&raw).map_err(|_| "现有配对配置格式无效".to_string())?;
    let existing_key = Zeroizing::new(validate_pairing_key(&parsed.key)?);
    let saved = write_pairing_file_atomic(sync.config_path(), &endpoint, &existing_key)?;
    let _ = Arc::new(());
    Ok(DevicePairingSaveResult {
        ok: true,
        endpoint: saved.clone(),
        reachable: true,
        message: format!("已将现有加密配对自动切换至新地址 {saved}，无需重新输入密钥。"),
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn normalizes_host_and_rejects_paths() {
        assert_eq!(
            normalize_endpoint("192.168.18.219")
                .unwrap()
                .origin()
                .ascii_serialization(),
            "http://192.168.18.219:18080"
        );
        assert_eq!(
            normalize_endpoint("http://192.168.18.219:18080/")
                .unwrap()
                .origin()
                .ascii_serialization(),
            "http://192.168.18.219:18080"
        );
        assert!(normalize_endpoint("http://192.168.18.219:18080/api").is_err());
        assert!(normalize_endpoint("ftp://192.168.18.219:18080").is_err());
    }

    #[test]
    fn validates_and_persists_pairing_config_without_exposing_key() {
        let dir = tempfile::tempdir().unwrap();
        let file = dir.path().join("calendar-pairing.json");
        let valid_key = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

        assert!(validate_pairing_key("short").is_err());
        let saved = write_pairing_file_atomic(&file, "192.168.18.219", valid_key).unwrap();
        assert_eq!(saved, "http://192.168.18.219:18080");

        let status = read_pairing_status_from_path(&file);
        assert!(status.configured);
        assert!(status.has_key);
        assert_eq!(
            status.endpoint.as_deref(),
            Some("http://192.168.18.219:18080")
        );
    }

    #[test]
    fn classifies_private_ipv4_ranges() {
        assert!(is_private_ipv4(Ipv4Addr::new(192, 168, 171, 219)));
        assert!(is_private_ipv4(Ipv4Addr::new(10, 0, 0, 5)));
        assert!(is_private_ipv4(Ipv4Addr::new(172, 20, 10, 4)));
        assert!(!is_private_ipv4(Ipv4Addr::new(8, 8, 8, 8)));
        assert!(!is_private_ipv4(Ipv4Addr::new(127, 0, 0, 1)));
    }

    #[test]
    fn parses_chinese_and_english_arp_interfaces_and_neighbors() {
        let sample = "\
接口: 10.8.90.100 --- 0x5
  Internet 地址         物理地址              类型
  10.8.90.220           aa-bb-cc-dd-ee-01     动态

Interface: 192.168.157.142 --- 0x10
  Internet Address      Physical Address      Type
  192.168.157.219       aa-bb-cc-dd-ee-02     dynamic
  192.168.157.255       ff-ff-ff-ff-ff-ff     static
";
        let (ifaces, neighbors) = parse_arp_output(sample);
        assert_eq!(ifaces[0], Ipv4Addr::new(192, 168, 157, 142));
        assert!(ifaces.contains(&Ipv4Addr::new(10, 8, 90, 100)));
        assert_eq!(neighbors[0], Ipv4Addr::new(192, 168, 157, 219));
        assert!(!neighbors.contains(&Ipv4Addr::new(192, 168, 157, 255)));
    }
}
