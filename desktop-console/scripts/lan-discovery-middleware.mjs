import dgram from "node:dgram";
import os from "node:os";

function isPrivateIpv4(ip) {
  const parts = String(ip).split(".").map(Number);
  if (parts.length !== 4 || parts.some((n) => Number.isNaN(n))) return false;
  return (
    parts[0] === 10 ||
    (parts[0] === 172 && parts[1] >= 16 && parts[1] <= 31) ||
    (parts[0] === 192 && parts[1] === 168)
  );
}

function getLocalPrivateSubnets() {
  const ifaces = os.networkInterfaces();
  const seen = new Set();
  const subnets = [];
  for (const list of Object.values(ifaces)) {
    for (const info of list ?? []) {
      if (info.family !== "IPv4" || info.internal || !isPrivateIpv4(info.address)) continue;
      const parts = info.address.split(".");
      const prefix = `${parts[0]}.${parts[1]}.${parts[2]}`;
      if (seen.has(prefix)) continue;
      seen.add(prefix);
      subnets.push({ prefix, selfHost: Number(parts[3]), broadcast: `${prefix}.255` });
    }
  }
  return subnets;
}

function udpDiscoverAura(broadcasts) {
  return new Promise((resolve) => {
    const found = new Set();
    const sock = dgram.createSocket("udp4");
    const finish = () => {
      try {
        sock.close();
      } catch {
        // ignore
      }
      resolve([...found]);
    };
    const timer = setTimeout(finish, 360);
    sock.on("error", () => {
      clearTimeout(timer);
      finish();
    });
    sock.on("message", (msg, rinfo) => {
      try {
        const data = JSON.parse(msg.toString("utf8"));
        if (data?.aura_x5) {
          const ep =
            typeof data.endpoint === "string"
              ? data.endpoint
              : `http://${rinfo.address}:${data.port || 18080}`;
          found.add(ep.replace(/\/+$/, ""));
        }
      } catch {
        // ignore
      }
    });
    sock.bind(0, () => {
      try {
        sock.setBroadcast(true);
      } catch {
        // ignore
      }
      const probe = new TextEncoder().encode("AURA_DISCOVER_V1");
      for (const target of ["255.255.255.255", ...broadcasts]) {
        sock.send(probe, 18089, target);
      }
    });
  });
}

async function probeEndpoint(endpoint, timeoutMs = 550) {
  const clean = endpoint.replace(/\/+$/, "");
  const started = Date.now();
  try {
    const resp = await fetch(`${clean}/api/status`, { signal: AbortSignal.timeout(timeoutMs) });
    if (!resp.ok) return null;
    const data = await resp.json();
    if (!data?.ok || !data.state) return null;
    const parsed = new URL(clean);
    return {
      endpoint: parsed.origin,
      host: parsed.hostname,
      port: Number(parsed.port || 18080),
      label: parsed.hostname === "127.0.0.1" ? "AURA-X5（本机隧道）" : `AURA-X5 (${parsed.hostname})`,
      latencyMs: Math.max(1, Date.now() - started),
      bpuModel: typeof data.state.bpu_model === "string" ? data.state.bpu_model : null,
      socTempC: typeof data.state.soc_temp_c === "number" ? data.state.soc_temp_c : null,
      paired: false,
    };
  } catch {
    return null;
  }
}

export async function discoverLanDevices(extra = []) {
  const subnets = getLocalPrivateSubnets();
  const udpEps = await udpDiscoverAura(subnets.map((s) => s.broadcast));
  const seen = new Set();
  const priority = [...udpEps, ...extra, "http://127.0.0.1:18080"]
    .map((e) => String(e).trim().replace(/\/+$/, ""))
    .filter((e) => e && !seen.has(e) && (seen.add(e), true));

  const found = [];
  const pushUnique = (dev) => {
    if (dev && !found.some((x) => x.endpoint === dev.endpoint)) found.push(dev);
  };

  (await Promise.all(priority.map((ep) => probeEndpoint(ep, 650)))).forEach(pushUnique);

  if (!found.some((d) => d.host !== "127.0.0.1")) {
    const targets = [];
    for (const subnet of subnets.slice(0, 2)) {
      for (let i = 1; i <= 254; i++) {
        if (i === subnet.selfHost) continue;
        const ep = `http://${subnet.prefix}.${i}:18080`;
        if (!seen.has(ep)) {
          seen.add(ep);
          targets.push(ep);
        }
      }
    }
    const batchSize = 64;
    for (let i = 0; i < targets.length; i += batchSize) {
      const batch = targets.slice(i, i + batchSize);
      (await Promise.all(batch.map((ep) => probeEndpoint(ep, 500)))).forEach(pushUnique);
    }
  }
  return found.sort((a, b) => a.latencyMs - b.latencyMs);
}

export function attachLanDiscoveryMiddleware(middlewares) {
  middlewares.use("/__aura_dev/discover", (req, res) => {
    const url = new URL(req.url || "/", "http://127.0.0.1");
    const extra = url.searchParams.getAll("c").slice(0, 12);
    void discoverLanDevices(extra)
      .then((devices) => {
        res.statusCode = 200;
        res.setHeader("Content-Type", "application/json; charset=utf-8");
        res.end(JSON.stringify({ ok: true, devices }));
      })
      .catch(() => {
        res.statusCode = 200;
        res.setHeader("Content-Type", "application/json; charset=utf-8");
        res.end(JSON.stringify({ ok: true, devices: [] }));
      });
  });
}
